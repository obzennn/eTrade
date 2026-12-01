import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import aiohttp
from fastapi import HTTPException

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.agents.llm_client import LLMClient
from src.backend.services.discord_notifier import DiscordNotifier
from src.backend.routes.api_routes import test_discord_webhook as api_test_discord_webhook


@pytest.mark.asyncio
async def test_binance_sync_server_time_retry_and_success():
    """Point 1: Verifies sync_server_time retries once on network failure and synchronizes offset."""
    client = BinanceFuturesClient(api_key="key", api_secret="secret", testnet=True)

    # First attempt raises ClientError, second attempt succeeds
    mock_resp_fail = MagicMock()
    mock_resp_ok = MagicMock()
    mock_resp_ok.status = 200
    mock_resp_ok.json = AsyncMock(return_value={"serverTime": 1700000005000})

    mock_cm_fail = MagicMock()
    mock_cm_fail.__aenter__ = AsyncMock(side_effect=aiohttp.ClientError("Temporary handshake timeout"))
    mock_cm_fail.__aexit__ = AsyncMock(return_value=None)

    mock_cm_ok = MagicMock()
    mock_cm_ok.__aenter__ = AsyncMock(return_value=mock_resp_ok)
    mock_cm_ok.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.get.side_effect = [mock_cm_fail, mock_cm_ok]

    with patch.object(client, "_get_session", new=AsyncMock(return_value=mock_session)):
        with patch("asyncio.sleep", new=AsyncMock()):
            offset = await client.sync_server_time(max_retries=2)
            assert client.time_synced is True
            assert mock_session.get.call_count == 2


@pytest.mark.asyncio
async def test_binance_request_mutes_margin_4046_error_log():
    """Point 2: Verifies _request logs marginType code -4046 at debug level, avoiding alarming error logs."""
    client = BinanceFuturesClient(api_key="key", api_secret="secret", testnet=True)

    mock_resp = MagicMock()
    mock_resp.status = 400
    mock_resp.json = AsyncMock(return_value={"code": -4046, "msg": "No need to change margin type."})

    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_cm.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.request = MagicMock(return_value=mock_cm)

    with patch.object(client, "_get_session", new=AsyncMock(return_value=mock_session)):
        with patch("src.backend.services.binance_client.logger.debug") as mock_debug:
            with patch("src.backend.services.binance_client.logger.error") as mock_error:
                with pytest.raises(Exception) as exc_info:
                    await client._request("POST", "/fapi/v1/marginType", {"symbol": "BTCUSDT", "marginType": "ISOLATED"}, signed=True)

                assert "-4046" in str(exc_info.value) or "No need to change" in str(exc_info.value)
                mock_debug.assert_called_once()
                mock_error.assert_not_called()


@pytest.mark.asyncio
async def test_llm_check_health_ttl_caching():
    """Point 3: Verifies check_health uses 15s in-memory TTL cache to eliminate polling churn."""
    client = LLMClient(groq_api_key="gsk_mock_key", groq_model="openai/gpt-oss-120b")

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value={"data": [{"id": "openai/gpt-oss-120b"}]})

    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_cm.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.get.return_value = mock_cm

    with patch.object(client, "_get_session", new=AsyncMock(return_value=mock_session)):
        # First call triggers network check
        healthy1 = await client.check_health()
        assert healthy1 is True
        assert mock_session.get.call_count == 1

        # Second call immediately after uses cache without network call
        healthy2 = await client.check_health()
        assert healthy2 is True
        assert mock_session.get.call_count == 1

        # Force call bypasses cache
        healthy3 = await client.check_health(force=True)
        assert healthy3 is True
        assert mock_session.get.call_count == 2


@pytest.mark.asyncio
async def test_llm_check_health_timeout_logging():
    """Point 4: Verifies check_health formats TimeoutError explicitly without empty error strings."""
    client = LLMClient(
        groq_api_key="gsk_mock_key",
        groq_model="openai/gpt-oss-120b"
    )

    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(side_effect=asyncio.TimeoutError())
    mock_cm.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.get.return_value = mock_cm

    with patch.object(client, "_get_session", new=AsyncMock(return_value=mock_session)):
        with patch("src.backend.agents.llm_client.logger.warning") as mock_warn:
            is_healthy = await client.check_health()
            assert is_healthy is False
            # Check warning log call contains timeout message
            warnings = [args[0] for args, _ in mock_warn.call_args_list]
            assert any("timed out" in w for w in warnings)


@pytest.mark.asyncio
async def test_discord_notifier_records_last_error_on_snowflake_failure():
    """Point 5: Verifies DiscordNotifier records last_error when Discord returns HTTP 400."""
    notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/test/123", enabled=True)

    mock_resp = MagicMock()
    mock_resp.status = 400
    mock_resp.text = AsyncMock(return_value='{"webhook_id": ["Value \\"test\\" is not snowflake."]}')

    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_cm.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.post.return_value = mock_cm

    with patch.object(notifier, "_get_session", new=AsyncMock(return_value=mock_session)):
        success = await notifier._send_webhook({"content": "ping"})
        assert success is False
        assert notifier.last_error is not None
        assert "is not snowflake" in notifier.last_error


@pytest.mark.asyncio
async def test_api_routes_test_discord_webhook_detailed_error():
    """Point 6: Verifies test_discord_webhook returns detailed upstream error to frontend."""
    bot_mock = MagicMock()
    bot_mock.discord_notifier = DiscordNotifier(webhook_url="https://discord.com/api/webhooks/test/123", enabled=True)
    bot_mock.discord_notifier._send_webhook = AsyncMock(return_value=False)
    bot_mock.discord_notifier.last_error = 'HTTP 400: {"webhook_id": ["Value \\"test\\" is not snowflake."]}'

    with pytest.raises(HTTPException) as exc_info:
        await api_test_discord_webhook(bot=bot_mock)

    assert exc_info.value.status_code == 502
    assert "is not snowflake" in exc_info.value.detail


def test_config_strips_dummy_discord_webhook_url(monkeypatch):
    """Verifies Config sanitizes placeholder/test Discord webhook URLs to prevent HTTP 400 Snowflake errors."""
    from src.backend.config.settings import Config

    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test/123")
    monkeypatch.setenv("DISCORD_ENABLED", "true")
    cfg = Config()
    assert cfg.DISCORD_WEBHOOK_URL == ""
    assert cfg.DISCORD_ENABLED is False


@pytest.mark.asyncio
async def test_risk_service_initialize_day_baseline_with_real_db_service(tmp_path):
    """Verifies RiskService.initialize_day_baseline runs cleanly against a real DBService without AttributeError."""
    from src.backend.services.db_service import DBService
    from src.backend.services.risk_service import RiskService

    db_file = tmp_path / "test_baseline.db"
    db = DBService(db_path=str(db_file))
    await db.record_pnl_snapshot(total_equity=950.0, daily_pnl=0.0, daily_drawdown_pct=0.0, peak_equity=950.0)

    risk = RiskService(binance_client=MagicMock(), db_service=db)
    risk._fetch_exchange_balances = AsyncMock(
        return_value={
            "total_equity": 1000.0,
            "available_balance": 1000.0,
            "wallet_balance": 1000.0,
            "unrealized_pnl": 0.0,
        }
    )
    await risk.initialize_day_baseline()

    assert risk.day_start_equity == 950.0
    assert risk.day_peak_equity == 1000.0

