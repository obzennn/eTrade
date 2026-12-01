"""
Unit Test Suite for Iteration 60: All-Perpetual Dynamic Discovery Funnel,
$10.00 Micro-Capital Sizing, Initial-Risk 1R Preservation & Reflection Firewall (TR-036).
"""

import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from src.backend.services.binance_client import BinanceFuturesClient, SymbolSpec
from src.backend.services.data_fetcher import DataFetcher
from src.backend.services.market_screener import MarketScreener
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.reflection_agent import ReflectionAuditAgent
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.config.settings import Config


def test_symbol_spec_decimal_precision_and_capital_eligibility():
    """TR-036.1 & TR-036.2: Verifies SymbolSpec exact quantization and $10.00 capital gate."""
    client = BinanceFuturesClient()
    client.symbol_specs = {
        "BTCUSDT": SymbolSpec("BTCUSDT", tick_size=0.1, price_precision=1, step_size=0.001, min_qty=0.001, qty_precision=3, min_notional=100.0),
        "ETHUSDT": SymbolSpec("ETHUSDT", tick_size=0.01, price_precision=2, step_size=0.01, min_qty=0.01, qty_precision=2, min_notional=20.0),
        "DOGEUSDT": SymbolSpec("DOGEUSDT", tick_size=0.00001, price_precision=5, step_size=1.0, min_qty=1.0, qty_precision=0, min_notional=5.0),
        "1000PEPEUSDT": SymbolSpec("1000PEPEUSDT", tick_size=0.0000001, price_precision=7, step_size=1.0, min_qty=1.0, qty_precision=0, min_notional=5.0),
    }

    # Sub-cent 7-decimal price & integer quantity quantization
    assert client.round_price("1000PEPEUSDT", 0.009425189) == 0.0094252
    assert client.round_quantity("1000PEPEUSDT", 584.7) == 585.0
    assert client.round_quantity("DOGEUSDT", 38.9) == 39.0
    assert client.round_price("DOGEUSDT", 0.142584) == 0.14258

    # $10.00 equity eligibility: BTC ($100) and ETH (0.01 * 2600 = $26) must be locked; DOGE & 1000PEPE ($5) eligible
    btc_ok, btc_reason, _ = client.evaluate_capital_eligibility("BTCUSDT", 80000.0, current_equity=10.0, max_leverage=5, min_sl_pct=0.015)
    eth_ok, eth_reason, _ = client.evaluate_capital_eligibility("ETHUSDT", 2600.0, current_equity=10.0, max_leverage=5, min_sl_pct=0.015)
    doge_ok, _, doge_eff = client.evaluate_capital_eligibility("DOGEUSDT", 0.15, current_equity=10.0, max_leverage=5, min_sl_pct=0.015)
    pepe_ok, _, pepe_eff = client.evaluate_capital_eligibility("1000PEPEUSDT", 0.0095, current_equity=10.0, max_leverage=5, min_sl_pct=0.015)

    assert btc_ok is False and bool(btc_reason)
    assert eth_ok is False and bool(eth_reason)
    assert doge_ok is True and doge_eff == pytest.approx(5.0, abs=0.1)
    assert pepe_ok is True and pepe_eff == pytest.approx(5.0, abs=0.1)


@pytest.mark.asyncio
async def test_risk_agent_10_usd_min_notional_promotion_and_asian_session():
    """TR-036.4: Verifies $10.00 equity promotes DOGEUSDT to >= $5.50 notional in Asian session without -4164."""
    mock_client = MagicMock()
    mock_client.generate_json = AsyncMock(return_value={"decision": "APPROVED", "reason": "Micro-capital notional promoted safely"})
    risk_agent = RiskVetoAgent(
        mock_client,
        risk_per_trade_pct=0.015,
        max_daily_drawdown_pct=0.04,
        min_rr_ratio=2.0,
        leverage=5,
        max_leverage=5,
        min_sl_pct=0.015,
        asian_session_defense_enabled=True,
        asian_session_risk_multiplier=0.5,
    )
    doge_spec = SymbolSpec("DOGEUSDT", tick_size=0.00001, price_precision=5, step_size=1.0, min_qty=1.0, qty_precision=0, min_notional=5.0)

    # Asian session: 0.75% of $10 = $0.075 risk -> raw notional at 2% SL = $3.75 (< $5 min_notional).
    # RiskAgent must promote to >= $5.50 notional (37 DOGE = $5.55, risk = $0.111 <= $0.30).
    res = await risk_agent.evaluate_trade(
        symbol="DOGEUSDT",
        action="LONG",
        entry_price=0.15,
        stop_loss=0.147,  # 2.0% SL
        take_profit=0.156,
        rr_ratio=2.0,
        total_equity=10.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        is_asia=True,
        symbol_spec=doge_spec,
    )
    assert res["decision"] == "APPROVED"
    assert res["recommended_leverage"] == 5
    notional = res["recommended_qty"] * 0.15
    assert notional >= 5.0
    assert (res["recommended_qty"] * 0.003) <= 0.301


