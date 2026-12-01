import pytest
from unittest.mock import AsyncMock, MagicMock

from src.backend.agents.llm_client import LLMClient
from src.backend.agents.coordinator import AgentCouncilCoordinator
from src.backend.services.execution_service import ExecutionService
from src.backend.services.risk_service import RiskService
from src.backend.services.data_fetcher import DataFetcher
from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.db_service import DBService
from src.backend.core.events import EventBus


@pytest.fixture
def mock_all():
    mock_ollama = MagicMock(spec=LLMClient)
    mock_ollama.generate_json = AsyncMock(return_value=None)  # deterministic fallback
    mock_ollama.primary_model = "qwen2.5-coder:7b"

    mock_db = MagicMock(spec=DBService)
    mock_db.log_agent_deliberation = AsyncMock()
    mock_db.record_trade_entry = AsyncMock(return_value=1)
    mock_db.record_trade_exit = AsyncMock()
    mock_db.record_agent_reflection = AsyncMock()
    mock_db.record_pnl_snapshot = AsyncMock()
    mock_db.get_formatted_retrospective_context = AsyncMock(return_value="Historical Stats (Last 10 Trades): Win Rate 80.0%")

    mock_binance = MagicMock(spec=BinanceFuturesClient)
    mock_binance.api_key = "dummy_key"
    mock_binance.is_banned = MagicMock(return_value=False)
    mock_binance.create_order = AsyncMock(return_value={"orderId": 999, "status": "FILLED"})
    mock_binance.create_algo_order = AsyncMock(return_value={"algoId": 888, "code": "200", "msg": "success"})
    mock_binance.cancel_all_open_orders = AsyncMock(return_value={})
    mock_binance.cancel_all_algo_orders = AsyncMock(return_value={})
    mock_binance.close_position_market = AsyncMock(return_value={"orderId": 777, "status": "FILLED"})
    mock_binance.get_account_balance = AsyncMock(return_value=10000.0)
    mock_binance.get_open_positions = AsyncMock(return_value=[])
    mock_binance.get_open_algo_orders = AsyncMock(return_value=[])
    mock_binance.round_price = BinanceFuturesClient.round_price.__get__(mock_binance, BinanceFuturesClient)
    mock_binance.round_quantity = BinanceFuturesClient.round_quantity.__get__(mock_binance, BinanceFuturesClient)

    event_bus = EventBus()

    return {
        "ollama": mock_ollama,
        "db": mock_db,
        "binance": mock_binance,
        "event_bus": event_bus
    }


@pytest.mark.asyncio
async def test_coordinator_evaluate_setup(mock_all):
    coord = AgentCouncilCoordinator(
        llm_client=mock_all["ollama"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"],
        risk_per_trade_pct=0.01,
        max_daily_drawdown_pct=0.03,
        min_rr_ratio=2.0
    )

    deliberation = await coord.evaluate_market_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=62000.0,
        rsi=48.0,
        volume=2000.0,
        vol_sma=1000.0,
        atr=500.0,
        price_24h_change_pct=2.0,
        funding_rate=0.0004,
        best_bid=64990.0,
        best_ask=65010.0,
        order_book_imbalance=0.1,
        total_equity=10000.0,
        daily_drawdown_pct=0.01,
        open_positions_count=0
    )

    assert deliberation["decision"] == "APPROVED"
    assert deliberation["consensus"] is True
    assert deliberation["recommended_qty"] > 0
    mock_all["db"].log_agent_deliberation.assert_awaited_once()


