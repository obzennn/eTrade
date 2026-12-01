import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock

from src.backend.core.bot import TradingBot
from src.backend.config.settings import Config


@pytest.fixture
async def bot_instance():
    cfg = Config()
    cfg.DB_PATH = ":memory:"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.BINANCE_API_KEY = ""
    cfg.STAGNATION_EXIT_ENABLED = True
    cfg.MAX_HOLDING_HOURS = 6.0
    cfg.MAX_ABSOLUTE_HOLDING_HOURS = 12.0
    cfg.STAGNATION_MIN_PROFIT_R = 0.1
    bot = TradingBot(config=cfg)
    bot.running = True
    # Explicitly clear binance_client api_key for test isolation
    bot.binance_client.api_key = ""
    bot.binance_client.close_position_market = AsyncMock()
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[])
    bot.db.update_trade_stop_loss = AsyncMock()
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
async def test_stagnation_profit_exit_after_max_holding_hours(bot_instance):
    """Verifies that a trade open >= 6.0h floating in profit is closed via Stagnation Profit Exit."""
    now_utc = datetime.now(timezone.utc)
    entry_time_7h_ago = (now_utc - timedelta(hours=7.5)).strftime("%Y-%m-%d %H:%M:%S")

    bot_instance.db.get_open_trades = AsyncMock(return_value=[{
        "id": 22,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 2628.56,
        "qty": 2.0,
        "stop_loss": 2602.27,
        "take_profit": 2681.14,
        "entry_time": entry_time_7h_ago,
        "created_at": entry_time_7h_ago
    }])
    bot_instance.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "ETHUSDT", "size": 2.0, "side": "LONG", "entry_price": 2628.56}
    ])
    bot_instance.db.record_trade_exit = AsyncMock()

    # Price at 2644.0 (floating gain = +$15.44/ETH, R = 0.58, hours = 7.5 >= 6.0)
    await bot_instance._check_active_positions(2644.0, "ETHUSDT", atr=20.0)

    # Assert trade exit was recorded
    bot_instance.db.record_trade_exit.assert_awaited_once()
    call_args = bot_instance.db.record_trade_exit.call_args[1]
    assert call_args["trade_id"] == 22
    assert call_args["exit_price"] == 2644.0
    assert call_args["realized_pnl"] > 0.0


@pytest.mark.asyncio
async def test_stagnation_no_exit_if_duration_short(bot_instance):
    """Verifies that a trade open only 2.0h in profit is NOT closed prematurely."""
    now_utc = datetime.now(timezone.utc)
    entry_time_2h_ago = (now_utc - timedelta(hours=2.0)).strftime("%Y-%m-%d %H:%M:%S")

    bot_instance.db.get_open_trades = AsyncMock(return_value=[{
        "id": 23,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 2628.56,
        "qty": 2.0,
        "stop_loss": 2602.27,
        "take_profit": 2681.14,
        "entry_time": entry_time_2h_ago,
        "created_at": entry_time_2h_ago
    }])
    bot_instance.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "ETHUSDT", "size": 2.0, "side": "LONG", "entry_price": 2628.56}
    ])
    bot_instance.db.record_trade_exit = AsyncMock()

    # Price at 2644.0 (in profit, but only 2h elapsed)
    await bot_instance._check_active_positions(2644.0, "ETHUSDT", atr=20.0)

    # Should NOT close
    bot_instance.db.record_trade_exit.assert_not_awaited()


