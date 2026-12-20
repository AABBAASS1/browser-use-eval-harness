"""Deterministic check for fixtures/form.html: the agent must fill the form with exactly the
name and email the page asked for and submit it."""

from __future__ import annotations

from typing import Any


def check(report: dict[str, Any] | None) -> bool | None:
	if report is None:
		return None
	if not report.get('submitted'):
		return False
	return bool(report.get('name_matches')) and bool(report.get('email_matches'))
