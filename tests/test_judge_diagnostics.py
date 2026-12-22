"""Tests for judge_diagnostics.py. No network, no provider key: they run browser-use's *real*,
unmodified Agent._judge against a minimal duck-typed stand-in for Agent, with judge_cached /
judge_run themselves monkeypatched to scripted fakes (the same offline-testing idea AGENTS.md
describes for FunctionModel, applied one level up: we fake the judge's own model calls instead of
the agent's)."""

from __future__ import annotations

import pytest
from browser_use.agent import service
from browser_use.agent.judge import Judgement
from browser_use.agent.views import AgentHistoryList
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.usage import RequestUsage

from judge_diagnostics import JudgeDiagnosticsRecorder, UnsupportedBrowserUseVersion


class FakeAgent:
	"""Everything Agent._judge touches on self, nothing it does not."""

	def __init__(self, *, judge: bool = True, agent_built: bool = True, judge_prefix: tuple = ([], None)):
		self.judge = judge
		self.judge_context: str | None = None
		self.sensitive_data: dict = {}
		self.task = 'do the thing'
		self._final_page = None
		self._judge_prefix = judge_prefix
		self._agent = object() if agent_built else None
		self._model_ref = 'openai:gpt-4o-mini'
		self._judge_cost: float | None = None


def _result(steps: int = 3) -> AgentHistoryList:
	usage = {'input': 100, 'output': 50, 'cache_read': 0, 'cache_write': 0, 'requests': 1}
	return AgentHistoryList('completed', 'done', 'done', steps, 1.0, usage, 0.02, None, None, [])


def _judgement(success: bool = True) -> Judgement:
	return Judgement(success=success, description='x', prompt_injection_detected=False, bot_block_or_captcha_detected=False)


def _response(input_tokens: int, output_tokens: int) -> ModelResponse:
	usage = RequestUsage(input_tokens=input_tokens, output_tokens=output_tokens)
	return ModelResponse(parts=[TextPart('ok')], usage=usage, model_name='gpt-4o-mini')


async def test_disabled_when_judge_is_off():
	with JudgeDiagnosticsRecorder() as rec:
		await service.Agent._judge(FakeAgent(judge=False), _result())
	assert rec.last.outcome == 'disabled'
	assert rec.last.path is None
	assert rec.last.usage == {}
	assert rec.last.cost_usd is None


async def test_skipped_when_run_has_no_steps():
	with JudgeDiagnosticsRecorder() as rec:
		await service.Agent._judge(FakeAgent(judge=True), _result(steps=0))
	assert rec.last.outcome == 'skipped'
	assert rec.last.path is None


async def test_cached_path_on_success(monkeypatch):
	history, params = [object()], object()
	fake = FakeAgent(judge_prefix=(history, params))
	response = _response(20, 5)

	async def fake_judge_cached(*args, **kwargs):
		return _judgement(True), [response]

	async def fake_judge_run(*args, **kwargs):
		raise AssertionError('judge_run must not run when judge_cached already succeeded')

	monkeypatch.setattr(service, 'judge_cached', fake_judge_cached)
	monkeypatch.setattr(service, 'judge_run', fake_judge_run)

	result = _result()
	with JudgeDiagnosticsRecorder() as rec:
		await service.Agent._judge(fake, result)

	assert rec.last.outcome == 'succeeded'
	assert rec.last.path == 'cached'
	assert rec.last.usage['input'] == 20
	assert rec.last.usage['output'] == 5
	assert result.judgement is not None and result.judgement.success is True


async def test_separate_path_when_no_cached_prefix(monkeypatch):
	fake = FakeAgent(judge_prefix=([], None))  # empty history: Agent._judge never tries judge_cached at all
	response = _response(80, 30)

	async def fake_judge_cached(*args, **kwargs):
		raise AssertionError('judge_cached must not run with no cached prefix')

	async def fake_judge_run(*args, **kwargs):
		return _judgement(False), [response]

	monkeypatch.setattr(service, 'judge_cached', fake_judge_cached)
	monkeypatch.setattr(service, 'judge_run', fake_judge_run)

	result = _result()
	with JudgeDiagnosticsRecorder() as rec:
		await service.Agent._judge(fake, result)

	assert rec.last.outcome == 'succeeded'  # a judgement was produced, even though success=False
	assert rec.last.path == 'separate'
	assert rec.last.usage['input'] == 80
	assert result.judgement is not None and result.judgement.success is False


