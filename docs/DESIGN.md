# UI/UX Design System Specification — eTrade Hyper-Density Pro Terminal
> **Document Status**: Active / Living Document  
> **Document Owner**: Frontend Engineer & Software Architect  
> **Compliance**: Anti-AI Slop Manifesto, Hyper-Density Pro Derivatives Terminal & WCAG AAA Standards  

---

## 1. Design Philosophy & Aesthetic Vision
**eTrade** adopts a **Hyper-Density Pro Derivatives Terminal** aesthetic inspired by institutional trading venues (Hyperliquid, TradingView, Binance Pro, and Linear). The interface prioritizes low-latency information hierarchy, non-jittery streaming typography, and purposeful state telemetry:
- **Zero Generic AI Slop**: No purposeless translucent glass cards, no generic blue-purple gradient washes, no unstyled centered modals.
- **Deep Carbon Zinc Canvas**: Viewport grounded in `#09090b` (Deep Ground Zinc) with `#121215` dock shells and `#18181b` modular cards.
- **Calculated Chromatic Radiance**: Atmospheric directional glows (`glow-emerald`, `glow-crimson`, `glow-cyan`) restricted strictly to real-time execution states and consensus locks.
- **Micro-Density & Tabular Integrity**: Dense 4px/8px internal spacing rhythms with mandatory `tabular-nums lining-nums` in `JetBrains Mono` for rock-solid quotes during high-frequency volatility.
- **Interactive Candlestick Canvas & Order Book Depth**: Integrated multi-timeframe TradingView charting stage with live bid/ask depth ladders and recent execution tape.

---

## 2. Color System & Semantic Emitters (Calm Slate & Matte Charcoal)

| Token | Hex Value | Purpose |
|-------|-----------|---------|
| `--bg-canvas` | `#0c0d12` | Deep matte slate foundation, soft on the eyes during prolonged trading |
| `--surface-dock` | `#11131a` | Structural shell housing tabs and dock containers |
| `--surface-card` | `#151821` | Modular cards (Council, Metrics, Dock Panes) |
| `--surface-subtle` | `#0e1017` / `#1c202b` | Inner table rows, input wells, and timeframe track toggles |
| `--border-boundary` | `#232733` | Razor geometric structural hairline dividing lines |
| `--border-focus` | `#2f3545` | Active borders, hover outlines, and pill selectors |
| `--text-primary` | `#f1f5f9` / `#e2e8f0` | Soft off-white financial readouts and asset symbols |
| `--text-secondary` | `#94a3b8` / `#848e9c` | Table column headers, active labels, secondary metrics |
| `--text-muted` | `#64748b` | Inactive controls, unit symbols, timestamp annotations |
| `--terminal-emerald` | `#10b981` (muted `rgba(16, 185, 129, 0.85)`) | Long signals, profit PnL, consensus APPROVED |
| `--institutional-crimson` | `#f43f5e` (muted `rgba(244, 63, 94, 0.85)`) | Short signals, negative PnL, Risk VETO, Killswitch |
| `--terminal-amber` | `#f59e0b` (muted `rgba(245, 158, 11, 0.80)`) | Warnings, London Session Prime badge, consolidation states |
| `--slate-accent` | `#64748b` / `#475569` | AI Swarm telemetry, active tab border, focus rings |

---

## 3. Typography & Hierarchy
- **Primary UI Font**: `Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`
- **Tabular / Monospace Font**: `"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace`
- **Typography Standards**:
  - All numerical readouts (prices, sizes, PnL, percentages, timers) MUST force `tabular-nums lining-nums` to eliminate layout shift during millisecond quote streaming.
  - Section headers utilize compact uppercase styling with expanded tracking: `text-xs font-mono font-bold uppercase tracking-wider`.
  - Pair badges pair asset base (`Inter` semi-bold) with quoting currency (`JetBrains Mono` regular).

---

## 4. Component Specifications

### 1. Global Header (Navbar)
- Fixed 48px sticky header (`h-12`) on `#0c0d12` canvas with 1px bottom border `#232733`.
- **Left Anchor**: Minimalist `ETRADE` brand with soft static emerald micro-dot, geometric `icon.svg` favicon, and calm slate trading mode pill (`TESTNET` / `LIVE`). Redundant `// APEX` tag, `12ms WS` micro-pill, and stale `v3.5` suffix removed for a cleaner, decluttered brand presence.
- **Center Anchor**: Dual-session market capsule combining live UTC and WIB (UTC+7) clocks with automatic session awareness (`LONDON 14:00 WIB`, `LONDON / NY OVERLAP`, `NEW YORK`).
- **Right Anchor**: Unified AI Engine status capsule (`GROQ 120B` / `GROQ 20B`), Discord heartbeat monitor with interactive diagnostic `PING`, and calm dark-wine emergency `KILLSWITCH` button (`bg-rose-950/30 text-rose-300 border-rose-900/40`).

### 2. Metrics Overview Strip (Executive KPI Ribbon)
- 4 balanced, equal-height `rounded-xl` metric cards (`grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3`, `p-3.5`, `h-[124px]`, `#151821`, border `#232733`):
  1. *Portfolio Equity*: Monospace figure with margin utilization tag.
  2. *Daily Realized PnL*: Dynamic color-coded PnL with floating unrealized PnL badge.
  3. *Max Drawdown Gauge*: Drawdown percentage vs 4% limit, safety buffer tag, and rounded progress meter.
  4. *Engine Telemetry*: Live bot uptime, EventBus connection pulse, and latency metrics.

