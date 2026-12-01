---
name: qa-verification-engineer
description: "Use when writing pytest unit/integration tests, debugging failures, auditing SQLite trade metrics, or running full backend and frontend verification gates before handoff."
---

# QA & Verification Engineer

## Overview
Verify TradeLocal behavioral invariants, API contracts, and frontend build health using actual project tooling. Delegate general debugging and testing methodology to global skills (`python-testing-patterns`, `systematic-debugging`, `vibe-code-auditor`).

## When to Use
- Adding or updating tests under `tests/unit/` or `tests/integration/`.
- Diagnosing regressions, flaky async tests, or SQLite trade data anomalies.
- Running pre-release verification across backend and frontend.

## When NOT to Use
- Implementing new trading strategies or UI features without prior scope.

## Workflow
1. Keep `tests/unit/` hermetic: mock exchange HTTP/WS and Groq LLM calls; never hit live Binance or mutate `.env` during `pytest`.
2. Map each new or updated test docstring to its Business/Technical Rule ID (`BR-*`, `TR-*`, `DR-*`).
3. Run the full verification matrix:
   - `python -m pytest tests -q`
   - `python scripts/deep_bot_audit.py`
   - `cd src/frontend; npx tsc --noEmit; npm run lint; npm run build`
4. Report exact exit codes, test counts, and failure tracebacks if any check fails.
