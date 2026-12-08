import pytest
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.db_service import DBService
from src.backend.core.bot import TradingBot
from src.backend.config.settings import Config


@pytest.mark.asyncio
async def test_binance_client_get_latest_user_trades_with_start_time():
    """Verifies that get_latest_user_trades passes startTime parameter to Binance REST API."""
    client = BinanceFuturesClient(api_key="test_key", api_secret="test_secret", testnet=True)
    client._request = AsyncMock(return_value=[
        {"id": 101, "symbol": "BTCUSDT", "side": "SELL", "price": "79500.0", "qty": "0.1", "realizedPnl": "50.0", "time": 1788900000000}
    ])

    trades = await client.get_latest_user_trades(symbol="BTCUSDT", limit=50, start_time=1788899000000)
    assert len(trades) == 1
    assert trades[0]["realizedPnl"] == "50.0"
    
    # Assert _request called with startTime
    client._request.assert_awaited_once_with(
        "GET",
        "/fapi/v1/userTrades",
        {"symbol": "BTCUSDT", "limit": 50, "startTime": 1788899000000},
        signed=True
    )
    await client.close()


@pytest.mark.asyncio
async def test_trading_bot_breakeven_ratchet():
    """Verifies that a trade reaching >= 1.0R gain has its Stop Loss ratcheted to Breakeven."""
    cfg = Config()
    cfg.TRAILING_STOP_ENABLED = True
    cfg.STAGNATION_EXIT_ENABLED = False
    cfg.BREAKEVEN_R_MULT = 1.0
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.db.update_trade_stop_loss = AsyncMock()

    # Open trade: LONG BTC at 70000, initial SL 69000 (risk = 1000)
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 42,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 70000.0,
        "qty": 0.1,
        "stop_loss": 69000.0,
        "take_profit": 73000.0,
        "entry_time": "2026-09-09 10:00:00"
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": 0.1, "side": "LONG", "entry_price": 70000.0}
    ])

    # Price at 70500 (gain = 500, R = 0.5) -> Not yet breakeven
    await bot._check_active_positions(current_price=70500.0, symbol="BTCUSDT", atr=500.0)
    assert bot.active_trade_peaks[42]["breakeven_set"] is False
    bot.db.update_trade_stop_loss.assert_not_awaited()

    # Price surges to 71100 (gain = 1100, R = 1.1 >= 1.0) -> Triggers Breakeven!
    await bot._check_active_positions(current_price=71100.0, symbol="BTCUSDT", atr=500.0)
    assert bot.active_trade_peaks[42]["breakeven_set"] is True
    bot.db.update_trade_stop_loss.assert_awaited_once()
    call_args = bot.db.update_trade_stop_loss.await_args[1]
    # New stop loss must be at or above entry price
    assert call_args["stop_loss"] >= 70000.0
    await bot.stop()


@pytest.mark.asyncio
async def test_trading_bot_atr_trailing_stop_execution():
    """Verifies that an open trade reaching >= 1.5R engages ATR Trailing Stop and executes when price pulls back."""
    cfg = Config()
    cfg.TRAILING_STOP_ENABLED = True
    cfg.STAGNATION_EXIT_ENABLED = False
    cfg.BREAKEVEN_R_MULT = 1.0
    cfg.TRAILING_STOP_R_MULT = 1.5
    cfg.TRAILING_STOP_ATR_MULT = 1.0
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.db.update_trade_stop_loss = AsyncMock()
    bot.db.record_trade_exit = AsyncMock()

    # Open trade: LONG BTC at 70000, initial SL 69000 (risk = 1000)
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 55,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 70000.0,
        "qty": 0.1,
        "stop_loss": 69000.0,
        "take_profit": 75000.0,
        "entry_time": "2026-09-09 10:00:00"
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": 0.1, "side": "LONG", "entry_price": 70000.0}
    ])

    # Price peaks at 72000 (gain = 2000, R = 2.0 >= 1.5) with ATR = 400
    # Trailing stop should be set to 72000 - (1.0 * 400) = 71600
    await bot._check_active_positions(current_price=72000.0, symbol="BTCUSDT", atr=400.0)
    assert bot.active_trade_peaks[55]["trailing_active"] is True
    assert bot.active_trade_peaks[55]["trailing_stop"] == 71600.0

    # Price pulls back to 71500 (breaches trailing stop 71600) -> Position closes!
    # Update mock to return the ratcheted SL in the trade
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 55,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 70000.0,
        "qty": 0.1,
        "stop_loss": 71600.0,
        "take_profit": 75000.0,
        "entry_time": "2026-09-09 10:00:00"
    }])

    await bot._check_active_positions(current_price=71500.0, symbol="BTCUSDT", atr=400.0)
    bot.db.record_trade_exit.assert_awaited_once()
    exit_args = bot.db.record_trade_exit.await_args[1]
    assert exit_args["trade_id"] == 55
    assert exit_args["exit_price"] == 71600.0
    # Profit must be locked in: (71600 - 70000) * 0.1 = +160.0
    assert exit_args["realized_pnl"] == 160.0
    await bot.stop()


