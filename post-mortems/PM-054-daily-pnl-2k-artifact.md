# Incident Post-Mortem: PM-054
# Daily PnL Synthetic Baseline Distortion & Pytest Cross-Contamination

| Metric | Details |
|---|---|
| **Incident ID** | PM-054 |
| **Date of Occurrence** | 2026-10-27 UTC |
| **Resolution Date** | 2026-10-28 UTC |
| **Severity** | High (Telemetry & Data Integrity Anomaly; Zero Financial Loss) |
| **Incident Owner** | Cyber Security Auditor (SecOps) & Chief Swarm Orchestrator |
| **Affected Components** | `binance_client.py`, `db_service.py`, `risk_service.py`, `tests/conftest.py`, `test_api_endpoints.py` |
| **Governing Standards** | `TR-031`, `ADR-026`, `BR-002`, `BR-022`, `BR-023` |
| **Final Resolution Status** | ✅ RESOLVED & HARDENED |

---

## 1. Executive Summary

On 2026-10-27, the autonomous trading engine operator identified an anomalous telemetry reading across the TradeEngine Web UI dashboard and connected Discord webhook channels:
- **Observed Metric**: Daily PnL displayed **`+$2,542.33`** on a total portfolio equity of **`~$3,542.33`** (~+71.8% intraday return).
- **Actual On-Chain / Exchange Reality**: Binance Futures USDⓈ-M wallet balance was **`$3,534.91`** with **`+$7.42`** unrealized PnL from an active position (`Trade #40: SOLUSDT LONG`). Real intraday net profit was exactly **`+$7.42`**.
- **Financial & Capital Impact**: **$0.00** financial loss. Real funds on Binance Futures remained fully secure and accounted for. Open position brackets (Stop Loss and Take Profit) remained intact and active on the exchange matching engine.
- **Operational Impact**: Distorted telemetry created a false impression of explosive intraday alpha, masking true portfolio variance and corrupting historical PnL records in local SQLite tables (`data/tradeengine.db` and legacy `data/tradelocal.db`).

Forensic analysis initiated under Iteration 54 uncovered three intersecting structural defects spanning exchange client error handling, unisolated automated test runs, and unvalidated database baseline queries.

---

## 2. Root Cause Analysis (Three Intersecting Vectors)

The anomaly was not caused by a single isolated bug, but rather by the confluence of three distinct architectural vectors:

```
+-----------------------------------------------------------------------------------+
| Vector 1: Binance Client Error Handling                                           |
| BinanceFuturesClient.get_account_summary() returned default_val = 1000.0 on       |
| network drops or uninitialized state, failing to check `if not self.api_key`.     |
+-----------------------------------------------------------------------------------+
                                         │
                                         ▼ (triggered by)
+-----------------------------------------------------------------------------------+
| Vector 2: Pytest Database Cross-Contamination                                     |
| Pytest execution ran TradingBot(config=Config()) without setting isolated DB_PATH.|
| DBService._resolve_path defaulted to production `data/tradeengine.db`.            |
| Tests injected 36 synthetic snapshot rows (total_equity = 1000.0) into prod DB.   |
+-----------------------------------------------------------------------------------+
                                         │
                                         ▼ (consumed by)
+-----------------------------------------------------------------------------------+
| Vector 3: Naive First-Row Daily Baseline Selection                                |
| DBService.get_day_start_equity() executed SELECT total_equity ... ORDER BY id ASC |
| LIMIT 1, selecting poisoned test row (id=67749, total_equity = 1000.0).           |
| RiskService calculated: $3,542.33 - $1,000.00 = +$2,542.33 Daily PnL.             |
+-----------------------------------------------------------------------------------+
```

### Vector 1: Authenticated Zero-Fallback Breach (`src/backend/services/binance_client.py`)
In `BinanceFuturesClient.get_account_summary()`, `get_account_equity()`, `get_available_balance()`, and `get_wallet_balance()`, the client implemented fallback logic designed for unauthenticated mock/paper simulations:
```python
# VULNERABLE HISTORICAL IMPLEMENTATION:
if not self.last_known_equity:
    return 1000.0  # Synthetic paper default leaked into authenticated sessions!
```
The method failed to distinguish between an unauthenticated demo environment (`not self.api_key`) and an authenticated session (`bool(self.api_key) == True`) experiencing an uninitialized cache or transient network timeout. When tests or background tasks triggered account balance calls without mock responses or before initial exchange response arrived, the client returned `$1,000.00`.

