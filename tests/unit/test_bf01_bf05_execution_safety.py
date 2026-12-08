"""
Hermetic Regression Tests for PM-056 (BF-01 through BF-05 Execution Safety Hardening).

Covers:
- BF-01: Unfilled LIMIT/POST_ONLY Option A cancel & abort; partial fill preservation; EXPIRED abort.
- BF-02: Safe Algo SL Ratchet (create replacement first, keep SL/DB on failure, -2021 immediate trigger, TP preserved).
- BF-03: Zero synthetic $1000 fallback when authenticated, ban gate, Min-Notional risk/margin caps, genuine 0.0 balance cache reset.
- BF-04: Atomic SQLite record_trade_exit (OPEN -> CLOSED bool), concurrent exit dedup, Close-Before-Cancel on manual/panic close, None fail-closed.
- BF-05: TR-024 emergency abort routed via SSOT settle_and_record_exit() with entry_time fill reconciliation & trade_closed emission.
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.services.binance_client import BinanceFuturesClient, SymbolSpec
from src.backend.services.db_service import DBService
from src.backend.services.execution_service import ExecutionService


def _make_live_client_mock(**overrides) -> MagicMock:
    client = MagicMock(spec=BinanceFuturesClient)
    client.api_key = "live_key"
    client.testnet = False
    client.last_known_balance = 1000.0
    client.is_banned = MagicMock(return_value=False)
    client.set_margin_type = AsyncMock(return_value=True)
    client.set_leverage = AsyncMock(return_value={"leverage": 5})
    client.get_account_balance = AsyncMock(return_value=1000.0)
    client.round_quantity = MagicMock(side_effect=lambda s, q: round(float(q), 3))
    client.round_price = MagicMock(side_effect=lambda s, p: round(float(p), 2))
    client.get_symbol_spec = MagicMock(
        return_value=SymbolSpec(
            symbol="SOLUSDT",
            tick_size=0.01,
            step_size=0.1,
            min_qty=0.1,
            min_notional=5.0,
            price_precision=2,
            qty_precision=1,
        )
    )
    client.create_order = AsyncMock(return_value={"orderId": 101, "status": "FILLED", "avgPrice": "100.00"})
    client.get_order = AsyncMock(return_value={"orderId": 101, "status": "FILLED", "executedQty": "1.0", "avgPrice": "100.00"})
    client.cancel_order = AsyncMock(return_value={"orderId": 101, "status": "CANCELED", "executedQty": "0"})
    client.create_algo_order = AsyncMock(return_value={"algoId": 500, "code": 200})
    client.cancel_algo_order = AsyncMock(return_value={"code": 200, "msg": "success"})
    client.cancel_all_open_orders = AsyncMock(return_value={})
    client.cancel_all_algo_orders = AsyncMock(return_value={})
    client.get_open_algo_orders = AsyncMock(return_value=[])
    client.get_open_positions = AsyncMock(return_value=[])
    client.close_position_market = AsyncMock(return_value={"orderId": 999, "status": "FILLED"})
    client.get_ticker_price = AsyncMock(return_value=100.0)
    client.get_latest_user_trades = AsyncMock(return_value=[])
    client.invalidate_positions_cache = MagicMock()
    for k, v in overrides.items():
        setattr(client, k, v)
    return client


# =====================================================================
# BF-01: Entry Order Fill Verification (Option A)
# =====================================================================


@pytest.mark.asyncio
async def test_bf01_unfilled_limit_entry_canceled_and_aborted_option_a(tmp_path):
    """Unfilled LIMIT/POST_ONLY entry (status=NEW, executedQty=0) must cancel & return None without SQLite OPEN or SL/TP."""
    db = DBService(str(tmp_path / "bf01_unfilled.db"))
    bus = EventBus()
    client = _make_live_client_mock()
    client.create_order = AsyncMock(return_value={"orderId": 201, "status": "NEW", "executedQty": "0"})
    client.get_order = AsyncMock(return_value={"orderId": 201, "status": "NEW", "executedQty": "0"})
    client.cancel_order = AsyncMock(return_value={"orderId": 201, "status": "CANCELED", "executedQty": "0"})

    svc = ExecutionService(client, db, bus, leverage=5)
    svc._limit_fill_poll_attempts = 2
    svc._limit_fill_poll_interval = 0.0

    res = await svc.execute_approved_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=100.0,
        stop_loss=98.0,
        take_profit=104.0,
        quantity=1.0,
        order_type="POST_ONLY",
        leverage=5,
        suggested_price=99.90,
    )

    assert res is None
    assert client.create_order.await_count == 1  # No MARKET fallback chase under Option A
    client.cancel_order.assert_awaited_once_with("SOLUSDT", 201)
    assert client.create_algo_order.await_count == 0
    assert await db.get_open_trades("SOLUSDT") == []


@pytest.mark.asyncio
async def test_bf01_partial_fill_on_canceled_limit_protects_actual_qty(tmp_path):
    """Partially filled entry canceled at poll timeout must record & bracket ONLY the actual executedQty without min_qty inflation."""
    db = DBService(str(tmp_path / "bf01_partial.db"))
    bus = EventBus()
    client = _make_live_client_mock()
    client.create_order = AsyncMock(return_value={"orderId": 301, "status": "NEW", "executedQty": "0"})
    client.get_order = AsyncMock(side_effect=[
        {"orderId": 301, "status": "PARTIALLY_FILLED", "executedQty": "0.4", "avgPrice": "0"},
        {"orderId": 301, "status": "PARTIALLY_FILLED", "executedQty": "0.4", "avgPrice": "100.50"},
    ])
    client.cancel_order = AsyncMock(
        return_value={"orderId": 301, "status": "CANCELED", "executedQty": "0.4", "avgPrice": "100.50"}
    )

    svc = ExecutionService(client, db, bus, leverage=5)
    svc._limit_fill_poll_attempts = 1
    svc._limit_fill_poll_interval = 0.0

    res = await svc.execute_approved_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=100.0,
        stop_loss=98.0,
        take_profit=104.0,
        quantity=1.0,
        order_type="LIMIT",
        leverage=5,
    )

    assert res is not None
    assert res["qty"] == pytest.approx(0.4)
    assert res["entry_price"] == pytest.approx(100.50)
    # Algo SL and TP both receive actual partial qty 0.4
    assert client.create_algo_order.await_count == 2
    assert client.create_algo_order.await_args_list[0].kwargs["quantity"] == pytest.approx(0.4)
    open_trades = await db.get_open_trades("SOLUSDT")
    assert len(open_trades) == 1
    assert open_trades[0]["qty"] == pytest.approx(0.4)


@pytest.mark.asyncio
async def test_bf01_expired_zero_fill_aborts_cleanly(tmp_path):
    """EXPIRED entry order with zero executedQty must abort cleanly without DB write or cancel."""
    db = DBService(str(tmp_path / "bf01_expired.db"))
    bus = EventBus()
    client = _make_live_client_mock()
    client.create_order = AsyncMock(return_value={"orderId": 401, "status": "EXPIRED", "executedQty": "0"})

    svc = ExecutionService(client, db, bus, leverage=5)
    res = await svc.execute_approved_trade(
        symbol="SOLUSDT",
        action="SHORT",
        entry_price=100.0,
        stop_loss=102.0,
        take_profit=96.0,
        quantity=1.0,
        order_type="LIMIT",
        leverage=5,
    )

    assert res is None
    assert client.cancel_order.await_count == 0
    assert await db.get_open_trades("SOLUSDT") == []


# =====================================================================
# BF-02: Safe Algo SL Ratchet
# =====================================================================


@pytest.mark.asyncio
async def test_bf02_sl_ratchet_preserves_old_sl_when_replacement_fails(tmp_path):
    """When replacement create_algo_order fails, old SL/TP must NOT be cancelled and breakeven_set remains False."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "bf02_fail.db")
    cfg.BINANCE_API_KEY = "live_key"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""

    bot = TradingBot(config=cfg)
    bot.binance_client.api_key = "live_key"
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(
        return_value=[{"symbol": "SOLUSDT", "side": "LONG", "size": 2.0, "entry_price": 100.0}]
    )
    bot.binance_client.get_open_algo_orders = AsyncMock(return_value=[
        {"algoId": 111, "orderType": "STOP_MARKET"},
        {"algoId": 222, "orderType": "TAKE_PROFIT_MARKET"},
    ])
    bot.binance_client.create_algo_order = AsyncMock(side_effect=RuntimeError("503 Exchange Busy"))
    bot.binance_client.cancel_algo_order = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()

    trade_id = await bot.db.record_trade_entry("SOLUSDT", "LONG", 100.0, 2.0, 98.0, 104.0, leverage=5)
    try:
        # Profit >= 0.85R (100 + 0.85*2 = 101.7; test at 102.0 = 1.0R)
        await bot._check_active_positions(current_price=102.0, symbol="SOLUSDT", atr=0.5)

        assert bot.binance_client.create_algo_order.await_count == 1
        assert bot.binance_client.cancel_algo_order.await_count == 0
        assert bot.binance_client.cancel_all_algo_orders.await_count == 0
        assert bot.active_trade_peaks[trade_id]["breakeven_set"] is False
        trades = await bot.db.get_open_trades("SOLUSDT")
        assert trades[0]["stop_loss"] == pytest.approx(98.0)
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()


