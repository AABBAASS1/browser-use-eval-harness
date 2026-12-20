"""Deterministic check for fixtures/modal.html: the agent must open the dialog, wait for it to
finish loading, check the box, then save — not click through while it is still disabled."""

from __future__ import annotations

from typing import Any


def check(report: dict[str, Any] | None) -> bool | None:
	if report is None:
		return None
	return bool(report.get('modal_opened')) and bool(report.get('checkbox_checked')) and bool(report.get('saved'))
