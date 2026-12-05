import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock

from src.backend.core.events import EventBus
from src.backend.services.data_fetcher import DataFetcher
import src.backend.main as main_mod


class _EmptyWSContext:
    def __init__(self, on_enter=None):
        self._on_enter = on_enter

    async def __aenter__(self):
        if self._on_enter:
            self._on_enter()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


@pytest.mark.asyncio
async def test_data_fetcher_ws_connect_sets_heartbeat_and_receive_timeout():
    """Verify DataFetcher configures heartbeat and receive_timeout on ws_connect."""
    client = MagicMock()
    client.testnet = True
    fetcher = DataFetcher(binance_client=client, event_bus=EventBus(), symbol="BTCUSDT")
    fetcher._seed_klines = AsyncMock()
    fetcher._running = True

    ws_calls = []
    mock_session = MagicMock()
    mock_session.closed = False
    mock_session.close = AsyncMock()

    def fake_ws_connect(url, **kwargs):
        ws_calls.append((url, kwargs))
        return _EmptyWSContext(on_enter=lambda: setattr(fetcher, "_running", False))

    mock_session.ws_connect = fake_ws_connect
    fetcher._session = mock_session

    await fetcher._stream_loop()

    assert len(ws_calls) == 1
    assert ws_calls[0][1]["heartbeat"] == 20.0
    assert ws_calls[0][1]["receive_timeout"] == 60.0


@pytest.mark.asyncio
async def test_data_fetcher_stream_loop_resets_session_and_reconnects_on_timeout(monkeypatch):
    """Verify timeout/error closes stale ClientSession and opens a fresh session on retry."""
    client = MagicMock()
    client.testnet = True
    fetcher = DataFetcher(binance_client=client, event_bus=EventBus(), symbol="BTCUSDT")
    fetcher._seed_klines = AsyncMock()
    fetcher._running = True

    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    sessions_created = []

    class _FakeSession:
        def __init__(self, idx: int):
            self.idx = idx
            self.closed = False
            self.close_calls = 0

        def ws_connect(self, url, **kwargs):
            if self.idx == 0:
                raise asyncio.TimeoutError("simulated silent WS timeout")
            return _EmptyWSContext(on_enter=lambda: setattr(fetcher, "_running", False))

        async def close(self):
            self.close_calls += 1
            self.closed = True

    def fake_session_factory():
        sess = _FakeSession(len(sessions_created))
        sessions_created.append(sess)
        return sess

    monkeypatch.setattr("src.backend.services.data_fetcher.aiohttp.ClientSession", fake_session_factory)

    await fetcher._stream_loop()

    assert len(sessions_created) == 2
    assert sessions_created[0].close_calls == 1
    assert sessions_created[0].closed is True


@pytest.mark.asyncio
async def test_broadcast_ws_message_evicts_hung_client(monkeypatch):
    """Verify a stalled client send_json times out and is removed without blocking healthy clients."""
    monkeypatch.setattr(main_mod, "WS_SEND_TIMEOUT_SECONDS", 0.05)

    hung_ws = MagicMock()

    async def slow_send(_msg):
        await asyncio.sleep(10.0)

    hung_ws.send_json = slow_send

    healthy_ws = MagicMock()
    healthy_ws.send_json = AsyncMock()

    prev = set(main_mod.active_websockets)
    main_mod.active_websockets.clear()
    main_mod.active_websockets.update({hung_ws, healthy_ws})
    try:
        await main_mod.broadcast_ws_message({"type": "ping"})
        healthy_ws.send_json.assert_awaited_once_with({"type": "ping"})
        assert hung_ws not in main_mod.active_websockets
        assert healthy_ws in main_mod.active_websockets
    finally:
        main_mod.active_websockets.clear()
        main_mod.active_websockets.update(prev)


@pytest.mark.asyncio
async def test_websocket_endpoint_evicts_silent_client(monkeypatch):
    """Verify silent dashboard WS clients time out, close cleanly, and leave active_websockets."""
    monkeypatch.setattr(main_mod, "WS_RECEIVE_TIMEOUT_SECONDS", 0.05)

    fake_ws = MagicMock()
    fake_ws.accept = AsyncMock()
    fake_ws.send_json = AsyncMock()
    fake_ws.close = AsyncMock()

    async def silent_receive():
        await asyncio.sleep(10.0)
        return "ping"

    fake_ws.receive_text = silent_receive

    prev = set(main_mod.active_websockets)
    try:
        await main_mod.websocket_endpoint(fake_ws)
        fake_ws.close.assert_awaited_once()
        assert fake_ws not in main_mod.active_websockets
    finally:
        main_mod.active_websockets.clear()
        main_mod.active_websockets.update(prev)
