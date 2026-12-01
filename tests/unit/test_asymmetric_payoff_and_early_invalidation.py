import pytest
import time
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock

from src.backend.core.bot import TradingBot
from src.backend.config.settings import Config


@pytest.fixture
async def bot_instance():
    cfg = Config()
    cfg.DB_PATH = ":memory:"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""
    cfg.TRAILING_STOP_ENABLED = True
    cfg.BREAKEVEN_R_MULT = 0.5
    cfg.STAGNATION_EXIT_ENABLED = True
    cfg.MAX_HOLDING_HOURS = 6.0
    cfg.MAX_HOLDING_HOURS_ETH = 3.0
    cfg.MAX_ABSOLUTE_HOLDING_HOURS = 16.0
    cfg.STAGNATION_MIN_PROFIT_R = 0.75
    cfg.ADVERSE_STAGNATION_HOURS = 4.0
    cfg.ADVERSE_STAGNATION_MAX_LOSS_R = -0.40

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = ""
    bot.binance_client.close_position_market = AsyncMock()
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()
    bot.binance_client.create_algo_order = AsyncMock()
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[])
    bot.db.record_trade_exit = AsyncMock()
    bot.db.update_trade_stop_loss = AsyncMock()
    bot.event_bus.emit = AsyncMock()
    bot._on_trade_closed = AsyncMock()

    yield bot
    try:
        await bot.binance_client.close()
    except Exception:
        pass
    try:
        await bot.llm_client.close()
    except Exception:
        pass


@pytest.mark.asyncio
async def test_tr033_1_breakeven_ratchet_at_0_5r_long(bot_instance):
    """TR-033.1: Verifies that a LONG trade reaching >= 0.5R ratchets SL to Breakeven (entry + fee)."""
    bot = bot_instance
    trade_id = 101
    entry_price = 80000.0
    stop_loss = 78800.0  # sl_dist = 1200.0 (1.5% SL floor)
    take_profit = 82400.0
    qty = 0.029

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "LONG", "entry_price": entry_price}
    ])

    # 1. Price at 80400 (gain = +400, r_mult = 400 / 1200 = 0.33 < 0.5) -> NOT yet Breakeven
    await bot._check_active_positions(current_price=80400.0, symbol="BTCUSDT", atr=500.0)
    assert bot.active_trade_peaks[trade_id]["breakeven_set"] is False
    bot.db.update_trade_stop_loss.assert_not_awaited()

    # 2. Price rises to 80600 (gain = +600, r_mult = 600 / 1200 = 0.50 >= 0.5) -> Triggers Breakeven!
    await bot._check_active_positions(current_price=80600.0, symbol="BTCUSDT", atr=500.0)
    assert bot.active_trade_peaks[trade_id]["breakeven_set"] is True
    bot.db.update_trade_stop_loss.assert_awaited_once()
    call_args, call_kwargs = bot.db.update_trade_stop_loss.await_args
    assert call_args[0] == trade_id
    assert call_kwargs["stop_loss"] >= entry_price  # Stop loss must be at or above entry


@pytest.mark.asyncio
async def test_tr033_1_breakeven_ratchet_at_0_5r_short(bot_instance):
    """TR-033.1: Verifies that a SHORT trade reaching >= 0.5R ratchets SL to Breakeven (entry - fee)."""
    bot = bot_instance
    trade_id = 102
    entry_price = 80000.0
    stop_loss = 81200.0  # sl_dist = 1200.0
    take_profit = 77600.0
    qty = 0.029

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "SHORT",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "SHORT", "entry_price": entry_price}
    ])

    # Price drops to 79400 (gain = +600, r_mult = 600 / 1200 = 0.50 >= 0.5) -> Triggers Breakeven!
    await bot._check_active_positions(current_price=79400.0, symbol="BTCUSDT", atr=500.0)
    assert bot.active_trade_peaks[trade_id]["breakeven_set"] is True
    bot.db.update_trade_stop_loss.assert_awaited_once()
    call_args, call_kwargs = bot.db.update_trade_stop_loss.await_args
    assert call_args[0] == trade_id
    assert call_kwargs["stop_loss"] <= entry_price  # Stop loss at or below entry for SHORT


@pytest.mark.asyncio
async def test_tr033_2_stagnation_runway_no_early_choke_at_6h(bot_instance):
    """TR-033.2: Verifies that a trade open for 6.5h with modest profit (+0.38R) is NOT choked prematurely."""
    bot = bot_instance
    trade_id = 103
    entry_price = 80000.0
    stop_loss = 78800.0  # sl_dist = 1200.0
    take_profit = 82400.0
    qty = 0.029

    now_utc = datetime.now(timezone.utc)
    entry_6_5h_ago = (now_utc - timedelta(hours=6.5)).strftime("%Y-%m-%d %H:%M:%S")

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": entry_6_5h_ago,
        "created_at": entry_6_5h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "LONG", "entry_price": entry_price}
    ])

    # Price at 80456 (gain = +456, r_mult = 456 / 1200 = 0.38R < 0.75R)
    # Under TR-033.2, 0.38R must NOT be dumped for crumbs at hour 6!
    await bot._check_active_positions(current_price=80456.0, symbol="BTCUSDT", atr=500.0)
    bot.db.record_trade_exit.assert_not_awaited()