async def test_cached_then_separate_path_on_cached_failure(monkeypatch):
	history, params = [object()], object()
	fake = FakeAgent(judge_prefix=(history, params))
	cached_response, separate_response = _response(15, 2), _response(60, 20)

	async def fake_judge_cached(*args, **kwargs):
		return None, [cached_response]  # a tool call / bad schema / error: the caller falls back

	async def fake_judge_run(*args, **kwargs):
		return _judgement(True), [separate_response]

	monkeypatch.setattr(service, 'judge_cached', fake_judge_cached)
	monkeypatch.setattr(service, 'judge_run', fake_judge_run)

	result = _result()
	with JudgeDiagnosticsRecorder() as rec:
		await service.Agent._judge(fake, result)

	assert rec.last.outcome == 'succeeded'
	assert rec.last.path == 'cached_then_separate'
	assert rec.last.usage['input'] == 15 + 60  # both requests counted, as Agent._judge's own merge does
	assert rec.last.usage['output'] == 2 + 20


async def test_failed_when_both_paths_fail(monkeypatch):
	fake = FakeAgent(judge_prefix=([], None))

	async def fake_judge_run(*args, **kwargs):
		return None, []

	monkeypatch.setattr(service, 'judge_run', fake_judge_run)

	result = _result()
	with JudgeDiagnosticsRecorder() as rec:
		await service.Agent._judge(fake, result)

	assert rec.last.outcome == 'failed'
	assert result.judgement is None


async def test_non_invasive_merge_matches_unwrapped_judge(monkeypatch):
	"""The shim must not change what Agent._judge does to result.usage / result.cost_usd /
	result.judgement: run the identical scenario with and without the recorder and compare."""
	history, params = [object()], object()
	response = _response(40, 10)

	async def fake_judge_cached(*args, **kwargs):
		return _judgement(True), [response]

	monkeypatch.setattr(service, 'judge_cached', fake_judge_cached)

	baseline = _result()
	await service.Agent._judge(FakeAgent(judge_prefix=(history, params)), baseline)

	instrumented = _result()
	with JudgeDiagnosticsRecorder():
		await service.Agent._judge(FakeAgent(judge_prefix=(history, params)), instrumented)

	assert instrumented.usage == baseline.usage
	assert instrumented.cost_usd == baseline.cost_usd
	assert instrumented.judgement is not None and baseline.judgement is not None
	assert instrumented.judgement.success == baseline.judgement.success


async def test_stop_restores_the_original_method():
	original = service.Agent._judge
	rec = JudgeDiagnosticsRecorder()
	rec.start()
	assert service.Agent._judge is not original
	rec.stop()
	assert service.Agent._judge is original


async def test_double_start_raises():
	rec = JudgeDiagnosticsRecorder()
	rec.start()
	try:
		with pytest.raises(RuntimeError):
			rec.start()
	finally:
		rec.stop()


def test_start_refuses_an_unrecognized_browser_use_version(monkeypatch):
	import browser_use

	monkeypatch.setattr(browser_use, '__version__', '2.3.0', raising=False)
	rec = JudgeDiagnosticsRecorder()
	with pytest.raises(UnsupportedBrowserUseVersion, match='2.3.0'):
		rec.start()
	assert rec._original_judge is None  # must not have patched anything before raising


def test_check_browser_use_version_refuses_a_missing_version_string(monkeypatch):
	import judge_diagnostics
	from judge_diagnostics import _check_browser_use_version

	class _FakeModule:
		pass  # no __version__ at all; exercises the getattr(..., None) branch directly

	monkeypatch.setattr(
		judge_diagnostics.importlib, 'import_module', lambda name: _FakeModule() if name == 'browser_use' else None
	)
	with pytest.raises(UnsupportedBrowserUseVersion, match='__version__'):
		_check_browser_use_version()
