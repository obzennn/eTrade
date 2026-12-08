# Incident Post-Mortem: PM-056
# Order Lifecycle Desynchronization, Naked SL Ratchet, Synthetic Balance Fallback, Concurrent Exit Race & Emergency Abort Settlement Gaps (`BF-01`–`BF-05`)

| Metric | Details |
|---|---|
| **Incident ID** | PM-056 |
| **Date of Discovery** | 2026-12-07 UTC (Pre-Live EGM Template 0 Audit) |
| **Resolution Date** | 2026-12-07 UTC |
| **Severity** | Critical — Pre-Live Execution Safety Blockers (`BF-01`–`BF-05`) |
| **Incident Owner** | Antigravity / eTrade Elephant Template 5 Workflow |
| **Affected Components** | `src/backend/services/execution_service.py`, `src/backend/core/bot.py`, `src/backend/services/binance_client.py`, `src/backend/services/db_service.py` |
| **Governing Standards** | `TR-002`, `TR-024`, `TR-029`, `TR-031`, `TR-032`, `BR-008`, `BR-015`, `BR-017`, `BR-022`, `BR-023` |
| **Final Resolution Status** | ✅ RESOLVED & VERIFIED (`244 passed`, 0 secrets) |

---

## 1. Executive Summary

During the pre-live EGM Template 0 adversarial triage audit on 2026-12-07 (`.dev/egm/triage_board_2026-12-07.md`), five interconnected Critical/High execution-safety defects (**BF-01** through **BF-05**) were identified across the order entry, protective bracket maintenance, balance gating, concurrent exit settlement, and emergency abort pathways:

1. **BF-01 (Unverified `LIMIT` / `POST_ONLY` Entry Fill)**: `ExecutionService.execute_approved_trade()` (`execution_service.py:179-265`) records a trade as `OPEN` in SQLite and immediately dispatches `reduce_only=True` SL/TP Algo Orders without checking whether `entry_order["status"]` is `FILLED` or `executedQty > 0`. Resting `LIMIT`/`POST_ONLY` orders (`status="NEW"`, `executedQty=0`) trigger `reduce_only` exchange rejections on SL placement (causing bogus TR-024 aborts) or false reconciliation closures on the very next WebSocket tick.
2. **BF-02 (Naked Position Window During Algo SL Ratchet)**: In `TradingBot._check_active_positions()` (`bot.py:664-764`), Stage 1 Breakeven and Stage 2 Trailing Stop ratchets set `breakeven_set=True` / update SQLite **before** exchange sync and invoke `cancel_all_algo_orders(symbol)` **before** confirming replacement `create_algo_order()` succeeds. If Binance rejects the replacement (`-2021` immediate trigger, network error, or HTTP 418 ban), both SL and TP are wiped and the live leveraged position is left completely naked while `breakeven_set=True` suppresses retries.
3. **BF-03 (Synthetic `$1000` Balance Fallback & Stale Positive Balance Cache)**: `ExecutionService.execute_approved_trade()` (`execution_service.py:68-96, 126-160`) initializes `avail_balance = 1000.0` even when authenticated, lacks an explicit `is_banned()` entry gate, keeps `avail_balance = 1000.0` if `get_account_balance()` raises, and allows Min-Notional promotion up to `0.80 * avail_balance` without SL dollar-risk bounds. Concurrently, `BinanceFuturesClient` (`binance_client.py:536-658`) ignores genuine `0.0` balances (`if val > 0`), serving stale positive `last_known_*` balances on HTTP 200 payloads.
4. **BF-04 (Concurrent Exit Race & Cancel-Before-Close)**: Neither `TradingBot._check_active_positions()`, `ExecutionService.close_position_manual()`, nor `ExecutionService.emergency_panic_close()` serializes exits per symbol via `asyncio.Lock`, and `DBService.record_trade_exit()` (`db_service.py:221-236`) executes an unconstrained `UPDATE trades ... WHERE id = ?` (allowing duplicate `trade_closed` events / double reflection / wrong cooldown). Additionally, `close_position_manual()` (`execution_service.py:514-569`) and `emergency_panic_close()` (`execution_service.py:610-653`) cancel protective SL/TP **before** calling `close_position_market()` and mark SQLite `CLOSED` even if market liquidation fails.
5. **BF-05 (Emergency TR-024 Abort Bypasses SSOT Settlement)**: When protective SL placement fails in `execute_approved_trade()` (`execution_service.py:290-336`), the emergency abort directly calls `db.record_trade_exit(realized_pnl=0.0, commission=0.0)` instead of `settle_and_record_exit()`, bypassing `userTrades` PnL/fee reconciliation, the `trade_closed` event (`ReflectionAuditAgent`, Discord/WS UI), and `BR-017` 30-minute cooldown tracking.

