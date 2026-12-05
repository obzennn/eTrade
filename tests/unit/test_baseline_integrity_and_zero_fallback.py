"""
Unit Tests for TR-031 / ADR-026 Baseline Integrity and Zero-Fallback Guarantees
================================================================================
Ref:
  - Technical Rule: TR-031 (Zero-Fake-Balance Authenticated Fallback, Self-Healing Intraday Baseline & Global Pytest DB Isolation Protocol)
  - Architecture Decision Record: ADR-026 (Daily PnL Baseline Integrity, Authenticated Zero-Fallback & Global Pytest DB Isolation)
  - Business Rules: BR-002 (Daily Drawdown Killswitch), BR-022 (5x Leverage Ceiling), BR-023 ($35 Dollar Risk Ceiling)

These tests verify:
1. Authenticated BinanceFuturesClient never returns synthetic 1000.0/10000.0 fallback balances on network drops or rate-limit bans.
2. Unauthenticated paper/mock mode preserves the 1000.0 default simulation balance.
3. DBService filters out >35% synthetic baseline artifacts (1000.0/10000.0) for accounts near $3,535.
4. DBService legitimately preserves 1000.0 baselines for actual ~$1,000 accounts (<=35% divergence).
5. DBService.sanitize_corrupted_pnl_snapshots correctly purges artifact rows and recalibrates daily PnL.
6. RiskService self-heals in-memory poisoned baselines when receiving real account equity.
7. Pytest session database isolation guarantees zero test contamination into production etrade.db.
"""

import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.services.db_service import DBService
from src.backend.services.risk_service import RiskService


@pytest.mark.asyncio
async def test_tr031_authenticated_binance_client_never_returns_fake_1000_fallback():
    """
    Ref: TR-031 / ADR-026 Rule 1 (Authenticated Zero-Fallback Guarantee)
    Given: An authenticated BinanceFuturesClient (api_key="live_key", api_secret="live_secret")
    When: Network drops (RuntimeError) or rate-limit bans occur
    Then: Returns 0.0 or last_known_equity, NEVER synthetic paper 1000.0/10000.0 fallback.
    """
    client = BinanceFuturesClient(api_key="live_key", api_secret="live_secret", testnet=True)
    client._request = AsyncMock(side_effect=RuntimeError("network down"))

    try:
        # 1. Uncached error state: must return 0.0, never 1000.0
        summary = await client.get_account_summary()
        assert summary["total_equity"] == 0.0
        assert summary["available_balance"] == 0.0
        assert summary["wallet_balance"] == 0.0
        assert summary["unrealized_pnl"] == 0.0

        assert await client.get_account_equity() == 0.0
        assert await client.get_available_balance() == 0.0
        assert await client.get_wallet_balance() == 0.0

        # 2. Rate-limit ban state before last_known_equity is established
        client.banned_until = time.time() + 60.0
        assert client.is_banned() is True

        banned_summary = await client.get_account_summary()
        assert banned_summary["total_equity"] == 0.0
        assert banned_summary["available_balance"] == 0.0
        assert banned_summary["wallet_balance"] == 0.0
        assert await client.get_account_equity() == 0.0
        assert await client.get_available_balance() == 0.0
        assert await client.get_wallet_balance() == 0.0

        # 3. Establish last_known values from genuine account telemetry
        client.last_known_equity = 3534.91
        client.last_known_balance = 3076.24
        client.last_known_wallet = 3534.91

        # While banned, authenticated client must return cached values, never 1000.0
        cached_summary = await client.get_account_summary()
        assert cached_summary["total_equity"] == pytest.approx(3534.91)
        assert cached_summary["available_balance"] == pytest.approx(3076.24)
        assert cached_summary["wallet_balance"] == pytest.approx(3534.91)
        assert await client.get_account_equity() == pytest.approx(3534.91)
        assert await client.get_available_balance() == pytest.approx(3076.24)
        assert await client.get_wallet_balance() == pytest.approx(3534.91)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr031_paper_mode_binance_client_preserves_1000_default():
    """
    Ref: TR-031 / ADR-026 Rule 1 (Paper Mode Fallback Preservation)
    Given: An unauthenticated BinanceFuturesClient (api_key="", api_secret="")
    When: Querying account summary or balances without prior network data
    Then: Returns synthetic default 1000.0 for paper trading simulation.
    """
    client = BinanceFuturesClient(api_key="", api_secret="", testnet=True)
    try:
        summary = await client.get_account_summary()
        assert summary["total_equity"] == 1000.0
        assert summary["available_balance"] == 1000.0
        assert summary["wallet_balance"] == 1000.0

        assert await client.get_account_equity() == 1000.0
        assert await client.get_available_balance() == 1000.0
        assert await client.get_wallet_balance() == 1000.0
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_tr031_db_day_start_and_peak_filter_1000_artifact_for_3535_account(tmp_path):
    """
    Ref: TR-031 / ADR-026 Rule 2 (Artifact-Aware Baseline Queries)
    Given: A database containing 1000.0, 3534.91, 3542.33, and 10000.0 snapshots
    When: Querying day_start_equity and day_peak_equity with reference_equity=3542.33
    Then: Filters out 1000.0 and 10000.0 synthetic artifacts (>35% divergence)
          and returns legitimate baseline 3534.91 and peak 3542.33.
    """
    db_path = str(tmp_path / "artifact_test.db")
    db = DBService(db_path=db_path)
    try:
        await db.record_pnl_snapshot(total_equity=1000.0, daily_pnl=0.0, daily_drawdown_pct=0.0, peak_equity=1000.0)
        await db.record_pnl_snapshot(total_equity=3534.91, daily_pnl=2534.91, daily_drawdown_pct=0.0, peak_equity=3534.91)
        await db.record_pnl_snapshot(total_equity=3542.33, daily_pnl=2542.33, daily_drawdown_pct=0.0, peak_equity=3542.33)
        await db.record_pnl_snapshot(total_equity=10000.0, daily_pnl=9000.0, daily_drawdown_pct=0.0, peak_equity=10000.0)

        start_eq = await db.get_day_start_equity(reference_equity=3542.33)
        assert start_eq == pytest.approx(3534.91)

        peak_eq = await db.get_day_peak_equity(reference_equity=3542.33)
        assert peak_eq == pytest.approx(3542.33)
    finally:
        resolved = DBService._resolve_path(db_path)
        if resolved in DBService._instances:
            del DBService._instances[resolved]


