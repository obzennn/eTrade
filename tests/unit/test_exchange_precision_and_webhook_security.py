import pytest
import os
import tempfile
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.execution_service import ExecutionService
from src.backend.services.db_service import DBService
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.agents.reflection_agent import ReflectionAuditAgent
from src.backend.config.settings import Config


@pytest.fixture
def temp_db():
    temp_dir = tempfile.mkdtemp()
    db_file = os.path.join(temp_dir, "test_trade_iter48.db")
    DBService._instance = None
    db = DBService(db_file)
    yield db
    try:
        os.remove(db_file)
    except Exception:
        pass


@pytest.mark.asyncio
async def test_binance_client_bidirectional_close_position_market():
    """Point 1a: Verifies close_position_market handles both position side and order intent side (TR-024)."""
    client = BinanceFuturesClient()
    client.create_order = AsyncMock(return_value={"orderId": 12345, "status": "FILLED"})

    # Case 1: Position side LONG -> exit_side SELL
    await client.close_position_market("BTCUSDT", "LONG", 0.05)
    client.create_order.assert_awaited_with(
        symbol="BTCUSDT",
        side="SELL",
        order_type="MARKET",
        quantity=0.05,
        reduce_only=True
    )

    # Case 2: Order intent side SELL -> exit_side SELL
    await client.close_position_market("BTCUSDT", "SELL", 0.05)
    client.create_order.assert_awaited_with(
        symbol="BTCUSDT",
        side="SELL",
        order_type="MARKET",
        quantity=0.05,
        reduce_only=True
    )

    # Case 3: Position side SHORT -> exit_side BUY
    await client.close_position_market("BTCUSDT", "SHORT", 0.05)
    client.create_order.assert_awaited_with(
        symbol="BTCUSDT",
        side="BUY",
        order_type="MARKET",
        quantity=0.05,
        reduce_only=True
    )

    # Case 4: Order intent side BUY -> exit_side BUY
    await client.close_position_market("BTCUSDT", "BUY", 0.05)
    client.create_order.assert_awaited_with(
        symbol="BTCUSDT",
        side="BUY",
        order_type="MARKET",
        quantity=0.05,
        reduce_only=True
    )


def test_binance_client_decoupled_sol_bnb_precision():
    """Point 1b: Verifies decoupled precision formatting for SOL (0.1 step) and BNB (0.01 step) (TR-025)."""
    client = BinanceFuturesClient()

    # SOLUSDT: 1 decimal place, minimum 0.1
    assert client.round_quantity("SOLUSDT", 1.284) == 1.3
    assert client.round_quantity("SOLUSDT", 0.04) == 0.1
    assert client.round_quantity("SOLUSDT", 5.0) == 5.0

    # BNBUSDT: 2 decimal places, minimum 0.01
    assert client.round_quantity("BNBUSDT", 1.284) == 1.28
    assert client.round_quantity("BNBUSDT", 0.005) == 0.01
    assert client.round_quantity("BNBUSDT", 2.559) == 2.56


@pytest.mark.asyncio
async def test_execution_service_abort_path_calls_action_side():
    """Point 2a: Verifies execute_approved_trade passes action to close_position_market in fail-closed abort path."""
    client = BinanceFuturesClient()
    client.api_key = "test_key"
    client.get_account_balance = AsyncMock(return_value=1000.0)
    client.set_margin_type = AsyncMock(return_value=True)
    client.set_leverage = AsyncMock(return_value=True)
    client.create_order = AsyncMock(return_value={"orderId": 999, "status": "FILLED"})
    # SL creation fails to trigger emergency abort
    client.create_algo_order = AsyncMock(side_effect=Exception("Binance Algo error -2022"))
    client.close_position_market = AsyncMock(return_value={"orderId": 1000, "status": "FILLED"})
    client.cancel_all_open_orders = AsyncMock(return_value={})
    client.cancel_all_algo_orders = AsyncMock(return_value={})

    db = MagicMock()
    db.record_trade_entry = AsyncMock(return_value=42)
    db.record_trade_exit = AsyncMock()

    bus = EventBus()
    bus.emit = AsyncMock()

    svc = ExecutionService(binance_client=client, db_service=db, event_bus=bus, leverage=5)

    result = await svc.execute_approved_trade(
        symbol="ETHUSDT",
        action="SHORT",
        entry_price=3000.0,
        stop_loss=3050.0,
        take_profit=2900.0,
        quantity=0.5
    )
    assert result is None  # Aborted
    # Check that close_position_market was called with action "SHORT"
    client.close_position_market.assert_awaited_once_with("ETHUSDT", "SHORT", 0.5)


