import pytest
from unittest.mock import AsyncMock, MagicMock
from src.backend.services.market_screener import MarketScreener
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.reflection_agent import ReflectionAuditAgent
from src.backend.services.execution_service import ExecutionService
from src.backend.core.events import EventBus

@pytest.mark.asyncio
async def test_market_screener_alpha_tier_priority_sol():
    """BR-024: Verifies SOLUSDT is awarded Alpha Tier Priority when actionable, beating higher BTC score."""
    mock_client = MagicMock()
    # Mock klines for SOLUSDT (bullish score ~50) and BTCUSDT (score ~55)
    screener = MarketScreener(binance_client=mock_client, watchlist=["BTCUSDT", "SOLUSDT"])

    sol_item = {
        "symbol": "SOLUSDT",
        "confluence_score": 45,
        "capital_eligible": True,
        "bias": "LONG"
    }
    btc_item = {
        "symbol": "BTCUSDT",
        "confluence_score": 55,
        "capital_eligible": True,
        "bias": "LONG"
    }

    screener.screen_symbol = AsyncMock(side_effect=lambda sym, **kw: sol_item if "SOL" in sym else btc_item)
    screener.get_session_info = MagicMock(return_value={"hour_utc": 14.0, "active_session": "LONDON"})

    report = await screener.screen_all(current_equity=3500.0)
    assert report["actionable_setup_found"] is True
    # Even though BTC score (55) is higher than SOL (45), SOL must be chosen as best_setup
    assert report["best_setup"]["symbol"] == "SOLUSDT"


@pytest.mark.asyncio
async def test_market_screener_hurdle_and_candidate_qualification():
    """BR-024 / TR-030: Verifies screener requires >=65 score for secondary asset BTCUSDT and qualifies candidates properly."""
    mock_client = MagicMock()
    mock_client.is_banned = MagicMock(return_value=False)
    screener = MarketScreener(binance_client=mock_client, watchlist=["BTCUSDT"])
    screener.get_session_info = MagicMock(return_value={"hour_utc": 14.0, "active_session": "LONDON"})

    # BTC with score 55 (below 65 secondary asset hurdle)
    btc_item_low = {
        "symbol": "BTCUSDT",
        "confluence_score": 55,
        "capital_eligible": True,
        "bias": "LONG"
    }
    screener.screen_symbol = AsyncMock(return_value=btc_item_low)

    report = await screener.screen_all(current_equity=3500.0)
    assert report["actionable_setup_found"] is False

    # BTC with score 68 (meets >=65 secondary asset hurdle)
    btc_item_high = {
        "symbol": "BTCUSDT",
        "confluence_score": 68,
        "capital_eligible": True,
        "bias": "LONG"
    }
    screener.screen_symbol = AsyncMock(return_value=btc_item_high)
    screener.latest_report = None
    report_high = await screener.screen_all(current_equity=3500.0)
    assert report_high["actionable_setup_found"] is True
    assert report_high["best_setup"]["symbol"] == "BTCUSDT"



@pytest.mark.asyncio
async def test_quant_agent_sideways_short_trap_elimination():
    """BR-024: Verifies Quant Agent rejects SHORT in VOLATILE_SIDEWAYS when price >= EMA200 and RSI < 70."""
    mock_client = MagicMock()
    mock_client.generate_json = AsyncMock(return_value={
        "action": "SHORT",
        "entry_price": 82000.0,
        "stop_loss": 83500.0,
        "take_profit": 79000.0,
        "confidence": 0.8,
        "reasoning": "Bearish setup in chop"
    })
    agent = QuantStrategyAgent(client=mock_client)

    res = await agent.analyze_setup(
        symbol="BTCUSDT",
        price=82000.0,
        ema_200=81500.0,  # Price is ABOVE EMA200
        rsi=52.0,         # Normal RSI < 70
        volume=100.0,
        vol_sma=90.0,
        atr=300.0,
        macro_regime="VOLATILE_SIDEWAYS"
    )

    assert res["action"] == "NEUTRAL"
    assert "BR-024" in res["reasoning"]


@pytest.mark.asyncio
async def test_risk_agent_sideways_short_veto():
    """BR-024: Verifies Risk Agent VETO on SHORT in VOLATILE_SIDEWAYS when not aligned with EMA200."""
    mock_client = MagicMock()
    risk_agent = RiskVetoAgent(client=mock_client)

    res = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="SHORT",
        entry_price=82000.0,
        stop_loss=83500.0,
        take_profit=79000.0,
        rr_ratio=2.0,
        total_equity=3500.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="VOLATILE_SIDEWAYS",
        setup_confluence={"ema_200_aligned": False}  # price >= ema_200 for a SHORT
    )

    assert res["decision"] == "VETO"
    assert "BR-024" in res["reason"]


def test_reflection_agent_output_sanitizer():
    """TR-029: Verifies sanitizer neutralizes toxic stop loss tightening and leverage explosion."""
    # Case 1: Toxic stop loss tightening suggestion
    toxic_1 = "Tighten the stop-loss to 0.5% of the entry price to minimize loss."
    sanitized_1 = ReflectionAuditAgent.sanitize_strategy_adjustments(toxic_1)
    assert "BR-022" in sanitized_1
    assert "0.5%" not in sanitized_1

    # Case 2: Toxic leverage increase
    toxic_2 = "Increase leverage to 10x to recover losses faster."
    sanitized_2 = ReflectionAuditAgent.sanitize_strategy_adjustments(toxic_2)
    assert "<= 5x" in sanitized_2
    assert "10x" not in sanitized_2

    # Case 3: Compliant adjustment remains untouched
    valid = "Require confirmed 15m order block sweep before opening positions."
    assert ReflectionAuditAgent.sanitize_strategy_adjustments(valid) == valid


@pytest.mark.asyncio
async def test_execution_service_real_fill_price_sync():
    """TR-029: Verifies ExecutionService synchronizes actual fill price and shifts SL/TP brackets."""
    mock_client = MagicMock()
    mock_client.api_key = "test_key"
    mock_client.testnet = True
    mock_client.is_banned = MagicMock(return_value=False)
    mock_client.set_margin_type = AsyncMock()
    mock_client.set_leverage = AsyncMock()
    mock_client.get_account_balance = AsyncMock(return_value=3500.0)
    mock_client.round_quantity = MagicMock(side_effect=lambda s, q: q)
    mock_client.round_price = MagicMock(side_effect=lambda s, p: round(p, 2))
    mock_client.create_algo_order = AsyncMock()

    # Exchange fills at 82020.0 instead of signal 82000.0 (20.0 slippage)
    mock_client.create_order = AsyncMock(return_value={
        "orderId": 12345,
        "status": "FILLED",
        "avgPrice": "82020.0"
    })

    mock_db = MagicMock()
    mock_db.record_trade_entry = AsyncMock(return_value=99)
    event_bus = EventBus()

    service = ExecutionService(
        binance_client=mock_client,
        db_service=mock_db,
        event_bus=event_bus
    )

    await service.execute_approved_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=82000.0,
        stop_loss=80500.0,  # 1500 distance
        take_profit=85000.0, # 3000 distance
        quantity=0.01
    )

    # Verify db.record_trade_entry was called with real fill price 82020.0
    mock_db.record_trade_entry.assert_called_once()
    call_kwargs = mock_db.record_trade_entry.call_args[1]
    assert call_kwargs["entry_price"] == 82020.0
    # Stop loss and take profit must be shifted by +20.0 to maintain original risk brackets
    assert call_kwargs["stop_loss"] == 80520.0
    assert call_kwargs["take_profit"] == 85020.0