@pytest.mark.asyncio
async def test_coordinator_evaluate_setup_neutral_has_symbol(mock_all):
    coord = AgentCouncilCoordinator(
        llm_client=mock_all["ollama"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )
    coord.quant_agent.analyze_setup = AsyncMock(return_value={
        "action": "NEUTRAL",
        "reason": "Indecisive chop"
    })

    deliberation = await coord.evaluate_market_setup(
        symbol="ETHUSDT",
        price=3200.0,
        ema_200=3100.0,
        rsi=50.0,
        volume=100.0,
        vol_sma=100.0,
        atr=20.0,
        price_24h_change_pct=1.0,
        funding_rate=0.0001,
        best_bid=3199.0,
        best_ask=3201.0,
        order_book_imbalance=0.0,
        total_equity=10000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0
    )

    assert deliberation["decision"] == "VETO"
    assert deliberation["consensus"] is False
    assert deliberation["symbol"] == "ETHUSDT"
    assert deliberation["quant_signal"] == "NEUTRAL"


@pytest.mark.asyncio
async def test_execution_service_bracket_orders(mock_all):
    exec_svc = ExecutionService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )

    result = await exec_svc.execute_approved_trade(
        symbol="BTCUSDT",
        action="LONG",
        entry_price=65000.0,
        stop_loss=64000.0,
        take_profit=67000.0,
        quantity=0.1,
        order_type="LIMIT"
    )

    assert result is not None
    assert result["trade_id"] == 1
    assert result["status"] == "OPEN"
    # Verify Binance order calls:
    # 1. Entry order via create_order
    # 2. Stop Loss & Take Profit placed via create_algo_order (Binance Algo Order API)
    assert mock_all["binance"].create_order.await_count == 1
    assert mock_all["binance"].create_algo_order.await_count == 2
    # Detailed argument verification
    entry_kwargs = mock_all["binance"].create_order.call_args.kwargs
    assert entry_kwargs["symbol"] == "BTCUSDT"
    assert entry_kwargs["side"] == "BUY"
    assert entry_kwargs["quantity"] == 0.1

    algo_calls = mock_all["binance"].create_algo_order.call_args_list
    assert len(algo_calls) == 2
    assert algo_calls[0].kwargs["order_type"] == "STOP_MARKET"
    assert algo_calls[0].kwargs["trigger_price"] == 64000.0
    assert algo_calls[1].kwargs["order_type"] == "TAKE_PROFIT_MARKET"
    assert algo_calls[1].kwargs["trigger_price"] == 67000.0


@pytest.mark.asyncio
async def test_execution_service_close_position_manual(mock_all):
    mock_all["db"].get_open_trades = AsyncMock(return_value=[
        {"id": 1, "symbol": "BTCUSDT", "side": "LONG", "entry_price": 65000.0, "quantity": 0.1}
    ])
    mock_all["binance"].get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "size": 0.1, "side": "LONG", "entry_price": 65000.0}
    ])
    exec_svc = ExecutionService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )
    result = await exec_svc.close_position_manual(symbol="BTCUSDT")
    assert result["success"] is True
    assert mock_all["binance"].close_position_market.await_count == 1
    call_args = mock_all["binance"].close_position_market.call_args[0]
    assert call_args[0] == "BTCUSDT"
    assert call_args[1] == "LONG"
    assert call_args[2] == 0.1
    assert mock_all["binance"].cancel_all_algo_orders.await_count == 1
    assert mock_all["db"].record_trade_exit.await_count == 1


@pytest.mark.asyncio
async def test_execution_service_close_position_manual_fallback_prices(mock_all):
    mock_all["db"].get_open_trades = AsyncMock(return_value=[
        {"id": 1, "symbol": "BTCUSDT", "side": "LONG", "entry_price": 65000.0, "qty": 0.1}
    ])
    # Ticker returns 0 or fails
    mock_all["binance"].get_ticker_price = AsyncMock(return_value=0.0)

    # Case 1: open_pos_list has mark_price > 0
    mock_all["binance"].get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "side": "LONG", "size": 0.1, "mark_price": 67000.0, "entry_price": 65500.0}
    ])
    exec_svc = ExecutionService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )
    res = await exec_svc.close_position_manual(symbol="BTCUSDT")
    assert res["success"] is True
    mock_all["db"].record_trade_exit.assert_awaited_with(trade_id=1, exit_price=67000.0, realized_pnl=200.0, commission=0.0)

    # Case 2: open_pos_list has mark_price == 0, but entry_price > 0
    mock_all["db"].record_trade_exit.reset_mock()
    mock_all["binance"].get_open_positions = AsyncMock(return_value=[
        {"symbol": "BTCUSDT", "side": "LONG", "size": 0.1, "mark_price": 0.0, "entry_price": 66000.0}
    ])
    res2 = await exec_svc.close_position_manual(symbol="BTCUSDT")
    assert res2["success"] is True
    mock_all["db"].record_trade_exit.assert_awaited_with(trade_id=1, exit_price=66000.0, realized_pnl=100.0, commission=0.0)

    # Case 3: open_pos_list is empty, defaults to t["entry_price"]
    mock_all["db"].record_trade_exit.reset_mock()
    mock_all["binance"].get_open_positions = AsyncMock(return_value=[])
    res3 = await exec_svc.close_position_manual(symbol="BTCUSDT")
    assert res3["success"] is True
    mock_all["db"].record_trade_exit.assert_awaited_with(trade_id=1, exit_price=65000.0, realized_pnl=0.0, commission=0.0)


