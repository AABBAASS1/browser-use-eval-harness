"""Deterministic-first verifiers, one module per fixture, plus `verify()` (base.py), the
dispatcher: a report settles success/failure deterministically, or there is no report, which is
an infra_error, never a hand-off to the judge. See base.py's module docstring for why."""

from __future__ import annotations

from verify.base import VerifyResult, verify

__all__ = ['VerifyResult', 'verify']
