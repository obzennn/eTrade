import math
import pytest
from unittest.mock import AsyncMock, MagicMock

from src.backend.agents.llm_client import LLMClient
from src.backend.agents.macro_agent import MacroSentimentAgent
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.sniper_agent import ExecutionSniperAgent


@pytest.fixture
def mock_ollama():
    mock = MagicMock(spec=LLMClient)
    mock.generate_json = AsyncMock(return_value=None)  # triggers algorithmic fallback
    return mock


@pytest.mark.asyncio
async def test_macro_agent_fallback_bullish(mock_ollama):
    agent = MacroSentimentAgent(mock_ollama)
    res = await agent.evaluate_regime(
        symbol="BTCUSDT",
        price_24h_change_pct=2.5,
        funding_rate=0.0004
    )
    assert res["regime"] == "BULLISH"
    assert res["sentiment_score"] > 0


@pytest.mark.asyncio
async def test_quant_agent_fallback_long(mock_ollama):
    agent = QuantStrategyAgent(mock_ollama)
    # Price > EMA200, healthy RSI, high volume -> LONG
    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=62000.0,
        rsi=48.0,
        volume=2500.0,
        vol_sma=1500.0,
        atr=500.0,
        macro_regime="BULLISH"
    )
    assert res["action"] == "LONG"
    assert res["rr_ratio"] >= 2.0
    assert res["stop_loss"] < 65000.0
    assert res["take_profit"] > 65000.0


@pytest.mark.asyncio
async def test_risk_agent_killswitch_enforcement_br_002(mock_ollama):
    """BR-002: Maximum daily drawdown killswitch at 3.0%."""
    agent = RiskVetoAgent(mock_ollama, max_daily_drawdown_pct=0.03)
    res = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=65000.0,
        stop_loss=64000.0,
        take_profit=67000.0,
        rr_ratio=2.0,
        total_equity=10000.0,
        daily_drawdown_pct=0.035,  # 3.5% exceeds 3.0% limit
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res["decision"] == "VETO"
    assert "Daily drawdown" in res["reason"]
    assert res["recommended_qty"] == 0.0


@pytest.mark.asyncio
async def test_risk_agent_min_rr_ratio_br_003(mock_ollama):
    """BR-003: Strict minimum Risk-to-Reward ratio of 1:2."""
    agent = RiskVetoAgent(mock_ollama, min_rr_ratio=2.0)
    res = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=65000.0,
        stop_loss=64500.0,
        take_profit=65500.0,
        rr_ratio=1.0,  # Below 2.0
        total_equity=10000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res["decision"] == "VETO"
    assert "below mandatory minimum" in res["reason"]


@pytest.mark.asyncio
async def test_risk_agent_position_sizing_br_004(mock_ollama):
    """BR-004: Volatility-adjusted 1% equity risk sizing."""
    agent = RiskVetoAgent(mock_ollama, risk_per_trade_pct=0.01, asian_session_defense_enabled=False)
    # Equity = 10,000 -> 1% risk = 100 USDT
    # Entry = 50,000, SL = 49,000 -> Dist = 1,000
    # Expected Qty = 100 / 1000 = 0.1 BTC
    res = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=50000.0,
        stop_loss=49000.0,
        take_profit=52000.0,
        rr_ratio=2.0,
        total_equity=10000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res["decision"] == "APPROVED"
    assert abs(res["recommended_qty"] - 0.1) < 0.001


@pytest.mark.asyncio
async def test_risk_agent_margin_capping_br_008(mock_ollama):
    """BR-008: Dynamic Margin Capping prevents -2019 Margin is insufficient when SL is tight (static leverage mode)."""
    # Equity = 3,682.76, Entry = 80,000, Tight SL = 79,900 (Dist = 100)
    # Unconstrained 1% risk: 36.82 / 100 = 0.3682 BTC (Notional = $29,456, Requires $5,891 margin at 5x!)
    # Constrained by 50% max margin allocation: 3682.76 * 0.50 * 5 / 80000 = 0.115 BTC
    agent = RiskVetoAgent(mock_ollama, risk_per_trade_pct=0.01, leverage=5, max_margin_usage_pct=0.50, dynamic_leverage_enabled=False)
    res = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="SHORT",
        entry_price=80000.0,
        stop_loss=80100.0,
        take_profit=79800.0,
        rr_ratio=2.0,
        total_equity=3682.76,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BEARISH"
    )
    assert res["decision"] == "APPROVED"
    # Must be capped below 0.12 BTC to respect 50% margin requirement
    assert res["recommended_qty"] <= 0.116
    assert res["recommended_qty"] >= 0.001


