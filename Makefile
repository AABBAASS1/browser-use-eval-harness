.PHONY: install test eval lint

install:
	uv sync

test:
	uv run pytest

# Runs all 5 fixtures against a real browser-use Agent and a real LLM. Needs one of
# OPENAI_API_KEY / ANTHROPIC_API_KEY / GOOGLE_API_KEY (or GEMINI_API_KEY) set — see .env.example.
eval:
	uv run python eval.py

lint:
	uv run ruff check .