---

## 2. Root Cause Analysis (Call Chains & Invariant Violations)

### Vector BF-01: Unfilled Entry -> Bogus SQLite `OPEN` + Reject/Phantom Abort
- **Call Chain**: `TradingBot._evaluate_trade_setup()` -> `ExecutionService.execute_approved_trade(order_type="POST_ONLY"|"LIMIT")` -> `client.create_order(order_type="LIMIT", time_in_force="GTX"|"GTC")` (`execution_service.py:187-216`) -> immediately skips to `db.record_trade_entry(...)` (`line 256`) and `client.create_algo_order(order_type="STOP_MARKET", reduce_only=True)` (`line 273`).
- **Mechanism**: On mainnet/live, `POST_ONLY (GTX)` or `LIMIT (GTC)` commonly returns `{"orderId": ..., "status": "NEW", "executedQty": "0"}`. With zero open position on Binance, `create_algo_order(..., reduce_only=True)` can fail or become orphaned, or `_check_active_positions()` sees `binance_positions == []` while SQLite has `OPEN` and prematurely triggers `EXCHANGE ALGO ORDER SETTLED`.
- **Approved Policy (User Decision)**: **Option A (No Market Chase)** — briefly poll `GET /fapi/v1/order`; if still unfilled after short grace window, cancel the resting order, reconcile any partial fill (`executedQty > 0`), and abort cleanly (`return None`) if `executedQty == 0`.

### Vector BF-02: Cancel-First Algo Ratchet -> Naked Exposure & `-4130` Risk
- **Call Chain**: `_check_active_positions()` (`bot.py:664-764`) -> mutates `peak_info["breakeven_set"] = True` / `db.update_trade_stop_loss()` -> `cancel_all_algo_orders(symbol)` (`lines 692, 746`) -> `create_algo_order("STOP_MARKET", close_position=True)` (`lines 694, 748`) -> `create_algo_order("TAKE_PROFIT_MARKET", close_position=True)`.
- **Second-Order Exchange Constraint**: Placing a new `STOP_MARKET` with `closePosition=True` *before* cancelling an existing `closePosition=True` `STOP_MARKET` triggers Binance USD-M error `-4130` (*An open stop or take profit order with closePosition in the direction is existing*). However, placing the new `STOP_MARKET` with `quantity=rounded_qty, reduce_only=True, close_position=False` (already supported by `binance_client.py:767-807`) avoids `-4130`, preserves the existing TP order intact without touching it, and enables **Create-First -> Cancel-Old-SL-Only** via `DELETE /fapi/v1/algoOrder`. If `create_algo_order` fails with `-2021` (*Order would immediately trigger*), price has already crossed `new_sl`, so the bot must immediately execute atomic market close.

