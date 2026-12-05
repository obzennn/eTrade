# Product Requirements Document (PRD) — eTrade
> **Document Status**: Active / Living Document  
> **Document Owner**: Business Analyst  
> **Target System**: Binance Futures USDⓈ-M (Zero-Trust Autonomous Trading Engine)  
> **AI Architecture**: Autonomous Multi-Agent Trading Council (Groq Cloud LPU + Deterministic Algorithmic Fallback)  

---

## 1. Executive Summary & Vision
**eTrade** is an enterprise-grade, high-performance automated algorithmic trading platform designed for cryptocurrency futures (specifically Binance Futures USDⓈ-M, starting with BTCUSDT, ETHUSDT, SOLUSDT). 

Departing from traditional monolithic trading bots and basic single-LLM filters, eTrade implements an **Autonomous Multi-Agent AI Trading Council**. The system utilizes specialized LLM agents (powered by Groq Cloud LPU `openai/gpt-oss-120b` / `20b` with automatic deterministic algorithmic fallback) to coordinate market regime classification, quantitative signal synthesis, institutional risk veto, dynamic order execution, and post-trade reflection.

## 2. Target Users & Problem Statement
- **Persona**: Quantitative Crypto Trader / Engineer operating a personal, high-performance laptop environment.
- **Problems Solved**:
  - **Zero Cloud API Reliance & Zero Running Costs**: Eliminates monthly API tokens and latency fluctuations to cloud providers (Anthropic, OpenAI, OpenRouter).
  - **Zero Data Leakage**: Sensitive portfolio balances, stop loss locations, and trading heuristics remain 100% private on localhost.
  - **Decoupled Agentic Intelligence**: Replaces rigid single-condition heuristics with a collaborative multi-agent council (Analyst, Strategist, Risk Gatekeeper, Execution Sniper, and Memory Auditor).
  - **Protection against High-Frequency Fee Decay**: Incorporates lessons learned from TradeFlow (M5/M15 fee erosion vs H4/H1 trend alignment) with strictly enforced 1:2 Risk-to-Reward rules and ATR-based volatility sizing.

