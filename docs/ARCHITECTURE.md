# System Architecture Document — eTrade
> **Document Status**: Active / Living Document  
> **Document Owner**: Software Architect  
> **Target Architecture**: Event-Driven Multi-Agent AI Trading Council  

---

## 1. System Architecture Overview
**eTrade** is architected as an **Event-Driven, Asynchronous Multi-Agent Algorithmic Trading Platform**. 

The core engine is built with Python 3.11+ using `asyncio` and an in-memory Pub/Sub `EventBus`. Instead of delegating trading signals to a monolithic algorithm or a single-prompt LLM filter, eTrade introduces a decentralized **5-Agent Trading Council** (`AgentCouncilCoordinator`) powered by `LLMClient` (Groq Cloud LPU `openai/gpt-oss-120b` & `20b` with automatic deterministic mathematical fallback).

```mermaid
flowchart TB
    subgraph MarketDataLayer [Market Data Layer]
        BinanceWS[Binance Futures WebSocket]
        BinanceREST[Binance Futures REST API]
        DataFetcher[Market Data Fetcher & Aggregator]
    end

    subgraph CoreEngine [Async Core Engine]
        EventBus[(Async EventBus)]
        StateTracker[State & PnL Tracker]
        PositionMgr[Position & Margin Manager]
        OrderExec[Order Executor - Protective SL/TP]
    end

    subgraph AgentCouncil [Autonomous AI Trading Council]
        CouncilCoord[AgentCouncilCoordinator]
        MacroAgent[Macro & Sentiment Agent]
        QuantAgent[Quant & SMC Strategy Agent]
        RiskAgent[Risk Veto Agent]
        SniperAgent[Execution Sniper Agent]
        AuditAgent[Reflection & Memory Agent]
    end

    subgraph StorageLayer [Persistence Layer]
        SQLite[(SQLite3 WAL Mode)]
    end

    subgraph PresentationLayer [Monitoring & Dashboard]
        FastAPIServer[FastAPI Server :5000]
        WebSocketHub[WebSocket Realtime Hub]
        NextDashboard[Next.js 15 Dashboard :3000]
    end

    BinanceWS --> DataFetcher
    BinanceREST --> DataFetcher
    DataFetcher -->|Kline & Ticker Events| EventBus

    EventBus --> SwarmCoord
    SwarmCoord --> MacroAgent
    SwarmCoord --> QuantAgent
    QuantAgent -->|Proposed Setup| RiskAgent
    RiskAgent -->|Approved Setup| SniperAgent
    RiskAgent -.->|VETO| SwarmCoord
    SniperAgent -->|Order Intent| OrderExec

    OrderExec -->|Signed API Calls| BinanceREST
    OrderExec -->|Order Filled / Closed| EventBus
    EventBus --> AuditAgent
    AuditAgent -->|Reflections & Metrics| SQLite

    StateTracker --> SQLite
    FastAPIServer --> SQLite
    FastAPIServer --> WebSocketHub
    WebSocketHub <--> NextDashboard
```

---

## 2. Technology Stack (CFS Justification)

| Layer | Technology | CFS Tier | Justification |
|-------|------------|----------|---------------|
| **Core Runtime** | Python 3.11+ `asyncio` | Tier 1 (Internal Codebase) | Reuses proven async core patterns from TradeFlow; high concurrency without threading overhead. |
| **Local AI Engine** | Ollama (`qwen2.5-coder:7b`, `qwen2.5:7b`, `qwen2.5:3b`) | Tier 2 (Official Docs) | Zero cloud cost, 100% private data, sub-second GPU inference (60-80 tps) on local RTX 4060 8GB VRAM. |
| **API Server** | FastAPI & Uvicorn | Tier 1 (Internal Codebase) | Async REST & WebSockets, automatic OpenAPI schema generation, microsecond routing latency. |
| **Database** | SQLite3 (`aiosqlite` WAL mode) | Tier 1 (Internal Codebase) | Embedded zero-latency storage, ACID compliance with WAL mode, zero external daemon maintenance. |
| **Frontend** | Next.js 15 (React 19, TailwindCSS, Lucide-React) | Tier 1 (Internal Codebase) | Zero-trust personal dashboard, reactive charts, and streaming multi-agent thought monitor. |
| **Exchange Client** | Binance Futures USDⓈ-M Async Connector | Tier 1 (Internal Codebase) | Direct async HTTP/WebSocket with HMAC-SHA256 signature, testnet/mainnet sandboxing. |

---

## 3. System Components & Responsibilities

### 3.1 Local AI Agentic Swarm
1. **`SwarmCoordinator` (`src/backend/agents/coordinator.py`)**:
   - Manages orchestration, timeouts, and aggregation among local agents.
   - Enforces a 2.5-second hard deadline per inference cycle.
   - Dispatches prompts to `OllamaClient` (`src/backend/agents/ollama_client.py`).
2. **`MacroSentimentAgent` (`src/backend/agents/macro_agent.py`)**:
   - Evaluates crypto market news headlines, Fear & Greed index, and funding rates.
   - Assigns market regime: `BULLISH`, `BEARISH`, or `VOLATILE_SIDEWAYS`.
3. **`QuantStrategyAgent` (`src/backend/agents/quant_agent.py`)**:
   - Synthesizes quantitative indicators (EMA 200, RSI, RVOL, Volume SMA) and SMC setups (Order Blocks, Fair Value Gaps).
   - Generates trade proposal: direction (`LONG`/`SHORT`), entry price, stop-loss, and take-profit (minimum 1:2 RR).
4. **`RiskVetoAgent` (`src/backend/agents/risk_agent.py`)**:
   - Institutional risk officer. Computes ATR-based position size (1% max risk).
   - Validates that daily drawdown is < 3.0% and exposure limit is maintained.
   - Issues definitive `APPROVED` or `VETO`.
5. **`ExecutionSniperAgent` (`src/backend/agents/sniper_agent.py`)**:
   - Inspects bid-ask spread and order book imbalance (OBI) to determine optimal order type (Limit Maker vs Post-Only vs Market Taker).
6. **`ReflectionAuditAgent` (`src/backend/agents/reflection_agent.py`)**:
   - Runs post-trade retrospective analysis upon position closure.
   - Updates local knowledge logs and strategy confidence parameters in SQLite.

### 3.2 Core Trading & Execution Engine
- **`EventBus` (`src/backend/core/events.py`)**: Asynchronous pub/sub event channel decouples data ingestion from strategy execution.
- **`ExecutionEngine` (`src/backend/services/execution_service.py`)**: Executes verified signals on Binance Futures. Automatically places protective Stop-Loss (`closePosition=True`) and Take-Profit (`reduceOnly=True`) to avoid exchange error -4130.
- **`RiskManager` (`src/backend/services/risk_service.py`)**: Monitors portfolio equity, peak equity, daily high-water mark, and triggers the 3% daily drawdown emergency halt.

### 3.3 Zero-Trust Monitoring Dashboard
- **FastAPI Backend (`src/backend/main.py`)**: Exposes REST endpoints (`/api/v1/...`) and WebSocket `/ws/stream` at `127.0.0.1:5000`.
- **Next.js 15 Client (`src/frontend/`)**: Renders live system overview, real-time agent consensus logs, chart, active positions, trade history, backtest controller, and emergency panic button.

### 3.4 Asynchronous Discord Webhook Notifier
- **`DiscordNotifier` (`src/backend/services/discord_notifier.py`)**: Subscribes to `EventBus` topics (`trade_executed`, `emergency_panic`, `agent_deliberation`, and killswitch events). Employs non-blocking HTTP POST requests via `aiohttp` to render color-coded rich embeds (Emerald for Longs, Crimson for Shorts/Panic, Amber for Drawdowns, Cyan for Swarm Consensus) without introducing latency to execution threads.

---

## 4. Architecture Decision Records (ADR)

### ADR-001: Local AI Engine via Ollama (Qwen 2.5 7B/3B)
- **Context**: Prior implementation (TradeFlow) used external cloud APIs (Claude 3.5 Sonnet / Gemini), incurring API costs, latency unpredictability, and transmitting trade signals to third parties.
- **Options Considered**:
  1. Continue using cloud LLM APIs (OpenAI / Anthropic / Gemini).
  2. Embed llama-cpp-python in-process.
  3. Decouple via local Ollama HTTP server (`http://127.0.0.1:11434`).
- **Decision**: Adopt Option 3 (Ollama with Qwen 2.5 7B as primary, 3B as fast fallback).
- **Consequences**:
  - Zero API costs and 100% private financial telemetry.
  - Utilizes user's RTX 4060 GPU (~60-80 tps, <5GB VRAM usage).
  - Clean separation: Python backend connects to Ollama via standard OpenAI-compatible async HTTP client.
- **Status**: Accepted.

### ADR-002: Protective Bracket Orders on Binance Futures
- **Context**: Binance Futures USDⓈ-M rejects concurrent protective orders with error -4130 if both SL and TP use `closePosition=True`.
- **Decision**: Stop-Loss orders must specify `closePosition=True`, while Take-Profit orders must specify `reduceOnly=True` with explicit floating quantity (`qty_float`).
- **Status**: Accepted.

### ADR-003: SQLite WAL Mode with Mutex Concurrency
- **Context**: Multi-agent async tasks and FastAPI daemons reading/writing to SQLite concurrently can trigger `sqlite3.OperationalError: database is locked`.
- **Decision**: Initialize SQLite with `PRAGMA journal_mode=WAL;` and `PRAGMA synchronous=NORMAL;`. Encapsulate write transactions within an async mutex singleton.
- **Status**: Accepted.