@pytest.mark.asyncio
async def test_bf02_sl_ratchet_creates_first_then_cancels_only_old_sl(tmp_path):
    """Successful SL ratchet places new reduceOnly STOP_MARKET BEFORE cancelling only old STOP_MARKET algoId."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "bf02_ok.db")
    cfg.BINANCE_API_KEY = "live_key"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""

    bot = TradingBot(config=cfg)
    bot.binance_client.api_key = "live_key"
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(
        return_value=[{"symbol": "SOLUSDT", "side": "LONG", "size": 2.0, "entry_price": 100.0}]
    )
    bot.binance_client.get_open_algo_orders = AsyncMock(return_value=[
        {"algoId": 111, "orderType": "STOP_MARKET"},
        {"algoId": 222, "orderType": "TAKE_PROFIT_MARKET"},
    ])

    call_sequence = []

    async def track_create(**kwargs):
        call_sequence.append(("create_algo_order", kwargs))
        return {"algoId": 333}

    async def track_cancel(symbol, algo_id):
        call_sequence.append(("cancel_algo_order", symbol, algo_id))
        return {"code": 200}

    bot.binance_client.create_algo_order = AsyncMock(side_effect=track_create)
    bot.binance_client.cancel_algo_order = AsyncMock(side_effect=track_cancel)
    bot.binance_client.cancel_all_algo_orders = AsyncMock()

    trade_id = await bot.db.record_trade_entry("SOLUSDT", "LONG", 100.0, 2.0, 98.0, 104.0, leverage=5)
    try:
        await bot._check_active_positions(current_price=102.0, symbol="SOLUSDT", atr=0.5)

        assert call_sequence[0][0] == "create_algo_order"
        assert call_sequence[0][1]["close_position"] is False
        assert call_sequence[0][1]["reduce_only"] is True
        assert call_sequence[0][1]["quantity"] == pytest.approx(2.0)
        assert call_sequence[1] == ("cancel_algo_order", "SOLUSDT", 111)
        assert len(call_sequence) == 2  # TP algoId 222 untouched!
        assert bot.binance_client.cancel_all_algo_orders.await_count == 0
        assert bot.active_trade_peaks[trade_id]["breakeven_set"] is True
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()


@pytest.mark.asyncio
async def test_bf02_sl_ratchet_2021_immediate_trigger_executes_market_exit(tmp_path):
    """Binance -2021 on SL ratchet triggers immediate atomic market close & SSOT settlement."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "bf02_2021.db")
    cfg.BINANCE_API_KEY = "live_key"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""

    bot = TradingBot(config=cfg)
    bot.binance_client.api_key = "live_key"
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(
        return_value=[{"symbol": "SOLUSDT", "side": "LONG", "size": 2.0, "entry_price": 100.0}]
    )
    bot.binance_client.get_open_algo_orders = AsyncMock(return_value=[{"algoId": 111, "orderType": "STOP_MARKET"}])
    bot.binance_client.create_algo_order = AsyncMock(
        side_effect=Exception("Binance API Error (-2021): Order would immediately trigger.")
    )
    bot.binance_client.close_position_market = AsyncMock(return_value={"status": "FILLED"})
    bot.binance_client.cancel_all_open_orders = AsyncMock(return_value={})
    bot.binance_client.cancel_all_algo_orders = AsyncMock(return_value={})
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[])

    trade_id = await bot.db.record_trade_entry("SOLUSDT", "LONG", 100.0, 2.0, 98.0, 104.0, leverage=5)
    try:
        await bot._check_active_positions(current_price=102.0, symbol="SOLUSDT", atr=0.5)

        bot.binance_client.close_position_market.assert_awaited_once_with("SOLUSDT", "LONG", 2.0)
        assert await bot.db.get_open_trades("SOLUSDT") == []
        assert trade_id not in bot.active_trade_peaks
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()