@pytest.mark.asyncio
async def test_risk_service_tracking(mock_all):
    risk_svc = RiskService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        max_daily_drawdown_pct=0.03
    )

    metrics = await risk_svc.update_equity_metrics()
    assert metrics["total_equity"] == 10000.0
    assert metrics["daily_drawdown_pct"] == 0.0
    assert metrics["killswitch_active"] is False


@pytest.mark.asyncio
async def test_risk_service_auto_calibration_and_reset(mock_all):
    risk_svc = RiskService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        max_daily_drawdown_pct=0.03
    )
    # Simulate peak equity was set to 10000.0 default artifact
    risk_svc.peak_equity = 10000.0
    # Live balance is actually 1500.0
    mock_all["binance"].get_account_balance = AsyncMock(return_value=1500.0)
    mock_all["binance"].get_open_positions = AsyncMock(return_value=[])

    # Should auto-calibrate peak_equity to 1500.0 and avoid triggering false killswitch
    metrics = await risk_svc.update_equity_metrics(force=True)
    assert metrics["total_equity"] == 1500.0
    assert metrics["peak_equity"] == 1500.0
    assert metrics["killswitch_active"] is False

    # Simulate real drawdown > 3%
    mock_all["binance"].get_account_balance = AsyncMock(return_value=1400.0)
    metrics = await risk_svc.update_equity_metrics(force=True)
    assert metrics["killswitch_active"] is True
    assert metrics["daily_drawdown_pct"] > 0.03

    # Reset killswitch
    risk_svc.reset_killswitch()
    assert risk_svc.killswitch_active is False
    assert risk_svc.peak_equity == 1400.0


@pytest.mark.asyncio
async def test_data_fetcher_indicators(mock_all):
    fetcher = DataFetcher(
        binance_client=mock_all["binance"],
        event_bus=mock_all["event_bus"],
        symbol="BTCUSDT"
    )

    closes = [100.0 + i for i in range(30)]
    highs = [102.0 + i for i in range(30)]
    lows = [98.0 + i for i in range(30)]

    ema = fetcher._calculate_ema(closes, 14)
    assert ema > 100.0

    rsi = fetcher._calculate_rsi(closes, 14)
    assert 0.0 <= rsi <= 100.0

    atr = fetcher._calculate_atr(highs, lows, closes, 14)
    assert atr > 0.0


@pytest.mark.asyncio
async def test_data_fetcher_smc_detection(mock_all):
    fetcher = DataFetcher(
        binance_client=mock_all["binance"],
        event_bus=mock_all["event_bus"],
        symbol="BTCUSDT"
    )

    # Bullish FVG pattern (low of candle 2 > high of candle 0)
    highs = [100.0, 105.0, 102.0, 110.0, 115.0, 112.0]
    lows = [95.0, 98.0, 103.0, 104.0, 108.0, 107.0]
    assert fetcher._detect_fvg(highs, lows) is True

    # Order Block pattern with volume spike
    closes = [100.0] * 15
    volumes = [50.0] * 15
    volumes[8] = 200.0  # volume spike at candle 8
    highs = [102.0] * 15
    lows = [98.0] * 15
    assert fetcher._detect_order_block(closes, highs, lows, volumes) is True