@pytest.mark.asyncio
async def test_reconcile_fills_multi_part_and_window_filtering():
    """Verifies that trade settlement only reads fills from the trade window and sums multi-fill PnLs."""
    cfg = Config()
    cfg.BINANCE_API_KEY = "test_key"

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.db.record_trade_exit = AsyncMock()

    entry_t_ms = 1788945820000
    trade_record = {
        "id": 88,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 79400.0,
        "qty": 0.1,
        "stop_loss": 79000.0,
        "take_profit": 80000.0,
        "entry_time": "2026-09-09 09:23:40"
    }
    bot.db.get_open_trades = AsyncMock(return_value=[trade_record])
    # Position closed on exchange
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()

    # Mock userTrades: includes an old fill from days ago (14.34) and TWO new fills for this trade (+30 and +35)
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[
        # Ancient trade that should be excluded by time window and side
        {"id": 1, "side": "BUY", "price": "79411.5", "qty": "0.1", "realizedPnl": "14.34", "time": entry_t_ms - 100000},
        # Fill 1 of the exit order (SELL)
        {"id": 2, "side": "SELL", "price": "80000.0", "qty": "0.05", "realizedPnl": "30.0", "time": entry_t_ms + 50000},
        # Fill 2 of the exit order (SELL)
        {"id": 3, "side": "SELL", "price": "80000.0", "qty": "0.05", "realizedPnl": "35.0", "time": entry_t_ms + 50000}
    ])

    await bot._check_active_positions(current_price=80000.0, symbol="BTCUSDT", atr=500.0)

    bot.db.record_trade_exit.assert_awaited_once()
    exit_args = bot.db.record_trade_exit.await_args[1]
    assert exit_args["trade_id"] == 88
    # Realized PnL must be sum of Fill 1 + Fill 2 = 65.0, NOT the ancient 14.34!
    assert exit_args["realized_pnl"] == 65.0
    await bot.stop()