@pytest.mark.asyncio
async def test_risk_agent_dynamic_adaptive_leverage(mock_ollama):
    """Dynamic Adaptive Safe Leverage: adjusts between 2x and 10x based on Stop Loss distance."""
    agent = RiskVetoAgent(
        mock_ollama,
        risk_per_trade_pct=0.0028,
        dynamic_leverage_enabled=True,
        min_leverage=2,
        max_leverage=10,
        leverage_safety_buffer=0.075
    )
    # Scenario A: Wide Stop Loss (e.g. 5% distance) -> Leverage should scale down towards min_leverage
    # Entry = 1000, SL = 950 (dist = 50 -> 5%) -> raw_lev = round(0.075 / 0.05) = 2x
    res_wide = await agent.evaluate_trade(
        symbol="ETHUSDT",
        action="LONG",
        entry_price=1000.0,
        stop_loss=950.0,
        take_profit=1100.0,
        rr_ratio=2.0,
        total_equity=3660.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res_wide["decision"] == "APPROVED"
    assert res_wide["recommended_leverage"] == 2

    # Scenario B: Tight Stop Loss (e.g. 0.75% distance) -> Leverage safe at max_leverage (10x)
    # Entry = 1000, SL = 992.5 (dist = 7.5 -> 0.75%) -> raw_lev = round(0.075 / 0.0075) = 10x
    res_tight = await agent.evaluate_trade(
        symbol="ETHUSDT",
        action="LONG",
        entry_price=1000.0,
        stop_loss=992.5,
        take_profit=1015.0,
        rr_ratio=2.0,
        total_equity=3660.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res_tight["decision"] == "APPROVED"
    assert res_tight["recommended_leverage"] == 10

    # Scenario C: Normal Stop Loss (e.g. 1.8% distance) -> Leverage adapts dynamically (~4x)
    # Entry = 1000, SL = 982 (dist = 18 -> 1.8%) -> raw_lev = round(0.075 / 0.018) = 4x
    res_normal = await agent.evaluate_trade(
        symbol="ETHUSDT",
        action="LONG",
        entry_price=1000.0,
        stop_loss=982.0,
        take_profit=1036.0,
        rr_ratio=2.0,
        total_equity=3660.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res_normal["decision"] == "APPROVED"
    assert res_normal["recommended_leverage"] == 4


@pytest.mark.asyncio
async def test_risk_agent_dynamic_capital_proportional_risk(mock_ollama):
    """Dynamic Capital Risk: 0.28% of total equity targets ~$10 loss on $3,660 capital and scales proportionally."""
    agent = RiskVetoAgent(mock_ollama, risk_per_trade_pct=0.0028, asian_session_defense_enabled=False)

    # 1. On ~$3,660 equity: risk amount = 3660 * 0.0028 = $10.24
    # Entry = 750, SL = 740 -> Dist = 10
    # Expected Qty = 10.248 / 10 = ~1.0248 BNB
    res1 = await agent.evaluate_trade(
        symbol="BNBUSDT",
        action="LONG",
        entry_price=750.0,
        stop_loss=740.0,
        take_profit=770.0,
        rr_ratio=2.0,
        total_equity=3660.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res1["decision"] == "APPROVED"
    expected_qty_1 = round(math.floor(round(((3660.0 * 0.0028) / 10.0) / 0.01, 6)) * 0.01, 2)
    assert abs(res1["recommended_qty"] - expected_qty_1) < 0.001
    # Verify exact dollar risk at SL is ~$10.25
    actual_loss_at_sl_1 = res1["recommended_qty"] * 10.0
    assert 10.0 <= actual_loss_at_sl_1 <= 10.5

    # 2. On smaller equity ($1,000): risk amount = $2.80 (scales down safely)
    res2 = await agent.evaluate_trade(
        symbol="BNBUSDT",
        action="LONG",
        entry_price=750.0,
        stop_loss=740.0,
        take_profit=770.0,
        rr_ratio=2.0,
        total_equity=1000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res2["decision"] == "APPROVED"
    expected_qty_2 = round(math.floor(round(((1000.0 * 0.0028) / 10.0) / 0.01, 6)) * 0.01, 2)
    assert abs(res2["recommended_qty"] - expected_qty_2) < 0.001
    actual_loss_at_sl_2 = res2["recommended_qty"] * 10.0
    assert 2.7 <= actual_loss_at_sl_2 <= 2.9


@pytest.mark.asyncio
async def test_risk_agent_micro_account_100_usd(mock_ollama):
    """Verifies that on a micro account ($100), risk scales to 1.5% ($1.50) and meets Binance lot sizes."""
    agent = RiskVetoAgent(mock_ollama, risk_per_trade_pct=0.0028, asian_session_defense_enabled=False)

    # 1. SOL trade with $100 modal: Entry = 135, SL = 130 (Dist = 5)
    # Target micro risk = $100 * 1.5% = $1.50
    # Expected Qty = 1.50 / 5 = 0.3 SOL (satisfies min 0.1 SOL!)
    res_sol = await agent.evaluate_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=135.0,
        stop_loss=130.0,
        take_profit=145.0,
        rr_ratio=2.0,
        total_equity=100.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res_sol["decision"] == "APPROVED"
    assert res_sol["recommended_qty"] == 0.3
    # Actual loss if SL hit: 0.3 * $5 = $1.50 (exact 1.5% risk!)
    assert abs(res_sol["recommended_qty"] * 5.0 - 1.50) < 0.01

    # 2. Wide SL scenario where raw sizing falls below min step:
    # BNB trade: Entry = 750, SL = 700 (Dist = 50 -> 6.6% SL)
    # Raw sizing: $1.50 / 50 = 0.03 BNB (which is >= 0.01 min step) -> Approved!
    res_bnb = await agent.evaluate_trade(
        symbol="BNBUSDT",
        action="LONG",
        entry_price=750.0,
        stop_loss=700.0,
        take_profit=850.0,
        rr_ratio=2.0,
        total_equity=100.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH"
    )
    assert res_bnb["decision"] == "APPROVED"
    assert res_bnb["recommended_qty"] >= 0.01
    assert (res_bnb["recommended_qty"] * 50.0) <= 2.50


@pytest.mark.asyncio
async def test_risk_agent_asian_session_risk_throttling_br_021(mock_ollama):
    """
    BR-021: Asian Session Low-Liquidity Defense.
    Verifies that when asian_session_defense_enabled is True and is_asia is True (UTC 00:00-06:00),
    effective risk is halved (0.5x multiplier) to defend capital against illiquid market chop.
    When is_asia is False, normal risk sizing is maintained.
    """
    agent = RiskVetoAgent(
        mock_ollama,
        risk_per_trade_pct=0.01,
        asian_session_defense_enabled=True,
        asian_session_risk_multiplier=0.5
    )

    # 1. Asian Session Active (is_asia=True): 1% risk becomes 0.5% ($50 on $10,000 equity)
    # Entry = 50000, SL = 49000 (Dist = 1000) -> Qty = $50 / 1000 = 0.05 BTC
    res_asia = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=50000.0,
        stop_loss=49000.0,
        take_profit=52000.0,
        rr_ratio=2.0,
        total_equity=10000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        is_asia=True
    )
    assert res_asia["decision"] == "APPROVED"
    assert abs(res_asia["recommended_qty"] - 0.05) < 0.001

    # 2. Outside Asian Session (is_asia=False): 1% risk applies normally ($100 on $10,000 equity)
    # Entry = 50000, SL = 49000 (Dist = 1000) -> Qty = $100 / 1000 = 0.1 BTC
    res_non_asia = await agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=50000.0,
        stop_loss=49000.0,
        take_profit=52000.0,
        rr_ratio=2.0,
        total_equity=10000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        is_asia=False
    )
    assert res_non_asia["decision"] == "APPROVED"
    assert abs(res_non_asia["recommended_qty"] - 0.1) < 0.001


@pytest.mark.asyncio
async def test_sniper_agent_routing(mock_ollama):
    agent = ExecutionSniperAgent(mock_ollama)
    res = await agent.determine_execution_strategy(
        symbol="BTCUSDT",
        action="LONG",
        best_bid=64990.0,
        best_ask=65000.0,
        order_book_imbalance=0.15,
        volatility_atr=200.0
    )
    assert res["order_type"] in ["LIMIT", "POST_ONLY", "MARKET"]


@pytest.mark.asyncio
async def test_quant_agent_null_handling_resilience():
    """Verify that when Ollama returns null / NoneType fields, QuantStrategyAgent parses gracefully without TypeError."""
    mock = MagicMock(spec=LLMClient)
    # Simulate Ollama returning JSON with NoneType / null fields
    mock.generate_json = AsyncMock(return_value={
        "action": "NEUTRAL",
        "entry_price": None,
        "stop_loss": None,
        "take_profit": None,
        "rr_ratio": None,
        "confidence": None,
        "reasoning": "Market consolidating in range"
    })

    agent = QuantStrategyAgent(mock)
    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=62000.0,
        rsi=50.0,
        volume=1000.0,
        vol_sma=1000.0,
        atr=500.0,
        macro_regime="VOLATILE_SIDEWAYS"
    )
    assert res["action"] == "NEUTRAL"
    assert res["confidence"] == 0.0

    # Also test action = LONG with null stop_loss / take_profit
    mock.generate_json = AsyncMock(return_value={
        "action": "LONG",
        "entry_price": None,
        "stop_loss": None,
        "take_profit": None,
        "rr_ratio": None,
        "confidence": None,
        "reasoning": "Breakout detected"
    })
    res_long = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=62000.0,
        rsi=50.0,
        volume=1000.0,
        vol_sma=1000.0,
        atr=500.0,
        macro_regime="BULLISH"
    )
    assert res_long["action"] == "LONG"
    assert res_long["entry_price"] == 65000.0
    assert res_long["stop_loss"] < 65000.0
    assert res_long["take_profit"] > 65000.0


@pytest.mark.asyncio
async def test_quant_agent_mathematical_rr_clamping():
    """BR-003 & ADR-006: Verify mathematical clamping snaps Take-Profit to at least 2.0 RR even if LLM generates 1.0 RR."""
    mock = MagicMock(spec=LLMClient)
    # LLM proposed SHORT with entry: 79659.2, SL: 79785.2 (diff 126), TP: 79533.2 (diff 126) -> flawed 1.0 RR
    mock.generate_json = AsyncMock(return_value={
        "action": "SHORT",
        "entry_price": 79659.2,
        "stop_loss": 79785.2,
        "take_profit": 79533.2,
        "rr_ratio": 1.0,
        "confidence": 0.85,
        "reasoning": "Shorting BTCUSDT with 1:2 RR claim"
    })
    agent = QuantStrategyAgent(mock)
    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=79659.2,
        ema_200=80000.0,
        rsi=40.0,
        volume=1000.0,
        vol_sma=1000.0,
        atr=100.0,
        macro_regime="BEARISH"
    )
    assert res["action"] == "SHORT"
    assert res["rr_ratio"] >= 2.0
    # Stop-Loss distance is 126.0, so Take-Profit must be <= 79659.2 - (2.0 * 126.0) = 79407.2
    assert res["take_profit"] <= 79407.2


