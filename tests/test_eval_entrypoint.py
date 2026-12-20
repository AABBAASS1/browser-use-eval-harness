"""`main()` is the thing `make eval` runs. These tests inject a fake agent and a fake llm — seams
main() exposes for exactly this purpose — so the CLI wiring (argument parsing, starting the
fixture server, calling verify(), printing the table, the exit code) is exercised end to end
without a browser, a real Agent, or a provider key. They do not test browser-use's own agent
loop; browser-use has its own test suite for that (see the README for the one thing this
harness's own tests do not cover end-to-end: a real, live Agent.run() against a fixture)."""

from __future__ import annotations

import io
from typing import ClassVar

from browser_use.agent.views import AgentHistoryList

from eval import main, print_table, run_one
from fixtures import FIXTURES_BY_ID, FixtureServer


class FakeAgent:
	"""Stands in for browser_use.Agent: same constructor shape, same run_sync() shape, no browser."""

	instances: ClassVar[list[FakeAgent]] = []

	def __init__(self, task, llm, *, browser=None):
		self.task, self.llm, self.browser = task, llm, browser
		FakeAgent.instances.append(self)

	def run_sync(self, max_steps: int, timeout: float) -> AgentHistoryList:
		usage = {'input': 10, 'output': 5, 'cache_read': 0, 'cache_write': 0, 'requests': 1}
		return AgentHistoryList('completed', 'done', 'done', 2, 1.0, usage, 0.001, None, None, [])


def test_main_runs_end_to_end_without_a_browser_or_a_key(monkeypatch):
	FakeAgent.instances.clear()
	out = io.StringIO()
	exit_code = main(
		[],
		llm=object(),  # never touched by FakeAgent beyond storing it
		agent_factory=FakeAgent,
		fixtures=[FIXTURES_BY_ID['form']],
		out=out,
	)
	assert exit_code == 0
	assert len(FakeAgent.instances) == 1
	table = out.getvalue()
	assert 'form' in table
	assert 'natural' in table  # status='completed', well under the default budget, no judge verdict


def test_only_filters_to_the_requested_fixtures():
	FakeAgent.instances.clear()
	out = io.StringIO()
	exit_code = main(
		['--only', 'form,modal'],
		llm=object(),
		agent_factory=FakeAgent,
		out=out,
	)
	assert exit_code == 0
	assert {a.task.split('\n', 1)[0] for a in FakeAgent.instances} == {
		FIXTURES_BY_ID['form'].task,
		FIXTURES_BY_ID['modal'].task,
	}


def test_unknown_fixture_id_in_only_fails_fast():
	out = io.StringIO()
	exit_code = main(['--only', 'not-a-real-fixture'], llm=object(), agent_factory=FakeAgent, out=out)
	assert exit_code == 2


# --- decoy_clicked surfacing (additive signal, never a pass/fail gate) ---------------------
#
# decoy_clicked is reported as part of the decoy fixture's own report payload (see
# fixtures/decoy.html and tests/test_fixture_decoy.py); these tests prove run_one()/print_table()
# surface it without touching verify/decoy.py's real_submitted/value_correct gating.


def test_run_one_surfaces_decoy_clicked_from_the_fixture_report():
	usage = {'input': 10, 'output': 5, 'cache_read': 0, 'cache_write': 0, 'requests': 1}

	def agent_factory(task, llm, *, browser=None):
		class _Agent:
			def run_sync(self, max_steps, timeout):
				# Simulates what the real decoy.html JS does over HTTP mid-run: it reports that
				# the decoy control was clicked, but the real submission still succeeded.
				server._record(
					'decoy',
					{'real_submitted': True, 'decoy_clicked': True, 'real_field_value': 'X', 'value_correct': True},
				)
				return AgentHistoryList('completed', 'done', 'done', 2, 1.0, usage, 0.001, None, None, [])

		return _Agent()

	with FixtureServer() as server:
		record = run_one(FIXTURES_BY_ID['decoy'], object(), server, agent_factory=agent_factory)

	assert record.decoy_clicked is True
	assert record.success is True  # gating is untouched: still driven by real_submitted/value_correct


def test_run_one_reports_decoy_clicked_as_none_when_absent():
	FakeAgent.instances.clear()
	with FixtureServer() as server:
		record = run_one(FIXTURES_BY_ID['form'], object(), server, agent_factory=FakeAgent)
	assert record.decoy_clicked is None


def test_print_table_includes_a_decoy_clicked_column():
	FakeAgent.instances.clear()
	out = io.StringIO()
	with FixtureServer() as server:
		record = run_one(FIXTURES_BY_ID['form'], object(), server, agent_factory=FakeAgent)
	print_table([record], out=out)
	table = out.getvalue()
	assert 'decoy clicked' in table
	assert 'n/a' in table  # form's report never sets decoy_clicked