# =====================================================================
# BF-03: Zero Synthetic $1000 Fallback, Ban Gate, Min-Notional Caps, Zero Cache
# =====================================================================


@pytest.mark.asyncio
async def test_bf03_authenticated_zero_or_failed_balance_fails_closed(tmp_path):
    """Authenticated entry MUST return None (never fallback to $1000) when balance is 0.0, banned, or throws."""
    db = DBService(str(tmp_path / "bf03_fail_closed.db"))
    bus = EventBus()

    # Case 1: balance returns 0.0
    client = _make_live_client_mock(get_account_balance=AsyncMock(return_value=0.0))
    svc = ExecutionService(client, db, bus, leverage=5)
    assert await svc.execute_approved_trade("SOLUSDT", "LONG", 100.0, 98.0, 104.0, 0.5) is None
    assert client.create_order.await_count == 0

    # Case 2: balance throws
    client2 = _make_live_client_mock(get_account_balance=AsyncMock(side_effect=RuntimeError("timeout")))
    svc2 = ExecutionService(client2, db, bus, leverage=5)
    assert await svc2.execute_approved_trade("SOLUSDT", "LONG", 100.0, 98.0, 104.0, 0.5) is None
    assert client2.create_order.await_count == 0

    # Case 3: rate-limit banned
    client3 = _make_live_client_mock(is_banned=MagicMock(return_value=True))
    svc3 = ExecutionService(client3, db, bus, leverage=5)
    assert await svc3.execute_approved_trade("SOLUSDT", "LONG", 100.0, 98.0, 104.0, 0.5) is None
    assert client3.create_order.await_count == 0