@pytest.mark.asyncio
async def test_execution_service_emergency_panic_close_queries_live_ticker():
    """Point 2b: Verifies emergency_panic_close queries live ticker and computes non-zero estimated realized_pnl."""
    client = BinanceFuturesClient()
    client.api_key = "test_key"
    client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "side": "LONG", "size": 0.1, "entry_price": 60000.0, "mark_price": 60500.0, "unrealized_pnl": 50.0}
    ])
    client.close_position_market = AsyncMock(return_value={})
    client.cancel_all_open_orders = AsyncMock(return_value={})
    client.cancel_all_algo_orders = AsyncMock(return_value={})
    client.get_ticker_price = AsyncMock(return_value=60500.0)

    db = MagicMock()
    db.get_open_trades = AsyncMock(return_value=[
        {"id": 1, "symbol": "BTCUSDT", "side": "LONG", "entry_price": 60000.0, "qty": 0.1, "leverage": 5}
    ])
    db.record_trade_exit = AsyncMock()

    bus = EventBus()
    bus.emit = AsyncMock()

    svc = ExecutionService(binance_client=client, db_service=db, event_bus=bus, leverage=5)
    res = await svc.emergency_panic_close("BTCUSDT")

    assert res["success"] is True
    # Verify exit_price is 60500.0 and realized_pnl is (60500 - 60000) * 0.1 = 50.0
    db.record_trade_exit.assert_awaited_once_with(
        trade_id=1,
        exit_price=60500.0,
        realized_pnl=50.0,
        commission=0.0
    )


@pytest.mark.asyncio
async def test_bot_screening_auto_pair_respects_actionable_setup_found():
    """Point 3: Verifies auto-pair selection strictly gates on report['actionable_setup_found']."""
    cfg = Config()
    cfg.AUTO_PAIR_SELECTION = True
    cfg.SYMBOL = "BTCUSDT"
    bot = TradingBot(config=cfg)

    bot.db.get_open_trades = AsyncMock(return_value=[])
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.data_fetcher.switch_symbol = AsyncMock()
    bot.binance_client.set_margin_type = AsyncMock(return_value=True)
    bot.binance_client.set_leverage = AsyncMock(return_value=True)

    # Sub-case A: Score is 45, but actionable_setup_found is False (e.g. Asian session min threshold 60)
    bot.market_screener.screen_all = AsyncMock(return_value={
        "actionable_setup_found": False,
        "best_setup": {
            "symbol": "ETHUSDT",
            "capital_eligible": True,
            "confluence_score": 45,
            "bias": "BULLISH"
        }
    })

    await bot.run_market_screening()
    # Must NOT switch symbol!
    assert bot.config.SYMBOL == "BTCUSDT"
    bot.data_fetcher.switch_symbol.assert_not_called()

    # Sub-case B: Score is 65, actionable_setup_found is True
    bot.market_screener.screen_all = AsyncMock(return_value={
        "actionable_setup_found": True,
        "best_setup": {
            "symbol": "SOLUSDT",
            "capital_eligible": True,
            "confluence_score": 65,
            "bias": "BULLISH"
        }
    })

    await bot.run_market_screening()
    # Must switch symbol!
    assert bot.config.SYMBOL == "SOLUSDT"
    bot.data_fetcher.switch_symbol.assert_awaited_once_with("SOLUSDT")