### ADR-004: Discord Webhook Integration for Operational Alerting
- **Context**: Prior Telegram bot integration required maintaining bot daemon tokens and chat ID lookups.
- **Decision**: Migrate to Discord Webhook notifications using stateless async HTTP POST payloads with rich visual embeds.
- **Consequences**: Zero polling overhead, lightweight async execution via `aiohttp`, simple `.env` configuration (`DISCORD_WEBHOOK_URL`).
- **Status**: Accepted.

### ADR-005: Candle-Close Gating for Anti-Overtrading & SMC Feature Extraction
- **Context**: Polling price ticks every 3 seconds caused unthrottled local LLM invocations and risked overtrading on intra-candle market noise.
- **Decision**: Decouple position monitoring from trade setup evaluation. Open positions are monitored on rapid 3-second ticks for immediate SL/TP settlement, while the AI Agent Council evaluation pipeline is strictly gated to run only upon the confirmed close of each 15m candle (`candle_open_time != last_evaluated_candle_time`) or an enforced cooldown period. Additionally, extract explicit Fair Value Gap (FVG) and Order Block (OB) metrics in `DataFetcher` to give the council actionable SMC confluence.
- **Consequences**:
  - Reduces Ollama GPU utilization by over 95% during idle market states.
  - Prevents premature entries on unfinished candles.
  - Aligns agentic consensus with institutional swing trading standards.
- **Status**: Accepted.

### ADR-006: Deterministic Mathematical Bracket Clamping for LLM Trade Setups
- **Context**: Local LLM inferences (Qwen 2.5 7B) occasionally fail at precise floating-point arithmetic, yielding Take-Profit levels that result in RR ratios between 1.00 and 1.95 while reasoning stated "1:2 RR". This caused `RiskVetoAgent` to reject 100% of signals with a HARD VETO.
- **Decision**: Introduce deterministic mathematical clamping in `QuantStrategyAgent`. When a directional signal (LONG/SHORT) is generated, the take-profit price is verified and clamped: `abs(TP - Entry) >= min_rr_ratio * abs(Entry - SL)`. If the LLM proposes an SL or TP with RR < 2.0, the system snaps the Take-Profit to at least `2.0 * sl_distance`.
- **Consequences**:
  - Completely prevents false VETOs resulting from LLM arithmetic imprecision.
  - Guarantees compliance with hedge-fund risk rules before reaching the Risk Agent.
- **Status**: Accepted.

### ADR-007: Multi-Pair Market Screener & London Session Synchronization
- **Context**: Cryptocurrency futures volume and institutional liquidity surge during the London Session Open (14:00 WIB / 07:00 UTC). A single-symbol bot missed opportunities on alternate liquid pairs (ETH, SOL, BNB) and had no session awareness.
- **Decision**: Implement `MarketScreener` (`src/backend/services/market_screener.py`) that tracks global trading sessions (Asia, London 14:00 WIB, New York 20:00 WIB) and evaluates a curated watchlist (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `BNBUSDT`). Provide automated screening and REST endpoints (`GET /api/v1/screening/status`, `POST /api/v1/screening/run`).
- **Consequences**:
  - Proactive multi-asset opportunity capture during peak session volume.
  - Transparent screening rankings exposed to the dashboard UI.
### ADR-008: Binance Futures Algo Order API Migration (Anti-4120)
- **Context**: Binance deprecated conditional orders (Stop-Loss and Take-Profit) on `/fapi/v1/order`, returning error `-4120`. Submissions without dedicated Algo Order API endpoints left positions unshielded on the exchange.
- **Decision**: Update `BinanceFuturesClient` and `ExecutionService` to submit conditional Stop-Loss and Take-Profit orders via the Binance Algo Order API (`POST /fapi/v1/algoOrder`, `GET /fapi/v1/openAlgoOrders`, `DELETE /fapi/v1/algoOpenOrders`). Concurrently maintain in-memory real-time tick monitoring as a secondary fail-safe trigger.
- **Consequences**:
  - Eliminates error -4120.
  - Exchange natively maintains protective bracket orders.
  - In-memory WebSocket tick monitoring ensures local immediate settlement even if algo orders lag.
- **Status**: Accepted.

### ADR-009: Orphaned Position Self-Healing & Discord Telemetry Pipeline
- **Context**: A transient network failure in `get_open_positions` caused premature closure in SQLite while leaving the real Binance position active, deadlocking the bot for 10.5 hours. Furthermore, absence of operational alerts resulted in total silence on Discord.
- **Decision**:
  1. Implement self-healing reconciliation in `TradingBot._check_active_positions`: any open Binance position not found in SQLite is auto-adopted, given safe SL/TP brackets, and monitored.
  2. Implement manual position close endpoint `POST /api/v1/positions/close` and frontend button.
  3. Expand `DiscordNotifier` into a comprehensive telemetry suite (Startup, Council Consensus, Trade Executions/Exits, Error Rejections, and Hourly Heartbeat).
- **Consequences**:
  - Eliminates stuck position deadlocks completely.
  - Gives user complete remote visibility and manual control from the web dashboard.
- **Status**: Accepted.

### ADR-010: True Margin-Isolated Equity Accounting & UTC Midnight Baseline Engine
- **Context**: Binance Futures locks initial margin (`totalPositionInitialMargin`) upon order entry, reducing `availableBalance`. If `availableBalance` is used to represent account balance or equity, opening a leveraged position falsely triggers a massive drawdown (e.g. 44% phantom drawdown on 5x leverage). Furthermore, calculating `daily_pnl = current_equity - peak_equity` caused metrics to reset to 0 whenever a position closed, and prevented positive PnL from ever being displayed.
- **Decision**:
  1. Refactor `BinanceFuturesClient` to extract `totalMarginBalance` as true Mark-to-Market equity, alongside dedicated accessors for `availableBalance` and `totalWalletBalance`.
  2. Refactor `RiskService` to baseline daily PnL against persistent `day_start_equity` (`daily_pnl = current_equity - day_start_equity`).
  3. Implement automated UTC Midnight rollover protocol (00:00 UTC) with SQLite persistence in `pnl_snapshots`.
  4. Wire `ReflectionAuditAgent` into `TradingBot._on_trade_closed` to fulfill the 5-agent council learning loop.
- **Consequences**:
  - Eliminates phantom drawdowns completely; collateral allocation is properly separated from capital valuation.
  - Accurately tracks intraday performance (both gains and losses) without resetting to zero on position settlement.
  - Preserves metrics integrity across bot restarts.
- **Status**: Accepted.

### ADR-011: Unconditional Algo Order Purge, User Trades Reconciliation & Boundary-Safe Telemetry
- **Context**:
  1. If Binance settled a position externally via an Algo Order, `cancel_all_algo_orders` was skipped, leaving the surviving counterpart bracket order (the SL or TP) permanently active on the exchange, endangering subsequent trades.
  2. The position close endpoint required query params while frontend UI dispatched JSON payloads, falling back to BTCUSDT instead of the targeted asset.
  3. FVG detection contained a Python negative index wrap-around bug, and flat price RSI returned 100.0 instead of 50.0.
  4. Funding rate was hardcoded to 0.0001, blinding macro regime analysis.
- **Decision**:
  1. Implement unconditional order cancellation on position closure in `TradingBot._check_active_positions` and reconcile exact fill prices via `/fapi/v1/userTrades`.
  2. Implement dual-mode parameter ingestion for `POST /api/v1/positions/close` supporting both query and request body.
  3. Correct FVG start index clamping (`max(2, len-5)`) and return 50.0 for zero-movement price series.
  4. Fetch dynamic real funding rates from `/fapi/v1/premiumIndex` with a 300-second cache.
- **Consequences**:
  - Eliminates orphaned exchange bracket orders entirely.
  - Guarantees closing any asset from UI always targets the selected coin.
  - Ensures accurate quantitative features and macro sentiment.
- **Status**: Accepted.

### ADR-012: VPS Cloud Deployment Strategy & Multi-Provider Low-Latency LLM Architecture (Ollama vs Groq LPU)
- **Context**:
  1. Evaluating readiness to deploy TradeLocal from local development laptop to a remote 24/7 cloud VPS.
  2. Standard low-cost cloud VPS nodes (1-2 vCPU, 2-4GB RAM) lack dedicated GPUs, rendering local Ollama 7B inference unviable (causing high latency of 30-60s or OOM crashes).
  3. Real-time cryptocurrency trading requires low, predictable latency (< 1.5s) and strict JSON schema compliance.
- **Decision**:
  1. Maintain Ollama (`qwen2.5-coder:7b` + `3b`) as default for local workstations equipped with NVIDIA CUDA GPUs (e.g. RTX 4060 8GB).
  2. Specify Groq Cloud LPU (`llama-3.3-70b-versatile` / `qwen-2.5-coder-32b`) as primary recommendation for low-cost VPS deployments due to sub-400ms inference, hardware LPU execution without aggregator middleware latency, and free tier compatibility.
  3. Clarify distinction between hardware inference providers (Groq) and API aggregators (OpenRouter), prioritizing Groq for latency predictability.
  4. Enforce strict quantitative gates (2-4 weeks forward-test, Profit Factor > 1.5, max drawdown < 3%) and zero-trust remote access (SSH tunnel / VPN only) prior to live capital deployment on VPS.
- **Consequences**:
  - Provides a clear migration path to 24/7 cloud hosting without requiring expensive GPU servers ($50+/month).
  - Preserves the 5-agent council cognitive architecture across both local GPU and cloud VPS topologies.
- **Status**: Accepted.

### ADR-013: Groq Cloud Model Catalog Migration & Multi-Tier Cloud Fallback (openai/gpt-oss-120b & 20b)
- **Context**:
  1. Groq Cloud retired `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` from standard developer / free accounts, designating them Enterprise-only ("Contact Sales") and returning HTTP 404 `model_not_found`.
  2. The primary production models supported by Groq for developer / API plan users are `openai/gpt-oss-120b` (flagship reasoning, 500 tps) and `openai/gpt-oss-20b` (ultra-fast, 1000 tps).
  3. Single-model cloud reliance creates brittle failure points when provider catalogs shift.