@pytest.mark.asyncio
async def test_tr031_db_preserves_legitimate_1000_account(tmp_path):
    """
    Ref: TR-031 / ADR-026 Rule 2 (Legitimate ~$1,000 Account Preservation)
    Given: A database for a legitimate $1,000 user account with snapshots 1000.0 and 1020.0
    When: Querying day_start_equity and day_peak_equity with reference_equity=1020.0 (<=35% divergence)
    Then: Preserves 1000.0 as legitimate baseline, returning start 1000.0 and peak 1020.0.
    """
    db_path = str(tmp_path / "legit_1k.db")
    db = DBService(db_path=db_path)
    try:
        await db.record_pnl_snapshot(total_equity=1000.0, daily_pnl=0.0, daily_drawdown_pct=0.0, peak_equity=1000.0)
        await db.record_pnl_snapshot(total_equity=1020.0, daily_pnl=20.0, daily_drawdown_pct=0.0, peak_equity=1020.0)

        start_eq = await db.get_day_start_equity(reference_equity=1020.0)
        assert start_eq == pytest.approx(1000.0)

        peak_eq = await db.get_day_peak_equity(reference_equity=1020.0)
        assert peak_eq == pytest.approx(1020.0)
    finally:
        resolved = DBService._resolve_path(db_path)
        if resolved in DBService._instances:
            del DBService._instances[resolved]


@pytest.mark.asyncio
async def test_tr031_sanitize_corrupted_pnl_snapshots_purges_and_recalibrates(tmp_path):
    """
    Ref: TR-031 / ADR-026 Rule 2 (Self-Healing Table Sanitization)
    Given: pnl_snapshots populated with poisoned 1000.0 artifacts and real 3534.91/3542.33 trades
    When: sanitize_corrupted_pnl_snapshots(3542.33) is invoked
    Then: Deletes all 1000.0 artifact rows, recalibrates affected rows so daily_pnl reflects
          the real intraday change (0.0 and ~7.42), and reports >=4 affected rows.
    """
    db_path = str(tmp_path / "sanitize.db")
    db = DBService(db_path=db_path)
    try:
        await db.record_pnl_snapshot(total_equity=1000.0, daily_pnl=0.0, daily_drawdown_pct=0.0, peak_equity=1000.0)
        await db.record_pnl_snapshot(total_equity=3534.91, daily_pnl=2534.91, daily_drawdown_pct=0.0, peak_equity=3534.91)
        await db.record_pnl_snapshot(total_equity=1000.0, daily_pnl=0.0, daily_drawdown_pct=0.0, peak_equity=1000.0)
        await db.record_pnl_snapshot(total_equity=3542.33, daily_pnl=2542.33, daily_drawdown_pct=0.0, peak_equity=3542.33)

        affected = await db.sanitize_corrupted_pnl_snapshots(3542.33)
        assert affected >= 4

        conn = db._get_connection()
        try:
            # Verify 1000.0 rows are completely purged
            cur = conn.execute("SELECT COUNT(*) as cnt FROM pnl_snapshots WHERE total_equity = 1000.0")
            assert cur.fetchone()["cnt"] == 0

            # Verify remaining rows have recalibrated daily_pnl
            cur = conn.execute("SELECT total_equity, daily_pnl FROM pnl_snapshots ORDER BY id ASC")
            rows = cur.fetchall()
            assert len(rows) == 2
            assert rows[0]["total_equity"] == pytest.approx(3534.91)
            assert rows[0]["daily_pnl"] == pytest.approx(0.0)
            assert rows[1]["total_equity"] == pytest.approx(3542.33)
            assert rows[1]["daily_pnl"] == pytest.approx(7.42, abs=0.01)
        finally:
            conn.close()
    finally:
        resolved = DBService._resolve_path(db_path)
        if resolved in DBService._instances:
            del DBService._instances[resolved]


