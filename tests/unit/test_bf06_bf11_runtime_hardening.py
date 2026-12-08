"""Regression unit tests for BF-06 through BF-10 runtime, screener, accounting, and resilience hardening (PM-057)."""

import asyncio
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.services.binance_client import BinanceFuturesClient, SymbolSpec
from src.backend.services.data_fetcher import DataFetcher
from src.backend.services.db_service import DBService
from src.backend.services.execution_service import ExecutionService
from src.backend.services.market_screener import MarketScreener
from src.backend.services.risk_service import RiskService


def _make_live_client_mock(**overrides) -> MagicMock:
    client = MagicMock(spec=BinanceFuturesClient)
    client.api_key = "live_key_stub"
    client.testnet = False
    client.is_banned = MagicMock(return_value=False)
    client.round_price = MagicMock(side_effect=lambda _s, p: round(float(p), 2))
    client.round_quantity = MagicMock(side_effect=lambda _s, q: round(float(q), 3))
    client.get_symbol_spec = MagicMock(return_value=None)
    client.get_open_positions = AsyncMock(return_value=[])
    client.get_latest_user_trades = AsyncMock(return_value=[])
    client.cancel_all_open_orders = AsyncMock(return_value={})
    client.cancel_all_algo_orders = AsyncMock(return_value={})
    client.close_position_market = AsyncMock(return_value={"status": "FILLED"})
    client.invalidate_positions_cache = MagicMock()
    for k, v in overrides.items():
        setattr(client, k, v)
    return client


async def _close_bot(bot: TradingBot) -> None:
    await bot.binance_client.close()
    await bot.llm_client.close()
    await bot.discord_notifier.close()


# =====================================================================
# BF-06: Auto-Pair Switch Race, Candle Gate Reset & Multi-Symbol Monitor
# =====================================================================


