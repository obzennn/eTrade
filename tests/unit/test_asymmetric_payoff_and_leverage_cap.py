import pytest
from unittest.mock import AsyncMock, MagicMock
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.quant_agent import QuantStrategyAgent


@pytest.fixture
def mock_ollama_client():
    client = MagicMock()
    client.generate_json = AsyncMock(return_value={"decision": "APPROVED", "reason": "Passed contextual check"})
    return client


@pytest.mark.asyncio
async def test_risk_agent_strict_5x_leverage_cap(mock_ollama_client):
    """Verifies BR-022: Adaptive leverage strictly caps at 5x even on tight stop loss."""
    agent = RiskVetoAgent(
        mock_ollama_client,
        risk_per_trade_pct=0.015,
        max_daily_drawdown_pct=0.04,
        min_rr_ratio=2.0,
        leverage=5,
        dynamic_leverage_enabled=True,
        min_leverage=2,
        max_leverage=5,
        min_sl_pct=0.015,
        max_risk_usdt=35.0
    )

    # 1.5% SL distance: raw_leverage = round(0.075 / 0.015) = 5
    res = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=80000.0,
        stop_loss=78800.0,  # 1200 / 80000 = 1.5%
        take_profit=82400.0,  # 2400 / 1200 = 2.0 RR
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )

    assert res["decision"] == "APPROVED"
    assert res["recommended_leverage"] == 5
    assert res["recommended_leverage"] <= 5


@pytest.mark.asyncio
async def test_risk_agent_veto_on_sub_1_5pct_stop_loss(mock_ollama_client):
    """Verifies BR-022: Stops tighter than 1.5% are unconditionally vetoed to prevent wick stop-outs."""
    agent = RiskVetoAgent(
        mock_ollama_client,
        min_sl_pct=0.015
    )

    # 0.9% SL distance (typical 8x failure trade)
    res = await agent.evaluate_trade(
        symbol="SOLUSDT",
        action="SHORT",
        entry_price=118.0,
        stop_loss=119.06,  # 1.06 / 118 = 0.898% (< 1.5%)
        take_profit=115.0,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BEARISH"
    )

    assert res["decision"] == "VETO"
    assert "BR-022" in res["reason"]
    assert "below mandatory safety floor" in res["reason"]
    assert res["recommended_qty"] == 0.0


@pytest.mark.asyncio
async def test_risk_agent_dollar_risk_capping_35_usdt(mock_ollama_client):
    """Verifies BR-023: Absolute dollar risk is capped at $35.00 even on high equity accounts."""
    agent = RiskVetoAgent(
        mock_ollama_client,
        risk_per_trade_pct=0.015,  # On $3,600, 1.5% would normally be $54.00
        min_sl_pct=0.015,
        max_risk_usdt=35.0,
        asian_session_defense_enabled=False
    )

    # 2.0% SL distance ($2.00 on $100.0)
    entry = 100.0
    sl = 98.0
    sl_dist = 2.0
    tp = 104.0

    res = await agent.evaluate_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=entry,
        stop_loss=sl,
        take_profit=tp,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )

    assert res["decision"] == "APPROVED"
    qty = res["recommended_qty"]
    # With max_risk_usdt = 35.0, qty should be 35.0 / 2.0 = 17.5 SOL (not 54.0 / 2.0 = 27.0 SOL)
    assert qty == 17.5
    effective_dollar_risk = qty * sl_dist
    assert effective_dollar_risk <= 35.01


@pytest.mark.asyncio
async def test_risk_agent_micro_capital_unaffected(mock_ollama_client):
    """Verifies BR-023: Micro capital accounts ($100) are unaffected by the $35 cap and trade at $1.50."""
    agent = RiskVetoAgent(
        mock_ollama_client,
        risk_per_trade_pct=0.015,
        min_sl_pct=0.015,
        max_risk_usdt=35.0,
        asian_session_defense_enabled=False
    )

    entry = 100.0
    sl = 98.0
    sl_dist = 2.0

    res = await agent.evaluate_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=entry,
        stop_loss=sl,
        take_profit=104.0,
        rr_ratio=2.0,
        total_equity=100.0,  # $100 modal
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )

    assert res["decision"] == "APPROVED"
    # Risk is $100 * 0.015 = $1.50; raw qty 0.75 floored to 0.1 SOL step (TR-025 / ADJ-02) -> 0.7 SOL ($1.40 risk, below $35 cap)
    assert res["recommended_qty"] == 0.7


@pytest.mark.asyncio
async def test_quant_agent_enforces_1_5pct_minimum_sl_floor():
    """Verifies BR-022: QuantStrategyAgent clamps AI drafted SL to at least 1.5% distance and TP to 2x."""
    client = MagicMock()
    # LLM hallucinates a tight 0.5% stop loss
    client.generate_json = AsyncMock(return_value={
        "action": "LONG",
        "entry_price": 100.0,
        "stop_loss": 99.5,  # Only 0.5% SL!
        "take_profit": 101.0,
        "confidence": 0.85,
        "reasoning": "Tight entry test"
    })

    agent = QuantStrategyAgent(client)
    res = await agent.analyze_setup(
        symbol="SOLUSDT",
        price=100.0,
        ema_200=95.0,
        rsi=50.0,
        volume=1000.0,
        vol_sma=800.0,
        atr=0.5,
        macro_regime="BULLISH"
    )

    assert res["action"] == "LONG"
    # min_sl_dist = max(0.5 * 2.0, 100.0 * 0.015) = max(1.0, 1.5) = 1.5
    assert res["stop_loss"] <= 98.5  # At least 1.5% below entry 100.0
    sl_dist = 100.0 - res["stop_loss"]
    assert sl_dist >= 1.5
    # TP must be clamped to at least 2.0x SL distance
    assert res["take_profit"] >= (100.0 + 2.0 * sl_dist)
    assert res["rr_ratio"] >= 2.0
