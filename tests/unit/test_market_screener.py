import pytest
from unittest.mock import AsyncMock, MagicMock

from src.backend.services.market_screener import MarketScreener
from src.backend.services.binance_client import BinanceFuturesClient


@pytest.fixture
def mock_binance():
    client = MagicMock(spec=BinanceFuturesClient)
    # Generate 50 dummy klines: [open_time, open, high, low, close, volume, close_time, ...]
    dummy_klines = []
    base_price = 50000.0
    for i in range(50):
        price = base_price + (i * 10)
        dummy_klines.append([
            1700000000000 + (i * 900000),
            str(price - 5),
            str(price + 15),
            str(price - 10),
            str(price),
            "100.5",
            1700000000000 + ((i + 1) * 900000) - 1
        ])
    client.get_klines = AsyncMock(return_value=dummy_klines)
    return client


def test_session_info_calculation(mock_binance):
    screener = MarketScreener(mock_binance)
    session = screener.get_session_info()
    assert "utc_time" in session
    assert "wib_time" in session
    assert "active_session" in session
    assert isinstance(session["is_london"], bool)
    assert isinstance(session["is_asia"], bool)
    assert isinstance(session["is_new_york"], bool)


@pytest.mark.asyncio
async def test_screener_multi_asset_screening(mock_binance):
    screener = MarketScreener(mock_binance, watchlist=["BTCUSDT", "ETHUSDT"])
    report = await screener.screen_all()
    assert report["total_screened"] == 2
    assert len(report["items"]) == 2
    assert report["best_setup"] is not None
    assert "confluence_score" in report["best_setup"]
    assert "recommendation" in report["best_setup"]


def test_screener_flat_price_rsi_returns_neutral(mock_binance):
    screener = MarketScreener(mock_binance)
    flat_closes = [100.0] * 30
    rsi = screener._calculate_rsi(flat_closes, 14)
    assert rsi == 50.0  # Must be neutral 50, not 100.0


def test_screener_fvg_boundary_no_wrap_around(mock_binance):
    screener = MarketScreener(mock_binance)
    # Exactly 5 elements
    highs = [100.0, 101.0, 102.0, 103.0, 104.0]
    lows = [95.0, 96.0, 97.0, 98.0, 99.0]
    # Calling with len 5 should not crash or access negative wrap-around incorrectly
    fvg = screener._detect_fvg(highs, lows)
    assert isinstance(fvg, bool)


@pytest.mark.asyncio
async def test_screener_capital_gating_sub_300(mock_binance):
    """Verifies that BTCUSDT is capital-locked when equity < $300 (BR-014)."""
    screener = MarketScreener(mock_binance, watchlist=["BTCUSDT", "SOLUSDT"], btc_min_equity=300.0)
    report = await screener.screen_all(current_equity=100.0)
    assert report["current_equity"] == 100.0
    items_by_sym = {i["symbol"]: i for i in report["items"]}

    assert items_by_sym["BTCUSDT"]["capital_eligible"] is False
    assert "below $300 minimum threshold" in items_by_sym["BTCUSDT"]["capital_lock_reason"]
    assert items_by_sym["SOLUSDT"]["capital_eligible"] is True
    assert items_by_sym["SOLUSDT"]["capital_lock_reason"] is None


@pytest.mark.asyncio
async def test_screener_capital_gating_above_300(mock_binance):
    """Verifies that BTCUSDT is unlocked when equity >= $300 (BR-014)."""
    screener = MarketScreener(mock_binance, watchlist=["BTCUSDT", "SOLUSDT"], btc_min_equity=300.0)
    report = await screener.screen_all(current_equity=350.0)
    assert report["current_equity"] == 350.0
    items_by_sym = {i["symbol"]: i for i in report["items"]}

    assert items_by_sym["BTCUSDT"]["capital_eligible"] is True
    assert items_by_sym["BTCUSDT"]["capital_lock_reason"] is None
    assert items_by_sym["SOLUSDT"]["capital_eligible"] is True


@pytest.mark.asyncio
async def test_data_fetcher_switch_symbol():
    """Verifies DataFetcher dynamic symbol switching."""
    from src.backend.services.data_fetcher import DataFetcher
    from src.backend.core.events import EventBus

    bus = EventBus()
    fetcher = DataFetcher(binance_client=MagicMock(), event_bus=bus, symbol="BTCUSDT")
    assert fetcher.symbol == "BTCUSDT"

    fetcher.klines_buffer = [{"t": 12345, "c": 50000.0}]
    await fetcher.switch_symbol("SOLUSDT")

    assert fetcher.symbol == "SOLUSDT"
    assert len(fetcher.klines_buffer) == 0


def test_screener_scaled_atr_fallback(mock_binance):
    """Verifies that ATR fallback on <2 closes scales to 1% of coin price instead of static 10.0."""
    screener = MarketScreener(mock_binance)
    atr_xrp = screener._calculate_atr([0.55], [0.53], [0.54], period=14)
    assert atr_xrp == 0.54 * 0.01  # 0.0054, not 10.0!

    atr_empty = screener._calculate_atr([], [], [], period=14)
    assert atr_empty == 10.0


def test_data_fetcher_scaled_atr_fallback():
    """Verifies DataFetcher scaled ATR fallback."""
    from src.backend.services.data_fetcher import DataFetcher
    from src.backend.core.events import EventBus

    fetcher = DataFetcher(binance_client=MagicMock(), event_bus=EventBus(), symbol="DOGEUSDT")
    atr_doge = fetcher._calculate_atr([0.16], [0.14], [0.15], period=14)
    assert atr_doge == 0.15 * 0.01  # 0.0015, not 100.0!


