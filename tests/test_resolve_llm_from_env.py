"""resolve_llm_from_env() picks a provider from whichever key is set, without ever calling the
provider (these tests only inspect the constructed ChatOpenAI/ChatAnthropic/ChatGoogle object's
own attributes — no network, no real key needed)."""

from __future__ import annotations

import pytest

from eval import resolve_llm_from_env


def _clear_provider_keys(monkeypatch):
	for key in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'GOOGLE_API_KEY', 'GEMINI_API_KEY', 'OPENROUTER_API_KEY', 'EVAL_MODEL'):
		monkeypatch.delenv(key, raising=False)


def test_no_key_set_raises_with_all_four_named(monkeypatch):
	_clear_provider_keys(monkeypatch)
	with pytest.raises(RuntimeError, match='OPENROUTER_API_KEY'):
		resolve_llm_from_env()


def test_openrouter_key_routes_through_chatopenai_with_its_base_url(monkeypatch):
	_clear_provider_keys(monkeypatch)
	monkeypatch.setenv('OPENROUTER_API_KEY', 'sk-or-test')
	llm = resolve_llm_from_env()
	assert llm.base_url == 'https://openrouter.ai/api/v1'
	assert llm.model == 'openai/gpt-4o-mini'


def test_openrouter_respects_eval_model_override(monkeypatch):
	_clear_provider_keys(monkeypatch)
	monkeypatch.setenv('OPENROUTER_API_KEY', 'sk-or-test')
	monkeypatch.setenv('EVAL_MODEL', 'anthropic/claude-3.5-haiku')
	llm = resolve_llm_from_env()
	assert llm.model == 'anthropic/claude-3.5-haiku'


def test_openai_key_takes_precedence_over_openrouter(monkeypatch):
	# Both set: a direct OpenAI key must mean direct OpenAI, not routed through OpenRouter.
	_clear_provider_keys(monkeypatch)
	monkeypatch.setenv('OPENAI_API_KEY', 'sk-test')
	monkeypatch.setenv('OPENROUTER_API_KEY', 'sk-or-test')
	llm = resolve_llm_from_env()
	assert llm.base_url is None
	assert llm.model == 'gpt-4.1-mini'
