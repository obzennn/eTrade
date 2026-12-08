# Business & Operational Rules (RULES) — eTrade
> **Document Status**: Active / Living Document  
> **Document Owner**: Business Analyst & Software Architect  

---

## 1. Business Rules (BR-*)

### BR-001: Autonomous Multi-Agent Consensus
- **Rule**: No trade order may be dispatched to Binance Futures without sequential approval across the Hybrid 5-Agent Council: `QuantStrategyAgent` (Proposer — Groq Cloud LPU with deterministic fallback) and `RiskVetoAgent` (Approver — 100% deterministic, 0 LLM calls). `MacroSentimentAgent` and `ExecutionSniperAgent` also run deterministically (0 LLM calls).
- **Trigger**: Confirmed 15m candle close on the top ranked market candidate.
- **Action**: Proposed setup is validated deterministically by `RiskVetoAgent`. If `RiskVetoAgent` returns `VETO`, the order is discarded immediately and status is broadcasted via WebSocket.
- **Priority**: CRITICAL

### BR-002: Maximum Daily Drawdown Killswitch
- **Rule**: If realized + unrealized daily loss exceeds 4.0% of peak daily portfolio equity (4.0% of peak equity / $4.00 on $100 modal baseline, matching `MAX_DAILY_DRAWDOWN_PCT = 0.04` and `RiskService`), all trading is halted for 24 hours.
- **Trigger**: Balance calculation daemon after every closed position or mark-to-market cycle.
- **Action**: Halt all new orders, close high-risk positions if configured, write emergency flag to SQLite, and send alert.
- **Priority**: CRITICAL

### BR-003: Deterministic Mathematical Risk-to-Reward (RR) Bracket Enforcement
- **Rule**: Minimum Risk-to-Reward ratio for any executed trade setup must be at least 1:2 (`rr_ratio >= 2.0`). To prevent LLM mental arithmetic hallucinations from producing Take-Profit prices that violate this rule, the Quant Strategy and Coordinator layers must mathematically verify and clamp the Take-Profit price such that `abs(TakeProfit - Entry) >= 2.0 * abs(Entry - StopLoss)`.
- **Trigger**: Setup generation in `QuantStrategyAgent` and pre-validation in `AgenticSwarmCoordinator`.
- **Action**: Mathematically adjust Take-Profit to satisfy `min_rr_ratio` (default: 2.0) before passing to `RiskVetoAgent`. If the adjusted Take-Profit violates structural boundaries, reject signal early.
- **Priority**: CRITICAL

### BR-004: Volatility-Adjusted Position Sizing
- **Rule**: Position sizing must be calculated based on `1.5%` default capital risk per trade (`RISK_PER_TRADE_PCT = 0.015`, floored at `0.015` for micro/small equity `<= $150` and hard-capped at `MAX_RISK_PER_TRADE_USDT = $35.0` per `BR-016` / `BR-023`: `qty = min(Equity * effective_risk_pct, max_risk_usdt) / abs(Entry - StopLoss)`).
- **Trigger**: Pre-order calculation in `RiskVetoAgent.evaluate_trade()`.
- **Action**: Calculate exact quantity rounded to exchange step-size (`SymbolSpec`), promoting safely only within micro-capital tolerances (`TR-036.4`) or capping/aborting if required margin exceeds limits (`BR-008`).
- **Priority**: HIGH

### BR-005: Cloud LLM Fallback Policy
- **Rule**: If Groq Cloud LPU (`LLMClient`) is unconfigured (`GROQ_API_KEY` empty), times out (`GROQ_TIMEOUT_SECONDS = 5.0`), or returns unparseable output across Tier 1A (`openai/gpt-oss-120b`) and Tier 1B (`openai/gpt-oss-20b`), `generate_json()` returns `None` and `QuantStrategyAgent` / `ReflectionAuditAgent` immediately fall back to deterministic rule-based heuristics.
- **Trigger**: Missing `GROQ_API_KEY`, Groq timeout, HTTP 404/429, or unparseable JSON.
- **Action**: Log warning, cascade seamlessly to Tier 1B or deterministic algorithmic fallback (`algorithmic-fallback`), and emit rate-limit telemetry on HTTP 429.
- **Priority**: MEDIUM

### BR-006: Anti-Overtrading & Candle-Close Evaluation Gate
- **Rule**: In swing/trend mode (15m timeframe), new trade setup evaluations by the AI Agent Council must strictly be triggered ONLY upon confirmed completion of a candle (`candle_open_time != last_evaluated_candle_time`) or after an enforced minimum cooldown interval (default: 60s). High-frequency evaluation on unconfirmed intra-candle ticks is prohibited to prevent overtrading and noisy signals.
- **Trigger**: Incoming market kline updates from DataFetcher.
- **Action**: If the current candle has already been analyzed and no position is open, the bot skips AI deliberation and waits for the next candle close. Active open position monitoring (SL/TP check) continues at rapid 3-second ticks.
- **Priority**: HIGH

### BR-007: London Session (14:00 WIB / 07:00 UTC) Market Screening & All-Perp Watchlist Protocol
- **Rule**: The system must track active trading sessions (Asian: 07:00-15:00 WIB, London: 14:00-22:00 WIB, New York: 20:00-04:00 WIB). During London Session Open (14:00 WIB / 07:00 UTC) and 15m candle close intervals, `MarketScreener` evaluates candidates via the Stage 0–2 All-Perp Funnel (`WATCHLIST_MODE = "ALL"`, `TOP_K_SCREEN_LIMIT = 12`) or static fallback `DEFAULT_WATCHLIST = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]` (`TR-036.3`) to identify volatility breakouts and SMC order blocks.
- **Trigger**: Scheduled screening intervals, London Prime window (`07:00-08:30 UTC`), and confirmed 15m candle close intervals.
- **Action**: Calculate confluence score across eligible pairs, rank candidates, and feed the single `#1` setup to the Hybrid 5-Agent Council.
- **Priority**: HIGH

### BR-008: Dynamic Margin Capping & Pre-Flight Exchange Margin Gate
- **Rule**: Position notional value must NEVER exceed allowable margin limits. `RiskVetoAgent` must enforce a maximum margin allocation cap (default: 50% of available equity) at active leverage: `max_allowed_qty = (Equity * max_margin_usage_pct * Leverage) / EntryPrice`. If `(Risk / StopLossDistance)` exceeds this limit, quantity must be clamped. Furthermore, `ExecutionService` must synchronize exchange leverage via `POST /fapi/v1/leverage` and perform a pre-flight margin check against `availableBalance` before placing any entry order to eliminate Binance API error -2019 (`Margin is insufficient`).
- **Trigger**: Position sizing evaluation in `RiskVetoAgent` and order dispatch in `ExecutionService`.
- **Action**: Clamp quantity to safe margin allocation. If equity is insufficient for minimum contract step size (0.001 BTC), issue HARD VETO.
- **Priority**: CRITICAL

---

## 2. Validation Rules (VR-*)

### VR-001: Symbol Format & Dynamic Exchange Perpetual Whitelist
- **Field**: `symbol`
- **Type**: string
- **Required**: true
- **Allowed Values**: All active USDⓈ-M / USDC perpetual contracts discovered via Stage 0 exchange metadata (`contractType == "PERPETUAL"`, `status == "TRADING"`, listing age $\ge 7$ days), or configured static watchlist symbols (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `DOGEUSDT`, `1000PEPEUSDT`, etc.).
- **Pattern**: `^[A-Z0-9_-]+$`
- **Error Message**: "Symbol must be an approved active futures perpetual pair."

### VR-002: Leverage Limit
- **Field**: `leverage`
- **Type**: integer
- **Range**: `1 <= leverage <= 5` (Adaptive range `2x - 5x`; Default `LEVERAGE = 5`, `MIN_LEVERAGE = 2`, `MAX_LEVERAGE = 5` per `BR-022`)
- **Error Message**: "Leverage cannot exceed 5x for safe quantitative operation."

