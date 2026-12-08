import asyncio
import contextlib
import logging
import os
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional, Set, List

from src.backend.config.settings import Config, APP_NAME
from src.backend.core.events import EventBus
from src.backend.services.db_service import DBService
from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.execution_service import ExecutionService, is_client_banned
from src.backend.services.risk_service import RiskService
from src.backend.services.data_fetcher import DataFetcher
from src.backend.agents.llm_client import LLMClient
from src.backend.agents.coordinator import AgentCouncilCoordinator
from src.backend.services.discord_notifier import DiscordNotifier
from src.backend.services.market_screener import MarketScreener
from src.backend.utils.indicators import calculate_atr

logger = logging.getLogger("TradingBot")


def _parse_iso_timestamp(ts_val: Any) -> Optional[datetime]:
    """
    Robustly parse an ISO timestamp string or datetime object into a timezone-aware UTC datetime.
    Handles 'Z' -> '+00:00', whitespace stripping, space/T variations, and attaches UTC tzinfo to naive inputs.
    """
    if not ts_val:
        return None
    if isinstance(ts_val, datetime):
        if ts_val.tzinfo is None:
            return ts_val.replace(tzinfo=timezone.utc)
        return ts_val.astimezone(timezone.utc)
    try:
        clean_str = str(ts_val).strip().replace("Z", "+00:00").replace("z", "+00:00")
        if " " in clean_str and "T" not in clean_str:
            clean_str = clean_str.replace(" ", "T")
        parsed = datetime.fromisoformat(clean_str)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


