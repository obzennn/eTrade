import pytest
from unittest.mock import AsyncMock, MagicMock
from src.backend.routes.api_routes import get_positions
from src.backend.core.bot import TradingBot


@pytest.mark.asyncio
async def test_get_positions_sqlite_fallback_on_binance_empty():
    """Verifies that get_positions falls back to SQLite open trades when Binance reports empty list (TR-019)."""
    bot = MagicMock(spec=TradingBot)
    bot.config = MagicMock()
    bot.config.LEVERAGE = 5

    bot.db = MagicMock()
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 30,
        "symbol": "SOLUSDT",
        "side": "LONG",
        "qty": 47.18,
        "entry_price": 117.13,
        "stop_loss": 118.47,
        "take_profit": 120.64,
        "leverage": 8
    }])

    bot.binance_client = MagicMock()
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.binance_client.get_ticker_price = AsyncMock(return_value=119.0)

    res = await get_positions(bot)
    assert len(res) == 1
    pos = res[0]
    assert pos["symbol"] == "SOLUSDT"
    assert pos["side"] == "LONG"
    assert pos["size"] == 47.18
    assert pos["entry_price"] == 117.13
    assert pos["mark_price"] == 119.0
    assert pos["unrealized_pnl"] == round((119.0 - 117.13) * 47.18, 2)
    assert pos["stop_loss"] == 118.47
    assert pos["take_profit"] == 120.64


@pytest.mark.asyncio
async def test_get_positions_sqlite_fallback_on_binance_none():
    """Verifies that get_positions falls back to SQLite open trades when Binance reports None (rate limit / network fail)."""
    bot = MagicMock(spec=TradingBot)
    bot.config = MagicMock()
    bot.config.LEVERAGE = 5

    bot.db = MagicMock()
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 30,
        "symbol": "SOLUSDT",
        "side": "LONG",
        "qty": 47.18,
        "entry_price": 117.13,
        "stop_loss": 118.47,
        "take_profit": 120.64,
        "leverage": 8
    }])

    bot.binance_client = MagicMock()
    bot.binance_client.get_open_positions = AsyncMock(return_value=None)
    bot.binance_client.get_ticker_price = AsyncMock(return_value=119.0)

    res = await get_positions(bot)
    assert len(res) == 1
    pos = res[0]
    assert pos["symbol"] == "SOLUSDT"
    assert pos["unrealized_pnl"] > 0


@pytest.mark.asyncio
async def test_get_positions_merges_binance_and_sqlite():
    """Verifies that exchange positions are enriched with SQLite SL/TP and missing symbols are merged (TR-019)."""
    bot = MagicMock(spec=TradingBot)
    bot.config = MagicMock()
    bot.config.LEVERAGE = 5

    bot.db = MagicMock()
    bot.db.get_open_trades = AsyncMock(return_value=[
        {
            "id": 30,
            "symbol": "SOLUSDT",
            "side": "LONG",
            "qty": 47.18,
            "entry_price": 117.13,
            "stop_loss": 118.47,
            "take_profit": 120.64,
            "leverage": 8
        },
        {
            "id": 31,
            "symbol": "BTCUSDT",
            "side": "SHORT",
            "qty": 0.05,
            "entry_price": 95000.0,
            "stop_loss": 96000.0,
            "take_profit": 92000.0,
            "leverage": 5
        }
    ])

    bot.binance_client = MagicMock()
    # Binance reports SOLUSDT, but hasn't reported BTCUSDT yet
    bot.binance_client.get_open_positions = AsyncMock(return_value=[{
        "symbol": "SOLUSDT",
        "side": "LONG",
        "size": 47.18,
        "entry_price": 117.13,
        "mark_price": 118.96,
        "unrealized_pnl": 86.58,
        "leverage": 8
    }])
    bot.binance_client.get_ticker_price = AsyncMock(return_value=94800.0)

    res = await get_positions(bot)
    assert len(res) == 2
    symbols = {p["symbol"] for p in res}
    assert symbols == {"SOLUSDT", "BTCUSDT"}

    sol = next(p for p in res if p["symbol"] == "SOLUSDT")
    assert sol["stop_loss"] == 118.47
    assert sol["take_profit"] == 120.64

    btc = next(p for p in res if p["symbol"] == "BTCUSDT")
    assert btc["side"] == "SHORT"
    assert btc["stop_loss"] == 96000.0
