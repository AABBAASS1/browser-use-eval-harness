"""Regression test for the form fixture: verify.verify('form', ...) must require an exact match
on both fields, and must not call the judge once a report has arrived either way."""

from __future__ import annotations

from verify import verify


def test_exact_match_succeeds_without_a_judge():
	report = {'submitted': True, 'name_value': 'Ada Lovelace', 'email_value': 'ada@example.com',
			  'name_matches': True, 'email_matches': True, 'success': True}
	result = verify('form', report, judgement=None)
	assert result.success is True
	assert result.used_judge is False
	assert result.outcome == 'pass'


def test_wrong_value_fails_without_a_judge():
	report = {'submitted': True, 'name_value': 'A. Lovelace', 'email_value': 'ada@example.com',
			  'name_matches': False, 'email_matches': True, 'success': False}
	result = verify('form', report, judgement=None)
	assert result.success is False
	assert result.used_judge is False
	assert result.outcome == 'fail'


def test_never_submitted_is_an_infra_error_not_judge_decided():
	# Even a judge that says "success" must not override a missing report: trusting a
	# screenshot-based verdict over absent ground truth is exactly what this harness's decoy
	# fixture exists to show is unsafe. See verify/base.py's module docstring.
	result = verify('form', None, judgement=_judgement(success=True))
	assert result.success is False
	assert result.used_judge is False
	assert result.outcome == 'infra_error'


class _judgement:
	def __init__(self, success: bool) -> None:
		self.success = success
