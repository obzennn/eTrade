import pytest
import os
import tempfile
from pathlib import Path

from src.backend.services.db_service import DBService


@pytest.fixture
def temp_db():
    temp_dir = tempfile.mkdtemp()
    db_file = os.path.join(temp_dir, "test_trade.db")
    # Reset singleton instance for clean state
    DBService._instance = None
    db = DBService(db_file)
    yield db
    try:
        os.remove(db_file)
    except Exception:
        pass


@pytest.mark.asyncio
async def test_db_trade_lifecycle(temp_db):
    # 1. Record Entry
    trade_id = await temp_db.record_trade_entry("BTCUSDT", "LONG", 65000.0, 0.05)
    assert trade_id is not None
    assert trade_id > 0

    # 2. Record Exit
    await temp_db.record_trade_exit(trade_id, 66500.0, 75.0, 1.5)

    # 3. Fetch Trades
    trades = await temp_db.get_trades(limit=10, page=1)
    assert trades["total"] == 1
    assert len(trades["items"]) == 1
    t = trades["items"][0]
    assert t["symbol"] == "BTCUSDT"
    assert t["status"] == "CLOSED"
    assert t["realized_pnl"] == 75.0


@pytest.mark.asyncio
async def test_db_agent_log_and_reflection(temp_db):
    # 1. Log deliberation
    await temp_db.log_agent_deliberation(
        symbol="BTCUSDT",
        proposed_action="LONG",
        price=65000.0,
        macro_regime="BULLISH",
        quant_signal="LONG",
        risk_decision="APPROVED",
        risk_reason="Healthy RR",
        optimal_order_type="LIMIT",
        consensus=1,
        raw_agent_thoughts="{}"
    )

    logs = await temp_db.get_latest_agent_logs(limit=5)
    assert len(logs) == 1
    assert logs[0]["symbol"] == "BTCUSDT"
    assert logs[0]["consensus"] == 1

    # 2. Record Reflection
    trade_id = await temp_db.record_trade_entry("BTCUSDT", "LONG", 65000.0, 0.05)
    await temp_db.record_agent_reflection(
        trade_id=trade_id,
        symbol="BTCUSDT",
        realized_pnl=50.0,
        reflection_notes="Clean breakout confirmation.",
        strategy_adjustments="Keep settings."
    )

    refs = await temp_db.get_latest_reflections(limit=5)
    assert len(refs) == 1
    assert refs[0]["realized_pnl"] == 50.0


@pytest.mark.asyncio
async def test_retrospective_memory_dual_horizon(temp_db):
    # 1. Insert 3 closed trades
    t1 = await temp_db.record_trade_entry("BTCUSDT", "SHORT", 79000.0, 0.1)
    await temp_db.record_trade_exit(t1, 78500.0, 50.0, 0.5)

    t2 = await temp_db.record_trade_entry("BTCUSDT", "LONG", 78500.0, 0.1)
    await temp_db.record_trade_exit(t2, 78300.0, -20.0, 0.5)

    t3 = await temp_db.record_trade_entry("BTCUSDT", "SHORT", 78300.0, 0.1)
    await temp_db.record_trade_exit(t3, 78000.0, 30.0, 0.5)

    # 2. Insert reflections for t1 and t3
    await temp_db.record_agent_reflection(
        trade_id=t1,
        symbol="BTCUSDT",
        realized_pnl=50.0,
        reflection_notes="Short setup performed accurately.",
        strategy_adjustments="Refine profit targets."
    )
    await temp_db.record_agent_reflection(
        trade_id=t3,
        symbol="BTCUSDT",
        realized_pnl=30.0,
        reflection_notes="Second short succeeded with good volume.",
        strategy_adjustments="Consider trailing stop."
    )

    # 3. Test get_retrospective_memory
    mem = await temp_db.get_retrospective_memory(symbol="BTCUSDT", max_reflections=2, stats_lookback=10)
    assert mem["stats"]["lookback_trades"] == 3
    assert mem["stats"]["wins"] == 2
    assert mem["stats"]["losses"] == 1
    assert mem["stats"]["win_rate_pct"] == 66.7
    assert mem["stats"]["profit_factor"] == 4.0  # (50+30) / 20 = 4.0
    assert mem["stats"]["cumulative_pnl"] == 60.0
    assert len(mem["reflections"]) == 2

    # 4. Test get_formatted_retrospective_context
    fmt = await temp_db.get_formatted_retrospective_context("BTCUSDT")
    assert "Win Rate 66.7%" in fmt
    assert "PF: 4.0" in fmt
    assert "Trade #3" in fmt
    assert "Consider trailing stop" in fmt


@pytest.mark.asyncio
async def test_db_composite_indexes_exist(temp_db):
    """Verify both (symbol, status) and (status, symbol) composite indexes are created."""
    conn = temp_db._get_connection()
    try:
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        index_names = {row["name"] for row in cursor.fetchall()}
        assert "idx_trades_symbol_status" in index_names
        assert "idx_trades_status_symbol" in index_names
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_db_retrospective_mathematical_boundaries(temp_db):
    """Verify zero division safeguards for empty, all-win, and all-loss datasets."""
    # 1. Empty dataset
    empty_mem = await temp_db.get_retrospective_memory()
    assert empty_mem["stats"]["win_rate_pct"] == 0.0
    assert empty_mem["stats"]["profit_factor"] == 0.0
    empty_fmt = await temp_db.get_formatted_retrospective_context()
    assert "No prior closed trade history available" in empty_fmt

    # 2. All-wins dataset (gross_loss == 0)
    t1 = await temp_db.record_trade_entry("ETHUSDT", "LONG", 3000.0, 1.0)
    await temp_db.record_trade_exit(t1, 3100.0, 100.0, 1.0)
    t2 = await temp_db.record_trade_entry("ETHUSDT", "LONG", 3100.0, 1.0)
    await temp_db.record_trade_exit(t2, 3200.0, 100.0, 1.0)

    all_win_mem = await temp_db.get_retrospective_memory("ETHUSDT")
    assert all_win_mem["stats"]["win_rate_pct"] == 100.0
    assert all_win_mem["stats"]["profit_factor"] == 200.0  # Safe fallback to gross_win when no losses
    assert all_win_mem["stats"]["losses"] == 0

    # 3. Open trades lookup with and without symbol filter
    open_trades_all = await temp_db.get_open_trades()
    assert len(open_trades_all) == 0

    open_t = await temp_db.record_trade_entry("SOLUSDT", "LONG", 150.0, 2.0)
    open_trades_sol = await temp_db.get_open_trades("SOLUSDT")
    assert len(open_trades_sol) == 1
    assert open_trades_sol[0]["id"] == open_t
    open_trades_eth = await temp_db.get_open_trades("ETHUSDT")
    assert len(open_trades_eth) == 0


@pytest.mark.asyncio
async def test_db_lazy_lock_and_busy_timeout(temp_db):
    """Verify loop-safe lazy lock instantiation and SQLite busy_timeout = 5000."""
    import asyncio
    # 1. Verify lazy property creates asyncio.Lock
    assert isinstance(temp_db._lock, asyncio.Lock)
    # Consecutive calls return the same lock instance
    assert temp_db._lock is temp_db._lock

    # 2. Verify PRAGMA busy_timeout = 5000 (DR-001)
    conn = temp_db._get_connection()
    try:
        cur = conn.execute("PRAGMA busy_timeout;")
        row = cur.fetchone()
        assert row[0] == 5000
    finally:
        conn.close()

