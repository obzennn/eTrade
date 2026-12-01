import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.execution_service import ExecutionService
from src.backend.services.risk_service import RiskService
from src.backend.core.events import EventBus
from src.backend.services.db_service import DBService


@pytest.mark.asyncio
async def test_binance_client_set_margin_type_success():
    """Verifies that BinanceFuturesClient.set_margin_type correctly sends POST /fapi/v1/marginType with ISOLATED."""
    client = BinanceFuturesClient(api_key="real_key", api_secret="real_secret", testnet=True)
    client._request = AsyncMock(return_value={"code": 200, "msg": "success"})

    success = await client.set_margin_type("SOLUSDT", "ISOLATED")

    assert success is True
    client._request.assert_called_once_with(
        "POST",
        "/fapi/v1/marginType",
        {"symbol": "SOLUSDT", "marginType": "ISOLATED"},
        signed=True
    )


@pytest.mark.asyncio
async def test_binance_client_set_margin_type_handles_4046():
    """Verifies that BinanceFuturesClient.set_margin_type treats error -4046 (No need to change) as success."""
    client = BinanceFuturesClient(api_key="real_key", api_secret="real_secret", testnet=True)
    client._request = AsyncMock(side_effect=Exception("Binance API Error (400): {'code': -4046, 'msg': 'No need to change margin type.'}"))

    success = await client.set_margin_type("SOLUSDT", "ISOLATED")

    assert success is True


@pytest.mark.asyncio
async def test_binance_client_set_margin_type_other_error():
    """Verifies that unexpected errors return False without raising unhandled exceptions."""
    client = BinanceFuturesClient(api_key="real_key", api_secret="real_secret", testnet=True)
    client._request = AsyncMock(side_effect=Exception("Binance API Error (500): Internal server error"))

    success = await client.set_margin_type("SOLUSDT", "ISOLATED")

    assert success is False


@pytest.mark.asyncio
async def test_execution_service_enforces_isolated_margin(tmp_path):
    """Verifies that ExecutionService synchronizes ISOLATED margin type before placing entry order."""
    db_file = str(tmp_path / "test_exec.db")
    db = DBService(db_file)
    event_bus = EventBus()

    mock_client = MagicMock()
    mock_client.api_key = "test_key"
    mock_client.testnet = True
    mock_client.last_known_balance = 5000.0
    mock_client.set_margin_type = AsyncMock(return_value=True)
    mock_client.set_leverage = AsyncMock(return_value={"leverage": 5})
    mock_client.get_account_balance = AsyncMock(return_value=5000.0)
    mock_client.round_quantity = MagicMock(side_effect=lambda s, q: q)
    mock_client.round_price = MagicMock(side_effect=lambda s, p: p)
    mock_client.create_order = AsyncMock(return_value={"orderId": 12345, "status": "FILLED"})
    mock_client.create_algo_order = AsyncMock(return_value={"algoId": 999})
    mock_client.invalidate_positions_cache = MagicMock()

    service = ExecutionService(mock_client, db, event_bus, leverage=5)

    res = await service.execute_approved_trade(
        symbol="SOLUSDT",
        action="LONG",
        entry_price=120.0,
        stop_loss=118.0,
        take_profit=124.0,
        quantity=1.0,
        order_type="MARKET",
        leverage=5
    )

    assert res is not None
    assert res["status"] == "OPEN"
    mock_client.set_margin_type.assert_called_once_with("SOLUSDT", "ISOLATED")
    mock_client.set_leverage.assert_called_once_with("SOLUSDT", 5)