@pytest.mark.asyncio
async def test_db_service_historical_performance_with_pnl_snapshots(temp_db):
    """Point 4: Verifies get_historical_strategy_performance uses starting baseline equity from pnl_snapshots."""
    conn = temp_db._get_connection()
    try:
        # Seed pnl_snapshots with starting equity of $1000.0
        conn.execute("""
            INSERT INTO pnl_snapshots (total_equity, daily_pnl, daily_drawdown_pct, peak_equity)
            VALUES (1000.0, 0.0, 0.0, 1000.0)
        """)
        conn.commit()
    finally:
        conn.close()

    # Record 2 closed trades:
    # Trade 1: +50 PnL (peak becomes +50)
    # Trade 2: -20 PnL (cumulative becomes +30, dd is 20)
    t1 = await temp_db.record_trade_entry("BTCUSDT", "LONG", 60000.0, 0.1)
    await temp_db.record_trade_exit(t1, 60500.0, 50.0, 0.0)
    t2 = await temp_db.record_trade_entry("BTCUSDT", "LONG", 60000.0, 0.1)
    await temp_db.record_trade_exit(t2, 59800.0, -20.0, 0.0)

    perf = await temp_db.get_historical_strategy_performance()
    assert perf["total_trades"] == 2
    assert perf["win_rate"] == 50.0
    assert perf["net_pnl"] == 30.0

    # Drawdown should be 20 / (1000 + 50) * 100 = 1.9%
    # Previously, without snapshots, 20 / max(50, 100) * 100 = 20.0%!
    assert perf["max_drawdown"] == 1.9


@pytest.mark.asyncio
async def test_reflection_agent_dynamic_holding_time():
    """Point 5: Verifies initialize_from_history computes holding_time_minutes dynamically from timestamps."""
    db_mock = MagicMock()
    # Closed trade with 45 minutes difference
    db_mock.get_unaudited_closed_trades = AsyncMock(return_value=[{
        "id": 88,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 50000.0,
        "exit_price": 51000.0,
        "realized_pnl": 100.0,
        "entry_time": "2026-10-03 10:00:00",
        "exit_time": "2026-10-03 10:45:00"
    }])
    db_mock.get_latest_reflections = AsyncMock(return_value=[])

    ollama_mock = MagicMock()
    agent = ReflectionAuditAgent(client=ollama_mock, db_service=db_mock)
    agent.reflect_on_trade = AsyncMock()

    await agent.initialize_from_history()

    agent.reflect_on_trade.assert_awaited_once()
    kwargs = agent.reflect_on_trade.await_args[1]
    assert kwargs["trade_id"] == 88
    assert kwargs["holding_time_minutes"] == 45.0


@pytest.mark.asyncio
async def test_api_routes_update_discord_settings_persists(tmp_path):
    """Point 6: Verifies update_discord_settings updates notifier and persists configuration."""
    from src.backend.routes.api_routes import update_discord_settings

    bot_mock = MagicMock()
    bot_mock.config = MagicMock()
    bot_mock.discord_notifier = MagicMock()

    # Test payload
    payload = {
        "webhook_url": "https://discord.com/api/webhooks/test/new-hook-url",
        "enabled": True
    }

    # Patch the .env path so test modifies a temp file
    temp_env = tmp_path / ".env"
    temp_env.write_text("DISCORD_WEBHOOK_URL=old\nDISCORD_ENABLED=false\n", encoding="utf-8")

    with patch("pathlib.Path.resolve") as mock_resolve:
        mock_resolve.return_value.parent.parent.parent.parent.__truediv__.return_value = temp_env
        res = await update_discord_settings(payload, bot=bot_mock)

    assert res["status"] == "success"
    bot_mock.discord_notifier.update_webhook.assert_called_once_with(
        "https://discord.com/api/webhooks/test/new-hook-url", True
    )
    # Check that temp_env file was updated
    env_content = temp_env.read_text(encoding="utf-8")
    assert "DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/test/new-hook-url" in env_content
    assert "DISCORD_ENABLED=true" in env_content