### Vector 2: Pytest Session Database Cross-Contamination (`tests/`)
Prior to Iteration 54, `tests/conftest.py` did not enforce global session-level SQLite path redirection. When running tests such as `tests/unit/test_trailing_stop_and_reconciliation.py` or `tests/integration/test_api_endpoints.py`:
- `TradingBot(config=Config())` was instantiated.
- `DBService._resolve_path(db_path=None)` defaulted to `data/tradeengine.db`.
- Calling `await bot.stop()` or hitting `/api/v1/status` triggered `RiskService.update_equity_metrics()`.
- Because test executions lacked live exchange credentials, `get_account_summary()` returned the synthetic `$1,000.00` fallback from Vector 1.
- `RiskService` persisted these synthetic metrics via `record_pnl_snapshot()`, contaminating production `data/tradeengine.db` with 36 rows having `total_equity = 1000.0`.

### Vector 3: Naive Opening Baseline Query (`src/backend/services/db_service.py`)
At start of day or upon risk metric recalculation, `DBService.get_day_start_equity()` queried:
```sql
SELECT total_equity FROM pnl_snapshots 
WHERE date(created_at) = date('now') 
ORDER BY id ASC LIMIT 1;
```
On 2026-10-27, the earliest row recorded after 00:00:00 UTC happened to be snapshot `id=67749`, written by a test run with `total_equity = 1000.0`. 
When the live bot resumed or polled exchange metrics:
1. Live equity was accurately fetched from Binance: `$3,534.91` wallet + `$7.42` uPnL = `$3,542.33`.
2. Day start equity was loaded from `id=67749`: `$1,000.00`.
3. Daily PnL was computed as:
   $$\text{Daily PnL} = \text{Current Equity} - \text{Day Start Equity} = \$3,542.33 - \$1,000.00 = +\$2,542.33$$

---

## 3. Threat Modeling & Safety Impact Analysis

A rigorous forensic audit was conducted to verify why this data distortion did **not** trigger secondary execution failures or false capital liquidations:

### A. Emergency Killswitch (`BR-002`) Invariant Verification
`BR-002` mandates an emergency halt if intraday drawdown exceeds 4.0% (`0.04`). The drawdown formula is:
$$\text{daily\_drawdown\_pct} = \max\left(0.0, \frac{\text{day\_peak\_equity} - \text{current\_equity}}{\text{day\_peak\_equity}}\right)$$
- During the anomaly, `day_peak_equity` was updated to `max(day_start_equity, current_equity) = max($1,000.00, $3,542.33) = $3,542.33`.
- Because `current_equity` was `$3,542.33`, the numerator `day_peak_equity - current_equity` was `$0.00`.
- Intraday drawdown remained `0.00%`.
- **Verdict**: The killswitch remained safely inactive. The bot did **not** trigger false panic liquidations or freeze order executions.

### B. Leverage (`BR-022`) & Dollar Risk Cap (`BR-023`) Verification
- `RiskVetoAgent` sizing calculations derive position risk from `total_equity * effective_risk_pct` capped by `self.max_risk_usdt = $35.00` (`BR-023`) and maximum leverage `5x` (`BR-022`).
- Live account equity fetched from Binance was `$3,542.33`, not `$1,000.00`. Sizing for new trades was bounded by the real equity and clamped by the `$35.00` hard ceiling.
- Leverage remained strictly clamped to $[2\text{x}, 5\text{x}]$.
- **Verdict**: Capital exposure constraints functioned exactly as designed.

---

## 4. Remediation Architecture (`TR-031` / `ADR-026`)

To permanently eliminate this vulnerability class, a three-pillar defense-in-depth remediation was codified and implemented:

### Pillar 1: Authenticated Zero-Fallback Guarantee (`TR-031.1`)
In `src/backend/services/binance_client.py`:
- In unauthenticated paper/mock mode (`not self.api_key`), the client retains the default `$1,000.00` fallback (`self.last_known_* if self.last_known_* > 0 else 1000.0`).
- In authenticated mode (`bool(self.api_key) == True`), synthetic constants (`1000.0` or `10000.0`) are **strictly prohibited**. On network errors, rate-limit bans (`self.is_banned()`), or empty responses, the client returns cached `self.last_known_*` (or `0.0` if uninitialized). The engine fails closed rather than fabricating synthetic collateral.

### Pillar 2: Artifact-Aware Baseline Filtering & Self-Healing Sanitization (`TR-031.2`)
In `src/backend/services/db_service.py` & `risk_service.py`:
- **Artifact Detection Filter**: `DBService._is_synthetic_artifact(val, reference_equity)` detects if `val in (1000.0, 10000.0)` and divergence from live equity exceeds 35% (`abs(ref - val) / val > 0.35`). This filters corrupted rows for capital $> \$1,350$ while legitimately preserving legitimate accounts starting near $\$1,000$.
- **Baseline Queries**: `get_day_start_equity(reference_equity)` and `get_day_peak_equity(reference_equity)` bypass artifact rows.
- **Self-Healing Sanitization**: `DBService.sanitize_corrupted_pnl_snapshots(live_equity)` executes:
  - Purges all artifact rows where `total_equity IN (1000.0, 10000.0)` with divergence $> 35\%$.
  - Recalibrates `daily_pnl`, `peak_equity`, and `daily_drawdown_pct` for all affected historical dates based on the true day start equity.