@pytest.mark.asyncio
async def test_trading_bot_candle_close_gate(mock_all):
    from src.backend.core.bot import TradingBot
    from src.backend.config.settings import Config

    cfg = Config()
    cfg.EVAL_ON_CANDLE_CLOSE_ONLY = True
    cfg.BINANCE_API_KEY = ""  # simulated / paper mode
    
    bot = TradingBot(config=cfg)
    bot.running = True
    bot.risk_service.update_equity_metrics = AsyncMock(return_value={
        "total_equity": 10000.0,
        "daily_drawdown_pct": 0.0,
        "killswitch_active": False
    })
    bot.council_coordinator.evaluate_market_setup = AsyncMock(return_value={
        "decision": "VETO",
        "action": "NEUTRAL",
        "recommended_qty": 0.0
    })
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.db.get_open_trades = AsyncMock(return_value=[])

    kline_event_1 = {
        "symbol": "BTCUSDT",
        "price": 60000.0,
        "candle_open_time": 1700000000000,
        "candle_close_time": 1700000899999,
        "ema_200": 58000.0,
        "rsi": 50.0,
        "volume": 100.0,
        "vol_sma": 100.0,
        "atr": 500.0,
        "price_24h_change_pct": 1.0,
        "funding_rate": 0.0001,
        "best_bid": 59990.0,
        "best_ask": 60010.0,
        "order_book_imbalance": 0.0
    }

    # First kline on candle 1 -> triggers evaluation
    await bot._on_kline_update(kline_event_1)
    assert bot.council_coordinator.evaluate_market_setup.await_count == 1
    assert bot.last_evaluated_candle_time == 1700000000000

    # Second kline on SAME candle 1 -> gate must block re-evaluation!
    await bot._on_kline_update(kline_event_1)
    assert bot.council_coordinator.evaluate_market_setup.await_count == 1

    # Third kline on NEW candle 2 -> triggers evaluation
    kline_event_2 = dict(kline_event_1)
    kline_event_2["candle_open_time"] = 1700000900000  # +15m
    await bot._on_kline_update(kline_event_2)
    assert bot.council_coordinator.evaluate_market_setup.await_count == 2
    assert bot.last_evaluated_candle_time == 1700000900000


@pytest.mark.asyncio
async def test_risk_service_true_equity_with_margin_and_positions(mock_all):
    risk_svc = RiskService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        max_daily_drawdown_pct=0.03
    )
    # Mock summary where available balance is lower due to margin, but totalMarginBalance reflects true equity
    mock_all["binance"].get_account_summary = AsyncMock(return_value={
        "total_equity": 3687.97,
        "available_balance": 2045.72,
        "wallet_balance": 3669.15,
        "unrealized_pnl": 18.82
    })
    mock_all["db"].get_day_start_equity = AsyncMock(return_value=3670.00)
    mock_all["db"].get_day_peak_equity = AsyncMock(return_value=3687.97)

    metrics = await risk_svc.update_equity_metrics(force=True)
    # Crucial: total_equity must be $3687.97, NOT $2045.72!
    assert metrics["total_equity"] == 3687.97
    assert metrics["available_balance"] == 2045.72
    # Crucial: daily_drawdown_pct must be 0.0%, NOT 44%!
    assert metrics["daily_drawdown_pct"] == 0.0
    assert metrics["killswitch_active"] is False
    # Crucial: daily_pnl must be positive profit (+17.97), NOT zero or negative!
    assert metrics["daily_pnl"] == 17.97


