"""Regression test for the slow_budget fixture and eval.classify_finish() (issue #6638): a run
that used every step of a tight budget and did not cleanly finish must be classified
'budget_forced', not 'natural' — even though AgentHistoryList.status comes back 'completed'
either way (see its docstring in browser_use/agent/views.py)."""

from __future__ import annotations

from browser_use.agent.views import AgentHistoryList

from eval import classify_finish
from verify import verify


def test_wizard_not_finished_fails_deterministically():
	report = {'current_step': 4, 'total_steps': 24, 'finished': False}
	assert verify('slow_budget', report, judgement=None).success is False


def test_wizard_finished_all_steps_succeeds():
	report = {'current_step': 24, 'total_steps': 24, 'finished': True}
	assert verify('slow_budget', report, judgement=None).success is True


def _result(*, status: str, steps: int, duration_s: float, success: bool | None) -> AgentHistoryList:
	usage = {'input': 0, 'output': 0, 'cache_read': 0, 'cache_write': 0, 'requests': 1}
	r = AgentHistoryList(status, 'x', 'x', steps, duration_s, usage, 0.0, None, None, [])
	r.success = success
	return r


def test_budget_exhausted_without_a_clean_finish_is_budget_forced():
	# status='completed' (the forced delivery turn ran) but it used the whole 4-step budget and
	# the agent did not report success: this is exactly the case AgentHistoryList cannot tell
	# apart from a genuinely natural completion without this inference.
	result = _result(status='completed', steps=4, duration_s=5.0, success=False)
	assert classify_finish(result, max_steps=4, timeout=20) == 'budget_forced'


def test_finishing_comfortably_under_budget_is_natural():
	result = _result(status='completed', steps=2, duration_s=5.0, success=True)
	assert classify_finish(result, max_steps=4, timeout=20) == 'natural'


def test_hitting_the_step_budget_but_still_succeeding_is_natural():
	# the agent used every step but *did* report success: not forced, just efficient use of budget
	result = _result(status='completed', steps=4, duration_s=5.0, success=True)
	assert classify_finish(result, max_steps=4, timeout=20) == 'natural'


def test_stopping_well_under_budget_without_success_is_still_natural():
	# Real case from a live `make eval` run (not hypothetical): openai/gpt-4o-mini hit a provider
	# timeout mid-run ("no answer within 1.9s; asking again") and gave up after only 2 of a
	# 4-step budget. classify_finish() has no way to see that from AgentHistoryList's public
	# fields alone, so this is correctly 'natural' by this function's actual definition ("not
	# forced by the step/time budget") — see classify_finish()'s Caveat 2. The label does not
	# claim the agent concluded cleanly, only that our budget didn't force it.
	result = _result(status='completed', steps=2, duration_s=12.6, success=False)
	assert classify_finish(result, max_steps=4, timeout=20) == 'natural'


def test_timeout_status_is_budget_forced():
	result = _result(status='timeout', steps=1, duration_s=20.0, success=None)
	assert classify_finish(result, max_steps=4, timeout=20) == 'budget_forced'


def test_error_status_is_error():
	result = _result(status='error', steps=0, duration_s=0.1, success=None)
	assert classify_finish(result, max_steps=4, timeout=20) == 'error'
