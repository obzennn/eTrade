# Database Schema Documentation — eTrade
> **Document Status**: Active / Living Document  
> **Document Owner**: Database Designer Agent  
> **Database Engine**: SQLite 3.45+ (configured with `PRAGMA journal_mode=WAL;` and `PRAGMA synchronous=NORMAL;`)  

---

## 1. Database Overview
**eTrade** uses an embedded **SQLite3** database utilizing the Write-Ahead Logging (`WAL`) mode. 

**Justification for SQLite WAL**:
1. **Microsecond Latency**: In-process database eliminates network TCP/socket latency between Python execution engines and storage.
2. **High-Throughput Concurrency**: SQLite WAL allows multiple concurrent read connections (FastAPI REST endpoints and WebSocket stream daemons) without blocking write connections (order executor and agent logger).
3. **Zero Maintenance**: Self-contained single-file database (`data/etrade.db`) ideal for zero-trust deployment with automated file backups.

---

## 2. Entity Relationship Diagram (ERD)

```mermaid
erDiagram
    TRADES ||--o{ AGENT_REFLECTIONS : "reflected_by"
    AGENT_LOGS ||--o| TRADES : "originates"
    
    TRADES {
        INTEGER id PK
        TEXT symbol
        TEXT side
        REAL entry_price
        REAL exit_price
        REAL qty
        REAL realized_pnl
        REAL commission
        REAL stop_loss
        REAL take_profit
        REAL trailing_stop
        REAL highest_price
        INTEGER leverage
        REAL initial_sl_dist
        TEXT status
        TEXT entry_time
        TEXT exit_time
        TEXT created_at
        TEXT updated_at
    }

    AGENT_LOGS {
        INTEGER id PK
        TEXT symbol
        TEXT proposed_action
        REAL price
        TEXT macro_regime
        TEXT quant_signal
        TEXT risk_decision
        TEXT risk_reason
        TEXT optimal_order_type
        INTEGER consensus
        TEXT raw_agent_thoughts
        TEXT created_at
    }

    AGENT_REFLECTIONS {
        INTEGER id PK
        INTEGER trade_id FK
        TEXT symbol
        REAL realized_pnl
        TEXT reflection_notes
        TEXT strategy_adjustments
        TEXT created_at
    }

    PNL_SNAPSHOTS {
        INTEGER id PK
        REAL total_equity
        REAL daily_pnl
        REAL daily_drawdown_pct
        REAL peak_equity
        TEXT created_at
    }

    STRATEGY_PARAMETERS {
        INTEGER id PK
        TEXT parameter_key UK
        TEXT parameter_value
        TEXT description
        TEXT updated_at
    }
```

---

## 3. Table Definitions (Data Dictionary)

### 3.1 Table: `trades`
Stores filled orders, position lifecycle, and realized PnL.
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique trade identifier |
| `symbol` | VARCHAR(20) | NOT NULL | Trading symbol (e.g. BTCUSDT) |
| `side` | VARCHAR(10) | NOT NULL CHECK (side IN ('LONG', 'SHORT')) | Position side |
| `entry_price` | REAL | NOT NULL | Average fill price at entry |
| `exit_price` | REAL | NULLABLE | Average fill price at exit |
| `qty` | REAL | NOT NULL | Base asset quantity executed |
| `realized_pnl` | REAL | DEFAULT 0.0 | Net realized PnL in USDT |
| `commission` | REAL | DEFAULT 0.0 | Total Binance fees paid in USDT |
| `status` | VARCHAR(20) | NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED', 'CANCELLED')) | Trade state |
| `stop_loss` | REAL | DEFAULT 0.0 | Protective stop loss price |
| `take_profit` | REAL | DEFAULT 0.0 | Primary take profit price target |
| `trailing_stop` | REAL | DEFAULT 0.0 | Dynamic ratcheted trailing stop price |
| `highest_price` | REAL | DEFAULT 0.0 | Peak favorable price reached during trade lifecycle |
| `leverage` | INTEGER | DEFAULT 5 | Futures leverage multiplier applied |
| `initial_sl_dist` | REAL | DEFAULT 0.0 | Immutable initial 1R stop-loss distance (`abs(entry_price - stop_loss)`) persisted for restart-safe BE/Trailing hydration |
| `entry_time` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Timestamp when position opened |
| `exit_time` | TIMESTAMP | NULLABLE | Timestamp when position closed |
| `created_at` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Audit timestamp |
| `updated_at` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Audit timestamp |

### 3.2 Table: `agent_logs`
Detailed audit log of deliberations from the 5-Agent Council.
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique log entry ID |
| `symbol` | VARCHAR(20) | NOT NULL | Evaluated market symbol |
| `proposed_action` | VARCHAR(10) | NOT NULL CHECK (proposed_action IN ('LONG', 'SHORT', 'NEUTRAL')) | Action evaluated |
| `price` | REAL | NOT NULL | Market price at time of deliberation |
| `macro_regime` | VARCHAR(30) | NOT NULL | Regime identified by Macro Agent |
| `quant_signal` | VARCHAR(30) | NOT NULL | Signal from Quant Strategy Agent |
| `risk_decision` | VARCHAR(20) | NOT NULL CHECK (risk_decision IN ('APPROVED', 'VETO')) | Decision by Risk Veto Agent |
| `risk_reason` | TEXT | NULLABLE | Justification or veto rationale |
| `optimal_order_type` | VARCHAR(20) | DEFAULT 'LIMIT' | Recommendation from Execution Sniper Agent |
| `consensus` | INTEGER | NOT NULL DEFAULT 0 | 1 if approved, 0 if rejected |
| `raw_agent_thoughts` | TEXT | NULLABLE | JSON containing reasoning from all agents |
| `created_at` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Audit timestamp |

