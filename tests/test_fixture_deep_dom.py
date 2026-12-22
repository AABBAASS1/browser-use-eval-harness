"""Regression test for the deep_dom fixture: only the buried #deep-target button counts; the
shallow decoy buttons must not pass, even though they also post a report."""

from __future__ import annotations

from verify import verify


def test_clicking_the_real_target_succeeds():
	report = {'clicked': True, 'target_id': 'deep-target'}
	assert verify('deep_dom', report, judgement=None).success is True


def test_clicking_a_decoy_fails():
	report = {'clicked_decoy': 'decoy-mid'}
	assert verify('deep_dom', report, judgement=None).success is False


def test_no_report_is_an_infra_error_even_if_the_judge_says_success():
	class Judgement:
		success = True

	result = verify('deep_dom', None, judgement=Judgement())
	assert result.success is False
	assert result.used_judge is False
	assert result.outcome == 'infra_error'