### 3. Autonomous AI Trading Council Panel
- Full-width `rounded-xl` card (`#151821`, border `#232733`, `p-4`) tracking the 5 AI Council agents.
- **Consensus Chip**: Soft sage (`CONSENSUS: APPROVED`) or calm slate (`CONSENSUS: VETO / MONITORING`) badge without fake static cohesion percentages.
- **Diagnostic Reason Banner**: Slim integrated telemetry strip providing natural language explanation of the council's algorithmic decision.
- **5 Agent Cards**: Responsive 5-column grid (`gap-2.5 mt-3`) with uniform `h-[155px]` cards, role abbreviations, active stance, live status-driven readiness bar (`READINESS: ONLINE / STANDBY`), and last action/output.

### 4. Unified Terminal Workspace Dock (Tabbed Operational Center)
- Consolidates Market Radar, Active Positions, Trade Ledger, and Strategy Backtest into a single, cohesive, modern terminal dock (`#151821`, border `#232733`, `rounded-xl`, `p-4`), completely eliminating vertical stacking and endless scrolling.
- **Top Segment Switcher Tabs**:
  1. `[ 📡 Market Radar ]`: Watchlist with live Price, 24h Delta %, RSI(14), EMA200, SMC patterns, Confluence Score, and Top Setup highlight.
  2. `[ ⚡ Active Positions (n) ]`: Isolated-margin futures contracts, side/leverage badges, size, prices, unrealized PnL, and 1-click close.
  3. `[ 📜 Trade Ledger (n) ]`: Audited fill logs settled in local SQLite WAL database.
  4. `[ 🧪 Strategy Simulator ]`: Integrated Monte Carlo backtest engine with strategy selector, lookback period, and performance outcome cards.
- **Contextual Right Header**: Dynamic indicators and action buttons based on active tab (e.g. 1-click "Scan Watchlist", London Open Prime badge, SQLite WAL status, Monte Carlo engine tag).

---

## 5. Changelog
| Date | Author | Description |
|------|--------|-------------|
| 2026-09-07 | Frontend Engineer | Initial design system specification for TradeLocal |
| 2026-09-07 | Frontend Engineer & Architect | Overhaul to 100% 2D Flat Design System (eliminated AI-generated neon/blur slop) |
| 2026-09-08 | Frontend Engineer | Decluttered header: purged redundant TERMINAL and BTCUSDT USDⓈ-M text, streamlined brand identity, added multi-provider AI model formatting |
| 2026-09-21 | Frontend Engineer | Overhaul to "Terminal Slate" institutional trading desk design system generated via Google Stitch MCP integration |
| 2026-09-21 | Chief Swarm Orchestrator & Frontend Engineer | Modern Pro Crypto Exchange Overhaul: Integrated "Hyper-Density Pro Terminal" design system (Hyperliquid & TradingView style), interactive Candlestick Chart, Live Order Book Depth visualizer & Recent Trades tape, 5-Agent Council with conviction meters, and tabbed Lower Dock workspace |
| 2026-09-21 | Chief Swarm Orchestrator | Decommissioned external third-party TradingView chart widget to eliminate external CDN / iframe failure points; restructured cockpit into balanced 100% native local modules |
| 2026-09-21 | Chief Swarm Orchestrator | Removed Order Book and fixed card spacing: standardized vertical spacing to `py-6 space-y-6`, card padding to `p-5`, grid gap to `gap-4`, and eliminated cluttered jagged baselines with full-width aligned sections |
| 2026-09-21 | Chief Swarm Orchestrator | Complete Clutter Elimination & Layout Streamlining: Solved "semakin berantakan" by eradicating the 6-layer vertical card tower. Introduced a sleek 3-Tier architecture with an Executive KPI Ribbon, Autonomous Swarm Cockpit, and a Unified Tabbed Operational Dock Workspace (Market Radar, Positions, Trade Ledger, Simulator), standardizing vertical rhythm to `py-4 space-y-3.5` and card heights across the terminal. |
| 2026-09-21 | Chief Swarm Orchestrator | Calm & Muted Color Palette Transformation: Eliminated eye-straining neon cyan, glowing crimson shadows, and glaring saturated red hazard buttons per user request. Adopted an eye-friendly Matte Slate & Charcoal theme (`#0c0d12` canvas, `#151821` cards, `#232733` hairline borders, muted sage greens, dusty rose, and calm slate accents with zero neon box-shadow glare). |
| 2026-09-21 | Chief Swarm Orchestrator | Header Decluttering: Purged `// APEX` decorative tag and redundant `12ms WS` micro-pill from Navbar left anchor for a pristine, professional terminal header. |
| 2026-10-03 | Frontend Engineer | Iteration 48: React Hook Dependency Remediation & Next.js 15 build hardening (wrapped fetchData in useCallback with [API_BASE], resolved exhaustive-deps in main useEffect with [fetchData, WS_URL], achieving 0 ESLint warnings and 0 errors). |
| 2026-10-27 | Frontend Engineer | Iteration 52: Synchronized Active Positions Risk Engine badge to `"Isolated-Margin Safe (4% Max DD)"` in compliance with `TR-023` & `TR-030`. |
| 2026-10-27 | Frontend Engineer & CSO | Iteration 53: Rebranded UI to `TRADEENGINE`, updated `Autonomous AI Trading Council` & `Engine Telemetry` titles, removed hardcoded cohesion/conviction percentages, and replaced initial mock stances in `page.tsx` with clean `IDLE` / `STANDBY` state prior to API/WS hydration. |
| 2026-12-05 | eTrade Orchestrator | Iteration 63: Rebranded UI to `ETRADE` (`eTrade` title), added `src/app/icon.svg` favicon, removed stale `v3.5` pill suffix, and pruned 9 unused utility classes from `globals.css`. |
