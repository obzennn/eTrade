import pytest
from unittest.mock import AsyncMock, MagicMock

import src.backend.core.events as events_module
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.services.binance_client import BinanceFuturesClient, SymbolSpec
from src.backend.services.data_fetcher import DataFetcher
from src.backend.services.market_screener import MarketScreener
from src.backend.utils.indicators import calculate_atr
from src.backend.utils.precision import (
    decimals_from_tick,
    fallback_price_decimals,
    round_dynamic_value,
    round_price_with_client,
    step_to_precision,
)


def test_prn01_precision_ssot_helpers():
    assert step_to_precision(0.1) == 1
    assert step_to_precision(0.0001) == 4
    assert step_to_precision(1e-7) == 7
    assert step_to_precision(0.05) == 2
    assert step_to_precision(1.0) == 0

    assert fallback_price_decimals(0.0005) == 7
    assert fallback_price_decimals(0.005) == 6
    assert fallback_price_decimals(0.05) == 5
    assert fallback_price_decimals(0.5) == 4
    assert fallback_price_decimals(5.0) == 3
    assert fallback_price_decimals(5.0, min_decimals=4) == 4
    assert fallback_price_decimals(500.0) == 2

    assert decimals_from_tick(0.5, 50.0) == (1, 0.5)
    assert decimals_from_tick(0.0001, 0.5) == (4, 0.0001)
    assert decimals_from_tick(None, 0.0005) == (7, 1e-7)

    client = BinanceFuturesClient()
    client.symbol_specs["PEPEUSDT"] = SymbolSpec("PEPEUSDT", tick_size=1e-7, step_size=1.0, min_qty=1.0)
    assert round_price_with_client(client, "PEPEUSDT", 0.000123456) == pytest.approx(0.0001235)
    assert round_dynamic_value(client, "PEPEUSDT", 0.000123456, extra_decimals=1) == pytest.approx(0.00012346)

    bare_client = MagicMock(spec=[])
    assert round_price_with_client(bare_client, "SOLUSDT", 150.123456) == 150.1235
    assert round_dynamic_value(bare_client, "SOLUSDT", 150.123456, reference_price=150.0) == 150.12


def test_prn02_and_prn03_removed_wrappers_and_dead_symbols():
    for wrapper_name in (
        "_calculate_ema",
        "_calculate_rsi",
        "_calculate_atr",
        "_detect_fvg",
        "_detect_fvg_directional",
        "_detect_order_block",
        "_detect_order_block_directional",
        "_round_dynamic",
    ):
        assert not hasattr(DataFetcher, wrapper_name)
        assert not hasattr(MarketScreener, wrapper_name)

    assert not hasattr(DataFetcher, "get_latest_features")
    assert not hasattr(TradingBot, "_round_price")
    assert not hasattr(SymbolSpec, "__getitem__")
    assert not hasattr(SymbolSpec, "__contains__")
    assert not hasattr(SymbolSpec, "to_dict")
    assert not hasattr(EventBus, "unsubscribe")
    assert not hasattr(events_module, "Event")

    assert calculate_atr([], [], [], period=14) == 0.0

    # RiskVetoAgent accepts optional client=None
    risk_agent = RiskVetoAgent()
    assert risk_agent.client is None


@pytest.mark.asyncio
async def test_prn03_adopt_orphaned_position_startup_and_runtime(tmp_path):
    cfg = Config()
    cfg.TRADING_MODE = "LIVE"
    cfg.SYMBOL = "BTCUSDT"
    cfg.DB_PATH = str(tmp_path / "prn_adopt.db")
    cfg.DISCORD_ENABLED = False

    bot = TradingBot(cfg)
    try:
        bot.binance_client.get_open_algo_orders = AsyncMock(return_value=[])
        bot.binance_client.create_algo_order = AsyncMock(return_value={"algoId": 101})
        bot._switch_active_symbol = AsyncMock()

        emitted = []

        async def _capture(payload):
            emitted.append(payload)

        bot.event_bus.subscribe("position_reconciled", _capture)

        pos = {"symbol": "SOLUSDT", "side": "LONG", "size": 1.0, "entry_price": 100.0}

        tid1 = await bot._adopt_orphaned_position("SOLUSDT", pos, switch_focus=True, source_label="startup")
        assert isinstance(tid1, int)
        bot._switch_active_symbol.assert_awaited_once_with("SOLUSDT")
        assert bot.binance_client.create_algo_order.await_count == 2

        bot._switch_active_symbol.reset_mock()
        bot.binance_client.create_algo_order.reset_mock()

        tid2 = await bot._adopt_orphaned_position(
            "ETHUSDT",
            {"symbol": "ETHUSDT", "side": "SHORT", "size": 0.2, "entry_price": 2000.0},
            switch_focus=False,
            source_label="runtime",
        )
        assert isinstance(tid2, int)
        bot._switch_active_symbol.assert_not_called()
        assert bot.binance_client.create_algo_order.await_count == 2

        open_trades = await bot.db.get_open_trades()
        assert {t["symbol"] for t in open_trades} == {"SOLUSDT", "ETHUSDT"}
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()
