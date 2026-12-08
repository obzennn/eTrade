import asyncio
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.sniper_agent import ExecutionSniperAgent
from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.services.binance_client import BinanceFuturesClient, SymbolSpec
from src.backend.services.data_fetcher import DataFetcher
from src.backend.services.db_service import DBService
from src.backend.services.execution_service import _floor_qty_to_step
from src.backend.utils.precision import quantize_qty_to_step, quantize_to_tick


@pytest.mark.asyncio
async def test_imp01_decimal_tick_and_step_quantization_ssot():
    """IMP-01: Non-power-of-10 ticks/steps quantize cleanly via Decimal SSOT across client and agents."""
    # Non-decimal tick_size 0.05 & step_size 0.5
    assert quantize_to_tick(123.47, 0.05, rounding=ROUND_HALF_UP) == 123.45
    assert quantize_to_tick(123.48, 0.05, rounding=ROUND_HALF_UP) == 123.50
    assert quantize_qty_to_step(1.99, 0.5, rounding=ROUND_FLOOR) == 1.5
    assert quantize_qty_to_step(1.51, 0.5, rounding=ROUND_CEILING) == 2.0
    assert _floor_qty_to_step(1.99, 0.5) == 1.5

    client = BinanceFuturesClient()
    client.symbol_specs["AAVEUSDT"] = SymbolSpec(
        "AAVEUSDT", tick_size=0.05, step_size=0.5, min_qty=0.5, min_notional=5.0
    )
    assert client.round_price("AAVEUSDT", 123.47) == 123.45
    assert client.round_quantity("AAVEUSDT", 1.24) == 1.0

    # Sniper snaps limit and market quote prices to non-decimal tick_size 0.05
    sniper = ExecutionSniperAgent()
    sniper_res = await sniper.determine_execution_strategy(
        symbol="AAVEUSDT",
        action="LONG",
        best_bid=123.47,
        best_ask=123.58,
        order_book_imbalance=0.1,
        volatility_atr=1.2,
        tick_size=0.05,
    )
    assert round((sniper_res["suggested_price"] / 0.05) % 1, 6) in (0.0, 1.0)

    # Quant fallback brackets respect non-decimal tick_size 0.05 + >=1.5% SL + >=2.0 RR
    mock_llm = MagicMock()
    mock_llm.generate_json = AsyncMock(return_value=None)
    quant = QuantStrategyAgent(mock_llm)
    q_res = await quant.analyze_setup(
        symbol="AAVEUSDT",
        price=100.0,
        ema_200=98.0,
        rsi=52.0,
        volume=500.0,
        vol_sma=250.0,
        atr=1.2,
        macro_regime="BULLISH",
        tick_size=0.05,
    )
    assert q_res["action"] == "LONG"
    assert round((q_res["stop_loss"] / 0.05) % 1, 6) in (0.0, 1.0)
    assert round((q_res["take_profit"] / 0.05) % 1, 6) in (0.0, 1.0)
    assert q_res["rr_ratio"] >= 2.0

    # RiskVetoAgent uses Decimal step_size 0.5 without float drift
    risk = RiskVetoAgent()
    r_res = await risk.evaluate_trade(
        symbol="AAVEUSDT",
        action="LONG",
        entry_price=100.0,
        stop_loss=98.0,
        take_profit=104.0,
        rr_ratio=2.0,
        total_equity=200.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        symbol_spec=client.symbol_specs["AAVEUSDT"],
    )
    assert r_res["decision"] == "APPROVED"
    assert round((r_res["recommended_qty"] / 0.5) % 1, 6) in (0.0, 1.0)


@pytest.mark.asyncio
async def test_imp02_initial_sl_dist_persisted_and_hydrated_after_restart(tmp_path):
    """IMP-02: Persisted initial_sl_dist survives restart in BE phase without guessing tp_dist / 2."""
    cfg = Config()
    cfg.TRADING_MODE = "PAPER"
    cfg.SYMBOL = "SOLUSDT"
    cfg.DB_PATH = str(tmp_path / "imp02.db")
    cfg.DISCORD_ENABLED = False

    bot = TradingBot(cfg)
    try:
        # Original 1R SL distance = $2.00 (entry=100, orig_sl=98), but TP is 3R ($106).
        # Trade later moved SL to breakeven ($100.10) before restart.
        trade_id = await bot.db.record_trade_entry(
            symbol="SOLUSDT",
            side="LONG",
            entry_price=100.0,
            qty=1.0,
            stop_loss=98.0,
            take_profit=106.0,
            leverage=5,
        )
        updated = await bot.db.update_trade_stop_loss(trade_id, stop_loss=100.10, highest_price=102.0)
        assert updated is True

        # Simulate fresh process state (empty in-memory active_trade_peaks)
        bot.active_trade_peaks.clear()
        open_trades = await bot.db.get_open_trades("SOLUSDT")
        assert len(open_trades) == 1
        assert open_trades[0]["initial_sl_dist"] == pytest.approx(2.0)

        await bot._monitor_symbol_trades(
            symbol="SOLUSDT",
            open_trades=open_trades,
            current_price=102.5,
            atr=1.0,
            binance_positions=None,
        )
        # Must hydrate true 1R = 2.0 (not legacy tp_dist/2.0 = 3.0!)
        assert bot.active_trade_peaks[trade_id]["initial_sl_dist"] == pytest.approx(2.0)
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()


