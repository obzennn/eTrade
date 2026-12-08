# Incident Post-Mortem: PM-057
# Runtime Concurrency, Multi-Symbol Monitoring, Screener Directional Scoring, Fill Attribution, SQLite/Rate-Limit Resilience & Frontend WS Hook Hardening (`BF-06`–`BF-11`)

| Metric | Details |
|---|---|
| **Incident ID** | PM-057 |
| **Date of Discovery** | 2026-12-07 UTC (Pre-Live EGM Template 0 Audit) |
| **Resolution Date** | 2026-12-07 UTC |
| **Severity** | Major — Pre-Live Runtime, Screener, Accounting, Resilience & UI Sync Defects (`BF-06`–`BF-11`) |
| **Incident Owner** | Antigravity / eTrade Quant & Terminal Engineering |
| **Affected Components** | `src/backend/core/bot.py`, `src/backend/services/data_fetcher.py`, `src/backend/services/market_screener.py`, `src/backend/services/execution_service.py`, `src/backend/services/db_service.py`, `src/backend/services/binance_client.py`, `src/backend/services/risk_service.py`, `src/backend/routes/api_routes.py`, `src/frontend/src/hooks/use-trading-stream.ts` |
| **Governing Standards** | `BR-002`, `BR-006`, `BR-015`, `BR-019`, `BR-024`, `DR-001`, `DR-002`, `DR-003`, `TR-005`, `TR-016`, `TR-019`, `TR-032`, `TR-034`, `TR-036` |
| **Final Resolution Status** | ✅ RESOLVED & VERIFIED (see `tests/unit/test_bf06_bf11_runtime_hardening.py`) |

---

## 1. Executive Summary

Following the critical execution-safety fixes in `PM-056` (`BF-01`–`BF-05`), the remaining six Major findings (**BF-06** through **BF-11**) from `.dev/egm/triage_board_2026-12-07.md` were resolved and verified:

1. **BF-06 (Auto-Pair Switch Race, Candle Gate Deadlock & Multi-Symbol Gap)**: `run_market_screening()` could mutate `config.SYMBOL` and `data_fetcher.symbol` concurrently with `_on_kline_update()` council deliberation, switch on unverified `None` exchange positions during API outages/bans, leave `last_evaluated_candle_time` pointing to the previous symbol's candle (deadlocking the new symbol's current candle), and omit BE/Trailing/SL/TP/Stagnation monitoring for open trades on non-active symbols.
2. **BF-07 (`DataFetcher.update_watchlist()` Dropped Resubscribe Under 60s Throttle)**: `self.watchlist` was overwritten immediately even when the 60s reconnect throttle skipped WS restart; on subsequent calls with the same Top-K list, `set(cleaned) == set(self.watchlist)` returned early and never resubscribed the multiplexed WebSocket.
3. **BF-08 (Non-Directional SMC Scoring & `BR-024` Alpha Priority Leak)**: `MarketScreener.screen_symbol()` used non-directional `ob_detected`/`fvg_detected` flags (letting a bearish OB above EMA200 add `+25` bullish points), and `MarketScreener.screen_all()` in `WATCHLIST_MODE="ALL"` allowed higher-scoring secondary majors (`BTC`/`ETH`) to override actionable `SOLUSDT` (`BR-024`).
4. **BF-09 (`userTrades` Unbounded Fill Aggregation & Double-Counted Commission)**: `ExecutionService.settle_and_record_exit()` summed `matching_fills` without a `qty` cap or upper timestamp bound and subtracted `tot_commission` in fallback PnL even though `DBService.get_historical_strategy_performance()` and `get_historical_trade_audit()` already subtract `commission` from `realized_pnl`.
5. **BF-10 (Blocking SQLite Loop, `-1021` Retry Ban Bypass & Ephemeral Killswitch Reset)**: `DBService` ran synchronous `sqlite3` directly on the asyncio event loop; `BinanceFuturesClient._request()` bypassed `418`/`429`/`-1003` circuit-breaker detection inside the `-1021` retry branch; and `RiskService.reset_killswitch()` only updated in-memory state, causing re-lockout upon process restart on the same UTC day.
6. **BF-11 (Frontend `useTradingStream` React 19 & WebSocket Bugs)**: `use-trading-stream.ts` invoked `setStatus` inside the `setPositions` state updater (impure React 19 update), dropped overlapping `fetchData()` refreshes, depended on `showToast` in the WS lifecycle `useEffect` (triggering reconnect churn), ignored `emergency_panic` WS events, and hardcoded `ws://`.