@pytest.mark.asyncio
async def test_quant_and_risk_agent_with_retrospective_context():
    """Verify that retrospective_context is properly incorporated into prompts of Quant & Risk agents."""
    mock = MagicMock(spec=LLMClient)
    mock.generate_json = AsyncMock(return_value={
        "action": "LONG",
        "entry_price": 65000.0,
        "stop_loss": 64000.0,
        "take_profit": 67000.0,
        "rr_ratio": 2.0,
        "confidence": 0.88,
        "reasoning": "Long setup with historical memory applied"
    })

    quant = QuantStrategyAgent(mock)
    retro = "Historical Stats (Last 10 Trades): Win Rate 80% | Recent: Trade #11 (WIN)"
    await quant.analyze_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=62000.0,
        rsi=45.0,
        volume=1000.0,
        vol_sma=1000.0,
        atr=500.0,
        retrospective_context=retro
    )
    prompt_sent = mock.generate_json.call_args[0][0]
    assert "=== HISTORICAL AUDIT & RETROSPECTIVE MEMORY ===" in prompt_sent
    assert "Win Rate 80%" in prompt_sent

    # Deterministic RiskVetoAgent approves valid setup without burning an LLM call
    mock.generate_json.reset_mock()
    risk = RiskVetoAgent(mock)
    risk_res = await risk.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=65000.0,
        stop_loss=64000.0,
        take_profit=67000.0,
        rr_ratio=2.0,
        total_equity=10000.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0,
        macro_regime="BULLISH",
        retrospective_context=retro
    )
    assert risk_res["decision"] == "APPROVED"
    assert mock.generate_json.await_count == 0