@pytest.mark.asyncio
async def test_tr031_risk_service_live_self_healing_from_poisoned_1000_baseline(tmp_path):
    """
    Ref: TR-031 / ADR-026 Rule 2 (RiskService In-Memory Auto-Recalibration)
    Given: A poisoned in-memory state (day_start_equity=1000.0, day_peak_equity=1000.0)
           and a database seeded with both 1000.0 and 3534.91 snapshots
    When: RiskService.update_equity_metrics(force=True) receives live equity 3542.33
    Then: Triggers DB sanitization, recalibrates day_start_equity to 3534.91,
          reports true daily_pnl of 7.42 (not 2542.33), and keeps killswitch inactive.
    """
    db_path = str(tmp_path / "self_heal.db")
    db = DBService(db_path=db_path)
    try:
        await db.record_pnl_snapshot(total_equity=1000.0, daily_pnl=0.0, daily_drawdown_pct=0.0, peak_equity=1000.0)
        await db.record_pnl_snapshot(total_equity=3534.91, daily_pnl=2534.91, daily_drawdown_pct=0.0, peak_equity=3534.91)

        mock_client = MagicMock(spec=BinanceFuturesClient)
        mock_client.api_key = "test_key"
        mock_client.is_banned = MagicMock(return_value=False)
        mock_client.get_account_summary = AsyncMock(
            return_value={
                "total_equity": 3542.33,
                "available_balance": 3076.24,
                "wallet_balance": 3534.91,
                "unrealized_pnl": 7.42,
            }
        )

        risk = RiskService(binance_client=mock_client, db_service=db)
        # Poison in-memory state
        risk.day_start_equity = 1000.0
        risk.day_peak_equity = 1000.0
        risk._initialized = True

        metrics = await risk.update_equity_metrics(force=True)

        assert metrics["day_start_equity"] == pytest.approx(3534.91)
        assert metrics["daily_pnl"] == pytest.approx(7.42, abs=0.01)
        assert metrics["killswitch_active"] is False
        assert metrics["total_equity"] == pytest.approx(3542.33)
    finally:
        resolved = DBService._resolve_path(db_path)
        if resolved in DBService._instances:
            del DBService._instances[resolved]


def test_tr031_pytest_session_db_isolation_active():
    """
    Ref: TR-031 / ADR-026 Rule 3 (Global Session-Level Pytest DB Isolation)
    Given: A running pytest test execution session
    When: Inspecting the active DB_PATH environment variable and DBService._resolve_path(None)
    Then: Both must resolve to 'pytest_isolated.db' in a temporary directory,
          and NEVER to production 'etrade.db' or legacy 'tradeengine.db'/'tradelocal.db'.
    """
    env_db = os.environ.get("DB_PATH", "")
    assert env_db.endswith("pytest_isolated.db"), (
        f"Expected DB_PATH environment variable to end with 'pytest_isolated.db', got '{env_db}'"
    )
    resolved = DBService._resolve_path(None)
    assert resolved.endswith("pytest_isolated.db"), (
        f"Expected DBService._resolve_path(None) to end with 'pytest_isolated.db', got '{resolved}'"
    )
    assert "etrade.db" not in resolved.lower(), (
        f"Resolved DB path must not point to production etrade.db: '{resolved}'"
    )
    assert "tradeengine.db" not in resolved.lower(), (
        f"Resolved DB path must not point to legacy tradeengine.db: '{resolved}'"
    )
    assert "tradelocal.db" not in resolved.lower(), (
        f"Resolved DB path must not point to legacy tradelocal.db: '{resolved}'"
    )