### 3.3 Table: `agent_reflections`
Post-trade retrospective reflections generated by `ReflectionAuditAgent`.
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Reflection record ID |
| `trade_id` | INTEGER | NOT NULL REFERENCES trades(id) ON DELETE CASCADE | Associated trade ID |
| `symbol` | VARCHAR(20) | NOT NULL | Traded symbol |
| `realized_pnl` | REAL | NOT NULL | Realized PnL of reflected trade |
| `reflection_notes` | TEXT | NOT NULL | Analysis of what worked and what failed |
| `strategy_adjustments` | TEXT | NULLABLE | Recommended parameter modifications |
| `created_at` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Audit timestamp |

### 3.4 Table: `pnl_snapshots`
High-frequency and periodic snapshots for tracking portfolio equity and drawdown.
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Snapshot ID |
| `total_equity` | REAL | NOT NULL | Total portfolio equity in USDT |
| `daily_pnl` | REAL | NOT NULL | Realized + unrealized daily PnL |
| `daily_drawdown_pct` | REAL | NOT NULL | Current daily drawdown in % |
| `peak_equity` | REAL | NOT NULL | High-water mark equity |
| `created_at` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Snapshot timestamp |

### 3.4.1 Snapshot Retention & Pruning Policy (TR-020)
To avoid unbounded database growth while preserving high-resolution equity curves for active sessions:
- Records in `pnl_snapshots` older than 14 days (`datetime('now', '-14 days')`) are automatically pruned during bot initialization and hourly telemetry maintenance via `prune_old_pnl_snapshots(retention_days=14)`.

### 3.5 Table: `strategy_parameters`
Key-value store for live configurable parameters and agent confidence weights.
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Parameter ID |
| `parameter_key` | VARCHAR(100) | NOT NULL UNIQUE | Unique config identifier |
| `parameter_value` | TEXT | NOT NULL | Stored value (JSON/string) |
| `description` | TEXT | NULLABLE | Human-readable description |
| `updated_at` | TIMESTAMP | NOT NULL DEFAULT CURRENT_TIMESTAMP | Last updated timestamp |

---

## 4. Data Classification Matrix
- **PII / PHI Content**: ZERO. No Personally Identifiable Information (PII), names, email addresses, or phone numbers are stored.
- **Financial Sensitivity**: HIGH. Contains portfolio balances, trading performance, and order execution prices.
- **Encryption**: Local storage is protected via OS filesystem permissions on localhost (`127.0.0.1`).

---

## 5. Indexing Strategy & Query Optimization
| Index Name | Table | Columns | Query Pattern Justification |
|------------|-------|---------|-----------------------------|
| `idx_trades_symbol_status` | `trades` | `(symbol, status)` | Fast lookup of active positions by symbol in `PositionManager`. |
| `idx_trades_status_symbol` | `trades` | `(status, symbol)` | High-speed range scan for all open positions without table scan. |
| `idx_trades_created_at` | `trades` | `(created_at DESC)` | Optimizes paginated `/trades` queries in Next.js dashboard. |
| `idx_agent_logs_symbol_created` | `agent_logs` | `(symbol, created_at DESC)` | Real-time retrieval of latest agent deliberation on dashboard. |
| `idx_agent_reflections_trade_id` | `agent_reflections` | `(trade_id)` | Mandatory Foreign Key index for fast joins. |
| `idx_pnl_snapshots_created` | `pnl_snapshots` | `(created_at DESC)` | Used by balance daemon to compute daily high-water mark. |

---

## 6. Seed Data Specification
Initial configuration entries injected into `strategy_parameters`:
- `RISK_PER_TRADE_PCT`: `0.015` (1.5% risk per trade)
- `MAX_DAILY_DRAWDOWN_PCT`: `0.04` (4% max daily drawdown killswitch)
- `MIN_RR_RATIO`: `2.0` (1:2 minimum Risk-to-Reward)
- `DEFAULT_LEVERAGE`: `5` (5x leverage)
- `GROQ_MODEL_PRIMARY`: `openai/gpt-oss-120b`
- `GROQ_MODEL_FAST`: `openai/gpt-oss-20b`

---

## 7. Changelog
| Date | Author | Description |
|------|--------|-------------|
| 2026-09-07 | Database Designer | Initial formal database schema documentation for TradeLocal |
| 2026-09-18 | Database Designer | Added `idx_trades_status_symbol`, aligned risk defaults (1.5%/4%), added profit_factor to stats |
| 2026-09-23 | Database Designer & CSO | Iteration 44: Documented TR-020 Automated 14-day PnL Snapshot Retention & Pruning Policy |
| 2026-10-27 | Database Designer & CSO | Iteration 53: Migrated default database path to `data/tradeengine.db` (with seamless fallback from `tradelocal.db`) and pruned dead `purge_corrupted_pnl_snapshots()` method |
| 2026-12-05 | eTrade Orchestrator | Iteration 63: Rebranded schema docs to `eTrade` and migrated default database path to `data/etrade.db` |
