# TradeEngine — Active Checklist

Historical logs archived at `docs/archive/TODO_archive.md`.

## Iteration 61: Agent Overhaul & Full-Stack Prune (Completed)
- [x] Backup SQLite DB and purge Trade #49 anomaly (`data/backups/tradeengine_pre_cleanup.db`)
- [x] Prune Hyperliquid, Discord Interactive Bot, `tradelocal.db`, and legacy clutter
- [x] Consolidate `.agents/skills/` to 5 lean TradeLocal skills + global delegation
- [x] Fix P0 All-Perp Stage 0-2 wiring (`refresh_exchange_info`, `MarketScreener`, `DataFetcher.update_watchlist`)
- [x] Upgrade 5 Trading Agents to Hybrid 1-LLM-call Council + wire Sniper `POST_ONLY`/`LIMIT`
- [x] Align `$10-$150` micro-capital parameters (`BREAKEVEN_R_MULT=0.85`, `TRAILING_STOP_R_MULT=1.5`)
- [x] Implement real OHLCV 15m Backtester (`POST /api/v1/backtest/run`) + `GET /api/v1/trades/audit`
- [x] Modularize Next.js frontend tabs + smart WS-aware polling
- [x] Configure `.github/workflows/ci.yml`, sync docs, verify all suites, and initialize local Git
