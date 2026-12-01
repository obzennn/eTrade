import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch, MagicMock

from src.backend.config.settings import Config
from src.backend.services.market_screener import MarketScreener
from src.backend.services.discord_notifier import DiscordNotifier
from src.backend.core.bot import TradingBot


def test_watchlist_configuration_excludes_bnb_by_default():
    """BR-014: Verifies WATCHLIST excludes BNBUSDT and defaults to BTC, ETH, SOL."""
    cfg = Config()
    assert "BNBUSDT" not in cfg.WATCHLIST
    assert "BTCUSDT" in cfg.WATCHLIST
    assert "ETHUSDT" in cfg.WATCHLIST
    assert "SOLUSDT" in cfg.WATCHLIST


def test_symbol_specific_holding_hours():
    """BR-019: Verifies that ETHUSDT has 3.0h timeout while standard symbols have 6.0h."""
    cfg = Config()
    assert cfg.get_max_holding_hours("ETHUSDT") == 3.0
    assert cfg.get_max_holding_hours("ethusdt") == 3.0
    assert cfg.get_max_holding_hours("BTCUSDT") == 6.0
    assert cfg.get_max_holding_hours("SOLUSDT") == 6.0


def test_market_screener_default_watchlist():
    """Verifies MarketScreener uses the refined 3-asset watchlist without BNB."""
    mock_client = MagicMock()
    screener = MarketScreener(binance_client=mock_client)
    assert screener.watchlist == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


@pytest.mark.asyncio
async def test_discord_notifier_market_session_field():
    """TR-018: Verifies Discord Hourly Digest displays 'Market Session (Sesi Pasar)'."""
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/mock", enabled=True)
    captured_payload = {}

    async def mock_send(payload):
        nonlocal captured_payload
        captured_payload = payload
        return True

    notifier._send_webhook = mock_send

    status = {
        "balance": 3660.0,
        "daily_pnl": 15.5,
        "daily_drawdown_pct": 0.01,
        "active_symbol": "BTCUSDT",
        "session": {"active_session": "LONDON / NY OVERLAP"},
        "open_positions_count": 0,
        "uptime_seconds": 7200
    }
    result = await notifier.send_heartbeat_alert(status)
    assert result is True
    assert "embeds" in captured_payload
    fields = captured_payload["embeds"][0]["fields"]
    field_names = [f["name"] for f in fields]
    assert "Market Session (Sesi Pasar)" in field_names
    assert "Active Session" not in field_names


@pytest.mark.asyncio
async def test_eth_stagnation_exit_at_3h_vs_btc_holding():
    """BR-019: Verifies ETH exits on soft stagnation at 3.5h, while BTC remains open."""
    cfg = Config()
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.BINANCE_API_KEY = ""
    cfg.STAGNATION_EXIT_ENABLED = True
    cfg.MAX_HOLDING_HOURS = 6.0
    cfg.MAX_HOLDING_HOURS_ETH = 3.0
    cfg.STAGNATION_MIN_PROFIT_R = 0.1

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = ""
    bot.binance_client.close_position_market = AsyncMock()
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[])

    now_utc = datetime.now(timezone.utc)
    entry_3_5h_ago = (now_utc - timedelta(hours=3.5)).strftime("%Y-%m-%d %H:%M:%S")

    # 1. Test ETHUSDT held 3.5h (> 3.0h) in profit -> MUST CLOSE
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 101,
        "symbol": "ETHUSDT",
        "side": "LONG",
        "entry_price": 2600.0,
        "qty": 2.0,
        "stop_loss": 2550.0,
        "take_profit": 2700.0,
        "entry_time": entry_3_5h_ago,
        "created_at": entry_3_5h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "ETHUSDT", "size": 2.0, "side": "LONG", "entry_price": 2600.0}
    ])
    bot.db.record_trade_exit = AsyncMock()

    # Current price 2615.0 (+15 points profit, > 0.1R)
    await bot._check_active_positions(
        current_price=2615.0,
        symbol="ETHUSDT",
        atr=20.0
    )
    assert bot.db.record_trade_exit.called
    assert bot.db.record_trade_exit.call_args[1]["trade_id"] == 101

    # 2. Test BTCUSDT held 3.5h (< 6.0h) in profit -> MUST REMAIN OPEN
    bot.db.record_trade_exit.reset_mock()
    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 102,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 60000.0,
        "qty": 0.1,
        "stop_loss": 59000.0,
        "take_profit": 62000.0,
        "entry_time": entry_3_5h_ago,
        "created_at": entry_3_5h_ago
    }])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": 0.1, "side": "LONG", "entry_price": 60000.0}
    ])

    await bot._check_active_positions(
        current_price=60300.0,
        symbol="BTCUSDT",
        atr=400.0
    )
    assert not bot.db.record_trade_exit.called

    await bot.binance_client.close()
    await bot.llm_client.close()


@pytest.mark.asyncio
async def test_commission_aggregation_in_trade_exit():
    """DR-003: Verifies that commission is extracted from userTrades and persisted."""
    cfg = Config()
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.BINANCE_API_KEY = "dummy_key"
    cfg.STAGNATION_EXIT_ENABLED = False

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = "dummy_key"
    bot.binance_client.close_position_market = AsyncMock()
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()

    now_utc = datetime.now(timezone.utc)
    entry_time_str = (now_utc - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
    entry_time_ms = int((now_utc - timedelta(minutes=30)).timestamp() * 1000)

    # Mock userTrades returning multi-fill with commission
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[
        {
            "side": "SELL",
            "realizedPnl": "25.50",
            "price": "60500.0",
            "qty": "0.05",
            "commission": "0.3025",
            "time": entry_time_ms + 10000
        },
        {
            "side": "SELL",
            "realizedPnl": "25.50",
            "price": "60500.0",
            "qty": "0.05",
            "commission": "0.3025",
            "time": entry_time_ms + 12000
        }
    ])

    bot.db.get_open_trades = AsyncMock(return_value=[{
        "id": 103,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 60000.0,
        "qty": 0.1,
        "stop_loss": 59500.0,
        "take_profit": 60500.0,
        "entry_time": entry_time_str,
        "created_at": entry_time_str
    }])
    # Binance position is flat (Algo Order TP executed externally)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.db.record_trade_exit = AsyncMock()

    await bot._check_active_positions(
        current_price=60500.0,
        symbol="BTCUSDT",
        atr=300.0
    )

    assert bot.db.record_trade_exit.called
    kwargs = bot.db.record_trade_exit.call_args[1]
    assert kwargs["trade_id"] == 103
    assert kwargs["realized_pnl"] == 51.0
    assert kwargs["commission"] == 0.605  # 0.3025 + 0.3025

    await bot.binance_client.close()
    await bot.llm_client.close()