### Vector BF-03: Auth Fallback & Stale `last_known_*`
- **Call Chain**: `execute_approved_trade()` (`execution_service.py:68-96, 136-160`) + `binance_client.py:536-658`.
- **Mechanism**:
  1. `avail_balance` defaults to `1000.0` regardless of `self.client.api_key`. If `is_banned()` or `get_account_balance()` throws, `avail_balance` stays `1000.0` (violating `TR-031`), letting `execute_approved_trade` size positions against phantom equity.
  2. Min-Notional Gate (`lines 136-149`) checks `<= avail_balance * 0.80` margin without checking SL dollar-risk `<= avail_balance * 0.030`, enabling oversized promoted positions on small accounts.
  3. `binance_client.py` checks `if val > 0:` before updating `self.last_known_*`, so a drained `0.0` balance on HTTP 200 leaves stale positive cached numbers active indefinitely.

### Vector BF-04: Concurrent Exit Race & Cancel-Before-Close
- **Call Chain**: Concurrent `_check_active_positions()` (`bot.py:589, 915`) vs `api_routes.py` -> `close_position_manual()` / `emergency_panic_close()` (`execution_service.py:505-662`) -> `settle_and_record_exit()` -> `db.record_trade_exit()` (`db_service.py:221-236`).
- **Mechanism**: Both `close_position_manual` and `emergency_panic_close` wipe exchange SL/TP *before* calling `close_position_market`, and ignore failed market-close calls before marking SQLite `CLOSED`. Concurrent paths race without per-symbol lock or atomic `WHERE id = ? AND status = 'OPEN'` guard.

### Vector BF-05: Emergency TR-024 Abort Skips SSOT
- **Call Chain**: `execute_approved_trade()` (`execution_service.py:290-336`) -> `close_position_market()` -> direct `cancel_all_*` + `db.record_trade_exit(realized_pnl=0.0, commission=0.0)` instead of `settle_and_record_exit()`.
- **Note on Existing Line 415 Hazard**: `settle_and_record_exit()` line 415 currently uses `bool(hasattr(self.client, "is_banned") and self.client.is_banned())`, which evaluates to `True` on `MagicMock` tests where `is_banned` is not mocked to `False`. Switching to `is True` ensures SSOT works cleanly in both live and mock tests.

---

## 3. Detailed Implementation Plan *(Goldfish-Reviewed & Resolved)*

*(All Blockers and Majors from `.dev/egm/review_PM-056.md` are resolved below under the Zero-Decision Rule.)*

### 3.1 `src/backend/services/binance_client.py`
1. Add three paced REST methods using `_request`:
   - `async def get_order(self, symbol: str, order_id: int) -> Dict[str, Any]`:
     - If `not self.api_key`: return `{}`.
     - `return await self._request("GET", "/fapi/v1/order", {"symbol": symbol.upper(), "orderId": order_id}, signed=True)`.
   - `async def cancel_order(self, symbol: str, order_id: int) -> Dict[str, Any]`:
     - If `not self.api_key`: return `{"status": "CANCELED", "orderId": order_id}`.
     - `res = await self._request("DELETE", "/fapi/v1/order", {"symbol": symbol.upper(), "orderId": order_id}, signed=True)`
     - `self.invalidate_positions_cache()`; `return res`.
   - `async def cancel_algo_order(self, symbol: str, algo_id: int) -> Dict[str, Any]`:
     - If `not self.api_key`: return `{"code": 200, "msg": "success"}`.
     - `res = await self._request("DELETE", "/fapi/v1/algoOrder", {"symbol": symbol.upper(), "algoId": algo_id}, signed=True)`
     - `self.invalidate_positions_cache()`; `return res` *(raises on REST error so `_sync_protective_sl_ratchet` isolates per-ID errors explicitly)*.
