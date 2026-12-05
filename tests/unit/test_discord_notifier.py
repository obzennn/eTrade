import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from src.backend.config.settings import APP_NAME
from src.backend.services.discord_notifier import DiscordNotifier


@pytest.mark.asyncio
async def test_discord_notifier_disabled_when_empty():
    notifier = DiscordNotifier(webhook_url="", enabled=True)
    assert notifier.enabled is False
    res = await notifier.send_trade_alert({"symbol": "BTCUSDT", "side": "LONG"})
    assert res is False


@pytest.mark.asyncio
async def test_discord_notifier_disabled_flag():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=False)
    assert notifier.enabled is False
    res = await notifier.send_panic_alert({"closed_positions_count": 1})
    assert res is False


@pytest.mark.asyncio
async def test_send_trade_alert_success():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    
    mock_resp = AsyncMock()
    mock_resp.status = 204
    
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)
    
    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        trade_data = {
            "symbol": "BTCUSDT",
            "side": "LONG",
            "entry_price": 65000.0,
            "stop_loss": 64000.0,
            "take_profit": 67500.0,
            "qty": 0.15
        }
        res = await notifier.send_trade_alert(trade_data)
        assert res is True
        assert patched_post.called
        call_kwargs = patched_post.call_args[1]
        payload = call_kwargs["json"]
        assert f"{APP_NAME} Sentinel" in payload["username"]
        assert len(payload["embeds"]) == 1
        assert "LONG BTCUSDT" in payload["embeds"][0]["title"]
    
    await notifier.close()


@pytest.mark.asyncio
async def test_send_close_position_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    
    mock_resp = AsyncMock()
    mock_resp.status = 204
    
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)
    
    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        close_data = {
            "symbol": "BTCUSDT",
            "side": "LONG",
            "entry_price": 65000.0,
            "exit_price": 67500.0,
            "qty": 0.1,
            "realized_pnl": 250.0,
            "reason": "TAKE PROFIT HIT 🎯",
            "leverage": 5
        }
        res = await notifier.send_close_position_alert(close_data)
        assert res is True
        assert patched_post.called
        payload = patched_post.call_args[1]["json"]
        assert "POSITION CLOSED" in payload["embeds"][0]["title"]
        assert "TAKE PROFIT HIT" in payload["embeds"][0]["description"]
    
    await notifier.close()


@pytest.mark.asyncio
async def test_send_panic_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    
    mock_resp = AsyncMock()
    mock_resp.status = 200
    
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)
    
    with patch("aiohttp.ClientSession.post", return_value=mock_post):
        panic_data = {
            "closed_positions_count": 2,
            "cancelled_orders_count": 3
        }
        res = await notifier.send_panic_alert(panic_data)
        assert res is True
    
    await notifier.close()


@pytest.mark.asyncio
async def test_send_killswitch_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    
    mock_resp = AsyncMock()
    mock_resp.status = 204
    
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)
    
    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_killswitch_alert(drawdown_pct=0.035, max_limit=0.03)
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "KILLSWITCH ACTIVATED" in payload["embeds"][0]["title"]
    
    await notifier.close()


@pytest.mark.asyncio
async def test_send_consensus_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    
    mock_resp = AsyncMock()
    mock_resp.status = 204
    
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)
    
    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        deliberation = {
            "decision": "APPROVED",
            "action": "LONG",
            "symbol": "ETHUSDT",
            "quant_signal": "LONG",
            "macro_regime": "BULLISH",
            "risk_decision": "APPROVED",
            "risk_reason": "Low risk, high conviction",
            "optimal_order_type": "LIMIT"
        }
        res = await notifier.send_consensus_alert(deliberation)
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "APPROVED" in payload["embeds"][0]["title"]
    
    await notifier.close()


@pytest.mark.asyncio
async def test_discord_notifier_network_failure_shield():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    
    with patch("aiohttp.ClientSession.post", side_effect=Exception("Connection refused")):
        # Should not raise an exception, returns False gracefully
        res = await notifier.send_trade_alert({"symbol": "BTCUSDT", "side": "LONG"})
        assert res is False
    
    await notifier.close()