@pytest.mark.asyncio
async def test_bf06_auto_pair_switch_defers_during_eval_and_fails_closed_on_unknown_positions(tmp_path):
    """Auto-pair switch must not mutate active symbol while evaluating_trade=True or when positions are None/banned."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "bf06_race.db")
    cfg.AUTO_PAIR_SELECTION = True
    cfg.SYMBOL = "BTCUSDT"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""

    bot = TradingBot(config=cfg)
    bot.binance_client.api_key = "live_key_stub"
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.binance_client.set_margin_type = AsyncMock()
    bot.binance_client.set_leverage = AsyncMock()
    bot.data_fetcher.update_watchlist = AsyncMock()
    bot.data_fetcher.switch_symbol = AsyncMock()
    bot.market_screener.screen_all = AsyncMock(return_value={
        "actionable_setup_found": True,
        "top_k_symbols": ["SOLUSDT", "BTCUSDT"],
        "best_setup": {
            "symbol": "SOLUSDT",
            "capital_eligible": True,
            "confluence_score": 70,
            "bias": "LONG",
        },
    })

    try:
        # 1. Evaluating trade active -> must defer switch
        bot.evaluating_trade = True
        await bot.run_market_screening()
        assert bot.config.SYMBOL == "BTCUSDT"
        bot.data_fetcher.switch_symbol.assert_not_called()

        # 2. Authenticated get_open_positions returns None -> fail closed, no switch
        bot.evaluating_trade = False
        bot.binance_client.get_open_positions = AsyncMock(return_value=None)
        await bot.run_market_screening()
        assert bot.config.SYMBOL == "BTCUSDT"
        bot.data_fetcher.switch_symbol.assert_not_called()

        # 3. Client banned -> fail closed, no switch
        bot.binance_client.is_banned = MagicMock(return_value=True)
        bot.binance_client.get_open_positions = AsyncMock(return_value=[])
        await bot.run_market_screening()
        assert bot.config.SYMBOL == "BTCUSDT"
        bot.data_fetcher.switch_symbol.assert_not_called()

        # 4. Safe state -> switches cleanly
        bot.binance_client.is_banned = MagicMock(return_value=False)
        await bot.run_market_screening()
        assert bot.config.SYMBOL == "SOLUSDT"
        bot.data_fetcher.switch_symbol.assert_awaited_once_with("SOLUSDT")
    finally:
        await _close_bot(bot)


@pytest.mark.asyncio
async def test_bf06_candle_gate_resets_per_symbol_and_blocks_stale_ticks(tmp_path):
    """Switching BTC -> SOL clears last_evaluated_candle_time for SOL without allowing duplicate BTC eval in same candle."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "bf06_candle.db")
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.EVAL_ON_CANDLE_CLOSE_ONLY = True
    cfg.SYMBOL = "BTCUSDT"

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = ""
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.risk_service.update_equity_metrics = AsyncMock(return_value={
        "total_equity": 100.0,
        "daily_drawdown_pct": 0.0,
        "killswitch_active": False,
    })
    bot.data_fetcher.switch_symbol = AsyncMock()
    bot.council_coordinator.evaluate_market_setup = AsyncMock(return_value={"decision": "VETO", "recommended_qty": 0.0})

    def _kline_payload(sym: str, open_time: int) -> dict:
        return {
            "symbol": sym,
            "price": 100.0,
            "candle_open_time": open_time,
            "is_closed": True,
            "ema_200": 95.0,
            "rsi": 52.0,
            "atr": 1.0,
            "volume": 1000.0,
            "vol_sma": 800.0,
            "price_24h_change_pct": 1.5,
            "funding_rate": 0.0001,
            "best_bid": 99.9,
            "best_ask": 100.1,
            "order_book_imbalance": 0.1,
        }

    try:
        # 1. Evaluate BTCUSDT on candle 1000
        await bot._on_kline_update(_kline_payload("BTCUSDT", 1000))
        assert bot.council_coordinator.evaluate_market_setup.await_count == 1

        # 2. Switch to SOLUSDT -> SOLUSDT must evaluate on the SAME candle_open_time=1000 (not deadlocked)
        await bot._switch_active_symbol("SOLUSDT")
        assert bot.last_evaluated_candle_time is None

        # Stale BTCUSDT tick after switch must be ignored for council evaluation
        await bot._on_kline_update(_kline_payload("BTCUSDT", 2000))
        assert bot.council_coordinator.evaluate_market_setup.await_count == 1

        await bot._on_kline_update(_kline_payload("SOLUSDT", 1000))
        assert bot.council_coordinator.evaluate_market_setup.await_count == 2

        # 3. Switch back to BTCUSDT in same candle 1000 -> must NOT double-evaluate BTCUSDT
        await bot._switch_active_symbol("BTCUSDT")
        assert bot.last_evaluated_candle_time == 1000
        await bot._on_kline_update(_kline_payload("BTCUSDT", 1000))
        assert bot.council_coordinator.evaluate_market_setup.await_count == 2
    finally:
        await _close_bot(bot)


