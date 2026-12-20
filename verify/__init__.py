"""Deterministic-first verifiers, one module per fixture, plus `verify()` (base.py), the
dispatcher that only falls back to an LLM judge when a deterministic check cannot settle a run."""

from __future__ import annotations

from verify.base import VerifyResult, verify

__all__ = ['VerifyResult', 'verify']