@pytest.mark.asyncio
async def test_risk_service_position_close_preserves_pnl_and_drawdown(mock_all):
    risk_svc = RiskService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        max_daily_drawdown_pct=0.05
    )
    risk_svc.day_start_equity = 3670.00
    risk_svc.day_peak_equity = 3670.00
    risk_svc._initialized = True

    # Simulate position closes with loss: total equity drops to 3600.00
    mock_all["binance"].get_account_summary = AsyncMock(return_value={
        "total_equity": 3600.00,
        "available_balance": 3600.00,
        "wallet_balance": 3600.00,
        "unrealized_pnl": 0.0
    })

    metrics = await risk_svc.update_equity_metrics(force=True)
    # Must NOT reset daily_pnl to 0!
    assert metrics["daily_pnl"] == -70.00
    # Must NOT reset drawdown to 0!
    expected_dd = round((3670.00 - 3600.00) / 3670.00, 4)
    assert metrics["daily_drawdown_pct"] == expected_dd
    assert metrics["daily_drawdown_pct"] > 0.01

    # Simulate another trade closes with profit: equity rises to 3750.00
    mock_all["binance"].get_account_summary = AsyncMock(return_value={
        "total_equity": 3750.00,
        "available_balance": 3750.00,
        "wallet_balance": 3750.00,
        "unrealized_pnl": 0.0
    })

    metrics_prof = await risk_svc.update_equity_metrics(force=True)
    # Must show positive profit +80.00!
    assert metrics_prof["daily_pnl"] == 80.00
    assert metrics_prof["daily_drawdown_pct"] == 0.0
    assert metrics_prof["peak_equity"] == 3750.00


@pytest.mark.asyncio
async def test_risk_service_utc_midnight_rollover(mock_all):
    risk_svc = RiskService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        max_daily_drawdown_pct=0.03
    )
    risk_svc.current_equity = 3700.00
    risk_svc.day_start_equity = 3500.00
    risk_svc.day_peak_equity = 3700.00
    risk_svc.current_utc_date = "2026-09-07"  # Yesterday
    risk_svc._initialized = True

    mock_all["binance"].get_account_summary = AsyncMock(return_value={
        "total_equity": 3700.00,
        "available_balance": 3700.00,
        "wallet_balance": 3700.00,
        "unrealized_pnl": 0.0
    })

    # Update on today (2026-09-08) triggers midnight rollover
    metrics = await risk_svc.update_equity_metrics(force=True)
    # day_start_equity rolls over to current equity
    assert metrics["day_start_equity"] == 3700.00
    assert metrics["daily_pnl"] == 0.00
    assert metrics["daily_drawdown_pct"] == 0.00


@pytest.mark.asyncio
async def test_coordinator_reflection_agent_dynamic_status(mock_all):
    coord = AgentCouncilCoordinator(
        llm_client=mock_all["ollama"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )

    # 1. Initially IDLE
    status = coord.get_council_status()
    reflection_info = next(a for a in status["agents"] if a["name"] == "ReflectionAuditAgent")
    assert reflection_info["status"] == "IDLE"
    assert reflection_info["last_action"] == "Awaiting trade closure"

    # 2. Simulate historical hydration
    mock_all["db"].get_latest_reflections = AsyncMock(return_value=[
        {"trade_id": 42, "realized_pnl": 15.50, "outcome": "WIN", "reflection_notes": "Good TP exit"}
    ])
    await coord.reflection_agent.initialize_from_history()
    status_hydrated = coord.get_council_status()
    reflection_hydrated = next(a for a in status_hydrated["agents"] if a["name"] == "ReflectionAuditAgent")
    assert reflection_hydrated["status"] == "ACTIVE"
    assert "Trade #42" in reflection_hydrated["last_action"]
    assert "WIN" in reflection_hydrated["last_output"]

    # 3. Trigger trade reflection
    reflection = await coord.reflection_agent.reflect_on_trade(
        trade_id=43,
        symbol="BTCUSDT",
        side="LONG",
        entry_price=65000.0,
        exit_price=66000.0,
        realized_pnl=25.0,
        holding_time_minutes=30.0,
        original_reasoning="Trend follow breakout"
    )
    status_post_trade = coord.get_council_status()
    reflection_post = next(a for a in status_post_trade["agents"] if a["name"] == "ReflectionAuditAgent")
    assert reflection_post["status"] == "ACTIVE"
    assert "Trade #43" in reflection_post["last_action"]
    assert "+$25.00" in reflection_post["last_output"]
    assert reflection["outcome"] == "WIN"
    mock_all["db"].record_agent_reflection.assert_awaited()


@pytest.mark.asyncio
async def test_dynamic_leverage_execution_pipeline(mock_all):
    """Verifies end-to-end propagation of recommended_leverage from coordinator to execution service."""
    coord = AgentCouncilCoordinator(
        llm_client=mock_all["ollama"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"],
        risk_per_trade_pct=0.0028,
        dynamic_leverage_enabled=True,
        min_leverage=2,
        max_leverage=10,
        leverage_safety_buffer=0.075
    )
    mock_all["binance"].set_leverage = AsyncMock(return_value={"symbol": "BTCUSDT", "leverage": 8})

    deliberation = await coord.evaluate_market_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=62000.0,
        rsi=48.0,
        volume=2000.0,
        vol_sma=1000.0,
        atr=500.0,
        price_24h_change_pct=2.0,
        funding_rate=0.0004,
        best_bid=64990.0,
        best_ask=65010.0,
        order_book_imbalance=0.1,
        total_equity=3660.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0
    )

    assert deliberation["decision"] == "APPROVED"
    assert "recommended_leverage" in deliberation
    rec_lev = deliberation["recommended_leverage"]
    assert 2 <= rec_lev <= 10

    exec_svc = ExecutionService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )

    trade_res = await exec_svc.execute_approved_trade(
        symbol=deliberation["symbol"],
        action=deliberation["action"],
        entry_price=deliberation["entry_price"],
        stop_loss=deliberation["stop_loss"],
        take_profit=deliberation["take_profit"],
        quantity=deliberation["recommended_qty"],
        order_type="LIMIT",
        leverage=rec_lev
    )

    assert trade_res is not None
    assert trade_res["leverage"] == rec_lev
    mock_all["binance"].set_leverage.assert_awaited_with("BTCUSDT", rec_lev)
    mock_all["db"].record_trade_entry.assert_awaited()