@pytest.mark.asyncio
async def test_reflection_agent_loss_audit_and_anti_hallucination():
    """Verifies that ReflectionAuditAgent strictly audits LOSS trades and prevents AI profit hallucination."""
    from src.backend.agents.reflection_agent import ReflectionAuditAgent
    from unittest.mock import AsyncMock, MagicMock

    mock_client = MagicMock()
    # Simulate an LLM that hallucinates a "WIN" outcome and "resulting in a profit" for a negative PnL
    mock_client.generate_json = AsyncMock(return_value={
        "outcome": "WIN",
        "reflection_notes": "The trade entered short resulting in a profit as price moved favorably.",
        "strategy_adjustments": "No changes needed."
    })

    mock_db = MagicMock()
    mock_db.record_agent_reflection = AsyncMock()
    mock_db.get_unaudited_closed_trades = AsyncMock(return_value=[
        {"id": 101, "symbol": "BTCUSDT", "side": "LONG", "entry_price": 65000.0, "exit_price": 64000.0, "realized_pnl": -50.0}
    ])
    mock_db.get_latest_reflections = AsyncMock(return_value=[
        {"trade_id": 101, "symbol": "BTCUSDT", "realized_pnl": -50.0}
    ])

    agent = ReflectionAuditAgent(mock_client, mock_db)

    # 1. Test reflect_on_trade on negative PnL (-$40.0)
    res = await agent.reflect_on_trade(
        trade_id=100,
        symbol="BTCUSDT",
        side="LONG",
        entry_price=65000.0,
        exit_price=64200.0,
        realized_pnl=-40.0,
        holding_time_minutes=25.0,
        original_reasoning="Breakout setup"
    )

    # Must be locked to LOSS ground truth despite LLM returning "WIN"
    assert res["outcome"] == "LOSS"
    assert res["realized_pnl"] == -40.0
    assert "resulting in a profit" not in res["reflection_notes"]
    assert "stopped out with loss" in res["reflection_notes"]
    assert agent.last_action == "Audited Trade #100 (LOSS)"
    assert agent.last_output == "LOSS (-$40.00)"

    # 2. Test initialize_from_history catch-up for unaudited trade #101
    await agent.initialize_from_history()
    assert agent.last_action == "Audited Trade #101 (LOSS)"
    assert agent.last_output == "LOSS (-$50.00)"


@pytest.mark.asyncio
async def test_quant_agent_altcoin_dynamic_precision(mock_ollama):
    """Verifies QuantStrategyAgent preserves 4-decimal precision for sub-dollar altcoins and preserves >= 2.0 RR."""
    agent = QuantStrategyAgent(mock_ollama)
    res = await agent.analyze_setup(
        symbol="XRPUSDT",
        price=0.5432,
        ema_200=0.5200,
        rsi=52.0,
        volume=50000.0,
        vol_sma=30000.0,
        atr=0.0054,
        macro_regime="BULLISH"
    )

    assert res["action"] == "LONG"
    assert res["rr_ratio"] >= 2.0
    # Stop loss and take profit must have more than 2 decimal precision, not truncated to 0.54 or 0.55
    sl_str = str(res["stop_loss"])
    tp_str = str(res["take_profit"])
    assert len(sl_str.split(".")[1]) >= 3
    assert len(tp_str.split(".")[1]) >= 3
    assert res["stop_loss"] < 0.5432
    assert res["take_profit"] > 0.5432



