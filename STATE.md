# Pipeline State — eTrade Autonomous AI Crypto Trading Engine
> Last Updated: 2026-12-08T19:20:00+07:00

## Current Phase: Iteration 64 — Full EGM Hardening, Parameter Alignment, `/ponytail` Prune & Architecture Upgrades — COMPLETED

## Project Classification
- **Scale**: Full 4-Bucket Engineering Hardening (`BF-01`–`BF-11` [`PM-056`, `PM-057`], `ADJ-01`–`ADJ-04`, `PRN-01`–`PRN-03`, `IMP-01`–`IMP-04`) + GitHub Release Prep (`v1.1.0`)
- **Target Environment**: Local / Cloud VPS (Zero-Trust `127.0.0.1` + Binance USDⓈ-M Futures)
- **Gate Status**: ACCEPTED & FULLY VERIFIED (`268 passed`, `80%` backend coverage, `0` secrets, Next.js build green)

## Active Components & Engine State
1. **Exchange, Execution & Market Funnel**:
   - Binance USDⓈ-M Futures (`BinanceFuturesClient`, Stage 0 `refresh_exchange_info()` 6h TTL, Stage 1 `!ticker@arr` All-Perp Radar, Stage 2 Top-12 `@kline_15m` + `@bookTicker` multiplexed WS with `heartbeat=20.0`, `receive_timeout=60.0`, and `_watchlist_dirty` throttle recovery).
   - Fail-closed entry & exit lifecycle (`PM-056`, `PM-057`): verified `LIMIT`/`POST_ONLY` fills (`Option A`), atomic Algo SL ratchet (replacement `STOP_MARKET` placed first, old `algoId` canceled cleanly), per-symbol `asyncio.Lock` serialization, Close-Before-Cancel exits, chronological `qty`-capped `userTrades` settlement, and `Decimal` tick/step SSOT (`src/backend/utils/precision.py`).
   - Warmup gate & multi-pair monitoring: `_expand_buffer_synthetic()` removed in favor of `MIN_INDICATOR_WARMUP_CANDLES = 30`; active multi-symbol positions receive BE/Trailing/Stagnation management and hydrate persisted `trades.initial_sl_dist` across restarts.
   - Dashboard WS resilience: FastAPI `/ws/stream` & `broadcast_ws_message` bounded by `WS_SEND_TIMEOUT_SECONDS=5.0` / `WS_RECEIVE_TIMEOUT_SECONDS=60.0`; frontend `useTradingStream` checks `45s` pong watchdog, handles `emergency_panic`, and computes live MtM `total_equity`, `daily_pnl`, and `daily_drawdown_pct`.
2. **Database Layer (`src/backend/services/db_service.py`)**:
   - Embedded SQLite WAL (`data/etrade.db`) with serialized off-loop writes (`asyncio.to_thread` + `_write_thread_lock`), atomic `WHERE id = ? AND status = 'OPEN'` settlement/SL guards, `initial_sl_dist` persistence, and persisted `KILLSWITCH_RESET_BASELINE` (`min_snapshot_id`).
3. **Hybrid 5-Agent Council (`src/backend/agents/`)**:
   - Deterministic (0 LLM calls): `MacroSentimentAgent`, `RiskVetoAgent`, `ExecutionSniperAgent` (`POST_ONLY` GTX / `LIMIT` GTC / `MARKET` snapped via `quantize_to_tick`).
   - Groq Cloud LPU (1 LLM call per eval + post-trade close): `QuantStrategyAgent`, `ReflectionAuditAgent` (with read/write regex firewall).
4. **Micro-to-Small Capital Defaults (`$10–$150`)**:
   - `MIN_SL_PCT=0.015`, `MAX_SL_PCT=0.030`, `MAX_LEVERAGE=5`, `MIN_RR_RATIO=2.0`, `BREAKEVEN_R_MULT=0.85`, `TRAILING_STOP_R_MULT=1.5`, `4.0%` daily killswitch; Asian defense (`00:00–06:00 UTC`) cleanly decoupled from London Open Prime (`07:00–08:00 UTC`).
5. **Developer Workflow (`.agents/`)**:
   - 6 focused eTrade skills (`01-etrade-orchestrator`..`05-security-ops-auditor`, plus `06-etrade-elephant` for EGM workflows) delegating generic patterns to `~/.agents/skills/`.

## Blocking Issues
- None.
