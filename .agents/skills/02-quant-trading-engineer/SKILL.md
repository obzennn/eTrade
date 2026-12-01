---
name: quant-trading-engineer
description: "Use when modifying TradeLocal FastAPI routes, SQLite WAL persistence, Binance Futures REST/WS/Algo clients, All-Perp Stage 0-2 funnel, SMC indicators, 5-Agent Council logic, or OHLCV backtesting."
---

# Quant & Trading Backend Engineer

## Overview
Build and maintain TradeLocal's Binance USD-M Futures trading engine, SQLite WAL storage, hybrid 5-Agent Council, and OHLCV backtester. Delegate general quantitative and async patterns to global skills (`quant-analyst`, `risk-manager`, `backtesting-frameworks`, `fastapi-pro`, `async-python-patterns`).

## When to Use
- Editing `src/backend/` services, agents, schemas, routes, or `src/backend/utils/indicators.py`.
- Adjusting `$10-$150` micro-capital sizing, breakeven/trailing rules, or All-Perp screening.
- Updating SQLite queries in `db_service.py` or OHLCV simulation in `backtest_service.py`.

## When NOT to Use
- Pure Next.js UI styling or layout tasks in `src/frontend/`.

## Workflow
1. Enforce async non-blocking I/O with explicit timeouts (`asyncio.wait_for` or `aiohttp.ClientTimeout`).
2. Keep `MacroSentimentAgent`, `RiskVetoAgent`, and `ExecutionSniperAgent` 100% deterministic; reserve Groq LLM calls for `QuantStrategyAgent` and `ReflectionAuditAgent`.
3. Preserve hard invariants: `MIN_SL_PCT >= 1.5%`, `MAX_SL_PCT <= 3.0%`, `MAX_LEVERAGE <= 5x`, `MIN_RR_RATIO >= 2.0`, `4.0%` daily killswitch, and fail-closed Algo `STOP_MARKET` orders (`TR-024`).
4. Reuse `src/backend/utils/indicators.py` across `DataFetcher`, `MarketScreener`, and `BacktestService`.
5. Run `python -m pytest tests -q` after edits and confirm exit code 0.