@pytest.mark.asyncio
async def test_imp03_serialized_db_writes_and_atomic_open_guards(tmp_path):
    """IMP-03: Concurrent async writes serialize cleanly and closed trades reject SL updates and duplicate exits."""
    db = DBService(str(tmp_path / "imp03.db"))
    tid = await db.record_trade_entry("SOLUSDT", "LONG", 100.0, 1.0, stop_loss=98.0, take_profit=104.0)

    # Burst concurrent PnL snapshots & parameter writes without SQLITE_BUSY
    await asyncio.gather(
        *[db.record_pnl_snapshot(100.0 + i * 0.1, i * 0.1, 0.0, 100.0 + i * 0.1) for i in range(10)],
        db.set_strategy_parameter("IMP03_TEST_KEY", "ok"),
    )
    assert await db.get_strategy_parameter("IMP03_TEST_KEY") == "ok"

    # Concurrent exit attempts: strictly one wins OPEN -> CLOSED
    res1, res2 = await asyncio.gather(
        db.record_trade_exit(tid, 104.0, 4.0, 0.05),
        db.record_trade_exit(tid, 104.0, 4.0, 0.05),
    )
    assert [res1, res2].count(True) == 1
    assert [res1, res2].count(False) == 1

    # Post-close SL update must be ignored (AND status = 'OPEN')
    assert await db.update_trade_stop_loss(tid, 101.0) is False


@pytest.mark.asyncio
async def test_imp04_warmup_gate_replaces_synthetic_expansion(tmp_path):
    """IMP-04: Cold-start buffer stays authentic (no synthetic expansion) and gates AI Council until warmup completes."""
    assert not hasattr(DataFetcher, "_expand_buffer_synthetic")

    cfg = Config()
    cfg.TRADING_MODE = "PAPER"
    cfg.SYMBOL = "SOLUSDT"
    cfg.DB_PATH = str(tmp_path / "imp04.db")
    cfg.DISCORD_ENABLED = False
    cfg.EVAL_ON_CANDLE_CLOSE_ONLY = False
    cfg.EVAL_MIN_COOLDOWN_SECONDS = 0.0

    bot = TradingBot(cfg)
    try:
        # 5 genuine candles (< MIN_INDICATOR_WARMUP_CANDLES = 30)
        candles = [
            {"t": 1700000000000 + i * 900000, "T": 1700000899999 + i * 900000, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0 + i, "v": 10.0, "x": True}
            for i in range(5)
        ]
        bot.data_fetcher.klines_buffer = list(candles)
        features = bot.data_fetcher._calculate_features_from_buffer(candles[-1])
        assert features is not None
        assert features["candle_count"] == 5
        assert features["indicator_warmup_ready"] is False
        assert len(bot.data_fetcher.klines_buffer) == 5

        bot.running = True
        bot.binance_client.api_key = ""
        bot.binance_client.is_banned = MagicMock(return_value=False)
        bot.binance_client.get_open_positions = AsyncMock(return_value=[])
        bot.binance_client.get_symbol_spec = MagicMock(return_value=None)
        bot.risk_service.update_equity_metrics = AsyncMock(
            return_value={"killswitch_active": False, "daily_drawdown_pct": 0.0, "total_equity": 100.0}
        )
        bot.council_coordinator.evaluate_market_setup = AsyncMock()
        bot._check_active_positions = AsyncMock()

        await bot._on_kline_update(features)
        bot._check_active_positions.assert_awaited_once()
        bot.council_coordinator.evaluate_market_setup.assert_not_called()

        # Once 30 genuine candles accumulate, indicator_warmup_ready flips True and Council proceeds
        full_candles = [
            {"t": 1700000000000 + i * 900000, "T": 1700000899999 + i * 900000, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0 + (i * 0.2), "v": 10.0, "x": True}
            for i in range(30)
        ]
        bot.data_fetcher.klines_buffer = full_candles
        ready_features = bot.data_fetcher._calculate_features_from_buffer(full_candles[-1])
        assert ready_features is not None
        assert ready_features["candle_count"] == 30
        assert ready_features["indicator_warmup_ready"] is True

        bot.council_coordinator.evaluate_market_setup = AsyncMock(return_value={"consensus": False, "decision": "WAIT"})
        await bot._on_kline_update(ready_features)
        bot.council_coordinator.evaluate_market_setup.assert_awaited_once()
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()
