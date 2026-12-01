"""
Hermetic Unit Tests for Rate-Limit Storm Prevention, Outbound Spacing Pacer,
and Atomic Exchange-First Software Trade Settlement.

Traceability Matrix:
- Technical Rule: TR-032 (TR-032.1, TR-032.2, TR-032.3, TR-032.4, TR-032.5)
- Architecture Decision Record: ADR-027
- Business Rules: BR-002 (Daily Drawdown Killswitch), BR-022 (5x Max Leverage), BR-023 ($35 Risk Ceiling)
"""

import asyncio
from datetime import datetime, timezone, timedelta
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.backend.agents.llm_client import LLMClient
from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot
from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.risk_service import RiskService
from src.backend.utils.logger import setup_logger


@pytest.mark.asyncio
async def test_tr032_1_unified_account_wide_position_cache_and_symbol_filter():
    """
    TR-032.1 / ADR-027: Unified account-wide position cache and in-memory symbol filtering.
    
    Verifies that get_open_positions() fetches positionRisk once without symbol parameter (params={}),
    populates the unified 30.0s TTL cache, and filters in-memory for requested symbols without
    triggering duplicate signed REST calls.
    """
    client = BinanceFuturesClient(api_key="test_k", api_secret="test_s")
    client._request = AsyncMock(return_value=[
        {
            "symbol": "SOLUSDT",
            "positionAmt": "17.4",
            "entryPrice": "102.19",
            "markPrice": "102.94",
            "unRealizedProfit": "13.05",
            "leverage": "5"
        },
        {
            "symbol": "BTCUSDT",
            "positionAmt": "-0.02",
            "entryPrice": "68000.0",
            "markPrice": "67800.0",
            "unRealizedProfit": "4.0",
            "leverage": "5"
        },
        {
            "symbol": "ETHUSDT",
            "positionAmt": "0.0",
            "entryPrice": "0.0",
            "markPrice": "2500.0",
            "unRealizedProfit": "0.0",
            "leverage": "5"
        }
    ])

    try:
        # Rapid sequential calls for different symbols and account-wide
        sol_pos = await client.get_open_positions("SOLUSDT")
        btc_pos = await client.get_open_positions("BTCUSDT")
        eth_pos = await client.get_open_positions("ETHUSDT")
        all_pos = await client.get_open_positions()

        # TR-032.1: Exactly one unified account-wide REST call dispatched
        assert client._request.await_count == 1
        client._request.assert_awaited_once_with("GET", "/fapi/v2/positionRisk", {}, signed=True)

        # In-memory symbol filtering assertions
        assert sol_pos is not None
        assert len(sol_pos) == 1
        assert sol_pos[0]["symbol"] == "SOLUSDT"
        assert sol_pos[0]["side"] == "LONG"
        assert sol_pos[0]["size"] == 17.4
        assert sol_pos[0]["entry_price"] == 102.19
        assert sol_pos[0]["mark_price"] == 102.94
        assert sol_pos[0]["unrealized_pnl"] == 13.05

        assert btc_pos is not None
        assert len(btc_pos) == 1
        assert btc_pos[0]["symbol"] == "BTCUSDT"
        assert btc_pos[0]["side"] == "SHORT"
        assert btc_pos[0]["size"] == 0.02
        assert btc_pos[0]["entry_price"] == 68000.0

        # Zero-size position (ETHUSDT) filtered out
        assert eth_pos is not None
        assert eth_pos == []

        # Account-wide query returns both active non-zero positions
        assert all_pos is not None
        assert len(all_pos) == 2
        active_symbols = {p["symbol"] for p in all_pos}
        assert active_symbols == {"SOLUSDT", "BTCUSDT"}

    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr032_1_account_summary_cache_and_order_mutation_invalidation():
    """
    TR-032.1 / ADR-027: Account summary 15.0s TTL cache and state-mutating cache invalidation.
    
    Verifies that get_account_summary() caches /fapi/v2/account metrics and that mutating
    operations (create_algo_order, cancel_all_open_orders) invalidate both positions and
    account summary caches immediately.
    """
    client = BinanceFuturesClient(api_key="test_k", api_secret="test_s")
    client._request = AsyncMock(return_value={
        "totalMarginBalance": "3557.50",
        "availableBalance": "3500.00",
        "totalWalletBalance": "3557.50",
        "totalUnrealizedProfit": "13.05"
    })

    try:
        # Rapid calls within 15.0s TTL
        summary1 = await client.get_account_summary()
        summary2 = await client.get_account_summary()

        assert client._request.await_count == 1
        assert summary1["total_equity"] == 3557.50
        assert summary2["total_equity"] == 3557.50
        assert client._account_summary_cache is not None

        # Pre-populate positions cache
        client._positions_cache = [{"symbol": "SOLUSDT", "size": 17.4}]
        client._positions_cache_time = time.time()

        # 1. State mutation: create_algo_order must invalidate both caches
        client._request.return_value = {"code": 200, "msg": "success"}
        await client.create_algo_order(
            symbol="SOLUSDT",
            side="SELL",
            order_type="STOP_MARKET",
            trigger_price=100.0,
            close_position=True
        )
        assert client._positions_cache is None
        assert client._account_summary_cache is None

        # Re-populate caches
        client._positions_cache = [{"symbol": "BTCUSDT", "size": 0.02}]
        client._positions_cache_time = time.time()
        client._account_summary_cache = {"total_equity": 3557.50}
        client._account_summary_cache_time = time.time()

        # 2. State mutation: cancel_all_open_orders must invalidate both caches
        await client.cancel_all_open_orders("SOLUSDT")
        assert client._positions_cache is None
        assert client._account_summary_cache is None

    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr032_1_outbound_request_pacer_enforces_min_spacing():
    """
    TR-032.1 / ADR-027: Async outbound request pacer enforces minimum inter-request interval.
    
    Verifies that _pace_outbound_request() enforces the minimum interval spacing (tested with 50ms),
    preventing concurrent coroutines from bursting against exchange rate limits.
    """
    client = BinanceFuturesClient(api_key="test_k", api_secret="test_s")
    client._min_request_interval = 0.05  # 50ms pacing for fast test

    try:
        t0 = time.monotonic()
        await client._pace_outbound_request()
        await client._pace_outbound_request()
        await client._pace_outbound_request()
        elapsed = time.monotonic() - t0

        # 3 sequential requests with 50ms spacing must take >= 90ms total
        assert elapsed >= 0.09, f"Pacer failed to space requests adequately: {elapsed:.4f}s < 0.09s"

    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr032_2_zero_automatic_mid_ban_probing_and_manual_probe_ban_timestamp_update():
    """
    TR-032.2 / ADR-027: Zero automatic mid-ban probing and operator manual probe timestamp parsing.
    
    Verifies that get_open_positions() strictly refrains from dispatching probe_circuit_breaker()
    during an active IP ban, and that manual probe_circuit_breaker() extracts the banned-until timestamp
    from HTTP 418 error responses to recalibrate client.banned_until.
    """
    client = BinanceFuturesClient(api_key="test_k", api_secret="test_s")
    client.banned_until = time.time() + 300.0
    client.probe_circuit_breaker = AsyncMock(return_value=True)

    try:
        # Querying positions while banned must return None without probing circuit breaker
        res = await client.get_open_positions("SOLUSDT")
        assert res is None
        assert client.probe_circuit_breaker.await_count == 0

        # Test manual probe parsing HTTP 418 timestamp
        manual_client = BinanceFuturesClient(api_key="test_k", api_secret="test_s")
        manual_client.banned_until = time.time() + 300.0

        mock_resp = MagicMock()
        mock_resp.status = 418
        mock_resp.json = AsyncMock(return_value={
            "code": -1003,
            "msg": "Way too many requests; IP banned until 4102444800000."
        })
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=mock_resp)
        cm.__aexit__ = AsyncMock(return_value=None)
        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=cm)
        manual_client._get_session = AsyncMock(return_value=mock_session)

        probed = await manual_client.probe_circuit_breaker()
        assert probed is False
        assert manual_client.banned_until == 4102444800.0

        await manual_client.close()

    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr032_3_risk_service_ban_snapshot_throttling_and_single_call_balance_guard():
    """
    TR-032.3 / ADR-027: Ban-resilient SQLite snapshot throttling and single-call balance guard.
    
    Verifies that during active rate-limit bans, RiskService throttles record_pnl_snapshot writes
    to at most once per 60.0s interval across rapid WebSocket ticks, and _fetch_exchange_balances()
    does not dispatch fallback get_account_balance() or get_open_positions() calls.
    """
    client = BinanceFuturesClient(api_key="k", api_secret="s")
    client.last_known_equity = 3557.50
    client.banned_until = time.time() + 600.0
    client.get_account_balance = AsyncMock()
    client.get_open_positions = AsyncMock()

    mock_db = MagicMock()
    mock_db.record_pnl_snapshot = AsyncMock()

    risk = RiskService(binance_client=client, db_service=mock_db)
    risk.current_equity = 3557.50
    risk.day_start_equity = 3545.00
    risk.day_peak_equity = 3560.00
    risk._initialized = True
    risk._sanitized_artifacts = True

    try:
        # Simulate 10 rapid 2-second WebSocket ticks calling update_equity_metrics while banned
        for _ in range(10):
            await risk.update_equity_metrics(force=False)

        # TR-032.3: Snapshot writing must be throttled to exactly 1 write (not 10 writes)
        assert mock_db.record_pnl_snapshot.await_count == 1

        # TR-032.3: Single-call balance guard: fallback balance & position calls must not occur while banned
        balances = await risk._fetch_exchange_balances()
        assert client.get_account_balance.await_count == 0
        assert client.get_open_positions.await_count == 0

    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr032_4_atomic_software_exit_deferral_on_ban_or_error_vs_2022_settlement():
    """
    TR-032.4 / ADR-027: Atomic exchange-first software trade exit settlement.
    
    Verifies that software exits (Stagnation Exit, Trailing Stop) are deferred (keeping trade
    open in SQLite, active_trade_peaks intact, and exchange Algo SL/TP untouched) if an exchange
    rate-limit ban is active (Case A) or a transient REST error occurs (Case B).
    Only upon successful exchange close (Case C) does settlement proceed to remove peak state,
    cancel algo orders, and record trade exit in SQLite.
    """
    cfg = Config()
    cfg.DB_PATH = ":memory:"
    cfg.DISCORD_ENABLED = False
    cfg.DISCORD_BOT_TOKEN = ""
    cfg.BINANCE_API_KEY = "live_key"
    cfg.STAGNATION_EXIT_ENABLED = True
    cfg.MAX_HOLDING_HOURS = 6.0
    cfg.STAGNATION_MIN_PROFIT_R = 0.1

    bot = TradingBot(config=cfg)
    bot.running = True
    bot.binance_client.api_key = "live_key"

    now_utc = datetime.now(timezone.utc)
    entry_time_str = (now_utc - timedelta(hours=6.5)).strftime("%Y-%m-%d %H:%M:%S")

    # Trade 42: SOLUSDT LONG floating in profit (+0.49 R) after 6.5h holding (stagnation threshold >= 6.0h)
    trade_42 = {
        "id": 42,
        "symbol": "SOLUSDT",
        "side": "LONG",
        "entry_price": 102.19,
        "qty": 17.4,
        "stop_loss": 100.66,
        "take_profit": 105.26,
        "entry_time": entry_time_str,
        "created_at": entry_time_str
    }

    bot.db.get_open_trades = AsyncMock(return_value=[trade_42])
    bot.active_trade_peaks[42] = {
        "peak_price": 103.10,
        "breakeven_set": False,
        "trailing_active": False,
        "trailing_stop": 0.0
    }
    bot.binance_client.get_open_positions = AsyncMock(return_value=[
        {"symbol": "SOLUSDT", "size": 17.4, "side": "LONG", "entry_price": 102.19}
    ])
    bot.binance_client.cancel_all_open_orders = AsyncMock()
    bot.binance_client.cancel_all_algo_orders = AsyncMock()
    bot.binance_client.get_latest_user_trades = AsyncMock(return_value=[])
    bot.db.record_trade_exit = AsyncMock()

    try:
        # Case A: Rate-Limit Ban Active -> Software exit must be deferred
        bot.binance_client.is_banned = MagicMock(return_value=True)
        bot.binance_client.close_position_market = AsyncMock()

        await bot._check_active_positions(current_price=102.94, symbol="SOLUSDT", atr=0.8)

        assert bot.binance_client.close_position_market.await_count == 0
        assert bot.db.record_trade_exit.await_count == 0
        assert bot.binance_client.cancel_all_algo_orders.await_count == 0
        assert 42 in bot.active_trade_peaks

        # Case B: Transient Close Failure / HTTP 418 -> Software exit must be deferred
        bot.db.record_trade_exit.reset_mock()
        bot.binance_client.cancel_all_algo_orders.reset_mock()
        bot.binance_client.is_banned = MagicMock(return_value=False)
        bot.binance_client.close_position_market = AsyncMock(side_effect=Exception("HTTP 418 rate limit"))

        await bot._check_active_positions(current_price=102.94, symbol="SOLUSDT", atr=0.8)

        assert bot.binance_client.close_position_market.await_count == 1
        assert bot.db.record_trade_exit.await_count == 0
        assert bot.binance_client.cancel_all_algo_orders.await_count == 0
        assert 42 in bot.active_trade_peaks

        # Case C: Exchange Close Succeeds -> Settlement proceeds atomically
        bot.db.record_trade_exit.reset_mock()
        bot.binance_client.cancel_all_algo_orders.reset_mock()
        bot.binance_client.close_position_market = AsyncMock(return_value={"status": "FILLED"})

        await bot._check_active_positions(current_price=102.94, symbol="SOLUSDT", atr=0.8)

        assert bot.db.record_trade_exit.await_count == 1
        assert bot.binance_client.cancel_all_algo_orders.await_count == 1
        assert 42 not in bot.active_trade_peaks

        # Case D: Exchange returns -2022 ReduceOnly (already closed on exchange) -> Settlement proceeds cleanly
        bot.db.record_trade_exit.reset_mock()
        bot.binance_client.cancel_all_algo_orders.reset_mock()
        bot.active_trade_peaks[42] = {
            "peak_price": 103.10,
            "breakeven_set": False,
            "trailing_active": False,
            "trailing_stop": 0.0
        }
        bot.binance_client.close_position_market = AsyncMock(
            side_effect=Exception("BinanceAPIException: code=-2022 ReduceOnly Order is rejected")
        )

        await bot._check_active_positions(current_price=102.94, symbol="SOLUSDT", atr=0.8)

        assert bot.db.record_trade_exit.await_count == 1
        assert bot.binance_client.cancel_all_algo_orders.await_count == 1
        assert 42 not in bot.active_trade_peaks

    finally:
        await bot.binance_client.close()
        await bot.llm_client.close()
        await bot.discord_notifier.close()