@pytest.mark.asyncio
async def test_event_bus_logs_unhandled_callback_exceptions():
    """Point 7: Verifies EventBus.emit logs unhandled exceptions in async listeners with traceback."""
    bus = EventBus()

    async def faulty_callback(data):
        await asyncio.sleep(0.01)
        raise ValueError("Simulated unexpected subscriber error")

    bus.subscribe("test_event", faulty_callback)

    with patch("src.backend.core.events.logger.error") as mock_log_error:
        await bus.emit("test_event", {"some": "data"})
        # Wait for the background task to complete
        await asyncio.sleep(0.05)

        mock_log_error.assert_called_once()
        args, kwargs = mock_log_error.call_args
        assert "Unhandled exception in EventBus callback for test_event: Simulated unexpected subscriber error" in args[0]
        assert "exc_info" in kwargs
        assert isinstance(kwargs["exc_info"], ValueError)


@pytest.mark.asyncio
async def test_api_routes_update_discord_settings_blocks_ssrf_and_crlf():
    """Security Gate: Verifies update_discord_settings blocks SSRF targets and CRLF injection."""
    from src.backend.routes.api_routes import update_discord_settings
    from fastapi import HTTPException

    bot_mock = MagicMock()
    bot_mock.config = MagicMock()
    bot_mock.discord_notifier = MagicMock()

    # 1. SSRF target: Localhost / internal service
    with pytest.raises(HTTPException) as exc_info:
        await update_discord_settings({"webhook_url": "http://127.0.0.1:11434/api/generate"}, bot=bot_mock)
    assert exc_info.value.status_code == 400
    assert "Invalid Discord webhook URL format" in exc_info.value.detail

    # 2. SSRF target: Cloud metadata IP
    with pytest.raises(HTTPException) as exc_info:
        await update_discord_settings({"webhook_url": "http://169.254.169.254/latest/meta-data"}, bot=bot_mock)
    assert exc_info.value.status_code == 400

    # 3. SSRF target: Arbitrary external domain
    with pytest.raises(HTTPException) as exc_info:
        await update_discord_settings({"webhook_url": "https://attacker-controlled.site/hook"}, bot=bot_mock)
    assert exc_info.value.status_code == 400

    # 4. CRLF Injection target
    with pytest.raises(HTTPException) as exc_info:
        await update_discord_settings(
            {"webhook_url": "https://discord.com/api/webhooks/123/abc\nBINANCE_API_KEY=malicious"},
            bot=bot_mock
        )
    assert exc_info.value.status_code == 400
    assert "CRLF" in exc_info.value.detail


@pytest.mark.asyncio
async def test_discord_notifier_defense_in_depth_and_update_webhook():
    """Security Gate: Verifies DiscordNotifier.update_webhook and defense-in-depth SSRF refusal."""
    from src.backend.services.discord_notifier import DiscordNotifier

    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/initial", enabled=True)
    assert notifier.enabled is True
    assert notifier.webhook_url == "https://discord.com/api/webhooks/123/initial"

    # Verify update_webhook method works cleanly on live instance
    notifier.update_webhook("https://discord.com/api/webhooks/999/updated", enabled=True)
    assert notifier.webhook_url == "https://discord.com/api/webhooks/999/updated"
    assert notifier.enabled is True

    # Defense-in-depth: If webhook_url is somehow set to internal SSRF target, _send_webhook refuses
    notifier.webhook_url = "http://127.0.0.1:5000/api/v1/panic"
    with patch("aiohttp.ClientSession.post") as mock_post:
        res = await notifier._send_webhook({"content": "malicious payload"})
        assert res is False
        mock_post.assert_not_called()

    await notifier.close()