2. Add optional `raise_on_error: bool = False` on `get_open_algo_orders`, `get_available_balance`, and `get_account_balance`:
   - `get_open_algo_orders(symbol: Optional[str] = None, raise_on_error: bool = False)`: when `raise_on_error=True`, raise `RuntimeError` if `self.api_key and self.is_banned()` and re-raise `_request` exceptions instead of swallowing into `[]` *(default `False` preserved for legacy callers)*.
   - `get_account_balance(raise_on_error: bool = False)` passes `raise_on_error=raise_on_error` to `get_available_balance()`.
   - `get_available_balance(raise_on_error: bool = False)`: when `raise_on_error=True`, raise on active ban, unexpected non-dict/missing payload, or `_request` error instead of returning `self.last_known_balance`.
3. Fix stale zero-balance handling in `get_account_equity()`, `get_available_balance()`, `get_wallet_balance()`, and `get_account_summary()`:
   - Require `isinstance(acc, dict)` and explicit `val is not None` key checks (avoid `.get(key, 0.0)` and avoid `or` on `asset.get("availableBalance")` so numeric `0.0` is never falsy-skipped to `asset.get("balance")`).
   - Accept genuine `0.0` (`val >= 0.0`): update `self.last_known_* = val` and return `val` directly. If a parsed field is negative (`val < 0.0`), return `val` directly without overwriting `last_known_*` or falling back to a stale positive cache. In `get_available_balance()`, when updating `self.last_known_balance` to `0.0`, also clear `self._account_summary_cache = None` so `get_account_summary()` remains coherent.
   - Reserve `last_known_*` fallback strictly for exceptions, missing keys/empty responses, or active IP bans (`is_banned()`), preserving `test_tr031_authenticated_binance_client_never_returns_fake_1000_fallback`.

### 3.2 `src/backend/services/db_service.py`
1. Make `_async_lock` loop-aware in `_lock` property (recreate `asyncio.Lock()` if `asyncio.get_running_loop()` changed).
2. Update `record_trade_exit()` SQL to:
   ```sql
   UPDATE trades
   SET exit_price = ?, realized_pnl = ?, commission = ?, status = 'CLOSED',
       exit_time = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
   WHERE id = ? AND status = 'OPEN'
   ```
3. Capture `cursor = conn.execute(...)` and return `bool(cursor.rowcount > 0)`.

### 3.3 `src/backend/services/execution_service.py`
1. **Shared Helpers & Loop-Safe Per-Symbol Lock (`get_symbol_lock`)**:
   - Module-level helper `def is_client_banned(client: Any) -> bool`: `fn = getattr(client, "is_banned", None); return bool(callable(fn) and fn() is True)` *(strictly `is True` to avoid `MagicMock` truthiness in legacy tests)*. Reused by `TradingBot`.
   - In `ExecutionService.__init__`: initialize `self._exit_locks: Dict[str, asyncio.Lock] = {}`, `self._exit_locks_loop: Optional[asyncio.AbstractEventLoop] = None`, and `self._settled_trade_ids: set[int] = set()` *(bounded prune when `len > 500`)*.
   - `get_symbol_lock(symbol: str) -> asyncio.Lock`: normalize `sym = symbol.upper()`, reset `_exit_locks` if `asyncio.get_running_loop()` changed, return `self._exit_locks.setdefault(sym, asyncio.Lock())`.
