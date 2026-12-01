import pytest
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

from src.backend.services.data_fetcher import DataFetcher
from src.backend.services.market_screener import MarketScreener
from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.core.events import EventBus


def _generate_mock_candle_buffer(base_price: float = 50000.0, count: int = 50):
    """Generates synthetic candle dictionary entries as stored in DataFetcher."""
    candles = []
    base_t = int(time.time() * 1000) - (count * 900000)
    for i in range(count):
        p = base_price + (i * 10.0)
        candles.append({
            "t": base_t + (i * 900000),
            "o": p - 5.0,
            "h": p + 15.0,
            "l": p - 10.0,
            "c": p,
            "v": 100.5,
            "T": base_t + ((i + 1) * 900000) - 1,
            "x": True
        })
    return candles


@pytest.fixture
def mock_client():
    client = MagicMock(spec=BinanceFuturesClient)
    client.testnet = True
    client.is_banned = MagicMock(return_value=False)
    client.get_klines = AsyncMock(return_value=[])
    client.get_funding_rate = AsyncMock(return_value=0.0001)
    return client


# -------------------------------------------------------------------------
# Test Cases for TR-034 / ADR-029
# -------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tr034_1_data_fetcher_combined_multistream_url_and_watchlist_buffers(mock_client):
    """TR-034.1: Verifies combined multi-stream URL generation and buffer tracking."""
    bus = EventBus()
    watchlist = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    fetcher = DataFetcher(
        binance_client=mock_client,
        event_bus=bus,
        symbol="BTCUSDT",
        interval="15m",
        watchlist=watchlist
    )

    assert fetcher.watchlist == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    assert "BTCUSDT" in fetcher.candle_buffers
    assert "ETHUSDT" in fetcher.candle_buffers
    assert "SOLUSDT" in fetcher.candle_buffers
    assert fetcher.get_candle_buffer("SOLUSDT") == []