@pytest.mark.asyncio
async def test_execution_service_fail_closed_on_sl_failure(tmp_path):
    """
    TR-024: Verifies that if Stop-Loss algo order fails and retry fails,
    ExecutionService triggers an EMERGENCY FAIL-CLOSED ABORT:
    immediately liquidating the open position at market, cancelling orders,
    and returning None rather than leaving a naked position.
    """
    db_file = str(tmp_path / "test_fail_closed.db")
    db = DBService(db_file)
    event_bus = EventBus()

    mock_client = MagicMock()
    mock_client.api_key = "test_key"
    mock_client.testnet = True
    mock_client.last_known_balance = 5000.0
    mock_client.set_margin_type = AsyncMock(return_value=True)
    mock_client.set_leverage = AsyncMock(return_value={"leverage": 5})
    mock_client.get_account_balance = AsyncMock(return_value=5000.0)
    mock_client.round_quantity = MagicMock(side_effect=lambda s, q: q)
    mock_client.round_price = MagicMock(side_effect=lambda s, p: p)
    # Entry order succeeds
    mock_client.create_order = AsyncMock(return_value={"orderId": 12345, "status": "FILLED"})
    # Stop-Loss placement fails repeatedly on both attempts
    mock_client.create_algo_order = AsyncMock(side_effect=Exception("Binance Algo Error (-4129): Order rejected"))
    mock_client.close_position_market = AsyncMock(return_value={"orderId": 54321, "status": "FILLED"})
    mock_client.cancel_all_open_orders = AsyncMock(return_value={})
    mock_client.cancel_all_algo_orders = AsyncMock(return_value={})
    mock_client.invalidate_positions_cache = MagicMock()

    service = ExecutionService(mock_client, db, event_bus, leverage=5)

    with patch("asyncio.sleep", AsyncMock()):  # fast-forward retry sleep
        res = await service.execute_approved_trade(
            symbol="SOLUSDT",
            action="LONG",
            entry_price=120.0,
            stop_loss=118.0,
            take_profit=124.0,
            quantity=1.0,
            order_type="MARKET",
            leverage=5
        )

    # Must return None indicating aborted trade
    assert res is None

    # Verify FAIL-CLOSED Emergency Actions were triggered
    assert mock_client.create_algo_order.call_count == 2  # initial attempt + 1 retry
    mock_client.close_position_market.assert_called_once_with("SOLUSDT", "LONG", 1.0)
    mock_client.cancel_all_open_orders.assert_called_once_with("SOLUSDT")
    mock_client.cancel_all_algo_orders.assert_called_once_with("SOLUSDT")
    mock_client.invalidate_positions_cache.assert_called_once()

    # Verify trade in SQLite was marked as exited/aborted
    open_trades = await db.get_open_trades("SOLUSDT")
    assert len(open_trades) == 0


@pytest.mark.asyncio
async def test_execution_service_sl_retry_success(tmp_path):
    """Verifies that if Stop-Loss fails once but succeeds on retry, the trade remains active and is not aborted."""
    db_file = str(tmp_path / "test_retry_success.db")
    db = DBService(db_file)
    event_bus = EventBus()

    mock_client = MagicMock()
    mock_client.api_key = "test_key"
    mock_client.testnet = True
    mock_client.last_known_balance = 5000.0
    mock_client.set_margin_type = AsyncMock(return_value=True)
    mock_client.set_leverage = AsyncMock(return_value={"leverage": 5})
    mock_client.get_account_balance = AsyncMock(return_value=5000.0)
    mock_client.round_quantity = MagicMock(side_effect=lambda s, q: q)
    mock_client.round_price = MagicMock(side_effect=lambda s, p: p)
    mock_client.create_order = AsyncMock(return_value={"orderId": 12345, "status": "FILLED"})

    # Fail on first attempt (SL), succeed on 2nd attempt (SL), succeed on 3rd attempt (TP)
    mock_client.create_algo_order = AsyncMock(side_effect=[
        Exception("Temporary network glitch"),
        {"algoId": 101},  # SL success on retry
        {"algoId": 102}   # TP success
    ])
    mock_client.close_position_market = AsyncMock()

    service = ExecutionService(mock_client, db, event_bus, leverage=5)

    with patch("asyncio.sleep", AsyncMock()):
        res = await service.execute_approved_trade(
            symbol="SOLUSDT",
            action="LONG",
            entry_price=120.0,
            stop_loss=118.0,
            take_profit=124.0,
            quantity=1.0,
            order_type="MARKET",
            leverage=5
        )

    assert res is not None
    assert res["status"] == "OPEN"
    assert mock_client.close_position_market.call_count == 0  # no emergency abort needed


def test_risk_service_update_interval_sec_defaults_to_60s():
    """TR-020: Verifies that RiskService update_interval_sec defaults to 60.0s for disk I/O optimization."""
    mock_client = MagicMock()
    mock_db = MagicMock()
    rs = RiskService(mock_client, mock_db)
    assert rs.update_interval_sec == 60.0