def test_tr032_5_idempotent_sanitized_file_logger_and_60s_llm_health_ttl(tmp_path: Path):
    """
    TR-032.5 / ADR-027: Idempotent root/named rotating file logger, secret sanitization, and 60s LLM health TTL.
    
    Verifies that LLMClient enforces a 60.0s health cache TTL, setup_logger() attaches
    RotatingFileHandler idempotently without duplicate handlers, and SanitizedFormatter
    masks API keys, HMAC signatures, and Discord webhook URLs.
    """
    # 1. LLM Client Health Check TTL verification (TR-032.5)
    llm = LLMClient()
    assert llm._health_cache_ttl == 60.0

    # 2. Idempotent RotatingFileHandler attachment and secret sanitization (TR-032.5)
    log_file = tmp_path / "bot_test.log"
    logger_name = "TradeEngine.TestSanitizerLogger"
    test_logger = setup_logger(logger_name, log_file=log_file)

    # Calling setup_logger a second time must NOT create duplicate file handlers
    setup_logger(logger_name, log_file=log_file)

    try:
        resolved_log = str(log_file.resolve())
        rf_handlers = [
            h for h in test_logger.handlers
            if isinstance(h, RotatingFileHandler) and str(Path(getattr(h, "baseFilename", "")).resolve()) == resolved_log
        ]
        assert len(rf_handlers) == 1, f"Expected exactly 1 RotatingFileHandler, found {len(rf_handlers)}"

        # Emit log message with sensitive credentials
        sensitive_msg = (
            "Auth audit: api_key=mySuperSecret123 "
            "signature=deadbeef0123456789abcdef "
            "https://discord.com/api/webhooks/123456/secretWebhookTokenXYZ"
        )
        test_logger.info(sensitive_msg)

    finally:
        # Flush, close, and cleanly detach handler to avoid file lock on Windows
        for h in list(test_logger.handlers):
            if isinstance(h, RotatingFileHandler):
                h.flush()
                h.close()
                test_logger.removeHandler(h)

    # Verify log output on disk is properly masked
    content = log_file.read_text(encoding="utf-8")
    assert "[REDACTED]" in content
    assert "mySuperSecret123" not in content
    assert "deadbeef0123456789abcdef" not in content
    assert "secretWebhookTokenXYZ" not in content
