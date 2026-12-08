import asyncio
from decimal import ROUND_CEILING, ROUND_FLOOR
import logging
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.db_service import DBService
from src.backend.core.events import EventBus
from src.backend.utils.precision import quantize_qty_to_step, round_price_with_client

logger = logging.getLogger("ExecutionService")


def _parse_iso_ts(ts_val: Any) -> Optional[datetime]:
    """Parses ISO timestamp string or datetime into UTC-aware datetime."""
    if not ts_val:
        return None
    if isinstance(ts_val, datetime):
        return ts_val.replace(tzinfo=timezone.utc) if ts_val.tzinfo is None else ts_val.astimezone(timezone.utc)
    try:
        clean = str(ts_val).strip().replace("Z", "+00:00").replace("z", "+00:00")
        if " " in clean and "T" not in clean:
            clean = clean.replace(" ", "T")
        dt = datetime.fromisoformat(clean)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except Exception:
        return None


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Safely coerces a numeric/string payload value to float."""
    if val is None or isinstance(val, bool):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def is_client_banned(client: Any) -> bool:
    """Returns True ONLY when client.is_banned() explicitly returns True (safe with MagicMock)."""
    fn = getattr(client, "is_banned", None)
    return bool(callable(fn) and fn() is True)


def _is_already_flat_error(err: Exception) -> bool:
    """Returns True when Binance rejects ReduceOnly because position is already closed (-2022)."""
    msg = str(err).lower()
    return ("-2022" in msg) or ("reduceonly" in msg)


def _floor_qty_to_step(raw_qty: float, step_size: float = 0.0) -> float:
    """Floors filled quantity to exchange step_size without inflating via min_qty."""
    if raw_qty <= 0:
        return 0.0
    if step_size > 0:
        floored = quantize_qty_to_step(raw_qty, step_size, rounding=ROUND_FLOOR)
        return floored if floored > 0 else round(raw_qty, 8)
    return round(raw_qty, 8)


class ExecutionService:
    """Handles trade execution and bracket order placement (SL/TP) with exchange error protection."""

    _limit_fill_poll_attempts: int = 3
    _limit_fill_poll_interval: float = 1.0

    def __init__(
        self,
        binance_client: BinanceFuturesClient,
        db_service: DBService,
        event_bus: EventBus,
        leverage: int = 5
    ):
        self.client = binance_client
        self.db = db_service
        self.event_bus = event_bus
        self.leverage = leverage
        self._exit_locks: Dict[str, asyncio.Lock] = {}
        self._exit_locks_loop: Optional[asyncio.AbstractEventLoop] = None
        self._settled_trade_ids: set[int] = set()

    def get_symbol_lock(self, symbol: str) -> asyncio.Lock:
        """Returns a loop-safe per-symbol asyncio.Lock serializing exit and settlement mutations."""
        sym = str(symbol).upper()
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None
        if cur_loop is not None and self._exit_locks_loop is not cur_loop:
            self._exit_locks = {}
            self._exit_locks_loop = cur_loop
        return self._exit_locks.setdefault(sym, asyncio.Lock())

    def _mark_trade_settled(self, trade_id: int) -> None:
        if len(self._settled_trade_ids) >= 500:
            self._settled_trade_ids.pop()
        self._settled_trade_ids.add(trade_id)

    async def _cancel_symbol_orders_isolated(self, symbol: str) -> int:
        """Cancels standard and algo orders for symbol in isolated blocks when authenticated."""
        if not getattr(self.client, "api_key", None):
            return 0
        cancelled = 0
        try:
            await self.client.cancel_all_open_orders(symbol)
            cancelled += 1
        except Exception as e:
            logger.warning(f"Error cancelling regular orders for {symbol}: {e}")
        try:
            await self.client.cancel_all_algo_orders(symbol)
            cancelled += 1
        except Exception as e:
            logger.warning(f"Error cancelling algo orders for {symbol}: {e}")
        return cancelled

    async def _verify_entry_order_fill(
        self,
        symbol: str,
        entry_order: Any,
        requested_qty: float,
        spec_step: float = 0.0,
    ) -> tuple[Any, float, bool]:
        """
        Verifies physical execution for authenticated entry orders (BF-01, Option A).
        Polls resting LIMIT/POST_ONLY orders briefly, cancels unfilled remainder without
        market chasing, reconciles partial fills without inflating qty, and aborts on 0 fill.
        """
        if not getattr(self.client, "api_key", None) or not isinstance(entry_order, dict):
            return entry_order, requested_qty, True

        order_status = str(entry_order.get("status") or "").upper()
        order_id = entry_order.get("orderId")
        exec_qty = _safe_float(entry_order.get("executedQty"))

        if order_status in ("NEW", "PARTIALLY_FILLED"):
            get_order_fn = getattr(self.client, "get_order", None)
            if order_id is not None and callable(get_order_fn):
                for _ in range(self._limit_fill_poll_attempts):
                    if self._limit_fill_poll_interval > 0:
                        await asyncio.sleep(self._limit_fill_poll_interval)
                    try:
                        polled = await get_order_fn(symbol, order_id)
                        if isinstance(polled, dict):
                            entry_order = polled
                            order_status = str(polled.get("status") or order_status).upper()
                            exec_qty = max(exec_qty, _safe_float(polled.get("executedQty")))
                            if order_status in ("FILLED", "CANCELED", "EXPIRED", "REJECTED"):
                                break
                    except Exception as poll_err:
                        logger.debug(f"Polling entry order {order_id} on {symbol} failed: {poll_err}")

            if order_status in ("NEW", "PARTIALLY_FILLED"):
                cancel_res = None
                cancel_ok = False
                cancel_order_fn = getattr(self.client, "cancel_order", None)
                if order_id is not None and callable(cancel_order_fn):
                    try:
                        cancel_res = await cancel_order_fn(symbol, order_id)
                        cancel_ok = True
                    except Exception as c_err:
                        if "-2011" in str(c_err) or "unknown order" in str(c_err).lower():
                            cancel_ok = True
                            if callable(get_order_fn):
                                try:
                                    latest = await get_order_fn(symbol, order_id)
                                    if isinstance(latest, dict):
                                        cancel_res = latest
                                except Exception:
                                    pass
                        else:
                            logger.warning(f"Single cancel_order failed for {symbol} #{order_id}: {c_err}")

                if not cancel_ok:
                    try:
                        await self.client.cancel_all_open_orders(symbol)
                        cancel_ok = True
                    except Exception as ca_err:
                        logger.critical(f"Failed to cancel resting entry order on {symbol} #{order_id}: {ca_err}")
                        if exec_qty <= 0:
                            await self.event_bus.emit("order_error", {
                                "symbol": symbol,
                                "order_type": "LIMIT_CANCEL_FAILED_MANUAL_CHECK",
                                "error": str(ca_err),
                                "order_id": order_id,
                            })
                            return entry_order, 0.0, False

                if isinstance(cancel_res, dict):
                    entry_order = cancel_res
                    order_status = str(cancel_res.get("status") or "CANCELED").upper()
                    exec_qty = max(exec_qty, _safe_float(cancel_res.get("executedQty")))

                if exec_qty > 0 and _safe_float(entry_order.get("avgPrice")) <= 0 and order_id is not None and callable(get_order_fn):
                    try:
                        hydrated = await get_order_fn(symbol, order_id)
                        if isinstance(hydrated, dict):
                            entry_order = hydrated
                            exec_qty = max(exec_qty, _safe_float(hydrated.get("executedQty")))
                    except Exception:
                        pass

        if order_status in ("", "FILLED"):
            final_qty = _floor_qty_to_step(exec_qty, spec_step) if exec_qty > 0 else requested_qty
            return entry_order, final_qty, (final_qty > 0)

        if exec_qty > 0:
            final_qty = _floor_qty_to_step(exec_qty, spec_step)
            logger.info(
                f"[BF-01] Partial entry fill confirmed on {symbol} (status={order_status}): "
                f"continuing with executedQty={final_qty} (requested={requested_qty})."
            )
            return entry_order, final_qty, (final_qty > 0)

        logger.warning(
            f"[BF-01 Option A] Entry order for {symbol} exited unfilled (status={order_status}, executedQty=0). "
            f"Aborting entry without SQLite open or market chase."
        )
        return entry_order, 0.0, False

    async def execute_approved_trade(
        self,
        symbol: str,
        action: str,  # LONG or SHORT
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        quantity: float,
        order_type: str = "LIMIT",
        leverage: Optional[int] = None,
        suggested_price: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Executes parent entry order and places protective Stop-Loss and Take-Profit orders.
        Strictly applies TR-002: SL uses closePosition=True, TP uses reduceOnly=True + qty_float.
        Strictly applies BR-008 & TR-031: Fail-closed pre-flight balance & margin validation.
        """
        side = "BUY" if action == "LONG" else "SELL"
        exit_side = "SELL" if action == "LONG" else "BUY"
        active_leverage = leverage if (leverage is not None and leverage > 0) else self.leverage

        # 0. Fail-Closed Ban Gate, Leverage Sync, and Pre-Flight Margin Check (BF-03 / TR-031)
        avail_balance = 0.0 if self.client.api_key else 1000.0
        if self.client.api_key:
            if is_client_banned(self.client):
                logger.error(f"Aborting entry order for {symbol}: Binance REST rate-limit ban active.")
                return None

            try:
                if hasattr(self.client, "set_margin_type"):
                    await self.client.set_margin_type(symbol, "ISOLATED")
                await self.client.set_leverage(symbol, active_leverage)
                logger.info(f"Synchronized exchange margin type (ISOLATED) and leverage ({active_leverage}x) for {symbol}.")
            except Exception as e:
                logger.warning(f"Could not sync margin type/leverage for {symbol}: {e}")

            if is_client_banned(self.client):
                logger.error(f"Aborting entry order for {symbol}: Binance REST rate-limit ban triggered during leverage sync.")
                return None

            try:
                try:
                    bal_val = await self.client.get_account_balance(raise_on_error=True)
                except TypeError:
                    bal_val = await self.client.get_account_balance()
                avail_balance = float(bal_val)
            except Exception as e:
                logger.error(f"Aborting entry order for {symbol}: pre-flight balance fetch failed: {e}")
                return None

            if is_client_banned(self.client) or avail_balance <= 0.0:
                logger.error(
                    f"Aborting entry order for {symbol}: fail-closed zero/invalid available balance (${avail_balance:.2f}) or active ban."
                )
                return None

            notional = quantity * entry_price
            margin_required = notional / active_leverage
            # If margin required exceeds 80% of available balance, dynamically clamp quantity to safe 60%
            if margin_required > (avail_balance * 0.80):
                safe_notional = avail_balance * 0.60 * active_leverage
                new_qty = safe_notional / entry_price if entry_price > 0 else 0.0
                logger.warning(
                    f"[Pre-Flight Margin Gate] Required margin (${margin_required:.2f}) exceeds available balance (${avail_balance:.2f}). "
                    f"Clamping quantity from {quantity} to {new_qty:.4f}."
                )
                quantity = new_qty

        # Format quantity and price precision according to Binance Futures step/tick sizes
        if hasattr(self.client, "round_quantity"):
            try:
                rq = self.client.round_quantity(symbol, quantity)
                if isinstance(rq, (int, float)):
                    quantity = rq
            except Exception:
                quantity = round(float(quantity), 4)
        if quantity <= 0:
            logger.error(f"Aborting entry order for {symbol}: rounded quantity is zero/negative ({quantity}).")
            return None

        if hasattr(self.client, "round_price"):
            try:
                rp = self.client.round_price(symbol, entry_price)
                if isinstance(rp, (int, float)):
                    entry_price = rp
            except Exception:
                pass
            try:
                r_sl = self.client.round_price(symbol, stop_loss)
                if isinstance(r_sl, (int, float)):
                    stop_loss = r_sl
            except Exception:
                pass
            try:
                r_tp = self.client.round_price(symbol, take_profit)
                if isinstance(r_tp, (int, float)):
                    take_profit = r_tp
            except Exception:
                pass

        # Pre-flight exchange MIN_NOTIONAL promotion check (bounded by 50% margin and 3.0% SL risk cap)
        spec_step = 0.0
        if hasattr(self.client, "get_symbol_spec"):
            try:
                spec = self.client.get_symbol_spec(symbol)
                spec_min_notional = float(
                    getattr(spec, "min_notional", 0.0) if not isinstance(spec, dict) else (spec.get("min_notional") or 0.0)
                ) if spec else 0.0
                spec_step = float(
                    getattr(spec, "step_size", 0.0) if not isinstance(spec, dict) else (spec.get("step_size") or 0.0)
                ) if spec else 0.0
                eff_price = min(entry_price, float(suggested_price)) if (suggested_price and float(suggested_price) > 0) else entry_price
                if spec_min_notional > 0 and eff_price > 0 and (quantity * eff_price) < spec_min_notional:
                    sl_dist = abs(entry_price - stop_loss)
                    if spec_step > 0:
                        promoted_qty = quantize_qty_to_step(
                            (spec_min_notional * 1.02) / eff_price,
                            spec_step,
                            rounding=ROUND_CEILING,
                        )
                        if hasattr(self.client, "round_quantity"):
                            rq2 = self.client.round_quantity(symbol, promoted_qty)
                            if isinstance(rq2, (int, float)):
                                promoted_qty = rq2
                        margin_ok = ((promoted_qty * entry_price) / active_leverage) <= (avail_balance * 0.50)
                        risk_ok = sl_dist <= 0 or ((promoted_qty * sl_dist) <= (avail_balance * 0.030))
                        if margin_ok and risk_ok and (promoted_qty * eff_price) >= spec_min_notional:
                            logger.info(
                                f"[Min-Notional Gate] Promoting quantity from {quantity} to {promoted_qty} "
                                f"to satisfy exchange min_notional ${spec_min_notional:.2f} within margin/risk caps."
                            )
                            quantity = promoted_qty
                    if self.client.api_key and (quantity * eff_price) < spec_min_notional:
                        logger.error(
                            f"Aborting entry order for {symbol}: notional ${quantity * eff_price:.2f} below min_notional "
                            f"${spec_min_notional:.2f} and promotion exceeds 50% margin or 3.0% SL risk cap."
                        )
                        return None
            except Exception as spec_err:
                logger.debug(f"Could not evaluate symbol_spec min_notional in ExecutionService: {spec_err}")

        # Final margin solvency check
        if self.client.api_key:
            final_margin = (quantity * entry_price) / active_leverage
            if final_margin > avail_balance:
                logger.error(
                    f"Aborting entry order: Margin required (${final_margin:.2f}) strictly exceeds available balance (${avail_balance:.2f})."
                )
                return None

        logger.info(f"Executing {action} order on {symbol}: qty={quantity}, entry={entry_price}, SL={stop_loss}, TP={take_profit}")

        # 1. Place Primary Entry Order (wired with Sniper POST_ONLY GTX / LIMIT GTC / MARKET)
        entry_time_iso = datetime.now(timezone.utc).isoformat()
        try:
            is_testnet = getattr(self.client, "testnet", True)
            req_type = (order_type or "LIMIT").upper()
            limit_price = entry_price
            if suggested_price and float(suggested_price) > 0:
                limit_price = float(suggested_price)
                if hasattr(self.client, "round_price"):
                    limit_price = round_price_with_client(self.client, symbol, limit_price)

            effective_order_type = "MARKET" if (is_testnet or req_type == "MARKET" or not self.client.api_key) else req_type
            if effective_order_type == "MARKET":
                entry_order = await self.client.create_order(
                    symbol=symbol,
                    side=side,
                    order_type="MARKET",
                    quantity=quantity
                ) if self.client.api_key else {"orderId": int(time.time() * 1000), "status": "FILLED", "avgPrice": str(entry_price)}
            elif effective_order_type == "POST_ONLY":
                try:
                    entry_order = await self.client.create_order(
                        symbol=symbol,
                        side=side,
                        order_type="LIMIT",
                        quantity=quantity,
                        price=limit_price,
                        time_in_force="GTX",
                    )
                except Exception as gtx_err:
                    if "-5022" in str(gtx_err) or "post only" in str(gtx_err).lower():
                        logger.warning(f"[ExecutionService] POST_ONLY GTX rejected (-5022) for {symbol}; falling back to MARKET.")
                        entry_order = await self.client.create_order(
                            symbol=symbol,
                            side=side,
                            order_type="MARKET",
                            quantity=quantity,
                        )
                    else:
                        raise
            else:
                entry_order = await self.client.create_order(
                    symbol=symbol,
                    side=side,
                    order_type="LIMIT",
                    quantity=quantity,
                    price=limit_price,
                    time_in_force="GTC",
                )
        except Exception as e:
            logger.error(f"Failed to place entry order: {e}")
            return None

        # BF-01: Verify entry order actually filled (Option A — cancel & abort if unfilled)
        entry_order, quantity, fill_ok = await self._verify_entry_order_fill(
            symbol=symbol,
            entry_order=entry_order,
            requested_qty=quantity,
            spec_step=spec_step,
        )
        if not fill_ok or quantity <= 0:
            return None

        # TR-029: Capture Real Executed Fill Price & Adjust Brackets for Real Slippage
        real_entry_price = entry_price
        if isinstance(entry_order, dict):
            try:
                avg_p = float(entry_order.get("avgPrice") or 0.0)
                if avg_p > 0:
                    real_entry_price = avg_p
                else:
                    cum_quote = float(entry_order.get("cumQuote") or 0.0)
                    exec_qty = float(entry_order.get("executedQty") or 0.0)
                    if cum_quote > 0 and exec_qty > 0:
                        real_entry_price = cum_quote / exec_qty
            except Exception as parse_err:
                logger.debug(f"Could not parse real fill price from order payload: {parse_err}")

        # If real fill price differed due to slippage/spread, re-synchronize SL and TP distances
        if real_entry_price > 0 and abs(real_entry_price - entry_price) > 0:
            logger.info(f"Synchronizing fill slippage: signal ${entry_price} -> actual fill ${real_entry_price:.6f}")
            price_delta = real_entry_price - entry_price
            stop_loss = round_price_with_client(self.client, symbol, stop_loss + price_delta)
            take_profit = round_price_with_client(self.client, symbol, take_profit + price_delta)
            entry_price = real_entry_price

        # 2. Record trade in SQLite database with stop_loss, take_profit, and leverage
        trade_id = await self.db.record_trade_entry(
            symbol=symbol,
            side=action,
            entry_price=entry_price,
            qty=quantity,
            stop_loss=stop_loss,
            take_profit=take_profit,
            leverage=active_leverage
        )

        # 3. Place Protective Orders (TR-002 & TR-024: Dedicated Binance Algo Order API with Fail-Closed Defense)
        if self.client.api_key:
            sl_placed = False
            sl_error_msg = ""
            for attempt in range(2):
                try:
                    # Stop Loss: dedicated Algo Order with triggerPrice and reduceOnly
                    await self.client.create_algo_order(
                        symbol=symbol,
                        side=exit_side,
                        order_type="STOP_MARKET",
                        trigger_price=stop_loss,
                        quantity=quantity,
                        reduce_only=True
                    )
                    logger.info(f"Protective Algo Stop-Loss placed at {stop_loss} for {symbol} (attempt {attempt + 1})")
                    sl_placed = True
                    break
                except Exception as e:
                    sl_error_msg = str(e)
                    logger.warning(f"Failed to place Algo Stop Loss on attempt {attempt + 1} for {symbol}: {e}")
                    if attempt == 0:
                        await asyncio.sleep(0.5)

            # TR-024 + BF-05: EMERGENCY FAIL-CLOSED ABORT VIA SSOT SETTLEMENT
            if not sl_placed:
                logger.critical(
                    f"🚨 [FAIL-CLOSED] Protective Stop Loss rejected by exchange for {symbol}! "
                    f"Triggering EMERGENCY ABORT & MARKET LIQUIDATION to eliminate naked position risk!"
                )
                trade_dict = {
                    "id": trade_id,
                    "symbol": symbol,
                    "side": action,
                    "entry_price": entry_price,
                    "qty": quantity,
                    "stop_loss": stop_loss,
                    "take_profit": take_profit,
                    "leverage": active_leverage,
                    "entry_time": entry_time_iso,
                }
                close_ok = False
                async with self.get_symbol_lock(symbol):
                    try:
                        await self.client.close_position_market(symbol, action, quantity)
                        close_ok = True
                    except Exception as close_err:
                        if _is_already_flat_error(close_err):
                            close_ok = True
                        else:
                            logger.critical(f"CRITICAL: Emergency fail-closed market close FAILED for {symbol}: {close_err}")

                    if close_ok:
                        await self.settle_and_record_exit(
                            trade=trade_dict,
                            exit_price=entry_price,
                            exit_reason="EMERGENCY ABORT: Protective Stop Loss rejected by exchange. Position flattened immediately to prevent naked risk.",
                            cancel_orders=True,
                        )

                await self.event_bus.emit("order_error", {
                    "symbol": symbol,
                    "order_type": "STOP_LOSS_ALGO_FAILED_EMERGENCY_ABORT",
                    "error": sl_error_msg,
                    "price": stop_loss,
                    "trade_id": trade_id
                })
                await self.event_bus.emit("emergency_panic", {
                    "symbol": symbol,
                    "reason": f"TR-024 Fail-Closed Abort: SL rejected ({sl_error_msg[:100]})",
                    "action": "POSITION_FLATTENED" if close_ok else "CLOSE_FAILED_POSITION_STILL_OPEN",
                })
                return None

            try:
                # Take Profit: dedicated Algo Order with triggerPrice and reduceOnly
                await self.client.create_algo_order(
                    symbol=symbol,
                    side=exit_side,
                    order_type="TAKE_PROFIT_MARKET",
                    trigger_price=take_profit,
                    quantity=quantity,
                    reduce_only=True
                )
                logger.info(f"Protective Algo Take-Profit placed at {take_profit} for {symbol}")
            except Exception as e:
                logger.error(f"Failed to place Algo Take Profit: {e}")
                await self.event_bus.emit("order_error", {
                    "symbol": symbol,
                    "order_type": "TAKE_PROFIT_ALGO",
                    "error": str(e),
                    "price": take_profit
                })

        # 4. Emit Trade Executed Event
        rr_val = round(abs(take_profit - entry_price) / abs(entry_price - stop_loss), 2) if abs(entry_price - stop_loss) > 0 else 2.0
        trade_event = {
            "trade_id": trade_id,
            "symbol": symbol,
            "side": action,
            "entry_price": entry_price,
            "qty": quantity,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "leverage": active_leverage,
            "rr_ratio": rr_val,
            "status": "OPEN"
        }
        await self.event_bus.emit("trade_executed", trade_event)

        return trade_event

    async def settle_and_record_exit(
        self,
        trade: Dict[str, Any],
        exit_price: float,
        exit_reason: str,
        cancel_orders: bool = True,
        holding_time_minutes: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Single source of truth for trade exit settlement:
        reconciles fill price & commission from Binance userTrades, cancels open/algo orders,
        atomically persists exit to SQLite, and emits trade_closed once with bracket metadata.
        """
        trade_id = int(trade["id"])
        symbol = str(trade["symbol"]).upper()
        side = str(trade["side"]).upper()
        entry_price = float(trade["entry_price"])
        qty = float(trade.get("qty") if "qty" in trade else trade.get("quantity", 0.0))
        lev = int(trade.get("leverage") or self.leverage)

        if trade_id in self._settled_trade_ids:
            logger.debug(f"Trade #{trade_id} ({symbol}) already settled; suppressing duplicate settlement.")
            return {
                "trade_id": trade_id,
                "symbol": symbol,
                "side": side,
                "entry_price": entry_price,
                "exit_price": exit_price,
                "qty": qty,
                "realized_pnl": 0.0,
                "commission": 0.0,
                "reason": exit_reason,
                "already_settled": True,
            }

        exit_price = round_price_with_client(self.client, symbol, exit_price)

        entry_time_val = trade.get("entry_time") or trade.get("created_at")
        parsed_entry = _parse_iso_ts(entry_time_val)
        entry_time_ms = int(parsed_entry.timestamp() * 1000) if parsed_entry else 0
        parsed_exit = _parse_iso_ts(trade.get("exit_time"))
        now_ms = int(time.time() * 1000)
        if parsed_exit:
            upper_time_ms: Optional[int] = int(parsed_exit.timestamp() * 1000) + 60_000
        elif entry_time_ms > 0 and entry_time_ms <= (now_ms + 60_000):
            upper_time_ms = now_ms + 60_000
        else:
            upper_time_ms = None

        tot_commission = 0.0
        tot_realized = 0.0
        has_exchange_realized = False
        is_banned = is_client_banned(self.client)
        if getattr(self.client, "api_key", None) and not is_banned:
            try:
                recent_fills = None
                if hasattr(self.client, "get_latest_user_trades"):
                    start_t = max(0, entry_time_ms - 5000) if entry_time_ms > 0 else None
                    if upper_time_ms is not None:
                        try:
                            recent_fills = await self.client.get_latest_user_trades(
                                symbol, limit=50, start_time=start_t, end_time=upper_time_ms
                            )
                        except TypeError:
                            recent_fills = await self.client.get_latest_user_trades(
                                symbol, limit=50, start_time=start_t
                            )
                    else:
                        recent_fills = await self.client.get_latest_user_trades(
                            symbol, limit=50, start_time=start_t
                        )

                if recent_fills and isinstance(recent_fills, list):
                    close_side = "SELL" if side == "LONG" else "BUY"
                    matching_fills = [
                        f for f in recent_fills
                        if isinstance(f, dict)
                        and str(f.get("side", "")).upper() == close_side
                        and (entry_time_ms == 0 or float(f.get("time", 0)) >= (entry_time_ms - 5000))
                        and (upper_time_ms is None or float(f.get("time", 0)) <= upper_time_ms)
                    ]
                    if matching_fills:
                        matching_fills.sort(
                            key=lambda f: (_safe_float(f.get("time")), int(f.get("id", 0) or 0)),
                            reverse=(entry_time_ms == 0),
                        )
                        tot_qty = 0.0
                        tot_quote = 0.0
                        for f in matching_fills:
                            f_qty = _safe_float(f.get("qty"))
                            if f_qty <= 0:
                                continue
                            f_price = _safe_float(f.get("price"))
                            f_comm = _safe_float(f.get("commission"))
                            f_rpnl = _safe_float(f.get("realizedPnl"))
                            if qty > 0:
                                remaining = qty - tot_qty
                                if remaining <= 1e-9:
                                    break
                                if f_qty <= remaining * (1.0 + 1e-6):
                                    ratio = 1.0
                                    take_qty = f_qty
                                else:
                                    ratio = remaining / f_qty
                                    take_qty = remaining
                            else:
                                ratio = 1.0
                                take_qty = f_qty
                            tot_qty += take_qty
                            tot_quote += f_price * take_qty
                            tot_commission += f_comm * ratio
                            tot_realized += f_rpnl * ratio
                            if qty > 0 and tot_qty >= qty * (1.0 - 1e-6):
                                break

                        if tot_qty > 0 and tot_quote > 0:
                            real_vwap = tot_quote / tot_qty
                            if hasattr(self.client, "round_price"):
                                try:
                                    r_vwap = self.client.round_price(symbol, real_vwap)
                                    exit_price = float(r_vwap) if isinstance(r_vwap, (int, float)) else round(real_vwap, 6)
                                except Exception:
                                    exit_price = round(real_vwap, 6)
                            else:
                                exit_price = round(real_vwap, 6)
                        if abs(tot_realized) > 0.0001:
                            has_exchange_realized = True
            except Exception as fill_err:
                logger.debug(f"Could not fetch userTrades for exact fill reconciliation on {symbol}: {fill_err}")

        if has_exchange_realized:
            realized_pnl = round(tot_realized, 2)
        else:
            pnl = (exit_price - entry_price) * qty if side == "LONG" else (entry_price - exit_price) * qty
            realized_pnl = round(pnl, 2)

        if cancel_orders and getattr(self.client, "api_key", None) and not is_banned:
            await self._cancel_symbol_orders_isolated(symbol)

        if hasattr(self.client, "invalidate_positions_cache"):
            self.client.invalidate_positions_cache()

        updated = await self.db.record_trade_exit(
            trade_id=trade_id,
            exit_price=exit_price,
            realized_pnl=realized_pnl,
            commission=round(tot_commission, 4)
        )
        if isinstance(updated, bool):
            self._mark_trade_settled(trade_id)

        if holding_time_minutes is None:
            holding_time_minutes = 15.0
            if parsed_entry:
                holding_time_minutes = max(0.5, (datetime.now(timezone.utc) - parsed_entry).total_seconds() / 60.0)

        close_payload = {
            "trade_id": trade_id,
            "symbol": symbol,
            "side": side,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "qty": qty,
            "realized_pnl": realized_pnl,
            "commission": round(tot_commission, 4),
            "reason": exit_reason,
            "leverage": lev,
            "stop_loss": float(trade.get("stop_loss") or 0.0) or None,
            "take_profit": float(trade.get("take_profit") or 0.0) or None,
            "trailing_stop": float(trade.get("trailing_stop") or 0.0) or None,
            "holding_time_minutes": round(float(holding_time_minutes), 1),
        }
        if updated is False:
            logger.info(f"Trade #{trade_id} ({symbol}) already CLOSED in SQLite; skipping duplicate trade_closed emission.")
            close_payload["already_settled"] = True
            return close_payload

        await self.event_bus.emit("trade_closed", close_payload)
        return close_payload

    async def close_position_manual(self, symbol: str) -> Dict[str, Any]:
        """
        Manually closes an active futures position on Binance FIRST, then cancels
        regular/algo orders and settles corresponding SQLite trades (BF-04).
        """
        sym = str(symbol).upper()
        logger.warning(f"MANUAL CLOSE INITIATED for {sym}!")
        closed_count = 0
        realized_pnl = 0.0

        async with self.get_symbol_lock(sym):
            try:
                open_pos_list = await self.client.get_open_positions(sym)
            except Exception as pos_err:
                logger.error(f"Manual close aborted for {sym}: failed to query open positions: {pos_err}")
                open_pos_list = None

            if self.client.api_key and open_pos_list is None:
                return {
                    "success": False,
                    "message": f"Cannot verify/close {sym}: exchange position query unavailable or rate-limit banned. Protective orders preserved.",
                    "closed_positions_count": 0,
                    "realized_pnl": 0.0,
                }

            # Close live positions on Binance FIRST before cancelling protective SL/TP orders
            for p in (open_pos_list or []):
                try:
                    if self.client.api_key and p.get("size", 0) > 0:
                        await self.client.close_position_market(p["symbol"], p["side"], p["size"])
                    closed_count += 1
                    realized_pnl += p.get("unrealized_pnl", 0.0)
                except Exception as e:
                    if _is_already_flat_error(e):
                        closed_count += 1
                    else:
                        logger.error(
                            f"Manual close failed executing market close for {p.get('symbol', sym)}: {e}. "
                            f"Keeping protective SL/TP orders intact and SQLite OPEN."
                        )
                        return {
                            "success": False,
                            "message": f"Failed to flatten {sym} on exchange: {e}",
                            "error": str(e),
                            "closed_positions_count": closed_count,
                            "realized_pnl": round(realized_pnl, 2),
                        }

            # Confirmed flat: now cancel standard open orders and algo conditional orders
            await self._cancel_symbol_orders_isolated(sym)

            if hasattr(self.client, "invalidate_positions_cache"):
                self.client.invalidate_positions_cache()

            open_trades = await self.db.get_open_trades(sym)
            settled_realized_pnl = 0.0
            has_settled_trade = False
            for t in open_trades:
                exit_price = 0.0
                try:
                    ticker = await self.client.get_ticker_price(sym)
                    if ticker > 0:
                        exit_price = ticker
                except Exception:
                    pass

                if exit_price <= 0.0 and open_pos_list:
                    matching_pos = next(
                        (p for p in open_pos_list if str(p.get("symbol", "")).upper() == sym and str(p.get("side", "")).upper() == str(t["side"]).upper()),
                        next((p for p in open_pos_list if str(p.get("symbol", "")).upper() == sym), None)
                    )
                    if matching_pos:
                        mark_p = float(matching_pos.get("mark_price") or 0.0)
                        entry_p = float(matching_pos.get("entry_price") or 0.0)
                        exit_price = mark_p if mark_p > 0 else entry_p

                if exit_price <= 0.0:
                    exit_price = float(t["entry_price"])

                settled = await self.settle_and_record_exit(
                    trade=t,
                    exit_price=exit_price,
                    exit_reason="MANUAL DASHBOARD CLOSE",
                    cancel_orders=False,
                )
                if isinstance(settled, dict) and not settled.get("already_settled"):
                    settled_realized_pnl += float(settled.get("realized_pnl", 0.0))
                    has_settled_trade = True

        return {
            "success": True,
            "message": f"Position for {sym} closed successfully. Settled {len(open_trades)} SQLite trades, {closed_count} Binance positions.",
            "closed_positions_count": closed_count,
            "realized_pnl": round(settled_realized_pnl if has_settled_trade else realized_pnl, 2)
        }

    async def emergency_panic_close(self, symbol: Optional[str] = None) -> Dict[str, Any]:
        """
        Emergency Panic: Flattens live positions FIRST, then cancels open regular & algo orders
        and settles SQLite trades per symbol under symbol lock (BF-04).
        """
        target_display = symbol.upper() if symbol else "ALL SYMBOLS"
        logger.warning(f"EMERGENCY PANIC INITIATED for {target_display}!")
        cancelled_count = 0
        closed_count = 0
        failed_symbols: list[str] = []

        target_symbols: set[str] = set()
        if symbol:
            target_symbols.add(str(symbol).upper())

        open_trades = []
        try:
            open_trades = await self.db.get_open_trades(symbol)
            for t in open_trades:
                target_symbols.add(str(t["symbol"]).upper())
        except Exception as e:
            logger.warning(f"Error reading open trades during panic: {e}")

        positions_fetched = False
        positions = []
        try:
            raw_positions = await self.client.get_open_positions(symbol)
            if isinstance(raw_positions, list):
                positions_fetched = True
                positions = raw_positions
                for p in positions:
                    target_symbols.add(str(p["symbol"]).upper())
        except Exception as e:
            logger.error(f"Error fetching open positions during panic: {e}")

        pos_by_sym: Dict[str, list[Dict[str, Any]]] = {}
        for p in positions:
            pos_by_sym.setdefault(str(p["symbol"]).upper(), []).append(p)

        trades_by_sym: Dict[str, list[Dict[str, Any]]] = {}
        for t in open_trades:
            trades_by_sym.setdefault(str(t["symbol"]).upper(), []).append(t)

        for sym in sorted(target_symbols):
            async with self.get_symbol_lock(sym):
                sym_failed = False
                if self.client.api_key and not positions_fetched:
                    # Exchange position snapshot unavailable (ban/API error): do NOT treat as flat
                    sym_trades = trades_by_sym.get(sym, [])
                    if is_client_banned(self.client) or not sym_trades:
                        sym_failed = True
                    else:
                        for t in sym_trades:
                            try:
                                if float(t.get("qty") or 0) > 0:
                                    await self.client.close_position_market(sym, t["side"], t["qty"])
                                closed_count += 1
                            except Exception as e:
                                if _is_already_flat_error(e):
                                    closed_count += 1
                                else:
                                    logger.error(f"Panic close failed for {sym} (unknown exchange state): {e}")
                                    sym_failed = True
                                    break
                else:
                    for p in pos_by_sym.get(sym, []):
                        try:
                            if self.client.api_key and p.get("size", 0) > 0:
                                await self.client.close_position_market(p["symbol"], p["side"], p["size"])
                            closed_count += 1
                        except Exception as e:
                            if _is_already_flat_error(e):
                                closed_count += 1
                            else:
                                logger.error(
                                    f"Panic market close failed for {sym}: {e}. "
                                    f"Preserving protective SL/TP orders and SQLite OPEN state."
                                )
                                sym_failed = True
                                break

                if sym_failed:
                    failed_symbols.append(sym)
                    continue

                cancelled_count += await self._cancel_symbol_orders_isolated(sym)

                if hasattr(self.client, "invalidate_positions_cache"):
                    self.client.invalidate_positions_cache()

                try:
                    for t in trades_by_sym.get(sym, []):
                        exit_price = float(t["entry_price"])
                        try:
                            ticker = await self.client.get_ticker_price(sym)
                            if ticker and ticker > 0:
                                exit_price = ticker
                        except Exception:
                            pass
                        await self.settle_and_record_exit(
                            trade=t,
                            exit_price=exit_price,
                            exit_reason="EMERGENCY PANIC FLATTEN",
                            cancel_orders=False,
                        )
                except Exception as e:
                    logger.warning(f"Error settling trades in DB during panic for {sym}: {e}")

        result = {
            "success": len(failed_symbols) == 0,
            "message": (
                f"Emergency panic executed for {target_display}. Orders cancelled: {cancelled_count}, "
                f"Positions closed: {closed_count}, Failed symbols: {failed_symbols}."
            ),
            "closed_positions_count": closed_count,
            "cancelled_orders_count": cancelled_count,
            "failed_symbols": failed_symbols,
        }
        await self.event_bus.emit("emergency_panic", result)
        return result