- **Decision**:
  1. Migrate default primary Groq model to `openai/gpt-oss-120b` for deep market reasoning and structured JSON output.
  2. Implement `openai/gpt-oss-20b` as Tier 1B fast fallback model within Groq Cloud before cascading to local Ollama.
  3. Introduce self-healing model auto-negotiation in `OllamaClient.check_health()` via `/models` querying, automatically mapping deprecated or unavailable models to verified available alternatives.
  4. Expand frontend `formatModelBadge()` to cleanly recognize `GROQ 120B` and `GROQ 20B`.
- **Consequences**:
  - Eliminates HTTP 404 `model_not_found` errors on Groq Cloud LPU inference.
  - Guarantees seamless continuity across provider catalog revisions without breaking the agentic trading loop.
### ADR-014: Closed-Loop Dual-Horizon Retrospective Memory Ingestion Protocol
- **Context**:
  1. `ReflectionAuditAgent` operated as an asynchronous one-way auditor, recording trade post-mortems and strategy adjustments into SQLite table `agent_reflections`.
  2. The upstream deliberating agents (`QuantStrategyAgent` and `RiskVetoAgent`) only received technical indicators and real-time equity metrics, without awareness of recent trade performance or previous audit recommendations.
- **Decision**:
  1. Implement `DBService.get_retrospective_memory()` and `get_formatted_retrospective_context()` implementing a Dual-Horizon memory model:
     - **Macro Horizon**: Aggregates 10-trade rolling statistics (Win rate, win/loss/BE counts, net realized PnL, current winning/losing streak).
     - **Micro Horizon**: Extracts the 3 most recent qualitative post-mortem reflections and strategy adjustments.
  2. Wire `retro_context` into `AgenticSwarmCoordinator.evaluate_market_setup()`, injecting the context into the prompt payloads of both `QuantStrategyAgent` and `RiskVetoAgent`.
  3. Harden Groq client inference with `max_tokens: 600` and self-healing auto-retry on HTTP 400 `json_validate_failed`.
- **Consequences**:
  - Closes the cognitive feedback loop: agents now evaluate new trade setups in the context of recent execution accuracy and market behavior.
### ADR-015: Dynamic Capital-Aware Auto-Pair Selection with Zero Groq Token Overhead
- **Context**:
  1. Static `.env` configuration of `SYMBOL` forced users to manually edit configuration files and restart the engine when scaling capital from small balances (~$100) to larger balances.
  2. For balances < $300, trading `BTCUSDT` creates lot sizing friction because Binance's minimum `0.001 BTC` contract step size exceeds the 1% risk rule on tight Stop Losses, causing frequent `RiskVetoAgent` rejections.
  3. The user strictly required that enabling multi-pair scanning and automatic pair switching must NOT increase the Groq Cloud API burden.
- **Decision**:
  1. Add `AUTO_PAIR_SELECTION` (default: `True`) and `BTC_MIN_EQUITY_THRESHOLD` (default: `300.0`) in `Config`.
  2. Enhance `MarketScreener` (`src/backend/services/market_screener.py`) to inject real-time Mark-to-Market equity:
     - If equity < $300, `BTCUSDT` is marked `capital_eligible = False`, funneling focus to liquid high-granularity pairs (`SOLUSDT`, `ETHUSDT`, `BNBUSDT`).
     - If equity $\ge$ $300, `BTCUSDT` is automatically unlocked.
  3. Keep screening 100% mathematical (0 Groq token consumption). The 5-Agent Swarm Council is invoked ONLY for the single winning candidate. If all symbols are in neutral consolidation, LLM invocation is skipped, actively conserving Groq tokens.
  4. Equip `DataFetcher` with `switch_symbol(new_symbol)` to seamlessly re-bind the live WebSocket stream to the auto-selected symbol when no positions are open.
- **Consequences**:
  - Delivers a true "set-and-forget" experience: bot dynamically trades suitable pairs for $100 capital and automatically graduates to BTC as capital compounds.
  - Zero incremental API costs or token burn on Groq Cloud.
- **Status**: Accepted.

### ADR-016: Dynamic 2-Stage Profit Protection & True Chronological UserTrades Reconciliation
- **Context**:
  1. Positions remained open for excessive durations (7+ hours) hovering around +$50 to +$60 floating profit without securing gains, because the engine relied purely on static distant Take Profit orders (2:1 to 3:1 RR).
  2. A critical bug in trade reconciliation repeatedly read ancient testnet fills (`realizedPnl: 14.34`) because `/fapi/v1/userTrades` without `startTime` returns trades in ascending order from inception.
- **Decision**:
  1. Architect a **2-Stage Dynamic Profit Protection State Machine**:
     - **Stage 1 (Breakeven)**: When mark-to-market unrealized profit reaches $\ge 1.0R$, ratchet Stop Loss to `entry_price` + commission buffer (0.05% or 0.1 ATR). If algo orders are enabled, update the protective stop order on Binance.
     - **Stage 2 (ATR Trailing Stop)**: When unrealized profit reaches $\ge 1.5R$ ($30-$60 profit threshold), engage an ATR trailing stop ratcheted to `peak_price - (TRAILING_STOP_ATR_MULT * ATR)` for LONG (`peak_price + (TRAILING_STOP_ATR_MULT * ATR)` for SHORT).
     - Upon mark price crossing the trailing stop level, issue immediate reduce-only market close to lock in $45-$65 gains.
  2. Enforce `startTime = int(trade_entry_timestamp_ms)` on all `/fapi/v1/userTrades` queries. Filter fills strictly for `side == exit_side` and `time >= entry_time`, aggregating `realizedPnl` across all fills and falling back to mark-to-market calculations if external fills are delayed.
- **Consequences**:
  - Eliminates the ghost $14.34 PnL artifact, restoring 100% accuracy to the SQLite database, Next.js Dashboard, and Discord webhook notifications.
  - Actively secures large floating profits ($50-$60), reducing position holding duration and preventing profitable swings from decaying back into losses.
- **Status**: Accepted.

### ADR-017: Dynamic Capital-Proportional Risk Sizing & Adaptive Safe Leverage Protocol
- **Context**: On varying capital accounts, fixed leverage and static dollar risk either caused lot size rejections on micro accounts or liquidation risks during unexpected volatility spikes.
- **Decision**: Implement capital-tiered risk sizing (0.28% standard on >$150, 1.5% on <=$150) with safe minimum contract promotion. Calculate adaptive safe leverage $2x-10x$ as $\text{clamp}(\text{round}(0.075 / \text{sl\_dist\_pct}), 2, 10)$, guaranteeing liquidation distance is 10x-13x farther than Stop Loss.
- **Status**: Accepted.

### ADR-018: Mandatory Post-Trade Cooldown, Consecutive Loss Circuit Breaker & Anti-Exhaustion Momentum Guards
- **Context**: Rapid re-entry after trade exit risked whipsaw chops and buying overbought exhaustion tops or selling oversold bottoms.
- **Decision**:
  1. Enforce mandatory 30-minute post-trade cooldown (`POST_TRADE_COOLDOWN_SECONDS=1800`).
  2. Implement consecutive loss circuit breaker (2 consecutive losses trigger 2-hour trading pause).
  3. Enforce anti-exhaustion filters (reject LONG if RSI >= 68 or price > EMA200 * 1.06; reject SHORT if RSI <= 32 or price < EMA200 * 0.94).
  4. Enforce 2.0x ATR breathing Stop Loss with clamped 1:2 minimum RR.
- **Status**: Accepted.

### ADR-019: Asymmetric Payoff Restoration, Strict 5x Leverage Hard-Capping & Absolute Dollar Risk Defense
- **Context**:
  1. Historical forensic evaluation of 26 live/testnet trades revealed that Leverage 8x generated an aggregate -$126.53 in losses with a sub-optimal 0.35x payoff ratio ($22.31 avg win vs $64.48 avg loss), while 5x leverage yielded +$208.69 with a 1.65x payoff ratio.
  2. The dynamic leverage formula triggered 8x whenever Stop Loss was tight ($\le 1.0\%$). Tight stops in 15m crypto fall within normal market wick noise, triggering frequent stop-outs, while simultaneously inflating contract sizing (e.g. 48–53 SOL), causing outsized slippage upon stop-out (-$79.97 on Trade 36).
  3. A cycle of 3 profitable trades (+$134.29) was completely wiped out by 2 consecutive losses (-$135.83) because early trailing stops trimmed wins to +0.6R–+0.8R while losses suffered full -1.0R to -1.41R hits.
- **Decision**:
  1. Hard-cap `MAX_LEVERAGE` to 5 across all configurations and risk agents, strictly decommissioning 8x and 10x.
  2. Enforce a minimum Stop Loss floor of 1.5% (`MIN_SL_PCT = 0.015`). `QuantStrategyAgent` automatically expands stops to $\ge 1.5\%$ (with clamped $\ge 2.0\times$ TP), and `RiskVetoAgent` issues a `HARD VETO` for setups with $SL_{pct} < 1.5\%$.
  3. Enforce an absolute dollar risk ceiling of $35.00 (`MAX_RISK_PER_TRADE_USDT = 35.0`), capping calculated risk: `risk_amount_usdt = min(total_equity * effective_risk_pct, self.max_risk_usdt)`.
  4. Elevate the Stage 2 ATR Trailing Stop engagement trigger from 1.5R to 1.8R (`TRAILING_STOP_R_MULT = 1.8`), allowing winning positions to capture larger runs towards 2.0R.
- **Consequences**:
  - Restores a strongly positive mathematical expectancy ($E > 0$) where average wins exceed average losses.
  - Eliminates contract sizing bloat and market-noise stop outs, permanently preventing 1–2 losses from destroying multi-day accumulated gains.