@pytest.mark.asyncio
async def test_bf06_multi_symbol_open_trade_receives_breakeven_ratchet(tmp_path):
    """Open trade on non-active symbol (ETHUSDT while active symbol is SOLUSDT) still gets BE ratchet."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "bf06_multisym.db")
    cfg.SYMBOL = "SOLUSDT"
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.TRAILING_STOP_ENABLED = True
    cfg.STAGNATION_EXIT_ENABLED = False
    cfg.BREAKEVEN_R_MULT = 0.85

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = ""
    # ETHUSDT LONG @ 2000, SL 1960 (1R = 40), TP 2080
    eth_trade_id = await bot.db.record_trade_entry("ETHUSDT", "LONG", 2000.0, 0.1, 1960.0, 2080.0, leverage=5)
    # Seed DataFetcher ticker price for ETHUSDT at +1.0R (2040.0 >= 0.85R)
    bot.data_fetcher.market_tickers["ETHUSDT"] = {"symbol": "ETHUSDT", "price": 2040.0}

    try:
        # Incoming tick is for active symbol SOLUSDT (no open SOL trade)
        await bot._check_active_positions(current_price=150.0, symbol="SOLUSDT", atr=1.0)

        assert eth_trade_id in bot.active_trade_peaks
        assert bot.active_trade_peaks[eth_trade_id]["breakeven_set"] is True
        eth_trades = await bot.db.get_open_trades("ETHUSDT")
        assert eth_trades[0]["stop_loss"] > 2000.0
    finally:
        await _close_bot(bot)


# =====================================================================
# BF-07: DataFetcher.update_watchlist() Throttle Dirty Flag
# =====================================================================


@pytest.mark.asyncio
async def test_bf07_update_watchlist_preserves_dirty_flag_across_60s_throttle():
    """Throttled update_watchlist() must resubscribe on subsequent identical Top-K call once 60s elapses."""
    client = MagicMock(spec=BinanceFuturesClient)
    client.testnet = True
    fetcher = DataFetcher(binance_client=client, event_bus=EventBus(), symbol="SOLUSDT", watchlist=["SOLUSDT"])
    fetcher._running = True
    fetcher._subscribed_watchlist = ["SOLUSDT"]
    fetcher._last_watchlist_reconnect = time.time()  # Just reconnected -> inside 60s throttle
    fetcher._stream_loop = AsyncMock()

    with patch("src.backend.services.data_fetcher.asyncio.create_task") as mock_create_task:
        mock_task = MagicMock()
        mock_task.done.return_value = True
        mock_create_task.return_value = mock_task

        # Call 1: inside 60s throttle -> updates self.watchlist and retains _watchlist_dirty=True
        await fetcher.update_watchlist(["SOLUSDT", "DOGEUSDT", "SUIUSDT"])
        assert set(fetcher.watchlist) == {"SOLUSDT", "DOGEUSDT", "SUIUSDT"}
        assert fetcher._watchlist_dirty is True
        assert mock_create_task.call_count == 0

        # Call 2: after 60s elapses, SAME list passed -> must STILL trigger WS resubscribe!
        fetcher._last_watchlist_reconnect = time.time() - 65.0
        await fetcher.update_watchlist(["SOLUSDT", "DOGEUSDT", "SUIUSDT"])
        assert fetcher._watchlist_dirty is False
        assert set(fetcher._subscribed_watchlist) == {"SOLUSDT", "DOGEUSDT", "SUIUSDT"}
        assert mock_create_task.call_count == 1
        # Close unawaited coroutine passed to mocked create_task to avoid warning
        coro = mock_create_task.call_args[0][0]
        coro.close()


# =====================================================================
# BF-08: Directional SMC Scoring & BR-024 Alpha Priority in ALL Mode
# =====================================================================


@pytest.mark.asyncio
async def test_bf08_directional_smc_score_and_br024_alpha_priority_in_all_mode():
    """Bearish OB/FVG above EMA200 must subtract score, and actionable SOLUSDT must beat BTC/ETH in ALL mode."""
    client = BinanceFuturesClient()
    client.is_banned = MagicMock(return_value=False)
    client.symbol_specs = {
        "BTCUSDT": SymbolSpec("BTCUSDT", tick_size=0.1, price_precision=1, step_size=0.001, min_qty=0.001, qty_precision=3, min_notional=100.0),
        "ETHUSDT": SymbolSpec("ETHUSDT", tick_size=0.01, price_precision=2, step_size=0.01, min_qty=0.01, qty_precision=2, min_notional=20.0),
        "SOLUSDT": SymbolSpec("SOLUSDT", tick_size=0.01, price_precision=2, step_size=0.1, min_qty=0.1, qty_precision=1, min_notional=5.0),
    }

    try:
        fetcher = DataFetcher(binance_client=client, event_bus=EventBus(), symbol="SOLUSDT", watchlist=["SOLUSDT"])
        # Build 40-candle uptrend buffer so price > ema_200 and neutral RSI (~55)
        fetcher.candle_buffers["SOLUSDT"] = [
            {"t": 1700000000000 + i * 900000, "o": 100.0 + i * 0.5, "h": 101.0 + i * 0.5, "l": 99.5 + i * 0.5, "c": 100.5 + i * 0.5, "v": 1000.0}
            for i in range(40)
        ]

        screener = MarketScreener(
            binance_client=client,
            watchlist=None,
            data_fetcher=fetcher,
            watchlist_mode="ALL",
        )

        # Force bearish OB + bearish FVG while price > EMA200: must subtract -25 and -20 (NOT add!)
        with patch(
            "src.backend.services.market_screener.detect_order_block_directional",
            return_value={"bullish_ob": False, "bearish_ob": True, "order_block_detected": True},
        ), patch(
            "src.backend.services.market_screener.detect_fvg_directional",
            return_value={"bullish_fvg": False, "bearish_fvg": True, "fvg_detected": True},
        ):
            item = await screener.screen_symbol("SOLUSDT", current_equity=1000.0)
            assert item is not None
            # Trend (+25) - Bearish OB (-25) - Bearish FVG (-20) = -20 (or lower if RSI > 65)
            assert item["confluence_score"] < 0

        # BR-024 in ALL mode: SOLUSDT (score 50) beats BTCUSDT (75) and ETHUSDT (70)
        screener.get_session_info = MagicMock(return_value={"hour_utc": 14.0, "active_session": "LONDON"})
        screener._select_stage1_funnel_candidates = MagicMock(
            return_value=(["BTCUSDT", "ETHUSDT", "SOLUSDT"], 3, 3)
        )
        items_map = {
            "BTCUSDT": {"symbol": "BTCUSDT", "confluence_score": 75, "capital_eligible": True, "bias": "LONG"},
            "ETHUSDT": {"symbol": "ETHUSDT", "confluence_score": 70, "capital_eligible": True, "bias": "LONG"},
            "SOLUSDT": {"symbol": "SOLUSDT", "confluence_score": 50, "capital_eligible": True, "bias": "LONG"},
        }
        screener.screen_symbol = AsyncMock(side_effect=lambda sym, **kw: items_map[sym])
        report = await screener.screen_all(current_equity=1000.0)
        assert report["actionable_setup_found"] is True
        assert report["best_setup"]["symbol"] == "SOLUSDT"
    finally:
        await client.close()


# =====================================================================
# BF-09: userTrades qty Cap & Single-Count Commission Accounting
# =====================================================================


@pytest.mark.asyncio
async def test_bf09_user_trades_qty_cap_and_no_double_commission(tmp_path):
    """userTrades aggregation must stop at trade qty and not double-subtract commission against DB audit."""
    db = DBService(str(tmp_path / "bf09_pnl.db"))
    bus = EventBus()

    # Case 1: Subsequent trade fill in same window must NOT be summed beyond trade qty=1.0
    t1_id = await db.record_trade_entry("SOLUSDT", "LONG", 100.0, 1.0, 98.0, 104.0, leverage=5)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    client = _make_live_client_mock(
        get_latest_user_trades=AsyncMock(return_value=[
            {"id": 1, "side": "SELL", "price": "104.0", "qty": "1.0", "commission": "0.10", "realizedPnl": "4.00", "time": now_ms - 5000},
            {"id": 2, "side": "SELL", "price": "110.0", "qty": "2.0", "commission": "0.50", "realizedPnl": "20.00", "time": now_ms - 1000},
        ])
    )
    svc = ExecutionService(client, db, bus, leverage=5)
    settled1 = await svc.settle_and_record_exit(
        trade={"id": t1_id, "symbol": "SOLUSDT", "side": "LONG", "entry_price": 100.0, "qty": 1.0, "entry_time": datetime.fromtimestamp((now_ms - 20000) / 1000, tz=timezone.utc).isoformat()},
        exit_price=104.0,
        exit_reason="TP",
    )
    assert settled1["realized_pnl"] == pytest.approx(4.00)
    assert settled1["commission"] == pytest.approx(0.10)

    # Case 2: Fallback PnL (realizedPnl="0") with non-zero commission must NOT be subtracted twice by DB audit
    db2 = DBService(str(tmp_path / "bf09_nodb.db"))
    t2_id = await db2.record_trade_entry("SOLUSDT", "LONG", 100.0, 1.0, 98.0, 104.0, leverage=5)
    client2 = _make_live_client_mock(
        get_latest_user_trades=AsyncMock(return_value=[
            {"id": 10, "side": "SELL", "price": "105.0", "qty": "1.0", "commission": "0.25", "realizedPnl": "0.0", "time": now_ms - 2000},
        ])
    )
    svc2 = ExecutionService(client2, db2, bus, leverage=5)
    settled2 = await svc2.settle_and_record_exit(
        trade={"id": t2_id, "symbol": "SOLUSDT", "side": "LONG", "entry_price": 100.0, "qty": 1.0, "entry_time": datetime.fromtimestamp((now_ms - 20000) / 1000, tz=timezone.utc).isoformat()},
        exit_price=105.0,
        exit_reason="FALLBACK_PNL",
    )
    assert settled2["realized_pnl"] == pytest.approx(5.00)
    assert settled2["commission"] == pytest.approx(0.25)

    perf = await db2.get_historical_strategy_performance()
    audit = await db2.get_historical_trade_audit()
    assert perf["net_pnl"] == pytest.approx(4.75)
    assert audit["net_after_commission"] == pytest.approx(4.75)


# =====================================================================
# BF-10: DB Loop Safety, -1021 Retry Rate-Limit & Killswitch Persist
# =====================================================================


def test_bf10_db_lock_rebinds_across_event_loops(tmp_path):
    """DBService._lock must re-bind cleanly across distinct asyncio event loops without RuntimeError."""
    db = DBService(str(tmp_path / "bf10_loops.db"))

    async def _write_and_read(sym: str):
        tid = await db.record_trade_entry(sym, "LONG", 100.0, 1.0, 98.0, 104.0, leverage=5)
        rows = await db.get_open_trades(sym)
        assert len(rows) == 1
        assert rows[0]["id"] == tid

    asyncio.run(_write_and_read("SOLUSDT"))
    asyncio.run(_write_and_read("ETHUSDT"))


@pytest.mark.asyncio
async def test_bf10_request_1021_retry_429_or_418_activates_circuit_breaker():
    """HTTP 429/418 returned on -1021 retry MUST activate banned_until and emit api_rate_limit."""
    bus = EventBus()
    rate_events = []
    bus.subscribe("api_rate_limit", lambda p: rate_events.append(p))

    client = BinanceFuturesClient(api_key="live_k", api_secret="live_s", testnet=True, event_bus=bus)
    client.time_synced = True
    client.sync_server_time = AsyncMock(return_value=0)

    def _make_resp(status: int, payload: dict, headers: dict | None = None):
        resp = MagicMock()
        resp.status = status
        resp.headers = headers or {}
        resp.json = AsyncMock(return_value=payload)
        resp.text = AsyncMock(return_value=str(payload))
        ctx = MagicMock()
        ctx.__aenter__ = AsyncMock(return_value=resp)
        ctx.__aexit__ = AsyncMock(return_value=False)
        return ctx

    r1 = _make_resp(400, {"code": -1021, "msg": "Timestamp outside recvWindow"})
    r2 = _make_resp(429, {"code": -1003, "msg": "Too many requests"}, headers={"Retry-After": "12.5"})

    fake_session = MagicMock()
    fake_session.closed = False
    fake_session.request = MagicMock(side_effect=[r1, r2])
    client._get_session = AsyncMock(return_value=fake_session)

    try:
        with pytest.raises(Exception, match="IP paused"):
            await client._request("GET", "/fapi/v2/account", signed=True)
        await asyncio.sleep(0.02)
        assert client.is_banned() is True
        assert len(rate_events) == 1
        assert rate_events[0]["status_code"] == 429
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_bf10_killswitch_reset_persists_across_restart(tmp_path):
    """Manual reset_killswitch_async persists baseline in SQLite so restart on same UTC day does not re-lock."""
    db = DBService(str(tmp_path / "bf10_killswitch.db"))
    # Earlier today peak was 100.0, current equity dropped to 94.0 (6% drawdown >= 4% killswitch)
    await db.record_pnl_snapshot(100.0, 0.0, 0.0, 100.0)
    await db.record_pnl_snapshot(94.0, -6.0, 0.06, 100.0)

    mock_client = _make_live_client_mock(
        get_account_summary=AsyncMock(return_value={
            "total_equity": 94.0,
            "available_balance": 94.0,
            "wallet_balance": 94.0,
            "unrealized_pnl": 0.0,
        })
    )

    risk1 = RiskService(mock_client, db, max_daily_drawdown_pct=0.04)
    await risk1.initialize_day_baseline()
    metrics1 = await risk1.update_equity_metrics(force=True)
    assert metrics1["killswitch_active"] is True

    # Reset killswitch (persists baseline=94.0 & reset_at_utc)
    await risk1.reset_killswitch_async()
    assert risk1.killswitch_active is False

    # Simulate process restart on same UTC day with a fresh RiskService instance
    risk2 = RiskService(mock_client, db, max_daily_drawdown_pct=0.04)
    await risk2.initialize_day_baseline()
    metrics2 = await risk2.update_equity_metrics(force=True)
    assert metrics2["killswitch_active"] is False
    assert metrics2["peak_equity"] == pytest.approx(94.0)
    assert metrics2["day_start_equity"] == pytest.approx(94.0)