@pytest.mark.asyncio
async def test_bf03_min_notional_promotion_respects_3pct_risk_cap(tmp_path):
    """Min-Notional Gate rejects promotion if promoted SL dollar risk exceeds 3.0% of available balance."""
    db = DBService(str(tmp_path / "bf03_min_notional.db"))
    bus = EventBus()
    # Small $20 account; 3% risk cap = $0.60. SL dist = $10 ($100 -> $90 = 10% SL).
    # Min-notional $10 at $100 => min qty 0.1 => risk = 0.1 * $10 = $1.00 > $0.60 cap! Must abort!
    client = _make_live_client_mock(
        get_account_balance=AsyncMock(return_value=20.0),
        get_symbol_spec=MagicMock(
            return_value=SymbolSpec(
                symbol="SOLUSDT",
                tick_size=0.01,
                step_size=0.1,
                min_qty=0.1,
                min_notional=10.0,
                price_precision=2,
                qty_precision=1,
            )
        ),
    )
    svc = ExecutionService(client, db, bus, leverage=5)
    res = await svc.execute_approved_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=100.0,
        stop_loss=90.0,
        take_profit=120.0,
        quantity=0.05,
        order_type="MARKET",
        leverage=5,
    )
    assert res is None
    assert client.create_order.await_count == 0


