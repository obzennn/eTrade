import time
import pytest
from unittest.mock import AsyncMock, MagicMock

from src.backend.agents.coordinator import AgentCouncilCoordinator
from src.backend.agents.llm_client import LLMClient
from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.services.backtest_service import BacktestService
from src.backend.services.binance_client import SymbolSpec
from src.backend.services.execution_service import ExecutionService


@pytest.mark.asyncio
async def test_hybrid_council_uses_single_llm_call_for_quant_only():
    """Verify Hybrid 5-Agent Council calls LLM only once (Quant), while Macro/Risk/Sniper are 100% deterministic."""
    mock_llm = MagicMock(spec=LLMClient)
    mock_llm.primary_model = "groq:openai/gpt-oss-120b"
    mock_llm.generate_json = AsyncMock(return_value={
        "action": "LONG",
        "entry_price": 150.0,
        "stop_loss": 147.0,
        "take_profit": 156.5,
        "rr_ratio": 2.17,
        "confidence": 0.85,
        "reasoning": "Bullish OB + FVG confluence",
    })

    mock_db = MagicMock()
    mock_db.get_formatted_retrospective_context = AsyncMock(return_value="")
    mock_db.get_recent_consecutive_losses = AsyncMock(return_value={"consecutive_losses": 0, "last_loss_time": None})
    mock_db.log_agent_deliberation = AsyncMock()

    bus = EventBus()
    bus.emit = AsyncMock()

    coord = AgentCouncilCoordinator(llm_client=mock_llm, db_service=mock_db, event_bus=bus, max_sl_pct=0.03)
    res = await coord.evaluate_market_setup(
        symbol="SOLUSDT",
        price=150.0,
        ema_200=145.0,
        rsi=52.0,
        volume=1200.0,
        vol_sma=800.0,
        atr=1.1,
        price_24h_change_pct=3.5,
        funding_rate=0.0002,
        best_bid=149.90,
        best_ask=150.05,  # ~10 bps spread -> Sniper selects POST_ONLY
        order_book_imbalance=0.25,
        total_equity=25.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        fvg_detected=True,
        order_block_detected=True,
        bullish_fvg=True,
        bullish_ob=True,
        symbol_spec=SymbolSpec(symbol="SOLUSDT", tick_size=0.01, step_size=0.1, min_qty=0.1, min_notional=5.0, price_precision=2, qty_precision=1),
        is_asia=False,
    )

    assert res["decision"] == "APPROVED"
    assert res["optimal_order_type"] == "POST_ONLY"
    assert res["suggested_price"] == 149.90
    assert mock_llm.generate_json.await_count == 1


@pytest.mark.asyncio
async def test_execution_service_wires_post_only_gtx_and_falls_back_on_5022():
    """Verify ExecutionService routes POST_ONLY as GTX LIMIT and falls back to MARKET on Binance -5022."""
    client = MagicMock()
    client.api_key = "live_key"
    client.testnet = False
    client.last_known_balance = 100.0
    client.set_margin_type = AsyncMock()
    client.set_leverage = AsyncMock()
    client.get_account_balance = AsyncMock(return_value=100.0)
    client.round_quantity = MagicMock(return_value=1.0)
    client.round_price = MagicMock(side_effect=lambda s, p: round(p, 2))
    client.get_symbol_spec = MagicMock(return_value=SymbolSpec(symbol="SOLUSDT", tick_size=0.01, step_size=0.1, min_qty=0.1, min_notional=5.0, price_precision=2, qty_precision=1))
    client.create_order = AsyncMock(side_effect=[
        Exception("Binance API Error (400): {'code': -5022, 'msg': 'Due to the order could not be executed as maker, the Post Only order will be rejected.'}"),
        {"orderId": 42, "status": "FILLED", "avgPrice": "150.00"},
    ])
    client.create_algo_order = AsyncMock(return_value={"algoId": 100})

    db = MagicMock()
    db.record_trade_entry = AsyncMock(return_value=77)
    bus = EventBus()
    bus.emit = AsyncMock()

    svc = ExecutionService(binance_client=client, db_service=db, event_bus=bus, leverage=5)
    res = await svc.execute_approved_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=150.0,
        stop_loss=147.0,
        take_profit=156.0,
        quantity=1.0,
        order_type="POST_ONLY",
        leverage=5,
        suggested_price=149.95,
    )

    assert res is not None
    assert client.create_order.await_count == 2
    first_call = client.create_order.await_args_list[0].kwargs
    assert first_call["order_type"] == "LIMIT"
    assert first_call["time_in_force"] == "GTX"
    assert first_call["price"] == 149.95
    second_call = client.create_order.await_args_list[1].kwargs
    assert second_call["order_type"] == "MARKET"