2. **Fail-Closed Pre-Flight Balance & Min-Notional Caps (`BF-03`)**:
   - Initialize `avail_balance = 0.0 if self.client.api_key else 1000.0`.
   - When `self.client.api_key` is truthy:
     - **Before** `set_margin_type` / `set_leverage`: abort (`return None`) if `is_client_banned(self.client)`.
     - Call `set_margin_type` / `set_leverage` as before, then **re-check** `if is_client_banned(self.client): return None`.
     - Fetch `avail_balance` using `get_account_balance(raise_on_error=True)` (catching `TypeError` for mock stubs without parameters and calling `get_account_balance()`), then re-check `is_client_banned(self.client)`. If exception, banned, or `avail_balance <= 0.0`, log fail-closed error and `return None` (NEVER fall back to `1000.0`).
     - Preserve margin clamp threshold (`> avail_balance * 0.80` -> clamp to `0.60`), and abort (`return None`) if clamped/rounded `quantity <= 0`.
   - Round `quantity`, `entry_price`, `stop_loss`, `take_profit` via `round_quantity` / `round_price`, and abort (`return None`) if `quantity <= 0`.
   - In Min-Notional Gate (`try` block around `get_symbol_spec`, preserving `MagicMock` safety where non-numeric `MagicMock` attributes raise `TypeError` and are safely skipped):
     - Parse numeric `spec_min_notional` and `spec_step`; compute `eff_price = min(entry_price, float(suggested_price))` if positive `suggested_price` is given else `entry_price`.
     - Only when `spec_min_notional > 0 and eff_price > 0 and (quantity * eff_price) < spec_min_notional`:
       - If `spec_step > 0`: compute `promoted_qty`, round via `round_quantity`, compute `sl_dist = abs(entry_price - stop_loss)`. Accept promotion **only if** `((promoted_qty * entry_price) / active_leverage) <= (avail_balance * 0.50)` AND `(sl_dist <= 0 or (promoted_qty * sl_dist) <= (avail_balance * 0.030))`.
       - **Outside `if spec_step > 0:`** (whenever `spec_min_notional > 0` inside the same `try` guard): if `self.client.api_key` and `(quantity * eff_price) < spec_min_notional`, log Min-Notional/risk cap rejection and `return None`.
3. **Entry Order Fill Verification — Option A (`BF-01`)**:
   - Class constants `_limit_fill_poll_attempts = 3`, `_limit_fill_poll_interval = 1.0`.
   - Capture `entry_time_iso = datetime.now(timezone.utc).isoformat()` before placing entry order.
   - After `create_order(...)` when `self.client.api_key` and `isinstance(entry_order, dict)`:
     - Parse `order_status = str(entry_order.get("status") or "").upper()`, `order_id = entry_order.get("orderId")`, and `exec_qty = float(entry_order.get("executedQty") or 0.0)`.
     - If `order_status in ("NEW", "PARTIALLY_FILLED")`:
       - Poll via `get_order(symbol, order_id)` up to `_limit_fill_poll_attempts` times (when `order_id is not None` and `callable(getattr(self.client, "get_order", None))`, catching poll errors and stopping early only when `order_status in ("FILLED", "CANCELED", "EXPIRED", "REJECTED")`), updating `entry_order`, `order_status`, and `exec_qty` whenever dict payload is returned.
       - Only if still `order_status in ("NEW", "PARTIALLY_FILLED")`:
         - Cancel via `cancel_order(symbol, order_id)` (if `callable` and `order_id is not None`), or fallback to `cancel_all_open_orders(symbol)`. On `-2011` Unknown order, query `get_order(symbol, order_id)` once. If both `cancel_order` (non-`-2011`) and `cancel_all_open_orders` fail and `exec_qty <= 0`, emit `"order_error"` (`"LIMIT_CANCEL_FAILED_MANUAL_CHECK"`) and `return None`.
         - If cancel/order response dict contains updated fields (`executedQty` / `avgPrice` / `status`), update `entry_order`, `order_status`, and `exec_qty = max(exec_qty, float(...))`. If `exec_qty > 0` and `float(entry_order.get("avgPrice") or 0.0) <= 0` and `order_id is not None` and `callable(getattr(self.client, "get_order", None))`, fetch `get_order` once to hydrate `avgPrice` for TR-029 slippage calculation.
     - Final decision on fill state:
       - If `order_status in ("", "FILLED")`: use `quantity = exec_qty` if `exec_qty > 0` else preserve `quantity` (legacy mocks omitting `executedQty`).
       - Else (`CANCELED`, `EXPIRED`, `REJECTED`, or any non-`FILLED` state):
         - If `exec_qty > 0` (partial fill): floor `exec_qty` to `spec_step` if known (do NOT call `round_quantity` which rounds up to `min_qty`) so `quantity <= exec_qty`, update `quantity`, and continue to place protective SL/TP + `record_trade_entry()`.
         - Else (`exec_qty <= 0`): log Option A abort (`Unfilled LIMIT/POST_ONLY entry canceled/aborted`) and `return None` (no SQLite `OPEN` entry, no SL/TP, no market chase).