## 3. High-Level System Features (MoSCoW)
- **Must Have (MVP)**:
  - Asynchronous Binance Futures USDⓈ-M WebSocket and REST client (`testnet` & live safety switch).
  - Event-Driven Architecture (EDA) via Python `asyncio` EventBus.
  - Local AI Swarm Provider (OpenAI-compatible async client pointing to http://127.0.0.1:11434 / Ollama).
  - 5-Agent Council:
    1. MacroSentimentAgent: Analyzes market regime (BULLISH, BEARISH, VOLATILE_SIDEWAYS).
    2. QuantStrategyAgent: Multi-timeframe trend & SMC (Order Blocks, FVGs, RVOL, EMA200).
    3. RiskVetoAgent: Ultimate veto power enforcing daily drawdown (<3%), margin limits, and volatility-adjusted sizing.
    4. ExecutionSniperAgent: Evaluates spread, slippage, and optimal order type.
    5. ReflectionAuditAgent: Post-trade reflection, win/loss post-mortem, and continuous memory logging.
  - High-performance SQLite database with Write-Ahead Logging (WAL).
  - FastAPI Server (Port 5000) providing REST API and WebSockets.
  - Next.js 15 Web Dashboard (Port 3000) with real-time multi-agent thinking feed, charting, positions, trades, and Emergency Panic Button.
- **Should Have**:
  - Auto-fallback to local rule-based heuristics if Ollama is unresponsive (<500ms timeout).
  - Backtesting engine supporting historical Parquet datasets from Binance Data Vision.
  - Emergency Panic Button (cancels all open orders and liquidates active positions to USDT).
- **Could Have**:
  - Multi-asset parallel scanning (BTCUSDT, ETHUSDT, SOLUSDT).
  - DeepSeek-R1 distilled model mode for deep chain-of-thought <think> logging.
- **Won't Have (Deferred)**:
  - Public cloud deployment, public user registration/login, or mobile native apps (strictly personal localhost zero-trust tool).

---

## 4. User Stories & Acceptance Criteria

### Epic 1: Local AI Agentic Swarm
#### US-1.1: Local AI Inference Integration
- **As a** Trader
- **I want** the system to communicate asynchronously with a locally running Ollama instance (Qwen 2.5 7B/3B)
- **So that** inferences are generated with sub-second latency and zero external cloud costs.
- **Complexity**: M
- **DoD**:
  - Async client connects to http://127.0.0.1:11434/v1 without blocking event loop.
  - Structured JSON outputs strictly parsed with fallback retries.
  - Configurable model selection (qwen2.5-coder:7b, qwen2.5:7b, qwen2.5:3b).

#### US-1.2: Multi-Agent Consensus & Risk Veto
- **As a** Risk Manager
- **I want** the Risk Veto Agent to inspect every proposed trade setup from the Quant Strategist Agent
- **So that** no trade is ever executed without strict risk and drawdown verification.
- **Complexity**: L
- **DoD**:
  - Trade execution is blocked if Risk Agent returns VETO.
  - Max daily drawdown limit (3%) triggers automatic trading halt.
  - Reason for veto is logged to database and broadcasted to WebSocket.

#### US-1.3: Post-Trade Reflection & Dual-Horizon Retrospective Memory Audit
- **As a** Quantitative Strategist & Risk Officer
- **I want** the Reflection Agent to review each closed position and feed historical lessons into subsequent setup evaluations
- **So that** win/loss explanations and performance adjustments are closed-loop injected into `QuantStrategyAgent` and `RiskVetoAgent` before opening future positions.
- **Complexity**: M
- **DoD**:
  - Triggers automatically upon order fill/close via `trade_closed` event.
  - Generates concise audit notes and strategy adjustments stored in SQLite table `agent_reflections`.
  - Aggregates rolling statistics over the last 10 closed trades (Win Rate, PnL, Win/Loss Streak).
  - Extracts the last 3 qualitative reflection notes and injects them into the evaluation prompts of Quant and Risk agents on every 15m candle close.


#### US-1.4: Candle-Close Anti-Overtrading Gate & SMC Confluence Analysis
- **As a** Swing & Trend Trader
- **I want** the Swarm Council setup evaluation to trigger only upon the close of each confirmed 15m candle (or an enforced cooldown)
- **So that** the bot avoids overtrading on intra-candle price noise and only enters trades backed by confirmed Fair Value Gaps (FVG) and Order Blocks (OB).
- **Complexity**: M
- **DoD**:
  - `DataFetcher` extracts `candle_open_time`, `candle_close_time`, `fvg_detected`, and `order_block_detected`.
  - `TradingBot` verifies `candle_open_time != last_evaluated_candle_time` before calling the Swarm Council.
  - Position monitoring for TP/SL continues uninterrupted on 3-second ticks.
  - Reduces GPU consumption by over 90% during non-transition periods.

### Epic 2: Core Trading Engine & Binance Futures
#### US-2.1: Asynchronous Market Data & Event Processing
- **As a** Trading System
- **I want** continuous real-time market klines and order book tickers ingested into an async EventBus
- **So that** strategy evaluation occurs without I/O bottlenecks.
- **Complexity**: L
- **DoD**:
  - Reconnection routine reconnects within 5 seconds on network drops.
  - EventBus handles dispatch to multi-agent swarm concurrently.

#### US-2.2: Order Execution Engine with Protective Logic
- **As a** Trader
- **I want** orders to execute with verified Stop-Loss (closePosition=True) and Take-Profit (educeOnly=True)
- **So that** positions are safeguarded against Binance Futures error -4130.
- **Complexity**: L
- **DoD**:
  - Validated on Binance Futures USDⓈ-M Testnet and Live.
  - Zero double-trigger errors.

### Epic 3: Monitoring & Dashboard
#### US-3.1: Zero-Trust Personal Web Dashboard
- **As a** User
- **I want** a modern, responsive Next.js 15 dashboard showing live PnL, open positions, chart, and live Agent Council deliberations
- **So that** I have complete transparency over how the local AI makes decisions.
- **Complexity**: L
- **DoD**:
  - Runs on http://127.0.0.1:3000.
  - Displays streaming agent logs, consensus votes, and system status.
  - Instant One-Click Emergency Panic Button (POST /api/panic).

#### US-3.2: Asynchronous Discord Webhook Notifications
- **As a** Trader
- **I want** real-time asynchronous notifications dispatched to my Discord channel via Webhook when trades execute, emergency panic triggers, daily drawdown limit is reached, or the Swarm Council reaches consensus
- **So that** I stay alerted to critical trading activity without maintaining a separate Telegram bot daemon.
- **Complexity**: S
- **DoD**:
  - Webhook URL loaded from `.env` (`DISCORD_WEBHOOK_URL`).
  - Rich color-coded embeds sent via non-blocking `aiohttp`.
  - Non-blocking: failures to send Discord alerts do not interrupt trading loop or order execution.

#### US-1.5: Mathematical Risk-to-Reward Bracket Clamping
- **As a** Risk and Strategy Officer
- **I want** the system to mathematically verify and clamp the Take-Profit price to at least 2.0x the Stop-Loss distance regardless of LLM arithmetic discrepancies
- **So that** high-confidence trade signals are never falsely vetoed by the Risk Agent due to LLM arithmetic imprecision.
- **Complexity**: S
- **DoD**:
  - `QuantStrategyAgent` automatically enforces `take_profit >= entry + (min_rr_ratio * sl_dist)` for LONG and `<= entry - (min_rr_ratio * sl_dist)` for SHORT.
  - Calculated `rr_ratio` is guaranteed to be >= 2.0 whenever a directional trade is proposed.
  - VETO due to flawed LLM arithmetic is eliminated.

#### US-1.6: Multi-Asset Market Screener & London Session Engine
- **As a** Crypto Futures Trader
- **I want** the bot to perform multi-asset market screening across liquid pairs (BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT) with special focus during the London Session Open (14:00 WIB / 07:00 UTC)
- **So that** trading opportunities during high-liquidity session transitions are proactively captured and screened.
- **Complexity**: M
- **DoD**:
  - `MarketScreener` monitors `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `BNBUSDT`.
  - Tracks session regimes: Asia (00:00-08:00 UTC / 07:00-15:00 WIB), London (07:00-15:00 UTC / 14:00-22:00 WIB), New York (13:00-21:00 UTC / 20:00-04:00 WIB).
  - Provides REST endpoints `GET /api/v1/screening/status` and `POST /api/v1/screening/run` for automated and on-demand screening.

#### US-3.3: Authentic Swiss / Linear 2D Flat Design System
- **As a** Trader
- **I want** a 100% 2D Flat Design user interface free from AI-generated slop (no generic bright gradients, no glowing cyan drop-shadows, no blurry backdrops, no oversized cartoonish cards)
- **So that** the dashboard functions as an authentic, high-density, ergonomic trading terminal with clear visual hierarchy.
- **Complexity**: M
- **DoD**:
  - Pure flat matte dark surfaces (`#0d0e12`, `#16171d`) with crisp 1px solid dividers (`#252833`).
  - High-contrast typography with monospaced data alignment.
  - Flat badges and controls with zero blurry halos or neo-morphic shadows.
  #### US-1.7: Multi-Layer Protective Order Execution & Binance Algo Order API
- **As a** Risk and Execution Engineer
- **I want** protective Stop-Loss and Take-Profit orders to be submitted via Binance Futures Algo Order API (`POST /fapi/v1/algoOrder`) alongside in-memory real-time WebSocket mark-price monitoring
- **So that** orders do not fail with `-4120 Order type not supported` and positions are always guarded on-exchange and locally.
- **Complexity**: M
- **DoD**:
  - Protective SL and TP use dedicated `/fapi/v1/algoOrder` endpoints with `triggerPrice` and `workingType="MARK_PRICE"`.
  - In-memory tick evaluation acts as a secondary trigger, actively executing market exits if mark price breaches SL or TP.
  - No position is left without valid exchange algo orders or active local monitors.

#### US-1.8: Self-Healing Position Reconciliation & Manual Position Settlement
- **As a** Trader
- **I want** the system to automatically detect and reconcile orphaned exchange positions, while providing a manual "Close" action in the UI
- **So that** positions never get stuck ("nyangkut") on Binance and the trading loop never permanently freezes.
- **Complexity**: M
- **DoD**:
  - `TradingBot._check_active_positions` detects open Binance positions missing from SQLite, auto-adopts them into tracking, and establishes protective brackets.
  - REST endpoint `POST /api/v1/positions/close` flattens active positions and cancels all algo/regular orders.
  - Frontend `PositionsView` provides a flat "Close" action button per position.

#### US-1.9: Multi-Event Discord Notification & Webhook Health Telemetry
- **As a** Remote Portfolio Manager
- **I want** comprehensive Discord alerts covering Startup, Swarm Deliberations, Trade Entries/Exits, Error Rejections, and Hourly Heartbeats
- **So that** I have full visibility into the bot's health, decisions, and trades in real time without silence.
- **Complexity**: M
- **DoD**:
  - DiscordNotifier emits System Startup alert upon bot start, verifying webhook connectivity.
  - Swarm Council approved deliberations are broadcast with rich embeds.
  - Order rejections or critical exchange errors trigger immediate Discord alerts.
  - Hourly heartbeat broadcasts portfolio equity, 24h PnL, session status, and active positions.
  - API provides `POST /api/v1/settings/discord/test` and live webhook URL updates.

#### US-1.10: Mark-to-Market Real Equity Tracking & Day Baseline Rollover Protocol
- **As a** Quantitative Trader & Risk Manager
- **I want** the system to track real Mark-to-Market equity (`totalMarginBalance`) and maintain a true persistent day baseline with automated UTC Midnight rollover
- **So that** locked initial margin is never mistaken for portfolio drawdown, daily PnL accurately reflects profits and losses without resetting to 0 on position closure, and metrics persist across restarts.
- **Complexity**: M
- **DoD**:
  - `BinanceFuturesClient` and `RiskService` isolate `totalMarginBalance` (wallet + unrealized PnL) from uncommitted `availableBalance`.
  - Initial position margin locked by Binance Futures is recognized as collateral rather than capital loss.
  - Daily PnL calculated as `current_equity - day_start_equity`, accurately tracking net positive and negative performance throughout the trading day.
  - Automated rollover at 00:00 UTC resets the daily baseline without loss of historical snapshots.
#### US-1.11: Dynamic Capital-Aware Auto-Pair Selection & Allocation Protocol
- **As a** Quantitative Trader with Scaling Capital
- **I want** the system to dynamically select and switch active trading pairs based on account equity and mathematical confluence without user intervention
- **So that** accounts with smaller balances (< $300) automatically focus on liquid pairs with small contract step sizes (SOL, ETH, BNB) to strictly preserve the 1% risk rule, and automatically unlock BTCUSDT once capital scales beyond $300, without increasing Groq Cloud API token load.
- **Complexity**: M
- **DoD**:
  - `MarketScreener` enforces capital qualification: `BTCUSDT` is marked capital-locked when `current_equity < 300.0`.
  - Multi-pair screening remains 100% algorithmic (0 Groq token consumption).
  - Swarm Council is invoked ONLY for the single highest-confluence eligible pair.
  - `DataFetcher` dynamically switches WebSocket kline stream to the auto-selected symbol when no positions are open.
  - Single active position limit is preserved.
#### US-1.12: Dynamic Breakeven, ATR Trailing Stop & True Chronological UserTrades Settlement
- **As a** Quantitative Trader
- **I want** the trading bot to dynamically ratchet its stop loss to breakeven once in profit, trail stops behind peak price moves using ATR, and accurately match true Binance execution fills
- **So that** floating profits of $50-$60 are actively locked in rather than decaying during prolonged consolidation or reversing to losses, and closed trade PnL reported on the dashboard and Discord reflects exact Binance execution fills rather than stale historical trades.
- **Complexity**: M
- **DoD**:
  - `TradingBot` tracks peak unrealized price (`highest_price` for LONG, `lowest_price` for SHORT) and unrealized R-multiple in real time.
  - **Stage 1 (Breakeven)**: When unrealized profit reaches $\ge 1.0R$, stop loss is moved to `entry_price` + fee buffer, preventing winning trades from becoming losses.
  - **Stage 2 (ATR Trailing Stop)**: When unrealized profit reaches $\ge 1.5R$, dynamic trailing stop is engaged at `peak_price - (1.2 * ATR)` for LONG (`peak_price + (1.2 * ATR)` for SHORT).
  - When price pulls back to the trailing stop, position is closed immediately at market, securing peak profit.
  - `BinanceFuturesClient.get_latest_user_trades` enforces `startTime` windowing to retrieve chronological recent trades instead of defaulting to ancient historical trades.
  - Trade exit PnL reconciliation aggregates all matching fill records for the exit transaction and falls back to mark-to-market math if no exchange fills match the window.

#### US-1.13: Dynamic Capital-Proportional Risk Sizing & Adaptive Safe Leverage Protocol
- **As a** Quantitative Trader
- **I want** the bot to dynamically size trade risk based on capital tier (0.28% standard, 1.5% micro) and compute adaptive safe leverage (2x-10x)
- **So that** trade risk is strictly capped to ~$10 on standard ~$3,660 modal, micro accounts safely trade minimum lots without rejection, and liquidation price is guaranteed to be 10x-13x farther than Stop Loss.
- **Complexity**: M
- **DoD**:
  - `RiskVetoAgent` enforces 0.28% dynamic risk on equity > $150 and 1.5% on micro accounts <= $150.
  - Safe minimum contract step promotion active if risk <= 2.5% equity.
  - Adaptive leverage clamped between 2x and 10x based on stop loss distance percentage.
  - Leverage synchronized to Binance exchange prior to order placement and stored in SQLite.

#### US-1.14: Mandatory Post-Trade Cooldown, Consecutive Loss Circuit Breaker & Anti-Exhaustion Momentum Guards
- **As a** Risk Manager
- **I want** an enforced 30-minute post-trade buffer, a 2-consecutive-loss 2-hour circuit breaker, and anti-exhaustion momentum filters
- **So that** the bot never engages in revenge trading, avoids whipsaw market regimes, and never buys market tops or shorts bottoms.
- **Complexity**: M
- **DoD**:
  - 30-minute cooldown enforced after any trade exit before re-evaluating setups.
  - Circuit breaker pauses trading for 2 hours if 2 consecutive losses occur.
  - Quant agent rejects LONG if RSI >= 68 or price > EMA200 * 1.06, and rejects SHORT if RSI <= 32 or price < EMA200 * 0.94.
  - Stop loss minimum distance breathing buffer set to 2.0x ATR.

#### US-1.15: Systemic Optimization Suite — Dynamic Watchlist, Asset Decay Stagnation, Real Commission Ingestion & Telemetry Disambiguation
- **As a** Quantitative Trader & Portfolio Risk Manager
- **I want** a modular watchlist configuration (freezing dead-weight BNB), a shortened 3.0h soft stagnation exit for ETH momentum decay, true Binance commission ingestion into SQLite, and clear Discord session labeling
- **So that** capital velocity is maximized on high-alpha assets (SOL/BTC), fee drag is forensically accounted for, and telemetry unambiguously reflects global market hours.
- **Complexity**: M
- **DoD**:
  - `WATCHLIST` parsed dynamically from environment variables in `settings.py` (default: `BTCUSDT,ETHUSDT,SOLUSDT`).
  - `MAX_HOLDING_HOURS_ETH` enforced at 3.0 hours (12 candles on 15m) for floating green positions ($\ge 0.1R$), while standard pairs maintain 6.0 hours.
  - Real Binance commission extracted from `/fapi/v1/userTrades` across fills and persisted in `trades.commission` column.
  - Discord Hourly Digest displays `"Market Session (Sesi Pasar)"` to eliminate confusion with active trading positions.
  - Zero regression across all 131+ unit and integration tests.

#### US-1.16: Asymmetric Payoff Restoration & Strict 5x Leverage Hard-Capping Protocol
- **As a** Quantitative Portfolio Risk Manager
- **I want** an enforced strict 5x maximum leverage ceiling, an anti-noise minimum 1.5% Stop Loss distance floor, an absolute $35.00 dollar risk ceiling, and an elevated 1.8R Trailing Stop activation threshold
- **So that** catastrophic 8x leverage drawdowns (-$126.53) are completely eradicated, position sizing never inflates due to micro-stops, a single trade loss never wipes out multiple accumulated wins, and winning positions have sufficient runway to capture full 2.0R payouts.
- **Complexity**: M
- **DoD**:
  - `MAX_LEVERAGE` hard-capped at 5 (8x and 10x strictly decommissioned in `settings.py` and `risk_agent.py`).
  - Minimum Stop Loss distance enforced at $\ge 1.5\%$ (`MIN_SL_PCT = 0.015`). `QuantStrategyAgent` clamps minimum SL to $\ge 1.5\%$, and `RiskVetoAgent` issues a `HARD VETO` if SL distance is $< 1.5\%$.
  - Absolute dollar risk capped at $35.00 (`MAX_RISK_PER_TRADE_USDT = 35.0`), preventing equity spikes or slippage from inflicting outsized dollar losses.
  - `TRAILING_STOP_R_MULT` increased from 1.5R to 1.8R in `settings.py`, allowing winning trades to mature to +1.2R–+1.8R instead of exiting at +0.6R–+0.8R.
  - Unit tests verify 5x leverage ceiling, 1.5% SL veto, $35 dollar cap, and zero regression across the entire test suite.

#### US-1.17: Hyperliquid Layer 1 DEX Integration, Auto-Generated Agent Wallet & Dual-Exchange Routing Protocol
- **As a** Quantitative Trader & System Operator
- **I want** native support for Hyperliquid Perpetual DEX alongside Binance Futures via an interchangeable adapter interface, complete with 1-click local cryptographic wallet generation and paper/testnet simulation
- **So that** exchange IP rate limits, Cloudflare WAF HTTP 418 bans, and residential ISP CGNAT blacklists are permanently eradicated, while preserving 100% of the existing AI Council, risk boundaries, and Next.js terminal dashboard.
- **Complexity**: L
- **DoD**:
  - `scripts/generate_hyperliquid_wallet.py` generates a standard 32-byte EVM private keypair and public address, persisting values directly to `.env`.
  - `HyperliquidClient` (`src/backend/services/hyperliquid_client.py`) implements the identical async public interface as `BinanceFuturesClient`: `get_account_summary()`, `get_open_positions()`, `create_order()`, `close_position_market()`, `cancel_all_open_orders()`, `set_leverage()`, `round_price()`, `round_qty()`, and `is_banned() == False`.
  - Configurable `EXCHANGE_PROVIDER` (`binance` | `hyperliquid`) in `src/backend/config/settings.py`.
  - Support for `HYPERLIQUID_TESTNET=true` and `HYPERLIQUID_PAPER_TRADING=true` simulation modes.
  - Zero private key leakage: Logger `SanitizedFormatter` scrubs 64-char hex private keys and 0x addresses.
  - Hermetic unit tests verify 100% interface parity, key generation, and trading execution with zero regressions.

---

## 5. Non-Functional Requirements (NFR)
- **Performance**: Agent swarm inference latency < 1.5s total per trade evaluation cycle on RTX 4060.
- **Reliability**: Automatic fallback to algorithmic safeguards if Ollama service is unavailable.
- **Security**: Localhost binding only (127.0.0.1). Zero plaintext credential logging. Webhook URLs masked in public logs.
- **Concurrency**: SQLite configured with PRAGMA journal_mode=WAL; and mutex locking.

## 6. Changelog
| Date | Author | Description |
|------|--------|-------------|
| 2026-09-07 | Business Analyst | Initial formal creation of TradeLocal PRD for Local Agentic AI Swarm |
| 2026-09-07 | Business Analyst | Added US-3.2: Asynchronous Discord Webhook Notifications |
| 2026-09-07 | Business Analyst | Added US-1.4: Candle-Close Anti-Overtrading Gate & SMC Confluence Analysis |
| 2026-09-07 | Business Analyst | Added US-1.5 (Mathematical RR Clamping), US-1.6 (London Session & Multi-Asset Screener), and US-3.3 (2D Flat Design System) |
| 2026-09-08 | Business Analyst | Added US-1.7 (Binance Algo Orders), US-1.8 (Position Self-Healing & Manual Close), and US-1.9 (Multi-Event Discord Telemetry) |
| 2026-09-08 | Business Analyst | Added US-1.10: Mark-to-Market Real Equity Tracking & Day Baseline Rollover Protocol |
| 2026-09-09 | Business Analyst | Enhanced US-1.3: Closed-Loop Dual-Horizon Retrospective Memory Ingestion |
| 2026-09-09 | Business Analyst | Added US-1.11: Dynamic Capital-Aware Auto-Pair Selection & Allocation Protocol |
| 2026-09-09 | Business Analyst | Added US-1.12: Dynamic Breakeven, ATR Trailing Stop & True Chronological UserTrades Settlement |
| 2026-09-09 | Chief Risk Officer & Swarm | Added US-1.13: Dynamic Capital-Proportional Risk Sizing & Adaptive Safe Leverage Protocol |
| 2026-09-09 | Chief Swarm Orchestrator | Added US-1.14: Mandatory Post-Trade Cooldown, Consecutive Loss Circuit Breaker & Anti-Exhaustion Guards |
| 2026-09-10 | Chief Swarm Orchestrator | Triple-pass anomaly remediation: Cleaned stray files, added pytest.ini, fixed ESLint 8 compatibility, synchronized schemas & openapi.yaml, patched JSON error parsing and background task GC |
| 2026-09-19 | Chief Swarm Orchestrator & Code Surgeon | Iteration 30: Forensic Anomaly Remediation across 3 Cycles (Cycle 1: Core Engine, Loop-Safe SQLite Singleton Lock, Discord Embed Truncation; Cycle 2: API Contract Sync, Altcoin ATR Scaling, Test Matrix; Cycle 3: Frontend Micro-Price Precision, QA Verification & Living Document Codification) |
| 2026-09-22 | Chief Swarm Orchestrator | Iteration 40: Multi-Agent Trade History Forensic Evaluation & Strategic Optimization (Validated Profit Factor 1.84-1.91, SOL Alpha +$307.27, Retrospective Memory Immune Veto at Log #252, and Formulated BR-020 & BR-021) |
| 2026-09-22 | Chief Swarm Orchestrator & Multi-Expert Council | Iteration 42: Added US-1.15 (Systemic Optimization Suite: Dynamic Watchlist, ETH Stagnation Decay, Real Commission Ledger & Discord Disambiguation) |
| 2026-09-29 | Chief Swarm Orchestrator | Iteration 47: Added US-1.16 (Asymmetric Payoff Restoration & Strict 5x Leverage Hard-Capping Protocol: 5x max leverage, 1.5% min SL, $35 dollar ceiling, 1.8R trailing) |
| 2026-10-27 | Chief Swarm Orchestrator | Iteration 53: Rebranded platform from `TradeLocal` to **`TradeEngine`**, unified terminology around **Autonomous AI Trading Council** (`AgentCouncilCoordinator`), migrated database default to `data/tradeengine.db`, and pruned legacy diagnostic scripts and empty directory scaffolding |
| 2026-10-30 | Business Analyst & CSO | Iteration 58: Added US-1.17 (Hyperliquid Layer 1 DEX Integration, Auto-Generated Agent Wallet & Dual-Exchange Routing Protocol) |
| 2026-12-05 | eTrade Orchestrator | Iteration 63: Unified platform branding to `eTrade` (Brand SSOT in `settings.py`, `data/etrade.db`, frontend & infra alignment) |

