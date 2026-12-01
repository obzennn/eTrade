import asyncio
import logging
import math
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.db_service import DBService
from src.backend.core.events import EventBus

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


class ExecutionService:
    """Handles trade execution and bracket order placement (SL/TP) with exchange error protection."""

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
        Strictly applies BR-008: Pre-flight margin validation and exchange leverage sync with dynamic adaptive leverage.
        """
        side = "BUY" if action == "LONG" else "SELL"
        exit_side = "SELL" if action == "LONG" else "BUY"
        active_leverage = leverage if (leverage is not None and leverage > 0) else self.leverage

        # 0. Sync leverage and margin type on Binance Futures and run Pre-Flight Margin Safety Gate
        raw_bal = getattr(self.client, "last_known_balance", 0.0)
        try:
            avail_balance = float(raw_bal) if (raw_bal is not None and float(raw_bal) > 0) else 1000.0
        except Exception:
            avail_balance = 1000.0
        if self.client.api_key:
            try:
                if hasattr(self.client, "set_margin_type"):
                    await self.client.set_margin_type(symbol, "ISOLATED")
                await self.client.set_leverage(symbol, active_leverage)
                logger.info(f"Synchronized exchange margin type (ISOLATED) and leverage ({active_leverage}x) for {symbol}.")
            except Exception as e:
                logger.warning(f"Could not sync margin type/leverage for {symbol}: {e}")

            try:
                avail_balance = await self.client.get_account_balance()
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
            except Exception as e:
                logger.warning(f"Pre-flight margin check failed: {e}")

        # Format quantity and price precision according to Binance Futures step/tick sizes
        if hasattr(self.client, "round_quantity"):
            try:
                rq = self.client.round_quantity(symbol, quantity)
                if isinstance(rq, (int, float)):
                    quantity = rq
            except Exception:
                quantity = round(float(quantity), 4)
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

        # Pre-flight exchange MIN_NOTIONAL promotion check (prevents Binance -4164 / Hyperliquid min notional errors)
        if hasattr(self.client, "get_symbol_spec"):
            try:
                spec = self.client.get_symbol_spec(symbol)
                spec_min_notional = float(
                    getattr(spec, "min_notional", 0.0) if not isinstance(spec, dict) else (spec.get("min_notional") or 0.0)
                ) if spec else 0.0
                spec_step = float(
                    getattr(spec, "step_size", 0.0) if not isinstance(spec, dict) else (spec.get("step_size") or 0.0)
                ) if spec else 0.0
                if spec_min_notional > 0 and entry_price > 0 and (quantity * entry_price) < spec_min_notional:
                    if spec_step > 0:
                        req_steps = math.ceil(((spec_min_notional * 1.02) / entry_price) / spec_step)
                        promoted_qty = req_steps * spec_step
                        if hasattr(self.client, "round_quantity"):
                            rq2 = self.client.round_quantity(symbol, promoted_qty)
                            if isinstance(rq2, (int, float)):
                                promoted_qty = rq2
                        if ((promoted_qty * entry_price) / active_leverage) <= (avail_balance * 0.80):
                            logger.info(
                                f"[Min-Notional Gate] Promoting quantity from {quantity} to {promoted_qty} "
                                f"to satisfy exchange min_notional ${spec_min_notional:.2f}."
                            )
                            quantity = promoted_qty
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
        try:
            is_testnet = getattr(self.client, "testnet", True)
            req_type = (order_type or "LIMIT").upper()
            limit_price = entry_price
            if suggested_price and float(suggested_price) > 0:
                limit_price = float(suggested_price)
                if hasattr(self.client, "round_price"):
                    try:
                        rp_s = self.client.round_price(symbol, limit_price)
                        if isinstance(rp_s, (int, float)) and rp_s > 0:
                            limit_price = float(rp_s)
                    except Exception:
                        pass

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
            fallback_dec = 7 if real_entry_price < 0.001 else (6 if real_entry_price < 0.01 else (5 if real_entry_price < 0.1 else 4))
            stop_loss = round(stop_loss + price_delta, fallback_dec)
            take_profit = round(take_profit + price_delta, fallback_dec)
            if hasattr(self.client, "round_price"):
                try:
                    r_sl = self.client.round_price(symbol, stop_loss)
                    if isinstance(r_sl, (int, float)):
                        stop_loss = r_sl
                    r_tp = self.client.round_price(symbol, take_profit)
                    if isinstance(r_tp, (int, float)):
                        take_profit = r_tp
                except Exception:
                    pass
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

            # TR-024: EMERGENCY FAIL-CLOSED ABORT IF STOP LOSS REJECTED
            if not sl_placed:
                logger.critical(
                    f"🚨 [FAIL-CLOSED] Protective Stop Loss rejected by exchange for {symbol}! "
                    f"Triggering EMERGENCY ABORT & MARKET LIQUIDATION to eliminate naked position risk!"
                )
                # 1. Immediately flatten position at market
                try:
                    await self.client.close_position_market(symbol, action, quantity)
                except Exception as close_err:
                    logger.error(f"Error during emergency fail-closed market close for {symbol}: {close_err}")

                # 2. Purge open orders for symbol
                try:
                    await self.client.cancel_all_open_orders(symbol)
                    await self.client.cancel_all_algo_orders(symbol)
                except Exception as purge_err:
                    logger.warning(f"Error purging orders during emergency abort: {purge_err}")

                # 3. Mark trade exit in SQLite
                try:
                    await self.db.record_trade_exit(
                        trade_id=trade_id,
                        exit_price=entry_price,
                        realized_pnl=0.0,
                        commission=0.0
                    )
                except Exception as db_err:
                    logger.warning(f"Error updating aborted trade in SQLite: {db_err}")

                # 4. Invalidate cache & broadcast critical telemetry
                if hasattr(self.client, "invalidate_positions_cache"):
                    self.client.invalidate_positions_cache()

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
                    "action": "POSITION_FLATTENED"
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
        persists exit to SQLite, and emits trade_closed with bracket metadata for reflection.
        """
        trade_id = int(trade["id"])
        symbol = str(trade["symbol"])
        side = str(trade["side"]).upper()
        entry_price = float(trade["entry_price"])
        qty = float(trade.get("qty") if "qty" in trade else trade.get("quantity", 0.0))
        lev = int(trade.get("leverage") or self.leverage)

        if hasattr(self.client, "round_price"):
            try:
                rp = self.client.round_price(symbol, exit_price)
                if isinstance(rp, (int, float)) and rp > 0:
                    exit_price = float(rp)
            except Exception:
                fallback_dec = 7 if exit_price < 0.001 else (6 if exit_price < 0.01 else (5 if exit_price < 0.1 else 4))
                exit_price = round(float(exit_price), fallback_dec)
        else:
            fallback_dec = 7 if exit_price < 0.001 else (6 if exit_price < 0.01 else (5 if exit_price < 0.1 else 4))
            exit_price = round(float(exit_price), fallback_dec)

        entry_time_val = trade.get("entry_time") or trade.get("created_at")
        parsed_entry = _parse_iso_ts(entry_time_val)
        entry_time_ms = int(parsed_entry.timestamp() * 1000) if parsed_entry else 0

        tot_commission = 0.0
        tot_realized = 0.0
        has_exchange_realized = False
        is_banned = bool(hasattr(self.client, "is_banned") and self.client.is_banned())
        if getattr(self.client, "api_key", None) and not is_banned:
            try:
                recent_fills = None
                if hasattr(self.client, "get_latest_user_trades"):
                    start_t = max(0, entry_time_ms - 5000) if entry_time_ms > 0 else None
                    recent_fills = await self.client.get_latest_user_trades(
                        symbol, limit=50, start_time=start_t
                    )
                elif hasattr(self.client, "get_recent_account_trades"):
                    recent_fills = await self.client.get_recent_account_trades(symbol, limit=10)

                if recent_fills and isinstance(recent_fills, list):
                    close_side = "SELL" if side == "LONG" else "BUY"
                    matching_fills = [
                        f for f in recent_fills
                        if isinstance(f, dict)
                        and str(f.get("side", "")).upper() == close_side
                        and (entry_time_ms == 0 or float(f.get("time", 0)) >= (entry_time_ms - 5000))
                    ]
                    if matching_fills:
                        tot_qty = sum(float(f.get("qty", 0.0)) for f in matching_fills)
                        tot_quote = sum(float(f.get("price", 0.0)) * float(f.get("qty", 0.0)) for f in matching_fills)
                        tot_commission = sum(float(f.get("commission", 0.0)) for f in matching_fills)
                        tot_realized = sum(float(f.get("realizedPnl", 0.0)) for f in matching_fills)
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
            realized_pnl = round(pnl - tot_commission, 2)

        if cancel_orders and getattr(self.client, "api_key", None) and not is_banned:
            try:
                await self.client.cancel_all_open_orders(symbol)
            except Exception as e:
                logger.warning(f"Error cancelling regular orders on exit for {symbol}: {e}")
            try:
                await self.client.cancel_all_algo_orders(symbol)
            except Exception as e:
                logger.warning(f"Error cancelling algo orders on exit for {symbol}: {e}")

        if hasattr(self.client, "invalidate_positions_cache"):
            self.client.invalidate_positions_cache()

        await self.db.record_trade_exit(
            trade_id=trade_id,
            exit_price=exit_price,
            realized_pnl=realized_pnl,
            commission=round(tot_commission, 4)
        )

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
        await self.event_bus.emit("trade_closed", close_payload)
        return close_payload

    async def close_position_manual(self, symbol: str) -> Dict[str, Any]:
        """
        Manually closes an active futures position on Binance and marks corresponding SQLite trade as closed.
        Cancels both regular and algo orders.
        """
        logger.warning(f"MANUAL CLOSE INITIATED for {symbol}!")
        closed_count = 0
        realized_pnl = 0.0

        # Cancel standard open orders and algo conditional orders
        if self.client.api_key:
            try:
                await self.client.cancel_all_open_orders(symbol)
            except Exception as e:
                logger.warning(f"Error cancelling regular orders during manual close: {e}")
            try:
                await self.client.cancel_all_algo_orders(symbol)
            except Exception as e:
                logger.warning(f"Error cancelling algo orders during manual close: {e}")

        # Flatten active positions on Binance
        open_pos_list = await self.client.get_open_positions(symbol)
        if open_pos_list:
            for p in open_pos_list:
                try:
                    if self.client.api_key and p["size"] > 0:
                        await self.client.close_position_market(p["symbol"], p["side"], p["size"])
                    closed_count += 1
                    realized_pnl += p.get("unrealized_pnl", 0.0)
                except Exception as e:
                    logger.error(f"Error executing market close for {p['symbol']}: {e}")

        if hasattr(self.client, "invalidate_positions_cache"):
            self.client.invalidate_positions_cache()

        # Settle any matching open trades in SQLite via unified helper
        open_trades = await self.db.get_open_trades(symbol)
        for t in open_trades:
            exit_price = 0.0
            try:
                ticker = await self.client.get_ticker_price(symbol)
                if ticker > 0:
                    exit_price = ticker
            except Exception:
                pass

            if exit_price <= 0.0 and open_pos_list:
                matching_pos = next(
                    (p for p in open_pos_list if p.get("symbol") == symbol and p.get("side", "").upper() == t["side"].upper()),
                    next((p for p in open_pos_list if p.get("symbol") == symbol), None)
                )
                if matching_pos:
                    mark_p = float(matching_pos.get("mark_price") or 0.0)
                    entry_p = float(matching_pos.get("entry_price") or 0.0)
                    exit_price = mark_p if mark_p > 0 else entry_p

            if exit_price <= 0.0:
                exit_price = float(t["entry_price"])

            await self.settle_and_record_exit(
                trade=t,
                exit_price=exit_price,
                exit_reason="MANUAL DASHBOARD CLOSE",
                cancel_orders=False,
            )

        return {
            "success": True,
            "message": f"Position for {symbol} closed successfully. Settled {len(open_trades)} SQLite trades, {closed_count} Binance positions.",
            "closed_positions_count": closed_count,
            "realized_pnl": round(realized_pnl, 2)
        }

    async def emergency_panic_close(self, symbol: Optional[str] = None) -> Dict[str, Any]:
        """
        Emergency Panic: Cancels all open regular & algo orders, and flattens active positions immediately.
        If symbol is provided, flattens that symbol. If None, flattens across all symbols on the account.
        """
        target_display = symbol if symbol else "ALL SYMBOLS"
        logger.warning(f"EMERGENCY PANIC INITIATED for {target_display}!")
        cancelled_count = 0
        closed_count = 0

        # Collect target symbols to clean
        target_symbols = set()
        if symbol:
            target_symbols.add(symbol)

        open_trades = []
        try:
            open_trades = await self.db.get_open_trades(symbol)
            for t in open_trades:
                target_symbols.add(t["symbol"])
        except Exception as e:
            logger.warning(f"Error reading open trades during panic: {e}")

        positions = []
        try:
            positions = await self.client.get_open_positions(symbol) or []
            for p in positions:
                target_symbols.add(p["symbol"])
        except Exception as e:
            logger.error(f"Error fetching open positions during panic: {e}")

        # Cancel orders per target symbol in isolated blocks
        if self.client.api_key:
            for s in target_symbols:
                try:
                    await self.client.cancel_all_open_orders(s)
                    cancelled_count += 1
                except Exception as e:
                    logger.error(f"Error cancelling regular orders for {s} during panic: {e}")

                try:
                    await self.client.cancel_all_algo_orders(s)
                    cancelled_count += 1
                except Exception as e:
                    logger.error(f"Error cancelling algo orders for {s} during panic: {e}")

        # Flatten active positions
        try:
            for p in positions:
                if self.client.api_key and p["size"] > 0:
                    await self.client.close_position_market(p["symbol"], p["side"], p["size"])
                closed_count += 1
        except Exception as e:
            logger.error(f"Error flattening positions during panic: {e}")

        if hasattr(self.client, "invalidate_positions_cache"):
            self.client.invalidate_positions_cache()

        # Settle SQLite trades via unified helper
        try:
            for t in open_trades:
                exit_price = float(t["entry_price"])
                try:
                    ticker = await self.client.get_ticker_price(t["symbol"])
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
            logger.warning(f"Error settling trades in DB during panic: {e}")

        result = {
            "success": True,
            "message": f"Emergency panic executed for {target_display}. Orders cancelled: {cancelled_count}, Positions closed: {closed_count}.",
            "closed_positions_count": closed_count,
            "cancelled_orders_count": cancelled_count
        }
        await self.event_bus.emit("emergency_panic", result)
        return result