- **In-Memory Recalibration**: `RiskService.update_equity_metrics()` detects poisoned in-memory `day_start_equity` or `day_peak_equity` and automatically triggers sanitization and baseline re-querying.

### Pillar 3: Hermetic Pytest Database Isolation (`TR-031.3`)
In `tests/conftest.py` & `tests/integration/test_api_endpoints.py`:
- Global session-level isolation in `tests/conftest.py`: Creates a temporary directory (`tradeengine_pytest_*`), sets `os.environ["DB_PATH"] = ... / pytest_isolated.db` prior to any application module imports, and cleans up on session termination via `atexit`.
- `DBService._resolve_path(db_path=None)` checks `os.getenv("DB_PATH")` before resolving to default paths.
- `tests/integration/test_api_endpoints.py`: Explicitly mocks `bot.db.record_pnl_snapshot = AsyncMock()` to guarantee zero test writes to disk.

---

## 5. Security & Verification Evidence

### 1. Unit & Regression Test Suite
A dedicated test suite `tests/unit/test_baseline_integrity_and_zero_fallback.py` was introduced containing 7 hermetic test cases verifying all facets of `TR-031`:
- `test_tr031_authenticated_binance_client_never_returns_fake_1000_fallback` (PASSED)
- `test_tr031_paper_mode_binance_client_preserves_1000_default` (PASSED)
- `test_tr031_db_day_start_and_peak_filter_1000_artifact_for_3535_account` (PASSED)
- `test_tr031_db_preserves_legitimate_1000_account` (PASSED)
- `test_tr031_sanitize_corrupted_pnl_snapshots_purges_and_recalibrates` (PASSED)
- `test_tr031_risk_service_live_self_healing_from_poisoned_1000_baseline` (PASSED)
- `test_tr031_pytest_session_db_isolation_active` (PASSED)

Full repository test execution:
```
python -B -m pytest tests -q
199 passed in 15.41s (Exit Code 0)
```

### 2. Database Sanitization Audit
Both SQLite production stores were audited and sanitized against live equity `$3,549.47`:
- `data/tradeengine.db`: 696 artifact snapshot rows purged and recalibrated.
- `data/tradelocal.db`: 1372 artifact snapshot rows purged and recalibrated.
- Post-sanitization query confirmation:
  - `SELECT COUNT(*) FROM pnl_snapshots WHERE total_equity = 1000.0` = **`0`**
  - `SELECT COUNT(*) FROM pnl_snapshots WHERE daily_pnl > 2000.0` = **`0`**
  - Date `2026-10-27` PnL range recalibrated to true values `[-$10.09, +$25.81]`.

### 3. Static Security & SAST Analysis
- **Secret Scanning**: Executed `python -B scripts/secret_scan.py` -> `ZERO HARDCODED SECRETS DETECTED. ALL REPOSITORY ASSETS CLEAN.` (Exit Code 0).
- **SAST (Bandit)**: Ran `bandit -r src/backend/ -ll`. Confirmed 0 High, 0 Critical issues. The 2 Medium findings (B608 on `db_service.py:462, 470`) were verified as false positives: query strings construct `placeholders` (`"?,?"`) and `or_clauses` from internal hardcoded float constants `(1000.0, 10000.0)`, with all evaluation values parameterized via `?`. Zero CWE-89 SQL injection risk exists.

---

## 6. Action Items & Lessons Learned

| Item | Action | Owner | Status |
|---|---|---|---|
| **AI-1** | Codify `TR-031` in `docs/RULES.md` and `ADR-026` in `docs/ARCHITECTURE.md` | Architect / CSO | Completed |
| **AI-2** | Enforce authenticated zero-fallback across all exchange balance endpoints | Backend Engineer | Completed |
| **AI-3** | Implement artifact-aware baseline queries and DB self-healing sanitizer | Backend Engineer | Completed |
| **AI-4** | Enforce global session-level Pytest SQLite isolation via `tests/conftest.py` | Backend Engineer | Completed |
| **AI-5** | Author 7-test hermetic test suite in `test_baseline_integrity_and_zero_fallback.py` | QA Agent | Completed |
| **AI-6** | Execute forensic sanitization of `data/tradeengine.db` and `data/tradelocal.db` | QA / SecOps | Completed |
| **AI-7** | Re-run full test suite and SAST scan to verify zero regressions | SecOps Auditor | Completed |

**Sign-off**:  
Cyber Security Auditor (SecOps) & Chief Swarm Orchestrator  
Approved for Phase 6 Final Wrap-up.
