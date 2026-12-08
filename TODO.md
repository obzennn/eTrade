# eTrade — Active Checklist

Historical logs archived at `docs/archive/TODO_archive.md`.

## Iteration 64: EGM 4-Bucket Hardening, `/ponytail` Prune & GitHub Release Prep (`v1.1.0`) (Completed)
- [x] `BF-01`–`BF-05` (`PM-056`): Verified entry fill polling (`Option A`), atomic SL ratchet (`cancel_algo_order`), fail-closed pre-flight balance/ban checks, Close-Before-Cancel atomic exit, and `TR-024` SSOT settlement
- [x] `BF-06`–`BF-11` (`PM-057`): Serialized symbol switching & multi-pair monitoring, `_watchlist_dirty` throttle fix, directional SMC scoring + `BR-024` priority, `qty`-capped `userTrades` PnL reconciliation, loop-safe off-loop SQLite + killswitch persistence, and WS hook hardening
- [x] `ADJ-01`–`ADJ-04`: Decoupled `is_asia_defense` (`00:00–06:00 UTC`), aligned `RiskVetoAgent` `qty_precision` & `XRP` fallback step, synced `StandardErrorResponse` + `realized_pnl` contracts, and fixed UTC midnight rollover order
- [x] `PRN-01`–`PRN-03` (`/ponytail`): Unified rounding across 7 modules, deleted 14 pass-through indicator wrappers + verified dead code, and consolidated `TradingBot._adopt_orphaned_position()`
- [x] `IMP-01`–`IMP-04`: `Decimal` tick/step quantization SSOT (`precision.py`), persisted `trades.initial_sl_dist`, cross-loop serialized DB write worker, warmup indicator gate (`>= 30` candles), and live MtM equity WS updates
- [x] GitHub Release Polish: Refreshed `README.md`, added `CHANGELOG.md`, `SECURITY.md`, `.github/` templates, synced living docs & contracts (`268 passed`, `80%` coverage)

## Iteration 63: eTrade Rebranding, Brand SSOT Refactor & Hygiene Pruning (Completed)
- [x] Backup `data/tradeengine.db` (`data/backups/tradeengine_pre_etrade_migration.db`) and migrate to `data/etrade.db` (`48` closed trades verified)
- [x] Introduce Brand SSOT constants (`APP_NAME`, `APP_SLUG`, `APP_TAGLINE`, `APP_VERSION`, `DEFAULT_DB_FILENAME`) in `src/backend/config/settings.py`
- [x] Wire Brand SSOT across backend (`main.py`, `bot.py`, `api_routes.py`, `discord_notifier.py`, `llm_client.py`, `logger.py`, `db_service.py`), `run.py`, and `deep_bot_audit.py`
- [x] Replace launchers with `start_etrade.ps1` / `stop_etrade.ps1` and prune `.bat` wrappers + empty `infra/ci-cd/`
- [x] Fix `docker-compose.yml` healthcheck & `.github/workflows/ci.yml` (`master` branch trigger); clean `.env.example` & `.gitignore`
- [x] Rebrand frontend (`layout.tsx`, `navbar.tsx`, `package.json`, `package-lock.json`), add `src/app/icon.svg`, and prune 9 dead CSS classes from `globals.css`
- [x] Rename `.agents/skills/01-etrade-orchestrator/` and synchronize `contracts/openapi.yaml`, living docs, and test assertions

## Iteration 61: Agent Overhaul & Full-Stack Prune (Completed)
- [x] Backup SQLite DB and purge Trade #49 anomaly (`data/backups/tradeengine_pre_cleanup.db`)
- [x] Prune Hyperliquid, Discord Interactive Bot, `tradelocal.db`, and legacy clutter
- [x] Consolidate `.agents/skills/` to 5 lean eTrade skills + global delegation
- [x] Fix P0 All-Perp Stage 0-2 wiring (`refresh_exchange_info`, `MarketScreener`, `DataFetcher.update_watchlist`)
- [x] Upgrade 5 Trading Agents to Hybrid 1-LLM-call Council + wire Sniper `POST_ONLY`/`LIMIT`
- [x] Align `$10-$150` micro-capital parameters (`BREAKEVEN_R_MULT=0.85`, `TRAILING_STOP_R_MULT=1.5`)
- [x] Implement real OHLCV 15m Backtester (`POST /api/v1/backtest/run`) + `GET /api/v1/trades/audit`
- [x] Modularize Next.js frontend tabs + smart WS-aware polling
- [x] Configure `.github/workflows/ci.yml`, sync docs, verify all suites, and initialize local Git