4. **SSOT `settle_and_record_exit()` & TR-024 Emergency Abort (`BF-05`)**:
   - In `settle_and_record_exit()`:
     - Use `is_banned = is_client_banned(self.client)`.
     - Check `if trade_id in self._settled_trade_ids:` -> return `{"trade_id": trade_id, "symbol": symbol, "side": side, "realized_pnl": 0.0, "already_settled": True}` before dispatching REST `userTrades`/order-cancel calls.
     - Record `updated = await self.db.record_trade_exit(...)`. Mark `self._settled_trade_ids.add(trade_id)` (pruning when `len > 500`). If `updated is False` (explicit boolean `False`), skip `trade_closed` event and return payload with `"already_settled": True`.
   - In `execute_approved_trade()` TR-024 abort block (`lines 291-336`):
     - Build exact `trade_dict = {"id": trade_id, "symbol": symbol, "side": action, "entry_price": entry_price, "qty": quantity, "stop_loss": stop_loss, "take_profit": take_profit, "leverage": active_leverage, "entry_time": entry_time_iso}`.
     - Acquire `async with self.get_symbol_lock(symbol):`:
       - Call `await self.client.close_position_market(symbol, action, quantity)`. Accept `-2022`/`reduceonly` as already flat.
       - If any OTHER close exception occurs: keep SQLite `OPEN` and protective orders untouched, emit `order_error` + `emergency_panic` with `"action": "CLOSE_FAILED_POSITION_STILL_OPEN"`, and `return None`.
       - If flat: call `await self.settle_and_record_exit(trade=trade_dict, exit_price=entry_price, exit_reason="EMERGENCY ABORT: Protective Stop Loss rejected by exchange. Position flattened immediately to prevent naked risk.", cancel_orders=True)`, emit `order_error` + `emergency_panic` (`"action": "POSITION_FLATTENED"`), and `return None`. (No duplicate direct `cancel_all_*` / `invalidate_positions_cache` / `record_trade_exit` calls, preserving `test_execution_service_fail_closed_on_sl_failure` exact 1x call assertions.)