@pytest.mark.asyncio
async def test_tr033_2_stagnation_harvest_when_above_0_75r(bot_instance):
    """TR-033.2: Verifies that a trade open for 6.5h with substantial profit (>= 0.75R) is harvested."""
    bot = bot_instance
    trade_id = 104
    entry_price = 80000.0
    stop_loss = 78800.0  # sl_dist = 1200.0
    take_profit = 82400.0
    qty = 0.029

    now_utc = datetime.now(timezone.utc)
    entry_6_5h_ago = (now_utc - timedelta(hours=6.5)).strftime("%Y-%m-%d %H:%M:%S")

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": entry_6_5h_ago,
        "created_at": entry_6_5h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "LONG", "entry_price": entry_price}
    ])

    # Price at 80960 (gain = +960, r_mult = 960 / 1200 = 0.80R >= 0.75R) -> Substantial gain, harvests profit!
    await bot._check_active_positions(current_price=80960.0, symbol="BTCUSDT", atr=500.0)
    bot.db.record_trade_exit.assert_awaited_once()
    exit_kwargs = bot.db.record_trade_exit.await_args[1]
    assert exit_kwargs["trade_id"] == trade_id
    assert exit_kwargs["exit_price"] == 80960.0
    event_call = bot.event_bus.emit.await_args
    assert event_call[0][0] == "trade_closed"
    assert "STAGNATION PROFIT EXIT" in event_call[0][1]["reason"]


@pytest.mark.asyncio
async def test_tr033_3_adverse_exit_triggers_at_4h_when_below_minus_0_40r(bot_instance):
    """TR-033.3: Verifies that an underwater trade held >= 4.0h with <= -0.40R is cut early."""
    bot = bot_instance
    trade_id = 105
    entry_price = 80000.0
    stop_loss = 78800.0  # sl_dist = 1200.0
    take_profit = 82400.0
    qty = 0.029

    now_utc = datetime.now(timezone.utc)
    entry_4_5h_ago = (now_utc - timedelta(hours=4.5)).strftime("%Y-%m-%d %H:%M:%S")

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": entry_4_5h_ago,
        "created_at": entry_4_5h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "LONG", "entry_price": entry_price}
    ])

    # Price at 79460 (loss = -540, r_mult = -540 / 1200 = -0.45R <= -0.40R, held 4.5h >= 4.0h)
    # Triggers early adverse invalidation to prevent full $35 stop-loss hit!
    await bot._check_active_positions(current_price=79460.0, symbol="BTCUSDT", atr=500.0)
    bot.db.record_trade_exit.assert_awaited_once()
    exit_kwargs = bot.db.record_trade_exit.await_args[1]
    assert exit_kwargs["trade_id"] == trade_id
    assert exit_kwargs["exit_price"] == 79460.0
    event_call = bot.event_bus.emit.await_args
    assert event_call[0][0] == "trade_closed"
    assert "ADVERSE STAGNATION EXIT" in event_call[0][1]["reason"]


@pytest.mark.asyncio
async def test_tr033_3_adverse_exit_does_not_trigger_before_4h_or_mild_drawdown(bot_instance):
    """TR-033.3: Verifies that adverse exit does NOT trigger before 4h or during mild pullbacks."""
    bot = bot_instance
    trade_id = 106
    entry_price = 80000.0
    stop_loss = 78800.0  # sl_dist = 1200.0
    take_profit = 82400.0
    qty = 0.029

    now_utc = datetime.now(timezone.utc)
    entry_2h_ago = (now_utc - timedelta(hours=2.0)).strftime("%Y-%m-%d %H:%M:%S")

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": entry_2h_ago,
        "created_at": entry_2h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "LONG", "entry_price": entry_price}
    ])

    # Case A: Price is at -0.45R, but only 2.0h elapsed (< 4.0h). Must NOT cut normal entry pullback.
    await bot._check_active_positions(current_price=79460.0, symbol="BTCUSDT", atr=500.0)
    bot.db.record_trade_exit.assert_not_awaited()

    # Case B: 5.0h elapsed (>= 4.0h), but price is only at -0.20R (above -0.40R threshold). Must NOT cut.
    entry_5h_ago = (now_utc - timedelta(hours=5.0)).strftime("%Y-%m-%d %H:%M:%S")
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_time": entry_5h_ago,
        "created_at": entry_5h_ago
    }])
    # Price at 79760 (loss = -240, r_mult = -240 / 1200 = -0.20R > -0.40R)
    await bot._check_active_positions(current_price=79760.0, symbol="BTCUSDT", atr=500.0)
    bot.db.record_trade_exit.assert_not_awaited()


@pytest.mark.asyncio
async def test_tr033_4_atomic_ban_safe_exit_deferral(bot_instance):
    """TR-033.4: Verifies that an Adverse Exit is deferred cleanly if the client is banned on Binance."""
    bot = bot_instance
    trade_id = 107
    entry_price = 80000.0
    stop_loss = 78800.0
    qty = 0.029

    now_utc = datetime.now(timezone.utc)
    entry_4_5h_ago = (now_utc - timedelta(hours=4.5)).strftime("%Y-%m-%d %H:%M:%S")

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": trade_id,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": entry_price,
        "qty": qty,
        "stop_loss": stop_loss,
        "take_profit": 82400.0,
        "entry_time": entry_4_5h_ago,
        "created_at": entry_4_5h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": qty, "side": "LONG", "entry_price": entry_price}
    ])
    bot.binance_client.api_key = "live_key"
    bot.binance_client.is_banned = MagicMock(return_value=True)  # Client is banned!

    # Underwater trade at -0.45R after 4.5h triggers adverse exit condition
    await bot._check_active_positions(current_price=79460.0, symbol="BTCUSDT", atr=500.0)

    # Must defer: neither market close nor db record exit is called!
    bot.binance_client.close_position_market.assert_not_awaited()
    bot.db.record_trade_exit.assert_not_awaited()
    assert trade_id in bot.active_trade_peaks
