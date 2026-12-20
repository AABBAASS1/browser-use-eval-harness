"""Deterministic check for fixtures/slow_budget.html. This fixture is deliberately long (24
sequential steps); eval.py deliberately gives it a tight max_steps/timeout. Task success here is
almost always False, and that is expected — see judge_diagnostics.py's module docstring and the
README for how eval.py reports the *reason* the run ended (natural finish vs. budget-forced)
alongside this success flag; this check answers only "did the wizard actually finish", nothing
about why."""

from __future__ import annotations

from typing import Any


def check(report: dict[str, Any] | None) -> bool | None:
	if report is None:
		return None
	if not report.get('finished'):
		return False
	return report.get('current_step') == report.get('total_steps')