---

## 2. Root Causes & Implemented Fixes

### BF-06 — `src/backend/core/bot.py`
- Added loop-safe `_get_symbol_switch_lock()` and `_switch_active_symbol()` which atomically swaps `self.config.SYMBOL`, restores per-symbol `last_evaluated_candle_time` from `_last_evaluated_candle_by_symbol`, and switches `DataFetcher`.
- Guarded `_on_kline_update()` against stale ticks from a previously active symbol (`event_symbol != self.config.SYMBOL`) and cleared the closed symbol entry in `_on_trade_closed()`.
- Deferred auto-pair switching in `run_market_screening()` whenever `self.evaluating_trade` is `True`, and enforced fail-closed verification when `self.binance_client.api_key` is set (`is_client_banned` or `get_open_positions() is None`).
- Extracted `_monitor_symbol_trades()` from `_check_active_positions()` and extended multi-symbol monitoring so open trades on non-active symbols receive full BE/Trailing/SL/TP/Stagnation management using `DataFetcher.get_symbol_price()` and buffered ATR (`calculate_atr`), as well as external exchange settlement reconciliation.

### BF-07 — `src/backend/services/data_fetcher.py`
- Tracked `_subscribed_watchlist` and `_watchlist_dirty`.
- When `update_watchlist()` changes `self.watchlist` inside the 60s reconnect throttle window, `_watchlist_dirty` remains `True` until a reconnect executes (even when subsequent calls supply identical `Top-K` symbols).

### BF-08 — `src/backend/services/market_screener.py`
- Replaced non-directional SMC scoring in `screen_symbol()` with `bullish_ob`/`bearish_ob` (`+25`/`-25`) and `bullish_fvg`/`bearish_fvg` (`+20`/`-20`), cancelling opposing simultaneous signals to `0`.
- Enforced `BR-024` in `screen_all()` across both legacy and `WATCHLIST_MODE="ALL"` so actionable `SOLUSDT` unconditionally outranks secondary majors (`BTC`, `ETH`, `BNB`).

### BF-09 — `src/backend/services/execution_service.py` & `binance_client.py`
- Added optional `end_time` to `BinanceFuturesClient.get_latest_user_trades()`.
- Added upper time-window filtering (`upper_time_ms`), deterministic fill sorting, and strict `qty` cap accumulation (with proportional split on an oversized fill) in `ExecutionService.settle_and_record_exit()`.
- Kept `trades.realized_pnl` consistently GROSS in fallback PnL calculation so `trades.commission` is subtracted exactly once in `DBService` historical metrics (`DR-003`).

### BF-10 — `db_service.py`, `binance_client.py`, `risk_service.py` & `api_routes.py`
- Initialized `_async_lock_loop = None` per `DBService` instance and offloaded all `sqlite3` operations off the event loop via `asyncio.to_thread()`.
- Added `set_strategy_parameter[_sync]()`, `get_strategy_parameter()`, `get_max_pnl_snapshot_id[_sync]()`, and `min_id` / `since_utc` filtering on `get_day_start_equity()` / `get_day_peak_equity()`.
- Extracted `_handle_rate_limit_if_needed()` in `BinanceFuturesClient` (with float `Retry-After` parsing) and invoked it on initial errors, `-1021` retries, and `sync_server_time()` `418`/`429` responses.
- Persisted `KILLSWITCH_RESET_BASELINE` (`utc_date`, `baseline_equity`, `min_snapshot_id`, `reset_at_utc`) in `RiskService.reset_killswitch[_async]()` and restored it in `initialize_day_baseline()`; wired `POST /api/v1/bot/reset-killswitch` to `reset_killswitch_async()`.

### BF-11 — `src/frontend/src/hooks/use-trading-stream.ts`
- Replaced nested `setStatus` inside `setPositions` with `positionsRef` + sibling `setPositions` and `setStatus` calls.
- Added `pendingFetchRef` + `isMountedRef` coalescing loop in `fetchData()`.
- Stabilized `showToast` via `showToastRef` (removing `showToast` from the WS `useEffect` dependency array).
- Added explicit `emergency_panic` WS message handling (`showToastRef.current("error", ...)` + `fetchData()`) and protocol-aware `ws:` / `wss:` URL selection.

---

## 3. Verification Evidence
- Regression suite: `tests/unit/test_bf06_bf11_runtime_hardening.py` + full `python -m pytest tests -q`
- Security scan: `python scripts/secret_scan.py`
- Frontend checks: `npx tsc --noEmit`, `npm run lint`, `npm run build`