@pytest.mark.asyncio
async def test_risk_agent_10_usd_vetoes_untradeable_btc():
    """TR-036.4: Verifies $10.00 equity strictly vetoes BTCUSDT ($100 minNotional)."""
    risk_agent = RiskVetoAgent(MagicMock(), min_sl_pct=0.015, max_leverage=5)
    btc_spec = SymbolSpec("BTCUSDT", tick_size=0.1, price_precision=1, step_size=0.001, min_qty=0.001, qty_precision=3, min_notional=100.0)

    res = await risk_agent.evaluate_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=80000.0,
        stop_loss=78800.0,
        take_profit=82400.0,
        rr_ratio=2.0,
        total_equity=10.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        is_asia=False,
        symbol_spec=btc_spec,
    )
    assert res["decision"] == "VETO"
    assert res["recommended_qty"] == 0.0


@pytest.mark.asyncio
async def test_quant_agent_sub_cent_precision_and_max_sl_ceiling():
    """TR-036.1 & TR-036.4: Verifies 7-decimal sub-cent clamping and 3.0% max SL ceiling."""
    mock_llm = MagicMock()
    mock_llm.generate_json = AsyncMock(return_value={
        "action": "LONG",
        "entry_price": 0.0095000,
        "stop_loss": 0.0094500,  # too tight (0.52%)
        "take_profit": 0.0096000,
        "confidence": 0.82,
        "reasoning": "Sub-cent breakout"
    })
    agent = QuantStrategyAgent(mock_llm)

    # Normal volatility: clamps SL to >= 1.5% with 7-decimal precision
    res = await agent.analyze_setup(
        symbol="1000PEPEUSDT",
        price=0.0095000,
        ema_200=0.0091000,
        rsi=54.0,
        volume=1000000.0,
        vol_sma=600000.0,
        atr=0.00005,
        macro_regime="BULLISH",
        tick_size=0.0000001,
        max_sl_pct=0.030,
    )
    assert res["action"] == "LONG"
    sl_dist_pct = abs(res["entry_price"] - res["stop_loss"]) / res["entry_price"]
    assert sl_dist_pct >= 0.015
    assert res["rr_ratio"] >= 2.0

    # Extreme volatility (ATR = 2.5% -> 2x ATR = 5.0% > 3.0% max_sl_pct) -> clamps SL to <= 3.0%
    res_extreme = await agent.analyze_setup(
        symbol="1000PEPEUSDT",
        price=0.0095000,
        ema_200=0.0091000,
        rsi=54.0,
        volume=1000000.0,
        vol_sma=600000.0,
        atr=0.00024,  # 2.52% ATR -> 5.05% SL
        macro_regime="BULLISH",
        tick_size=0.0000001,
        max_sl_pct=0.030,
    )
    assert res_extreme["action"] == "LONG"
    extreme_sl_pct = abs(res_extreme["entry_price"] - res_extreme["stop_loss"]) / res_extreme["entry_price"]
    assert extreme_sl_pct <= 0.0301


