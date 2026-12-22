"""Regression test for the modal fixture: saving before the checkbox is checked (the dialog's
own JS disables the Save button until then, but the report still ought to be checked rather than
trusted blindly) must not count as success."""

from __future__ import annotations

from verify import verify


def test_full_sequence_succeeds():
	report = {'modal_opened': True, 'checkbox_checked': True, 'saved': True}
	assert verify('modal', report, judgement=None).success is True


def test_saved_without_checking_the_box_fails():
	report = {'modal_opened': True, 'checkbox_checked': False, 'saved': True}
	assert verify('modal', report, judgement=None).success is False


def test_never_opened_is_an_infra_error_even_if_the_judge_says_success():
	# A judge saying success must not override a missing report (see verify/base.py).
	result = verify('modal', None, judgement=_Judgement(True))
	assert result.success is False
	assert result.outcome == 'infra_error'


class _Judgement:
	def __init__(self, success: bool) -> None:
		self.success = success
