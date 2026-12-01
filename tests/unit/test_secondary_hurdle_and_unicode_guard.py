import os
import pytest
from unittest.mock import AsyncMock, MagicMock
from src.backend.services.market_screener import MarketScreener
from src.backend.services.data_fetcher import DataFetcher
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.reflection_agent import ReflectionAuditAgent
from src.backend.core.events import EventBus


@pytest.mark.asyncio
async def test_secondary_asset_hurdle_65_and_75_in_asia():
    """BR-024 / TR-030: Verifies secondary assets (BTC, ETH) require >= 65 in standard sessions and >= 75 in Asian session."""
    mock_client = MagicMock()
    mock_client.is_banned = MagicMock(return_value=False)
    screener = MarketScreener(binance_client=mock_client, watchlist=["ETHUSDT"])

    # 1. London session: ETH score 60 (< 65 hurdle) -> NOT actionable
    screener.get_session_info = MagicMock(return_value={"hour_utc": 14.0, "active_session": "LONDON"})
    screener.screen_symbol = AsyncMock(return_value={
        "symbol": "ETHUSDT",
        "confluence_score": 60,
        "capital_eligible": True,
        "bias": "LONG"
    })
    rep_london_low = await screener.screen_all(current_equity=3500.0)
    assert rep_london_low["actionable_setup_found"] is False

    # 2. Asian session (02:00 UTC): ETH score 70 (< 75 Asian secondary hurdle) -> NOT actionable
    screener.latest_report = None
    screener.get_session_info = MagicMock(return_value={"hour_utc": 2.0, "active_session": "ASIAN"})
    screener.screen_symbol = AsyncMock(return_value={
        "symbol": "ETHUSDT",
        "confluence_score": 70,
        "capital_eligible": True,
        "bias": "LONG"
    })
    rep_asia_low = await screener.screen_all(current_equity=3500.0)
    assert rep_asia_low["actionable_setup_found"] is False

    # 3. Asian session (02:00 UTC): ETH score 75 (>= 75 Asian secondary hurdle) -> Actionable
    screener.latest_report = None
    screener.screen_symbol = AsyncMock(return_value={
        "symbol": "ETHUSDT",
        "confluence_score": 75,
        "capital_eligible": True,
        "bias": "LONG"
    })
    rep_asia_high = await screener.screen_all(current_equity=3500.0)
    assert rep_asia_high["actionable_setup_found"] is True
    assert rep_asia_high["best_setup"]["symbol"] == "ETHUSDT"


@pytest.mark.asyncio
async def test_reflection_sanitizer_unicode_hyphen_and_external_timeframe():
    """TR-029 / TR-030: Verifies Unicode non-breaking hyphens (\u2011) and external 4H timeframe hallucinations are sanitized."""
    # Exact string from Trade #39 reflection #27 emitted by openai/gpt-oss-120b with \u2011
    toxic_unicode = (
        "Add a higher\u2011timeframe trend filter (e.g., 4\u2011hour EMA) to only initiate shorts "
        "in a downtrend and tighten stop\u2011loss or avoid counter\u2011trend shorts when macro is bullish."
    )
    sanitized = ReflectionAuditAgent.sanitize_strategy_adjustments(toxic_unicode)
    assert "BR-022" in sanitized
    assert "4-hour" not in sanitized.lower()
    assert "\u2011" not in sanitized

    # Verify hydrate_from_db also sanitizes strategy_adjustments
    mock_db = MagicMock()
    mock_db.get_unaudited_closed_trades = AsyncMock(return_value=[])
    mock_db.get_latest_reflections = AsyncMock(return_value=[{
        "id": 27,
        "trade_id": 39,
        "realized_pnl": -36.11,
        "strategy_adjustments": toxic_unicode
    }])
    agent = ReflectionAuditAgent(client=MagicMock(), db_service=mock_db)
    await agent.initialize_from_history()
    assert agent.last_reflection is not None
    assert "BR-022" in agent.last_reflection["strategy_adjustments"]
    assert "\u2011" not in agent.last_reflection["strategy_adjustments"]


@pytest.mark.asyncio
async def test_risk_agent_br024_allows_short_when_rsi_gte_70():
    """BR-024 / TR-030: Verifies RiskVetoAgent permits VOLATILE_SIDEWAYS short above EMA200 when RSI >= 70.0."""
    mock_client = MagicMock()
    mock_client.generate_json = AsyncMock(return_value={
        "decision": "APPROVED",
        "confidence": 0.85,
        "reason": "Momentum exhaustion confirmed at RSI 74 with valid R:R 2.0."
    })
    risk_agent = RiskVetoAgent(client=mock_client)

    # RSI = 74.0 (>= 70.0 exception) -> Must NOT be hard-vetoed by BR-024
    res_allowed = await risk_agent.evaluate_trade(
        symbol="SOLUSDT",
        action="SHORT",
        entry_price=150.0,
        stop_loss=153.0,
        take_profit=144.0,
        rr_ratio=2.0,
        total_equity=3500.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="VOLATILE_SIDEWAYS",
        setup_confluence={"ema_200_aligned": False, "rsi": 74.0}
    )
    assert res_allowed["decision"] == "APPROVED"

    # RSI = 58.0 (< 70.0) -> Must be HARD VETOED by BR-024
    res_vetoed = await risk_agent.evaluate_trade(
        symbol="SOLUSDT",
        action="SHORT",
        entry_price=150.0,
        stop_loss=153.0,
        take_profit=144.0,
        rr_ratio=2.0,
        total_equity=3500.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="VOLATILE_SIDEWAYS",
        setup_confluence={"ema_200_aligned": False, "rsi": 58.0}
    )
    assert res_vetoed["decision"] == "VETO"
    assert "BR-024" in res_vetoed["reason"]


def test_data_fetcher_latest_price_property():
    """TR-030: Verifies DataFetcher.latest_price returns latest candle close or 0.0 when empty."""
    fetcher = DataFetcher(binance_client=MagicMock(), event_bus=EventBus(), symbol="SOLUSDT")
    assert fetcher.latest_price == 0.0

    fetcher.klines_buffer.append({"t": 1000, "o": 148.0, "h": 151.0, "l": 147.5, "c": 150.25, "v": 500.0})
    assert fetcher.latest_price == 150.25


def test_terminal_workspace_isolated_margin_badge():
    """TR-023 / TR-030: Verifies TerminalWorkspace displays Isolated-Margin Safe (4% Max DD)."""
    ui_path = os.path.join("src", "frontend", "src", "components", "terminal-workspace.tsx")
    with open(ui_path, "r", encoding="utf-8") as f:
        content = f.read()
    assert "Isolated-Margin Safe (4% Max DD)" in content
    assert "Cross-Margin Safe" not in content
