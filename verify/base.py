"""Deterministic-first verification: RFC #5057's core design point, made visible in code rather
than only in prose.

For each fixture, `check(report)` in its own module (form.py, deep_dom.py, ...) looks at the
structured, deterministic report the fixture's own JavaScript posted after the agent acted —
a specific input's value, a success banner's presence, a hidden/disabled field's state — and
returns:

	True / False   the deterministic check alone settles success or failure. No LLM is called.
	None           the deterministic check cannot settle it (typically: the fixture never
	               received a report at all, so the harness genuinely does not know what
	               happened). Only then does `verify()` fall back to an LLM-as-judge call.

The fallback reuses browser-use's own built-in judge (Agent(judge=True), the default) rather than
issuing a second, separate LLM call from the harness: result.judgement.success is already the
verdict of an LLM that saw the full trace and the final screenshot. Deterministic verification
still runs first and still decides the outcome whenever it can — the judge is only ever consulted
for the cases the deterministic check could not settle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from verify import decoy, deep_dom, form, modal, slow_budget

__all__ = ['VerifyResult', 'verify']


class _Judgement(Protocol):
	success: bool


@dataclass(frozen=True)
class VerifyResult:
	success: bool
	reason: str
	used_judge: bool


_CHECKERS = {
	'form': form.check,
	'deep_dom': deep_dom.check,
	'modal': modal.check,
	'slow_budget': slow_budget.check,
	'decoy': decoy.check,
}


def verify(fixture_id: str, report: dict[str, Any] | None, judgement: _Judgement | None) -> VerifyResult:
	"""Deterministic check first; an LLM judge only when that check returns None (unsettled)."""
	checker = _CHECKERS.get(fixture_id)
	if checker is None:
		raise KeyError(f'no verifier registered for fixture {fixture_id!r}; add one to verify/_CHECKERS')
	outcome = checker(report)
	if outcome is not None:
		return VerifyResult(success=outcome, reason=_deterministic_reason(fixture_id, report, outcome), used_judge=False)
	if judgement is None:
		return VerifyResult(
			success=False,
			reason='no fixture report arrived and no judge verdict is available; treating as failed',
			used_judge=False,
		)
	return VerifyResult(
		success=bool(judgement.success),
		reason=f'deterministic check unsettled (no fixture report); fell back to the judge: success={judgement.success}',
		used_judge=True,
	)


def _deterministic_reason(fixture_id: str, report: dict[str, Any] | None, outcome: bool) -> str:
	verdict = 'succeeded' if outcome else 'failed'
	return f'deterministic check on the {fixture_id} fixture report {verdict}: {report}'
