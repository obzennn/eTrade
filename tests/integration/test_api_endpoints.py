import pytest
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from src.backend.config.settings import APP_NAME
from src.backend.main import app, bot

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_integration_test_environment():
    """
    Hermetically isolates the integration test suite from mutating live exchange orders,
    triggering emergency panic liquidations on Binance, or overwriting user Discord webhooks.
    """
    orig_panic = bot.execution_service.emergency_panic_close
    orig_close = bot.execution_service.close_position_manual
    orig_screen = bot.run_market_screening
    orig_send = bot.discord_notifier._send_webhook
    orig_webhook = bot.discord_notifier.webhook_url
    orig_enabled = bot.discord_notifier.enabled
    orig_llm_health = bot.llm_client.check_health
    orig_binance_positions = getattr(bot.binance_client, "get_open_positions", None)
    orig_peak = bot.risk_service.day_peak_equity
    orig_killswitch = bot.risk_service.killswitch_active
    orig_day_start = bot.risk_service.day_start_equity
    orig_current_eq = bot.risk_service.current_equity
    orig_daily_pnl = bot.risk_service.daily_pnl
    orig_record_pnl = getattr(bot.db, "record_pnl_snapshot", None)

    async def mock_panic(symbol=None):
        target = symbol if symbol else "ALL SYMBOLS"
        return {
            "success": True,
            "message": f"Emergency panic executed: Cancelled 0 orders, liquidated 0 positions across {target}.",
            "cancelled_orders_count": 0,
            "closed_positions_count": 0
        }

    async def mock_close(symbol):
        return {
            "success": True,
            "message": f"Position for {symbol} closed successfully. Settled 0 SQLite trades, 0 Binance positions.",
            "closed_positions_count": 0,
            "realized_pnl": 0.0
        }

    async def mock_screen():
        return {
            "session": {"session": "LONDON", "active": True},
            "items": [],
            "total_screened": 0,
            "qualified_count": 0
        }

    bot.execution_service.emergency_panic_close = mock_panic
    bot.execution_service.close_position_manual = mock_close
    bot.run_market_screening = mock_screen
    bot.llm_client.check_health = AsyncMock(return_value=True)
    if hasattr(bot.binance_client, "get_open_positions"):
        bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.discord_notifier._send_webhook = AsyncMock(return_value=True)
    bot.db.record_pnl_snapshot = AsyncMock()

    yield

    bot.execution_service.emergency_panic_close = orig_panic
    bot.execution_service.close_position_manual = orig_close
    bot.run_market_screening = orig_screen
    bot.llm_client.check_health = orig_llm_health
    if orig_binance_positions is not None:
        bot.binance_client.get_open_positions = orig_binance_positions
    bot.discord_notifier._send_webhook = orig_send
    bot.discord_notifier.update_webhook(orig_webhook, orig_enabled)
    bot.risk_service.day_peak_equity = orig_peak
    bot.risk_service.killswitch_active = orig_killswitch
    bot.risk_service.day_start_equity = orig_day_start
    bot.risk_service.current_equity = orig_current_eq
    bot.risk_service.daily_pnl = orig_daily_pnl
    if orig_record_pnl is not None:
        bot.db.record_pnl_snapshot = orig_record_pnl


def test_health_endpoint():
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == APP_NAME


def test_readiness_endpoint():
    resp = client.get("/ready")
    assert resp.status_code == 200
    data = resp.json()
    assert "database" in data
    assert "llm" in data


