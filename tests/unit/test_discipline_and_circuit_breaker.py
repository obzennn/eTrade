import pytest
import time
from unittest.mock import MagicMock, AsyncMock
from src.backend.agents.llm_client import LLMClient
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.services.db_service import DBService

@pytest.mark.asyncio
async def test_consecutive_loss_circuit_breaker():
    """Verify that RiskVetoAgent triggers Hard VETO when >= 2 consecutive losses occurred recently."""
    mock_ollama = MagicMock(spec=LLMClient)
    risk_agent = RiskVetoAgent(
        client=mock_ollama,
        risk_per_trade_pct=0.0035,
        max_daily_drawdown_pct=0.03,
        min_rr_ratio=2.0
    )

    # Case 1: 2 consecutive losses occurred 15 minutes ago (900 seconds < 7200)
    res = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=65000.0,
        stop_loss=64000.0,
        take_profit=67000.0,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BULLISH",
        consecutive_losses=2,
        time_since_last_loss=900.0
    )
    assert res["decision"] == "VETO"
    assert "circuit breaker" in res["reason"].lower()

    # Case 2: 2 consecutive losses occurred 3 hours ago (10800 seconds > 7200) -> allowed
    mock_ollama.generate_json = AsyncMock(return_value={"decision": "APPROVED", "reason": "Safe entry"})
    res_allowed = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=65000.0,
        stop_loss=64000.0,
        take_profit=67000.0,
        rr_ratio=2.0,
        total_equity=3600.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BULLISH",
        consecutive_losses=2,
        time_since_last_loss=10800.0
    )
    assert res_allowed["decision"] == "APPROVED"


@pytest.mark.asyncio
async def test_anti_exhaustion_momentum_guards():
    """Verify QuantStrategyAgent rejects buying tops (RSI >= 68) and selling bottoms (RSI <= 32)."""
    mock_ollama = MagicMock(spec=LLMClient)
    quant_agent = QuantStrategyAgent(client=mock_ollama)

    # 1. LLM proposes LONG but RSI is 72.0 (Overbought top)
    mock_ollama.generate_json = AsyncMock(return_value={
        "action": "LONG",
        "entry_price": 79400.0,
        "stop_loss": 79000.0,
        "take_profit": 80200.0,
        "rr_ratio": 2.0,
        "confidence": 0.8
    })
    res_long = await quant_agent.analyze_setup(
        symbol="BTCUSDT",
        price=79400.0,
        ema_200=78000.0,
        rsi=72.0,
        volume=1000.0,
        vol_sma=800.0,
        atr=300.0
    )
    assert res_long["action"] == "NEUTRAL"
    assert "overbought" in res_long["reasoning"].lower()

    # 2. LLM proposes SHORT but RSI is 28.0 (Oversold bottom)
    mock_ollama.generate_json = AsyncMock(return_value={
        "action": "SHORT",
        "entry_price": 78200.0,
        "stop_loss": 78600.0,
        "take_profit": 77400.0,
        "rr_ratio": 2.0,
        "confidence": 0.8
    })
    res_short = await quant_agent.analyze_setup(
        symbol="BTCUSDT",
        price=78200.0,
        ema_200=79000.0,
        rsi=28.0,
        volume=1000.0,
        vol_sma=800.0,
        atr=300.0
    )
    assert res_short["action"] == "NEUTRAL"
    assert "oversold" in res_short["reasoning"].lower()


@pytest.mark.asyncio
async def test_db_get_recent_consecutive_losses(tmp_path):
    """Verify DBService accurately computes consecutive losses backwards from most recent trade."""
    db_file = str(tmp_path / "test_losses.db")
    DBService._instance = None
    db = DBService(db_path=db_file)

    # Trade 1: Win
    t1 = await db.record_trade_entry("BTCUSDT", "LONG", 60000.0, 0.01, 59000.0, 62000.0)
    await db.record_trade_exit(t1, 62000.0, realized_pnl=20.0)

    # Trade 2: Loss
    t2 = await db.record_trade_entry("BTCUSDT", "LONG", 62000.0, 0.01, 61000.0, 64000.0)
    await db.record_trade_exit(t2, 61000.0, realized_pnl=-10.0)

    # Trade 3: Loss
    t3 = await db.record_trade_entry("BTCUSDT", "SHORT", 61000.0, 0.01, 62000.0, 59000.0)
    await db.record_trade_exit(t3, 62000.0, realized_pnl=-15.0)

    info = await db.get_recent_consecutive_losses()
    assert info["consecutive_losses"] == 2
    assert info["last_loss_time"] is not None
    assert info["last_closed_time"] is not None