@pytest.mark.asyncio
async def test_binance_client_algo_order_tr002_compliance():
    """Verifies that create_algo_order strictly strips quantity and reduceOnly when close_position=True (TR-002)."""
    client = BinanceFuturesClient(api_key="test_key", api_secret="test_secret")
    captured_params = {}

    async def mock_req(method, endpoint, params=None, signed=True):
        nonlocal captured_params
        captured_params = params or {}
        return {"code": 200, "msg": "success"}

    client._request = mock_req

    await client.create_algo_order(
        symbol="BTCUSDT",
        side="SELL",
        order_type="STOP_MARKET",
        trigger_price=64000.123,
        quantity=0.5,
        close_position=True
    )

    assert captured_params["closePosition"] == "true"
    assert "quantity" not in captured_params
    assert "reduceOnly" not in captured_params
    assert captured_params["triggerPrice"] == 64000.1  # Clamped to BTC tick size


@pytest.mark.asyncio
async def test_binance_client_create_order_auto_precision():
    """Verifies create_order automatically rounds price, stopPrice, and quantity."""
    client = BinanceFuturesClient(api_key="test_key", api_secret="test_secret")
    captured_params = {}

    async def mock_req(method, endpoint, params=None, signed=True):
        nonlocal captured_params
        captured_params = params or {}
        return {"code": 200, "msg": "success"}

    client._request = mock_req

    await client.create_order(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity=0.123456,
        price=65123.456,
        stop_price=64000.789
    )

    assert captured_params["quantity"] == 0.123
    assert captured_params["price"] == 65123.5
    assert captured_params["stopPrice"] == 64000.8


def test_binance_client_altcoin_precision_and_step():
    """Verifies precision rules for sub-dollar altcoins and penny coin contract steps."""
    client = BinanceFuturesClient()
    assert client.round_price("XRPUSDT", 0.54321) == 0.5432
    assert client.round_price("DOGEUSDT", 0.12345) == 0.1235
    assert client.round_price("BTCUSDT", 65000.456) == 65000.5

    assert client.round_quantity("DOGEUSDT", 0.5) == 1.0
    assert client.round_quantity("BTCUSDT", 0.0001) == 0.001
    assert client.round_quantity("ETHUSDT", 0.005) == 0.01


