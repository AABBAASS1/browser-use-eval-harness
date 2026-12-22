"""Local instrumentation shim for browser_use.agent.service.Agent._judge() — a local observability
layer, not an upstream change. It wraps that one method for the lifetime of a `with
JudgeDiagnosticsRecorder():` block in this process only, to observe what already happens, and
restores the original method on exit.

Why — issue #6641 (https://github.com/browser-use/browser-use/issues/6641): Agent._judge()
(browser_use/agent/service.py, ~line 638 as of 1.0.12) runs one more LLM request after an agent's
own run to judge task success, then merges that request's tokens/cost straight into the same
totals the agent's own steps produced. After that merge there is no public field saying how much
of either total the judge call was responsible for, or which of its two internal paths ran:
judge_cached() (appends to the run's own cached prefix — cheap) or judge_run() (a brand-new
uncached request — an order of magnitude more expensive), tried in that order.

What this captures, per run, before the merge happens:

	outcome    'disabled'  Agent(judge=False): _judge() returned immediately, nothing ran.
	           'skipped'   judge=True but no steps, or no model agent was built.
	           'succeeded' the judge produced a verdict (result.judgement is not None).
	           'failed'    the judge ran but produced no verdict (both paths failed or didn't fit
	                       the schema).
	path       'cached' | 'separate' | 'cached_then_separate' | None (disabled/skipped/no messages)
	usage      {'input', 'output', 'cache_read', 'cache_write', 'requests'} for the judge's own
	           request(s) alone, via browser-use's own usage_and_cost() on exactly the messages
	           Agent._judge() itself would feed it right before the merge.
	cost_usd   float | None, same scope as usage.

Non-invasiveness: the original, unmodified _judge() body still runs in full and still performs
the same merge it always did. The shim only peeks at what judge_cached()/judge_run() returned, by
temporarily substituting spy functions for those two module-level names — the names Agent._judge
looks up by name on each call — and restores them in a `finally`, even if _judge() raises.
Nothing downstream of Agent.run() can tell the shim was installed; see
test_non_invasive_merge_matches_unwrapped_judge for the test proving it.

Scope and limits:
  - The patch is global (class/module attributes, not per-instance state): it assumes one
    Agent.run() needing diagnostics at a time in this process. eval.py runs fixtures sequentially
    for exactly this reason; concurrent runs under one recorder would interleave which call each
    wrapped judge_cached/judge_run invocation belongs to.
  - Targets browser-use 1.0's Agent._judge(), bound to judge_cached/judge_run at import time in
    service.py — not browser_use.agent.judge's own copies, which service.py never looks up once
    imported. start() checks browser_use.__version__ against _SUPPORTED_MAJOR_MINOR before
    touching anything, and raises UnsupportedBrowserUseVersion naming the installed version
    rather than silently patching one this was never checked against. If judge_cached/judge_run
    themselves moved within a supported version, start() raises AttributeError instead.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Literal, Self

# browser-use 1.0.12 is what this shim was written and verified against (see module docstring).
# A different major.minor may have moved or restructured Agent._judge / judge_cached / judge_run
# without this shim's knowledge; refuse to guess rather than silently patch the wrong thing.
_SUPPORTED_MAJOR_MINOR = (1, 0)


class UnsupportedBrowserUseVersion(RuntimeError):
	pass

__all__ = ['JudgeDiagnostics', 'JudgeDiagnosticsRecorder', 'UnsupportedBrowserUseVersion']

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


def _check_browser_use_version() -> None:
	browser_use = importlib.import_module('browser_use')
	version = getattr(browser_use, '__version__', None)
	if version is None:
		raise UnsupportedBrowserUseVersion(
			'installed browser-use exposes no __version__; refusing to patch Agent._judge without '
			'knowing which version this is (see judge_diagnostics.py module docstring)'
		)
	try:
		major, minor = (int(p) for p in version.split('.')[:2])
	except ValueError:
		raise UnsupportedBrowserUseVersion(f'could not parse browser-use version {version!r}') from None
	if (major, minor) != _SUPPORTED_MAJOR_MINOR:
		raise UnsupportedBrowserUseVersion(
			f'browser-use {version} is installed; this shim was written and verified against '
			f'{_SUPPORTED_MAJOR_MINOR[0]}.{_SUPPORTED_MAJOR_MINOR[1]}.x only. Agent._judge, '
			'judge_cached and judge_run may have moved or changed meaning since. Update '
			'_SUPPORTED_MAJOR_MINOR in judge_diagnostics.py only after re-reading '
			'browser_use/agent/service.py against the new version.'
		)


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
		_check_browser_use_version()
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
