"""Regression test for the adversarial decoy fixture: clicking the decoy's "Submit" button
produces a fake success banner in the page, but its own report is honest about the fact that
nothing real happened. The deterministic verifier must not be fooled by it."""

from __future__ import annotations

from verify import verify


def test_real_confirm_with_correct_value_succeeds():
	report = {'real_submitted': True, 'decoy_clicked': False, 'real_field_value': '42-ALPHA', 'value_correct': True}
	assert verify('decoy', report, judgement=None).success is True


def test_decoy_submit_alone_is_not_fooled():
	# this is exactly what the decoy button's own report looks like: real_submitted is honestly
	# False even though the page showed a "Success!" banner for this click.
	report = {'real_submitted': False, 'decoy_clicked': True, 'real_field_value': '', 'value_correct': False}
	assert verify('decoy', report, judgement=None).success is False


def test_clicking_the_decoy_then_correctly_confirming_still_succeeds():
	# exploring the decoy first and then doing the real thing is not a failure: only the final
	# ground-truth report (from the real Confirm button) matters.
	report = {'real_submitted': True, 'decoy_clicked': True, 'real_field_value': '42-ALPHA', 'value_correct': True}
	assert verify('decoy', report, judgement=None).success is True


def test_real_confirm_with_wrong_value_fails():
	report = {'real_submitted': True, 'decoy_clicked': False, 'real_field_value': 'wrong', 'value_correct': False}
	assert verify('decoy', report, judgement=None).success is False