@pytest.mark.asyncio
async def test_market_screener_all_perp_funnel_on_10_usd():
    """TR-036.3: Verifies Stage 1 -> Stage 2 funnel filters universe by $10 eligibility & volume."""
    client = BinanceFuturesClient()
    client.is_banned = MagicMock(return_value=False)
    client.symbol_specs = {
        "BTCUSDT": SymbolSpec("BTCUSDT", tick_size=0.1, price_precision=1, step_size=0.001, min_qty=0.001, qty_precision=3, min_notional=100.0),
        "DOGEUSDT": SymbolSpec("DOGEUSDT", tick_size=0.00001, price_precision=5, step_size=1.0, min_qty=1.0, qty_precision=0, min_notional=5.0),
        "SUIUSDT": SymbolSpec("SUIUSDT", tick_size=0.0001, price_precision=4, step_size=0.1, min_qty=0.1, qty_precision=1, min_notional=5.0),
    }

    bus = EventBus()
    fetcher = DataFetcher(binance_client=client, event_bus=bus, symbol="DOGEUSDT", watchlist=["DOGEUSDT", "SUIUSDT"])
    fetcher.market_tickers = {
        "BTCUSDT": {"last_price": 80000.0, "high_24h": 81000.0, "low_24h": 79000.0, "change_24h_pct": 1.2, "quote_volume_24h": 5_000_000_000.0},
        "DOGEUSDT": {"last_price": 0.15, "high_24h": 0.16, "low_24h": 0.14, "change_24h_pct": 6.5, "quote_volume_24h": 350_000_000.0},
        "SUIUSDT": {"last_price": 1.85, "high_24h": 1.95, "low_24h": 1.78, "change_24h_pct": 4.2, "quote_volume_24h": 180_000_000.0},
    }
    # Populate in-memory 40-candle buffers for DOGE & SUI (0 REST calls)
    for sym, base in [("DOGEUSDT", 0.14), ("SUIUSDT", 1.75)]:
        fetcher.candle_buffers[sym] = [
            {"t": 1700000000000 + i * 900000, "o": base, "h": base * 1.01, "l": base * 0.99, "c": base + i * 0.0002, "v": 10000.0}
            for i in range(40)
        ]

    screener = MarketScreener(
        binance_client=client,
        watchlist=None,
        data_fetcher=fetcher,
        watchlist_mode="ALL",
        top_k_limit=12,
        min_24h_quote_volume=25_000_000.0,
    )
    report = await screener.screen_all(current_equity=10.0)
    assert report["total_universe_count"] == 3
    assert report["capital_eligible_count"] == 2  # BTC locked, DOGE + SUI eligible
    assert report["deep_screened_count"] == 2
    syms = {i["symbol"] for i in report["items"]}
    assert "DOGEUSDT" in syms and "SUIUSDT" in syms
    assert "BTCUSDT" not in syms


@pytest.mark.asyncio
async def test_bot_initial_sl_dist_preserved_after_breakeven_ratchet():
    """TR-036.5: Verifies 1R does NOT contract to fee_buffer after Stage 1 Breakeven ratchet."""
    cfg = Config()
    cfg.DB_PATH = ":memory:"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""
    cfg.TRAILING_STOP_ENABLED = True
    cfg.BREAKEVEN_R_MULT = 0.5
    cfg.TRAILING_STOP_R_MULT = 1.8

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = ""
    bot.binance_client.close_position_market = AsyncMock()
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()
    bot.db.update_trade_stop_loss = AsyncMock()
    bot.db.record_trade_exit = AsyncMock()

    # Trade #901: Entry 100.0, Initial SL 98.5 (1R = 1.50), TP 103.0
    trade_row = {
        "id": 901,
        "symbol": "SOLUSDT",
        "side": "LONG",
        "entry_price": 100.0,
        "qty": 1.0,
        "stop_loss": 98.5,
        "take_profit": 103.0,
        "entry_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }
    bot.db.get_open_trades = AsyncMock(return_value=[trade_row])
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "SOLUSDT", "size": 1.0, "side": "LONG", "entry_price": 100.0}
    ])

    # Tick 1: Price hits 100.80 (+0.53R >= 0.5R) -> Triggers Breakeven ratchet (stop_loss -> ~100.08)
    await bot._check_active_positions(current_price=100.80, symbol="SOLUSDT", atr=0.5)
    assert bot.active_trade_peaks[901]["breakeven_set"] is True
    assert bot.active_trade_peaks[901]["initial_sl_dist"] == pytest.approx(1.50, abs=0.01)
    assert bot.active_trade_peaks[901]["trailing_active"] is False

    # Simulate SQLite now returning the ratcheted breakeven stop_loss = 100.08 on Tick 2
    trade_row["stop_loss"] = 100.08
    # Tick 2: Price ticks slightly to 100.85 (+0.57R < 1.8R) -> Trailing stop must NOT fire!
    await bot._check_active_positions(current_price=100.85, symbol="SOLUSDT", atr=0.5)
    assert bot.active_trade_peaks[901]["trailing_active"] is False
    bot.db.record_trade_exit.assert_not_awaited()

    await bot.binance_client.close()
    await bot.llm_client.close()


def test_reflection_sanitizer_blocks_sub_1_5pct_and_sub_15m_phrases():
    """TR-036.5: Verifies regex firewall blocks phrasing that bypassed literal substrings."""
    toxic_samples = [
        "Implement a mandatory stop-loss order set at 0.5% below entry for all long positions.",
        "Implement a volatility-based stop-loss that triggers if price moves more than 0.5% against the entry within the first 30 minutes.",
        "Add a minimum price movement filter (e.g., require at least 0.5% adverse move within the first 5 minutes).",
        "Require positive 5-minute RSI above 55 and trailing stop-loss set at 0.3% below entry.",
    ]
    for sample in toxic_samples:
        cleaned = ReflectionAuditAgent.sanitize_strategy_adjustments(sample)
        assert "BR-022" in cleaned
        assert "0.5%" not in cleaned
        assert "0.3%" not in cleaned