- **Status**: Accepted.

### ADR-020: Robust Exchange Execution Direction, Precision Step Size Harmonization & Asian Session Auto-Pair Gate
- **Context**:
  1. *Liquidation Direction Bug*: In `BinanceFuturesClient.close_position_market(symbol, side, quantity)`, the conversion was written as `exit_side = "BUY" if side.upper() == "SHORT" else "SELL"`. When callers supplied an order intent side (e.g. `exit_side="BUY"` to close a SHORT position) rather than the raw position side (`SHORT`), `side.upper() == "SHORT"` evaluated to `False`, forcing `exit_side = "SELL"`. On Binance Futures USD-M, sending a `SELL` order with `reduceOnly=True` against a SHORT position triggered fatal error `-2022: ReduceOnly Order is rejected`, failing emergency abort liquidations and leaving naked positions exposed.
  2. *SOL Quantity Precision Bug*: `BinanceFuturesClient.round_quantity()` grouped `SOL` and `BNB` together with `round(max(qty, 0.01), 2)`. While `BNBUSDT` supports a `stepSize` of `0.01` (2 decimal places), `SOLUSDT` on Binance Futures USD-M strictly enforces a `stepSize` of `0.1` (1 decimal place). Placing orders with fractional quantities like `0.12` or `0.05` on SOL resulted in exchange rejection with error `-1111: Precision is over the maximum defined for this asset`.
  3. *Asian Session Auto-Pair Gate*: When `AUTO_PAIR_SELECTION=true`, background watchlist screening selected the highest scoring symbol with $|score| \ge 40$. During the Asian / Pre-London low-liquidity window (00:00 - 06:00 UTC / 07:00 - 13:00 WIB), rule BR-021 elevates the confluence threshold to $\ge 60$ ($RVOL \ge 1.3$). Switching the active WebSocket symbol and re-subscribing klines for candidates scoring between 40 and 59 caused unnecessary WebSocket reconnect churn and API overhead for setups that would immediately be vetoed or ignored.
  4. *Historical Backtest Max Drawdown Math*: `DBService.get_historical_strategy_performance()` computed max drawdown percentage by dividing cumulative drawdown by a static hardcoded `100.0` instead of the account's baseline equity, distorting historical performance reporting.
- **Decision**:
  1. Make `close_position_market()` bidirectionally tolerant:
     - If `side` is `'LONG'`, map to `'SELL'`. If `side` is `'SHORT'`, map to `'BUY'`.
     - If `side` is `'SELL'`, keep `'SELL'`. If `side` is `'BUY'`, keep `'BUY'`.
     This ensures idempotent, fail-safe behavior regardless of whether callers pass position sides (`LONG`/`SHORT`) or order sides (`BUY`/`SELL`).
  2. Decouple SOL and BNB precision in `round_quantity()`:
     - `SOLUSDT`: `round(max(qty, 0.1), 1)` (step 0.1, 1 decimal).
     - `BNBUSDT`: `round(max(qty, 0.01), 2)` (step 0.01, 2 decimals).
  3. Gate auto-pair switching during Asian Session on `actionable_setup_found=True`: candidate symbols must satisfy BR-021 requirements ($\ge 60$ confluence score and $RVOL \ge 1.3$) before initiating a live WebSocket symbol switch.
  4. Correct drawdown math in `DBService` to calculate percentage against true account equity baseline.
  5. Harmonize rule BR-002 daily drawdown limit to 4.0% across living documentation, `settings.py`, and `RiskService`.
- **Consequences**:
  - Completely eliminates Binance `-2022` ReduceOnly order rejections during emergency liquidation and position flattening.
  - Completely eliminates Binance `-1111` precision errors on SOL contracts.
  - Eliminates wasteful WebSocket stream switching during low-liquidity Asian sessions.
  - Guarantees 100% parameter harmonization and mathematical integrity across telemetry, risk, and backtesting.
- **Status**: Accepted.

### ADR-021: Cloud LLM Health Check TTL Caching, Binance Time Resilience & Idempotent Log Muting
- **Context**:
  Runtime diagnostic logs revealed:
  1. `Groq Cloud health check failed: ` appearing during high-frequency frontend polling (every 3 seconds), caused by repeated uncached outbound requests to `https://api.groq.com/openai/v1/models` timing out under 3.0s latency spikes.
  2. `Failed to synchronize Binance server time: Connection timeout` occurring during initial startup network latency.
  3. Alarming `Binance API error 400 on /fapi/v1/marginType: -4046 No need to change margin type` error log on startup despite margin type already being correctly configured as ISOLATED.
  4. Placeholder Discord webhook (`https://discord.com/api/webhooks/test/123`) triggering `HTTP 400: Value "test" is not snowflake` and uninformative 502 Bad Gateway responses on webhook test.
- **Decision**:
  1. **In-Memory TTL Caching on `OllamaClient.check_health()`**: Implement a 15-second TTL cache (`_health_cache_ttl = 15.0`) to shield cloud LLM endpoints from frequent UI polling loops, configure `User-Agent: TradeLocal/1.0`, and raise timeout to 5.0s with explicit exception formatting.
  2. **Startup Server Time Sync Retry**: Add a 2-retry loop with 5.0s timeout and 0.5s backoff in `BinanceFuturesClient.sync_server_time()`.
  3. **Idempotent Error Muting for -4046**: In `BinanceFuturesClient._request()`, mute `logger.error` when handling `/fapi/v1/marginType` code `-4046` and log as `logger.debug` instead.
  4. **Discord Webhook Diagnostics & Placeholder Disabling**: Record `last_error` in `DiscordNotifier` and return detailed upstream messages on test failure; disable placeholder webhook in default configuration.
- **Consequences**:
  - Eliminates upstream API spam and false timeout logs from cloud LLM health probes.
  - Hardens startup against transient international exchange network jitter.
  - Mutes cosmetic false-alarm error logs, keeping terminal output crystal clear.
  - Provides clear diagnostic feedback for Discord webhook misconfigurations.
### ADR-022: Stop Loss Floor Precision Harmonization & Risk Officer Retrospective Prompt De-biasing
- **Context**:
  Forensic audit of 56 consecutive trade deliberations over 48 hours revealed 0 open positions due to two systemic bottlenecks:
  1. **Floating-point rounding truncation**: `QuantStrategyAgent` computed the 1.5% stop loss floor (`BR-022`) via `price * 0.015` and rounded to 2 decimals. For BTC @ $81,762.70, this truncated $0.0005, producing an effective distance of 1.499999% which triggered a false-positive `HARD VETO (BR-022)` in `RiskVetoAgent` (24/56 cases, 42.9%).
  2. **Retrospective hallucination feedback loop**: Historical trade reflections noting "require 4-hour EMA crossover" and "require volatility-adjusted stop-loss buffer" were passed raw into the LLM Risk Officer prompt. Because the 15m candle evaluation prompt did not provide 4-hour EMA data or explicit ATR buffer flags, the LLM vetoed 31 valid setups in a row (31/56 cases, 55.4%). Because no trades opened, no winning reflections could be created, locking the council in a permanent deadlock.
- **Decision**:
  1. **Quant SL Floor Padding**: In `QuantStrategyAgent`, add safety padding (`min_sl_dist = max(safe_atr * 2.0, price * (self.min_sl_pct * 1.005))`) before tick rounding so post-rounding percentage distance strictly satisfies $\ge 0.0150$.
  2. **Risk Agent Epsilon Tolerance**: In `RiskVetoAgent`, add an epsilon margin of $1\times 10^{-5}$ (`sl_distance_pct < (self.min_sl_pct - 1e-5)`) when validating BR-022.
  3. **Context Injection & System Prompt De-biasing**:
     - `AgenticSwarmCoordinator` passes `quant_reasoning`, ATR-adjusted confirmation, and indicator confluence to `RiskVetoAgent.evaluate_trade()`.
     - The system prompt of `RiskVetoAgent` explicitly clarifies that technical and candle indicators (EMA200, SMC, ATR buffers) are already mathematically proven by `QuantStrategyAgent`. The Risk Officer evaluates portfolio safety (Drawdown, Sizing, R:R $\ge 2.0$, Capital Exposure, Macro Conflict) and must not invent unmeasured external timeframe hurdles (e.g. 4-hour EMA) outside the 15m evaluation scope.
- **Consequences**:
  - Eliminates sub-penny precision rejection of valid setups.
  - Breaks the retrospective hallucination feedback loop and restores normal trade execution.
  - Maintains strict capital protection and BR-022 safety guarantees.
- **Status**: Accepted.