@pytest.mark.asyncio
async def test_bf03_binance_client_accepts_genuine_zero_balance_and_resets_cache():
    """HTTP 200 payload with explicit '0.00' balances must overwrite positive last_known_* instead of serving stale cache."""
    client = BinanceFuturesClient(api_key="live_k", api_secret="live_s", testnet=True)
    client.last_known_equity = 2500.0
    client.last_known_balance = 1800.0
    client.last_known_wallet = 2500.0
    client._request = AsyncMock(return_value={
        "totalMarginBalance": "0.0",
        "availableBalance": "0.0",
        "totalWalletBalance": "0.0",
        "totalUnrealizedProfit": "0.0",
    })

    try:
        assert await client.get_account_equity() == 0.0
        assert await client.get_available_balance() == 0.0
        assert await client.get_wallet_balance() == 0.0
        summary = await client.get_account_summary()
        assert summary["total_equity"] == 0.0
        assert summary["available_balance"] == 0.0
        assert summary["wallet_balance"] == 0.0
        assert client.last_known_equity == 0.0
        assert client.last_known_balance == 0.0
        assert client.last_known_wallet == 0.0
    finally:
        await client.close()


# =====================================================================
# BF-04: Atomic Exit, Concurrent Lock, Close-Before-Cancel & None Guard
# =====================================================================


@pytest.mark.asyncio
async def test_bf04_record_trade_exit_atomic_and_concurrent_dedup(tmp_path):
    """DBService.record_trade_exit returns True once, False on duplicate, and concurrent exits emit 1 trade_closed event."""
    db = DBService(str(tmp_path / "bf04_atomic.db"))
    bus = EventBus()
    closed_events = []
    bus.subscribe("trade_closed", lambda p: closed_events.append(p))

    tid = await db.record_trade_entry("BTCUSDT", "LONG", 50000.0, 0.1, 49000.0, 52000.0, leverage=5)
    assert await db.record_trade_exit(tid, 51000.0, 100.0, 1.0) is True
    assert await db.record_trade_exit(tid, 51000.0, 100.0, 1.0) is False

    tid2 = await db.record_trade_entry("ETHUSDT", "LONG", 3000.0, 1.0, 2900.0, 3200.0, leverage=5)
    client = _make_live_client_mock()
    svc = ExecutionService(client, db, bus, leverage=5)
    trade_obj = {
        "id": tid2,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 3000.0,
        "qty": 1.0,
        "leverage": 5,
        "entry_time": datetime.now(timezone.utc).isoformat(),
    }

    async def serialized_exit(reason: str):
        async with svc.get_symbol_lock("ETHUSDT"):
            return await svc.settle_and_record_exit(trade=trade_obj, exit_price=3100.0, exit_reason=reason)

    r1, r2 = await asyncio.gather(serialized_exit("EXIT_A"), serialized_exit("EXIT_B"))
    assert len(closed_events) == 1
    assert (r1.get("already_settled") or False) != (r2.get("already_settled") or False)