@pytest.mark.asyncio
async def test_bot_all_perp_stage0_to_stage2_wiring():
    """Verify TradingBot exposes Stage 1 dynamic funnel (watchlist=None in ALL mode) and syncs Top-K to DataFetcher."""
    cfg = Config()
    cfg.DB_PATH = ":memory:"
    cfg.WATCHLIST_MODE = "ALL"
    cfg.AUTO_PAIR_SELECTION = True
    cfg.BINANCE_API_KEY = ""
    cfg.DISCORD_ENABLED = False

    bot = TradingBot(cfg)
    assert bot.market_screener._explicit_watchlist is False

    # Seed specs + tickers + buffers so Stage 1 -> Stage 2 runs without live network
    bot.binance_client.symbol_specs = {
        "SOLUSDT": SymbolSpec(symbol="SOLUSDT", tick_size=0.01, step_size=0.1, min_qty=0.1, min_notional=5.0, price_precision=2, qty_precision=1),
        "SUIUSDT": SymbolSpec(symbol="SUIUSDT", tick_size=0.0001, step_size=1.0, min_qty=1.0, min_notional=5.0, price_precision=4, qty_precision=0),
    }
    now_t = time.time()
    bot.data_fetcher.market_tickers = {
        "SOLUSDT": {"symbol": "SOLUSDT", "price": 150.0, "change_24h_pct": 5.0, "high_24h": 155.0, "low_24h": 144.0, "quote_volume_24h": 80_000_000.0, "timestamp": now_t},
        "SUIUSDT": {"symbol": "SUIUSDT", "price": 2.5, "change_24h_pct": 6.5, "high_24h": 2.6, "low_24h": 2.35, "quote_volume_24h": 60_000_000.0, "timestamp": now_t},
    }
    candles = [
        {"t": i * 900000, "o": 2.3 + i * 0.005, "h": 2.35 + i * 0.005, "l": 2.28 + i * 0.005, "c": 2.32 + i * 0.005, "v": 1000.0, "T": (i + 1) * 900000 - 1, "x": True}
        for i in range(60)
    ]
    bot.data_fetcher.candle_buffers["SOLUSDT"] = list(candles)
    bot.data_fetcher.candle_buffers["SUIUSDT"] = list(candles)
    bot.data_fetcher.update_watchlist = AsyncMock()
    bot.db.get_open_trades = AsyncMock(return_value=[])

    report = await bot.run_market_screening()
    assert report["total_universe_count"] == 2
    assert set(report["top_k_symbols"]) == {"SOLUSDT", "SUIUSDT"}
    bot.data_fetcher.update_watchlist.assert_awaited_once()
    await bot.binance_client.close()
    await bot.llm_client.close()


@pytest.mark.asyncio
async def test_backtest_service_ohlcv_simulation():
    """Verify BacktestService runs deterministic bar-by-bar 15m OHLCV simulation with fees & metrics."""
    klines = []
    price = 100.0
    for i in range(260):
        # Smooth uptrend with pullback bars to exercise indicator + trade logic
        delta = 0.25 if i % 7 != 0 else -0.35
        open_p = price
        close_p = max(50.0, price + delta)
        high_p = max(open_p, close_p) + 0.6
        low_p = min(open_p, close_p) - 0.5
        vol = 2000.0 if i % 5 == 0 else 800.0
        klines.append([1700000000000 + i * 900000, str(open_p), str(high_p), str(low_p), str(close_p), str(vol), 1700000000000 + (i + 1) * 900000 - 1])
        price = close_p

    mock_client = MagicMock()
    mock_client.is_banned = MagicMock(return_value=False)
    mock_client.get_klines = AsyncMock(return_value=klines)
    mock_client.get_symbol_spec = MagicMock(return_value=SymbolSpec(symbol="SOLUSDT", tick_size=0.01, step_size=0.1, min_qty=0.1, min_notional=5.0, price_precision=2, qty_precision=1))

    svc = BacktestService(binance_client=mock_client)
    res = await svc.run(symbol="SOLUSDT", days=7, initial_equity=100.0, strategy="SMC_Trend_v1")

    assert res["symbol"] == "SOLUSDT"
    assert res["initial_equity"] == 100.0
    assert res["data_source"] == "binance_klines"
    assert "profit_factor" in res
    assert "expectancy" in res
    assert "fees_paid" in res
    assert isinstance(res["equity_curve"], list)
    assert len(res["equity_curve"]) >= 1