@pytest.mark.asyncio
async def test_startup_ghost_trade_reconciliation_executes_cleanly():
    """Verifies that startup reconciliation resolves ghost trades without NameError and emits trade_closed."""
    cfg = Config()
    cfg.BINANCE_API_KEY = "test_key"
    cfg.LEVERAGE = 5

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.db.record_trade_exit = AsyncMock()
    bot.event_bus.emit = AsyncMock()

    # SQLite reports an open trade for BTCUSDT
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 105,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 60000.0,
        "qty": 0.05,
        "stop_loss": 59000.0,
        "take_profit": 62000.0,
        "leverage": 7
    }])
    # Binance reports NO open positions (ghost trade!)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    # Fills return exit data
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[
        {"id": 1, "side": "SELL", "price": "61000.0", "qty": "0.05", "realizedPnl": "50.0"}
    ])
    bot.binance_client.cancel_all_open_orders = AsyncMock(return_value={"code": 200, "msg": "success"})
    bot.binance_client.cancel_all_algo_orders = AsyncMock(return_value={"code": 200, "msg": "success"})

    await bot._reconcile_existing_positions_on_startup()

    bot.db.record_trade_exit.assert_awaited_once_with(
        trade_id=105,
        exit_price=61000.0,
        realized_pnl=50.0,
        commission=0.0
    )
    bot.binance_client.cancel_all_open_orders.assert_awaited_once_with("BTCUSDT")
    bot.binance_client.cancel_all_algo_orders.assert_awaited_once_with("BTCUSDT")
    bot.event_bus.emit.assert_awaited_once()
    event_type, payload = bot.event_bus.emit.await_args[0]
    assert event_type == "trade_closed"
    assert payload["trade_id"] == 105
    assert payload["side"] == "LONG"
    assert payload["entry_price"] == 60000.0
    assert payload["qty"] == 0.05
    assert payload["leverage"] == 7
    assert payload["reason"] == "STARTUP GHOST TRADE RECONCILIATION"
    await bot.stop()


def test_binance_client_precision_formatting():
    """Verifies round_price and round_quantity respect Binance Futures USD-M tick/step sizes."""
    client = BinanceFuturesClient()
    # BTCUSDT: price 1 decimal, qty 3 decimals
    assert client.round_price("BTCUSDT", 67890.1234) == 67890.1
    assert client.round_quantity("BTCUSDT", 0.12345) == 0.123
    assert client.round_quantity("BTCUSDT", 0.0001) == 0.001  # min clamped

    # ETHUSDT: price 2 decimals, qty 3 decimals
    assert client.round_price("ETHUSDT", 3456.789) == 3456.79
    assert client.round_quantity("ETHUSDT", 0.54321) == 0.543

    # SOLUSDT: price 2 decimals, qty 1 decimal (TR-025 decoupled)
    assert client.round_price("SOLUSDT", 145.678) == 145.68
    assert client.round_quantity("SOLUSDT", 1.234) == 1.2

    # BNBUSDT: price 2 decimals, qty 2 decimals
    assert client.round_price("BNBUSDT", 580.456) == 580.46
    assert client.round_quantity("BNBUSDT", 1.234) == 1.23

    # XRPUSDT: price 4 decimals, qty 2 decimals
    assert client.round_price("XRPUSDT", 0.54321) == 0.5432


@pytest.mark.asyncio
async def test_order_cleanup_isolation_on_close_failure():
    """Verifies that if close_position_market throws ReduceOnly exception, cancel orders still run."""
    cfg = Config()
    cfg.BINANCE_API_KEY = "test_key"
    bot = TradingBot(config=cfg)
    bot.running = True

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 99,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 60000.0,
        "qty": 0.1,
        "stop_loss": 59000.0,
        "take_profit": 62000.0
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": 0.1, "side": "LONG", "entry_price": 60000.0}
    ])
    # Mock close_position_market failing with -2022
    bot.binance_client.close_position_market = AsyncMock(side_effect=Exception("BinanceAPIException: code=-2022 ReduceOnly rejected"))
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()
    bot.db.record_trade_exit = AsyncMock()

    # Price hits stop loss (58500 <= 59000)
    await bot._check_active_positions(current_price=58500.0, symbol="BTCUSDT", atr=500.0)

    # Even though close_position_market failed, cancellations must still execute!
    bot.binance_client.cancel_all_open_orders.assert_awaited_once_with("BTCUSDT")
    bot.binance_client.cancel_all_algo_orders.assert_awaited_once_with("BTCUSDT")
    await bot.stop()


