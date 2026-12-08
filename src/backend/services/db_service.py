import asyncio
import logging
import os
import sqlite3
import threading
from pathlib import Path
from typing import List, Dict, Any, Optional

from src.backend.config.settings import DEFAULT_DB_FILENAME

logger = logging.getLogger("DBService")


class DBService:
    _instances: Dict[str, "DBService"] = {}
    _instance: Optional["DBService"] = None
    _async_lock: Optional[asyncio.Lock] = None
    _async_lock_loop: Optional[asyncio.AbstractEventLoop] = None

    @property
    def _lock(self) -> asyncio.Lock:
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None

        if self._async_lock is None or (cur_loop is not None and self._async_lock_loop is not cur_loop):
            self._async_lock = asyncio.Lock()
            self._async_lock_loop = cur_loop
        return self._async_lock

    @classmethod
    def _resolve_path(cls, db_path: Optional[str] = None) -> str:
        if db_path is None:
            env_db = os.getenv("DB_PATH", "").strip()
            if env_db:
                return ":memory:" if env_db == ":memory:" else str(Path(env_db).resolve())
            base_dir = Path(__file__).resolve().parent.parent.parent.parent
            target = (base_dir / "data" / DEFAULT_DB_FILENAME).resolve()
            legacy = (base_dir / "data" / "tradeengine.db").resolve()
            if not target.exists() and legacy.exists():
                logger.warning(f"Legacy database found at {legacy} while {target} does not exist. Migrate or set DB_PATH.")
            return str(target)
        if db_path == ":memory:":
            return ":memory:"
        return str(Path(db_path).resolve())

    def __new__(cls, db_path: Optional[str] = None):
        if cls._instance is None and cls._instances:
            cls._instances.clear()

        resolved = cls._resolve_path(db_path)
        if resolved not in cls._instances:
            inst = super(DBService, cls).__new__(cls)
            inst._initialized = False
            inst._async_lock = None
            inst._async_lock_loop = None
            inst._write_thread_lock = threading.Lock()
            cls._instances[resolved] = inst

        cls._instance = cls._instances[resolved]
        return cls._instances[resolved]

    def __init__(self, db_path: Optional[str] = None):
        if getattr(self, "_initialized", False):
            return

        self.db_path = self._resolve_path(db_path)

        # Ensure directory exists for file-backed databases
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._init_sqlite_schema()
        self._initialized = True

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def _init_sqlite_schema(self):
        conn = self._get_connection()
        try:
            with conn:
                conn.executescript("""
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol VARCHAR(20) NOT NULL,
                    side VARCHAR(10) NOT NULL CHECK (side IN ('LONG', 'SHORT')),
                    entry_price REAL NOT NULL,
                    exit_price REAL,
                    qty REAL NOT NULL,
                    realized_pnl REAL DEFAULT 0.0,
                    commission REAL DEFAULT 0.0,
                    stop_loss REAL DEFAULT 0.0,
                    take_profit REAL DEFAULT 0.0,
                    trailing_stop REAL DEFAULT 0.0,
                    highest_price REAL DEFAULT 0.0,
                    leverage INTEGER DEFAULT 5,
                    initial_sl_dist REAL DEFAULT 0.0,
                    status VARCHAR(20) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED', 'CANCELLED')),
                    entry_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    exit_time TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_trades_symbol_status ON trades(symbol, status);
                CREATE INDEX IF NOT EXISTS idx_trades_status_symbol ON trades(status, symbol);
                CREATE INDEX IF NOT EXISTS idx_trades_created_at ON trades(created_at DESC);

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol VARCHAR(20) NOT NULL,
                    proposed_action VARCHAR(10) NOT NULL CHECK (proposed_action IN ('LONG', 'SHORT', 'NEUTRAL')),
                    price REAL NOT NULL,
                    macro_regime VARCHAR(30) NOT NULL,
                    quant_signal VARCHAR(30) NOT NULL,
                    risk_decision VARCHAR(20) NOT NULL CHECK (risk_decision IN ('APPROVED', 'VETO')),
                    risk_reason TEXT,
                    optimal_order_type VARCHAR(20) DEFAULT 'LIMIT',
                    consensus INTEGER NOT NULL DEFAULT 0,
                    raw_agent_thoughts TEXT,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_agent_logs_symbol_created ON agent_logs(symbol, created_at DESC);

                CREATE TABLE IF NOT EXISTS agent_reflections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_id INTEGER NOT NULL REFERENCES trades(id) ON DELETE CASCADE,
                    symbol VARCHAR(20) NOT NULL,
                    realized_pnl REAL NOT NULL,
                    reflection_notes TEXT NOT NULL,
                    strategy_adjustments TEXT,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_agent_reflections_trade_id ON agent_reflections(trade_id);

                CREATE TABLE IF NOT EXISTS pnl_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    total_equity REAL NOT NULL,
                    daily_pnl REAL NOT NULL,
                    daily_drawdown_pct REAL NOT NULL,
                    peak_equity REAL NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_pnl_snapshots_created ON pnl_snapshots(created_at DESC);

                CREATE TABLE IF NOT EXISTS strategy_parameters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    parameter_key VARCHAR(100) NOT NULL UNIQUE,
                    parameter_value TEXT NOT NULL,
                    description TEXT,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                INSERT OR IGNORE INTO strategy_parameters (parameter_key, parameter_value, description)
                VALUES 
                ('RISK_PER_TRADE_PCT', '0.015', 'Maximum equity risk per trade (1.5%)'),
                ('MAX_DAILY_DRAWDOWN_PCT', '0.04', 'Emergency killswitch daily loss limit (4%)'),
                ('MIN_RR_RATIO', '2.0', 'Strict minimum Risk-to-Reward ratio (1:2)'),
                ('DEFAULT_LEVERAGE', '5', 'Default futures leverage (5x)'),
                ('GROQ_MODEL_PRIMARY', 'openai/gpt-oss-120b', 'Primary Groq LPU model for agent council'),
                ('GROQ_MODEL_FAST', 'openai/gpt-oss-20b', 'Fast Groq LPU fallback model');
                """)
            # Safe migrations for existing SQLite databases
            migration_columns = [
                ("stop_loss", "REAL DEFAULT 0.0"),
                ("take_profit", "REAL DEFAULT 0.0"),
                ("trailing_stop", "REAL DEFAULT 0.0"),
                ("highest_price", "REAL DEFAULT 0.0"),
                ("leverage", "INTEGER DEFAULT 5"),
                ("initial_sl_dist", "REAL DEFAULT 0.0"),
            ]
            for col_name, col_def in migration_columns:
                try:
                    conn.execute(f"ALTER TABLE trades ADD COLUMN {col_name} {col_def};")
                except sqlite3.OperationalError as op_err:
                    if "duplicate column name" in str(op_err).lower():
                        continue
                    logger.warning(f"Unexpected SQLite migration error for column '{col_name}': {op_err}")
                except Exception as err:
                    logger.warning(f"Failed to execute migration for column '{col_name}': {err}")
        finally:
            conn.close()

    async def _run_write(self, op):
        """Serializes SQLite writes across event loops and offloads disk I/O to worker thread."""
        def _locked_op():
            with self._write_thread_lock:
                return op()

        async with self._lock:
            return await asyncio.to_thread(_locked_op)

    async def record_trade_entry(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        qty: float,
        stop_loss: float = 0.0,
        take_profit: float = 0.0,
        leverage: int = 5,
        initial_sl_dist: Optional[float] = None,
    ) -> int:
        init_sl = (
            float(initial_sl_dist)
            if (initial_sl_dist is not None and float(initial_sl_dist) > 0)
            else (abs(float(entry_price) - float(stop_loss)) if (stop_loss and float(stop_loss) > 0) else 0.0)
        )

        def _op() -> int:
            conn = self._get_connection()
            try:
                with conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO trades (symbol, side, entry_price, qty, stop_loss, take_profit, leverage, initial_sl_dist, status, entry_time)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', CURRENT_TIMESTAMP)
                        """,
                        (symbol, side, entry_price, qty, stop_loss, take_profit, leverage, init_sl)
                    )
                    return int(cursor.lastrowid)
            finally:
                conn.close()

        return await self._run_write(_op)

    async def get_open_trades(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        def _op() -> List[Dict[str, Any]]:
            conn = self._get_connection()
            try:
                query = "SELECT * FROM trades WHERE status = 'OPEN'"
                params = []
                if symbol:
                    query += " AND symbol = ?"
                    params.append(symbol)
                cursor = conn.execute(query, params)
                return [dict(row) for row in cursor.fetchall()]
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def record_trade_exit(self, trade_id: int, exit_price: float, realized_pnl: float, commission: float = 0.0) -> bool:
        """Atomically closes an OPEN trade and returns True only if the row transitioned OPEN -> CLOSED."""
        def _op() -> bool:
            conn = self._get_connection()
            try:
                with conn:
                    cursor = conn.execute(
                        """
                        UPDATE trades 
                        SET exit_price = ?, realized_pnl = ?, commission = ?, status = 'CLOSED', 
                            exit_time = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND status = 'OPEN'
                        """,
                        (exit_price, realized_pnl, commission, trade_id)
                    )
                    return bool(cursor.rowcount and cursor.rowcount > 0)
            finally:
                conn.close()

        return await self._run_write(_op)

    async def update_trade_stop_loss(
        self,
        trade_id: int,
        stop_loss: float,
        trailing_stop: Optional[float] = None,
        highest_price: Optional[float] = None
    ) -> bool:
        """Atomically updates the stop loss, trailing stop, and peak price only if trade is still OPEN."""
        def _op() -> bool:
            conn = self._get_connection()
            try:
                with conn:
                    updates = ["stop_loss = ?", "updated_at = CURRENT_TIMESTAMP"]
                    params: List[Any] = [stop_loss]
                    if trailing_stop is not None:
                        updates.append("trailing_stop = ?")
                        params.append(trailing_stop)
                    if highest_price is not None:
                        updates.append("highest_price = ?")
                        params.append(highest_price)
                    params.append(trade_id)
                    cursor = conn.execute(
                        f"UPDATE trades SET {', '.join(updates)} WHERE id = ? AND status = 'OPEN'",  # nosec: B608
                        params
                    )
                    return bool(cursor.rowcount and cursor.rowcount > 0)
            finally:
                conn.close()

        return await self._run_write(_op)

    def set_strategy_parameter_sync(self, key: str, value: str, description: str = "") -> None:
        """Synchronously upserts a runtime parameter in strategy_parameters."""
        with self._write_thread_lock:
            conn = self._get_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO strategy_parameters (parameter_key, parameter_value, description, updated_at)
                        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(parameter_key) DO UPDATE SET
                            parameter_value = excluded.parameter_value,
                            description = CASE WHEN excluded.description != '' THEN excluded.description ELSE strategy_parameters.description END,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (key, value, description),
                    )
            finally:
                conn.close()

    async def set_strategy_parameter(self, key: str, value: str, description: str = "") -> None:
        """Asynchronously upserts a runtime parameter in strategy_parameters off the event loop."""
        async with self._lock:
            await asyncio.to_thread(self.set_strategy_parameter_sync, key, value, description)

    async def get_strategy_parameter(self, key: str) -> Optional[str]:
        """Reads a runtime parameter from strategy_parameters off the event loop."""
        def _op() -> Optional[str]:
            conn = self._get_connection()
            try:
                row = conn.execute(
                    "SELECT parameter_value FROM strategy_parameters WHERE parameter_key = ?",
                    (key,),
                ).fetchone()
                return str(row["parameter_value"]) if row and row["parameter_value"] is not None else None
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_recent_consecutive_losses(self, max_lookback: int = 10) -> Dict[str, Any]:
        """
        Calculates the number of consecutive losses looking backwards from the most recent closed trade.
        Returns:
            {
                "consecutive_losses": int,
                "last_loss_time": Optional[float],
                "last_closed_time": Optional[float]
            }
        """
        def _op() -> Dict[str, Any]:
            conn = self._get_connection()
            try:
                cursor = conn.execute(
                    """
                    SELECT id, symbol, realized_pnl, exit_time FROM trades
                    WHERE status = 'CLOSED' AND exit_time IS NOT NULL
                    ORDER BY exit_time DESC, id DESC
                    LIMIT ?
                    """,
                    (max_lookback,)
                )
                rows = cursor.fetchall()
                if not rows:
                    return {"consecutive_losses": 0, "last_loss_time": None, "last_closed_time": None}

                import datetime as dt_mod

                def parse_time(val):
                    if not val:
                        return None
                    try:
                        clean_s = str(val).replace(" ", "T")
                        pt = dt_mod.datetime.fromisoformat(clean_s)
                        if pt.tzinfo is None:
                            pt = pt.replace(tzinfo=dt_mod.timezone.utc)
                        return pt.timestamp()
                    except Exception:
                        return None

                last_closed_time = parse_time(rows[0]["exit_time"])
                consecutive = 0
                last_loss_time = None

                for r in rows:
                    pnl = float(r["realized_pnl"] or 0.0)
                    if pnl < -0.01:
                        consecutive += 1
                        if last_loss_time is None:
                            last_loss_time = parse_time(r["exit_time"])
                    else:
                        break

                return {
                    "consecutive_losses": consecutive,
                    "last_loss_time": last_loss_time,
                    "last_closed_time": last_closed_time
                }
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def log_agent_deliberation(
        self,
        symbol: str,
        proposed_action: str,
        price: float,
        macro_regime: str,
        quant_signal: str,
        risk_decision: str,
        risk_reason: str,
        optimal_order_type: str,
        consensus: int,
        raw_agent_thoughts: str
    ):
        def _op() -> None:
            conn = self._get_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO agent_logs (
                            symbol, proposed_action, price, macro_regime, quant_signal,
                            risk_decision, risk_reason, optimal_order_type, consensus,
                            raw_agent_thoughts, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (
                            symbol, proposed_action, price, macro_regime, quant_signal,
                            risk_decision, risk_reason, optimal_order_type, consensus,
                            raw_agent_thoughts
                        )
                    )
            finally:
                conn.close()

        await self._run_write(_op)

    async def record_agent_reflection(
        self, trade_id: int, symbol: str, realized_pnl: float, reflection_notes: str, strategy_adjustments: str = ""
    ):
        def _op() -> None:
            conn = self._get_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO agent_reflections (
                            trade_id, symbol, realized_pnl, reflection_notes, strategy_adjustments, created_at
                        ) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (trade_id, symbol, realized_pnl, reflection_notes, strategy_adjustments)
                    )
            finally:
                conn.close()

        await self._run_write(_op)

    async def record_pnl_snapshot(self, total_equity: float, daily_pnl: float, daily_drawdown_pct: float, peak_equity: float):
        def _op() -> None:
            conn = self._get_connection()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO pnl_snapshots (
                            total_equity, daily_pnl, daily_drawdown_pct, peak_equity, created_at
                        ) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (total_equity, daily_pnl, daily_drawdown_pct, peak_equity)
                    )
            finally:
                conn.close()

        await self._run_write(_op)

    @staticmethod
    def _is_synthetic_artifact(val: float, reference_equity: Optional[float] = None) -> bool:
        if reference_equity is None or reference_equity <= 0:
            return False
        if val in (1000.0, 10000.0):
            return (abs(reference_equity - val) / val) > 0.35
        max_eq = max(reference_equity, val)
        if max_eq > 0 and (abs(reference_equity - val) / max_eq) > 0.50:
            return True
        return False

    def get_max_pnl_snapshot_id_sync(self) -> int:
        """Returns the highest pnl_snapshots.id currently in SQLite (0 if empty)."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM pnl_snapshots").fetchone()
            return int(row["max_id"]) if row and row["max_id"] is not None else 0
        finally:
            conn.close()

    async def get_max_pnl_snapshot_id(self) -> int:
        """Asynchronously returns the highest pnl_snapshots.id currently in SQLite."""
        return await asyncio.to_thread(self.get_max_pnl_snapshot_id_sync)

    async def get_day_start_equity(
        self,
        reference_equity: Optional[float] = None,
        since_utc: Optional[str] = None,
        min_id: Optional[int] = None,
    ) -> Optional[float]:
        """Returns the first non-artifact equity recorded today (UTC) as baseline, or None if no record yet."""
        def _op() -> Optional[float]:
            conn = self._get_connection()
            try:
                query = "SELECT total_equity FROM pnl_snapshots WHERE date(created_at) = date('now')"
                params: List[Any] = []
                if min_id is not None and min_id > 0:
                    query += " AND id > ?"
                    params.append(int(min_id))
                elif since_utc:
                    query += " AND created_at >= ?"
                    params.append(since_utc)
                query += " ORDER BY id ASC"
                cursor = conn.execute(query, params)
                rows = cursor.fetchall()
                for row in rows:
                    if row["total_equity"] is not None:
                        val = float(row["total_equity"])
                        if val > 0 and not self._is_synthetic_artifact(val, reference_equity):
                            return val
                return None
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_day_peak_equity(
        self,
        reference_equity: Optional[float] = None,
        since_utc: Optional[str] = None,
        min_id: Optional[int] = None,
    ) -> Optional[float]:
        """Returns the highest non-artifact equity recorded today (UTC)."""
        def _op() -> Optional[float]:
            conn = self._get_connection()
            try:
                query = "SELECT total_equity FROM pnl_snapshots WHERE date(created_at) = date('now')"
                params: List[Any] = []
                if min_id is not None and min_id > 0:
                    query += " AND id > ?"
                    params.append(int(min_id))
                elif since_utc:
                    query += " AND created_at >= ?"
                    params.append(since_utc)
                cursor = conn.execute(query, params)
                rows = cursor.fetchall()
                vals = [
                    float(r["total_equity"])
                    for r in rows
                    if r["total_equity"] is not None
                    and float(r["total_equity"]) > 0
                    and not self._is_synthetic_artifact(float(r["total_equity"]), reference_equity)
                ]
                return max(vals) if vals else None
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def sanitize_corrupted_pnl_snapshots(self, live_equity: float) -> int:
        """
        Detects and purges synthetic test/fallback balance artifacts (1000.0 / 10000.0)
        from pnl_snapshots, and recalibrates daily_pnl, peak_equity, and daily_drawdown_pct
        for affected calendar dates (TR-031 / ADR-026).
        """
        if live_equity <= 0:
            return 0

        artifacts = [c for c in (1000.0, 10000.0) if (abs(live_equity - c) / c) > 0.35]
        if not artifacts:
            return 0

        def _op() -> int:
            deleted_count = 0
            recalibrated_rows_count = 0
            conn = self._get_connection()
            try:
                with conn:
                    placeholders = ",".join("?" for _ in artifacts)
                    or_clauses = " OR ".join("abs((total_equity - daily_pnl) - ?) < 0.05" for _ in artifacts)
                    dt_query = (
                        f"SELECT DISTINCT date(created_at) as dt FROM pnl_snapshots "
                        f"WHERE total_equity IN ({placeholders}) OR {or_clauses}"
                    )
                    params = list(artifacts) + list(artifacts)
                    affected_rows = conn.execute(dt_query, params).fetchall()
                    affected_dates = [r["dt"] for r in affected_rows if r["dt"]]

                    cursor = conn.execute(
                        f"DELETE FROM pnl_snapshots WHERE total_equity IN ({placeholders})",
                        artifacts
                    )
                    deleted_count = cursor.rowcount

                    for d in affected_dates:
                        start_row = conn.execute(
                            "SELECT total_equity FROM pnl_snapshots WHERE date(created_at) = ? ORDER BY id ASC LIMIT 1",
                            (d,)
                        ).fetchone()
                        if start_row and start_row["total_equity"] is not None:
                            true_start = float(start_row["total_equity"])
                            if true_start > 0:
                                day_rows = conn.execute(
                                    "SELECT id, total_equity FROM pnl_snapshots WHERE date(created_at) = ? ORDER BY id ASC",
                                    (d,)
                                ).fetchall()
                                running_peak = true_start
                                for r in day_rows:
                                    row_id = r["id"]
                                    eq = float(r["total_equity"])
                                    if eq > running_peak:
                                        running_peak = eq
                                    pnl = round(eq - true_start, 4)
                                    dd_pct = round(max(0.0, (running_peak - eq) / running_peak), 6) if running_peak > 0 else 0.0
                                    conn.execute(
                                        "UPDATE pnl_snapshots SET daily_pnl = ?, peak_equity = ?, daily_drawdown_pct = ? WHERE id = ?",
                                        (pnl, running_peak, dd_pct, row_id)
                                    )
                                    recalibrated_rows_count += 1

                if deleted_count > 0 or recalibrated_rows_count > 0:
                    logger.info(
                        f"[DB Sanitization] Purged {deleted_count} artifact snapshot(s) and recalibrated "
                        f"{recalibrated_rows_count} row(s) across {len(affected_dates)} date(s) against live equity ${live_equity:.2f}."
                    )
                return deleted_count + recalibrated_rows_count
            finally:
                conn.close()

        return await self._run_write(_op)

    async def prune_old_pnl_snapshots(self, retention_days: int = 14) -> int:
        """Prunes historical pnl_snapshots older than retention_days (TR-020) to prevent unbounded disk growth."""
        if retention_days <= 0:
            return 0

        def _op() -> int:
            conn = self._get_connection()
            try:
                with conn:
                    cursor = conn.execute(
                        """
                        DELETE FROM pnl_snapshots 
                        WHERE created_at < datetime('now', '-' || ? || ' days')
                        """,
                        (int(retention_days),)
                    )
                    deleted_count = cursor.rowcount
                    if deleted_count > 0:
                        logger.info(f"[DB Retention] Pruned {deleted_count} pnl_snapshots older than {retention_days} days.")
                    return deleted_count
            finally:
                conn.close()

        return await self._run_write(_op)

    async def get_historical_strategy_performance(self, symbol: Optional[str] = None, days: int = 30) -> Dict[str, Any]:
        """Calculates ground-truth historical performance metrics from executed trades (TR-021 Anti-Slop)."""
        def _op() -> Dict[str, Any]:
            conn = self._get_connection()
            try:
                query = "SELECT realized_pnl, commission FROM trades WHERE status = 'CLOSED'"
                params: List[Any] = []
                if symbol and symbol.upper() not in ("ALL", ""):
                    query += " AND symbol = ?"
                    params.append(symbol.upper())
                if days > 0:
                    query += " AND created_at >= datetime('now', '-' || ? || ' days')"
                    params.append(int(days))
                query += " ORDER BY id ASC"
                cursor = conn.execute(query, params)
                rows = cursor.fetchall()
                if not rows:
                    return {
                        "strategy": "SMC & Volatility Council",
                        "win_rate": 0.0,
                        "net_pnl": 0.0,
                        "total_trades": 0,
                        "max_drawdown": 0.0
                    }
                total_trades = len(rows)
                wins = [r for r in rows if float(r["realized_pnl"] or 0) > 0.001]
                win_rate = round((len(wins) / total_trades) * 100, 1)
                net_pnl = round(sum(float(r["realized_pnl"] or 0) - float(r["commission"] or 0) for r in rows), 2)

                # Compute starting/peak portfolio equity baseline from pnl_snapshots (TR-031 / ADR-026)
                ref_row = conn.execute(
                    "SELECT total_equity FROM pnl_snapshots WHERE total_equity NOT IN (1000.0, 10000.0) ORDER BY id DESC LIMIT 1"
                ).fetchone()
                ref_eq = float(ref_row["total_equity"]) if (ref_row and ref_row["total_equity"] and float(ref_row["total_equity"]) > 0) else None
                early_rows = conn.execute("SELECT total_equity FROM pnl_snapshots ORDER BY id ASC LIMIT 200").fetchall()
                starting_equity = 0.0
                for r in early_rows:
                    if r["total_equity"] is not None:
                        val = float(r["total_equity"])
                        if val > 0 and not self._is_synthetic_artifact(val, ref_eq):
                            starting_equity = val
                            break

                cumulative = 0.0
                peak = 0.0
                max_dd = 0.0
                for r in rows:
                    pnl = float(r["realized_pnl"] or 0) - float(r["commission"] or 0)
                    cumulative += pnl
                    if cumulative > peak:
                        peak = cumulative
                    dd = (peak - cumulative)
                    if dd > max_dd:
                        max_dd = dd

                portfolio_baseline = starting_equity + peak if starting_equity > 0 else max(peak, 100.0)
                max_dd_pct = round((max_dd / portfolio_baseline) * 100, 2) if (max_dd > 0 and portfolio_baseline > 0) else 0.0
                return {
                    "strategy": "SMC & Volatility Council",
                    "win_rate": win_rate,
                    "net_pnl": net_pnl,
                    "total_trades": total_trades,
                    "max_drawdown": max_dd_pct
                }
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_historical_trade_audit(self, symbol: Optional[str] = None, days: int = 0) -> Dict[str, Any]:
        """Returns comprehensive SQLite trade ledger audit KPIs (profit factor, expectancy, payoff, by_symbol)."""
        def _fetch_rows() -> List[Dict[str, Any]]:
            conn = self._get_connection()
            try:
                query = "SELECT symbol, side, realized_pnl, commission FROM trades WHERE status = 'CLOSED'"
                params: List[Any] = []
                if symbol and symbol.upper() not in ("ALL", ""):
                    query += " AND symbol = ?"
                    params.append(symbol.upper())
                if days > 0:
                    query += " AND created_at >= datetime('now', '-' || ? || ' days')"
                    params.append(int(days))
                query += " ORDER BY id ASC"
                return [dict(r) for r in conn.execute(query, params).fetchall()]
            finally:
                conn.close()

        rows = await asyncio.to_thread(_fetch_rows)

        if not rows:
            return {
                "total_trades": 0,
                "wins": 0,
                "losses": 0,
                "breakevens": 0,
                "win_rate": 0.0,
                "net_pnl": 0.0,
                "total_commission": 0.0,
                "net_after_commission": 0.0,
                "profit_factor": 0.0,
                "payoff_ratio": 0.0,
                "expectancy": 0.0,
                "max_drawdown": 0.0,
                "by_symbol": [],
            }

        wins_list = [float(r["realized_pnl"] or 0.0) for r in rows if float(r["realized_pnl"] or 0.0) > 0.001]
        losses_list = [float(r["realized_pnl"] or 0.0) for r in rows if float(r["realized_pnl"] or 0.0) < -0.001]
        be_count = len(rows) - len(wins_list) - len(losses_list)

        gross_win = sum(wins_list)
        gross_loss = abs(sum(losses_list))
        net_pnl = sum(float(r["realized_pnl"] or 0.0) for r in rows)
        tot_comm = sum(float(r["commission"] or 0.0) for r in rows)
        net_after = net_pnl - tot_comm

        avg_win = (gross_win / len(wins_list)) if wins_list else 0.0
        avg_loss = (gross_loss / len(losses_list)) if losses_list else 0.0
        profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (round(gross_win, 2) if gross_win > 0 else 0.0)
        payoff_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else 0.0
        expectancy = round(net_pnl / len(rows), 2)
        win_rate = round((len(wins_list) / len(rows)) * 100.0, 1)

        perf = await self.get_historical_strategy_performance(symbol=symbol, days=days)

        sym_map: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            s = str(r["symbol"])
            pnl_val = float(r["realized_pnl"] or 0.0)
            bucket = sym_map.setdefault(s, {"symbol": s, "trades": 0, "wins": 0, "net_pnl": 0.0})
            bucket["trades"] += 1
            if pnl_val > 0.001:
                bucket["wins"] += 1
            bucket["net_pnl"] += pnl_val

        by_symbol = [
            {
                "symbol": b["symbol"],
                "trades": b["trades"],
                "win_rate": round((b["wins"] / b["trades"]) * 100.0, 1),
                "net_pnl": round(b["net_pnl"], 2),
            }
            for b in sorted(sym_map.values(), key=lambda x: x["net_pnl"], reverse=True)
        ]

        return {
            "total_trades": len(rows),
            "wins": len(wins_list),
            "losses": len(losses_list),
            "breakevens": be_count,
            "win_rate": win_rate,
            "net_pnl": round(net_pnl, 2),
            "total_commission": round(tot_comm, 4),
            "net_after_commission": round(net_after, 2),
            "profit_factor": profit_factor,
            "payoff_ratio": payoff_ratio,
            "expectancy": expectancy,
            "max_drawdown": perf.get("max_drawdown", 0.0),
            "by_symbol": by_symbol,
        }

    async def get_trades(self, limit: int = 20, page: int = 1, symbol: Optional[str] = None) -> Dict[str, Any]:
        offset = (page - 1) * limit

        def _op() -> Dict[str, Any]:
            conn = self._get_connection()
            try:
                query = "SELECT * FROM trades"
                params: List[Any] = []
                if symbol:
                    query += " WHERE symbol = ?"
                    params.append(symbol)
                query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
                params.extend([limit, offset])

                cursor = conn.execute(query, params)
                rows = [dict(row) for row in cursor.fetchall()]

                count_query = "SELECT COUNT(*) as total FROM trades"
                count_params: List[Any] = []
                if symbol:
                    count_query += " WHERE symbol = ?"
                    count_params.append(symbol)
                total = conn.execute(count_query, count_params).fetchone()["total"]

                return {"total": total, "page": page, "limit": limit, "items": rows}
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_latest_agent_logs(self, limit: int = 10) -> List[Dict[str, Any]]:
        def _op() -> List[Dict[str, Any]]:
            conn = self._get_connection()
            try:
                cursor = conn.execute("SELECT * FROM agent_logs ORDER BY created_at DESC LIMIT ?", (limit,))
                return [dict(row) for row in cursor.fetchall()]
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_latest_reflections(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Retrieves recent post-trade retrospective reflections from agent_reflections table with read-time sanitization."""
        def _op() -> List[Dict[str, Any]]:
            conn = self._get_connection()
            try:
                cursor = conn.execute(
                    """
                    SELECT ar.*, t.side, t.entry_price, t.exit_price
                    FROM agent_reflections ar
                    LEFT JOIN trades t ON ar.trade_id = t.id
                    ORDER BY ar.created_at DESC LIMIT ?
                    """,
                    (limit,)
                )
                rows = [dict(row) for row in cursor.fetchall()]
                try:
                    from src.backend.agents.reflection_agent import ReflectionAuditAgent
                    for r in rows:
                        if r.get("strategy_adjustments"):
                            r["strategy_adjustments"] = ReflectionAuditAgent.sanitize_strategy_adjustments(
                                str(r["strategy_adjustments"])
                            )
                except Exception:
                    pass
                return rows
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_unaudited_closed_trades(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Retrieves closed trades that do not yet have an associated audit record in agent_reflections."""
        def _op() -> List[Dict[str, Any]]:
            conn = self._get_connection()
            try:
                cursor = conn.execute(
                    """
                    SELECT t.*
                    FROM trades t
                    LEFT JOIN agent_reflections ar ON t.id = ar.trade_id
                    WHERE t.status = 'CLOSED' AND ar.id IS NULL
                    ORDER BY t.id ASC LIMIT ?
                    """,
                    (limit,)
                )
                return [dict(row) for row in cursor.fetchall()]
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_retrospective_memory(
        self,
        symbol: Optional[str] = None,
        max_reflections: int = 3,
        stats_lookback: int = 10
    ) -> Dict[str, Any]:
        """
        Dual-Horizon Retrospective Memory:
        1. Macro Horizon: Aggregates performance stats across the last N closed trades.
        2. Micro Horizon: Retrieves the last M qualitative post-mortem reflections.
        """
        def _op() -> Dict[str, Any]:
            conn = self._get_connection()
            try:
                # 1. Macro Horizon: Performance stats on closed trades
                trades_query = "SELECT id, symbol, side, realized_pnl, status, created_at FROM trades WHERE status = 'CLOSED'"
                params: List[Any] = []
                if symbol:
                    trades_query += " AND symbol = ?"
                    params.append(symbol)
                trades_query += " ORDER BY id DESC LIMIT ?"
                params.append(stats_lookback)

                cursor = conn.execute(trades_query, params)
                recent_trades = [dict(r) for r in cursor.fetchall()]

                total_trades = len(recent_trades)
                wins = sum(1 for t in recent_trades if (t.get("realized_pnl") or 0.0) > 0.001)
                losses = sum(1 for t in recent_trades if (t.get("realized_pnl") or 0.0) < -0.001)
                breakeven = total_trades - wins - losses
                cum_pnl = sum((t.get("realized_pnl") or 0.0) for t in recent_trades)
                win_rate = round((wins / (wins + losses) * 100), 1) if (wins + losses) > 0 else 0.0

                gross_win = sum((t.get("realized_pnl") or 0.0) for t in recent_trades if (t.get("realized_pnl") or 0.0) > 0.001)
                gross_loss = abs(sum((t.get("realized_pnl") or 0.0) for t in recent_trades if (t.get("realized_pnl") or 0.0) < -0.001))
                profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (round(gross_win, 2) if gross_win > 0 else 0.0)

                # Compute current streak (e.g. "4 Wins", "1 Loss", "Neutral")
                current_streak = "N/A"
                if recent_trades:
                    first_pnl = recent_trades[0].get("realized_pnl") or 0.0
                    first_type = "Win" if first_pnl > 0.001 else ("Loss" if first_pnl < -0.001 else "BE")
                    streak_count = 0
                    for t in recent_trades:
                        p = t.get("realized_pnl") or 0.0
                        this_type = "Win" if p > 0.001 else ("Loss" if p < -0.001 else "BE")
                        if this_type == first_type:
                            streak_count += 1
                        else:
                            break
                    current_streak = f"{streak_count} Consecutive {first_type}s" if streak_count > 1 else f"1 {first_type}"

                # 2. Micro Horizon: Qualitative Reflections
                ref_query = """
                    SELECT ar.*, t.side, t.entry_price, t.exit_price
                    FROM agent_reflections ar
                    LEFT JOIN trades t ON ar.trade_id = t.id
                """
                ref_params: List[Any] = []
                if symbol:
                    ref_query += " WHERE ar.symbol = ?"
                    ref_params.append(symbol)
                ref_query += " ORDER BY ar.id DESC LIMIT ?"
                ref_params.append(max_reflections)

                ref_cursor = conn.execute(ref_query, ref_params)
                reflections = [dict(r) for r in ref_cursor.fetchall()]

                return {
                    "stats": {
                        "lookback_trades": total_trades,
                        "wins": wins,
                        "losses": losses,
                        "breakeven": breakeven,
                        "win_rate_pct": win_rate,
                        "profit_factor": profit_factor,
                        "cumulative_pnl": round(cum_pnl, 2),
                        "current_streak": current_streak
                    },
                    "reflections": reflections
                }
            finally:
                conn.close()

        return await asyncio.to_thread(_op)

    async def get_formatted_retrospective_context(
        self,
        symbol: Optional[str] = None,
        max_reflections: int = 3,
        stats_lookback: int = 10
    ) -> str:
        """Formats Dual-Horizon memory into a clean, token-efficient prompt string."""
        data = await self.get_retrospective_memory(symbol=symbol, max_reflections=max_reflections, stats_lookback=stats_lookback)
        stats = data["stats"]
        reflections = data["reflections"]

        if stats["lookback_trades"] == 0 and not reflections:
            return "No prior closed trade history available (Initial execution phase)."

        lines = [
            f"Historical Stats (Last {stats['lookback_trades']} Trades): Win Rate {stats['win_rate_pct']}% ({stats['wins']}W/{stats['losses']}L/{stats['breakeven']}BE) | PF: {stats.get('profit_factor', 0.0)} | Net Realized: ${stats['cumulative_pnl']:+.2f} | Streak: {stats['current_streak']}"
        ]

        if reflections:
            try:
                from src.backend.agents.reflection_agent import ReflectionAuditAgent
                sanitizer = ReflectionAuditAgent.sanitize_strategy_adjustments
            except Exception:
                sanitizer = lambda x: x
            lines.append("Recent Post-Mortem Audit Lessons (Advisory Historical Context):")
            for idx, rf in enumerate(reflections, start=1):
                pnl = float(rf.get("realized_pnl") or 0.0)
                outcome = "WIN" if pnl > 0.001 else ("LOSS" if pnl < -0.001 else "BE")
                notes = (rf.get("reflection_notes") or "").strip().replace("\n", " ")
                raw_adj = (rf.get("strategy_adjustments") or "").strip().replace("\n", " ")
                adj = sanitizer(raw_adj)
                lines.append(f"  {idx}. Trade #{rf.get('trade_id', '?')} ({outcome} ${pnl:+.2f}): {notes[:140]}... -> Adjustment: {adj[:120]}")

        return "\n".join(lines)


