"""Deterministic check for fixtures/decoy.html: the adversarial fixture. Its disabled decoy field
and "Submit" button produce a fake success banner that a screenshot- or text-only judge could be
fooled by; this check never looks at the banner. It reads only the ground-truth fields the page's
JS reports about its own DOM (which button actually fired, what the real field actually held),
which is exactly RFC #5057's "deterministic verification first" thesis: the harness does not
trust presentation, only state."""

from __future__ import annotations

from typing import Any


def check(report: dict[str, Any] | None) -> bool | None:
	if report is None:
		return None
	return bool(report.get('real_submitted')) and bool(report.get('value_correct'))