class TradingBot:
    """Master Trading Bot coordinating EventBus, AI Trading Council, Execution, and Risk."""
    _parse_iso_timestamp = staticmethod(_parse_iso_timestamp)

    def __init__(self, config: Optional[Config] = None):
        self.config = config or Config()
        self.start_time = time.time()
        self.running = False
        self._killswitch_notified = False
        self._background_tasks: Set[asyncio.Task] = set()
        self._last_exchange_info_refresh: float = 0.0

        # Core Components
        self.event_bus = EventBus()
        self.db = DBService(self.config.DB_PATH)

        # Binance Futures Exchange Client
        api_key = self.config.TESTNET_API_KEY if self.config.is_testnet else self.config.BINANCE_API_KEY
        api_secret = self.config.TESTNET_API_SECRET if self.config.is_testnet else self.config.BINANCE_API_SECRET
        self.binance_client = BinanceFuturesClient(
            api_key=api_key,
            api_secret=api_secret,
            testnet=self.config.is_testnet,
            event_bus=self.event_bus
        )
        logger.info(f"[ROUTER] Bound to Binance USD-M Futures (Testnet={self.config.is_testnet})")

        # AI Council Engine (Groq Cloud LPU + Deterministic Algorithmic Fallback)
        self.llm_client = LLMClient(
            groq_api_key=self.config.GROQ_API_KEY,
            groq_model=self.config.GROQ_MODEL,
            groq_fast_model=self.config.GROQ_FAST_MODEL,
            groq_timeout_seconds=self.config.GROQ_TIMEOUT_SECONDS,
            event_bus=self.event_bus
        )
        self.council_coordinator = AgentCouncilCoordinator(
            llm_client=self.llm_client,
            db_service=self.db,
            event_bus=self.event_bus,
            risk_per_trade_pct=self.config.RISK_PER_TRADE_PCT,
            max_daily_drawdown_pct=self.config.MAX_DAILY_DRAWDOWN_PCT,
            min_rr_ratio=self.config.MIN_RR_RATIO,
            leverage=self.config.LEVERAGE,
            dynamic_leverage_enabled=self.config.DYNAMIC_LEVERAGE_ENABLED,
            min_leverage=self.config.MIN_LEVERAGE,
            max_leverage=self.config.MAX_LEVERAGE,
            leverage_safety_buffer=self.config.LEVERAGE_SAFETY_BUFFER,
            macro_directional_lock_enabled=self.config.MACRO_DIRECTIONAL_LOCK_ENABLED,
            asian_session_defense_enabled=self.config.ASIAN_SESSION_DEFENSE_ENABLED,
            asian_session_risk_multiplier=self.config.ASIAN_SESSION_RISK_MULTIPLIER,
            min_sl_pct=getattr(self.config, "MIN_SL_PCT", 0.015),
            max_sl_pct=getattr(self.config, "MAX_SL_PCT", 0.030),
            max_risk_usdt=getattr(self.config, "MAX_RISK_PER_TRADE_USDT", 35.0)
        )

        # Services
        self.execution_service = ExecutionService(
            self.binance_client,
            self.db,
            self.event_bus,
            leverage=self.config.LEVERAGE
        )
        self.risk_service = RiskService(self.binance_client, self.db, self.config.MAX_DAILY_DRAWDOWN_PCT)
        self.data_fetcher = DataFetcher(
            binance_client=self.binance_client,
            event_bus=self.event_bus,
            symbol=self.config.SYMBOL,
            interval=self.config.TIMEFRAME,
            watchlist=getattr(self.config, "WATCHLIST", None),
            watchlist_mode=getattr(self.config, "WATCHLIST_MODE", "ALL"),
        )

        # Discord Webhook Notifier Integration (Outbound Alerts)
        self.discord_notifier = DiscordNotifier(
            webhook_url=self.config.DISCORD_WEBHOOK_URL,
            enabled=self.config.DISCORD_ENABLED
        )

        # Multi-Asset Market Screener (All-Perp Stage 0-2 Funnel & Session Intelligence - TR-034 / TR-036)
        watchlist_mode = getattr(self.config, "WATCHLIST_MODE", "ALL").upper()
        screener_watchlist = None if watchlist_mode == "ALL" else getattr(self.config, "WATCHLIST", None)
        self.market_screener = MarketScreener(
            binance_client=self.binance_client,
            watchlist=screener_watchlist,
            interval=self.config.TIMEFRAME,
            btc_min_equity=getattr(self.config, "BTC_MIN_EQUITY_THRESHOLD", 300.0),
            asian_session_defense_enabled=self.config.ASIAN_SESSION_DEFENSE_ENABLED,
            asian_session_confluence_min=self.config.ASIAN_SESSION_CONFLUENCE_MIN,
            data_fetcher=self.data_fetcher,
            report_ttl_seconds=30.0,
            watchlist_mode=watchlist_mode,
            top_k_limit=getattr(self.config, "TOP_K_SCREEN_LIMIT", 12),
            min_24h_quote_volume=getattr(self.config, "MIN_24H_QUOTE_VOLUME", 1000000.0),
        )
        self.last_screen_time: float = 0.0
        self.last_heartbeat_time: float = time.time()
        self.last_terminal_heartbeat: float = 0.0
        self.evaluating_trade = False
        self.last_evaluated_candle_time: Optional[int] = None
        self._last_evaluated_candle_by_symbol: Dict[str, Optional[int]] = {}
        self._symbol_switch_lock: Optional[asyncio.Lock] = None
        self._symbol_switch_lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self.last_evaluation_time: float = 0.0
        self.last_trade_closed_time: float = 0.0
        self.active_trade_peaks: Dict[int, Dict[str, Any]] = {}
        self._last_deferred_close_warn: Dict[Any, float] = {}

        # Subscribe to market updates & async notification events via robust handlers
        self.event_bus.subscribe("kline_update", self._on_kline_update)
        self.event_bus.subscribe("trade_executed", self._on_trade_executed)
        self.event_bus.subscribe("trade_closed", self._on_trade_closed)
        self.event_bus.subscribe("emergency_panic", self._on_emergency_panic)
        self.event_bus.subscribe("order_error", self._on_order_error)
        self.event_bus.subscribe("agent_consensus_approved", self._on_consensus_approved)
        self.event_bus.subscribe("position_reconciled", self._on_position_reconciled)
        self.event_bus.subscribe("api_rate_limit", self._on_api_rate_limit)

    def _get_symbol_switch_lock(self) -> asyncio.Lock:
        """Returns a loop-safe lock serializing active symbol switches and candle gate resets."""
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None
        if self._symbol_switch_lock is None or (cur_loop is not None and self._symbol_switch_lock_loop is not cur_loop):
            self._symbol_switch_lock = asyncio.Lock()
            self._symbol_switch_lock_loop = cur_loop
        return self._symbol_switch_lock

    async def _switch_active_symbol(self, target_symbol: str) -> None:
        """Atomically switches active symbol, updates per-symbol candle gate, and switches DataFetcher stream."""
        target_sym = str(target_symbol).upper()
        async with self._get_symbol_switch_lock():
            self.config.SYMBOL = target_sym
            self.last_evaluated_candle_time = self._last_evaluated_candle_by_symbol.get(target_sym)
            await self.data_fetcher.switch_symbol(target_sym)

    def _spawn_background_task(self, coro) -> asyncio.Task:
        """Spawns background task and retains strong reference to prevent GC eviction."""
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def _on_trade_executed(self, data: Dict[str, Any]):
        try:
            success = await self.discord_notifier.send_open_position_alert(data)
            if success:
                logger.info(f"Discord position opened alert sent for trade {data.get('trade_id', 'N/A')} {data.get('symbol', '')}")
            else:
                logger.warning(f"Discord position opened alert dispatch failed or disabled for trade {data.get('trade_id', 'N/A')}")
        except Exception as e:
            logger.warning(f"Error sending trade_executed Discord alert: {e}")

    async def _on_trade_closed(self, data: Dict[str, Any]):
        try:
            self.last_trade_closed_time = time.time()
            self.last_evaluated_candle_time = None
            closed_sym = str(data.get("symbol") or "").upper()
            if closed_sym:
                self._last_evaluated_candle_by_symbol.pop(closed_sym, None)
            # 1. Immediately force update equity metrics so UI and risk engine reflect realized balance
            await self.risk_service.update_equity_metrics(force=True)
            # 2. Send Discord notification
            await self.discord_notifier.send_close_position_alert(data)
            # 3. Trigger ReflectionAuditAgent retrospective learning & status broadcast
            self._spawn_background_task(self._run_reflection_audit(data))
        except Exception as e:
            logger.warning(f"Error handling trade_closed event: {e}")

    async def _run_reflection_audit(self, data: Dict[str, Any]):
        """Runs reflection audit asynchronously and emits updated council status for UI."""
        try:
            await self.council_coordinator.reflection_agent.reflect_on_trade(
                trade_id=int(data.get("trade_id", 0)),
                symbol=str(data.get("symbol", self.config.SYMBOL)),
                side=str(data.get("side", "LONG")),
                entry_price=float(data.get("entry_price", 0.0)),
                exit_price=float(data.get("exit_price", 0.0)),
                realized_pnl=float(data.get("realized_pnl", 0.0)),
                holding_time_minutes=float(data.get("holding_time_minutes", 15.0)),
                original_reasoning=str(data.get("reason", "Standard Strategy Exit")),
                stop_loss=data.get("stop_loss"),
                take_profit=data.get("take_profit"),
                trailing_stop=data.get("trailing_stop"),
                exit_reason=str(data.get("reason", "")),
            )
            # Emit updated council status to event bus
            updated_council = self.council_coordinator.get_council_status()
            await self.event_bus.emit("agents_status_updated", updated_council)
        except Exception as e:
            logger.warning(f"Error executing reflection audit task: {e}")

    async def _on_emergency_panic(self, data: Dict[str, Any]):
        try:
            await self.discord_notifier.send_panic_alert(data)
        except Exception as e:
            logger.warning(f"Error sending emergency_panic Discord alert: {e}")

    async def _on_order_error(self, data: Dict[str, Any]):
        try:
            await self.discord_notifier.send_error_alert(data)
        except Exception as e:
            logger.warning(f"Error sending order_error Discord alert: {e}")

    async def _on_consensus_approved(self, data: Dict[str, Any]):
        # Deliberation logged internally; Discord alert silenced to keep feed clean
        logger.info(f"Council consensus approved for {data.get('symbol', '')}: {data.get('action', '')}")

    async def _on_position_reconciled(self, data: Dict[str, Any]):
        # Position reconciliation logged internally; Discord alert silenced
        logger.info(f"Position reconciled: {data.get('action', '')} {data.get('symbol', '')}")

    async def _on_api_rate_limit(self, data: Dict[str, Any]):
        try:
            await self.discord_notifier.send_api_rate_limit_alert(data)
        except Exception as e:
            logger.warning(f"Error sending api_rate_limit Discord alert: {e}")

    async def start(self):
        """Starts the trading bot and background daemons."""
        self.running = True
        logger.info(f"Starting {APP_NAME} TradingBot in {self.config.TRADING_MODE.upper()} mode on {self.config.SYMBOL}...")

        if os.getenv("TESTING", "false").lower() in ("true", "1"):
            logger.info("[Hermetic Test Mode] Bypassing external network sockets, exchange sync, and live Discord connection.")
            return
        
        # Synchronize exchange margin type (ISOLATED) and leverage on startup (TR-023)
        if self.binance_client.api_key:
            try:
                if hasattr(self.binance_client, "set_margin_type"):
                    await self.binance_client.set_margin_type(self.config.SYMBOL, "ISOLATED")
                await self.binance_client.set_leverage(self.config.SYMBOL, self.config.LEVERAGE)
            except Exception as e:
                logger.warning(f"Could not synchronize margin type/leverage on exchange: {e}")

        # Initialize Risk Baseline (Day Start Equity & Peak Equity from DB/Exchange)
        try:
            await self.risk_service.initialize_day_baseline()
        except Exception as e:
            logger.warning(f"Error initializing risk day baseline: {e}")

        # Hydrate ReflectionAuditAgent state from database history
        try:
            await self.council_coordinator.reflection_agent.initialize_from_history()
        except Exception as e:
            logger.warning(f"Error initializing reflection agent from history: {e}")

        # Hydrate last closed trade time from DB to enforce cooldown across restarts
        try:
            loss_info = await self.db.get_recent_consecutive_losses()
            if loss_info.get("last_closed_time"):
                self.last_trade_closed_time = loss_info["last_closed_time"]
                elapsed_sec = time.time() - self.last_trade_closed_time
                logger.info(f"Hydrated last_trade_closed_time from DB: {elapsed_sec/60:.1f} mins ago.")
        except Exception as e:
            logger.warning(f"Could not hydrate last_trade_closed_time: {e}")

        # Self-Healing Check on Startup: Reconcile any existing stuck positions from Binance
        try:
            await self._reconcile_existing_positions_on_startup()
        except Exception as e:
            logger.warning(f"Error during startup position reconciliation: {e}")

        # Initialize Equity Metrics on Startup
        try:
            await self.risk_service.update_equity_metrics()
        except Exception as e:
            logger.warning(f"Failed to update initial equity metrics: {e}")

        # Prune old database snapshots (TR-020: 14-day retention policy)
        try:
            await self.db.prune_old_pnl_snapshots(retention_days=14)
        except Exception as e:
            logger.warning(f"Error during startup snapshot pruning: {e}")

        # Stage 0: Hydrate exchangeInfo SymbolSpec registry before initial All-Perp screening (TR-036)
        if hasattr(self.binance_client, "refresh_exchange_info") and not self.binance_client.is_banned():
            try:
                await self.binance_client.refresh_exchange_info(
                    min_listing_age_days=getattr(self.config, "MIN_LISTING_AGE_DAYS", 7)
                )
                self._last_exchange_info_refresh = time.time()
            except Exception as e:
                logger.warning(f"Error hydrating Stage 0 exchangeInfo on startup: {e}")

        # Initial Capital-Aware Market Screening & Auto-Pair Selection
        if getattr(self.config, "AUTO_PAIR_SELECTION", True):
            try:
                await self.run_market_screening()
            except Exception as e:
                logger.warning(f"Error during startup market screening: {e}")

        self.data_fetcher.start()

        # Dispatch System Startup Alert to Discord
        try:
            cur_eq = getattr(self.risk_service, "current_equity", 0.0)
            active_model_name = getattr(
                self.llm_client,
                "primary_model",
                getattr(self.config, "GROQ_MODEL", "openai/gpt-oss-120b")
            )
            await self.discord_notifier.send_system_startup_alert({
                "trading_mode": self.config.TRADING_MODE,
                "symbol": self.config.SYMBOL,
                "leverage": self.config.LEVERAGE,
                "model": active_model_name,
                "equity": cur_eq
            })
        except Exception as e:
            logger.warning(f"Failed to dispatch startup alert to Discord: {e}")

    async def stop(self, reason: str = "System shutdown / user termination"):
        """Gracefully stops the bot and broadcasts an offline alert to Discord."""
        self.running = False

        # Send System Down Alert to Discord before closing network sessions
        try:
            uptime = time.time() - self.start_time
            equity_data = await self.risk_service.update_equity_metrics()
            open_trades = await self.db.get_open_trades()
            await self.discord_notifier.send_system_down_alert({
                "reason": reason,
                "symbol": self.config.SYMBOL,
                "uptime_seconds": uptime,
                "equity": equity_data.get("total_equity", 0.0),
                "open_positions_count": len(open_trades),
                "trading_mode": self.config.TRADING_MODE
            })
        except Exception as e:
            logger.warning(f"Failed to send system down alert to Discord: {e}")

        # Cancel and await any pending background tasks (reflections, alerts, screeners)
        tasks_to_cancel = [t for t in self._background_tasks if not t.done()]
        for task in tasks_to_cancel:
            task.cancel()
        if tasks_to_cancel:
            await asyncio.gather(*tasks_to_cancel, return_exceptions=True)

        await self.data_fetcher.stop()
        await self.llm_client.close()
        await self.binance_client.close()
        await self.discord_notifier.close()
        logger.info(f"{APP_NAME} TradingBot stopped successfully.")

    async def _reconcile_existing_positions_on_startup(self):
        """
        Comprehensive two-way startup reconciliation:
        1. Identifies and closes ghost trades in SQLite (where Binance reports 0 open positions).
        2. Detects orphaned Binance positions (without active SQLite trades) and auto-adopts them with safe SL/TP brackets.
        Multi-pair aware across all symbols.
        """
        if not self.binance_client.api_key or self.binance_client.is_banned():
            return

        binance_positions = await self.binance_client.get_open_positions()
        if binance_positions is None:
            logger.warning("[Startup Reconciliation] Binance positions query returned None; skipping check.")
            return

        open_trades = await self.db.get_open_trades()
        active_binance_symbols = {p["symbol"]: p for p in binance_positions if p.get("size", 0) > 0}

        # 1. Close Ghost Trades in SQLite via unified settlement
        for trade in open_trades:
            trade_sym = trade["symbol"]
            if trade_sym not in active_binance_symbols:
                trade_id = trade["id"]
                logger.warning(
                    f"[Self-Healing] Ghost trade detected in SQLite: #{trade_id} {trade['side']} {trade_sym}. "
                    f"Binance reports no open position. Reconciling and closing in SQLite..."
                )
                settled = await self.execution_service.settle_and_record_exit(
                    trade=trade,
                    exit_price=float(trade.get("entry_price") or 0.0),
                    exit_reason="STARTUP GHOST TRADE RECONCILIATION",
                )
                logger.info(
                    f"[Self-Healing] Successfully settled ghost trade #{trade_id} in SQLite "
                    f"(Exit: ${settled['exit_price']:.4f}, PnL: ${settled['realized_pnl']:.2f})."
                )

        # 2. Align Active Trading Focus to Existing Verified Positions
        current_open_trades = await self.db.get_open_trades()
        open_sqlite_symbols = {t["symbol"] for t in current_open_trades}

        matching_active = [s for s in open_sqlite_symbols if s in active_binance_symbols]
        if matching_active and self.config.SYMBOL not in matching_active:
            target_sym = matching_active[0]
            logger.info(
                f"[Startup Alignment] Active position detected in {target_sym}. "
                f"Aligning active trading focus: {self.config.SYMBOL} -> {target_sym}"
            )
            await self._switch_active_symbol(target_sym)

        # 3. Adopt Orphaned Binance Positions
        for sym, p in active_binance_symbols.items():
            if sym not in open_sqlite_symbols:
                await self._adopt_orphaned_position(sym, p, switch_focus=True, source_label="startup")

    async def _adopt_orphaned_position(
        self,
        symbol: str,
        pos: Dict[str, Any],
        switch_focus: bool = False,
        source_label: str = "startup",
    ) -> int:
        """Adopts an untracked exchange position into SQLite, places missing Algo SL/TP brackets, and notifies UI."""
        side = pos["side"]
        size = pos["size"]
        entry_price = pos["entry_price"]
        if side == "LONG":
            sl = self.binance_client.round_price(symbol, entry_price * 0.985)
            tp = self.binance_client.round_price(symbol, entry_price * 1.030)
        else:
            sl = self.binance_client.round_price(symbol, entry_price * 1.015)
            tp = self.binance_client.round_price(symbol, entry_price * 0.970)

        logger.warning(
            f"[Self-Healing] Found orphaned Binance position ({source_label}): {side} {symbol} {size} @ ${entry_price:.2f}. "
            f"Adopting into active tracking with SL=${sl:.2f}, TP=${tp:.2f}."
        )
        trade_id = await self.db.record_trade_entry(
            symbol=symbol,
            side=side,
            entry_price=entry_price,
            qty=size,
            stop_loss=sl,
            take_profit=tp,
        )

        if switch_focus and self.config.SYMBOL != symbol:
            logger.info(f"[Self-Healing] Switching active trading focus to adopted position: {self.config.SYMBOL} -> {symbol}")
            await self._switch_active_symbol(symbol)

        try:
            algo_orders = await self.binance_client.get_open_algo_orders(symbol)
            if not algo_orders:
                close_side = "BUY" if side == "SHORT" else "SELL"
                await self.binance_client.create_algo_order(
                    symbol=symbol,
                    side=close_side,
                    order_type="STOP_MARKET",
                    trigger_price=sl,
                    close_position=True,
                )
                await self.binance_client.create_algo_order(
                    symbol=symbol,
                    side=close_side,
                    order_type="TAKE_PROFIT_MARKET",
                    trigger_price=tp,
                    close_position=True,
                )
                logger.info(
                    f"[Self-Healing] Placed protective Algo Orders (SL=${sl}, TP=${tp}) for {source_label}-adopted {symbol}."
                )
        except Exception as algo_err:
            logger.warning(
                f"[Self-Healing] Could not place protective Algo Orders for {source_label}-adopted {symbol}: {algo_err}"
            )

        recon_payload = {
            "trade_id": trade_id,
            "symbol": symbol,
            "side": side,
            "size": size,
            "entry_price": entry_price,
            "stop_loss": sl,
            "take_profit": tp,
        }
        await self.event_bus.emit("position_reconciled", recon_payload)
        return trade_id

    def _symbol_lock(self, symbol: str):
        """Returns execution_service's per-symbol lock when available, else nullcontext for legacy mocks."""
        get_lock = getattr(getattr(self, "execution_service", None), "get_symbol_lock", None)
        if callable(get_lock):
            return get_lock(symbol)
        return contextlib.nullcontext()

    async def _sync_protective_sl_ratchet(
        self,
        trade_id: int,
        symbol: str,
        side: str,
        qty: float,
        new_sl: float,
        has_binance_pos: bool,
        trade: Dict[str, Any],
        current_price: float,
        exit_reason: str,
    ) -> str:
        """
        Safely ratchets exchange-side Algo Stop-Loss (BF-02):
        1. Paper mode returns UPDATED immediately.
        2. Queries existing openAlgoOrders (raising on error/ban -> DEFERRED).
        3. Places replacement STOP_MARKET (quantity + reduceOnly=True, avoiding -4130) FIRST.
        4. Handles -2021 immediate trigger via atomic exchange-first market close.
        5. Only after replacement succeeds, cancels superseded STOP_MARKET algoIds individually
           (never calling cancel_all_algo_orders, and never touching TAKE_PROFIT_MARKET).
        Returns: "UPDATED" | "DEFERRED" | "TRIGGERED_CLOSED".
        """
        if not self.binance_client.api_key:
            return "UPDATED"
        if is_client_banned(self.binance_client) or not has_binance_pos:
            return "DEFERRED"

        try:
            try:
                algo_orders = await self.binance_client.get_open_algo_orders(symbol, raise_on_error=True)
            except TypeError:
                algo_orders = await self.binance_client.get_open_algo_orders(symbol)
        except Exception as e:
            logger.warning(f"Deferring SL ratchet for {symbol} #{trade_id}: could not query openAlgoOrders: {e}")
            return "DEFERRED"

        if not isinstance(algo_orders, list):
            logger.warning(f"Deferring SL ratchet for {symbol} #{trade_id}: unexpected openAlgoOrders type {type(algo_orders)}.")
            return "DEFERRED"

        old_sl_ids = [
            o["algoId"]
            for o in algo_orders
            if isinstance(o, dict)
            and str(o.get("orderType") or o.get("type") or "").upper() == "STOP_MARKET"
            and o.get("algoId") is not None
        ]

        rounded_sl = new_sl
        if hasattr(self.binance_client, "round_price"):
            try:
                rp = self.binance_client.round_price(symbol, new_sl)
                if isinstance(rp, (int, float)):
                    rounded_sl = rp
            except Exception:
                pass

        rounded_qty = qty
        if hasattr(self.binance_client, "round_quantity"):
            try:
                rq = self.binance_client.round_quantity(symbol, qty)
                if isinstance(rq, (int, float)):
                    rounded_qty = rq
            except Exception:
                pass

        close_side = "SELL" if side == "LONG" else "BUY"
        try:
            await self.binance_client.create_algo_order(
                symbol=symbol,
                side=close_side,
                order_type="STOP_MARKET",
                trigger_price=rounded_sl,
                quantity=rounded_qty,
                reduce_only=True,
                close_position=False,
            )
        except Exception as e:
            err_str = str(e).lower()
            if "-2021" in err_str or "immediately trigger" in err_str:
                logger.warning(
                    f"Ratcheted SL ${rounded_sl} triggered immediately (-2021) for {symbol} #{trade_id}; "
                    f"executing atomic market exit."
                )
                if is_client_banned(self.binance_client):
                    return "DEFERRED"
                async with self._symbol_lock(symbol):
                    try:
                        await self.binance_client.close_position_market(symbol, side, qty)
                    except Exception as close_err:
                        c_msg = str(close_err).lower()
                        if "-2022" not in c_msg and "reduceonly" not in c_msg:
                            logger.warning(
                                f"Failed market-closing {symbol} #{trade_id} on -2021 ratchet: {close_err}. "
                                f"Keeping existing SL intact and deferring."
                            )
                            return "DEFERRED"

                    self.active_trade_peaks.pop(trade_id, None)
                    self._last_deferred_close_warn.pop(trade_id, None)
                    holding_time_min = 15.0
                    parsed_t = _parse_iso_timestamp(trade.get("entry_time") or trade.get("created_at"))
                    if parsed_t:
                        holding_time_min = max(0.5, (datetime.now(timezone.utc) - parsed_t).total_seconds() / 60.0)
                    await self.execution_service.settle_and_record_exit(
                        trade=trade,
                        exit_price=current_price if current_price > 0 else rounded_sl,
                        exit_reason=exit_reason,
                        cancel_orders=True,
                        holding_time_minutes=holding_time_min,
                    )
                    return "TRIGGERED_CLOSED"

            logger.warning(
                f"Could not place replacement Algo SL (${rounded_sl}) for {symbol} #{trade_id}: {e}. "
                f"Previous protective SL remains intact."
            )
            return "DEFERRED"

        cancel_algo_fn = getattr(self.binance_client, "cancel_algo_order", None)
        if callable(cancel_algo_fn):
            for old_id in old_sl_ids:
                try:
                    await cancel_algo_fn(symbol, old_id)
                except Exception as c_err:
                    logger.warning(f"Failed cancelling old SL algoId={old_id} on {symbol}: {c_err}")
        elif old_sl_ids:
            logger.warning(
                f"cancel_algo_order unavailable; skipping cancellation of old SL algoIds={old_sl_ids} "
                f"to avoid cancelling newly placed protective SL."
            )
        return "UPDATED"

    async def _check_active_positions(self, current_price: float, symbol: str, atr: float = 0.0):
        """
        Monitors active SQLite open trades against current market price and Binance positions.
        Actively manages Dynamic Profit Protection (Breakeven + ATR Trailing Stop),
        executes market close on Binance, and settles trades with true chronological fill reconciliation.
        Also self-heals orphaned Binance positions.
        """
        try:
            # 1. Fetch open trades from SQLite and open positions from Binance
            open_trades = await self.db.get_open_trades(symbol)
            binance_positions = None
            if self.binance_client.api_key and not is_client_banned(self.binance_client):
                binance_positions = await self.binance_client.get_open_positions(symbol)

            # Self-healing: Binance has open position, but SQLite has 0 open trades
            if binance_positions is not None and not open_trades:
                active_pos = [p for p in binance_positions if p["symbol"] == symbol and p["size"] > 0]
                if active_pos:
                    async with self._symbol_lock(symbol):
                        await self._adopt_orphaned_position(symbol, active_pos[0], switch_focus=False, source_label="runtime")
                        open_trades = await self.db.get_open_trades(symbol)

            if open_trades:
                await self._monitor_symbol_trades(
                    symbol=symbol,
                    open_trades=open_trades,
                    current_price=current_price,
                    atr=atr,
                    binance_positions=binance_positions,
                )

            # Multi-symbol active monitoring & external settlement reconciliation (BF-06)
            all_open = await self.db.get_open_trades()
            trades_by_other_symbol: Dict[str, List[Dict[str, Any]]] = {}
            sym_upper = symbol.upper()
            for ot in (all_open or []):
                ot_sym = str(ot.get("symbol") or "").upper()
                if ot_sym and ot_sym != sym_upper:
                    trades_by_other_symbol.setdefault(ot_sym, []).append(ot)

            for ot_sym, ot_list in trades_by_other_symbol.items():
                ot_pos = None
                if self.binance_client.api_key and not is_client_banned(self.binance_client):
                    ot_pos = await self.binance_client.get_open_positions(ot_sym)

                ot_price = 0.0
                get_price_fn = getattr(self.data_fetcher, "get_symbol_price", None)
                if callable(get_price_fn):
                    try:
                        raw_p = get_price_fn(ot_sym)
                        if isinstance(raw_p, (int, float)) and not isinstance(raw_p, bool) and raw_p > 0:
                            ot_price = float(raw_p)
                    except Exception:
                        ot_price = 0.0
                if ot_price <= 0 and isinstance(ot_pos, list):
                    for p in ot_pos:
                        if str(p.get("symbol") or "").upper() == ot_sym and float(p.get("size") or 0.0) > 0:
                            mp = float(p.get("mark_price") or 0.0)
                            if mp > 0:
                                ot_price = mp
                                break

                if self.binance_client.api_key and ot_pos is not None and not any(
                    str(p.get("symbol") or "").upper() == ot_sym and float(p.get("size") or 0.0) > 0
                    for p in ot_pos
                ):
                    async with self._symbol_lock(ot_sym):
                        for ot in ot_list:
                            logger.warning(
                                f"[Self-Healing] Detected closed position on Binance for #{ot['id']} ({ot_sym}). "
                                f"Auto-closing SQLite trade."
                            )
                            self.active_trade_peaks.pop(ot["id"], None)
                            self._last_deferred_close_warn.pop(ot["id"], None)
                            await self.execution_service.settle_and_record_exit(
                                trade=ot,
                                exit_price=ot_price if ot_price > 0 else float(ot.get("entry_price") or 0.0),
                                exit_reason="EXTERNAL EXCHANGE SETTLEMENT (MULTI-PAIR SCAN)",
                            )
                elif ot_price > 0:
                    ot_atr = 0.0
                    buf_fn = getattr(self.data_fetcher, "get_candle_buffer", None)
                    if callable(buf_fn):
                        try:
                            buf = buf_fn(ot_sym)
                            if isinstance(buf, list) and len(buf) >= 15:
                                highs = [float(k["h"]) for k in buf]
                                lows = [float(k["l"]) for k in buf]
                                closes = [float(k["c"]) for k in buf]
                                ot_atr = calculate_atr(highs, lows, closes, 14)
                        except Exception:
                            ot_atr = 0.0
                    await self._monitor_symbol_trades(
                        symbol=ot_sym,
                        open_trades=ot_list,
                        current_price=ot_price,
                        atr=ot_atr,
                        binance_positions=ot_pos,
                    )
        except Exception as e:
            logger.error(f"Error checking active positions: {e}")

    async def _monitor_symbol_trades(
        self,
        symbol: str,
        open_trades: List[Dict[str, Any]],
        current_price: float,
        atr: float,
        binance_positions: Optional[List[Dict[str, Any]]],
    ) -> None:
        """Monitors and manages BE/Trailing/SL/TP/Stagnation exits for a symbol's open trades."""
        if not open_trades:
            return

        has_binance_pos = False
        if binance_positions is not None:
            has_binance_pos = any(p["symbol"] == symbol and p["size"] > 0 for p in binance_positions)
        elif is_client_banned(self.binance_client) or not self.binance_client.api_key:
            has_binance_pos = True

        safe_atr = atr if atr > 0 else (current_price * 0.005)

        for trade in open_trades:
                trade_id = trade["id"]
                side = trade["side"].upper()
                entry_price = float(trade["entry_price"])
                qty = float(trade["qty"])
                stop_loss = float(trade.get("stop_loss") or 0.0)
                take_profit = float(trade.get("take_profit") or 0.0)
                saved_highest = float(trade.get("highest_price") or 0.0)

                # Initialize in-memory peak state for trade (with restart hydration & immutable initial_sl_dist)
                saved_init_sl_dist = float(trade.get("initial_sl_dist") or 0.0)
                if trade_id not in self.active_trade_peaks:
                    init_peak = saved_highest if saved_highest > 0 else entry_price
                    saved_trail = float(trade.get("trailing_stop") or 0.0)
                    is_be_already = (
                        (side == "LONG" and stop_loss >= entry_price)
                        or (side == "SHORT" and 0 < stop_loss <= entry_price)
                    )
                    is_trail_already = saved_trail > 0
                    if saved_init_sl_dist > 0:
                        init_sl_dist = saved_init_sl_dist
                    elif is_be_already or is_trail_already:
                        tp_dist = abs(take_profit - entry_price) if take_profit > 0 else 0.0
                        init_sl_dist = (tp_dist / 2.0) if tp_dist > 0 else (entry_price * 0.015)
                    else:
                        init_sl_dist = abs(entry_price - stop_loss) if (stop_loss > 0 and abs(entry_price - stop_loss) > 0) else (entry_price * 0.015)
                    self.active_trade_peaks[trade_id] = {
                        "peak_price": init_peak,
                        "breakeven_set": is_be_already,
                        "trailing_active": is_trail_already,
                        "trailing_stop": saved_trail,
                        "initial_sl_dist": init_sl_dist
                    }
                peak_info = self.active_trade_peaks[trade_id]

                # 1. Update High-Water Mark (Peak Favorable Price)
                if side == "LONG":
                    peak_info["peak_price"] = max(peak_info["peak_price"], current_price)
                else:
                    peak_info["peak_price"] = min(peak_info["peak_price"], current_price)
                peak_price = peak_info["peak_price"]

                # 2. Risk & Floating Profit Calculations (anchored to immutable initial 1R distance)
                raw_sl_dist = abs(entry_price - stop_loss) if (stop_loss > 0 and abs(entry_price - stop_loss) > 0) else (entry_price * 0.015)
                if saved_init_sl_dist > 0 or peak_info.get("breakeven_set") or peak_info.get("trailing_active"):
                    sl_dist = float(peak_info.get("initial_sl_dist") or raw_sl_dist)
                else:
                    sl_dist = raw_sl_dist
                    peak_info["initial_sl_dist"] = raw_sl_dist
                gain_dist = (current_price - entry_price) if side == "LONG" else (entry_price - current_price)
                peak_gain_dist = (peak_price - entry_price) if side == "LONG" else (entry_price - peak_price)
                r_mult = gain_dist / sl_dist if sl_dist > 0 else 0.0
                peak_r_mult = peak_gain_dist / sl_dist if sl_dist > 0 else 0.0
                unrealized_pnl = gain_dist * qty

                # 3. Dynamic 2-Stage Profit Protection (BR-015)
                if getattr(self.config, "TRAILING_STOP_ENABLED", True):
                    fee_buffer = max(entry_price * 0.0008, safe_atr * 0.08)

                    # Stage 1: Breakeven Ratchet (Once profit >= BREAKEVEN_R_MULT, default 0.85R)
                    be_threshold = getattr(self.config, "BREAKEVEN_R_MULT", 0.85)
                    if r_mult >= be_threshold and not peak_info["breakeven_set"]:
                        be_price = self.binance_client.round_price(symbol, entry_price + fee_buffer) if side == "LONG" else self.binance_client.round_price(symbol, entry_price - fee_buffer)
                        is_better = (be_price > stop_loss) if side == "LONG" else (be_price < stop_loss)
                        if is_better or stop_loss == 0.0:
                            ratchet_status = await self._sync_protective_sl_ratchet(
                                trade_id=trade_id,
                                symbol=symbol,
                                side=side,
                                qty=qty,
                                new_sl=be_price,
                                has_binance_pos=has_binance_pos,
                                trade=trade,
                                current_price=current_price,
                                exit_reason="BREAKEVEN STOP HIT 🛡️ (Ratchet -2021 Market Exit)",
                            )
                            if ratchet_status == "TRIGGERED_CLOSED":
                                continue
                            if ratchet_status == "UPDATED":
                                stop_loss = be_price
                                trade["stop_loss"] = stop_loss
                                peak_info["breakeven_set"] = True
                                logger.info(
                                    f"🛡️ [Breakeven] Trade #{trade_id} {side} {symbol} reached {r_mult:.2f}R! "
                                    f"Ratcheting Stop Loss to Breakeven ${stop_loss:.2f} (Zero Risk Locked)."
                                )
                                await self.db.update_trade_stop_loss(trade_id, stop_loss=stop_loss, highest_price=peak_price)
                                self._spawn_background_task(
                                    self.discord_notifier.send_trailing_stop_alert({
                                        "symbol": symbol,
                                        "side": side,
                                        "stage": "BREAKEVEN",
                                        "entry_price": entry_price,
                                        "current_price": current_price,
                                        "peak_price": peak_price,
                                        "new_stop": stop_loss,
                                        "unrealized_pnl": unrealized_pnl,
                                        "r_mult": r_mult
                                    })
                                )

                    # Stage 2: ATR Trailing Stop (Once peak profit >= TRAILING_STOP_R_MULT, e.g. 1.5R)
                    trail_r_threshold = getattr(self.config, "TRAILING_STOP_R_MULT", 1.5)
                    trail_atr_mult = getattr(self.config, "TRAILING_STOP_ATR_MULT", 1.2)
                    if peak_r_mult >= trail_r_threshold:
                        trail_dist = safe_atr * trail_atr_mult
                        proposed_stop = self.binance_client.round_price(symbol, peak_price - trail_dist) if side == "LONG" else self.binance_client.round_price(symbol, peak_price + trail_dist)
                        improved = (proposed_stop > stop_loss) if side == "LONG" else (proposed_stop < stop_loss)
                        if improved:
                            ratchet_status = await self._sync_protective_sl_ratchet(
                                trade_id=trade_id,
                                symbol=symbol,
                                side=side,
                                qty=qty,
                                new_sl=proposed_stop,
                                has_binance_pos=has_binance_pos,
                                trade=trade,
                                current_price=current_price,
                                exit_reason="TRAILING STOP HIT 🎯 (Ratchet -2021 Market Exit)",
                            )
                            if ratchet_status == "TRIGGERED_CLOSED":
                                continue
                            if ratchet_status == "UPDATED":
                                stop_loss = proposed_stop
                                trade["stop_loss"] = stop_loss
                                trade["trailing_stop"] = stop_loss
                                peak_info["trailing_active"] = True
                                peak_info["trailing_stop"] = stop_loss
                                logger.info(
                                    f"🎯 [Trailing Stop] Trade #{trade_id} {side} {symbol} (Peak: ${peak_price:.2f}, +${peak_gain_dist*qty:.2f})! "
                                    f"Ratcheted Trailing Stop to ${stop_loss:.2f}."
                                )
                                await self.db.update_trade_stop_loss(trade_id, stop_loss=stop_loss, trailing_stop=stop_loss, highest_price=peak_price)
                                self._spawn_background_task(
                                    self.discord_notifier.send_trailing_stop_alert({
                                        "symbol": symbol,
                                        "side": side,
                                        "stage": "TRAILING_STOP",
                                        "entry_price": entry_price,
                                        "current_price": current_price,
                                        "peak_price": peak_price,
                                        "new_stop": stop_loss,
                                        "unrealized_pnl": unrealized_pnl,
                                        "r_mult": peak_r_mult
                                    })
                                )

                closed = False
                exit_price = current_price
                exit_reason = "POSITION CLOSED"
                execute_exchange_close = False

                # 4. Active In-Memory Mark-Price Monitoring (Real-Time Tick Trigger)
                if side == "LONG":
                    if take_profit > 0 and current_price >= take_profit:
                        closed = True
                        exit_price = take_profit
                        exit_reason = "TAKE PROFIT HIT 🎯"
                        execute_exchange_close = has_binance_pos
                    elif stop_loss > 0 and current_price <= stop_loss:
                        closed = True
                        exit_price = stop_loss
                        if peak_info.get("trailing_active"):
                            exit_reason = f"TRAILING STOP HIT 🎯 (Secured Gain)"
                        elif peak_info.get("breakeven_set"):
                            exit_reason = "BREAKEVEN STOP HIT 🛡️"
                        else:
                            exit_reason = "STOP LOSS HIT 🛑"
                        execute_exchange_close = has_binance_pos
                else:  # SHORT
                    if take_profit > 0 and current_price <= take_profit:
                        closed = True
                        exit_price = take_profit
                        exit_reason = "TAKE PROFIT HIT 🎯"
                        execute_exchange_close = has_binance_pos
                    elif stop_loss > 0 and current_price >= stop_loss:
                        closed = True
                        exit_price = stop_loss
                        if peak_info.get("trailing_active"):
                            exit_reason = f"TRAILING STOP HIT 🎯 (Secured Gain)"
                        elif peak_info.get("breakeven_set"):
                            exit_reason = "BREAKEVEN STOP HIT 🛡️"
                        else:
                            exit_reason = "STOP LOSS HIT 🛑"
                        execute_exchange_close = has_binance_pos

                # 4b. Stagnation Exit & Time-Based Capital Circulation (BR-019: Symbol-Specific Decay)
                elapsed_hours = 0.0
                entry_time_val = trade.get("entry_time") or trade.get("created_at")
                parsed_entry = _parse_iso_timestamp(entry_time_val)
                if parsed_entry:
                    now_utc = datetime.now(timezone.utc)
                    elapsed_hours = max(0.0, (now_utc - parsed_entry).total_seconds() / 3600.0)

                if not closed and getattr(self.config, "STAGNATION_EXIT_ENABLED", True) and elapsed_hours > 0:
                    if hasattr(self.config, "get_max_holding_hours"):
                        max_holding_h = self.config.get_max_holding_hours(symbol)
                    else:
                        max_holding_h = getattr(self.config, "MAX_HOLDING_HOURS", 6.0)
                    max_abs_h = getattr(self.config, "MAX_ABSOLUTE_HOLDING_HOURS", 16.0)
                    min_profit_r = getattr(self.config, "STAGNATION_MIN_PROFIT_R", 0.75)
                    adverse_h = getattr(self.config, "ADVERSE_STAGNATION_HOURS", 4.0)
                    adverse_loss_r = getattr(self.config, "ADVERSE_STAGNATION_MAX_LOSS_R", -0.40)

                    # Soft Stagnation Exit (TR-033.2): Held >= max_holding_h and in substantial floating profit (>= min_profit_r)
                    if elapsed_hours >= max_holding_h and r_mult >= min_profit_r:
                        closed = True
                        exit_price = current_price
                        exit_reason = f"STAGNATION PROFIT EXIT ⏱️ ({elapsed_hours:.1f}h held >= {max_holding_h:.1f}h, +${unrealized_pnl:.2f})"
                        execute_exchange_close = has_binance_pos
                        logger.info(
                            f"⏱️ [Stagnation Exit] Trade #{trade_id} {side} {symbol} held for {elapsed_hours:.1f}h (>= {max_holding_h}h). "
                            f"Harvesting floating profit +${unrealized_pnl:.2f} ({r_mult:.2f}R) to free capital."
                        )
                    # Active Adverse Invalidation Exit (TR-033.3): Held >= adverse_h and underwater at or below adverse_loss_r
                    elif elapsed_hours >= adverse_h and r_mult <= adverse_loss_r:
                        closed = True
                        exit_price = current_price
                        exit_reason = f"ADVERSE STAGNATION EXIT 🛡️ ({elapsed_hours:.1f}h held >= {adverse_h:.1f}h, {r_mult:.2f}R, ${unrealized_pnl:+.2f})"
                        execute_exchange_close = has_binance_pos
                        logger.info(
                            f"🛡️ [Adverse Exit] Trade #{trade_id} {side} {symbol} underwater for {elapsed_hours:.1f}h (>= {adverse_h:.1f}h, {r_mult:.2f}R). "
                            f"Cutting loss early (${unrealized_pnl:+.2f}) to protect capital from full stop-loss hit."
                        )
                    # Hard Timeout: Held >= MAX_ABSOLUTE_HOLDING_HOURS to eliminate indefinite capital lockup
                    elif elapsed_hours >= max_abs_h:
                        closed = True
                        exit_price = current_price
                        exit_reason = f"MAX HOLDING TIMEOUT ⏱️ ({elapsed_hours:.1f}h held, ${unrealized_pnl:+.2f})"
                        execute_exchange_close = has_binance_pos
                        logger.info(
                            f"⌛ [Holding Timeout] Trade #{trade_id} {side} {symbol} held for {elapsed_hours:.1f}h (>= {max_abs_h}h). "
                            f"Closing stagnant position (${unrealized_pnl:+.2f}) to eliminate capital lockup."
                        )

                # 5. Confirmed External Exchange Settlement (e.g. Algo Order filled by Binance)
                if not closed and self.binance_client.api_key and binance_positions is not None and not has_binance_pos:
                    closed = True
                    if (side == "LONG" and take_profit > 0 and current_price >= take_profit) or \
                       (side == "SHORT" and take_profit > 0 and current_price <= take_profit):
                        exit_price = take_profit
                        exit_reason = "TAKE PROFIT HIT 🎯"
                    elif (side == "LONG" and stop_loss > 0 and current_price <= stop_loss) or \
                         (side == "SHORT" and stop_loss > 0 and current_price >= stop_loss):
                        exit_price = stop_loss
                        if peak_info.get("trailing_active"):
                            exit_reason = "TRAILING STOP HIT 🎯 (Exchange Order)"
                        elif peak_info.get("breakeven_set"):
                            exit_reason = "BREAKEVEN STOP HIT 🛡️"
                        else:
                            exit_reason = "STOP LOSS HIT 🛑"
                    else:
                        exit_price = current_price
                        exit_reason = "EXCHANGE ALGO ORDER SETTLED"

                if closed:
                    async with self._symbol_lock(symbol):
                        settled_set = getattr(self.execution_service, "_settled_trade_ids", None)
                        if isinstance(settled_set, set) and trade_id in settled_set:
                            logger.debug(f"Trade #{trade_id} ({symbol}) already settled concurrently; skipping duplicate exit.")
                            self.active_trade_peaks.pop(trade_id, None)
                            self._last_deferred_close_warn.pop(trade_id, None)
                            continue

                        # TR-032.4: Atomic Exchange-First Software Trade Settlement
                        if self.binance_client.api_key and execute_exchange_close:
                            if is_client_banned(self.binance_client):
                                now_ts = time.time()
                                last_warn = self._last_deferred_close_warn.get(trade_id, 0.0)
                                if now_ts - last_warn >= 60.0:
                                    self._last_deferred_close_warn[trade_id] = now_ts
                                    logger.warning(
                                        f"Deferring software exit ({exit_reason}) for Trade #{trade_id} ({symbol}): "
                                        f"Binance REST rate-limit ban active. Exchange Algo SL/TP remains active."
                                    )
                                continue

                            try:
                                await self.binance_client.close_position_market(symbol, side, qty)
                            except Exception as e:
                                err_str = str(e).lower()
                                if "-2022" in err_str or "reduceonly" in err_str:
                                    logger.info(
                                        f"Position for Trade #{trade_id} ({symbol}) already closed on exchange (-2022 ReduceOnly rejected). "
                                        f"Proceeding with order cleanup and local exit recording."
                                    )
                                else:
                                    logger.warning(
                                        f"Could not execute market close for Trade #{trade_id} ({symbol}): {e}. "
                                        f"Keeping trade OPEN in SQLite with protective Algo SL/TP intact for retry."
                                    )
                                    continue

                        # Clean up in-memory peak state & deferred warning tracker
                        self.active_trade_peaks.pop(trade_id, None)
                        self._last_deferred_close_warn.pop(trade_id, None)

                        holding_time_min = 15.0
                        entry_time_val = trade.get("entry_time") or trade.get("created_at")
                        parsed_t = _parse_iso_timestamp(entry_time_val)
                        if parsed_t:
                            holding_time_min = max(0.5, (datetime.now(timezone.utc) - parsed_t).total_seconds() / 60.0)

                        settled = await self.execution_service.settle_and_record_exit(
                            trade=trade,
                            exit_price=exit_price,
                            exit_reason=exit_reason,
                            holding_time_minutes=holding_time_min,
                        )
                        if settled.get("already_settled"):
                            continue
                        logger.info(
                            f"Settled trade #{trade_id} {symbol} {side}: "
                            f"PnL=${settled['realized_pnl']:.2f} ({exit_reason}) | Held: {holding_time_min:.1f}m"
                        )

    async def _on_kline_update(self, data: Dict[str, Any]):
        """Handler for incoming market kline updates from DataFetcher."""
        if not self.running or self.evaluating_trade:
            return

        now = time.time()
        try:
            self.evaluating_trade = True
            # 0. Check and settle active positions with dynamic trailing stop and ATR
            await self._check_active_positions(data["price"], data["symbol"], atr=float(data.get("atr", 0.0)))

            # 1. Update risk metrics & check killswitch
            risk_metrics = await self.risk_service.update_equity_metrics()
            if risk_metrics["killswitch_active"]:
                if not self._killswitch_notified:
                    self._killswitch_notified = True
                    self._spawn_background_task(
                        self.discord_notifier.send_killswitch_alert(
                            risk_metrics["daily_drawdown_pct"],
                            self.config.MAX_DAILY_DRAWDOWN_PCT
                        )
                    )
                return
            else:
                self._killswitch_notified = False

            # Hourly System Telemetry (Every 3600 seconds) + 6h Stage 0 exchangeInfo refresh
            if (now - self.last_heartbeat_time) >= 3600:
                self.last_heartbeat_time = now
                sys_status = self.get_system_status()
                open_trades = await self.db.get_open_trades()
                sys_status["open_positions_count"] = len(open_trades)
                logger.info(f"Hourly system digest: Equity=${sys_status.get('total_equity', 0.0):,.2f}, Open={len(open_trades)}")
                self._spawn_background_task(self.discord_notifier.send_heartbeat_alert(sys_status))
                self._spawn_background_task(self.db.prune_old_pnl_snapshots(14))
                if (now - self._last_exchange_info_refresh) >= 21600 and hasattr(self.binance_client, "refresh_exchange_info") and not self.binance_client.is_banned():
                    self._last_exchange_info_refresh = now
                    self._spawn_background_task(
                        self.binance_client.refresh_exchange_info(min_listing_age_days=getattr(self.config, "MIN_LISTING_AGE_DAYS", 7))
                    )

            # 2. Check open positions (both in SQLite and on Binance)
            sqlite_open = await self.db.get_open_trades()

            # Visible Terminal Heartbeat (Every 60s) so user sees active monitoring in console
            if (now - self.last_terminal_heartbeat) >= 60.0:
                self.last_terminal_heartbeat = now
                session_name = self.market_screener.get_session_info().get("active_session", "MARKET")
                logger.info(
                    f"💓 [HEARTBEAT] {data['symbol']} @ ${data['price']:,.2f} | "
                    f"Session: {session_name} | Open Trades: {len(sqlite_open)} | Bot Active 24/7"
                )

            if len(sqlite_open) > 0:
                return

            positions = []
            if not self.binance_client.is_banned():
                pos_res = await self.binance_client.get_open_positions()
                if pos_res is not None:
                    positions = pos_res
                    if len(positions) > 0:
                        return

            # 2b. Mandatory Post-Trade Cooldown Gate (BR-017: Anti-Revenge & Anti-Overtrading)
            # When a trade closes, the bot must wait at least POST_TRADE_COOLDOWN_SECONDS (default 30 mins)
            # to prevent FOMO re-entry and buying exhaustion wicks!
            if self.last_trade_closed_time > 0:
                elapsed_since_exit = now - self.last_trade_closed_time
                cooldown_sec = getattr(self.config, "POST_TRADE_COOLDOWN_SECONDS", 1800.0)
                if elapsed_since_exit < cooldown_sec:
                    remaining_sec = cooldown_sec - elapsed_since_exit
                    if (now - self.last_terminal_heartbeat) >= 60.0:
                        self.last_terminal_heartbeat = now
                        logger.info(
                            f"⏳ [Post-Trade Cooldown] Market cooling down ({remaining_sec/60:.1f} mins remaining / {cooldown_sec/60:.0f}m total). "
                            f"Resting to allow new market structure to form. Zero FOMO."
                        )
                    return

            # 3. Stale-symbol guard + New Candle Close Gate & Cooldown Check
            event_symbol = str(data.get("symbol", "")).upper()
            if event_symbol and event_symbol != str(self.config.SYMBOL).upper():
                return

            candle_open_time = data.get("candle_open_time")
            is_closed = data.get("is_closed")

            if self.config.EVAL_ON_CANDLE_CLOSE_ONLY:
                # If is_closed is provided and False, candle is still forming; skip evaluation
                if is_closed is False:
                    return
                sym_last_candle = self._last_evaluated_candle_by_symbol.get(event_symbol) if event_symbol else None
                if candle_open_time is not None and (
                    self.last_evaluated_candle_time == candle_open_time
                    or sym_last_candle == candle_open_time
                ):
                    # Current candle has already been analyzed; wait for next confirmed candle.
                    return
            else:
                if (now - self.last_evaluation_time) < self.config.EVAL_MIN_COOLDOWN_SECONDS:
                    return

            if hasattr(self.binance_client, "is_banned") and (self.binance_client.is_banned() is True):
                logger.warning(f"[AI Council] Skipping council evaluation for {data['symbol']}: Exchange rate-limit circuit breaker active.")
                return

            if data.get("indicator_warmup_ready") is False:
                min_warmup = getattr(self.data_fetcher, "MIN_INDICATOR_WARMUP_CANDLES", 30)
                logger.info(
                    f"⏳ [Warmup Gate] Deferring AI Council for {data['symbol']}: "
                    f"{int(data.get('candle_count') or 0)}/{min_warmup} genuine candles buffered."
                )
                return

            logger.info(
                f"[AI Council] Confirmed candle update ({self.config.TIMEFRAME} "
                f"candle_open_time={candle_open_time}). Convening AI Agent Council for {data['symbol']} @ ${data['price']:.2f}..."
            )
            self.last_evaluated_candle_time = candle_open_time
            if event_symbol and candle_open_time is not None:
                self._last_evaluated_candle_by_symbol[event_symbol] = candle_open_time
            self.last_evaluation_time = now

            # 4. Trigger AI Trading Council Evaluation with full SymbolSpec, Session & Directional SMC context
            session_info = self.market_screener.get_session_info()
            sym_spec = self.binance_client.get_symbol_spec(data["symbol"]) if hasattr(self.binance_client, "get_symbol_spec") else None
            deliberation = await self.council_coordinator.evaluate_market_setup(
                symbol=data["symbol"],
                price=data["price"],
                ema_200=data["ema_200"],
                rsi=data["rsi"],
                volume=data["volume"],
                vol_sma=data["vol_sma"],
                atr=data["atr"],
                price_24h_change_pct=data["price_24h_change_pct"],
                funding_rate=data["funding_rate"],
                best_bid=data["best_bid"],
                best_ask=data["best_ask"],
                order_book_imbalance=data["order_book_imbalance"],
                total_equity=risk_metrics["total_equity"],
                daily_drawdown_pct=risk_metrics["daily_drawdown_pct"],
                open_positions_count=len(positions),
                fvg_detected=data.get("fvg_detected", False),
                order_block_detected=data.get("order_block_detected", False),
                symbol_spec=sym_spec,
                is_asia=session_info.get("is_asia_defense", session_info.get("is_asia")),
                bullish_fvg=data.get("bullish_fvg"),
                bearish_fvg=data.get("bearish_fvg"),
                bullish_ob=data.get("bullish_ob"),
                bearish_ob=data.get("bearish_ob"),
            )

            # 5. If Council Approves, dispatch to Execution Engine (with Sniper suggested_price) & broadcast to Discord
            if deliberation["decision"] == "APPROVED" and deliberation["recommended_qty"] > 0:
                await self.event_bus.emit("agent_consensus_approved", deliberation)
                await self.execution_service.execute_approved_trade(
                    symbol=deliberation.get("symbol", data["symbol"]),
                    action=deliberation["action"],
                    entry_price=deliberation["entry_price"],
                    stop_loss=deliberation["stop_loss"],
                    take_profit=deliberation["take_profit"],
                    quantity=deliberation["recommended_qty"],
                    order_type=deliberation["optimal_order_type"],
                    leverage=deliberation.get("recommended_leverage", self.config.LEVERAGE),
                    suggested_price=deliberation.get("suggested_price"),
                )
        except Exception as e:
            logger.error(f"Error evaluating market setup: {e}")
        finally:
            self.evaluating_trade = False
            # Periodic background market screening update (every 5 mins)
            if now - self.last_screen_time > 300:
                self.last_screen_time = now
                self._spawn_background_task(self.run_market_screening())

    async def run_market_screening(self) -> Dict[str, Any]:
        """Runs multi-pair market screening across watchlist with capital qualification and auto-pair routing."""
        self.last_screen_time = time.time()
        current_equity = self.risk_service.current_equity
        report = await self.market_screener.screen_all(current_equity=current_equity)

        # Stage 2 Funnel: Sync Top-K active symbols into DataFetcher multiplexed WS watchlist
        top_k_symbols = report.get("top_k_symbols")
        if isinstance(top_k_symbols, list) and top_k_symbols and hasattr(self.data_fetcher, "update_watchlist"):
            try:
                await self.data_fetcher.update_watchlist(top_k_symbols)
            except Exception as wf_err:
                logger.warning(f"Could not update DataFetcher Top-K watchlist: {wf_err}")

        # Dynamic Capital-Aware Auto-Pair Selection (TR-015)
        if getattr(self.config, "AUTO_PAIR_SELECTION", True):
            try:
                if self.evaluating_trade:
                    logger.debug("[Auto-Pair Selector] Skipping switch while AI Council evaluation is active.")
                else:
                    # Only attempt auto-switching if NO positions are currently active
                    open_trades = await self.db.get_open_trades()
                    binance_positions = []
                    can_verify_positions = True
                    if self.binance_client.api_key:
                        if is_client_banned(self.binance_client):
                            can_verify_positions = False
                        else:
                            pos_res = await self.binance_client.get_open_positions()
                            if pos_res is None:
                                can_verify_positions = False
                            else:
                                binance_positions = [p for p in pos_res if p.get("size", 0) > 0]
                    elif not is_client_banned(self.binance_client):
                        pos_res = await self.binance_client.get_open_positions()
                        if pos_res:
                            binance_positions = [p for p in pos_res if p.get("size", 0) > 0]

                    if can_verify_positions and len(open_trades) == 0 and len(binance_positions) == 0:
                        best_setup = report.get("best_setup")
                        if (
                            report.get("actionable_setup_found", False)
                            and best_setup
                            and best_setup.get("capital_eligible", False)
                            and abs(best_setup.get("confluence_score", 0)) >= 40
                        ):
                            target_symbol = best_setup.get("symbol", "").upper()
                            if target_symbol and target_symbol != self.config.SYMBOL and not self.evaluating_trade:
                                old_symbol = self.config.SYMBOL
                                logger.info(
                                    f"🎯 [Auto-Pair Selector] Switching active trading focus: {old_symbol} -> {target_symbol} "
                                    f"(Score: {best_setup.get('confluence_score')}, Bias: {best_setup.get('bias')}, "
                                    f"Equity: ${current_equity:.2f} | 0 Groq Token Impact)"
                                )
                                await self._switch_active_symbol(target_symbol)
                                if not is_client_banned(self.binance_client):
                                    try:
                                        if hasattr(self.binance_client, "set_margin_type"):
                                            await self.binance_client.set_margin_type(target_symbol, "ISOLATED")
                                        await self.binance_client.set_leverage(target_symbol, self.config.LEVERAGE)
                                    except Exception as lev_err:
                                        logger.warning(f"Could not set margin type/leverage for new symbol {target_symbol}: {lev_err}")
            except Exception as auto_err:
                logger.warning(f"Error during auto-pair evaluation: {auto_err}")

        return report

    async def get_screening_status(self) -> Dict[str, Any]:
        """Returns latest screening report or triggers initial scan."""
        if not self.market_screener.latest_report:
            if self.binance_client.is_banned():
                # TR-022: Return safe empty initial report during rate-limit ban to prevent startup REST flood
                return {
                    "timestamp": time.time(),
                    "session": self.market_screener.get_session_info(),
                    "current_equity": self.risk_service.current_equity,
                    "btc_min_equity_threshold": getattr(self.config, "BTC_MIN_EQUITY_THRESHOLD", 300.0),
                    "actionable_setup_found": False,
                    "total_screened": 0,
                    "items": [],
                    "best_setup": None
                }
            return await self.run_market_screening()
        return self.market_screener.latest_report

    def get_system_status(self) -> Dict[str, Any]:
        uptime = int(time.time() - self.start_time)
        session_info = self.market_screener.get_session_info()
        is_banned = self.binance_client.is_banned()
        return {
            "running": self.running,
            "exchange_provider": "binance",
            "trading_mode": self.config.TRADING_MODE,
            "active_symbol": self.config.SYMBOL,
            "auto_pair_selection": getattr(self.config, "AUTO_PAIR_SELECTION", True),
            "btc_min_equity_threshold": getattr(self.config, "BTC_MIN_EQUITY_THRESHOLD", 300.0),
            "total_equity": round(self.risk_service.current_equity, 2),
            "available_balance": round(self.risk_service.available_balance, 2),
            "wallet_balance": round(self.risk_service.wallet_balance, 2),
            "unrealized_pnl": round(self.risk_service.unrealized_pnl, 2),
            "daily_pnl": round(self.risk_service.daily_pnl, 2),
            "daily_drawdown_pct": round(self.risk_service.daily_drawdown_pct, 4),
            "peak_equity": round(self.risk_service.day_peak_equity, 2),
            "day_start_equity": round(self.risk_service.day_start_equity, 2),
            "killswitch_active": self.risk_service.killswitch_active,
            "rate_limit_banned": is_banned,
            "rate_limit_banned_until": self.binance_client.banned_until if is_banned else None,
            "eval_mode": "candle_close_15m" if self.config.EVAL_ON_CANDLE_CLOSE_ONLY else "interval_cooldown",
            "last_evaluated_candle_time": self.last_evaluated_candle_time,
            "post_trade_cooldown_remaining": max(0, int(getattr(self.config, "POST_TRADE_COOLDOWN_SECONDS", 1800.0) - (time.time() - self.last_trade_closed_time))) if self.last_trade_closed_time > 0 else 0,
            "uptime_seconds": uptime,
            "session": session_info,
            "last_screen_time": self.last_screen_time
        }