@pytest.mark.asyncio
async def test_candle_close_gate_respects_is_closed_flag():
    """Verifies that on_kline_update skips unclosed candles and convenes Swarm Council on closed candles."""
    cfg = Config()
    cfg.EVAL_ON_CANDLE_CLOSE_ONLY = True
    bot = TradingBot(config=cfg)
    bot.running = True
    bot.db.get_open_trades = AsyncMock(return_value=[])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.risk_service.update_equity_metrics = AsyncMock(return_value={"killswitch_active": False, "daily_drawdown_pct": 0.0, "total_equity": 1000.0})
    bot.council_coordinator.evaluate_market_setup = AsyncMock(return_value={"decision": "REJECTED", "recommended_qty": 0.0})

    base_kline = {
        "symbol": "BTCUSDT",
        "price": 60000.0,
        "candle_open_time": 1700000000000,
        "candle_close_time": 1700000899999,
        "is_closed": False,
        "ema_200": 58000.0,
        "rsi": 50.0,
        "atr": 500.0,
        "volume": 100.0,
        "vol_sma": 100.0,
        "price_24h_change_pct": 1.0,
        "funding_rate": 0.0001,
        "best_bid": 59990.0,
        "best_ask": 60010.0,
        "order_book_imbalance": 0.0
    }

    # 1. Unclosed candle (is_closed=False) -> Gate must BLOCK evaluation!
    await bot._on_kline_update(base_kline)
    bot.council_coordinator.evaluate_market_setup.assert_not_awaited()
    assert bot.last_evaluated_candle_time is None

    # 2. Confirmed closed candle (is_closed=True) -> Gate must ALLOW evaluation!
    closed_kline = dict(base_kline)
    closed_kline["is_closed"] = True
    await bot._on_kline_update(closed_kline)
    bot.council_coordinator.evaluate_market_setup.assert_awaited_once()
    assert bot.last_evaluated_candle_time == 1700000000000

    # 3. Duplicate closed kline on same candle_open_time -> Gate must BLOCK duplicate!
    await bot._on_kline_update(closed_kline)
    assert bot.council_coordinator.evaluate_market_setup.await_count == 1
    await bot.stop()


@pytest.mark.asyncio
async def test_reconciliation_ignores_past_trade_fills():
    """
    TR-016 / Hotfix Verification:
    Ensures that auto-close reconciliation filters out historical trade fills that occurred
    before the trade's entry_time, preventing past profits/losses from polluting current trade settlement.
    """
    bot = TradingBot()
    bot.running = True
    
    # Simulate an open trade entered at 2026-09-22 02:00:00 UTC
    dt = datetime(2026, 9, 22, 2, 0, 0, tzinfo=timezone.utc)
    entry_iso = "2026-09-22 02:00:00"
    entry_ms = int(dt.timestamp() * 1000)
    simulated_open_trade = {
        "id": 99,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 2768.42,
        "qty": 2.014,
        "entry_time": entry_iso,
        "created_at": entry_iso,
        "leverage": 8
    }

    bot.db.get_open_trades = AsyncMock(side_effect=[
        [], # for symbol 'BTCUSDT' (no active trades for current symbol)
        [simulated_open_trade] # for all_open trades in multi-pair scan
    ])
    bot.db.record_trade_exit = AsyncMock()

    # Binance positions report no open position for ETHUSDT (it closed externally)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])

    # Mock user trades containing an OLD trade from 3 days prior (+33.39) and the REAL exit fill (-57.22)
    old_fill_time = entry_ms - (3 * 86400 * 1000)
    actual_fill_time = entry_ms + 720000 # 12 mins after entry
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[
        {
            "id": 1,
            "side": "SELL",
            "price": "2645.24",
            "qty": "2.003",
            "realizedPnl": "33.39",
            "time": old_fill_time # MUST BE IGNORED!
        },
        {
            "id": 2,
            "side": "SELL",
            "price": "2740.81",
            "qty": "2.014",
            "realizedPnl": "-57.22",
            "time": actual_fill_time # MUST BE USED!
        }
    ])

    # Run multi-pair position check
    await bot._check_active_positions(current_price=60000.0, symbol="BTCUSDT")

    # Verify that record_trade_exit was called with ONLY the actual fill's PnL and exit price
    bot.db.record_trade_exit.assert_awaited_once_with(
        trade_id=99,
        exit_price=2740.81,
        realized_pnl=-57.22,
        commission=0.0
    )
    await bot.stop()

