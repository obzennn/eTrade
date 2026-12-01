import pytest
import time
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.main import app
from src.backend.routes.api_routes import get_bot


@pytest.mark.asyncio
async def test_get_open_positions_in_memory_ttl_cache():
    """TR-022: Rapid calls to get_open_positions() within 5s TTL must not repeat outbound REST calls."""
    client = BinanceFuturesClient(api_key="mock_key", api_secret="mock_secret", testnet=True)
    
    mock_risk_data = [
        {
            "symbol": "BTCUSDT",
            "positionAmt": "0.100",
            "entryPrice": "50000.0",
            "markPrice": "51000.0",
            "unRealizedProfit": "100.0",
            "leverage": "5"
        }
    ]
    
    # Mock _request to return mock_risk_data
    with patch.object(client, "_request", new_callable=AsyncMock) as mock_req:
        mock_req.return_value = mock_risk_data

        # 1st call: Should hit _request
        res1 = await client.get_open_positions()
        assert res1 is not None
        assert len(res1) == 1
        assert res1[0]["symbol"] == "BTCUSDT"
        assert mock_req.call_count == 1

        # 2nd call immediately: Should return from cache without calling _request
        res2 = await client.get_open_positions()
        assert res2 is not None
        assert len(res2) == 1
        assert res2[0]["symbol"] == "BTCUSDT"
        assert mock_req.call_count == 1  # Still 1, cache hit!

        # 3rd call immediately: Still cached
        res3 = await client.get_open_positions()
        assert mock_req.call_count == 1

        # Invalidate cache manually
        client.invalidate_positions_cache()

        # 4th call: Should hit _request again
        res4 = await client.get_open_positions()
        assert mock_req.call_count == 2
        assert len(res4) == 1


@pytest.mark.asyncio
async def test_circuit_breaker_probe_early_recovery():
    """TR-022: If IP ban expires early on exchange, probe_circuit_breaker() automatically clears ban."""
    client = BinanceFuturesClient(api_key="mock_key", api_secret="mock_secret", testnet=True)
    client.banned_until = time.time() + 3600.0  # Banned for 1 hour
    assert client.is_banned() is True

    # Proper async context manager mock for session.get
    mock_resp = MagicMock()
    mock_resp.status = 200
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=mock_resp)
    cm.__aexit__ = AsyncMock(return_value=None)
    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=cm)

    with patch.object(client, "_get_session", new_callable=AsyncMock) as mock_get_sess:
        mock_get_sess.return_value = mock_session

        probed = await client.probe_circuit_breaker()
        assert probed is True
        assert client.banned_until == 0.0
        assert client.is_banned() is False


@pytest.mark.asyncio
async def test_circuit_breaker_probe_still_banned():
    """TR-022: If probe returns 418, ban remains active."""
    client = BinanceFuturesClient(api_key="mock_key", api_secret="mock_secret", testnet=True)
    future_ban = time.time() + 1800.0
    client.banned_until = future_ban
    assert client.is_banned() is True

    mock_resp = MagicMock()
    mock_resp.status = 418
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=mock_resp)
    cm.__aexit__ = AsyncMock(return_value=None)
    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=cm)

    with patch.object(client, "_get_session", new_callable=AsyncMock) as mock_get_sess:
        mock_get_sess.return_value = mock_session

        probed = await client.probe_circuit_breaker()
        assert probed is False
        assert client.banned_until == future_ban
        assert client.is_banned() is True


@pytest.mark.asyncio
async def test_failover_warning_log_throttling():
    """TR-022: In rate-limit ban, failover warning logs at most once every 60s."""
    client = BinanceFuturesClient(api_key="mock_key", api_secret="mock_secret", testnet=True)
    client.banned_until = time.time() + 1800.0
    client._last_probe_time = time.time()  # Prevent probe in this test

    with patch("src.backend.services.binance_client.logger.warning") as mock_warn:
        # 1st call: Should log warning
        res1 = await client.get_open_positions()
        assert res1 is None
        assert mock_warn.call_count == 1
        assert "Rate-limit ban active" in mock_warn.call_args[0][0]

        # 2nd call immediately: Should NOT log warning again
        res2 = await client.get_open_positions()
        assert res2 is None
        assert mock_warn.call_count == 1

        # 3rd call immediately: Still no log
        res3 = await client.get_open_positions()
        assert res3 is None
        assert mock_warn.call_count == 1


def test_reset_circuit_breaker_endpoint():
    """TR-022: POST /api/v1/bot/reset-circuit-breaker resets circuit breaker."""
    test_client = TestClient(app)
    
    mock_bot = MagicMock()
    mock_binance = MagicMock()
    mock_binance.banned_until = time.time() + 600.0
    mock_binance.is_banned.return_value = True
    mock_binance.probe_circuit_breaker = AsyncMock(return_value=True)
    mock_binance.reset_circuit_breaker = MagicMock(side_effect=lambda: setattr(mock_binance, "banned_until", 0.0))

    mock_bot.binance_client = mock_binance

    app.dependency_overrides[get_bot] = lambda: mock_bot
    try:
        resp = test_client.post("/api/v1/bot/reset-circuit-breaker?probe=true")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "success"
        assert data["is_banned"] is False
        mock_binance.reset_circuit_breaker.assert_called_once()
    finally:
        app.dependency_overrides.pop(get_bot, None)