### ADR-023: Alpha Tier Asset Priority, Sideways Short Hardening & Real Fill Price Synchronization (Iteration 51)
- **Context**: Comprehensive multi-pass forensic audit across 27 completed trades identified key causes of systemic performance decay:
  1. Asset Divergence Bleed: SOLUSDT holds a 75.0% Win Rate (+421.28 USDT net), while BTCUSDT (36.4% WR, -91.62 USDT) and ETHUSDT (33.3% WR, -82.31 USDT) eroded over 40% of the gains due to 15m order book chop.
  2. Auto-Pair Cannibalization: Screening sorted candidates purely by raw score, letting BTC lock the bot for 4-12 hours in chop, starving SOL from high-conviction entries.
  3. Sideways Short Trap: In `VOLATILE_SIDEWAYS` regimes, the bot initiated shorts above EMA200 against higher-timeframe trends, leading to instant wick stop-outs (Trades #36, #37, #39).
  4. Fill Price Distortion: Signal price rather than Binance executed fill price was recorded on market orders, distorting risk math.
  5. Reflection Feedback Contradiction: Post-trade auditor proposed tightening Stop Loss to 0.5%, poisoning subsequent LLM prompts against BR-022.
- **Decision**:
  1. Establish **Alpha Tier Priority** for `SOLUSDT` in `MarketScreener`: if SOL confluence $|score| \ge 40$, SOL is unconditionally promoted to `best_setup`. Secondary assets (`BTCUSDT`, `ETHUSDT`) require $|score| \ge 65$.
  2. Forbid SHORT positions in `VOLATILE_SIDEWAYS` regime at or above EMA200 unless RSI 15m $\ge 70.0$.
  3. Capture real exchange fill price (`avgPrice` / `cumQuote / executedQty`) in `ExecutionService` and adjust SL/TP to preserve exact risk brackets from true fill price.
  4. Add Output Sanitizer in `ReflectionAuditAgent` ensuring strategy adjustments cannot contradict BR-022 (SL >= 1.5%, Leverage <= 5x).
- **Consequences**:
  - Restores portfolio profitability by concentrating volume in high-alpha SOL.
  - Eliminates premature counter-trend shorts in consolidating regimes.
  - Guarantees 100% mathematical accuracy between exchange fills and SQLite trade records.
- **Status**: Accepted.

### ADR-024: Forensic Micro-Hardening, Secondary Hurdle Enforcement & Unicode Reflection Sanitization (Iteration 52)
- **Context**: Line-by-line post-Iteration 51 forensic verification across codebase and `data/tradelocal.db` uncovered 5 residual micro-gaps:
  1. `MarketScreener.screen_all()` applied a flat `40.0` (`60.0` Asian session) threshold to all assets instead of enforcing the `BR-024` secondary asset threshold (`>= 65.0`, or `>= 75.0` in Asian session) on `BTCUSDT` and `ETHUSDT`.
  2. `ReflectionAuditAgent.sanitize_strategy_adjustments()` did not normalize Unicode non-breaking hyphens (`\u2011`) emitted by Groq `openai/gpt-oss-120b`, did not filter external timeframe hallucinations (`"4-hour EMA"`), and was not invoked during `hydrate_from_db()`, allowing pre-patch reflection `#27` in `data/tradelocal.db` to remain un-sanitized.
  3. `AgenticSwarmCoordinator` did not include `rsi` in `setup_confluence`, causing `RiskVetoAgent` to unconditionally veto `VOLATILE_SIDEWAYS` shorts above EMA200 even when `RSI >= 70.0`.
  4. `api_routes.py` accessed `getattr(bot.data_fetcher, "latest_price", 0.0)` while `DataFetcher` lacked a `latest_price` property.
  5. `terminal-workspace.tsx` displayed `"Cross-Margin Safe (4% Max DD)"` instead of `"Isolated-Margin Safe (4% Max DD)"`.
- **Decision**:
  1. Enforce asset-tiered confluence hurdles in `MarketScreener.screen_all()`: Alpha Tier (`SOLUSDT`) $\ge 40.0$ ($\ge 60.0$ Asia) vs Secondary Tier (`BTCUSDT`, `ETHUSDT`, `BNBUSDT`) $\ge 65.0$ ($\ge 75.0$ Asia).
  2. Normalize Unicode dashes (`\u2011`, `\u2013`, `\u2014`, `\u2212`) to `-` in `ReflectionAuditAgent.sanitize_strategy_adjustments()`, block external timeframe filter hallucinations, apply sanitization on `hydrate_from_db()`, and sanitize existing records in `data/tradelocal.db`.
  3. Propagate `"rsi"` in `setup_confluence` from `AgenticSwarmCoordinator` to `RiskVetoAgent` and honor the `rsi >= 70.0` exception in `BR-024`.
  4. Add `@property def latest_price(self) -> float` to `DataFetcher`.
  5. Update the Risk Engine UI badge in `terminal-workspace.tsx` to `"Isolated-Margin Safe (4% Max DD)"`.
- **Consequences**:
  - 100% alignment between `docs/RULES.md`, `docs/ARCHITECTURE.md`, runtime execution, and SQLite state.
- **Status**: Accepted.

### ADR-025: TradeEngine Rebranding, AgentCouncilCoordinator Refactor & Codebase Pruning (Iteration 53)
- **Context**:
  As the platform evolved from a local-only Ollama prototype (`TradeLocal` / `AgenticSwarmCoordinator`) into a hybrid multi-tier institutional trading engine (Groq Cloud LPU `openai/gpt-oss-120b` + Ollama failover, native Binance Futures WebSocket + Algo Order engine), the `"Local"` and `"Swarm"` terminology became outdated and cluttered across UI components, API contracts, internal classes, and Discord telemetry. Additionally, the repository accumulated 10 one-off diagnostic scripts in `scripts/`, 13 empty template directories, a dead `purge_corrupted_pnl_snapshots()` method in `DBService`, duplicated SQLite fallback position hydration logic in `api_routes.py`, and hardcoded static cohesion/conviction numbers (`92% COHESION`, `88%` conviction) in the frontend `AgentCouncil` component.
- **Decision**:
  1. **Brand & Terminology Unification (`TradeEngine` & `AI Trading Council`)**:
     - Rebrand application across backend (`FastAPI`, `run.py`, `DiscordNotifier`, `DiscordInteractiveBot`, `LLMClient` User-Agent `TradeEngine/1.0`), frontend (`TRADEENGINE` navbar, `Autonomous AI Trading Council`, `Engine Telemetry`), Docker/CI configs, and OpenAPI specifications.
     - Decommission legacy Ollama code (`_call_ollama`, `http://127.0.0.1:11434`, `OLLAMA_*` env vars) and rename `ollama_client.py` $\rightarrow$ `llm_client.py` (`LLMClient`), `bot.ollama_client` $\rightarrow$ `bot.llm_client`, and `test_ollama_client.py` $\rightarrow$ `test_llm_client.py`.
     - Rename `AgenticSwarmCoordinator` $\rightarrow$ `AgentCouncilCoordinator`, `get_swarm_status()` $\rightarrow$ `get_council_status()`, `AgentSwarmStatusResponse` $\rightarrow$ `AgentCouncilStatusResponse`, and `TradingBot.swarm_coordinator` $\rightarrow$ `TradingBot.council_coordinator` while maintaining backward-compatible aliases (`AgenticSwarmCoordinator = AgentCouncilCoordinator`, `get_swarm_status = get_council_status`, `@property def swarm_coordinator`).
     - Update default `AI_MODE` to `"agentic"` and default SQLite database path to `data/tradeengine.db` (with automatic seamless fallback to `data/tradelocal.db` if needed) and replace launcher scripts with `start_tradeengine.ps1/.bat` and `stop_tradeengine.ps1/.bat`.
  2. **Backend & Frontend Code Improvements**:
     - Extract duplicated 25-line SQLite fallback position hydration logic in `src/backend/routes/api_routes.py` into `_build_fallback_position(t, bot)`.
     - Remove dead `DBService.purge_corrupted_pnl_snapshots()` method.
     - Remove hardcoded `(92% COHESION)` / `(95% COHESION)` strings and static per-agent conviction numbers from `src/frontend/src/components/agent-council.tsx`, and replace fake initial agent stances in `src/frontend/src/app/page.tsx` with clean `IDLE` / `STANDBY` state prior to API/WebSocket hydration.
  3. **Repository Pruning & Test Module Naming**:
     - Remove 10 obsolete one-off scripts in `scripts/` (retaining `scripts/deep_bot_audit.py` and `scripts/secret_scan.py`), delete `.coverage`, and remove 13 unused empty directory trees.
     - Rename `tests/unit/test_iteration*.py` files to domain-descriptive test module names (`test_watchlist_and_commission_settlement.py`, `test_exchange_precision_and_webhook_security.py`, `test_health_cache_and_time_sync.py`, `test_sl_floor_and_risk_debiasing.py`, `test_alpha_tier_and_reflection_sanitizer.py`, `test_secondary_hurdle_and_unicode_guard.py`).
- **Consequences**:
  - Clean, cohesive `TradeEngine` brand and `AgentCouncilCoordinator` architecture with 100% backward compatibility and zero test regressions (`190/190` passing).
  - Leaner repository tree and truthful real-time UI telemetry.
- **Status**: Accepted.

### ADR-026: Daily PnL Baseline Integrity, Authenticated Zero-Fallback & Global Pytest DB Isolation (Iteration 54)
- **Context**:
  1. *Binance Client Fake-Balance Fallbacks*: `BinanceFuturesClient.get_account_summary()`, `get_account_equity()`, `get_available_balance()`, and `get_wallet_balance()` (`src/backend/services/binance_client.py:303-431`) returned a synthetic default value `default_val = 1000.0` whenever `/fapi/v2/account` raised a network exception, returned an empty response, or encountered a rate-limit ban if `last_known_equity == 0.0`. This fallback was mistakenly active even when `bool(self.api_key)` was `True` (authenticated Testnet or Live environment).
  2. *Pytest Cross-Contamination of Production Database*: `tests/unit/test_trailing_stop_and_reconciliation.py` and `tests/integration/test_api_endpoints.py` instantiated `TradingBot(config=Config())` without session-level `DB_PATH` isolation. Because `DBService._resolve_path` defaulted to `data/tradeengine.db` when `db_path=None`, running `pytest` caused `await bot.stop()` and `/api/v1/status` invocations to call `RiskService.update_equity_metrics()`. During test execution, unauthenticated or mock client fallbacks recorded 36 synthetic snapshots with `total_equity = 1000.0` into production `data/tradeengine.db`.
  3. *Day Start Baseline Poisoning & PnL Distortion*: On `2026-10-27`, `DBService.get_day_start_equity()` selected the first row recorded after UTC midnight (`id=67749`, `total_equity = 1000.0`). With real Binance account equity at `$3,534.91` (`$3,542.33` with unrealized profit from active Trade #40 `SOLUSDT LONG`), `RiskService` calculated `daily_pnl = live_equity - day_start_equity = $3,542.33 - $1,000.00 = +$2,542.33` (~+$2.54K), completely distorting the true intraday gain of `+$7.42`.
  4. *Risk Model Invariant (Option 3)*: The operator reaffirmed Option 3: maintain strict 5x max leverage (`BR-022`) and $35.00 dollar risk ceiling (`BR-023`) unchanged while eliminating phantom equity distortion.
- **Decision**:
  1. **Authenticated Zero-Fallback Guarantee**:
     - In `BinanceFuturesClient`, restrict synthetic paper constants (`1000.0`, `10000.0`) strictly to unauthenticated paper/mock mode (`not self.api_key`).
     - When `bool(self.api_key) == True`, network drops, empty responses, or exchange rate-limit bans MUST return cached `self.last_known_*` values, or `0.0` if never fetched. Under no circumstances may authenticated clients emit imaginary funds.
  2. **Artifact-Aware Baseline Queries & Self-Healing Sanitization**:
     - Enhance `DBService.get_day_start_equity(reference_equity: float = 0.0)` and `get_day_peak_equity(reference_equity: float = 0.0)`: when `reference_equity > 0`, detect synthetic fallback constants (`1000.0`, `10000.0`) where divergence exceeds 35% (`abs(reference_equity - val) / val > 0.35`). Filter out artifact rows while preserving legitimate accounts operating near $1,000 equity (divergence $\le 35\%$).
     - In `RiskService.update_equity_metrics()`: auto-recalibrate in-memory `day_start_equity` and `day_peak_equity` if poisoned by artifact constants, and invoke `DBService.sanitize_corrupted_pnl_snapshots(live_equity)` upon detecting divergence to purge synthetic rows and recalculate tainted `daily_pnl` rows.
  3. **Global Session-Level Pytest Database Isolation**:
     - In `tests/conftest.py`, unconditionally set `os.environ["DB_PATH"]` at root import time pointing to an isolated temporary SQLite database (`pytest_isolated.db`), automatically unlinked on test session finish.
     - Ensure `DBService._resolve_path(None)` honors `os.getenv("DB_PATH")`.
     - In `tests/integration/test_api_endpoints.py`, mock `record_pnl_snapshot` and isolate risk service state, guaranteeing zero test writes to `data/tradeengine.db` or `data/tradelocal.db`.
  4. **Preservation of Core Risk Controls**:
     - Retain `BR-022` (Strict 5x leverage ceiling, 1.5% min stop-loss floor) and `BR-023` ($35.00 dollar risk cap) without alteration.
- **Consequences**:
  - Restores mathematically truthful intraday PnL reporting (`+$7.42`) across all UI cards, Discord telemetry, and `/api/v1/status`.
  - Eliminates test suite state leakage into production database permanently.
  - Guarantees backward compatibility with existing OpenAPI 3.1 schemas without altering API endpoints.
- **Status**: Accepted.

### 4.27 ADR-027: Binance REST Rate-Limit Storm Elimination, Unified Account-Wide Cache, Atomic Ban-Safe Exit Settlement & Sanitized File Telemetry (Iteration 55 Hotfix)
- **Context**:
  On `2026-10-28`, TradeEngine experienced **70 consecutive Binance Futures REST API HTTP 418/429 (`-1003`) IP ban stretches** between `02:59 UTC` (`09:59 WIB`) and `11:13 UTC` (`18:13 WIB`), while Groq Cloud LPU (`openai/gpt-oss-120b` / `20b`) operated cleanly with 0 rate limits (3 council deliberations + 2 post-trade reflections succeeded).
  Forensic investigation identified five intersecting defects that caused and prolonged the rate-limit storm:
  1. *Symbol-Bypassed Position Cache (30 Signed Calls/Min)*: `DataFetcher` emits a WebSocket `kline_update` every `2.0s`, invoking `TradingBot._check_active_positions(symbol="SOLUSDT")` $\rightarrow$ `get_open_positions("SOLUSDT")`. Because `get_open_positions(symbol)` only inspected `_positions_cache` when `symbol is None`, passing `symbol="SOLUSDT"` bypassed the cache 100% of the time, unleashing ~38–45 signed REST calls/min across the bot, UI polling, and RiskService.
  2. *Mid-Ban Automatic Signed Probing (`probe_circuit_breaker`)*: While `is_banned()` was `True`, `get_open_positions()` automatically invoked `probe_circuit_breaker()` every 60s, dispatching signed `GET /fapi/v2/positionRisk` requests *before* `banned_until` expired. This repeatedly renewed CloudFront/Binance WAF IP penalties and immediately unleashed the 2.0s uncached flood within 3 seconds whenever 1 probe returned `200 OK`.
  3. *2.0s `pnl_snapshots` Write Storm & Balance Triple-Tap*: When `client.is_banned()` was `True`, `RiskService.update_equity_metrics()` skipped updating `self.last_update_time`, leaving `should_query = True` on every 2.0s WebSocket tick and inserting 4,874 redundant `pnl_snapshots` rows into SQLite in a single day. Furthermore, `_fetch_exchange_balances()` fell through to redundant `get_account_balance()` + `get_open_positions()` calls whenever `get_account_summary()` returned `0.0` on an error or ban.
  4. *Non-Atomic Software Trade Exit During Ban (`Trade #42` $\rightarrow$ `Trade #43` Phantom Split)*: At `10:59:38 UTC`, `Trade #42` (`SOLUSDT LONG 17.4`) reached its 6.0h Stagnation Profit Exit while `is_banned()` was `True`. `close_position_market()` raised a rate-limit ban error (which was logged and caught), leaving the `17.4 SOL` position OPEN on Binance. However, `bot.py` proceeded to call `record_trade_exit(trade_id=42, realized_pnl=16.53, commission=0.0)`. 63s later (`11:00:41 UTC`), the still-open exchange position was auto-adopted by the bot as a new phantom `Trade #43`.
  5. *Missing Root Rotating File Logger*: `setup_logger()` only attached a `StreamHandler(sys.stdout)` to `"TradeEngineServer"`, leaving `data/bot.log` frozen and un-updated since `2026-09-08`.
- **Decision**:
  1. **Unified Account-Wide Position & Account Summary TTL Cache + Async Pacer**:
     - `BinanceFuturesClient.get_open_positions(symbol=None)` MUST always populate and read from a single account-wide `/fapi/v2/positionRisk` (`params={}`) cache with a `30.0s` TTL (`_positions_cache` and `_positions_cache_time`). Specific symbol queries filter the in-memory cache, eliminating per-symbol cache bypasses.
     - `get_account_summary()` MUST enforce an in-memory `15.0s` TTL cache.
     - Both caches MUST be invalidated immediately via `invalidate_positions_cache()` upon `create_order`, `create_algo_order`, `cancel_all_open_orders`, and `cancel_all_algo_orders`.
     - `_request()` MUST enforce a loop-safe `0.20s` minimum inter-request spacing pacer (`_last_request_time`) to prevent concurrent micro-bursts across coroutines.
  2. **Strict Circuit-Breaker Cooldown Respect (Zero Automatic Mid-Ban Probing)**:
     - Automatic `probe_circuit_breaker()` invocations inside `get_open_positions()` during active bans are strictly forbidden. Automatic trading/telemetry loops must wait until `time.time() >= self.banned_until` expires naturally.
     - `probe_circuit_breaker()` is restricted exclusively to explicit operator-triggered recovery (`POST /api/v1/bot/reset-circuit-breaker?probe=true`) and targeted unit tests, parsing `banned until (\d+)` timestamps if an operator probe receives HTTP 418/429.
  3. **Ban-Resilient Snapshot Throttling & Single-Call Balance Guard**:
     - `RiskService.update_equity_metrics()` MUST throttle `record_pnl_snapshot` persistence via an explicit snapshot timestamp (`_last_snapshot_time`, minimum `update_interval_sec` = `60.0s` unless `force=True`), preventing 2.0s SQLite snapshot floods during active bans.
     - `_fetch_exchange_balances()` MUST NOT fall back to `get_account_balance()` + `get_open_positions()` when `get_account_summary()` returns a dictionary response or when `client.is_banned()` is `True`.
  4. **Atomic Exchange-First Software Trade Settlement**:
     - In `TradingBot._check_active_positions()`, whenever `execute_exchange_close` is `True` and authenticated (`bool(self.binance_client.api_key)` is `True`), software exits (Stagnation, Trailing Stop, Breakeven, Mark-Price SL/TP backup) MUST be deferred (`continue` without popping `active_trade_peaks`, cancelling protective Algo SL/TP orders, or calling `record_trade_exit`) if `client.is_banned()` is `True` or if `close_position_market()` raises any exception other than `-2022` / `ReduceOnly` (which confirms the position is already closed on the exchange).
  5. **Idempotent Root Rotating File Telemetry & LLM Health Cache Tuning**:
     - `setup_logger()` MUST attach an idempotent `RotatingFileHandler("data/bot.log", maxBytes=5_242_880, backupCount=3, encoding="utf-8")` wrapped in `SanitizedFormatter` on the root logger (skipped automatically under `pytest`), ensuring all `TradeEngine.*` module logs persist cleanly to disk with zero credential leakage.
     - `OllamaClient._health_cache_ttl` is extended from `15.0s` to `60.0s` (honoring `force=True`).
  6. **Preservation of Core Risk Controls**:
     - Retain `BR-022` (Strict 5x max leverage ceiling, 1.5% min stop-loss floor) and `BR-023` ($35.00 absolute dollar risk cap) completely unchanged.
- **Consequences**:
  - Outbound Binance REST request volume drops >95% from ~40–45 signed calls/min to ~3–4 signed calls/min during active monitoring.
  - Complete elimination of mid-ban IP penalty extensions and 2.0s SQLite snapshot write floods (saving >4,800 redundant DB writes per day).
  - Total prevention of phantom split trades (`Trade #42` $\rightarrow$ `Trade #43`); software exits settle atomically only when confirmed on the exchange.
  - Reliable, persistent, rotated, and sanitized disk telemetry in `data/bot.log` with zero credential leakage.
- **Status**: Accepted.

### 4.28 ADR-028: Asymmetric Payoff Restoration via Adaptive Holding Runway, 0.5R Breakeven Ratchet & Active Adverse Invalidation (Iteration 56)
- **Context**:
  Forensic analysis of empirical trading performance (`data/tradeengine.db` Trades #36 through #44) revealed a severe structural asymmetry that inverted the trading engine's mathematical expectancy:
  1. *Premature Stagnation Profit Exit (Cutting Winners Short)*: `MAX_HOLDING_HOURS = 6.0` combined with `STAGNATION_MIN_PROFIT_R = 0.1` prematurely closed winning trades (Trades #40, #41, #44) as soon as 6 hours elapsed with minimal gains (+0.57% - +0.63%, averaging only `+$13.40` or ~0.38R). While 15m crypto swings require 12–36 hours to mature toward the planned +3.0% (+2.0R, +$70.00) Take Profit target, the bot systematically capped profits at tiny crumbs.
  2. *Asymmetric Loss Bleeding (Letting Losers Run)*: Stagnation exit *only* evaluated positions in positive floating profit (`r_mult >= 0.1`). If a trade drifted into negative territory, it was not closed at 6 hours and was permitted to linger up to 12.0 hours (`MAX_ABSOLUTE_HOLDING_HOURS`) until hitting the full 1.5% Stop Loss floor (`-$35.00` to `-$56.00`).
  3. *Excessively High Breakeven Hurdle*: `BREAKEVEN_R_MULT` was set to `1.0R` (+1.50% gain, +$35.00), preventing the Stop Loss from ratcheting to breakeven when trades reached +0.5R to +0.8R. When the market reversed from moderate profits, trades degraded into full -1.0R losses.
  4. *Inverted Payoff Expectancy*: Average real win was `+$13.40` while average real loss was `-$35.00` (Win/Loss ratio: `0.38 : 1`). One single loss required 2.6 to 3 consecutive wins just to break even, requiring an unrealistic `> 72.3%` win rate to survive.
- **Decision**:
  1. **Early 0.5R Breakeven Ratchet (`BREAKEVEN_R_MULT = 0.5`)**:
     - When mark price gains reach $\ge 0.5R$ (+0.75% price gain on standard 1.5% SL floor, ~$17.50 on $35 risk budget), `TradingBot._check_active_positions()` ratchets `stop_loss` to `entry_price \pm fee_buffer` (`max(entry_price * 0.0008, safe_atr * 0.08)`).
     - Persists the new stop loss to SQLite and updates on-exchange protective `STOP_MARKET` algo orders. Eliminates the degradation of winning trades into net losses.
  2. **Holding Runway Expansion & 0.75R Stagnation Harvest Floor**:
     - Extend soft holding runway from 6.0h to `10.0h` (`MAX_HOLDING_HOURS = 10.0`) for standard pairs (`BTCUSDT`, `SOLUSDT`), and from 3.0h to `6.0h` for `ETHUSDT` (`MAX_HOLDING_HOURS_ETH = 6.0`).
     - Raise soft profit harvest floor from `0.1R` to `0.75R` (`STAGNATION_MIN_PROFIT_R = 0.75`, ~$26.25 on $35 risk budget).
     - Grants positions runway to reach full 2.0R Take Profit ($70.00) without being choked at hour 6.
  3. **Active Adverse Invalidation Exit (`ADVERSE_STAGNATION_HOURS = 4.0h`, `ADVERSE_STAGNATION_MAX_LOSS_R = -0.40`)**:
     - When a trade remains underwater for $\ge 4.0$ hours and drawdown reaches $\le -0.40R$ (~$14.00 loss on $35 risk), the engine triggers an early invalidation exit (`ADVERSE STAGNATION EXIT 🛡️`), cutting losses before they can bleed into full -1.5% Stop Loss hits.
     - Strictly gated to `elapsed_hours >= 4.0h` to prevent cutting normal entry candle pullbacks.
  4. **Hard Absolute Timeout Gate (`MAX_ABSOLUTE_HOLDING_HOURS = 16.0h`)**:
     - Extended from 12.0h to 16.0h to grant sufficient runway for swing maturation.
  5. **Preservation of Core Risk Controls**:
     - Retain `BR-022` (Strict 5x max leverage ceiling, 1.5% min stop-loss floor) and `BR-023` ($35.00 absolute dollar risk cap) completely unchanged.
- **Consequences**:
  - Transforms mathematical payoff: average win increases from ~$13 to $26-$70, while average adverse loss is capped around ~$14.
  - Break-even win rate requirement drops dramatically from `72.3%` to `~35% - 40%`.
  - Zero schema breaking changes to OpenAPI or database tables.
- **Status**: Accepted.

### 4.29 ADR-029: Zero-REST Watchlist Market Screener via In-Memory Shared Buffer & Combined WebSocket Streams (Iteration 57)
- **Context**:
  - Live execution telemetry on `2026-10-29` identified recurring Binance Futures IP rate limit bans (`HTTP 418/429`, code `-1003`).
  - Forensic investigation traced the bans to `MarketScreener.screen_all()`, which dispatched parallel `asyncio.gather(*tasks)` calls to `client.get_klines(symbol, limit=200)` via HTTP REST every 5 minutes for all watchlist symbols (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`).
  - On `testnet.binancefuture.com` (and across shared residential CGNAT IP addresses), connection timeouts and rapid 200-candle REST bursts frequently triggered Akamai/Cloudflare WAF rate limits.
  - Furthermore, frontend polling from Next.js (`/api/v1/screening/status` every 10s) threatened to amplify screening execution if not strictly cached.
- **Decision**:
  1. **Combined Multi-Stream Watchlist Streaming (`DataFetcher`)**:
     - `DataFetcher` connects to Binance's combined stream endpoint:
       `wss://fstream.binance.com/stream?streams={s1}@kline_{interval}/{s2}@kline_{interval}/...` (or testnet equivalent `stream.binancefuture.com/stream?streams=...`).
     - Parses both combined-stream (`payload["data"]["k"]`) and legacy single-stream (`payload["k"]`) envelopes transparently.
     - Maintains in-memory candle buffers for all watchlist symbols in `self.candle_buffers: Dict[str, List[Dict[str, Any]]]`, exposing `get_candle_buffer(symbol: str) -> List[Dict[str, Any]]`.
     - Preserves `self.klines_buffer` and throttled `kline_update` event emission for the active trading symbol (`self.symbol`).
  2. **In-Memory Zero-REST Market Screener (`MarketScreener`)**:
     - `MarketScreener` accepts `data_fetcher: Optional[DataFetcher] = None`.
     - When screening any symbol, it reads candles directly from `data_fetcher.get_candle_buffer(symbol)` or its local `candle_store`.
     - When in-memory candles are available ($\ge 30$), technical features (EMA200, RSI14, ATR14, RVOL, SMC) are computed **entirely in memory with zero HTTP REST calls**.
  3. **Sequential Paced Seeding & Rate-Limit Shielding**:
     - If initial cold-start seeding is required when buffers are empty, symbols are queried sequentially with `_pace_outbound_request()` pacing, completely eradicating parallel `asyncio.gather` bursts.
     - If `client.is_banned()` is `True` or a connection timeout occurs, the screener gracefully returns the last known report or a synthesized baseline without raising 429 exceptions.
  4. **60-Second Report Cache TTL**:
     - `MarketScreener.screen_all()` caches results in `self.latest_report` for at least `60.0s`, shielding the engine against frontend polling amplification.
- **Consequences**:
  - Outbound HTTP REST calls from market screening are reduced from **~48–96 heavy 200-candle calls/hour to ZERO** during steady-state operation.
  - Eliminates Binance Testnet connection timeouts and IP rate-limit bans caused by screener bursts.
  - 100% backward-compatible with existing unit tests and frontend contracts.
- **Status**: Accepted.

### 4.30 ADR-030: Dual-Exchange Adapter Architecture & Hyperliquid Layer 1 DEX Integration via Cryptographic Agent Wallets (Iteration 58)
- **Context**:
  The trading bot frequently encountered Binance Testnet rate-limit bans (HTTP 418/429) due to shared residential CGNAT public IP egress (`182.2.73.40`) in Central Java, Indonesia. Binance IP bans are network-level (per IP address rather than per account), causing single-call queries to fail repeatedly during penalties.
- **Decision**:
  Implement a clean **Exchange Adapter Pattern** with native support for **Hyperliquid Perpetual DEX**:
  1. **Exchange Adapter Interface Parity (`src/backend/services/hyperliquid_client.py`)**:
     - `HyperliquidClient` mirrors the identical async contract of `BinanceFuturesClient`: `get_account_summary()`, `get_open_positions()`, `create_order()`, `close_position_market()`, `cancel_all_open_orders()`, `set_leverage()`, `round_price()`, `round_qty()`, and `is_banned() == False`.
     - Completely decouples the exchange layer from core bot services (`TradingBot`, `ExecutionService`, `RiskService`, `MarketScreener`, and `AgentCouncilCoordinator`), ensuring zero disruption to AI Council deliberations or risk calculations (`BR-022`, `BR-023`, `TR-033`).
  2. **1-Click Local Cryptographic Keypair Generation (`scripts/generate_hyperliquid_wallet.py`)**:
     - Generates an offline 32-byte EVM private keypair and public address via `eth_account.Account.create()`.
     - Automatically writes `HYPERLIQUID_WALLET_ADDRESS` and `HYPERLIQUID_PRIVATE_KEY` to `.env`. Eliminates the need for browser extensions or manual Web3 setup.
  3. **Dual Network & Paper Simulator Support**:
     - `HYPERLIQUID_TESTNET=true`: Directly connects to `constants.TESTNET_API_URL` (`app.hyperliquid-testnet.xyz`).
     - `HYPERLIQUID_PAPER_TRADING=true`: Hermetic local paper simulation mode tracking simulated balance and positions in SQLite while reading live mark prices from Hyperliquid WebSockets/Info API.
  4. **Dynamic Exchange Routing (`BR-025`)**:
     - `TradingBot` inspects `EXCHANGE_PROVIDER` (`binance` | `hyperliquid`) at startup and binds the matching client adapter.
- **Consequences**:
  - Permanently eliminates exchange IP rate-limit bans (`HTTP 418`).
  - Enables seamless paper trading and live testnet verification with zero gas fees on L1.
  - Zero private key leakage guaranteed by `AR-025` log sanitization.
- **Status**: Accepted.

### 4.32 ADR-032: eTrade Brand Unification, Brand SSOT Refactor & Repository Hygiene Pruning (Iteration 63)
- **Context**:
  Following partial Iteration 53 rebranding (`ADR-025`), active references remained split between `TradeLocal` (`.agents/`, `swarm_knowledge_base.md`, `package-lock.json`, `deep_bot_audit.py`) and `TradeEngine` (28 hardcoded strings in `discord_notifier.py`, 11 in `run.py`, `main.py`, `bot.py`, `api_routes.py`, `llm_client.py`, Docker/CI, and active docs), alongside 9 unused CSS utility classes in `globals.css`, dead Hyperliquid/Discord Bot env vars in `.env.example`, a broken `curl` healthcheck in `docker-compose.yml`, and CI branch triggers missing `master`.
- **Decision**:
  1. **Brand Single Source of Truth (`settings.py`)**: Define `APP_NAME = "eTrade"`, `APP_SLUG = "etrade"`, `APP_TAGLINE`, `APP_VERSION`, and `DEFAULT_DB_FILENAME = "etrade.db"` in `src/backend/config/settings.py` and import them across all backend modules, `run.py`, `deep_bot_audit.py`, and tests.
  2. **Safe SQLite Migration**: Back up `data/tradeengine.db` to `data/backups/tradeengine_pre_etrade_migration.db` via `sqlite3.Connection.backup()`, migrate to `data/etrade.db`, and add a non-destructive legacy DB warning guard in `DBService._resolve_path()`.
  3. **Frontend & Infra Hygiene**: Update `layout.tsx`, `navbar.tsx` (`ETRADE`, removing stale `v3.5`), `package.json`/`package-lock.json` (`etrade-frontend`), add `src/frontend/src/app/icon.svg`, prune 9 unused classes in `globals.css`, replace launchers with `start_etrade.ps1`/`stop_etrade.ps1`, fix `docker-compose.yml` Python probe healthcheck, add `master` to `.github/workflows/ci.yml`, and rename `.agents/skills/01-etrade-orchestrator/`.
- **Consequences**:
  - Single cohesive `eTrade` brand with zero changes to trading/risk invariants (`BR-002`–`BR-024`) and full preservation of historical ADRs/archives.
- **Status**: Accepted.

---

## 5. Security & Network Architecture
- **Zero-Trust Localhost Binding**: All services (`127.0.0.1`) reject public exposure.
- **Sanitized Logging**: Credential scrubber redacts API keys, secret hashes, and tokens from all log outputs. Webhook URLs masked in public responses.
- **Emergency Panic Endpoint**: `POST /api/v1/panic` terminates all pending regular and algo orders and issues market close orders for open positions within 500ms.

---

## 6. Changelog
| Date | Author | Description |
|------|--------|-------------|
| 2026-09-07 | Software Architect | Initial formal architecture blueprint for TradeLocal |
| 2026-09-07 | Software Architect | Added Discord Webhook Notifier (Section 3.4) and ADR-004 |
| 2026-09-05 | Software Architect | Added ADR-005: Candle-close evaluation gate and SMC feature extraction |
| 2026-09-07 | Software Architect | Added ADR-006 (Mathematical RR Clamping) and ADR-007 (London Session Multi-Asset Screener) |
| 2026-09-08 | Software Architect | Added ADR-008 (Binance Algo Order Migration -4120) and ADR-009 (Position Self-Healing & Discord Telemetry) |
| 2026-09-08 | Software Architect | Added ADR-010 (True Margin-Isolated Equity Accounting & UTC Midnight Baseline Engine) |
| 2026-09-08 | Software Architect | Added ADR-011 (Unconditional Algo Order Purge, User Trades Reconciliation & Boundary-Safe Telemetry) |
| 2026-09-08 | Software Architect | Added ADR-012 (VPS Cloud Deployment Strategy & Multi-Provider LLM Architecture: Ollama vs Groq LPU) |
| 2026-09-08 | Software Architect | Added ADR-013 (Groq Cloud Model Catalog Migration & Multi-Tier Cloud Fallback: openai/gpt-oss-120b & 20b) |
| 2026-09-09 | Software Architect | Added ADR-014 (Closed-Loop Dual-Horizon Retrospective Memory Ingestion Protocol & Groq Hardening) |
| 2026-09-09 | Software Architect | Added ADR-015 (Dynamic Capital-Aware Auto-Pair Selection with Zero Groq Token Overhead) |
| 2026-09-09 | Software Architect | Added ADR-016 (Dynamic 2-Stage Profit Protection & True Chronological UserTrades Reconciliation) |
| 2026-09-09 | Software Architect & Swarm | Added ADR-017 (Dynamic Capital-Tiered Risk Sizing & Adaptive Safe Leverage Anti-Liquidation Protocol) |
| 2026-09-09 | Chief Swarm Orchestrator | Added ADR-018 (Mandatory Post-Trade Cooldown, Consecutive Loss Circuit Breaker & Anti-Exhaustion Architecture) |
| 2026-09-10 | Chief Swarm Orchestrator | Triple-pass anomaly remediation: Cleaned stray files, added pytest.ini, fixed ESLint 8 compatibility, synchronized schemas & openapi.yaml, patched JSON error parsing and background task GC |
| 2026-09-29 | Software Architect | Added ADR-019: Asymmetric Payoff Restoration, Strict 5x Leverage Hard-Capping & Absolute Dollar Risk Defense ($35 Cap, 1.5% Min SL, 1.8R Trailing) |
| 2026-09-03 | Software Architect | Added ADR-020: Robust Exchange Execution Direction, Precision Step Size Harmonization & Asian Session Auto-Pair Gate (Iteration 48 11-Point Forensic Remediation) |
| 2026-10-07 | Chief Swarm Orchestrator | Added ADR-021: Cloud LLM Health Check TTL Caching, Binance Time Resilience & Idempotent Log Muting (Iteration 49 Runtime Remediation) |
| 2026-10-09 | Software Architect & CSO | Added ADR-022: Stop Loss Floor Precision Harmonization & Risk Officer Retrospective Prompt De-biasing (Iteration 50 Forensic Remediation) |
| 2026-10-09 | Software Architect & CSO | Added ADR-023: Alpha Tier Asset Priority, Sideways Short Hardening & Real Fill Price Synchronization (Iteration 51 Comprehensive Forensic Remediation) |
| 2026-10-27 | Software Architect & CSO | Added ADR-024: Forensic Micro-Hardening, Secondary Hurdle Enforcement & Unicode Reflection Sanitization (Iteration 52 Forensic Remediation) |
| 2026-10-27 | Software Architect & CSO | Added ADR-025: TradeEngine Rebranding, AgentCouncilCoordinator Refactor, Position Hydration Deduplication & Codebase Pruning (Iteration 53) |
| 2026-10-28 | Software Architect & CSO | Added ADR-026: Daily PnL Baseline Integrity, Authenticated Zero-Fallback & Global Pytest DB Isolation (Iteration 54 Hotfix) |
| 2026-10-28 | Software Architect & CSO | Added ADR-027: Binance REST Rate-Limit Storm Elimination, Unified Account-Wide Cache, Atomic Ban-Safe Exit Settlement & Sanitized File Telemetry (Iteration 55 Hotfix) |
| 2026-10-29 | Software Architect & CSO | Added ADR-028: Asymmetric Payoff Restoration via Adaptive Holding Runway, 0.5R Breakeven Ratchet & Active Adverse Invalidation (Iteration 56) |
| 2026-10-29 | Software Architect & CSO | Added ADR-029: Zero-REST Watchlist Market Screener via In-Memory Shared Buffer & Combined WebSocket Streams (Iteration 57) |
| 2026-10-30 | Software Architect & CSO | Added ADR-030: Dual-Exchange Adapter Architecture & Hyperliquid Layer 1 DEX Integration via Cryptographic Agent Wallets (Iteration 58) |
| 2026-12-01 | TradeLocal Orchestrator & Quant Engineer | Iteration 61: Pruned Hyperliquid & Discord Interactive Bot (Binance USD-M Futures sole focus); extracted `src/backend/utils/indicators.py` and `ExecutionService.settle_and_record_exit()`; upgraded to Hybrid 1-LLM-call Council; added `BacktestService` 15m OHLCV simulator; modularized Next.js 15 workspace tabs + WS-first polling hook (`use-trading-stream.ts`). |
| 2026-12-05 | eTrade Orchestrator | Iteration 63: Added ADR-032 (eTrade Brand Unification, Brand SSOT in `settings.py`, `data/etrade.db` migration, and `/ponytail` hygiene pruning across frontend, Docker, CI, launchers, and `.agents/`). |
