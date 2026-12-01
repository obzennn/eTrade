import pytest
from unittest.mock import MagicMock, AsyncMock
from src.backend.agents.llm_client import LLMClient
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.services.market_screener import MarketScreener
from src.backend.services.binance_client import BinanceFuturesClient


@pytest.mark.asyncio
async def test_br020_quant_rejects_short_in_bullish_regime():
    """BR-020: QuantStrategyAgent must reject counter-trend SHORT in macro BULLISH regime when price >= EMA200 and RSI < 75."""
    mock_ollama = MagicMock(spec=LLMClient)
    mock_ollama.generate_json = AsyncMock(return_value={
        "action": "SHORT",
        "entry_price": 60000.0,
        "stop_loss": 60600.0,
        "take_profit": 58800.0,
        "rr_ratio": 2.0,
        "confidence": 0.75,
        "reasoning": "Bearish rejection candle"
    })
    agent = QuantStrategyAgent(client=mock_ollama)

    # Price 60,000 >= EMA200 58,000, RSI 55.0 (< 75), Regime BULLISH -> Must be rejected to NEUTRAL
    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=60000.0,
        ema_200=58000.0,
        rsi=55.0,
        volume=1000.0,
        vol_sma=800.0,
        atr=300.0,
        macro_regime="BULLISH"
    )

    assert res["action"] == "NEUTRAL"
    assert "BR-020" in res["reasoning"] or "counter-trend short" in res["reasoning"].lower()


@pytest.mark.asyncio
async def test_br020_quant_allows_short_on_extreme_exhaustion():
    """BR-020: QuantStrategyAgent permits SHORT in BULLISH regime only upon extreme exhaustion (RSI >= 75.0)."""
    mock_ollama = MagicMock(spec=LLMClient)
    mock_ollama.generate_json = AsyncMock(return_value={
        "action": "SHORT",
        "entry_price": 60000.0,
        "stop_loss": 60600.0,
        "take_profit": 58800.0,
        "rr_ratio": 2.0,
        "confidence": 0.85,
        "reasoning": "Extreme blow-off top exhaustion"
    })
    agent = QuantStrategyAgent(client=mock_ollama)

    # Price 60,000 >= EMA200 58,000, RSI 78.0 (>= 75.0) -> Allowed
    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=60000.0,
        ema_200=58000.0,
        rsi=78.0,
        volume=1000.0,
        vol_sma=800.0,
        atr=300.0,
        macro_regime="BULLISH"
    )

    assert res["action"] == "SHORT"
    assert res["rr_ratio"] >= 2.0


@pytest.mark.asyncio
async def test_br020_risk_veto_hard_rule():
    """BR-020: RiskVetoAgent must issue HARD VETO if action directly contradicts dominant macro regime."""
    mock_ollama = MagicMock(spec=LLMClient)
    risk_agent = RiskVetoAgent(
        client=mock_ollama,
        risk_per_trade_pct=0.015,
        macro_directional_lock_enabled=True
    )

    # 1. SHORT in BULLISH regime -> HARD VETO
    res_short = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="SHORT",
        entry_price=60000.0,
        stop_loss=60600.0,
        take_profit=58800.0,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res_short["decision"] == "VETO"
    assert "BR-020" in res_short["reason"]

    # 2. LONG in BEARISH regime -> HARD VETO
    res_long = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=60000.0,
        stop_loss=59400.0,
        take_profit=61200.0,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BEARISH"
    )
    assert res_long["decision"] == "VETO"
    assert "BR-020" in res_long["reason"]


@pytest.mark.asyncio
async def test_br021_asian_session_risk_throttling():
    """BR-021: RiskVetoAgent must scale down risk allocation by 50% during Asian session (00:00 - 06:00 UTC)."""
    mock_ollama = MagicMock(spec=LLMClient)
    mock_ollama.generate_json = AsyncMock(return_value={"decision": "APPROVED", "reason": "Passed risk appraisal"})

    risk_agent = RiskVetoAgent(
        client=mock_ollama,
        risk_per_trade_pct=0.015,
        asian_session_defense_enabled=True,
        asian_session_risk_multiplier=0.5
    )

    # Non-Asian session (is_asia=False)
    res_normal = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,  # sl_dist = 1000
        take_profit=62000.0,
        rr_ratio=2.0,
        total_equity=3600.0,  # risk 1.5% = $54 -> qty = 0.054 BTC
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BULLISH",
        is_asia=False
    )
    assert res_normal["decision"] == "APPROVED"
    qty_normal = res_normal["recommended_qty"]

    # Asian session (is_asia=True): 50% risk throttling -> risk 0.75% = $27 -> qty = 0.027 BTC
    res_asia = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        take_profit=62000.0,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BULLISH",
        is_asia=True
    )
    assert res_asia["decision"] == "APPROVED"
    qty_asia = res_asia["recommended_qty"]

    # Qty in Asian session must be approximately half of normal
    assert qty_asia < qty_normal
    assert abs(qty_asia - (qty_normal * 0.5)) < 0.002


@pytest.mark.asyncio
async def test_br021_screener_elevates_confluence_in_asian_session():
    """BR-021: MarketScreener requires confluence score >= 60 during Asian session instead of standard 40."""
    mock_client = MagicMock(spec=BinanceFuturesClient)
    mock_client.is_banned = MagicMock(return_value=False)
    screener = MarketScreener(
        binance_client=mock_client,
        asian_session_defense_enabled=True,
        asian_session_confluence_min=60.0
    )

    # Mock screen_symbol to return SOLUSDT candidate with score 45 (actionable >= 40 normally, rejected < 60 in Asian session)
    candidate_45 = {
        "symbol": "SOLUSDT",
        "current_price": 150.0,
        "confluence_score": 45,
        "capital_eligible": True
    }
    screener.screen_symbol = AsyncMock(return_value=candidate_45)

    # Case 1: Asian Session (hour_utc = 3.0) -> Score 45 < 60 -> Not actionable
    screener.get_session_info = MagicMock(return_value={"hour_utc": 3.0, "active_session": "ASIAN SESSION"})
    report_asia = await screener.screen_all(current_equity=3600.0)
    assert not report_asia["actionable_setup_found"]

    # Case 2: London Session (hour_utc = 14.0) -> Score 45 >= 40 -> Actionable
    screener.get_session_info = MagicMock(return_value={"hour_utc": 14.0, "active_session": "LONDON SESSION"})
    report_london = await screener.screen_all(current_equity=3600.0)
    assert report_london["actionable_setup_found"]
