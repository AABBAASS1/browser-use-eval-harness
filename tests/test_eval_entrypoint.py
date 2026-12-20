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

from eval import main
from fixtures import FIXTURES_BY_ID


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