5. **Close-Before-Cancel, Fail-Closed `None` Guard & Lock in `close_position_manual()` and `emergency_panic_close()` (`BF-04`)**:
   - **`close_position_manual(symbol)`**:
     - Acquire `async with self.get_symbol_lock(symbol):`.
     - Query `open_pos_list` via `get_open_positions(symbol)` (catching exception as `open_pos_list = None`) and `open_trades = await self.db.get_open_trades(symbol)`.
     - **Fail-closed check**: If `self.client.api_key` and `open_pos_list is None`: log critical error, do NOT cancel SL/TP or settle SQLite, and return `{"success": False, "message": f"Cannot verify/close {symbol}: exchange position query unavailable or rate-limit banned.", "closed_positions_count": 0, "realized_pnl": 0.0}`.
     - For each live position in `open_pos_list or []`: call `close_position_market(p["symbol"], p["side"], p["size"])` **FIRST** when `self.client.api_key and p.get("size", 0) > 0` (accepting `-2022`/`reduceonly`). On any OTHER exception, abort immediately without cancelling orders or settling SQLite and return `{"success": False, "message": ..., "error": str(e), "closed_positions_count": closed_count, "realized_pnl": round(realized_pnl, 2)}`.
     - Only after confirmed flat (or zero live positions), if `self.client.api_key`: run isolated `cancel_all_open_orders(symbol)` and `cancel_all_algo_orders(symbol)`. Then `invalidate_positions_cache()`, then `settle_and_record_exit(..., cancel_orders=False)`.
   - **`emergency_panic_close(symbol=None)`**:
     - Query `open_trades` (normalized `.upper()` symbol) and `raw_positions = await self.client.get_open_positions(symbol)` (tracking `positions_fetched = isinstance(raw_positions, list)` and `positions = raw_positions or []`).
     - Group `pos_by_sym` & `trades_by_sym` with `.upper()` keys; iterate `sym` in `sorted(target_symbols)` under `async with self.get_symbol_lock(sym):`:
       - If `self.client.api_key and not positions_fetched`: exchange state unknown! If `is_client_banned(self.client)` -> record `sym` in `failed_symbols` & `continue`. Otherwise attempt `close_position_market(sym, t["side"], t["qty"])` for each trade in `trades_by_sym.get(sym, [])` (accepting `-2022`/`reduceonly`); on any failure -> append `sym` to `failed_symbols` & `continue` (protective SL/TP intact, SQLite stays `OPEN`). If no `open_trades` for `sym` -> append `sym` to `failed_symbols` & `continue`.
       - Else (exchange positions known or paper mode): execute `close_position_market(p["symbol"], p["side"], p["size"])` **FIRST** for live positions in `pos_by_sym.get(sym, [])` (accepting `-2022`/`reduceonly`). On any other exception -> append `sym` to `failed_symbols` & `continue` WITHOUT cancelling orders or settling SQLite.
       - For confirmed-flat `sym` (or SQLite-only `sym` when `positions_fetched` is `True`, preserving `test_emergency_panic_close_account_wide`): if `self.client.api_key`: run isolated `cancel_all_open_orders(sym)` + `cancel_all_algo_orders(sym)` (`cancelled_count += 1` each); `invalidate_positions_cache()`; settle `trades_by_sym.get(sym, [])` via `settle_and_record_exit(..., cancel_orders=False)`.
     - Return `{"success": len(failed_symbols) == 0, "message": f"Emergency panic executed for {target_display}. Orders cancelled: {cancelled_count}, Positions closed: {closed_count}, Failed symbols: {failed_symbols}", "closed_positions_count": closed_count, "cancelled_orders_count": cancelled_count, "failed_symbols": failed_symbols}` and `await self.event_bus.emit("emergency_panic", result)`.