@pytest.mark.asyncio
async def test_stagnation_hard_timeout_after_max_absolute_hours(bot_instance):
    """Verifies that a trade lingering for >= 12.0h is closed regardless of PnL."""
    now_utc = datetime.now(timezone.utc)
    entry_time_14h_ago = (now_utc - timedelta(hours=14.0)).strftime("%Y-%m-%d %H:%M:%S")

    bot_instance.db.get_open_trades = AsyncMock(return_value=[{
        "id": 24,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 2628.56,
        "qty": 2.0,
        "stop_loss": 2600.0,
        "take_profit": 2680.0,
        "entry_time": entry_time_14h_ago,
        "created_at": entry_time_14h_ago
    }])
    bot_instance.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "ETHUSDT", "size": 2.0, "side": "LONG", "entry_price": 2628.56}
    ])
    bot_instance.db.record_trade_exit = AsyncMock()

    # Price at 2620.0 (slightly underwater, but above SL of 2600.0)
    await bot_instance._check_active_positions(2620.0, "ETHUSDT", atr=20.0)

    # Must be closed via hard timeout
    bot_instance.db.record_trade_exit.assert_awaited_once()
    call_args = bot_instance.db.record_trade_exit.call_args[1]
    assert call_args["trade_id"] == 24
    assert call_args["exit_price"] == 2620.0


@pytest.mark.asyncio
async def test_stagnation_disabled_via_config(bot_instance):
    """Verifies that setting STAGNATION_EXIT_ENABLED=False disables the time-based exit."""
    bot_instance.config.STAGNATION_EXIT_ENABLED = False
    now_utc = datetime.now(timezone.utc)
    entry_time_16h_ago = (now_utc - timedelta(hours=16.0)).strftime("%Y-%m-%d %H:%M:%S")

    bot_instance.db.get_open_trades = AsyncMock(return_value=[{
        "id": 25,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 2628.56,
        "qty": 2.0,
        "stop_loss": 2600.0,
        "take_profit": 2680.0,
        "entry_time": entry_time_16h_ago,
        "created_at": entry_time_16h_ago
    }])
    bot_instance.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "ETHUSDT", "size": 2.0, "side": "LONG", "entry_price": 2628.56}
    ])
    bot_instance.db.record_trade_exit = AsyncMock()

    # Price at 2644.0 (in profit, but stagnation exit disabled)
    await bot_instance._check_active_positions(2644.0, "ETHUSDT", atr=20.0)

    # Should NOT close
    bot_instance.db.record_trade_exit.assert_not_awaited()


def test_parse_iso_timestamp_variations(bot_instance):
    """Verify robust parsing of various ISO string representations and datetime objects."""
    # 1. String with 'Z'
    t1 = bot_instance._parse_iso_timestamp("2026-09-19T14:30:00Z")
    assert t1 is not None
    assert t1.tzinfo == timezone.utc
    assert t1.year == 2026 and t1.hour == 14

    # 2. String with lowercase 'z'
    t2 = bot_instance._parse_iso_timestamp("2026-09-19T14:30:00z")
    assert t2 is not None
    assert t2.tzinfo == timezone.utc

    # 3. String with space instead of T
    t3 = bot_instance._parse_iso_timestamp("2026-09-19 14:30:00")
    assert t3 is not None
    assert t3.tzinfo == timezone.utc

    # 4. String with whitespace padding
    t4 = bot_instance._parse_iso_timestamp("   2026-09-19 14:30:00   ")
    assert t4 is not None
    assert t4.tzinfo == timezone.utc

    # 5. Native naive datetime object
    dt_naive = datetime(2026, 9, 19, 14, 30, 0)
    t5 = bot_instance._parse_iso_timestamp(dt_naive)
    assert t5 is not None
    assert t5.tzinfo == timezone.utc

    # 6. Non-UTC aware datetime object converts to UTC
    from datetime import timezone as dt_tz, timedelta as dt_td
    tz_plus7 = dt_tz(dt_td(hours=7))
    dt_aware = datetime(2026, 9, 19, 21, 30, 0, tzinfo=tz_plus7)
    t6 = bot_instance._parse_iso_timestamp(dt_aware)
    assert t6 is not None
    assert t6.tzinfo == timezone.utc
    assert t6.hour == 14  # 21:30+07:00 == 14:30 UTC

    # 7. None and invalid strings
    assert bot_instance._parse_iso_timestamp(None) is None
    assert bot_instance._parse_iso_timestamp("") is None
    assert bot_instance._parse_iso_timestamp("not-a-timestamp") is None

