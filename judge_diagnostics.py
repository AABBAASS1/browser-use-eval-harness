"""Local instrumentation shim for browser_use.agent.service.Agent._judge().

THIS IS A LOCAL OBSERVABILITY LAYER, NOT AN UPSTREAM CHANGE. It is not merged into browser-use
and does not propose to be; it monkeypatches one method for the lifetime of a `with
JudgeDiagnosticsRecorder():` block in *this process only*, purely to observe what already
happens, and restores the original method on exit. It never changes what Agent.run() returns or
how result.usage / result.cost_usd are computed — see "non-invasiveness" below.

Why this exists — browser-use issue #6641 (https://github.com/browser-use/browser-use/issues/6641):
Agent._judge() (browser_use/agent/service.py, ~line 638 as of browser-use 1.0.12) runs one more
LLM request after an agent's own run to judge whether the task succeeded, then merges that
request's tokens and cost straight into the same totals the agent's own steps produced:

	for key, n in usage.items():
		result.usage[key] = result.usage.get(key, 0) + n
	result.cost_usd = None if result.cost_usd is None or cost is None else result.cost_usd + cost

After that merge, result.usage and result.cost_usd are indistinguishable sums: there is no public
field on AgentHistoryList that says how much of either figure the judge call itself was
responsible for, and no field at all for *which* judge path ran. (Agent._judge already keeps a
private `self._judge_cost` "for telemetry", which hints the authors feel this gap too, but it is
an undocumented, process-internal attribute, not part of AgentHistoryList, and it carries no
usage breakdown or path information.) Two internal paths exist:

  - judge_cached(): the judge's turn is appended to the run's own already-sent messages, so the
	provider reads the run's prefix from its prompt cache and bills it as cached input (cheap).
  - judge_run(): a brand-new, uncached request with the full trace as the prompt (expensive).

_judge() tries judge_cached() first and falls back to judge_run() only if judge_cached() returns
no usable judgement (a tool call, an answer that didn't fit the schema, or an error). Which path
actually ran changes the judge's own cost by an order of magnitude, and that information has
nowhere to go once usage/cost are merged.

What this shim captures, per run, into a JudgeDiagnostics record — BEFORE the merge happens:

	outcome    'disabled'  Agent(judge=False): _judge() returns immediately, nothing ran.
	           'skipped'   judge=True but this run had no steps, or failed before building a
	                       model agent, so _judge()'s own guard clause returned without judging.
	           'succeeded' the judge produced a verdict (result.judgement is not None).
	           'failed'    the judge ran but produced no verdict (both judge_cached and
	                       judge_run failed, timed out, or didn't fit the schema).
	path       'cached' | 'separate' | 'cached_then_separate' | None (disabled/skipped/no messages)
	usage      {'input', 'output', 'cache_read', 'cache_write', 'requests'} for the judge's own
	           request(s) alone — computed with browser-use's own usage_and_cost() on exactly the
	           messages the judge's request(s) produced, the same inputs Agent._judge() itself
	           feeds to usage_and_cost() right before the merge.
	cost_usd   float | None, same scope as usage: the judge's own request(s) alone.

Non-invasiveness: this shim never calls, replaces, or mutates result.usage / result.cost_usd /
result.judgement. It wraps Agent._judge so the *original, unmodified* method body still runs in
full and still performs the exact same merge it always did; the shim only peeks at what
judge_cached()/judge_run() returned, on the side, by temporarily substituting spy functions for
the two module-level names (`browser_use.agent.service.judge_cached` /
`browser_use.agent.service.judge_run`) that the original method's code looks up by name on each
call — and restores them immediately after, inside a `finally`, even if the original method raises.
Nothing downstream of Agent.run() can tell the shim was installed.

Scope and limits (documented honestly, not glossed over):
  - The monkeypatch is global (it replaces class/module attributes, not per-instance state), so
    it assumes Agent.run() calls needing diagnostics happen one at a time in this process. eval.py
    runs fixtures sequentially for exactly this reason. Concurrent Agent.run() calls under one
    recorder would interleave which call each wrapped judge_cached/judge_run invocation belongs
    to and is out of scope for this harness.
  - This targets browser-use 1.0's Agent._judge(), which is explicitly bound to the two module
    functions at import time inside browser_use/agent/service.py — not browser_use.agent.judge's
    own copies of those names, which service.py no longer looks up once imported. If a future
    browser-use release renames or restructures this, JudgeDiagnosticsRecorder.start() will raise
    AttributeError immediately rather than silently capturing nothing.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Literal, Self

__all__ = ['JudgeDiagnostics', 'JudgeDiagnosticsRecorder']

Outcome = Literal['disabled', 'skipped', 'succeeded', 'failed']
Path = Literal['cached', 'separate', 'cached_then_separate']


@dataclass(frozen=True)
class JudgeDiagnostics:
	outcome: Outcome
	path: Path | None
	usage: dict[str, int]
	cost_usd: float | None


def _empty(outcome: Outcome) -> JudgeDiagnostics:
	return JudgeDiagnostics(outcome=outcome, path=None, usage={}, cost_usd=None)


class JudgeDiagnosticsRecorder:
	"""with JudgeDiagnosticsRecorder() as rec: ... ; rec.last / rec.history after each agent.run()."""

	def __init__(self) -> None:
		self.history: list[JudgeDiagnostics] = []
		self._service: Any = None
		self._original_judge: Any = None

	def __enter__(self) -> Self:
		self.start()
		return self

	def __exit__(self, *exc: object) -> None:
		self.stop()

	@property
	def last(self) -> JudgeDiagnostics | None:
		return self.history[-1] if self.history else None

	def start(self) -> None:
		if self._original_judge is not None:
			raise RuntimeError('JudgeDiagnosticsRecorder is already recording')
		service = importlib.import_module('browser_use.agent.service')
		original_judge = service.Agent._judge
		recorder = self

		async def instrumented_judge(agent_self: Any, result: Any) -> None:
			if not agent_self.judge:
				recorder.history.append(_empty('disabled'))
				return await original_judge(agent_self, result)
			if not (result is not None and result.steps and agent_self._agent is not None):
				recorder.history.append(_empty('skipped'))
				return await original_judge(agent_self, result)

			from browser_use.agent.loop import usage_and_cost

			captured: dict[str, Any] = {
				'cached_tried': False,
				'cached_messages': [],
				'cached_judgement': None,
				'separate_tried': False,
				'separate_messages': [],
			}
			original_cached, original_run = service.judge_cached, service.judge_run

			async def spy_cached(*args: Any, **kwargs: Any) -> Any:
				captured['cached_tried'] = True
				judgement, messages = await original_cached(*args, **kwargs)
				captured['cached_messages'], captured['cached_judgement'] = messages, judgement
				return judgement, messages

			async def spy_run(*args: Any, **kwargs: Any) -> Any:
				captured['separate_tried'] = True
				judgement, messages = await original_run(*args, **kwargs)
				captured['separate_messages'] = messages
				return judgement, messages

			service.judge_cached, service.judge_run = spy_cached, spy_run
			try:
				await original_judge(agent_self, result)
			finally:
				service.judge_cached, service.judge_run = original_cached, original_run

			if captured['cached_tried'] and captured['cached_judgement'] is not None:
				path: Path | None = 'cached'
				judge_messages = captured['cached_messages']
			elif captured['cached_tried'] and captured['separate_tried']:
				path = 'cached_then_separate'
				judge_messages = [*captured['cached_messages'], *captured['separate_messages']]
			elif captured['separate_tried']:
				path = 'separate'
				judge_messages = captured['separate_messages']
			else:
				path, judge_messages = None, []

			if judge_messages:
				usage, cost = usage_and_cost(judge_messages, agent_self._model_ref)
			else:
				usage, cost = {}, None
			outcome: Outcome = 'succeeded' if result.judgement is not None else 'failed'
			recorder.history.append(JudgeDiagnostics(outcome=outcome, path=path, usage=dict(usage), cost_usd=cost))

		service.Agent._judge = instrumented_judge
		self._service, self._original_judge = service, original_judge

	def stop(self) -> None:
		if self._original_judge is not None:
			self._service.Agent._judge = self._original_judge
			self._service, self._original_judge = None, None
