"""Deterministic check for fixtures/deep_dom.html: the agent must click the specific button
buried several levels deep in the DOM, not one of the shallower decoy buttons."""

from __future__ import annotations

from typing import Any


def check(report: dict[str, Any] | None) -> bool | None:
	if report is None:
		return None
	if report.get('clicked_decoy'):
		return False  # the last click the page saw was a decoy, not the real target
	return bool(report.get('clicked')) and report.get('target_id') == 'deep-target'