@pytest.mark.asyncio
async def test_close_position_manual_isolated_error_handling(mock_all):
    """Verifies that cancel_all_algo_orders is called even if cancel_all_open_orders fails, and trade leverage is preserved."""
    mock_all["binance"].cancel_all_open_orders.side_effect = RuntimeError("Open order cancel timeout")
    mock_all["binance"].get_ticker_price = AsyncMock(return_value=61000.0)
    mock_all["db"].get_open_trades = AsyncMock(return_value=[{
        "id": 42,
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry_price": 60000.0,
        "qty": 0.1,
        "leverage": 8
    }])

    events_emitted = []
    async def capture_event(event_name, payload):
        events_emitted.append((event_name, payload))

    mock_all["event_bus"].emit = capture_event

    exec_svc = ExecutionService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"],
        leverage=5
    )

    res = await exec_svc.close_position_manual("BTCUSDT")
    assert res["success"] is True
    # Verify algo orders cancellation was not skipped
    mock_all["binance"].cancel_all_algo_orders.assert_awaited_with("BTCUSDT")

    # Verify event emitted with actual trade leverage (8), not fallback (5)
    trade_closed_events = [p for name, p in events_emitted if name == "trade_closed"]
    assert len(trade_closed_events) == 1
    assert trade_closed_events[0]["leverage"] == 8
    assert trade_closed_events[0]["trade_id"] == 42


@pytest.mark.asyncio
async def test_emergency_panic_close_account_wide(mock_all):
    """Verifies that emergency_panic_close(symbol=None) flattens positions and cancels orders across all discovered symbols."""
    mock_all["db"].get_open_trades = AsyncMock(return_value=[{
        "id": 99,
        "symbol": "ETHUSDT",
        "side": "SHORT",
        "entry_price": 3500.0,
        "qty": 0.5,
        "leverage": 4
    }])
    mock_all["binance"].get_open_positions = AsyncMock(return_value=[{
        "symbol": "SOLUSDT",
        "side": "LONG",
        "size": 2.0,
        "entry_price": 140.0,
        "unrealized_pnl": 10.0,
        "leverage": 5
    }])

    exec_svc = ExecutionService(
        binance_client=mock_all["binance"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )

    result = await exec_svc.emergency_panic_close(symbol=None)
    assert result["success"] is True

    # Check both ETHUSDT and SOLUSDT orders were cancelled
    cancelled_symbols = {call.args[0] for call in mock_all["binance"].cancel_all_open_orders.await_args_list}
    assert "ETHUSDT" in cancelled_symbols
    assert "SOLUSDT" in cancelled_symbols

    # Check market close called for open position
    mock_all["binance"].close_position_market.assert_awaited_with("SOLUSDT", "LONG", 2.0)
    mock_all["db"].record_trade_exit.assert_awaited_once_with(
        trade_id=99,
        exit_price=3500.0,
        realized_pnl=0.0,
        commission=0.0
    )


@pytest.mark.asyncio
async def test_coordinator_emits_event_on_neutral_quant(mock_all):
    """Verifies coordinator emits agent_deliberation on event_bus even when quant strategist is NEUTRAL."""
    coord = AgentCouncilCoordinator(
        llm_client=mock_all["ollama"],
        db_service=mock_all["db"],
        event_bus=mock_all["event_bus"]
    )
    coord.quant_agent.analyze_setup = AsyncMock(return_value={"action": "NEUTRAL", "reason": "No edge"})

    events_emitted = []
    async def capture_event(event_name, payload):
        events_emitted.append((event_name, payload))

    mock_all["event_bus"].emit = capture_event

    delib = await coord.evaluate_market_setup(
        symbol="BTCUSDT",
        price=65000.0,
        ema_200=65000.0,
        rsi=50.0,
        volume=100.0,
        vol_sma=100.0,
        atr=100.0,
        price_24h_change_pct=0.0,
        funding_rate=0.0001,
        best_bid=64999.0,
        best_ask=65001.0,
        order_book_imbalance=0.0,
        total_equity=1000.0,
        daily_drawdown_pct=0.0,
        open_positions_count=0
    )

    assert delib["decision"] == "VETO"
    assert delib["quant_signal"] == "NEUTRAL"
    assert any(name == "agent_deliberation" for name, _ in events_emitted)