@pytest.mark.asyncio
async def test_send_system_startup_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_system_startup_alert({
            "trading_mode": "testnet",
            "symbol": "BTCUSDT",
            "equity": 10000.0,
            "model": "qwen2.5-coder:7b"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert f"{APP_NAME} Sentinel Online" in payload["embeds"][0]["title"]
        assert "BTCUSDT" in payload["embeds"][0]["description"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_heartbeat_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_heartbeat_alert({
            "uptime_seconds": 36000,
            "total_equity": 10250.0,
            "open_positions_count": 1,
            "daily_pnl": 250.0,
            "active_symbol": "BTCUSDT"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "Hourly Portfolio Digest" in payload["embeds"][0]["title"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_error_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_error_alert({
            "symbol": "BTCUSDT",
            "order_type": "STOP_MARKET",
            "error": "Order placement rejected: -4120",
            "price": 64000.0
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "EXECUTION ALERT" in payload["embeds"][0]["title"]
        assert "-4120" in payload["embeds"][0]["fields"][3]["value"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_reconciliation_alert():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_reconciliation_alert({
            "action": "AUTO_ADOPT",
            "symbol": "BTCUSDT",
            "side": "SHORT",
            "size": 0.139,
            "entry_price": 79515.7,
            "details": "Adopted orphan position from Binance exchange into active trade tracking"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "POSITION AUTO-RECONCILED" in payload["embeds"][0]["title"]

    await notifier.close()


def test_update_webhook():
    notifier = DiscordNotifier(webhook_url="", enabled=False)
    assert notifier.enabled is False
    notifier.update_webhook("https://discord.com/api/webhooks/999/xyz", enabled=True)
    assert notifier.enabled is True
    assert notifier.webhook_url == "https://discord.com/api/webhooks/999/xyz"


@pytest.mark.asyncio
async def test_send_system_down_alert_with_positions():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_system_down_alert({
            "reason": "Server shutdown / user termination",
            "symbol": "BTCUSDT",
            "uptime_seconds": 7200,
            "equity": 10500.0,
            "open_positions_count": 1,
            "trading_mode": "TESTNET"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert f"{APP_NAME} Sentinel Offline" in payload["embeds"][0]["title"]
        assert "1 open position(s) remain active" in payload["embeds"][0]["description"]
        assert "$10,500.00" in payload["embeds"][0]["fields"][2]["value"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_system_down_alert_flat():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_system_down_alert({
            "reason": "Graceful stop",
            "symbol": "BTCUSDT",
            "uptime_seconds": 3600,
            "equity": 10000.0,
            "open_positions_count": 0,
            "trading_mode": "LIVE"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "No open positions remaining" in payload["embeds"][0]["description"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_api_rate_limit_alert_binance():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_api_rate_limit_alert({
            "provider": "Binance Futures API",
            "status_code": 418,
            "cooldown": "30.0m (until 2026-09-08 14:30:00 UTC)",
            "reason": "IP Rate Limit exceeded: Way too many requests",
            "fallback": "WebSocket streaming & local in-memory tick safeguards active"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "API RATE LIMIT ALERT: Binance Futures API" in payload["embeds"][0]["title"]
        assert "Binance Futures API" in payload["embeds"][0]["fields"][0]["value"]
        assert "418" in payload["embeds"][0]["fields"][1]["value"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_api_rate_limit_alert_groq():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier.send_api_rate_limit_alert({
            "provider": "Groq Cloud LPU",
            "status_code": 429,
            "cooldown": "Dynamic 1-minute backoff window",
            "reason": "Groq Cloud free-tier TPM/RPM rate limit reached.",
            "fallback": "Cascading to Tier 1B or Tier 2 Local Ollama"
        })
        assert res is True
        payload = patched_post.call_args[1]["json"]
        assert "API RATE LIMIT ALERT: Groq Cloud LPU" in payload["embeds"][0]["title"]
        assert "429" in payload["embeds"][0]["fields"][1]["value"]

    await notifier.close()


@pytest.mark.asyncio
async def test_send_api_rate_limit_alert_throttling():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 204
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        # First call succeeds
        res1 = await notifier.send_api_rate_limit_alert({
            "provider": "Binance Futures API",
            "status_code": 429
        }, min_interval_seconds=60.0)
        assert res1 is True
        assert patched_post.call_count == 1

        # Immediate second call is throttled (returns False, webhook not called again)
        res2 = await notifier.send_api_rate_limit_alert({
            "provider": "Binance Futures API",
            "status_code": 429
        }, min_interval_seconds=60.0)
        assert res2 is False
        assert patched_post.call_count == 1

    await notifier.close()


@pytest.mark.asyncio
async def test_send_webhook_retry_on_429_success():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    notifier._min_send_interval = 0.0  # zero out interval for instant unit testing

    # 1st call: 429 with retry_after 0.01
    mock_resp_429 = AsyncMock()
    mock_resp_429.status = 429
    mock_resp_429.json = AsyncMock(return_value={"message": "You are being rate limited.", "retry_after": 0.01})
    mock_resp_429.headers = {}

    # 2nd call: 204 success
    mock_resp_204 = AsyncMock()
    mock_resp_204.status = 204

    mock_post_429 = MagicMock()
    mock_post_429.__aenter__ = AsyncMock(return_value=mock_resp_429)
    mock_post_429.__aexit__ = AsyncMock(return_value=None)

    mock_post_204 = MagicMock()
    mock_post_204.__aenter__ = AsyncMock(return_value=mock_resp_204)
    mock_post_204.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", side_effect=[mock_post_429, mock_post_204]) as patched_post:
        res = await notifier._send_webhook({"content": "test payload"}, max_retries=3)
        assert res is True
        assert patched_post.call_count == 2

    await notifier.close()


@pytest.mark.asyncio
async def test_send_webhook_retry_on_429_exhausted():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    notifier._min_send_interval = 0.0

    mock_resp_429 = AsyncMock()
    mock_resp_429.status = 429
    mock_resp_429.json = AsyncMock(return_value={"retry_after": 0.01})
    mock_resp_429.headers = {}

    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp_429)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        res = await notifier._send_webhook({"content": "test payload"}, max_retries=3)
        assert res is False
        assert patched_post.call_count == 3

    await notifier.close()


def test_sanitize_payload_within_limits():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    payload = {
        "content": "Short message",
        "embeds": [
            {
                "title": "Short title",
                "description": "Short description",
                "fields": [
                    {"name": "Field 1", "value": "Value 1"}
                ]
            }
        ]
    }
    sanitized = notifier._sanitize_payload(payload)
    assert sanitized["content"] == "Short message"
    assert sanitized["embeds"][0]["title"] == "Short title"
    assert sanitized["embeds"][0]["description"] == "Short description"
    assert sanitized["embeds"][0]["fields"][0]["value"] == "Value 1"


def test_sanitize_payload_truncates_oversized_fields():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    payload = {
        "content": "A" * 2500,
        "embeds": [
            {
                "title": "T" * 300,
                "description": "D" * 3000,
                "fields": [
                    {"name": "F" * 300, "value": "V" * 1500}
                ]
            }
        ]
    }
    sanitized = notifier._sanitize_payload(payload)
    assert len(sanitized["content"]) == 2000
    assert sanitized["content"].endswith("...")
    assert len(sanitized["embeds"][0]["title"]) == 256
    assert sanitized["embeds"][0]["title"].endswith("...")
    assert len(sanitized["embeds"][0]["description"]) == 2048
    assert sanitized["embeds"][0]["description"].endswith("...")
    assert len(sanitized["embeds"][0]["fields"][0]["value"]) == 1024
    assert sanitized["embeds"][0]["fields"][0]["value"].endswith("...")


@pytest.mark.asyncio
async def test_send_webhook_sanitizes_payload():
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/123/abc", enabled=True)
    mock_resp = AsyncMock()
    mock_resp.status = 200
    mock_post = MagicMock()
    mock_post.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_post.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession.post", return_value=mock_post) as patched_post:
        oversized = {"content": "X" * 2200}
        res = await notifier._send_webhook(oversized)
        assert res is True
        sent_payload = patched_post.call_args[1]["json"]
        assert len(sent_payload["content"]) == 2000
        assert sent_payload["content"].endswith("...")

    await notifier.close()




