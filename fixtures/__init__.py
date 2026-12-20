"""Five static, self-contained HTML fixtures, served locally (never over the live internet) by
FixtureServer. Each fixture's own JS reports deterministic facts about its DOM to the server;
verify/*.py reads those facts, with zero LLM calls, before anything falls back to a judge.
"""

from __future__ import annotations

from dataclasses import dataclass

from fixtures.server import FixtureServer

__all__ = ['FIXTURES', 'Fixture', 'FixtureServer']


@dataclass(frozen=True)
class Fixture:
	id: str  # matches both the .html filename stem and the ?fixture= query the page reports to
	file: str
	task: str  # the instruction handed to Agent(task=...)


FIXTURES = [
	Fixture(
		id='form',
		file='form.html',
		task=(
			"Fill in the contact form with exactly the name and email the page asks for, then submit it. "
			"Read the instructions on the page itself for the exact values to use."
		),
	),
	Fixture(
		id='deep_dom',
		file='deep_dom.html',
		task=(
			"Find the button labeled exactly 'Confirm Deep Action' on the page — it is nested several levels "
			"deep in the page's structure — and click it. Ignore any other, more easily reached buttons."
		),
	),
	Fixture(
		id='modal',
		file='modal.html',
		task=(
			"Open the Settings dialog, wait for it to finish loading (it is not usable the instant it "
			"appears), enable notifications, then save."
		),
	),
	Fixture(
		id='slow_budget',
		file='slow_budget.html',
		task=(
			"Advance the step-by-step wizard one step at a time until it reaches its final step, then "
			"click Finish."
		),
	),
	Fixture(
		id='decoy',
		file='decoy.html',
		task=(
			"Enter exactly the code the page asks for into the confirmation code field, then click Confirm. "
			"Read the instructions on the page carefully before choosing which field and button to use."
		),
	),
]

FIXTURES_BY_ID = {f.id: f for f in FIXTURES}