def test_system_status_endpoint():
    resp = client.get("/api/v1/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "running" in data
    assert "total_equity" in data
    assert "daily_drawdown_pct" in data


def test_agents_status_endpoint():
    resp = client.get("/api/v1/agents/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "llm_connected" in data
    assert "active_model" in data
    assert "agents" in data
    assert len(data["agents"]) == 5


def test_positions_endpoint():
    resp = client.get("/api/v1/positions")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_trades_endpoint():
    resp = client.get("/api/v1/trades")
    assert resp.status_code == 200
    data = resp.json()
    assert "total" in data
    assert "items" in data


def test_panic_endpoint():
    resp = client.post("/api/v1/panic")
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert "Emergency panic executed" in data["message"]


def test_backtest_endpoint():
    payload = {
        "strategy": "SMCBosObStrategy",
        "symbol": "BTCUSDT",
        "days": 30
    }
    resp = client.post("/api/v1/backtest/run", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["strategy"] == "SMCBosObStrategy"
    assert "win_rate" in data
    assert "net_pnl" in data


def test_screening_status_endpoint():
    resp = client.get("/api/v1/screening/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "session" in data
    assert "items" in data
    assert "total_screened" in data


def test_screening_run_endpoint():
    resp = client.post("/api/v1/screening/run")
    assert resp.status_code == 200
    data = resp.json()
    assert "session" in data
    assert "items" in data


def test_close_position_endpoint():
    payload = {"symbol": "BTCUSDT"}
    resp = client.post("/api/v1/positions/close", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert "closed successfully" in data["message"]


def test_discord_settings_get_and_post():
    orig_url = bot.discord_notifier.webhook_url
    orig_enabled = bot.discord_notifier.enabled
    try:
        # GET settings
        resp = client.get("/api/v1/settings/discord")
        assert resp.status_code == 200
        data = resp.json()
        assert "configured" in data
        assert "enabled" in data

        # POST settings
        update_payload = {
            "webhook_url": "https://discord.com/api/webhooks/123456789012345678/test_token_abc",
            "enabled": True
        }
        resp_update = client.post("/api/v1/settings/discord", json=update_payload)
        assert resp_update.status_code == 200
        assert resp_update.json()["status"] == "success"
    finally:
        bot.discord_notifier.update_webhook(orig_url, orig_enabled)


def test_discord_send_test():
    resp = client.post("/api/v1/settings/discord/test")
    # In test environment with dummy/offline URL, status can be 200, 400, or 502
    assert resp.status_code in [200, 400, 502]


def test_agent_reflections_endpoint():
    resp = client.get("/api/v1/agents/reflections?limit=5")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_close_position_with_query_param():
    resp = client.post("/api/v1/positions/close?symbol=ETHUSDT")
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert "ETHUSDT" in data["message"]


def test_reset_killswitch_endpoint():
    resp = client.post("/api/v1/bot/reset-killswitch")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert "Killswitch reset successfully" in data["message"]
    assert "peak_equity" in data
    assert "current_equity" in data
    assert "killswitch_active" in data
    assert data["killswitch_active"] is False


def test_close_position_response_model():
    resp = client.post("/api/v1/positions/close?symbol=BTCUSDT")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["success"], bool)
    assert isinstance(data["message"], str)
    assert isinstance(data["closed_positions_count"], int)
    assert isinstance(data["realized_pnl"], float)


def test_evaluate_agent_council_with_atr():
    payload = {
        "symbol": "BTCUSDT",
        "proposed_action": "LONG",
        "price": 65000.0,
        "rsi": 55.0,
        "ema_200": 62000.0,
        "volume": 1200.0,
        "vol_sma": 1000.0,
        "atr": 450.0
    }
    resp = client.post("/api/v1/agents/evaluate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert "decision" in data
    assert "consensus" in data
    assert "details" in data


def test_evaluate_agent_council_without_atr():
    payload = {
        "symbol": "SOLUSDT",
        "proposed_action": "LONG",
        "price": 140.0,
        "rsi": 52.0,
        "ema_200": 135.0,
        "volume": 800.0,
        "vol_sma": 700.0
    }
    resp = client.post("/api/v1/agents/evaluate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert "decision" in data
    assert "consensus" in data
    assert "details" in data


def test_trades_audit_endpoint():
    resp = client.get("/api/v1/trades/audit")
    assert resp.status_code == 200
    data = resp.json()
    assert "total_trades" in data
    assert "win_rate" in data
    assert "profit_factor" in data
    assert "expectancy" in data
    assert "by_symbol" in data






