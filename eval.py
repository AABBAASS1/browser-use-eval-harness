"""`make eval`'s entry point: run every fixture against a real browser-use Agent, verify each
run deterministically first (verify/), falling back to the agent's own LLM judge only when the
deterministic check can't settle it, and print one table.

Needs a real provider key (OPENAI_API_KEY, ANTHROPIC_API_KEY, or GOOGLE_API_KEY/GEMINI_API_KEY) —
see README.md and .env.example. The test suite does not call resolve_llm_from_env() or launch a
real browser; see tests/ and the README for how it stays offline.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
from collections.abc import Callable
from typing import Any

from browser_use import Agent, Browser
from browser_use.agent.views import AgentHistoryList

from fixtures import FIXTURES, Fixture, FixtureServer
from judge_diagnostics import JudgeDiagnostics, JudgeDiagnosticsRecorder
from verify import verify

DEFAULT_MAX_STEPS = 12
DEFAULT_TIMEOUT_S = 120
# slow_budget.html needs 24 sequential steps to finish "naturally". This budget is deliberately
# far too small for that, on purpose: it is what exercises the budget-forced-completion path
# (issue #6638) on every run, rather than leaving that path to chance.
TIGHT_BUDGETS: dict[str, dict[str, float]] = {'slow_budget': {'max_steps': 4, 'timeout': 20}}
_NO_JUDGE_DIAGNOSTICS = JudgeDiagnostics(outcome='disabled', path=None, usage={}, cost_usd=None)


def resolve_llm_from_env() -> Any:
	"""Pick a provider by whichever key is already set in the environment; never hardcode one
	(browser-use bundles OpenAI, Anthropic and Google support, so any of the three just works)."""
	model = os.environ.get('EVAL_MODEL')
	if os.environ.get('OPENAI_API_KEY'):
		from browser_use import ChatOpenAI

		return ChatOpenAI(model=model or 'gpt-4.1-mini')
	if os.environ.get('ANTHROPIC_API_KEY'):
		from browser_use import ChatAnthropic

		return ChatAnthropic(model=model or 'claude-3-5-haiku-latest')
	if os.environ.get('GOOGLE_API_KEY') or os.environ.get('GEMINI_API_KEY'):
		from browser_use import ChatGoogle

		return ChatGoogle(model=model or 'gemini-2.0-flash')
	raise RuntimeError(
		'No LLM provider key found. Set one of OPENAI_API_KEY, ANTHROPIC_API_KEY or '
		'GOOGLE_API_KEY/GEMINI_API_KEY (see .env.example) to run `make eval` against a real model. '
		'`make test` does not need one — see README.md.'
	)


def classify_finish(result: AgentHistoryList, max_steps: int, timeout: float) -> str:
	"""'natural' | 'budget_forced' | 'error' — issue #6638: AgentHistoryList has no dedicated field
	saying whether a run finished because the task was done or only because run() forced a final
	delivery turn when max_steps/timeout ran out (both come back status='completed'; see
	browser_use/agent/views.py's AgentHistoryList docstring). This infers it the only way the
	public API currently allows: by comparing what the run actually used (result.steps,
	result.duration_s) against the budget it was given, combined with whether the agent itself
	reported the result as a clean success. status in ('max_steps', 'timeout') means even the
	forced delivery turn didn't produce anything; that is unambiguously budget-forced too.

	Caveat: a run that lands exactly at the step/time budget with result.success is True is
	classified 'natural' by the logic below, but it is genuinely indistinguishable — from this
	public AgentHistoryList alone — from a budget-forced run whose forced final turn hallucinated
	a self-reported success; the real budget_hit field that would tell the two apart is
	session-internal, not part of the public API."""
	if result.status in ('max_steps', 'timeout'):
		return 'budget_forced'
	if result.status != 'completed':
		return 'error'
	hit_budget = result.steps >= max_steps or result.duration_s >= timeout
	return 'budget_forced' if hit_budget and result.success is not True else 'natural'


@dataclasses.dataclass
class RunRecord:
	fixture: str
	success: bool
	verify_reason: str
	used_judge: bool
	steps: int
	duration_s: float
	status: str
	error: str | None
	finish_reason: str
	agent_usage: dict[str, int]
	agent_cost_usd: float | None
	total_usage: dict[str, int]
	total_cost_usd: float | None
	judge: JudgeDiagnostics
	# Additive signal only — never a pass/fail gate (verify/decoy.py's real_submitted/value_correct
	# gating is untouched). True/False when the fixture's own report included decoy_clicked (only
	# decoy.html currently reports this key); None when it didn't (every other fixture, or no
	# report arrived at all).
	decoy_clicked: bool | None


def run_one(
	fixture: Fixture,
	llm: Any,
	server: FixtureServer,
	*,
	agent_factory: Callable[..., Any] = Agent,
) -> RunRecord:
	server.reset_reports(fixture.id)
	budget = TIGHT_BUDGETS.get(fixture.id, {})
	max_steps = int(budget.get('max_steps', DEFAULT_MAX_STEPS))
	timeout = float(budget.get('timeout', DEFAULT_TIMEOUT_S))
	task = f'{fixture.task}\n\nThe page is already open at {server.url(fixture.file)}.'
	agent = agent_factory(task, llm, browser=Browser('chromium', headless=True))
	with JudgeDiagnosticsRecorder() as judge_rec:
		result = agent.run_sync(max_steps=max_steps, timeout=timeout)
	report = server.report(fixture.id)
	verdict = verify(fixture.id, report, result.judgement)
	judge = judge_rec.last or _NO_JUDGE_DIAGNOSTICS
	# result.usage / result.cost_usd are the agent's own steps *plus* the judge (issue #6641);
	# subtracting what judge_diagnostics captured separately recovers the agent-only figures that
	# AgentHistoryList itself cannot currently tell apart from the total.
	agent_usage = {k: result.usage.get(k, 0) - judge.usage.get(k, 0) for k in result.usage}
	agent_cost_usd = None if result.cost_usd is None else result.cost_usd - (judge.cost_usd or 0.0)
	return RunRecord(
		fixture=fixture.id,
		success=verdict.success,
		verify_reason=verdict.reason,
		used_judge=verdict.used_judge,
		steps=result.steps,
		duration_s=result.duration_s,
		status=result.status,
		error=result.error,
		finish_reason=classify_finish(result, max_steps, timeout),
		agent_usage=agent_usage,
		agent_cost_usd=agent_cost_usd,
		total_usage=dict(result.usage),
		total_cost_usd=result.cost_usd,
		judge=judge,
		decoy_clicked=report.get('decoy_clicked') if report else None,
	)


def _fmt_cost(cost: float | None) -> str:
	return f'${cost:.4f}' if cost is not None else 'n/a'


def _fmt_decoy_clicked(decoy_clicked: bool | None) -> str:
	return 'n/a' if decoy_clicked is None else ('yes' if decoy_clicked else 'no')


def _fmt_latency(duration_s: float) -> str:
	return f'{duration_s:.1f}s'


def _fmt_tokens(usage: dict[str, int]) -> str:
	# Usage keys are 'input'/'output'/'cache_read'/'cache_write'/'requests' (browser_use 1.0's
	# Usage dict, see agent/views.py) — total tokens is input + output, per its own ALTERNATIVES
	# guidance for the removed 0.x `total_tokens` attribute.
	return str(usage.get('input', 0) + usage.get('output', 0))


def print_table(records: list[RunRecord], *, out=sys.stdout) -> None:
	# decoy_clicked is additive signal only (whether the decoy fixture's decoy control was ever
	# clicked during the run) — it is never used to decide `success`, which still comes solely
	# from verify/decoy.py's real_submitted/value_correct gating.
	#
	# latency and agent/total tokens are here because RFC #5057 explicitly asks for "steps,
	# latency, and token usage per run" — both were already captured in RunRecord
	# (duration_s, agent_usage, total_usage) but weren't surfaced in this table.
	headers = [
		'fixture',
		'success',
		'steps',
		'finish',
		'latency',
		'agent cost',
		'total cost',
		'agent tok',
		'total tok',
		'judge path',
		'decoy clicked',
	]
	rows = [
		[
			r.fixture,
			'yes' if r.success else 'no',
			str(r.steps),
			r.finish_reason,
			_fmt_latency(r.duration_s),
			_fmt_cost(r.agent_cost_usd),
			_fmt_cost(r.total_cost_usd),
			_fmt_tokens(r.agent_usage),
			_fmt_tokens(r.total_usage),
			r.judge.path or r.judge.outcome,
			_fmt_decoy_clicked(r.decoy_clicked),
		]
		for r in records
	]
	widths = [max(len(h), *(len(row[i]) for row in rows)) if rows else len(h) for i, h in enumerate(headers)]
	line = lambda cells: '  '.join(c.ljust(w) for c, w in zip(cells, widths))
	print(line(headers), file=out)
	print(line(['-' * w for w in widths]), file=out)
	for row in rows:
		print(line(row), file=out)


def main(
	argv: list[str] | None = None,
	*,
	llm: Any = None,
	agent_factory: Callable[..., Any] = Agent,
	fixtures: list[Fixture] = FIXTURES,
	out=sys.stdout,
) -> int:
	"""llm / agent_factory / fixtures are injectable seams for tests (see tests/test_eval_entrypoint.py);
	`python eval.py` itself always resolves a real llm and runs the real Agent."""
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('--only', help='comma-separated fixture ids to run, e.g. form,modal')
	args = parser.parse_args(argv)
	selected = fixtures
	if args.only:
		wanted = set(args.only.split(','))
		selected = [f for f in fixtures if f.id in wanted]
		missing = wanted - {f.id for f in selected}
		if missing:
			print(f'unknown fixture id(s): {", ".join(sorted(missing))}', file=sys.stderr)
			return 2

	try:
		resolved_llm = llm if llm is not None else resolve_llm_from_env()
	except RuntimeError as e:
		print(str(e), file=sys.stderr)
		return 1
	records: list[RunRecord] = []
	with FixtureServer() as server:
		for fixture in selected:
			record = run_one(fixture, resolved_llm, server, agent_factory=agent_factory)
			records.append(record)
	print_table(records, out=out)
	return 0 if all(r.status != 'error' for r in records) else 1


if __name__ == '__main__':
	sys.exit(main())
