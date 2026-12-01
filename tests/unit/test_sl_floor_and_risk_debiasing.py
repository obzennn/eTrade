import pytest
from unittest.mock import AsyncMock, MagicMock
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.coordinator import AgentCouncilCoordinator
from src.backend.core.events import EventBus

@pytest.mark.asyncio
async def test_quant_agent_tr028_sl_padding_btc():
    """Verifies Quant Agent SL calculation incorporates TR-028 padding and meets >= 1.5% floor."""
    mock_client = MagicMock()
    mock_client.generate_json = AsyncMock(return_value={
        "action": "SHORT",
        "entry_price": 81762.7,
        "stop_loss": 82000.0,  # Unsafe close stop
        "take_profit": 79000.0,
        "confidence": 0.8,
        "reasoning": "Bearish setup test"
    })
    agent = QuantStrategyAgent(client=mock_client)

    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=81762.7,
        ema_200=82000.0,
        rsi=45.0,
        volume=100.0,
        vol_sma=90.0,
        atr=300.0,  # 2 * 300 = 600 < 81762.7 * 0.015 (~1226.44) -> floor triggers
        macro_regime="BEARISH"
    )

    entry = res["entry_price"]
    sl = res["stop_loss"]
    sl_dist_pct = abs(sl - entry) / entry
    assert sl_dist_pct >= 0.015, f"Expected SL distance >= 1.5%, got {sl_dist_pct*100:.4f}%"

@pytest.mark.asyncio
async def test_risk_agent_tr028_epsilon_tolerance():
    """Verifies that floating-point truncation (1.499999%) is not falsely vetoed by BR-022."""
    mock_client = MagicMock()
    mock_client.generate_json = AsyncMock(return_value={
        "decision": "APPROVED",
        "reason": "Test risk approval"
    })
    risk_agent = RiskVetoAgent(client=mock_client, min_sl_pct=0.015)

    # 81762.7 entry with 82989.14 SL produces 1226.44 / 81762.7 = 0.01499999388...
    res = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="SHORT",
        entry_price=81762.7,
        stop_loss=82989.14,
        take_profit=79309.82,
        rr_ratio=2.0,
        total_equity=3500.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BEARISH"
    )

    assert "HARD VETO (BR-022)" not in res.get("reason", "")
    assert res["decision"] == "APPROVED"

@pytest.mark.asyncio
async def test_risk_agent_tr028_genuine_violation_still_vetoed():
    """Verifies that a genuine SL floor violation (< 1.49%) is still strictly vetoed."""
    mock_client = MagicMock()
    risk_agent = RiskVetoAgent(client=mock_client, min_sl_pct=0.015)

    # 1.0% distance (clearly below 1.5% floor)
    res = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="SHORT",
        entry_price=80000.0,
        stop_loss=80800.0,  # 800 / 80000 = 1.0%
        take_profit=78000.0,
        rr_ratio=2.0,
        total_equity=3500.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BEARISH"
    )

    assert res["decision"] == "VETO"
    assert "HARD VETO (BR-022)" in res["reason"]

@pytest.mark.asyncio
async def test_risk_agent_deterministic_ignores_toxic_external_timeframe_memory():
    """Verifies that deterministic RiskVetoAgent approves valid 15m setup regardless of toxic 4h retrospective text (0 LLM calls)."""
    mock_client = MagicMock()
    mock_client.generate_json = AsyncMock()
    risk_agent = RiskVetoAgent(client=mock_client, min_sl_pct=0.015)

    res = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="SHORT",
        entry_price=81762.7,
        stop_loss=83000.0,
        take_profit=79000.0,
        rr_ratio=2.0,
        total_equity=3500.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BEARISH",
        retrospective_context="Trade #37: require 4-hour EMA crossover",
        quant_reasoning="Short setup under EMA200 with confirmed FVG",
        setup_confluence={"atr_buffered": True, "fvg_detected": True}
    )

    assert res["decision"] == "APPROVED"
    assert mock_client.generate_json.await_count == 0