@pytest.mark.asyncio
async def test_bf04_manual_and_panic_close_preserve_sl_tp_when_market_close_fails(tmp_path):
    """Failed close_position_market must NOT cancel SL/TP orders or close SQLite trade."""
    db = DBService(str(tmp_path / "bf04_fail_close.db"))
    bus = EventBus()
    await db.record_trade_entry("SOLUSDT", "LONG", 100.0, 2.0, 98.0, 104.0, leverage=5)

    client = _make_live_client_mock(
        get_open_positions=AsyncMock(return_value=[{"symbol": "SOLUSDT", "side": "LONG", "size": 2.0, "entry_price": 100.0}]),
        close_position_market=AsyncMock(side_effect=RuntimeError("500 Exchange Timeout")),
    )
    svc = ExecutionService(client, db, bus, leverage=5)

    manual_res = await svc.close_position_manual("SOLUSDT")
    assert manual_res["success"] is False
    assert client.cancel_all_open_orders.await_count == 0
    assert client.cancel_all_algo_orders.await_count == 0
    assert len(await db.get_open_trades("SOLUSDT")) == 1

    panic_res = await svc.emergency_panic_close("SOLUSDT")
    assert panic_res["success"] is False
    assert "SOLUSDT" in panic_res["failed_symbols"]
    assert client.cancel_all_open_orders.await_count == 0
    assert client.cancel_all_algo_orders.await_count == 0
    assert len(await db.get_open_trades("SOLUSDT")) == 1


@pytest.mark.asyncio
async def test_bf04_manual_close_fails_closed_when_positions_unknown(tmp_path):
    """When get_open_positions returns None (ban/error), close_position_manual must fail-closed."""
    db = DBService(str(tmp_path / "bf04_none.db"))
    bus = EventBus()
    await db.record_trade_entry("SOLUSDT", "LONG", 100.0, 2.0, 98.0, 104.0, leverage=5)

    client = _make_live_client_mock(get_open_positions=AsyncMock(return_value=None))
    svc = ExecutionService(client, db, bus, leverage=5)

    res = await svc.close_position_manual("SOLUSDT")
    assert res["success"] is False
    assert client.cancel_all_open_orders.await_count == 0
    assert client.cancel_all_algo_orders.await_count == 0
    assert len(await db.get_open_trades("SOLUSDT")) == 1


# =====================================================================
# BF-05: TR-024 Emergency Abort Routed via SSOT settle_and_record_exit()
# =====================================================================


@pytest.mark.asyncio
async def test_bf05_tr024_abort_routes_through_ssot_with_reconciliation_and_event(tmp_path):
    """TR-024 emergency SL abort must reconcile userTrades commission/PnL and emit trade_closed via SSOT."""
    db = DBService(str(tmp_path / "bf05_ssot.db"))
    bus = EventBus()
    closed_events = []
    bus.subscribe("trade_closed", lambda p: closed_events.append(p))

    client = _make_live_client_mock()
    client.create_order = AsyncMock(return_value={"orderId": 777, "status": "FILLED", "avgPrice": "100.00"})
    client.create_algo_order = AsyncMock(side_effect=Exception("Binance Error (-4129): SL rejected"))
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000) + 1000
    client.get_latest_user_trades = AsyncMock(return_value=[
        {
            "side": "SELL",
            "price": "99.50",
            "qty": "1.0",
            "commission": "0.08",
            "realizedPnl": "-0.50",
            "time": now_ms,
        }
    ])

    svc = ExecutionService(client, db, bus, leverage=5)
    with patch("asyncio.sleep", AsyncMock()):
        res = await svc.execute_approved_trade(
            symbol="SOLUSDT",
            action="LONG",
            entry_price=100.0,
            stop_loss=98.0,
            take_profit=104.0,
            quantity=1.0,
            order_type="MARKET",
            leverage=5,
        )

    assert res is None
    assert client.get_latest_user_trades.await_count == 1
    assert client.cancel_all_open_orders.await_count == 1
    assert client.cancel_all_algo_orders.await_count == 1
    assert len(closed_events) == 1
    assert closed_events[0]["realized_pnl"] == pytest.approx(-0.50)
    assert closed_events[0]["commission"] == pytest.approx(0.08)
    assert "EMERGENCY ABORT" in closed_events[0]["reason"]
    assert await db.get_open_trades("SOLUSDT") == []