### VR-003: Groq Cloud LLM Configuration
- **Field**: `GROQ_MODEL`, `GROQ_FAST_MODEL`, `GROQ_TIMEOUT_SECONDS`
- **Type**: string / float
- **Default**: `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `5.0` seconds (local Ollama daemon decommissioned in Iteration 61)
- **Error Message**: "GROQ_TIMEOUT_SECONDS must be a positive float; unconfigured GROQ_API_KEY cleanly activates deterministic fallback."

### VR-004: Flat Dark Terminal UI Design Constraints
- **Rule**: UI components must strictly adhere to matte dark Flat UI principles (`src/frontend/src/components/`).
- **Constraints**:
  - Box shadows: `box-shadow: none` with crisp `1px` structural borders (`border-[#232733]`).
  - Backdrop blur / glassmorphism: Strictly prohibited (`backdrop-blur: none`).
  - Color gradients: Strictly prohibited for UI surfaces and buttons; use solid matte flat colors.
  - Border radius: Compact terminal rounding (`rounded-md`, `rounded-lg`, `rounded-xl` on outer workspace cards, zero exaggerated pill bloat).
  - Contrast: WCAG AAA/AA compliant high-contrast text and tabular monospace numbers on matte surfaces.

### VR-005: Proportional Altcoin ATR Scaling
- **Rule**: ATR calculation in setup evaluation and market screening must never use an arbitrary absolute floor (such as `100.0` intended for BTC), but must scale proportionally as `max(price * 0.005, price * 0.01)` to support micro-priced altcoins (e.g. XRP, DOGE, ADA) without distorting stop-loss distances and risk sizing.
- **Priority**: HIGH

---

## 3. Access & Network Rules (AR-*)

### AR-001: Zero-Trust Localhost Binding
- **Rule**: FastAPI backend and Next.js frontend MUST strictly bind to `127.0.0.1`.
- **Constraint**: Under no circumstances should services bind to `0.0.0.0` or expose unauthenticated ports to public networks.

### AR-002: API Credential Isolation
- **Rule**: Binance API keys and Discord Webhook URLs must strictly be loaded from environment variables or `.env`. Never log secrets in plaintext.

---

## 4. Data Rules (DR-*)

### DR-001: SQLite WAL Mode Concurrency
- **Rule**: Database connections must configure `PRAGMA journal_mode=WAL;` and `PRAGMA synchronous=NORMAL;` with connection pooling or single-thread writer lock to prevent `database is locked` exceptions.

### DR-002: Dynamic Loop-Safe SQLite Singleton Lock & Busy Timeout
- **Rule**: `DBService` lock must be lazily initialized per event loop context to avoid `RuntimeError: Task attached to a different loop`, and database connections must configure `PRAGMA busy_timeout = 5000;` to withstand concurrent transaction latency during high-frequency candle evaluation without raising `database is locked`.
- **Priority**: CRITICAL

### DR-003: NaN / Infinity Sanitization
- **Rule**: All floating-point metrics (Win rate, Sharpe ratio, Drawdown) sent through REST or WebSocket must pass through a NaN sanitizer converting `NaN` and `Inf` to `None` / `null`.

---

## 5. Technical Rules (TR-*)

### TR-001: Groq Async Client (`LLMClient`) & Timeout Deadline
- **Rule**: All agentic inference calls in `LLMClient` (`src/backend/agents/llm_client.py`) must use an async non-blocking HTTP client (`aiohttp`) with configurable timeout (`GROQ_TIMEOUT_SECONDS = 5.0`, `connect = 2.0s`). If Tier 1A (`openai/gpt-oss-120b`) fails or times out, the client cascades to Tier 1B (`openai/gpt-oss-20b`) and then returns `None` for deterministic algorithmic fallback without stalling the main trading loop.
- **Priority**: HIGH

### TR-002: Binance Futures Algo Order API Migration (Anti-4120)
- **Rule**: Binance Futures conditional orders (such as `STOP_MARKET` and `TAKE_PROFIT_MARKET`) are deprecated on `/fapi/v1/order` and MUST be submitted to the dedicated Algo Order endpoints: `POST /fapi/v1/algoOrder` with `algoType="CONDITIONAL"`, `triggerPrice`, and `workingType="MARK_PRICE"`. To cancel a single conditional order during ratchets, use `DELETE /fapi/v1/algoOrder` (`cancel_algo_order`); to purge all conditional orders on exit, use `DELETE /fapi/v1/algoOpenOrders` (`cancel_all_algo_orders`).
- **Priority**: CRITICAL

### BR-009: Orphaned Position Auto-Reconciliation & Active Tick Protection
- **Rule**: The trading bot must never get trapped in an unmonitored position deadlock ("posisi nyangkut"):
  1. `_check_active_positions` must continuously monitor mark price against Stop-Loss and Take-Profit regardless of exchange order status, actively sending market exit orders upon breach.
  2. If an open position exists on Binance without a corresponding active record in SQLite, the system must auto-adopt it into tracking, calculate safe protective brackets, and place algo orders.
  3. `get_open_positions` must return `None` (not `[]`) on network exceptions to prevent false "position closed" triggers.
- **Priority**: CRITICAL

### BR-010: Multi-Event Discord Notification & Telemetry Protocol
- **Rule**: The Discord notification service must provide full operational visibility:
  1. Startup Ping: Immediate confirmation embed on bot initialization verifying webhook connectivity.
  2. Swarm Deliberations: Broadcast council approval and trade rationale.
  3. Trade Executions & Settlements: Immediate rich embeds with exact Entry, Exit, PnL, ROI %, and Reason.
  4. Error Alerts: Immediate high-priority notification if order placement fails or Binance rejects execution.
  5. Hourly Heartbeat: Compact digest summarizing portfolio equity, daily drawdown, active session, and market regime.
  6. Webhook Hot-Reload: Dynamic testing (`POST /api/v1/settings/discord/test`) and live URL updates without restart.
- **Priority**: HIGH

### TR-003: Standard JSON Error Envelope
- **Rule**: All 4xx and 5xx API responses from FastAPI must adhere to the standardized error schema defined in `contracts/openapi.yaml`: `{"error": {"code": "...", "message": "...", "details": [...]}}`.
- **Priority**: HIGH

### TR-004: In-Memory EventBus Isolation
- **Rule**: The EventBus must process listeners concurrently using `asyncio.create_task` so that a slow agent or listener cannot block critical ticker streams or order execution tasks.
- **Priority**: HIGH

### TR-005: Binance Futures Server Time Drift Synchronization
- **Rule**: To prevent Binance API error -1021 (`Timestamp for this request is outside of the recvWindow`), the client must synchronize clock offset against `GET /fapi/v1/time` on startup, apply `timestamp = local_time + offset`, set `recvWindow = 60000`, and auto-resync if -1021 is ever returned.
- **Priority**: CRITICAL

### TR-006: Candle-Close Gate and SMC Feature Confluence Extraction
- **Rule**: `DataFetcher` must extract `candle_open_time` and `candle_close_time` alongside quantitative SMC indicators (`fvg_detected`, `order_block_detected`). `TradingBot` must verify that the candle has closed before invoking the Swarm Coordinator pipeline.
- **Priority**: HIGH

### TR-007: Null-Safe LLM JSON Response Parsing
- **Rule**: `LLMClient._parse_json()` and LLM-consuming agents (`QuantStrategyAgent`, `ReflectionAuditAgent`) must handle `NoneType` / `null` fields, markdown fences, and truncated payloads defensively. Numeric conversions must not call `float(None)` and must fall back to calculated defaults. (`MacroSentimentAgent`, `RiskVetoAgent`, and `ExecutionSniperAgent` are deterministic and perform no LLM JSON parsing.)
- **Priority**: CRITICAL

### TR-008: Binance Native WebSocket Streaming & REST Circuit Breaker (Anti-418)
- **Rule**: Market kline updates must be consumed via native Binance Futures WebSockets (`wss://stream.binancefuture.com/ws/{symbol}@kline_{interval}` or `wss://fstream.binance.com/ws/...`) instead of polling HTTP REST endpoints (`/fapi/v1/klines`). High-frequency REST polling (e.g. every 3s) is strictly forbidden. A rolling in-memory buffer of up to 100 candles must calculate indicators (EMA, RSI, ATR) locally. In addition, `BinanceFuturesClient` must implement a Circuit Breaker that detects HTTP 418/429 (-1003) rate limit bans, extracts the ban timestamp, and suspends outbound REST calls until the ban expires to avoid resetting/extending the ban duration.
### TR-009: Equity Mark-to-Market Accounting vs Free Margin Isolation
- **Rule**: Portfolio equity tracking in `RiskService` must strictly use `totalMarginBalance` (Mark-to-Market total account equity) rather than `availableBalance`. `availableBalance` is uncommitted free margin and decreases whenever positions are opened. Using `availableBalance` for portfolio equity creates phantom drawdowns and causes metric resets upon trade settlement. `availableBalance` must only be used for pre-flight order placement margin sufficiency checks.
- **Priority**: CRITICAL

---

### BR-011: Daily PnL Baseline & UTC Midnight Rollover Protocol
- **Rule**: `daily_pnl` must be measured relative to the day's opening baseline equity (`day_start_equity`), calculated as `current_equity - day_start_equity`. `day_start_equity` is persisted in SQLite `pnl_snapshots` and restored upon bot reboot. At 00:00 UTC, the baseline automatically rolls over to current equity. Closing a position must never reset `daily_pnl` or `daily_drawdown_pct` to zero.
- **Priority**: CRITICAL

#### BR-012: Closed Trade Post-Mortem Retrospective Loop (`ReflectionAuditAgent`)
- **Rule**: Every `trade_closed` event dispatched by `TradingBot` or `ExecutionService` must asynchronously trigger `ReflectionAuditAgent.reflect_on_trade()`. The agent must evaluate the trade outcome (WIN/LOSS/BREAKEVEN), analyze holding duration, entry quality, and write retrospective lessons to SQLite `agent_reflections`.
- **Priority**: HIGH

### TR-010: Orphaned Bracket Order Elimination & User Trade Reconciliation
- **Rule**: Whenever an open position closes—regardless of whether triggered by internal mark-price threshold, manual intervention, or external exchange algo execution—`cancel_all_open_orders` and `cancel_all_algo_orders` MUST unconditionally execute for that symbol to purge orphaned bracket orders. Furthermore, exact fill price and commission must be reconciled against `/fapi/v1/userTrades`.
- **Priority**: CRITICAL

### TR-011: Dual-Mode Ingestion for Position Settlement Endpoints
- **Rule**: Endpoints that perform state mutations on trading positions (such as `POST /api/v1/positions/close`) must support both URL query parameters (`?symbol=...`) and JSON request bodies (`{"symbol": "..."}`). Default fallback to config symbol is only permitted when neither is provided.
- **Priority**: HIGH

### TR-012: Boundary-Safe Quantitative Feature Calculation
- **Rule**: Technical indicator calculations must safeguard against edge cases:
  1. Flat/zero-movement price series must return neutral RSI (`50.0`), not overbought (`100.0`).
  2. Multi-candle pattern detectors (FVG, Order Blocks) must clamp slice start indices to at least `2` to prevent Python negative index wrap-around.
  3. Market screening EMA must query sufficient historical kline depth (minimum 200 bars) for mathematical validity.
  4. Real funding rates must be fetched dynamically from `/fapi/v1/premiumIndex` rather than static mock constants.
- **Priority**: HIGH

#### TR-013: Multi-Tier Groq Cloud LPU Protocol & Deterministic Fallback
- **Rule**: The cognitive AI layer (`LLMClient` in `src/backend/agents/llm_client.py`) executes solely via Groq Cloud LPU with deterministic fallback (local Ollama decommissioned in Iteration 61):
  1. **Tier 1A (Groq Cloud LPU Primary)**: When `GROQ_API_KEY` is present, requests execute via Groq's API (`https://api.groq.com/openai/v1/chat/completions`) using `GROQ_MODEL` (`openai/gpt-oss-120b`) with JSON output enforcement (`{"type": "json_object"}`) and self-healing retry on `json_validate_failed`.
  2. **Tier 1B (Groq Cloud LPU Fast Fallback)**: If Tier 1A encounters HTTP 404 (deprecated/enterprise-gated), HTTP 429 (rate-limited), or timeout, `generate_json()` immediately retries once with `GROQ_FAST_MODEL` (`openai/gpt-oss-20b`).
  3. **Auto-Negotiation Gate**: On `check_health()`, the client queries Groq `/models`. If the configured `GROQ_MODEL` is unavailable, it dynamically auto-negotiates to an active alternative (`groq_fast_model`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, or `qwen/qwen3.6-27b`) without crashing.
  4. **Tier 2 (Deterministic Algorithmic Fallback)**: If `GROQ_API_KEY` is unset or both Groq tiers return `None`, `QuantStrategyAgent` and `ReflectionAuditAgent` seamlessly execute deterministic rule-based heuristics without raising exceptions.
#### TR-014: Discord System Offline & API Rate Limit Sentinel Protocol
- **Rule**: Real-time Discord alerting must account for operational downtime and upstream rate limits:
  1. **System Offline Embed (`send_system_down_alert`)**: Whenever `bot.stop()` is triggered (via SIGINT, SIGTERM, FastAPI lifespan shutdown, or user action), the bot must dispatch a crimson (`0xEF4444`) embed detailing the shutdown reason, session uptime duration, final total equity, open positions count, and an explicit warning if positions remain active on exchange.
  2. **Exchange & LLM Rate Limit Embed (`send_api_rate_limit_alert`)**: When upstream APIs signal rate limits (Binance HTTP 418/429 / code `-1003`, or Groq Cloud HTTP 429), an amber (`0xF59E0B`) embed is immediately dispatched detailing the provider, status code, cooldown duration/timestamp, trigger reason, and active fallback tier.
  3. **Webhook Flooding Protection**: To prevent rate limit alerts from spamming Discord channels during request retries, outbound rate limit alerts are throttled with a minimum interval of 60 seconds per provider.
- **Priority**: HIGH

#### BR-014: Capital-Gated Watchlist Allocation Protocol (BTC $300 Threshold)
- **Rule**: To preserve the non-negotiable 1% risk per trade rule (BR-004) without risking lot-size rejections or excessive capital exposure on small balances:
  1. **Capital Eligibility Gate**: `MarketScreener` must check Mark-to-Market account equity (`totalMarginBalance`). If `current_equity < 300.0` USD, `BTCUSDT` must be marked as `capital_eligible = False` with a descriptive reason.
  2. **Sub-$300 Focus**: For accounts below $300, the screener exclusively directs trading focus to high-granularity liquid pairs (`SOLUSDT`, `ETHUSDT`, `BNBUSDT`) whose small contract step sizes allow precise 1% risk allocation.
  3. **Auto-Unlocking**: Once equity reaches or exceeds $300 USD, `BTCUSDT` is automatically unlocked and competes on an equal footing based on technical confluence score.
- **Priority**: CRITICAL

#### TR-015: Dynamic Auto-Pair Switching Protocol (Zero-Token Groq Impact)
- **Rule**:
  1. **Zero LLM Token Screening**: Market screening across Top-K pairs (`TOP_K_SCREEN_LIMIT = 12` in `WATCHLIST_MODE = "ALL"`, or `DEFAULT_WATCHLIST` static fallback) must execute strictly through deterministic mathematical algorithms (`EMA 200`, `RSI 14`, `ATR 14`, `RVOL`, SMC OB/FVG) without calling any LLM API.
  2. **Single-Winner Council Invocations**: The Hybrid 5-Agent Council is invoked ONLY for the single capital-eligible symbol with the highest actionable confluence (`TR-036.3` / `BR-024`). If no symbol clears the hurdle, the Council is bypassed entirely, reducing Groq token consumption to zero.
  3. **Real-Time Stream Handoff**: When `AUTO_PAIR_SELECTION=true` and no active positions exist, selecting a new candidate dynamically triggers `data_fetcher.switch_symbol(new_symbol)`, seamlessly re-subscribing the WebSocket kline stream and synchronizing exchange leverage without restarting the server.
- **Priority**: HIGH

#### BR-015: Dynamic Breakeven & ATR Trailing Stop Ratchet Protocol (Aligned Iteration 61+)
- **Rule**: To maximize realized gains and eliminate floating profit decay during protracted consolidation on `$10–$150` micro-to-small accounts:
  1. **Peak High-Water Mark Tracking**: The bot must track the most favorable price reached during the lifetime of an open trade (`highest_price` for LONG, `lowest_price` for SHORT) and compute current unrealized R-multiple ($R = \frac{|price - entry|}{initial\_sl\_dist}$) anchored to immutable `initial_sl_dist` (`TR-036.5`).
  2. **Stage 1 (`+0.85R` Breakeven Ratchet)**: Once unrealized profit reaches $\ge 0.85R$ (`BREAKEVEN_R_MULT = 0.85`), the Stop Loss must immediately be ratcheted to Breakeven (`entry_price` $\pm$ fee buffer of `max(entry_price * 0.0008, safe_atr * 0.08)`).
  3. **Stage 2 (`+1.5R` Dynamic ATR Trailing Stop)**: Once peak unrealized profit reaches $\ge 1.5R$ (`TRAILING_STOP_R_MULT = 1.5`), a dynamic trailing stop is engaged using `TRAILING_STOP_ATR_MULT = 1.2`:
     - LONG: `peak_price - (TRAILING_STOP_ATR_MULT * ATR)`
     - SHORT: `peak_price + (TRAILING_STOP_ATR_MULT * ATR)`
  4. **Monotonic Ratchet**: The trailing stop can only move in the direction of profit (never backwards).
  5. **Dynamic Execution**: When mark price crosses the trailing stop level, the position is immediately flattened via reduce-only market order (governed by `TR-032.4` atomic exit rules).
- **Priority**: CRITICAL

#### TR-016: Chronological UserTrades Time-Window Matching & Multi-Fill Aggregation
- **Rule**:
  1. **Time-Window Enforced Query**: Calls to `/fapi/v1/userTrades` must strictly specify `startTime = int(trade_entry_timestamp_ms)`. Under no circumstances may `/fapi/v1/userTrades` be queried without `startTime` or `fromId`, as Binance defaults to returning the oldest trades from account creation.
  2. **Fill Direction Matching**: When reconciling a closing trade, only fills whose side matches the exit direction (e.g. `BUY` for SHORT exit, `SELL` for LONG exit) and whose timestamp $\ge$ `trade_entry_time` are evaluated.
  3. **Multi-Fill Aggregation**: If an order fills across multiple partial fills, the reconciler must sum all matching `realizedPnl` entries and calculate volume-weighted average exit price.
  4. **Mark-to-Market Fallback**: If no matching user trades are found within the time window (e.g. testnet delay or paper execution), the engine defaults strictly to deterministic mark-to-market math: `(exit_price - entry_price) * qty` for LONG, `(entry_price - exit_price) * qty` for SHORT.
- **Priority**: CRITICAL

#### TR-017: Discord Embed Safety Truncation & Inter-Message Pacing
- **Rule**: All outgoing Discord webhook and interactive bot transmissions must strictly adhere to character boundaries and pacing safeguards:
  1. **Embed Description Limits**: Embed descriptions must be sanitized and truncated to a maximum of 2048 characters.
  2. **Field & Title Truncation**: Embed field values must be truncated to a maximum of 1024 characters, and titles to 256 characters.
  3. **Inter-Message Pacing**: Outbound webhook dispatches must enforce a minimum 1.0-second inter-message spacing to prevent Discord HTTP 400 (Bad Request / embed length exceeded) and HTTP 429 (Rate Limit) errors.
- **Priority**: HIGH

#### BR-016: Dynamic Capital-Proportional Risk Sizing & Adaptive Safe Leverage Protocol
- **Rule**:
  1. **Dynamic Capital-Proportional Risk (`1.5%` / `0.015` Standard & Micro Accounts)**:
     - **Akun Mikro ($\le \$150$, misal $100 modal saat live)**: Rasio risiko adalah `0.015` (1.5% ekuitas). Pada modal $100, risiko kerugian pada Stop Loss dibatasi tepat di **$1.50**, dengan target profit (1:2 RR) sebesar **+$3.00** (3.0% modal) dan margin terpakai ~$18 (18%).
     - **Akun Standar / Testnet ($> \$150$, misal ~$3,660 modal)**: Rasio risiko proporsional `0.015` (1.5% ekuitas, ~$54.45 risk), menghasilkan target profit proporsional **+$108.90** (3.0% akun) dan trailing stop capture **+$45 - $65**.
  2. **Safe Minimum Contract Step Promotion**: Jika kalkulasi lot pada akun mikro menghasilkan angka di bawah `min_contract_step` Binance (misal 0.1 SOL atau 0.01 BNB), sistem mengevaluasi apakah risiko eksekusi pada `min_contract_step` masih berada dalam toleransi $\le 2.5\%$ ekuitas. Jika ya, lot secara aman dipromosikan ke `min_contract_step` alih-alih mem-VETO trade.
  3. **Adaptive Safe Leverage Formula ($2x - 5x$)**: Leverage dihitung adaptif dari persentase jarak Stop Loss (dan dikunci ke `max_leverage = 5x` untuk tier mikro $\le \$25$ di `RiskVetoAgent`):
     $$\text{raw\_leverage} = \text{round}\left(\frac{\text{leverage\_safety\_buffer}}{\text{sl\_distance\_pct}}\right)$$
     $$\text{active\_leverage} = \max(\text{min\_leverage}, \min(\text{max\_leverage}, \text{raw\_leverage}))$$
     Dimana `leverage_safety_buffer = 0.075` (7.5%), `min_leverage = 2`, dan `max_leverage = 5` (selaras dengan `BR-022`).
  4. **Anti-Liquidation Distance Guarantee**: Menjamin jarak estimasi likuidasi ($\approx \frac{100\%}{\text{active\_leverage}}$) selalu jauh melampaui batas Stop Loss maksimal `3.0%` (`MAX_SL_PCT = 0.030`).
  5. **Dynamic Exchange Sync Before Entry**: `ExecutionService` menyinkronkan leverage exchange ke Binance Futures secara otomatis (`await client.set_leverage(symbol, active_leverage)`) sebelum order entri ditempatkan, dan mencatatnya ke SQLite `trades.leverage`.
- **Priority**: CRITICAL

---

### BR-017: Mandatory Post-Trade Cooldown Protocol (Anti-Revenge & Anti-Overtrading)
- **Rule**: Upon the closure of any futures position (whether Take-Profit, Stop-Loss, or Manual Close), the trading bot must strictly enforce a minimum 30-minute quiet period (`POST_TRADE_COOLDOWN_SECONDS=1800.0`, equivalent to 2 completed 15m candles) before convening the AI Swarm Council to evaluate any new trade setup. Immediate re-entry within the same candle or volatility expansion is strictly prohibited.
- **Trigger**: `trade_closed` event emitted by EventBus or detected during startup/tick reconciliation.
- **Action**: In `bot.py`, `last_trade_closed_time` is updated and persisted. Market evaluation gate immediately aborts new candidate evaluations until `time.time() - last_trade_closed_time >= POST_TRADE_COOLDOWN_SECONDS`.
- **Priority**: CRITICAL

### BR-018: Consecutive Loss Circuit Breaker & Anti-Exhaustion Entry Guards
- **Rule**:
  1. **Consecutive Loss Breaker**: If the bot experiences `>= 2` consecutive losing trades within the last 2 hours (`CONSECUTIVE_LOSS_LIMIT=2`), `RiskVetoAgent` issues an unconditional HARD VETO for the remaining duration of the 2-hour window (`CONSECUTIVE_LOSS_PAUSE_SECONDS=7200.0`), preventing capital erosion in hostile/whipsaw markets.
  2. **Anti-Exhaustion Momentum Guards**: `QuantStrategyAgent` must reject LONG setups if RSI 15m >= 68.0 (overbought) or if price is stretched >6.0% above EMA200 without a pullback. Similarly, SHORT setups must be rejected if RSI 15m <= 32.0 (oversold) or price is stretched >6.0% below EMA200.
  3. **Breathing Stop Loss**: Stop loss minimum distance is set to 2.0x ATR (or min 0.6% price distance) to prevent premature liquidation by market wicks, with Take-Profit clamped to at least 2.0x SL distance (1:2 RR).
- **Trigger**: Pre-trade evaluation in `QuantStrategyAgent` and `RiskVetoAgent`.
- **Action**: Issue early NEUTRAL / HARD VETO if circuit breaker is active or momentum is exhausted.
- **Priority**: CRITICAL

### BR-019: Stagnation Exit, Holding Runway & Active Adverse Loss Mitigation Protocol (Aligned Iteration 61+)
- **Rule**: To prevent premature profit choking, eliminate prolonged bleeding into full stop-loss, and maintain positive mathematical expectancy:
  1. **Dynamic Asset-Specific Soft Stagnation Runway (`MAX_HOLDING_HOURS = 6.0h`, `MAX_HOLDING_HOURS_ETH = 3.0h`, `STAGNATION_MIN_PROFIT_R = 0.75`)**:
     - **For Standard Watchlist Assets (`MAX_HOLDING_HOURS = 6.0h` / 24 candles on 15m)**: Trades open for $\ge 6.0$ hours with floating profit $\ge 0.75R$ trigger `"STAGNATION PROFIT EXIT ⏱️"`. Trades below $0.75R$ are granted runway up to `MAX_ABSOLUTE_HOLDING_HOURS` (`16.0h`) unless invalidated by the adverse exit gate.
     - **For ETHUSDT (`MAX_HOLDING_HOURS_ETH = 3.0h` / 12 candles on 15m)**: ETH soft holding runway is `3.0` hours with minimum profit threshold $\ge 0.75R$.
  2. **Active Adverse Invalidation Exit (`ADVERSE_STAGNATION_HOURS = 4.0h`, `ADVERSE_STAGNATION_MAX_LOSS_R = -0.40`)**:
     - If an active trade lingers in negative territory for $\ge 4.0$ hours and current unrealized drawdown reaches or breaches $-0.40R$ ($\text{r\_mult} \le -0.40$), the bot proactively exits at market price with reason `"ADVERSE STAGNATION EXIT 🛡️"`.
  3. **Hard Absolute Timeout Gate (`MAX_ABSOLUTE_HOLDING_HOURS = 16.0h`)**: If any active trade lingers for $\ge 16.0$ hours without reaching Stop Loss, Take Profit, Breakeven, or Adverse Exit targets, the bot unconditionally closes the trade at market price with reason `"MAX HOLDING TIMEOUT ⏱️"`.
- **Trigger**: Continuous tick and candle monitoring in `TradingBot._check_active_positions()`.
- **Action**: Cancel open exchange orders, execute reduce-only market exit, record SQLite trade closure, and notify Discord settlement channel.
- **Priority**: CRITICAL

### DR-004: Binance Futures Real Commission Extraction & Cash Reconciliation Protocol
- **Rule**: To guarantee 100% forensic accounting accuracy, prevent phantom performance overestimation, and eliminate variance between SQLite ledger and Binance margin balance:
  1. **Multi-Fill Commission Aggregation**: Whenever an active position is closed or settled, the reconciler must fetch all fills from `/fapi/v1/userTrades` with `startTime >= entry_time_ms - 5000`.
  2. **Fee Ingestion**: The system must extract the `commission` field from all matched closing fills (and entry fills where available) and sum them: $\text{tot\_commission} = \sum \text{float}(t[\text{"commission"}])$.
  3. **Ledger Persistence**: The calculated total commission must be passed directly into `db_service.record_trade_exit(trade_id, ..., commission=round(tot_commission, 4))` and persisted into the `trades.commission` column.
  4. **True Net Expectancy**: All analytical agents and reporting dashboards must calculate Net PnL as $\text{Net PnL} = \text{Gross Realized PnL} - \text{Commission}$.
- **Trigger**: Trade exit reconciliation in `bot.py` (`_check_active_positions`) and `ExecutionService.settle_and_record_exit()`.
- **Action**: Aggregate fee payloads and update SQLite `trades` table.
- **Priority**: CRITICAL

### TR-018: Telemetry Session Disambiguation Protocol
- **Rule**: In all external monitoring channels (Discord Webhooks, Telegram, Terminal logs), session labels must strictly distinguish between **Bot Operational State** and **Global Macro Market Hours**:
  1. The hourly portfolio digest embed in `discord_notifier.py` must display the field name **`Market Session (Sesi Pasar)`** instead of the ambiguous `Active Session`.
  2. The value must clearly represent the macroeconomic liquidity window (e.g. `LONDON / NY OVERLAP`, `ASIAN SESSION (ACTIVE)`, `NEW YORK AFTERNOON`) to prevent operator misinterpretation regarding open trading positions.
- **Trigger**: Hourly heartbeat alert generation in `DiscordNotifier`.
- **Action**: Render clear, unambiguous embed field title and value.
- **Priority**: MEDIUM

### TR-017B: Multi-Pair Order Purge & Hermetic Test Suite Protocol
- **Rule**:
  1. **Multi-Pair & Startup Order Purge**: Whenever an active trade is reconciled or auto-closed externally (either during startup ghost trade reconciliation or multi-pair background scanning), the engine must immediately call `cancel_all_open_orders(sym)` and `cancel_all_algo_orders(sym)` on Binance to guarantee zero stale orphan conditional orders remain active on the exchange.
  2. **Startup Trading Focus Alignment**: When the trading engine initializes, if an open trade is detected in SQLite and verified on Binance, the bot must immediately align its active trading focus (`config.SYMBOL`) and WebSocket kline stream (`data_fetcher.switch_symbol`) to that open position rather than defaulting to the static configuration pair.
  3. **Hermetic Test Suite Isolation**: Under no circumstances may test suites (pytest) execute destructive operations against live exchange accounts or mutate production SQLite databases (`etrade.db` or legacy `tradeengine.db`/`tradelocal.db`). All integration tests invoking `/api/v1/panic`, `/api/v1/positions/close`, `/api/v1/screening/run`, and `/api/v1/settings/discord` must be hermetically mocked, and `DBService` must enforce path-isolated multiton instances across tests.
### BR-020: Macro-Regime Directional Alignment Gate (Anti-Countertrend)
- **Rule**: When market macro regime is classified as `BULLISH` and price action is trading comfortably above EMA200 (15m/1h timeframe), the Swarm Council is strictly prohibited from opening SHORT positions, unless extreme exhaustion criteria are met (RSI >= 75.0 and confluence score <= -70). In secular bullish environments, shorting into support yields sub-1.0 profit factors and adverse risk-reward due to aggressive dip buying.
- **Trigger**: Setup evaluation in `QuantStrategyAgent` and pre-validation in `AgenticSwarmCoordinator`.
- **Action**: Issue automatic `NEUTRAL` or `VETO` if proposed direction conflicts with macro regime.
- **Priority**: HIGH

### BR-021: Asian Session Low-Liquidity Risk Throttling & Liquidity Defense
- **Rule**: During the Asian / Pre-London low-liquidity window (00:00 - 06:00 UTC / 07:00 - 13:00 WIB), the trading engine must apply defensive risk throttling:
  1. Risk per trade is scaled down by 50% (`RISK_PER_TRADE_PCT = 0.0075` / 0.75%).
  2. Multi-Pair screener confluence threshold is elevated from $\ge 40$ to $\ge 60$ with mandatory volume confirmation ($RVOL \ge 1.3$).
  3. Stop-loss minimum buffer is widened to $2.5\times\text{ATR}$ to prevent false stop-outs from liquidity wicks.
- **Trigger**: Time-based session gate during candle evaluation.
- **Priority**: HIGH

### BR-022: Strict 5x Leverage Ceiling & Anti-Noise Minimum Stop Loss Distance (1.5%)
- **Rule**:
  1. **Strict 5x Maximum Leverage Ceiling**: Under no circumstances may any trade setup exceed **5x leverage** (`MAX_LEVERAGE = 5`). Leverage 8x and 10x are strictly decommissioned across all execution pipelines. Historical forensic analysis proven that 8x leverage generated -$126.53 in net losses with an asymmetric 0.35x payoff ratio ($22.31 avg win vs $64.48 avg loss), while 5x leverage generated +$208.69 net profit with a 1.65x payoff ratio.
  2. **Anti-Noise Minimum Stop Loss Floor (1.5%)**: Stop Loss distance percentage must be at least **1.5%** (`MIN_SL_PCT = 0.015`) from entry price (`abs(Entry - SL) / Entry >= 0.015`). Any proposed setup with $SL_{pct} < 1.5\%$ must be automatically widened to 1.5% by `QuantStrategyAgent` (with Take Profit clamped to $\ge 2.0\times$ distance), or unconditionally vetoed by `RiskVetoAgent`. This guarantees stop levels sit safely outside 15m crypto wick volatility and prevents position sizing formulas from artificially bloating contract quantities.
- **Trigger**: Setup formulation in `QuantStrategyAgent` and quantitative veto validation in `RiskVetoAgent`.
- **Action**: Cap leverage to $\le 5$ and reject or widen any setup with SL distance $< 1.5\%$.
- **Priority**: CRITICAL

### BR-023: Absolute Dollar Risk Ceiling ($35.00) & Asymmetric Payoff Calibration
- **Rule**:
  1. **Hard Dollar Risk Cap**: Risk per trade must never exceed **$35.00** (`MAX_RISK_PER_TRADE_USDT = 35.0`). The sizing formula must calculate `risk_amount_usdt = min(total_equity * effective_risk_pct, self.max_risk_usdt)`. This prevents high-capital testnet or live equity spikes from allowing an individual loss to exceed $35, eliminating the vulnerability where a single stopped-out trade (-$79.97 on Trade 36) erases multiple profitable trades.
  2. **Asymmetric Payoff Trailing Calibration**: Stage 2 ATR Trailing Stop engages once peak unrealized profit reaches $\ge 1.5R$ (`TRAILING_STOP_R_MULT = 1.5`, trailing `1.2x ATR` per `TR-033` / `settings.py`), giving winning positions room to mature while locking gains above the `0.85R` Breakeven ratchet.
- **Trigger**: Risk sizing in `RiskVetoAgent` and trailing stop evaluation in `TradingBot._check_active_positions()`.
- **Action**: Cap risk amount at $35.00 and engage trailing ratchet at $1.5R$.
- **Priority**: CRITICAL

### TR-019: Multi-Source Active Position Reconciliation & Zero-Trust Dashboard Failover
- **Rule**:
  1. **Non-Destructive Active Position Merging**: In `api_routes.get_positions()`, the system must never silently discard active positions if the exchange endpoint queries return an empty list `[]`, a rate-limit ban, or a transient network exception. If Binance Futures reports active positions, they must be merged with SQLite trade metadata (`stop_loss`, `take_profit`, `leverage`). If any open trade exists in SQLite that is not yet reported by Binance (or during exchange rate-limit cooldown), the position must be synthesized from SQLite records using the live mark price from `data_fetcher.latest_price` (WebSocket tick) or `get_ticker_price()`.
  2. **Rate Limit 429 Adaptive Cooldown**: In `binance_client._request()`, HTTP 429 must parse the `Retry-After` header and apply an adaptive short cooldown (default: 60s) rather than a rigid 30-minute lockout (which is reserved exclusively for HTTP 418 IP bans).
  3. **Frontend Immediate Elevation & Visibility**: When active positions exist (`positions.length > 0`), the client dashboard (`TerminalWorkspace`) must automatically elevate and switch to the "Active Positions" tab on discovery, and display a persistent high-contrast Active Position Callout Ribbon across other tabs (Market Radar, Trade Ledger, Simulator) to guarantee zero blind-spots for the operator.
- **Trigger**: Client requests to `/api/v1/positions` and UI workspace hydration.
- **Action**: Seamless multi-source position resolution and automated tab elevation.
- **Priority**: CRITICAL

### TR-020: Database Auto-Retention & Clean State Hygiene Protocol
- **Rule**:
  1. **Snapshot Auto-Pruning**: To prevent unbounded SQLite disk growth, the database service must maintain an automated retention policy for `pnl_snapshots`. Records older than 14 days must be pruned automatically during startup and periodic background maintenance.
  2. **Scratch & Dead File Hygiene**: Development scratch scripts, obsolete `.bak` database snapshots, and unused legacy components must be strictly removed from production branches to maintain an immaculate, zero-slop repository.
- **Trigger**: Engine startup and hourly maintenance digest in `TradingBot`.
- **Action**: Call `db_service.prune_old_pnl_snapshots(retention_days=14)`.
- **Priority**: HIGH

### TR-021: Zero-Slop Production Metric Integrity & WebSocket Sync Protocol
- **Rule**:
  1. **Ground-Truth UI Metrics**: The frontend dashboard must never display hardcoded dummy numbers or synthetic placeholder states (e.g. static `"MARGIN 28.4%"` or mock prices in `defaultScreeningItems`). All metrics must be computed strictly from real telemetry data (`total_equity`, `available_balance`, live klines).
  2. **Event-Driven WebSocket Synchronization**: When WebSocket streaming is active, frontend polling frequency must be gracefully relaxed (15s cooldown) to eliminate redundant REST traffic, and real-time tick events (`kline_update`) must be processed reactively.
- **Trigger**: Dashboard state updates and WebSocket message ingestion.
- **Action**: Dynamically compute margin utilization and ingest live klines.
### TR-022: Dynamic REST Quota Caching, Circuit Breaker Early Recovery & Startup DNS Shielding Protocol
- **Rule**:
  1. **In-Memory TTL Caching on Position Queries**: In `BinanceFuturesClient.get_open_positions()`, outbound calls to `/fapi/v2/positionRisk` must be governed by an in-memory TTL cache (30.0 seconds, aligned with `TR-032.1`). Rapid successive GET queries from frontend dashboards, concurrent tabs, or automated scanners within the TTL window must return cached positions immediately with 0 additional REST weight consumption. The cache must be invalidated immediately upon order execution or position closure (`ExecutionService.execute_order`, `close_position_market`).
  2. **Active Circuit Breaker Health Probing & Early Recovery**: When in a rate-limit cooldown (`is_banned() == True`), the client must not remain permanently locked down until a distant timestamp if the exchange has already cleared the IP restriction. After a minimum safety cooldown (60 seconds), the client may perform a lightweight periodic health probe (`/fapi/v1/time`). If the probe succeeds with HTTP 200, `banned_until` must be automatically cleared (`self.banned_until = 0.0`), immediately restoring outbound REST capabilities. Furthermore, an administrative endpoint `POST /api/v1/bot/reset-circuit-breaker` must allow manual/dashboard probe & reset.
  3. **Failover Warning Log Throttling**: In `get_open_positions()`, warnings regarding rate-limit ban failover must be throttled to log at most once every 60 seconds, preventing terminal log flood from continuous frontend polling.
  4. **Startup DNS & Network Shielding**: When launching with transient network drops or unresolvable DNS (`getaddrinfo failed`), WebSocket reconnection backoff and cloud LLM health checks must handle network exceptions cleanly without raw stack traces or disruptive log thrashing.
  5. **Market Screener Startup Decoupling**: Initial screener calls on boot must check if another scan is in flight or if the client is in a rate-limit cooldown before firing REST kline queries, preventing startup request spikes.
- **Trigger**: Engine startup, positions queries, and rate-limit circuit breaker events.
- **Action**: Enforce 30s TTL caching on `positionRisk`, throttle failover log output, probe exchange health, and provide reset endpoint.
- **Priority**: HIGH

### TR-023: Isolated Margin Enforcement Protocol (Anti-Cross Margin Contagion)
- **Rule**:
  1. **Mandatory Isolated Margin Synchronization**: All traded pairs on Binance Futures USD-M must explicitly be configured to `marginType="ISOLATED"` via `POST /fapi/v1/marginType`. Under no circumstances may real production trades be entered under Cross Margin mode, which risks total wallet balance depletion in anomalous extreme market events.
  2. **Idempotent Error Handling**: When `POST /fapi/v1/marginType` returns exchange error code `-4046` ("No need to change margin type"), the client must treat this as a confirmed success state without throwing an exception or warning.
  3. **Multi-Point Verification**: Isolated margin synchronization must execute during bot engine startup, upon dynamic symbol handoff (`DataFetcher.switch_symbol`), and directly inside `ExecutionService.execute_approved_trade()` alongside leverage synchronization prior to entry order dispatch.
- **Trigger**: Bot initialization, symbol switching, and pre-entry order execution.
- **Action**: Call `BinanceFuturesClient.set_margin_type(symbol, "ISOLATED")`.
- **Priority**: CRITICAL

### TR-024: Fail-Closed Protective Stop-Loss Order Defense (Anti-Naked Position Protocol)
- **Rule**:
  1. **Strict Protective Order Guarantee**: An open futures position must NEVER remain active on Binance without an on-exchange protective Stop Loss algo order (`STOP_MARKET`).
  2. **Automated Retry with Fast Backoff**: If the placement of the protective Algo Stop Loss order fails immediately following entry order execution, the engine must attempt exactly 1 immediate retry after 0.5s.
  3. **Emergency Fail-Closed Market Liquidation**: If the retry fails or the exchange rejects the Stop Loss, `ExecutionService` MUST immediately trigger an **EMERGENCY ABORT**:
     - Instantly flatten the newly opened position at market price via `client.close_position_market(symbol, exit_side, qty)`.
     - Cancel all open and conditional orders for that symbol (`cancel_all_open_orders`, `cancel_all_algo_orders`).
     - Emit critical `order_error` and `emergency_panic` telemetry events to Discord.
     - Abort database position tracking with explicit reason `"EMERGENCY ABORT: Protective Stop Loss rejected by exchange. Position flattened immediately to prevent naked risk."`
  4. **Bidirectional Tolerance in Liquidation (`close_position_market`)**: To eliminate Binance API error -2022 (`ReduceOnly Order is rejected`) during emergency liquidations or manual closes, `close_position_market(symbol, side, qty)` must be bidirectionally tolerant:
     - If `side` is passed as a **Position Side**: `'LONG'` maps to exit order side `'SELL'`, and `'SHORT'` maps to exit order side `'BUY'`.
     - If `side` is passed as an **Order Side**: `'SELL'` remains `'SELL'` (closing a LONG), and `'BUY'` remains `'BUY'` (closing a SHORT).
     This guarantees that regardless of whether callers supply position direction (`position['side']` or `trade.side`) or closing order intent (`exit_side`), the resulting market reduce-only order is dispatched in the exact offsetting direction without accidental direction inversion.
- **Trigger**: Failure of Stop-Loss algo order placement in `ExecutionService.execute_approved_trade()`.
- **Action**: Immediate emergency market close and complete order purge.
- **Priority**: CRITICAL

### TR-025: Exchange Step Precision Harmonization & Asian Session Auto-Pair Gate Protocol
- **Rule**:
  1. **Asset-Specific Step Size & Decimal Precision**: Binance Futures USD-M enforces distinct contract step sizes (`LOT_SIZE.stepSize`) and quantity decimal precisions that must be strictly observed in `round_quantity()`:
     - **SOLUSDT**: Contract step size is **0.1** (1 decimal place). Quantity rounding must strictly use `round(max(qty, 0.1), 1)`. Rounding to 2 decimal places (0.01 step) violates exchange filters and results in fatal Binance error `-1111` (`Precision is over the maximum defined for this asset`).
     - **BNBUSDT**: Contract step size is **0.01** (2 decimal places). Quantity rounding uses `round(max(qty, 0.01), 2)`.
     - **BTCUSDT**: Contract step size is **0.001** (3 decimal places). Quantity rounding uses `round(max(qty, 0.001), 3)`.
     - **ETHUSDT**: Contract step size is **0.01** (2/3 decimal places). Quantity rounding uses `round(max(qty, 0.01), 3)`.
     - Micro-altcoins (`XRP`, `DOGE`, `ADA`, `TRX`): Step size is **1.0** (1 decimal / integer).
     Sizing calculations, execution engines, and test fixtures must strictly separate SOL (0.1 step / 1 decimal) from BNB (0.01 step / 2 decimals) to eliminate `-1111` execution rejections.
  2. **Asian Session Auto-Pair Candidate Switching Gate**: When `AUTO_PAIR_SELECTION=true`, background watchlist screening must not trigger a live WebSocket symbol switch during Asian low-liquidity market hours (00:00 - 06:00 UTC / 07:00 - 13:00 WIB) unless `actionable_setup_found=True`. Candidate symbols with scores between 40 and 59 must be ignored during Asian hours, enforcing compliance with BR-021 ($\ge 60$ confluence threshold and $RVOL \ge 1.3$) and preventing disruptive WebSocket reconnection churn on non-actionable candidates.
- **Trigger**: Order sizing calculation in `ExecutionService`/`BinanceFuturesClient.round_quantity()`, and candidate symbol selection in `TradingBot.run_market_screening()`.
- **Action**: Enforce 1 decimal precision on SOL, enforce 2 decimal precision on BNB, and require `actionable_setup_found=True` before switching active pair during Asian session.
- **Priority**: CRITICAL

### TR-026: Cloud LLM Health Check TTL Caching & Graceful Timeout Protocol
- **Rule**:
  1. **In-Memory TTL Caching on Health Probes**: `LLMClient.check_health()` must enforce an in-memory TTL cache (`self._health_cache_ttl = 60.0` seconds, honoring `force=True`). Rapid successive GET queries from frontend dashboards or background polling routines must return the cached health status immediately without dispatching outbound HTTP requests to Groq Cloud.
  2. **Dedicated User-Agent & Timeout Shielding**: Outbound health check queries to `api.groq.com/openai/v1/models` must include `User-Agent: eTrade/1.0.0` (`APP_NAME/APP_VERSION`) and a total timeout of 5.0 seconds.
  3. **Explicit Exception Formatting**: When health checks encounter `asyncio.TimeoutError` or transient network timeouts, logs must explicitly state `Groq Cloud health check timed out (exceeded 5.0s)` instead of formatting an empty string error.
- **Trigger**: Invocations of `LLMClient.check_health()` via `GET /api/v1/agents/status`.
- **Action**: Enforce 60s cache, send explicit headers, and format timeout errors cleanly.
- **Priority**: HIGH

### TR-027: Exchange Server Time Synchronization Resilience & Margin Idempotency Muting Protocol
- **Rule**:
  1. **Retried Server Time Synchronization**: On startup, `BinanceFuturesClient.sync_server_time()` must perform up to 2 attempts with a 5.0-second timeout and 0.5-second backoff. If transient network latency blocks the initial sync, the client must continue gracefully knowing that error code `-1021` auto-recovery remains active.
  2. **Idempotent Margin Type Error Log Muting**: When `POST /fapi/v1/marginType` returns exchange error code `-4046` ("No need to change margin type"), `_request` must log this state as `logger.debug` instead of `logger.error`, eliminating misleading visual alarm in production logs.
  3. **Discord Upstream Error Diagnostics**: When testing Discord webhook endpoints via `POST /api/v1/settings/discord/test`, failure responses must surface the upstream status and message (e.g. invalid snowflake ID format) in the HTTP 502 response payload.
- **Trigger**: Startup synchronization, margin type verification, and Discord settings testing.
- **Action**: Retry server time sync, log -4046 as debug, and return detailed Discord upstream error messages.
- **Priority**: HIGH

### TR-028: Stop Loss Floor Precision Harmonization & Risk Officer Prompt De-biasing Protocol
- **Rule**:
  1. **Quant Minimum Stop Loss Padding**: In `QuantStrategyAgent`, when applying the mandatory 1.5% stop loss floor (`BR-022`), the minimum distance must incorporate a sub-penny safety margin (`price * (min_sl_pct * 1.005)`) before rounding to exchange tick precision (`round(sl, dec)`). This guarantees that after tick rounding, the actual percentage distance `abs(Entry - SL) / Entry` strictly satisfies $\ge 0.0150$.
  2. **Risk Agent Floating-Point Epsilon Tolerance**: In `RiskVetoAgent`, the evaluation of `BR-022` must incorporate a floating-point tolerance of $1\times 10^{-5}$ (`sl_distance_pct < (self.min_sl_pct - 1e-5)` or `round(sl_distance_pct, 4) < self.min_sl_pct`) to eliminate false-positive hard vetoes caused by sub-penny floating-point truncation (e.g. 0.01499999% rejected against 0.0150%).
  3. **Risk Agent Context Propagation & Deterministic Rule Boundaries**:
     - `AgentCouncilCoordinator` must pass `quant_reasoning` and `setup_confluence` (including `rsi` and `ema_200_aligned`) to `RiskVetoAgent.evaluate_trade()`.
     - `RiskVetoAgent` executes 100% deterministically (0 LLM calls) strictly enforcing drawdown killswitch (`BR-002`), consecutive-loss circuit breaker (`BR-018`), macro/sideways alignment (`BR-020`/`BR-024`), minimum RR (`BR-003`), SL floor/ceiling (`BR-022`/`TR-036.4`), position sizing, and margin caps (`BR-008`).
     - `ReflectionAuditAgent.sanitize_strategy_adjustments()` blocks external timeframe prompt poisoning (e.g. 4-hour EMA) before injecting retrospective lessons into `QuantStrategyAgent`.
- **Trigger**: Setup generation in `QuantStrategyAgent` and risk appraisal in `RiskVetoAgent`.
- **Action**: Add padding in QuantAgent, apply epsilon tolerance in RiskAgent, and clarify Risk Officer evaluation boundaries.
- **Priority**: CRITICAL

### BR-024: Alpha Tier Asset Priority & Sideways Short Hardening Protocol
- **Rule**:
  1. **Alpha Tier Asset Priority (SOLUSDT Dominance)**: Empirical trading forensic data proves that SOLUSDT yields a 75.0% Win Rate (+421.28 USDT net alpha), whereas BTCUSDT (36.4% WR, -91.62 USDT) and ETHUSDT (33.3% WR, -82.31 USDT) suffer massive drag from 15m choppy microstructure. To prevent low-edge pairs from cannibalizing capital and locking the bot out of high-conviction SOL setups:
     - When `MarketScreener` identifies an actionable setup on SOLUSDT ($|\text{score}| \ge 40$), `SOLUSDT` is awarded **Alpha Tier Priority** and must unconditionally be selected as `best_setup` over BTC and ETH.
     - For secondary assets (`BTCUSDT`, `ETHUSDT`, `BNBUSDT`), the actionable confluence threshold is elevated to $|\text{score}| \ge 65$ (or $\ge 75$ in Asian session), ensuring only exceptional confluence setups can ever trigger trade deliberation on secondary pairs.
  2. **Sideways Short Trap Elimination**: When macro regime is classified as `VOLATILE_SIDEWAYS`, `QuantStrategyAgent` and `RiskVetoAgent` are strictly prohibited from proposing or approving SHORT positions if price is trading at or above EMA200 unless extreme momentum exhaustion is verified (RSI 15m $\ge 70.0$). Shorting near or above EMA200 during sideways consolidation directly caused consecutive losses (#36, #37, #39) due to higher-timeframe wick liquidity sweeps.
- **Trigger**: Watchlist sorting in `MarketScreener`, candidate selection in `TradingBot`, and signal generation in `QuantStrategyAgent` / `RiskVetoAgent`.
- **Action**: Elevate SOL priority, impose 65-score hurdle on BTC/ETH, and reject sideways shorts above EMA200.
- **Priority**: CRITICAL

### TR-029: Real Market Fill Price Synchronization & Reflection Sanitizer Protocol
- **Rule**:
  1. **Real Fill Price Capture on Entry**: In `ExecutionService.execute_approved_trade()`, when an entry order executes (whether MARKET or LIMIT), the system must extract the true executed fill price from the exchange response (`avgPrice` or `cumQuote / executedQty`). `real_entry_price` must be persisted into SQLite `trades.entry_price`, eliminating price distortion, phantom slippage, and inaccurate stop-loss percentage tracking.
  2. **Reflection Agent Output Sanitizer & Guardrails**:
     - `ReflectionAuditAgent` must sanitize `strategy_adjustments` output through a strict validator before writing to database and injecting into `retrospective_context` (including during `hydrate_from_db()`).
     - Unicode dash/hyphen variants (`\u2011`, `\u2013`, `\u2014`, `\u2212`) emitted by Cloud LLMs (`openai/gpt-oss-120b`) must be normalized to standard ASCII `-` prior to pattern matching.
     - Under no circumstances may retrospective lessons propose Stop Loss tightening below 1.5% (`BR-022`), leverage above 5x, or unmeasured external timeframe gates (e.g. "4-hour EMA", "higher-timeframe trend filter").
     - Any hallucinated prompt text containing "tighten stop loss", sub-1.5% distances, or external timeframe filters must automatically be sanitized to: *"Require stronger SMC order block confirmation and wait for liquidity sweep before entry (preserving BR-022 >=1.5% SL floor)"*.
- **Trigger**: Trade entry dispatch in `ExecutionService` and post-trade reflection / DB hydration in `ReflectionAuditAgent`.
- **Action**: Persist real fill price in database and sanitize retrospective strategy recommendations.
- **Priority**: CRITICAL

### TR-030: Secondary Asset Confluence Enforcement, RSI Exhaustion Propagation & DataFetcher Price Property Protocol
- **Rule**:
  1. **Strict Secondary Asset Hurdle Enforcement (`BR-024`)**: In `MarketScreener.screen_all()`, while Alpha Tier (`SOLUSDT`) requires $|\text{score}| \ge 40.0$ (or $\ge 60.0$ in Asian session `00:00 - 06:00 UTC`), secondary assets (`BTCUSDT`, `ETHUSDT`, `BNBUSDT`) must strictly enforce $|\text{score}| \ge 65.0$ (or $\ge 75.0$ in Asian session) to qualify as `actionable_eligible`.
  2. **Bidirectional RSI Exhaustion Exception Synchronization (`BR-024`)**: `AgenticSwarmCoordinator.run_deliberation_cycle()` must include `"rsi": rsi` in `setup_confluence` passed to `RiskVetoAgent.evaluate_trade()`. `RiskVetoAgent` must permit a `SHORT` in `VOLATILE_SIDEWAYS` above EMA200 when `setup_confluence.get("rsi", 50.0) >= 70.0`, maintaining 100% parity with `QuantStrategyAgent.analyze_setup()`.
  3. **In-Memory `DataFetcher.latest_price` Property**: `DataFetcher` must expose `@property def latest_price(self) -> float` returning `float(self.klines_buffer[-1]["c"])` when candles are buffered (or `0.0` if empty), eliminating redundant fallback REST calls in `/api/v1/positions` and `/api/v1/trades`.
  4. **Isolated-Margin UI Telemetry Alignment (`TR-023`)**: `TerminalWorkspace` must display `"Isolated-Margin Safe (4% Max DD)"` in the Risk Engine status panel to reflect mandatory isolated margin execution.
- **Trigger**: Market screening in `MarketScreener`, trade deliberation in `Coordinator`/`RiskVetoAgent`, position/trade API queries, and Terminal UI rendering.
- **Action**: Enforce 65/75 secondary asset hurdle, propagate RSI to `RiskVetoAgent`, expose `DataFetcher.latest_price`, and update UI badge.
- **Priority**: HIGH

### TR-031: Zero-Fake-Balance Authenticated Fallback, Self-Healing Intraday Baseline & Global Pytest DB Isolation Protocol
- **Rule**:
  1. **Authenticated Zero-Fallback Guarantee**: In `BinanceFuturesClient` (`get_account_summary`, `get_account_equity`, `get_available_balance`, `get_wallet_balance`), when `bool(self.api_key)` is `True` (authenticated Testnet or Live mode), network exceptions, empty responses, or rate-limit bans MUST return cached `self.last_known_*` values (`0.0` if never fetched), NEVER synthetic paper constants (`1000.0` or `10000.0`). Synthetic `1000.0` paper balance is strictly restricted to unauthenticated mock/paper mode (`not self.api_key`).
  2. **Artifact-Aware Baseline Queries & Live Self-Healing**: `DBService.get_day_start_equity(reference_equity)`, `get_day_peak_equity(reference_equity)`, and `get_historical_strategy_performance()` must detect synthetic fallback constants (`1000.0`, `10000.0`) when `reference_equity > 0` (or latest non-artifact snapshot equity) diverges by `> 35%` (`abs(ref - val) / val > 0.35`), skipping synthetic rows while preserving legitimate ~$1,000 user accounts (where divergence `<= 35%`). `RiskService.update_equity_metrics()` must auto-recalibrate `day_start_equity` and `day_peak_equity` in-memory if poisoned by `1000.0`/`10000.0` artifacts and trigger one-time `DBService.sanitize_corrupted_pnl_snapshots(live_equity)` to purge artifact rows and recalculate affected `daily_pnl` rows.
  3. **Global Session-Level Pytest Database Isolation**: `tests/conftest.py` must set `os.environ["DB_PATH"]` at import time to an isolated temporary SQLite file (`pytest_isolated.db`) cleaned up on exit, `DBService._resolve_path(None)` must honor `os.getenv("DB_PATH")`, and `tests/integration/test_api_endpoints.py` must mock `record_pnl_snapshot` and preserve `risk_service` state, guaranteeing zero test writes to `data/etrade.db`, `data/tradeengine.db`, or `data/tradelocal.db`.
- **Trigger**: Binance account queries, daily equity baseline retrieval, `update_equity_metrics()`, and test suite execution.
- **Action**: Enforce cached/zero fallback for authenticated Binance clients, filter and purge >35% synthetic equity baseline artifacts, and isolate pytest DB session.
- **Priority**: CRITICAL

### TR-032: Unified Account-Wide Exchange Caching, Strict Ban Cooldown Respect, Atomic Ban-Safe Exit Settlement & Persistent Sanitized File Logging Protocol
- **Rule**:
  1. **TR-032.1 (Unified Account-Wide Position & Account Summary TTL Cache + Async Outbound Pacer)**:
     - `BinanceFuturesClient.get_open_positions(symbol=None)` MUST always populate and read from a single account-wide `/fapi/v2/positionRisk` (`params={}`) cache with a `30.0s` TTL (`_positions_cache` and `_positions_cache_time`).
     - Passing a specific `symbol` (e.g. `symbol="SOLUSDT"`) MUST query/refresh this unified account-wide cache and filter for the requested symbol in-memory, strictly eliminating per-symbol cache bypasses.
     - `BinanceFuturesClient.get_account_summary()` MUST enforce an in-memory `15.0s` TTL cache (`_account_summary_cache` and `_account_summary_cache_time`).
     - Both position and account summary caches MUST be invalidated immediately via `invalidate_positions_cache()` upon state-mutating actions: `create_order()`, `create_algo_order()`, `cancel_all_open_orders()`, and `cancel_all_algo_orders()`.
     - `BinanceFuturesClient._request()` MUST enforce a loop-safe `0.20s` minimum inter-request spacing pacer (`_last_request_time`) to prevent concurrent coroutines from triggering outbound micro-bursts against exchange rate limits.
  2. **TR-032.2 (Strict Circuit-Breaker Cooldown Respect — Zero Automatic Mid-Ban Probing)**:
     - Automatic invocations of `probe_circuit_breaker()` inside `get_open_positions()` while `is_banned()` is `True` are strictly prohibited.
     - Automatic trading, monitoring, and telemetry loops MUST remain silent and wait until `time.time() >= self.banned_until` expires naturally before dispatching any outbound REST requests to Binance.
     - `probe_circuit_breaker()` remains reserved exclusively for explicit operator-triggered recovery via `POST /api/v1/bot/reset-circuit-breaker?probe=true` and targeted unit tests.
     - If an operator-initiated manual probe receives an HTTP 418/429 response, it MUST parse the `banned until (\d+)` timestamp from the exchange error message and update `self.banned_until` accordingly.
  3. **TR-032.3 (Ban-Resilient Snapshot Throttling & Single-Call Balance Guard)**:
     - `RiskService.update_equity_metrics()` MUST throttle `record_pnl_snapshot` persistence via an explicit snapshot timestamp (`_last_snapshot_time`, minimum `update_interval_sec` = `60.0s` unless `force=True`), preventing 2.0s SQLite snapshot write floods while `client.is_banned()` is `True`.
     - `RiskService._fetch_exchange_balances()` MUST NOT fall back to `get_account_balance()` + `get_open_positions()` when `get_account_summary()` already returned a valid dictionary response, or when `client.is_banned()` is `True`. Fallback querying is preserved strictly for legacy or mock clients lacking a dictionary-returning `get_account_summary()`.
  4. **TR-032.4 (Atomic Exchange-First Software Trade Settlement)**:
     - In `TradingBot._check_active_positions()`, whenever `execute_exchange_close` is `True` and the client is authenticated (`bool(self.binance_client.api_key)` is `True`), software exits (Stagnation Profit Exit, Trailing Stop, Breakeven, Mark-Price SL/TP backup) MUST be deferred (`continue` without popping `active_trade_peaks`, cancelling protective Algo SL/TP orders, or invoking `record_trade_exit()`) if `self.binance_client.is_banned()` is `True` or if `close_position_market()` raises any exception other than `-2022` / `ReduceOnly` (which proves the position is already closed on the exchange).
     - Under no circumstances may software state record a trade exit while the underlying futures position remains open on Binance.
  5. **TR-032.5 (Idempotent Root Rotating File Telemetry & LLM Health Cache Tuning)**:
     - `setup_logger()` MUST attach an idempotent `RotatingFileHandler("data/bot.log", maxBytes=5_242_880, backupCount=3, encoding="utf-8")` wrapped in `SanitizedFormatter` directly to the Python root logger (automatically skipped under `pytest` execution), ensuring all `eTrade.*` module logs persist cleanly to disk with zero credential leakage.
     - `LLMClient._health_cache_ttl` is extended from `15.0s` to `60.0s` (honoring `force=True`) to further minimize unnecessary health probe traffic.
- **Trigger**: Position queries, circuit-breaker checks, equity snapshots, software trade exit conditions, logger initialization, and LLM health queries.
- **Action**: Enforce unified 30s cache and 0.20s pacer, ban mid-cooldown auto-probing, throttle PnL snapshots to 60s, defer software exits atomically during bans/failures, and attach rotating file telemetry to root logger.
- **Priority**: CRITICAL

### TR-033: Asymmetric Trade Life-Cycle Harmonization, Breakeven Ratchet, Stagnation Runway & Active Adverse Loss Mitigation Protocol
- **Rule**:
  1. **TR-033.1 (`0.85R` Breakeven Ratchet & Conditional Algo Order Update)**:
     - In `TradingBot._check_active_positions()`, the Breakeven threshold (`BREAKEVEN_R_MULT`) is calibrated to `0.85R` (gain $\ge 0.85 \times initial\_sl\_dist$).
     - Once mark price reaches $\ge 0.85R$, the engine ratchets `stop_loss` to `entry_price + fee_buffer` for LONG, or `entry_price - fee_buffer` for SHORT, where `fee_buffer = max(entry_price * 0.0008, safe_atr * 0.08)`.
     - `peak_info["breakeven_set"]` is marked `True`, the new stop loss is persisted to SQLite via `update_trade_stop_loss()`, and on-exchange protective Algo orders (`STOP_MARKET`) are updated immediately via `cancel_all_algo_orders()` and `create_algo_order()`.
     - Stage 2 ATR Trailing Stop (`TRAILING_STOP_R_MULT = 1.5`, `TRAILING_STOP_ATR_MULT = 1.2`) engages once peak profit reaches $\ge 1.5R$.
  2. **TR-033.2 (Asset-Specific Stagnation Runway & `0.75R` Harvest Floor)**:
     - Soft stagnation holding timeout is `6.0h` (`MAX_HOLDING_HOURS = 6.0`) for standard pairs and `3.0h` for `ETHUSDT` (`MAX_HOLDING_HOURS_ETH = 3.0`), with soft harvest profit floor `STAGNATION_MIN_PROFIT_R = 0.75`.
     - Positions floating in positive profit between `0.0R` and `< 0.75R` at soft stagnation timeout remain open up to `MAX_ABSOLUTE_HOLDING_HOURS` (`16.0h`) to mature toward Trailing Stop or `2.0R` Take Profit.
  3. **TR-033.3 (Active Adverse Invalidation Exit at >= 4.0h & <= -0.40R)**:
     - If an active trade remains underwater for $\ge 4.0$ hours (`ADVERSE_STAGNATION_HOURS = 4.0`) and its current drawdown reaches or breaches $-0.40R$ (`r_mult <= -0.40`, ~$14.00 loss on $35 risk budget), the engine MUST trigger an early invalidation exit with reason `"ADVERSE STAGNATION EXIT 🛡️"`.
     - This strictly prevents adverse positions from lingering up to 12-16 hours and bleeding into full -1.5% Stop Loss hits ($35-$56).
     - Adverse exit is strictly gated by `elapsed_hours >= 4.0h` to ensure normal entry candle volatility and healthy pullbacks before hour 4 are never cut prematurely.
  4. **TR-033.4 (Atomic Exit Compliance with TR-032)**:
     - All exit triggers under TR-033 (Breakeven, Stagnation Profit, Adverse Invalidation, and Hard 16.0h Timeout) remain fully bound by `TR-032.4`: if `self.binance_client.is_banned()` is `True` or if `close_position_market()` fails on a non-`-2022` error, the software close must be deferred safely without state corruption.
- **Trigger**: Tick evaluation in `TradingBot._check_active_positions()`.
- **Action**: Ratchet SL at 0.85R, trail 1.2x ATR at 1.5R, grant 6.0h (3.0h ETH) runway with 0.75R harvest floor, cut adverse positions at 4h/<= -0.40R, and enforce atomic close.
- **Priority**: CRITICAL

### TR-034: Zero-REST Watchlist Market Screener, In-Memory Shared Buffer & Combined WebSocket Stream Protocol
- **Rule**:
  1. **TR-034.1 (Combined Multi-Stream Watchlist Streaming in DataFetcher)**:
     - When `watchlist` (e.g. `["BTCUSDT", "ETHUSDT", "SOLUSDT"]`) is configured, `DataFetcher` must establish a combined WebSocket stream using the standard Binance multiplexed stream endpoint:
       `wss://fstream.binance.com/stream?streams={s1}@kline_{interval}/{s2}@kline_{interval}/...` (or testnet equivalent `stream.binancefuture.com/stream?streams=...`).
     - `_handle_ws_message` must parse both combined stream envelopes (`payload.get("data", {}).get("k")`) and legacy direct stream envelopes (`payload.get("k")`).
     - `DataFetcher` must maintain rolling in-memory candle buffers for all streamed symbols: `self.candle_buffers: Dict[str, List[Dict[str, Any]]]`, and expose `get_candle_buffer(symbol: str) -> List[Dict[str, Any]]`.
     - For the active trading symbol (`self.symbol`), `self.klines_buffer` remains synchronized to preserve 100% backward compatibility, and the throttled `kline_update` event emission to `event_bus` continues uninterrupted.
  2. **TR-034.2 (Zero-REST In-Memory Market Screening & Local Candle Store)**:
     - `MarketScreener` must accept an optional `data_fetcher: Optional[DataFetcher] = None`.
     - When screening any symbol in `self.watchlist`, `MarketScreener.screen_symbol()` must first check `data_fetcher.get_candle_buffer(symbol)` or its local in-memory `candle_store`.
     - If the in-memory buffer contains sufficient candles ($\ge 30$), technical features (EMA200, RSI14, ATR14, RVOL, SMC) must be calculated **directly from memory with zero HTTP REST network calls**.
  3. **TR-034.3 (Sequential Paced Seeding & Rate-Limit Ban Immunity)**:
     - If in-memory buffers are unseeded at cold start and REST must be queried:
       - Symbols must be seeded **sequentially with loop-safe inter-request pacing** (`_pace_outbound_request()` or $\ge 0.5\text{s}$ pause), strictly eliminating parallel `asyncio.gather(*tasks)` bursts.
       - If `client.is_banned()` is `True` or a connection timeout occurs on `testnet.binancefuture.com`, the screener must NOT crash or raise 429/418 exceptions; it must gracefully utilize `_expand_buffer_synthetic` and return the last known report or a safe capital-gated baseline report while waiting for WebSocket ticks to populate.
  4. **TR-034.4 (60-Second Report Cache TTL & Frontend Anti-Amplification)**:
     - `MarketScreener.screen_all()` must enforce a minimum `60.0s` cache TTL on `self.latest_report`.
     - Rapid polling calls (e.g. Next.js 10-second polling or user button clicks on `/api/v1/screening/status`) must return the cached report instantaneously in $O(1)$ memory time, completely shielding the engine from request amplification.
- **Trigger**: Market screening cycle (`run_market_screening`), frontend status polling (`/api/v1/screening/status`), and kline WebSocket ingestion.
- **Action**: Stream all watchlist symbols via combined WebSocket, read candles in-memory, eliminate REST bursts, and enforce 60s report caching.
- **Priority**: CRITICAL

### BR-025: Dual-Exchange Provider Selection & Routing Protocol `[DECOMMISSIONED — Iteration 61]`
- **Status**: Pruned in Iteration 61. `TradingBot` binds exclusively to `BinanceFuturesClient` (`src/backend/core/bot.py`) using `data/etrade.db`.

### TR-035: Hyperliquid Layer 1 Perpetual DEX Adapter `[DECOMMISSIONED — Iteration 61]`
- **Status**: Pruned in Iteration 61 (`hyperliquid_client.py` and `scripts/generate_hyperliquid_wallet.py` removed). Historical implementation notes are archived in `docs/archive/`.

### AR-025: Hex Private Key Defense-in-Depth & Zero-Leakage Log Sanitization
- **Rule**:
  1. `SanitizedFormatter` in `src/backend/utils/logger.py` scrubs 64-character hexadecimal keys (`0x[a-fA-F0-9]{64}`), API keys/secrets, bearer tokens, and Discord webhook tokens from stdout and `data/bot.log`.
  2. Private keys and API secrets must NEVER be logged, serialized to JSON endpoints, or committed to source control.
  3. `.env` and all `.pem`/`.key` files remain strictly ignored by `.gitignore`.
- **Trigger**: System logging, telemetry serialization, and git commits.
- **Action**: Regex-scrub secrets and preserve strict `.env` isolation.
- **Priority**: CRITICAL

### TR-036: All-Perpetual Dynamic Discovery Funnel, $10.00 Micro-Capital Sizing & Initial-Risk 1R Preservation Protocol (Iteration 60)
- **Rule**:
  1. **TR-036.1 (Stage 0 Exchange Metadata `SymbolSpec` & Universal `Decimal` Tick/Step Quantization)**:
     - `BinanceFuturesClient` (`/fapi/v1/exchangeInfo`, 6h TTL cache) must maintain an in-memory `symbol_specs: Dict[str, SymbolSpec]` registry storing `tick_size`, `price_precision`, `step_size`, `min_qty`, `qty_precision`, `min_notional`, and `onboard_date` for all active perpetuals (`contractType == "PERPETUAL"`, `quoteAsset == "USDT"`, `status == "TRADING"`, listing age $\ge 7$ days).
     - `round_price(symbol, price)` and `round_quantity(symbol, qty)` must quantize values to exact `Decimal` multiples of `tick_size` and `step_size` (returning integer-aligned floats when `step_size >= 1.0`), falling back cleanly to static heuristic rules when `symbol_specs` is unpopulated in offline unit tests.
     - `DataFetcher`, `MarketScreener`, and `QuantStrategyAgent` must never use hardcoded `round(ema_200, 2)` or `round(atr, 2)` on sub-dollar / sub-cent perps (`< $1.00`), preserving up to 7–8 decimal places so `ATR` and `EMA200` never collapse to `0.00`.
  2. **TR-036.2 (Universal Mathematical Capital & Minimum-Notional Eligibility Gate — Upgrading `BR-014`)**:
     - For any perpetual symbol $s$ at `mark_price`, effective minimum order notional is $\text{effective\_min\_notional}(s) = \max(\text{min\_notional}_s,\; \text{min\_qty}_s \times \text{mark\_price})$ with a `1.10x` buffer evaluated against equity limits.
     - A symbol passes Stage 0/1 pre-screening (`BinanceFuturesClient.evaluate_capital_eligibility()`) iff:
       1. $\text{effective\_min\_notional}(s) \times 1.10 \le \text{current\_equity} \times 0.60 \times \text{MAX\_LEVERAGE}$, AND
       2. $(\text{effective\_min\_notional}(s) \times 1.10) \times \text{MIN\_SL\_PCT} \le \text{current\_equity} \times 0.030$ (minimum order 1R stop-loss risk does not exceed 3.0% of equity, i.e., $\le \$0.30$ on `$10.00` equity).
     - At execution time, `RiskVetoAgent` still strictly caps active margin allocation at `max_margin_usage_pct = 0.50` (`50%` of total equity).
     - On `$10.00` equity, this automatically locks `$100` `BTCUSDT` and `~$25` `ETHUSDT` while unlocking ~250+ `$5.00` `min_notional` altcoin perpetuals (`DOGEUSDT`, `XRPUSDT`, `SUIUSDT`, `ADAUSDT`, `1000PEPEUSDT`, etc.).
  3. **TR-036.3 (Stage 1 `!ticker@arr` All-Perp Radar $\rightarrow$ Stage 2 Top-K Multiplexed Screening — Zero Extra Groq Tokens)**:
     - When `WATCHLIST_MODE == "ALL"` and `symbol_specs` is populated, `DataFetcher` ingests `!ticker@arr` (all 300+ perps, 0 REST weight) and `MarketScreener` filters `capital_eligible` pairs by 24h quote volume floor (`$25M` Mainnet / `$1M` Testnet) and momentum/volatility pre-score into the **Top-K (`TOP_K_SCREEN_LIMIT = 12`) Hot Watchlist**.
     - Stage 2 computes full 15m technicals (`EMA200`, `RSI14`, `ATR14`, `RVOL`, directional `bullish_fvg`/`bearish_fvg`, `bullish_ob`/`bearish_ob`) in memory on Top-K pairs and syncs any cold-start REST klines back into `data_fetcher.candle_buffers[symbol]`.
     - The 5-Agent Council is invoked **only for the single `#1` winning setup** upon confirmed 15m candle close (and bypassed completely if `client.is_banned()` is `True`), maintaining **0 extra Groq LLM token usage**.
  4. **TR-036.4 ($10.00 Micro-Capital `MIN_NOTIONAL` Quantity Promotion & `MAX_SL_PCT` Volatility Ceiling)**:
     - In `QuantStrategyAgent`, setups with required stop-loss distance $> \text{MAX\_SL\_PCT}$ (`3.0%`) are rejected to `NEUTRAL` to protect micro-accounts from explosive single-trade losses, and `min_sl_dist` (`\ge 1.5%` with `1.005` padding, or `2.5x ATR` in Asian session per `BR-021.3`) is anchored strictly to `entry_price`.
     - In `RiskVetoAgent`, when `total_equity <= 25.0`, `active_leverage` is maintained at `max_leverage` (`5x`), and if risk-sized `recommended_qty` falls below `min_required_qty` (the step-rounded quantity needed to satisfy `max(min_qty, min_notional * 1.10 / entry_price)`), `recommended_qty` is safely promoted to `min_required_qty` provided `(min_required_qty * sl_distance) <= total_equity * 0.030` and margin $\le$ `max_allowed_margin`; otherwise `HARD VETO` is issued.
  5. **TR-036.5 (Initial-Risk 1R Preservation Across Breakeven Ratchets, Multi-Symbol Monitoring & Read-Time Reflection Firewall)**:
     - `TradingBot._check_active_positions()` must store and preserve `initial_sl_dist` in `active_trade_peaks[trade_id]` so `r_mult` and `peak_r_mult` never contract after Stage 1 Breakeven ratchets `stop_loss` to `entry_price \pm fee_buffer`, and must monitor all open SQLite trades across symbols.
     - `ReflectionAuditAgent.sanitize_strategy_adjustments()` must block any regex pattern suggesting sub-1.5% stop losses or sub-15m/4h external timeframes and execute as a read-time firewall inside `DBService.get_formatted_retrospective_context()`.
     - `DBService._is_synthetic_artifact()` and `RiskService.update_equity_metrics()` must auto-recalibrate baseline snapshots diverging $> 50\%$ from live equity (`$3,542` Testnet $\rightarrow$ `$10.00` Live/Micro) to prevent false killswitch lockouts.
- **Trigger**: Exchange metadata sync, all-perp market screening, `$10.00` trade sizing, active position R-multiple tracking, and retrospective prompt injection.
- **Action**: Enforce Stage 0–3 all-perp funnel, dynamic tick/step quantization, `$5` `min_notional` promotion, immutable `initial_sl_dist`, and read-time reflection sanitization.
- **Priority**: CRITICAL

---

## 6. Changelog
| Tanggal | Agen | Perubahan |
|---|---|---|
| 2026-09-07 | Business Analyst | Initial codification of BR-001 through DR-002. |
| 2026-09-07 | Software Architect | Added TR-001 through TR-008, BR-006 through BR-008, and VR-004. |
| 2026-09-08 | Chief Swarm Orchestrator | Added TR-009 through TR-014 and BR-009 through BR-012. |
| 2026-09-09 | Chief Swarm Orchestrator | Added BR-013 through BR-018 and TR-015 through TR-016. |
| 2026-09-19 | Chief Swarm Orchestrator | Iteration 30: Added BR-019, VR-005, TR-017, and DR-002. |
| 2026-09-22 | Chief Swarm Orchestrator | Iteration 38: Added TR-016 (Strict Chronological Fill Reconciliation with 5s Timestamp Leeway). |
| 2026-09-22 | Chief Swarm Orchestrator | Iteration 39: Added TR-017B (Multi-Pair Order Purge, Startup Active Symbol Alignment, and Hermetic Test Suite Isolation). |
| 2026-09-22 | Chief Swarm Orchestrator | Iteration 40: Added BR-020 (Macro-Regime Directional Alignment Gate) & BR-021 (Asian Session Low-Liquidity Risk Throttling) based on forensic trade history evaluation. |
| 2026-09-22 | Chief Swarm Orchestrator & Multi-Expert Council | Iteration 42: Codified BR-019 Asset-Specific Decay (ETH 3.0h Stagnation), DR-003 (Real Binance Commission Ingestion), and TR-018 (Telemetry Session Disambiguation). |
| 2026-09-23 | Chief Swarm Orchestrator | Iteration 43: Codified TR-019 (Multi-Source Active Position Reconciliation, Adaptive 429 Cooldown, and Zero-Trust Dashboard Failover). |
| 2026-09-23 | Chief Swarm Orchestrator | Iteration 44: Codified TR-020 (Database Auto-Retention & Clean State Hygiene) and TR-021 (Zero-Slop Production Metric Integrity & WebSocket Sync). |
| 2026-09-25 | Chief Swarm Orchestrator | Iteration 45: Codified TR-022 (Dynamic REST Quota Caching, Circuit Breaker Early Recovery & Startup DNS Shielding Protocol). |
| 2026-09-26 | Chief Swarm Orchestrator | Iteration 46: Codified TR-023 (Isolated Margin Enforcement Protocol) and TR-024 (Fail-Closed Protective Stop-Loss Defense Protocol). Updated TR-020 telemetry interval to 60s. |
| 2026-09-29 | Chief Swarm Orchestrator | Iteration 47: Codified BR-022 (Strict 5x Leverage Ceiling & 1.5% Minimum SL Floor) and BR-023 (Absolute $35.00 Dollar Risk Ceiling & 1.8R Trailing Calibration). |
| 2026-10-03 | Software Architect & BA | Iteration 48: Harmonized BR-002 daily drawdown limit to 4.0% ($4 on $100 modal, matching settings.py). Codified TR-024 bidirectional tolerance for close_position_market() and TR-025 contract quantity step precision (SOL 0.1 step / 1 decimal vs BNB 0.01 step / 2 decimals) & Asian session auto-pair gate. |
| 2026-10-07 | Chief Swarm Orchestrator | Iteration 49: Codified TR-026 (Groq Health Check TTL Caching & Graceful Timeout Protocol) and TR-027 (Exchange Server Time Resilience, Margin -4046 Idempotent Log Muting, and Discord Diagnostics). |
| 2026-10-09 | Chief Swarm Orchestrator | Iteration 50: Codified TR-028 (Stop Loss Floor Precision Harmonization & Risk Officer Prompt De-biasing Protocol). |
| 2026-10-09 | Chief Swarm Orchestrator & Council | Iteration 51: Codified BR-024 (Alpha Tier Asset Priority & Sideways Short Hardening Protocol) and TR-029 (Real Market Fill Price Synchronization & Reflection Sanitizer Protocol). |
| 2026-10-27 | Chief Swarm Orchestrator & Software Architect | Iteration 52: Codified TR-030 (Secondary Asset Confluence Enforcement, RSI Exhaustion Propagation, Unicode Reflection Sanitization & DataFetcher Price Property Protocol). |
| 2026-10-27 | Chief Swarm Orchestrator & Software Architect | Iteration 53: Rebranded platform to `TradeEngine`, standardized `AgentCouncilCoordinator` & `AgentCouncilStatusResponse` (with backward-compatible aliases), migrated default DB to `data/tradeengine.db`, and enforced ground-truth initial UI state in `AgentCouncil` & `page.tsx`. |
| 2026-10-28 | Software Architect & CSO | Iteration 54: Codified TR-031 (Zero-Fake-Balance Authenticated Fallback, Self-Healing Intraday Baseline & Global Pytest DB Isolation Protocol). Reaffirmed Option 3 (preservation of BR-022 5x leverage ceiling and BR-023 $35 dollar risk cap). |
| 2026-10-28 | Software Architect & CSO | Iteration 55: Codified TR-032 (Unified Account-Wide Exchange Caching, Strict Ban Cooldown Respect, Atomic Ban-Safe Exit Settlement & Persistent Sanitized File Logging Protocol). |
| 2026-10-29 | Software Architect & CSO | Iteration 56: Codified TR-033 (Asymmetric Trade Life-Cycle Harmonization, Early Breakeven Ratchet, Extended Stagnation Runway & Active Adverse Loss Mitigation Protocol). Amended BR-015 (0.5R Breakeven Ratchet) & BR-019 (10.0h Runway, 0.75R Stagnation Harvest, 4.0h/<= -0.40R Adverse Invalidation, 16.0h Hard Timeout). |
| 2026-10-29 | Software Architect & CSO | Iteration 57: Codified TR-034 (Zero-REST Watchlist Market Screener, In-Memory Shared Buffer & Combined WebSocket Stream Protocol). |
| 2026-10-30 | Software Architect & CSO | Iteration 58: Codified BR-025 (Dual-Exchange Provider Selection & Routing Protocol), TR-035 (Hyperliquid Layer 1 Perpetual DEX Adapter & Agent Wallet Cryptographic Signing Protocol), and AR-025 (EVM Private Key Cryptographic Boundary & Zero-Leakage Log Sanitization). |
| 2026-11-27 | Software Architect, Quant Council & CSO | Iteration 60: Amended VR-001 and codified TR-036 (All-Perpetual Dynamic Discovery Funnel, Stage 0 `SymbolSpec` Decimal Quantization, $10.00 Micro-Capital `MIN_NOTIONAL` Sizing & Promotion, Initial-Risk 1R Preservation Across Breakeven Ratchets, and Read-Time Reflection Firewall). |
| 2026-12-01 | TradeLocal Orchestrator & Quant Engineer | Iteration 61: Consolidated `.agents/skills/` to 5 lean skills; upgraded Trading Council to Hybrid 1-LLM-call (`Macro`/`Risk`/`Sniper` deterministic + `POST_ONLY` GTX routing); pruned Hyperliquid & Discord Interactive Bot; fixed Stage 0–2 All-Perp runtime wiring; aligned `$10–$150` BE (`0.85R`) & Trailing (`1.5R`); added real 15m OHLCV Backtester & `GET /api/v1/trades/audit`. |
| 2026-12-05 | eTrade Orchestrator | Iteration 63: Unified platform branding to `eTrade` with Brand SSOT constants in `settings.py`, migrated DB default to `data/etrade.db`, renamed orchestrator skill to `01-etrade-orchestrator`, and pruned dead config/CSS/launcher clutter. |
| 2026-12-07 | eTrade Elephant (`egm-drift-report`) | Iteration 64: Reconciled all 12 doc-to-code drift findings in `docs/RULES.md` against live code (Groq `LLMClient` + 60s health TTL, deterministic `Macro`/`Risk`/`Sniper`, `5x` leverage cap, `1.5%` risk, `0.85R`/`1.5R`/`6.0h`/`3.0h` defaults, `WATCHLIST_MODE=ALL`, decommissioned Hyperliquid rules, `TR-017B` ID disambiguation, `TR-036.2` 0.60 pre-screen vs 0.50 sizing margin gate, consolidated single Changelog). |