### 3.4 `src/backend/core/bot.py`
1. **Safe Algo SL Ratchet `_sync_protective_sl_ratchet()` (`BF-02`)**:
   - Signature: `async def _sync_protective_sl_ratchet(self, trade_id: int, symbol: str, side: str, qty: float, new_sl: float, has_binance_pos: bool, trade: Dict[str, Any], current_price: float) -> str`.
   - Returns `"UPDATED"` | `"DEFERRED"` | `"TRIGGERED_CLOSED"`.
   - If `not self.binance_client.api_key`: return `"UPDATED"`.
   - If `is_client_banned(self.binance_client)` or `not has_binance_pos`: return `"DEFERRED"`.
   - Query `algo_orders = await self.binance_client.get_open_algo_orders(symbol, raise_on_error=True)` (falling back without kwargs on `TypeError` for mocks). If it raises or `not isinstance(algo_orders, list)`: log and return `"DEFERRED"`. Collect `old_sl_ids = [o["algoId"] for o in algo_orders if isinstance(o, dict) and str(o.get("orderType") or o.get("type") or "").upper() == "STOP_MARKET" and o.get("algoId") is not None]`.
   - Format `rounded_sl` (`round_price`) and `rounded_qty` (`round_quantity` guarded with `hasattr` + `isinstance(..., (int, float))`).
   - Place replacement `STOP_MARKET` **FIRST**: `create_algo_order(symbol=symbol, side=close_side, order_type="STOP_MARKET", trigger_price=rounded_sl, quantity=rounded_qty, reduce_only=True, close_position=False)`.
   - On `"-2021"` / `"immediately trigger"`:
     - If `is_client_banned(self.binance_client)`: return `"DEFERRED"`.
     - Acquire `_symbol_lock(symbol)`: wrap `close_position_market(symbol, side, qty)` (accepting `-2022`/`reduceonly`); on ANY OTHER failure return `"DEFERRED"` without touching peaks/SL/SQLite! On flat/already-flat: pop `active_trade_peaks` + `_last_deferred_close_warn`, compute `holding_time_min`, settle via `settle_and_record_exit(trade=trade, exit_price=current_price or new_sl, exit_reason="STOP LOSS HIT 🛑 (Ratchet -2021 Market Exit)", cancel_orders=True, holding_time_minutes=holding_time_min)`, return `"TRIGGERED_CLOSED"`.
   - On any other `create_algo_order` exception: log warning (old SL stays active) and return `"DEFERRED"`.
   - After `create_algo_order` succeeds: cancel ONLY `old_sl_ids` via `cancel_algo_order(symbol, old_id)` when `callable(getattr(self.binance_client, "cancel_algo_order", None))` (isolated `try/except`; NEVER call `cancel_all_algo_orders`). Return `"UPDATED"`.
   - In Stage 1 Breakeven & Stage 2 Trailing Stop: invoke `_sync_protective_sl_ratchet(...)` **before** mutating `trade["stop_loss"]`, `peak_info["breakeven_set"]` / `peak_info["trailing_active"]`, calling `db.update_trade_stop_loss(...)`, or calling `self._spawn_background_task(self.discord_notifier.send_trailing_stop_alert(...))`. On `"DEFERRED"`, skip mutations; on `"TRIGGERED_CLOSED"`, `continue`.
2. **Per-Symbol Lock on Exit Settlement (`BF-04`)**:
   - Helper `self._symbol_lock(symbol)` returning `execution_service.get_symbol_lock(symbol)` if callable (else `contextlib.nullcontext()` for mocked `execution_service`).
   - Wrap multi-pair scan settlement (`bot.py:588-593`) with `async with self._symbol_lock(ot_sym):` and clean up `self.active_trade_peaks.pop(ot["id"], None)` + `self._last_deferred_close_warn.pop(ot["id"], None)`.
   - Wrap active-trade settlement (`bot.py:875-924`) with `async with self._symbol_lock(symbol):`. Avoid calling `db.get_open_trades()` inside the lock (keeps `test_reconciliation_ignores_past_trade_fills` strict 2-call mock intact); rely on `_settled_trade_ids` + `record_trade_exit()` boolean return (`if settled.get("already_settled"): continue` before logging `Settled trade #...`).
   - Also wrap self-healing adoption (`bot.py:527-578`) in `async with self._symbol_lock(symbol):`.

### 3.5 `docs/RULES.md` Sync
- Document single-order `DELETE /fapi/v1/algoOrder` (`cancel_algo_order`) alongside `DELETE /fapi/v1/algoOpenOrders` under `TR-002` so zero doc-to-code drift is introduced.

---

## 4. Regression & Verification Plan
- **Hermetic Regression Suite**: `tests/unit/test_bf01_bf05_execution_safety.py` testing all 5 blockers + second-order failure cases (`NEW` timeout cancel/abort, `PARTIALLY_FILLED` qty alignment, `-4130`-safe ratchet failure retention, `-2021` ratchet market liquidation, authenticated `0.0`/ban fail-closed, Min-Notional risk/margin caps, HTTP 200 genuine `0.0` balance cache reset, `record_trade_exit` atomic `OPEN->CLOSED` boolean, concurrent `trade_closed` dedup, failed `close_position_market` preserving SL/TP + `OPEN` SQLite in manual/panic close, and TR-024 emergency abort via SSOT).
- **Acceptance Commands**: `python -m pytest tests -q` (existing 231 + new tests all green), `python scripts/secret_scan.py` (0 secrets).
