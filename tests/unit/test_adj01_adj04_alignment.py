"""Regression tests for ADJ-01 through ADJ-04 (session alignment, risk sizing, UI/API contract, rollover)."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.core.events import EventBus
from src.backend.main import app, bot as main_bot
from src.backend.services.binance_client import BinanceFuturesClient, SymbolSpec
from src.backend.services.db_service import DBService
from src.backend.services.execution_service import ExecutionService
from src.backend.services.market_screener import MarketScreener
from src.backend.services.risk_service import RiskService


# =====================================================================
# ADJ-01: Asian Session Defense (00:00-06:00 UTC) vs Display (00:00-08:00)
# =====================================================================


def test_adj01_get_session_info_separates_asian_defense_from_london_open():
    """03:00 UTC activates is_asia_defense; 07:30 UTC (London Open Prime) sets is_asia=True but is_asia_defense=False."""
    screener = MarketScreener(MagicMock())

    with patch("src.backend.services.market_screener.datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)
        asia_early = screener.get_session_info()
        assert asia_early["is_asia"] is True
        assert asia_early["is_asia_defense"] is True
        assert asia_early["is_london"] is False

        mock_dt.now.return_value = datetime(2026, 12, 8, 7, 30, tzinfo=timezone.utc)
        london_open = screener.get_session_info()
        assert london_open["is_asia"] is True
        assert london_open["is_london"] is True
        assert london_open["is_london_open_prime"] is True
        assert london_open["is_asia_defense"] is False


@pytest.mark.asyncio
async def test_adj01_bot_forwards_is_asia_defense_to_council(tmp_path):
    """TradingBot._on_kline_update must forward is_asia_defense (False at 07:30 UTC), not display is_asia."""
    cfg = Config()
    cfg.DB_PATH = str(tmp_path / "adj01_bot.db")
    cfg.BINANCE_API_KEY = ""
    cfg.TESTNET_API_KEY = ""
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.SYMBOL = "SOLUSDT"

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = ""
    bot.binance_client.is_banned = MagicMock(return_value=False)
    bot.binance_client.get_open_positions = AsyncMock(return_value=[])
    bot.risk_service.update_equity_metrics = AsyncMock(return_value={
        "total_equity": 100.0,
        "daily_drawdown_pct": 0.0,
        "killswitch_active": False,
    })
    bot.market_screener.get_session_info = MagicMock(return_value={
        "active_session": "LONDON SESSION (ACTIVE)",
        "is_asia": True,
        "is_asia_defense": False,
        "is_london": True,
    })
    bot.council_coordinator.evaluate_market_setup = AsyncMock(
        return_value={"decision": "VETO", "recommended_qty": 0.0}
    )

    try:
        await bot._on_kline_update({
            "symbol": "SOLUSDT",
            "price": 150.0,
            "candle_open_time": 12345678,
            "is_closed": True,
            "ema_200": 145.0,
            "rsi": 55.0,
            "atr": 1.5,
            "volume": 1000.0,
            "vol_sma": 800.0,
            "price_24h_change_pct": 2.0,
            "funding_rate": 0.0001,
            "best_bid": 149.9,
            "best_ask": 150.1,
            "order_book_imbalance": 0.1,
        })
        bot.council_coordinator.evaluate_market_setup.assert_awaited_once()
        assert bot.council_coordinator.evaluate_market_setup.call_args.kwargs["is_asia"] is False
    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()


# =====================================================================
# ADJ-02: RiskVetoAgent qty_precision, XRP 0.1 Step & Fallback Quantize
# =====================================================================


@pytest.mark.asyncio
async def test_adj02_risk_agent_symbol_spec_qty_precision_and_fallback_steps():
    """RiskVetoAgent honors SymbolSpec.qty_precision, uses 0.1 step for XRP, and quantizes fallback quantities."""
    agent = RiskVetoAgent(
        MagicMock(),
        risk_per_trade_pct=0.015,
        asian_session_defense_enabled=False,
        min_sl_pct=0.015,
        max_sl_pct=0.05,
    )

    # 1. SymbolSpec with qty_precision=1 and step_size=0.1 -> floors to 0.1 step
    sol_spec = SymbolSpec("SOLUSDT", tick_size=0.01, price_precision=2, step_size=0.1, min_qty=0.1, qty_precision=1, min_notional=5.0)
    res_spec = await agent.evaluate_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=150.0,
        stop_loss=147.0,  # dist = 3.0
        take_profit=156.0,
        rr_ratio=2.0,
        total_equity=250.0,  # 1.5% = 3.75 -> raw qty 1.25 -> quantized 1.2
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        symbol_spec=sol_spec,
    )
    assert res_spec["decision"] == "APPROVED"
    assert res_spec["recommended_qty"] == pytest.approx(1.2)

    # 2. Fallback XRPUSDT without symbol_spec -> step 0.1 (not 1.0)
    res_xrp = await agent.evaluate_trade(
        symbol="XRPUSDT",
        action="LONG",
        entry_price=2.0,
        stop_loss=1.96,  # dist = 0.04 (2.0%)
        take_profit=2.08,
        rr_ratio=2.0,
        total_equity=100.0,  # 1.5% = 1.50 -> raw qty = 37.5 -> 0.1 step preserves 37.5!
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        symbol_spec=None,
    )
    assert res_xrp["decision"] == "APPROVED"
    assert res_xrp["recommended_qty"] == pytest.approx(37.5)

    # 3. Fallback DOGEUSDT without symbol_spec -> step 1.0 integer quantized
    res_doge = await agent.evaluate_trade(
        symbol="DOGEUSDT",
        action="LONG",
        entry_price=0.20,
        stop_loss=0.195,  # dist = 0.005 (2.5%)
        take_profit=0.21,
        rr_ratio=2.0,
        total_equity=100.0,  # 1.5% = 1.50 -> 300; test fractional: equity 101 -> 1.515 / 0.005 = 303.0
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        symbol_spec=None,
    )
    assert res_doge["decision"] == "APPROVED"
    assert res_doge["recommended_qty"] == float(int(res_doge["recommended_qty"]))

    # 4. Fallback SOLUSDT without symbol_spec -> step 0.1 quantized (no 4-decimal tail)
    res_sol_fb = await agent.evaluate_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=150.0,
        stop_loss=147.0,
        take_profit=156.0,
        rr_ratio=2.0,
        total_equity=250.0,  # 3.75 / 3.0 = 1.25 -> floored to 1.2
        daily_drawdown_pct=0.0,
        open_positions_count=0,
        macro_regime="BULLISH",
        symbol_spec=None,
    )
    assert res_sol_fb["decision"] == "APPROVED"
    assert res_sol_fb["recommended_qty"] == pytest.approx(1.2)


# =====================================================================
# ADJ-03: StandardErrorResponse, Global /agents/evaluate & Reconciled PnL
# =====================================================================


def test_adj03_http_exception_returns_standard_error_envelope():
    """HTTPException raised in routes must serialize as StandardErrorResponse."""
    client = TestClient(app)
    resp = client.post(
        "/api/v1/settings/discord",
        json={"webhook_url": "https://attacker.example.com/hook", "enabled": True},
    )
    assert resp.status_code == 400
    body = resp.json()
    assert "error" in body
    assert body["error"]["code"] == "BAD_REQUEST"
    assert "Invalid Discord webhook URL" in body["error"]["message"]
    assert body["error"]["details"] == []


def test_adj03_evaluate_agent_council_enforces_account_wide_position_limit():
    """POST /api/v1/agents/evaluate checks account-wide positions, vetoing ETHUSDT when SOLUSDT is open."""
    orig_get_pos = main_bot.binance_client.get_open_positions
    orig_get_funding = main_bot.binance_client.get_funding_rate
    orig_get_open = main_bot.db.get_open_trades
    orig_update_eq = main_bot.risk_service.update_equity_metrics
    orig_log = main_bot.db.log_agent_deliberation
    orig_retro = main_bot.db.get_formatted_retrospective_context
    orig_losses = main_bot.db.get_recent_consecutive_losses
    orig_llm = main_bot.council_coordinator.quant_agent.client

    try:
        main_bot.binance_client.get_open_positions = AsyncMock(
            return_value=[{"symbol": "SOLUSDT", "side": "LONG", "size": 1.0, "entry_price": 150.0}]
        )
        main_bot.binance_client.get_funding_rate = AsyncMock(return_value=0.0001)
        main_bot.db.get_open_trades = AsyncMock(return_value=[])
        main_bot.risk_service.update_equity_metrics = AsyncMock(return_value={
            "total_equity": 100.0,
            "daily_drawdown_pct": 0.0,
        })
        main_bot.db.log_agent_deliberation = AsyncMock()
        main_bot.db.get_formatted_retrospective_context = AsyncMock(return_value="")
        main_bot.db.get_recent_consecutive_losses = AsyncMock(return_value={"consecutive_losses": 0})
        mock_llm = MagicMock()
        mock_llm.generate_json = AsyncMock(return_value={
            "action": "LONG",
            "entry_price": 2500.0,
            "stop_loss": 2450.0,
            "take_profit": 2600.0,
            "confidence": 0.9,
            "reasoning": "Bullish setup",
        })
        main_bot.council_coordinator.quant_agent.client = mock_llm

        client = TestClient(app)
        resp = client.post(
            "/api/v1/agents/evaluate",
            json={
                "symbol": "ETHUSDT",
                "proposed_action": "LONG",
                "price": 2500.0,
                "rsi": 55.0,
                "ema_200": 2400.0,
                "volume": 1000.0,
                "vol_sma": 800.0,
                "atr": 25.0,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["decision"] == "VETO"
        assert "Maximum concurrent positions" in (data["details"].get("risk_reason") or "")
    finally:
        main_bot.binance_client.get_open_positions = orig_get_pos
        main_bot.binance_client.get_funding_rate = orig_get_funding
        main_bot.db.get_open_trades = orig_get_open
        main_bot.risk_service.update_equity_metrics = orig_update_eq
        main_bot.db.log_agent_deliberation = orig_log
        main_bot.db.get_formatted_retrospective_context = orig_retro
        main_bot.db.get_recent_consecutive_losses = orig_losses
        main_bot.council_coordinator.quant_agent.client = orig_llm


@pytest.mark.asyncio
async def test_adj03_close_position_manual_returns_settled_realized_pnl(tmp_path):
    """close_position_manual must return post-settlement realized_pnl instead of pre-close unrealized_pnl."""
    db = DBService(str(tmp_path / "adj03_manual.db"))
    bus = EventBus()
    await db.record_trade_entry("SOLUSDT", "LONG", 100.0, 2.0, 98.0, 104.0, leverage=5)

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    client = MagicMock(spec=BinanceFuturesClient)
    client.api_key = "live_key_stub"
    client.is_banned = MagicMock(return_value=False)
    client.round_price = MagicMock(side_effect=lambda _s, p: round(float(p), 2))
    client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "SOLUSDT", "side": "LONG", "size": 2.0, "entry_price": 100.0, "unrealized_pnl": 3.50}
    ])
    client.close_position_market = AsyncMock(return_value={"status": "FILLED"})
    client.cancel_all_open_orders = AsyncMock(return_value={})
    client.cancel_all_algo_orders = AsyncMock(return_value={})
    client.invalidate_positions_cache = MagicMock()
    client.get_ticker_price = AsyncMock(return_value=102.0)
    client.get_latest_user_trades = AsyncMock(return_value=[
        {"id": 1, "side": "SELL", "price": "102.50", "qty": "2.0", "commission": "0.10", "realizedPnl": "5.00", "time": now_ms}
    ])

    svc = ExecutionService(client, db, bus, leverage=5)
    res = await svc.close_position_manual("SOLUSDT")
    assert res["success"] is True
    assert res["realized_pnl"] == pytest.approx(5.00)


# =====================================================================
# ADJ-04: Rollover Fetch Order, Cancel Guard & 1.5% Copy Alignment
# =====================================================================


@pytest.mark.asyncio
async def test_adj04_utc_rollover_fetches_live_equity_before_reset(tmp_path):
    """UTC midnight rollover must fetch fresh live_equity FIRST before setting day_start_equity & day_peak_equity."""
    db = DBService(str(tmp_path / "adj04_rollover.db"))
    mock_client = MagicMock(spec=BinanceFuturesClient)
    mock_client.api_key = "live_key_stub"
    mock_client.is_banned = MagicMock(return_value=False)
    mock_client.get_account_summary = AsyncMock(return_value={
        "total_equity": 125.0,
        "available_balance": 125.0,
        "wallet_balance": 125.0,
        "unrealized_pnl": 0.0,
    })

    risk = RiskService(mock_client, db, max_daily_drawdown_pct=0.04)
    risk.current_utc_date = "2026-12-07"
    risk.current_equity = 100.0
    risk.day_start_equity = 100.0
    risk.day_peak_equity = 108.0
    risk.killswitch_active = True
    risk._initialized = True

    metrics = await risk.update_equity_metrics(force=False)
    assert metrics["total_equity"] == pytest.approx(125.0)
    assert metrics["day_start_equity"] == pytest.approx(125.0)
    assert metrics["peak_equity"] == pytest.approx(125.0)
    assert metrics["daily_pnl"] == pytest.approx(0.0)
    assert metrics["killswitch_active"] is False


@pytest.mark.asyncio
async def test_adj04_cancel_all_open_orders_paper_guard_and_1_5pct_copy():
    """Paper-mode cancel_all_open_orders avoids network call, and BTC lock reason cites 1.5% risk rule."""
    client = BinanceFuturesClient(api_key="", api_secret="", testnet=True)
    client._request = AsyncMock()
    try:
        res = await client.cancel_all_open_orders("SOLUSDT")
        assert res == {"code": 200, "msg": "success"}
        client._request.assert_not_awaited()

        eligible, reason, _ = client.evaluate_capital_eligibility("BTCUSDT", 80000.0, 100.0)
        assert eligible is False
        assert "1.5% risk rule" in reason

        screener = MarketScreener(client, watchlist=["BTCUSDT"], btc_min_equity=300.0)
        fb = screener._build_fallback_report(100.0)
        assert "1.5% risk rule" in fb["items"][0]["capital_lock_reason"]
    finally:
        await client.close()
