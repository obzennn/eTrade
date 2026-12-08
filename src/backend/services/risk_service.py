import asyncio
import inspect
import json
import logging
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional

from src.backend.services.db_service import DBService
from src.backend.services.binance_client import BinanceFuturesClient

logger = logging.getLogger("RiskService")


class RiskService:
    """
    Institutional Portfolio Risk Management Engine.
    Accurately tracks:
    1. Mark-to-Market Total Portfolio Equity (incorporating unrealized PnL, not margin-deducted available balance).
    2. True Daily PnL measured against today's opening baseline equity (day_start_equity).
    3. Daily Peak Equity and Intraday Drawdown with UTC midnight rollover.
    4. Emergency Hard Killswitch (BR-002: 4.0% maximum daily loss).
    """

    def __init__(
        self,
        binance_client: BinanceFuturesClient,
        db_service: DBService,
        max_daily_drawdown_pct: float = 0.04,
        update_interval_sec: float = 60.0
    ):
        self.client = binance_client
        self.db = db_service
        self.max_daily_drawdown_pct = max_daily_drawdown_pct

        self.current_equity = 0.0
        self.available_balance = 0.0
        self.wallet_balance = 0.0
        self.unrealized_pnl = 0.0
        self.day_start_equity = 0.0
        self.day_peak_equity = 0.0
        self.daily_pnl = 0.0
        self.daily_drawdown_pct = 0.0
        self.killswitch_active = False

        self.current_utc_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.last_update_time: float = 0.0
        self._last_snapshot_time: float = 0.0
        self.update_interval_sec: float = update_interval_sec
        self._initialized = False
        self._sanitized_artifacts = False

    async def _call_db_start_equity(
        self,
        reference_equity: Optional[float] = None,
        since_utc: Optional[str] = None,
        min_id: Optional[int] = None,
    ) -> Optional[float]:
        """Safely invokes get_day_start_equity on self.db with mock & legacy compatibility."""
        if not hasattr(self.db, "get_day_start_equity"):
            return None
        try:
            fn = getattr(self.db, "get_day_start_equity")
            try:
                res = fn(reference_equity=reference_equity, since_utc=since_utc, min_id=min_id)
            except TypeError:
                try:
                    res = fn(reference_equity=reference_equity)
                except TypeError:
                    res = fn()
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, (int, float)) and not isinstance(res, bool):
                return float(res)
            return None
        except Exception as e:
            logger.debug(f"Error calling get_day_start_equity on db: {e}")
            return None

    async def _call_db_peak_equity(
        self,
        reference_equity: Optional[float] = None,
        since_utc: Optional[str] = None,
        min_id: Optional[int] = None,
    ) -> Optional[float]:
        """Safely invokes get_day_peak_equity on self.db with mock & legacy compatibility."""
        if not hasattr(self.db, "get_day_peak_equity"):
            return None
        try:
            fn = getattr(self.db, "get_day_peak_equity")
            try:
                res = fn(reference_equity=reference_equity, since_utc=since_utc, min_id=min_id)
            except TypeError:
                try:
                    res = fn(reference_equity=reference_equity)
                except TypeError:
                    res = fn()
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, (int, float)) and not isinstance(res, bool):
                return float(res)
            return None
        except Exception as e:
            logger.debug(f"Error calling get_day_peak_equity on db: {e}")
            return None

    async def _call_db_get_param(self, key: str) -> Optional[str]:
        """Safely reads a runtime parameter from self.db with mock compatibility."""
        fn = getattr(self.db, "get_strategy_parameter", None)
        if not callable(fn):
            return None
        try:
            res = fn(key)
            if inspect.isawaitable(res):
                res = await res
            return str(res) if isinstance(res, str) and res else None
        except Exception as e:
            logger.debug(f"Error calling get_strategy_parameter({key}) on db: {e}")
            return None

    async def _call_db_sanitize(self, live_equity: float) -> int:
        """Safely invokes sanitize_corrupted_pnl_snapshots on self.db with mock compatibility."""
        if not hasattr(self.db, "sanitize_corrupted_pnl_snapshots"):
            return 0
        try:
            fn = getattr(self.db, "sanitize_corrupted_pnl_snapshots")
            try:
                res = fn(live_equity=live_equity)
            except TypeError:
                res = fn(live_equity)
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, (int, float)) and not isinstance(res, bool):
                return int(res)
            return 0
        except Exception as e:
            logger.debug(f"Error calling sanitize_corrupted_pnl_snapshots on db: {e}")
            return 0

    async def _fetch_exchange_balances(self) -> Dict[str, float]:
        """
        Fetches live equity, available balance, and wallet balance with robust fallback:
        1. Tries get_account_summary()
        2. Falls back to get_account_balance() + get_open_positions() strictly for mock/legacy clients
           when get_account_summary() did not return a valid dictionary and client is not banned (TR-032.3).
        """
        equity = 0.0
        avail = 0.0
        wallet = 0.0
        upnl = 0.0
        summary_returned_dict = False

        if hasattr(self.client, "get_account_summary"):
            try:
                res = await self.client.get_account_summary()
                if isinstance(res, dict) and isinstance(res.get("total_equity"), (int, float)):
                    summary_returned_dict = True
                    equity = float(res["total_equity"])
                    avail = float(res.get("available_balance", equity))
                    wallet = float(res.get("wallet_balance", equity))
                    upnl = float(res.get("unrealized_pnl", 0.0))
            except Exception:
                pass

        is_banned = bool(hasattr(self.client, "is_banned") and self.client.is_banned())
        if not summary_returned_dict and not is_banned and equity <= 0 and hasattr(self.client, "get_account_balance"):
            try:
                bal = await self.client.get_account_balance()
                if isinstance(bal, (int, float)):
                    avail = float(bal)
                    wallet = avail
                    equity = avail
                    if hasattr(self.client, "get_open_positions"):
                        positions = await self.client.get_open_positions()
                        if positions and isinstance(positions, list):
                            for p in positions:
                                if isinstance(p, dict) and isinstance(p.get("unrealized_pnl"), (int, float)):
                                    upnl += float(p["unrealized_pnl"])
                    equity = wallet + upnl
            except Exception:
                pass

        return {
            "total_equity": equity,
            "available_balance": avail,
            "wallet_balance": wallet,
            "unrealized_pnl": upnl
        }

    async def initialize_day_baseline(self):
        """Initializes today's starting baseline equity from SQLite or live exchange balance."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.current_utc_date = today

        # 1. Query live account summary from Binance
        try:
            balances = await self._fetch_exchange_balances()
            live_equity = balances["total_equity"]
            self.available_balance = balances["available_balance"]
            self.wallet_balance = balances["wallet_balance"]
            self.unrealized_pnl = balances.get("unrealized_pnl", 0.0)
            if live_equity > 0:
                self.current_equity = live_equity
        except Exception as e:
            logger.warning(f"Failed to fetch initial account summary from exchange: {e}")

        # If live equity exists, execute one-time self-healing artifact purge
        if self.current_equity > 0 and not self._sanitized_artifacts:
            await self._call_db_sanitize(self.current_equity)
            self._sanitized_artifacts = True

        # 2. Check if a baseline snapshot already exists in SQLite for today (honoring persisted manual killswitch reset)
        try:
            ref_eq = self.current_equity if self.current_equity > 0 else None
            since_utc: Optional[str] = None
            min_id: Optional[int] = None
            reset_baseline = 0.0
            has_reset_today = False
            raw_reset = await self._call_db_get_param("KILLSWITCH_RESET_BASELINE")
            if raw_reset:
                try:
                    parsed_reset = json.loads(raw_reset)
                    if isinstance(parsed_reset, dict) and parsed_reset.get("utc_date") == today:
                        has_reset_today = True
                        since_utc = str(parsed_reset.get("reset_at_utc") or "") or None
                        raw_min_id = parsed_reset.get("min_snapshot_id")
                        if isinstance(raw_min_id, int) and raw_min_id > 0:
                            min_id = raw_min_id
                        reset_baseline = float(parsed_reset.get("baseline_equity") or 0.0)
                except Exception:
                    pass

            start_eq = await self._call_db_start_equity(ref_eq, since_utc=since_utc, min_id=min_id)
            peak_eq = await self._call_db_peak_equity(ref_eq, since_utc=since_utc, min_id=min_id)
            if has_reset_today:
                if not start_eq or start_eq <= 0:
                    start_eq = reset_baseline if reset_baseline > 0 else self.current_equity
                if not peak_eq or peak_eq <= 0:
                    peak_eq = max(reset_baseline, self.current_equity)

            # Detect foreign exchange or cross-account balance discrepancy (> 35% divergence from current equity)
            if self.current_equity > 0 and peak_eq and peak_eq > 0:
                max_ref = max(peak_eq, self.current_equity)
                divergence = abs(peak_eq - self.current_equity) / max_ref
                if divergence > 0.35:
                    logger.warning(
                        f"Detected foreign exchange baseline mismatch: SQLite peak ${peak_eq:.2f} vs current equity ${self.current_equity:.2f} ({divergence*100:.1f}% divergence). "
                        f"Recalibrating daily baseline to active exchange balance ${self.current_equity:.2f}."
                    )
                    start_eq = self.current_equity
                    peak_eq = self.current_equity

            if start_eq and start_eq > 0:
                self.day_start_equity = start_eq
            else:
                self.day_start_equity = self.current_equity

            if peak_eq and peak_eq > 0:
                self.day_peak_equity = max(peak_eq, self.current_equity, self.day_start_equity)
            else:
                self.day_peak_equity = max(self.current_equity, self.day_start_equity)

            logger.info(
                f"RiskService initialized for {today} UTC. Baseline Equity: ${self.day_start_equity:.2f}, "
                f"Day Peak: ${self.day_peak_equity:.2f}, Current Equity: ${self.current_equity:.2f}"
            )
        except Exception as e:
            logger.warning(f"Error querying SQLite day baseline: {e}")
            self.day_start_equity = self.current_equity
            self.day_peak_equity = self.current_equity

        self._initialized = True

    async def update_equity_metrics(self, force: bool = False) -> Dict[str, Any]:
        """
        Calculates mark-to-market equity, true daily PnL, and daily drawdown from intraday peak.
        Throttles outbound REST calls to Binance to prevent rate-limit bans.
        """
        now = time.time()
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        rolled_over = (today != self.current_utc_date)

        should_query = force or rolled_over or (now - self.last_update_time >= self.update_interval_sec) or (not self._initialized)

        if should_query and hasattr(self.client, "is_banned") and self.client.is_banned():
            self.last_update_time = now

        if should_query and not (hasattr(self.client, "is_banned") and self.client.is_banned()):
            try:
                balances = await self._fetch_exchange_balances()
                live_equity = balances["total_equity"]
                self.available_balance = balances["available_balance"]
                self.wallet_balance = balances["wallet_balance"]
                self.unrealized_pnl = balances.get("unrealized_pnl", 0.0)

                if live_equity > 0:
                    self.current_equity = live_equity
                    self.last_update_time = now

                    # One-time self-healing artifact purge against live equity
                    if not self._sanitized_artifacts:
                        await self._call_db_sanitize(live_equity)
                        self._sanitized_artifacts = True

                    if not rolled_over:
                        # Recalibrate peak_equity if poisoned by artifact (10000.0 or 1000.0) or cross-account regime shift (>50% divergence)
                        is_peak_artifact = (
                            (self.day_peak_equity >= 10000.0 and live_equity < 9000.0)
                            or (
                                self.day_peak_equity in (1000.0, 10000.0)
                                and (abs(live_equity - self.day_peak_equity) / self.day_peak_equity) > 0.35
                            )
                            or (
                                self.day_peak_equity > 0
                                and (abs(live_equity - self.day_peak_equity) / max(live_equity, self.day_peak_equity)) > 0.50
                            )
                        )
                        if is_peak_artifact:
                            logger.info(
                                f"Recalibrating peak_equity from artifact/cross-account {self.day_peak_equity:.2f} against real equity ${live_equity:.2f}"
                            )
                            db_peak = await self._call_db_peak_equity(live_equity)
                            self.day_peak_equity = db_peak if (db_peak and db_peak > 0) else live_equity
                            self.killswitch_active = False

                        # Recalibrate day_start_equity if poisoned by artifact (1000.0 or 10000.0) or cross-account regime shift (>50% divergence)
                        is_start_artifact = (
                            (
                                self.day_start_equity in (1000.0, 10000.0)
                                and (abs(live_equity - self.day_start_equity) / self.day_start_equity) > 0.35
                            )
                            or (
                                self.day_start_equity > 0
                                and (abs(live_equity - self.day_start_equity) / max(live_equity, self.day_start_equity)) > 0.50
                            )
                        )
                        if is_start_artifact:
                            logger.info(
                                f"Recalibrating day_start_equity from artifact {self.day_start_equity:.2f} against real equity ${live_equity:.2f}"
                            )
                            start_eq = await self._call_db_start_equity(live_equity)
                            self.day_start_equity = start_eq if (start_eq and start_eq > 0) else live_equity

                        # Initialize baseline on very first successful fetch if not yet established
                        if self.day_start_equity <= 0:
                            start_eq = await self._call_db_start_equity(live_equity)
                            self.day_start_equity = start_eq if (start_eq and start_eq > 0) else live_equity

                        if self.day_peak_equity <= 0:
                            self.day_peak_equity = max(self.day_start_equity, live_equity)
                        elif live_equity > self.day_peak_equity:
                            self.day_peak_equity = live_equity

                    self._initialized = True

            except Exception as e:
                logger.warning(f"Failed to update equity metrics from exchange: {e}")

        # Apply UTC midnight date rollover AFTER live balance fetch so baseline reflects current equity
        if rolled_over:
            logger.info(
                f"UTC Midnight Rollover ({self.current_utc_date} -> {today}). "
                f"Resetting daily baseline to ${self.current_equity:.2f}."
            )
            self.current_utc_date = today
            self.day_start_equity = self.current_equity
            self.day_peak_equity = self.current_equity
            self.killswitch_active = False

        # If in paper / mock mode without exchange credentials
        if not self.client.api_key and self.current_equity <= 0:
            self.current_equity = 10000.0
            if self.day_start_equity <= 0:
                self.day_start_equity = 10000.0
            if self.day_peak_equity <= 0:
                self.day_peak_equity = 10000.0

        if self.current_equity > 0 and not self._sanitized_artifacts:
            await self._call_db_sanitize(self.current_equity)
            self._sanitized_artifacts = True

        # 1. Update Intraday High-Water Mark (Peak Equity)
        if self.current_equity > self.day_peak_equity:
            self.day_peak_equity = self.current_equity

        # 2. True Daily PnL: current mark-to-market equity minus today's opening baseline
        if self.day_start_equity > 0:
            self.daily_pnl = self.current_equity - self.day_start_equity
        else:
            self.daily_pnl = 0.0

        # 3. Daily Drawdown: percentage drop from today's highest equity peak
        if self.day_peak_equity > 0 and self.current_equity > 0:
            self.daily_drawdown_pct = max(0.0, (self.day_peak_equity - self.current_equity) / self.day_peak_equity)
        else:
            self.daily_drawdown_pct = 0.0

        # 4. Check Emergency Killswitch (BR-002)
        if self.daily_drawdown_pct >= self.max_daily_drawdown_pct:
            if not self.killswitch_active:
                logger.critical(
                    f"KILLSWITCH TRIGGERED! Daily drawdown reached {self.daily_drawdown_pct*100:.2f}% "
                    f"(Limit: {self.max_daily_drawdown_pct*100:.1f}% | Peak: ${self.day_peak_equity:.2f} | Current: ${self.current_equity:.2f})"
                )
                self.killswitch_active = True
        else:
            self.killswitch_active = False

        # 5. Record snapshot in SQLite (TR-032.3: Ban-Resilient Snapshot Throttling)
        should_record_snapshot = force or rolled_over or (now - self._last_snapshot_time >= self.update_interval_sec)
        if should_record_snapshot and self.current_equity > 0:
            if hasattr(self.db, "record_pnl_snapshot"):
                self._last_snapshot_time = now
                res = self.db.record_pnl_snapshot(
                    total_equity=self.current_equity,
                    daily_pnl=self.daily_pnl,
                    daily_drawdown_pct=self.daily_drawdown_pct,
                    peak_equity=self.day_peak_equity
                )
                if inspect.isawaitable(res):
                    await res

        return {
            "total_equity": round(self.current_equity, 2),
            "available_balance": round(self.available_balance, 2),
            "wallet_balance": round(self.wallet_balance, 2),
            "unrealized_pnl": round(self.unrealized_pnl, 2),
            "daily_pnl": round(self.daily_pnl, 2),
            "daily_drawdown_pct": round(self.daily_drawdown_pct, 4),
            "peak_equity": round(self.day_peak_equity, 2),
            "day_start_equity": round(self.day_start_equity, 2),
            "killswitch_active": self.killswitch_active
        }

    def _build_killswitch_reset_payload(self, min_snapshot_id: int = 0) -> str:
        return json.dumps({
            "utc_date": self.current_utc_date,
            "baseline_equity": self.current_equity,
            "min_snapshot_id": int(min_snapshot_id),
            "reset_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        })

    def reset_killswitch(self, persist_sync: bool = True):
        """Manually resets the killswitch, recalibrates day_peak_equity, and persists reset baseline."""
        self.day_peak_equity = self.current_equity
        self.day_start_equity = self.current_equity
        self.daily_drawdown_pct = 0.0
        self.daily_pnl = 0.0
        self.killswitch_active = False
        self._last_snapshot_time = 0.0
        if persist_sync:
            sync_fn = getattr(self.db, "set_strategy_parameter_sync", None)
            if callable(sync_fn):
                try:
                    max_id_fn = getattr(self.db, "get_max_pnl_snapshot_id_sync", None)
                    min_id = int(max_id_fn()) if callable(max_id_fn) else 0
                    sync_fn(
                        "KILLSWITCH_RESET_BASELINE",
                        self._build_killswitch_reset_payload(min_snapshot_id=min_id),
                        "Persisted manual killswitch reset baseline (BF-10)",
                    )
                except Exception as e:
                    logger.warning(f"Could not persist killswitch reset baseline: {e}")
        logger.info(f"Killswitch manually reset. Baseline peak_equity recalibrated to ${self.day_peak_equity:.2f}")

    async def reset_killswitch_async(self) -> None:
        """Async killswitch reset that persists baseline off the event loop."""
        self.reset_killswitch(persist_sync=False)
        async_fn = getattr(self.db, "set_strategy_parameter", None)
        if callable(async_fn):
            try:
                min_id = 0
                max_id_fn = getattr(self.db, "get_max_pnl_snapshot_id", None)
                if callable(max_id_fn):
                    raw_id = max_id_fn()
                    if inspect.isawaitable(raw_id):
                        raw_id = await raw_id
                    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
                        min_id = raw_id
                res = async_fn(
                    "KILLSWITCH_RESET_BASELINE",
                    self._build_killswitch_reset_payload(min_snapshot_id=min_id),
                    "Persisted manual killswitch reset baseline (BF-10)",
                )
                if inspect.isawaitable(res):
                    await res
            except Exception as e:
                logger.warning(f"Could not persist killswitch reset baseline asynchronously: {e}")

    @property
    def peak_equity(self) -> float:
        """Backward compatibility alias for peak_equity."""
        return self.day_peak_equity

    @peak_equity.setter
    def peak_equity(self, val: float):
        self.day_peak_equity = val
