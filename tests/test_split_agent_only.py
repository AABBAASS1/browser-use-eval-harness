"""Regression tests for eval.split_agent_only(): the agent-only usage/cost figures must never be
reported as a precise number when the judge's own contribution to the total is not actually
known. This is the fix for a real bug: `judge.cost_usd or 0.0` previously treated "the shim failed
to capture the judge's cost" the same as "the judge contributed zero", silently reporting the
agent-only cost as equal to the total when part of that total was really an unrecovered judge
cost."""

from __future__ import annotations

import pytest

from eval import split_agent_only
from judge_diagnostics import JudgeDiagnostics

_USAGE = {'input': 100, 'output': 50, 'cache_read': 0, 'cache_write': 0, 'requests': 2}


def test_disabled_judge_contributed_provably_zero():
	judge = JudgeDiagnostics(outcome='disabled', path=None, usage={}, cost_usd=None)
	agent_usage, agent_cost = split_agent_only(_USAGE, 0.01, judge)
	assert agent_usage == _USAGE
	assert agent_cost == 0.01


def test_skipped_judge_contributed_provably_zero():
	judge = JudgeDiagnostics(outcome='skipped', path=None, usage={}, cost_usd=None)
	agent_usage, agent_cost = split_agent_only(_USAGE, 0.01, judge)
	assert agent_usage == _USAGE
	assert agent_cost == 0.01


def test_succeeded_judge_with_known_cost_is_subtracted():
	judge = JudgeDiagnostics(outcome='succeeded', path='cached', usage={'input': 10, 'output': 2}, cost_usd=0.002)
	agent_usage, agent_cost = split_agent_only(_USAGE, 0.012, judge)
	assert agent_usage == {'input': 90, 'output': 48, 'cache_read': 0, 'cache_write': 0, 'requests': 2}
	assert agent_cost == pytest.approx(0.01)


def test_succeeded_judge_with_unknown_cost_is_reported_as_unknown_not_zero():
	# The bug this guards against: outcome='succeeded' means the judge definitely ran and its
	# cost is baked into the total, but cost_usd is None here (the shim failed to capture it) —
	# the correct answer is "unknown", not "equal to the total".
	judge = JudgeDiagnostics(outcome='succeeded', path=None, usage={}, cost_usd=None)
	agent_usage, agent_cost = split_agent_only(_USAGE, 0.01, judge)
	assert agent_usage is None
	assert agent_cost is None


def test_failed_judge_with_unknown_cost_is_also_unknown():
	judge = JudgeDiagnostics(outcome='failed', path=None, usage={}, cost_usd=None)
	agent_usage, agent_cost = split_agent_only(_USAGE, 0.01, judge)
	assert agent_usage is None
	assert agent_cost is None


def test_total_cost_none_propagates_as_none_when_judge_contribution_is_known():
	judge = JudgeDiagnostics(outcome='disabled', path=None, usage={}, cost_usd=None)
	_, agent_cost = split_agent_only(_USAGE, None, judge)
	assert agent_cost is None