@pytest.mark.asyncio
async def test_tr034_1_data_fetcher_handles_combined_stream_and_direct_stream_envelopes(mock_client):
    """TR-034.1: Verifies parsing of both combined stream (payload.data.k) and legacy direct stream (payload.k)."""
    bus = EventBus()
    fetcher = DataFetcher(
        binance_client=mock_client,
        event_bus=bus,
        symbol="BTCUSDT",
        interval="15m",
        watchlist=["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    )

    # 1. Combined stream message for secondary symbol (ETHUSDT)
    combined_msg = (
        '{"stream": "ethusdt@kline_15m", '
        '"data": {"e": "kline", "E": 1700000000000, "s": "ETHUSDT", '
        '"k": {"t": 1700000000000, "T": 1700000899999, "s": "ETHUSDT", "i": "15m", '
        '"o": "2500.0", "c": "2510.0", "h": "2520.0", "l": "2495.0", "v": "500.0", "x": true}}}'
    )
    await fetcher._handle_ws_message(combined_msg)

    eth_buf = fetcher.get_candle_buffer("ETHUSDT")
    assert len(eth_buf) == 1
    assert eth_buf[0]["c"] == 2510.0
    # Active symbol buffer should remain untouched
    assert len(fetcher.klines_buffer) == 0

    # 2. Combined stream message for active symbol (BTCUSDT)
    btc_combined_msg = (
        '{"stream": "btcusdt@kline_15m", '
        '"data": {"e": "kline", "E": 1700000000000, "s": "BTCUSDT", '
        '"k": {"t": 1700000000000, "T": 1700000899999, "s": "BTCUSDT", "i": "15m", '
        '"o": "80000.0", "c": "80150.0", "h": "80200.0", "l": "79900.0", "v": "10.0", "x": true}}}'
    )
    await fetcher._handle_ws_message(btc_combined_msg)

    btc_buf = fetcher.get_candle_buffer("BTCUSDT")
    assert len(btc_buf) >= 1
    assert fetcher.latest_price == 80150.0

    # 3. Legacy direct stream message (payload.k without outer stream wrapper)
    direct_msg = (
        '{"e": "kline", "E": 1700000900000, "s": "BTCUSDT", '
        '"k": {"t": 1700000900000, "T": 1700001799999, "s": "BTCUSDT", "i": "15m", '
        '"o": "80150.0", "c": "80300.0", "h": "80350.0", "l": "80100.0", "v": "12.0", "x": false}}'
    )
    await fetcher._handle_ws_message(direct_msg)
    assert fetcher.latest_price == 80300.0


@pytest.mark.asyncio
async def test_tr034_2_market_screener_reads_directly_from_data_fetcher_with_zero_rest_calls(mock_client):
    """TR-034.2: Verifies that when DataFetcher has candle buffers, MarketScreener performs 0 REST calls."""
    bus = EventBus()
    fetcher = DataFetcher(
        binance_client=mock_client,
        event_bus=bus,
        symbol="BTCUSDT",
        watchlist=["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    )

    # Populate DataFetcher in-memory buffers
    fetcher.candle_buffers["BTCUSDT"] = _generate_mock_candle_buffer(base_price=80000.0, count=50)
    fetcher.klines_buffer = list(fetcher.candle_buffers["BTCUSDT"])
    fetcher.candle_buffers["ETHUSDT"] = _generate_mock_candle_buffer(base_price=2500.0, count=50)
    fetcher.candle_buffers["SOLUSDT"] = _generate_mock_candle_buffer(base_price=150.0, count=50)

    screener = MarketScreener(
        binance_client=mock_client,
        watchlist=["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        data_fetcher=fetcher
    )

    # Execute full screening cycle
    report = await screener.screen_all(current_equity=3500.0)

    # CRITICAL: Client REST method get_klines must NEVER have been called!
    assert mock_client.get_klines.await_count == 0
    assert report["total_screened"] == 3
    assert len(report["items"]) == 3
    assert report["best_setup"] is not None
    assert report["best_setup"]["price"] > 0


@pytest.mark.asyncio
async def test_tr034_2_market_screener_caches_candles_in_local_candle_store(mock_client):
    """TR-034.2: Verifies that candles fetched via REST are cached into candle_store and reused on subsequent passes."""
    dummy_raw_klines = []
    base_price = 150.0
    for i in range(50):
        dummy_raw_klines.append([
            1700000000000 + (i * 900000),
            str(base_price - 1.0),
            str(base_price + 2.0),
            str(base_price - 2.0),
            str(base_price + (i * 0.5)),
            "50.0",
            1700000000000 + ((i + 1) * 900000) - 1
        ])
    mock_client.get_klines = AsyncMock(return_value=dummy_raw_klines)

    # Screener without DataFetcher (cold start fallback)
    screener = MarketScreener(
        binance_client=mock_client,
        watchlist=["SOLUSDT"],
        data_fetcher=None
    )

    # Pass 1: Fetches via REST and caches into candle_store
    item1 = await screener.screen_symbol("SOLUSDT", current_equity=3500.0)
    assert item1 is not None
    assert mock_client.get_klines.await_count == 1
    assert "SOLUSDT" in screener.candle_store
    assert len(screener.candle_store["SOLUSDT"]) == 50

    # Pass 2: Re-screens SOLUSDT — must read from candle_store with 0 additional REST calls
    item2 = await screener.screen_symbol("SOLUSDT", current_equity=3500.0)
    assert item2 is not None
    assert mock_client.get_klines.await_count == 1  # Unchanged!


@pytest.mark.asyncio
async def test_tr034_3_market_screener_safe_fallback_during_binance_rate_limit_ban(mock_client):
    """TR-034.3: Verifies that when client is banned, screen_all returns safe fallback report with 0 REST calls."""
    mock_client.is_banned = MagicMock(return_value=True)

    screener = MarketScreener(
        binance_client=mock_client,
        watchlist=["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        data_fetcher=None
    )

    report = await screener.screen_all(current_equity=100.0)
    assert report is not None
    assert report["actionable_setup_found"] is False
    assert report["total_screened"] == 3
    # REST call strictly skipped during ban
    assert mock_client.get_klines.await_count == 0


@pytest.mark.asyncio
async def test_tr034_4_market_screener_60s_cache_ttl_prevents_re_screening(mock_client):
    """TR-034.4: Verifies that consecutive screen_all calls within 60s return cached latest_report instantly."""
    dummy_klines = [
        [1700000000000 + (i * 900000), "100", "105", "95", "102", "100", 1700000899999]
        for i in range(50)
    ]
    mock_client.get_klines = AsyncMock(return_value=dummy_klines)

    screener = MarketScreener(
        binance_client=mock_client,
        watchlist=["SOLUSDT"],
        data_fetcher=None,
        report_ttl_seconds=60.0
    )

    # First call runs screening
    rep1 = await screener.screen_all(current_equity=3500.0)
    assert mock_client.get_klines.await_count == 1

    # Second call 1 second later must return identical cached report without calling get_klines
    rep2 = await screener.screen_all(current_equity=3500.0)
    assert rep2 is rep1
    assert mock_client.get_klines.await_count == 1  # Still 1!


@pytest.mark.asyncio
async def test_tr034_1_switch_symbol_restores_buffer_from_watchlist_store(mock_client):
    """TR-034.1: Verifies switch_symbol restores buffer from multi-symbol store if available."""
    bus = EventBus()
    fetcher = DataFetcher(
        binance_client=mock_client,
        event_bus=bus,
        symbol="BTCUSDT",
        watchlist=["BTCUSDT", "SOLUSDT"]
    )
    # Pre-populate SOLUSDT in multi-symbol store
    fetcher.candle_buffers["SOLUSDT"] = _generate_mock_candle_buffer(base_price=160.0, count=40)

    # Switch active focus to SOLUSDT
    await fetcher.switch_symbol("SOLUSDT")
    assert fetcher.symbol == "SOLUSDT"
    assert len(fetcher.klines_buffer) == 40
    assert fetcher.latest_price > 0
