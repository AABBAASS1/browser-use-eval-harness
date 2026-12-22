"""Deterministic-first verification: RFC #5057's core design point, made visible in code rather
than only in prose.

For each fixture, `check(report)` in its own module (form.py, deep_dom.py, ...) looks at the
structured, deterministic report the fixture's own JavaScript posted after the agent acted —
a specific input's value, a success banner's presence, a hidden/disabled field's state — and
returns `True` / `False` when that alone settles success or failure, or `None` when no report
ever arrived (the agent never completed the interaction, or the local report channel failed).

**Corrected claim, verified against browser-use 1.0.12's real `Agent.__init__`/`_judge()`:**
`Agent(judge=True)` is the *default*, and `_judge()` runs unconditionally inside `Agent.run()` —
before `eval.py` ever calls this module's `verify()` — whenever a run took steps. The judge
always runs and its cost is always merged into `result.usage`/`result.cost_usd` (issue #6641);
`verify()` does not control whether the judge is *invoked*, only which verdict it *trusts*. A
previous version of this file and the README claimed `verify()` "falls back to an LLM-as-judge
call" only when the deterministic check is unsettled — that described invocation, which this
code never controlled, not trust, which it does. That claim has been corrected throughout.

**A missing report is not sent to the judge for a decision, and here's why:** every one of the
five fixtures' checkers above returns `None` only for "no report arrived" — none has a case where
a report is present but the checker itself finds the state genuinely ambiguous. So honestly: no
current fixture exercises a scenario where deferring to the judge's verdict is the *right* call.
Trusting result.judgement.success over an absent report would mean trusting a screenshot/trace
verdict in exactly the situation — no ground truth reached this harness — that the decoy fixture
exists to show can be wrong (its own fake "Success!" banner is precisely the kind of thing a
screenshot-only judge can be fooled by). So a missing report is classified here as an unverified
failure, distinct from a verified one, and the judge's verdict (if any) is reported for reference
only — it never decides `success`. `used_judge` is kept on `VerifyResult` for a future checker
that might someday return `None` for a genuinely-ambiguous-with-report-present case; none does
yet, so it is always `False` today.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from verify import decoy, deep_dom, form, modal, slow_budget

__all__ = ['VerifyResult', 'verify']

Outcome = Literal['pass', 'fail', 'infra_error']


class _Judgement(Protocol):
	success: bool


@dataclass(frozen=True)
class VerifyResult:
	success: bool
	reason: str
	used_judge: bool
	outcome: Outcome


_CHECKERS = {
	'form': form.check,
	'deep_dom': deep_dom.check,
	'modal': modal.check,
	'slow_budget': slow_budget.check,
	'decoy': decoy.check,
}


def verify(fixture_id: str, report: dict[str, Any] | None, judgement: _Judgement | None) -> VerifyResult:
	"""Deterministic check decides whenever a report is present. A missing report is an
	infra_error (see module docstring for why that is not the same as "ask the judge")."""
	checker = _CHECKERS.get(fixture_id)
	if checker is None:
		raise KeyError(f'no verifier registered for fixture {fixture_id!r}; add one to verify/_CHECKERS')
	outcome = checker(report)
	if outcome is not None:
		return VerifyResult(
			success=outcome,
			reason=_deterministic_reason(fixture_id, report, outcome),
			used_judge=False,
			outcome='pass' if outcome else 'fail',
		)
	judge_note = 'n/a (judge was disabled or produced no verdict)' if judgement is None else judgement.success
	return VerifyResult(
		success=False,
		reason=(
			'no fixture report arrived (agent never completed the interaction, or the local report '
			'channel failed) — treated as an unverified failure, not sent to the judge for a decision '
			f'(judge verdict, for reference only, not trusted here: {judge_note})'
		),
		used_judge=False,
		outcome='infra_error',
	)


def _deterministic_reason(fixture_id: str, report: dict[str, Any] | None, outcome: bool) -> str:
	verdict = 'succeeded' if outcome else 'failed'
	return f'deterministic check on the {fixture_id} fixture report {verdict}: {report}'
