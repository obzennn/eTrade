# Pipeline State — eTrade Autonomous AI Crypto Trading Engine
> Last Updated: 2026-12-05T21:30:00+07:00

## Current Phase: Iteration 63 — eTrade Brand Unification, SSOT Refactor & Hygiene Pruning — COMPLETED

## Project Classification
- **Scale**: Full Rebrand & `/ponytail` Hygiene Cleanup (Brand SSOT in `settings.py`, `data/etrade.db` migration, dead CSS/env/launcher pruning, Docker/CI fixes)
- **Target Environment**: Local / Cloud VPS (Zero-Trust `127.0.0.1` + Binance USDⓈ-M Futures)
- **Gate Status**: ACCEPTED & FULLY VERIFIED

## Active Components & Engine State
1. **Exchange & Market Funnel**:
   - Binance USDⓈ-M Futures (`BinanceFuturesClient`, Stage 0 `refresh_exchange_info()` 6h TTL, Stage 1 `!ticker@arr` All-Perp Radar, Stage 2 Top-12 `@kline_15m` + `@bookTicker` multiplexed WS with `heartbeat=20.0`, `receive_timeout=60.0`, and session reset on reconnect).
   - Dashboard WS resilience: FastAPI `/ws/stream` & `broadcast_ws_message` bounded by `WS_SEND_TIMEOUT_SECONDS=5.0` / `WS_RECEIVE_TIMEOUT_SECONDS=60.0`; frontend `useTradingStream` checks `45s` pong watchdog.
   - Database & Pruned legacy items: SQLite migrated to `data/etrade.db` (`48` closed trades verified; backup at `data/backups/tradeengine_pre_etrade_migration.db`); pruned Hyperliquid adapter, Discord Interactive Bot (`discord.py`), legacy `tradelocal.db`, redundant `.bat` launchers, dead `globals.css` utility classes, and phantom `Trade #49` DB anomaly.
2. **Hybrid 5-Agent Council (`src/backend/agents/`)**:
   - Deterministic (0 LLM calls): `MacroSentimentAgent`, `RiskVetoAgent`, `ExecutionSniperAgent` (`POST_ONLY` GTX / `LIMIT` GTC / `MARKET` wired into `ExecutionService`).
   - Groq Cloud LPU (1 LLM call per eval + post-trade close): `QuantStrategyAgent`, `ReflectionAuditAgent` (with read/write regex firewall).
3. **Micro-to-Small Capital Defaults (`$10–$150`)**:
   - `MIN_SL_PCT=0.015`, `MAX_SL_PCT=0.030`, `MAX_LEVERAGE=5`, `MIN_RR_RATIO=2.0`, `BREAKEVEN_R_MULT=0.85`, `TRAILING_STOP_R_MULT=1.5`, `4.0%` daily killswitch.
4. **Developer Workflow (`.agents/`)**:
   - Consolidated to 5 lean eTrade skills (`01-etrade-orchestrator`..`05-security-ops-auditor`) delegating generic patterns to `~/.agents/skills/`.

## Blocking Issues
- None.
