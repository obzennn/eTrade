---
name: etrade-elephant
description: "Use when running Elephant-Goldfish Model (EGM) workflows in eTrade — major feature improvements, risky strategy/parameter adjustments, /ponytail pruning, critical bug RCA, or doc-vs-code drift audits."
---

# eTrade Elephant (EGM Context Loader & Routing Matrix)

## Overview
Serve as the persistent **Elephant** planner and context loader for **eTrade**. Load institutional invariants, pre-filter relevant source files via `codebase-memory-mcp`, route the task to the leanest EGM workflow, and resolve adversarial **Goldfish** findings without speculative bloat (`/ponytail`).

## 1. Core Context Loading (Elephant Memory)
Before drafting specs or spawning Goldfish subagents, read the living baseline:
- `STATE.md` — Active engine state, capital defaults (`$10–$150`), and last completed iteration.
- `swarm_knowledge_base.md` — Golden trading & engineering invariants (`BR-*`, `TR-*`, `DR-*`).
- `docs/RULES.md` — Business, validation, access, and data rules.
- `docs/designs/SITEMAP.md` — Existing permanent design specs and copy-paste prompt templates.

## 2. Power Combo #1 — `codebase-memory-mcp` Pre-Research & Token Efficiency
Before invoking `/egm:egm-review` or `/egm:egm-review-loop`:
1. Confirm the active graph project via `list_projects` (`C-Users-dwiyo-OneDrive-Documents-Vibe-Code-eTrade`).
2. Run `search_graph`, `trace_path`, and `check_index_coverage` (Tier 2 Verify) in the Elephant context.
3. Curate a lean `GoldfishContext` of **3–6 directly impacted source files + `swarm_knowledge_base.md`**. Never pass the entire repository to Goldfish subagents.
4. Use `egm-review-loop` token-saving controls whenever auditing existing docs or small proposals:
   - **`SemanticTarget`**: Pass an exact section header (e.g., `## Detailed Implementation Plan`) instead of `full file` on large documents.
   - **Custom Standard Paths**: Any relative path containing `/` (e.g., `./swarm_knowledge_base.md`, `./docs/RULES.md`) acts as a domain-specific Goldfish standard.
   - **Fast `egm-review` Presets**: Use `Step: feature_spec` (Stages 5–8 only), `Step: implementation` (Stage 9 pre-coding check only), or `Step: uninterrupted` (single-pass consolidated report).

## 3. Tiered Routing Matrix (9 Scenarios)

| Scenario | Scope / Trigger | Workflow & Skills | Target Reviewers / Standards |
| :--- | :--- | :--- | :--- |
| **0. Discovery & Health Triage** | Unsure what needs fixing, pruning, tuning, or improving (**Read-Only**) | Elephant `codebase-memory-mcp` (`hotspots`, `boundaries`, `0-caller`) -> `.dev/egm/health_snapshot_<YYYY-MM-DD>.md` -> `/egm:egm-review-loop` (3 parallel lenses) -> verify `file:line` -> 4-bucket `.dev/egm/triage_board_<YYYY-MM-DD>.md` | `design_critic` (`./swarm_knowledge_base.md`), `zoom_out` (`zoom-out-standard`), `codebase_details` (`./docs/RULES.md`), optional `inventive_catalyst` |
| **1. Major Improve / New Feature** | >2 layers or strategy/risk/DB architecture change | Full SDD: `/egm:egm-brainstorm` -> `/egm:egm-draft` -> `/egm:egm-review` (`uninterrupted` \| `interactive` \| `feature_spec` \| `implementation`) -> `/egm:egm-resolve` -> save final spec to `docs/designs/<slug>.md` & register in `docs/designs/SITEMAP.md` | Full 5-stage (`egm-zoom-out`, `egm-inventive-catalyst`, `egm-comprehension`, `egm-design`, `egm-implementation-readiness`, `egm-codebase-details`) |
| **2. Adjustment / Tuning** | Risk/payoff params, `MarketScreener`, Groq prompts, UI layout/state | Write 20–50 line note in `.dev/egm/adj_<topic>.md` -> `/egm:egm-review-loop` -> `/egm:egm-resolve` | `Reviewers: [design_critic, codebase_details]` (+ `inventive_catalyst` only for hard trade-offs); `Standards: { design_critic: ./swarm_knowledge_base.md, codebase_details: feature-spec-standard }` |
| **3. Quant Strategy / Backtest Pitch** | New trading hypothesis or exit/entry experiment | Write 8-question pitch in `.dev/egm/pitch_<strategy>.md` -> `/egm:egm-review-loop` -> `/egm:egm-resolve` | `Reviewers: [design_critic, inventive_catalyst]`; `Standards: { design_critic: heilmeier-standard, inventive_catalyst: ./swarm_knowledge_base.md }` |
| **4. Prune & `/ponytail` Refactor** | Dead code, orphan endpoints, duplicate helpers, legacy rules | `/egm:egm-drift-report docs/` + `trace_path(direction="inbound")` to confirm `0` callers -> `.dev/egm/prune_<topic>.md` -> `/egm:egm-review-loop` -> `/egm:egm-resolve` | `Reviewers: [zoom_out, codebase_details]`; `Standards: { zoom_out: zoom-out-standard }` |
| **5. Simple Bug Fix** | 1–2 files, clear root cause, outside risk/order/DB concurrency | **SKIP EGM** — debug & patch directly via `02`–`05` skills + unit regression test | N/A |
| **6. Critical / Systemic Bug Fix** | Rate-limit storm, phantom exit, Algo SL failure, SQLite lock, PnL anomaly | Draft RCA + patch plan in `post-mortems/PM-XXX-<slug>.md` (or `.dev/egm/fix_<slug>.md`) -> `/egm:egm-review-loop` -> `/egm:egm-resolve` before editing engine code | `Reviewers: [design_critic, implementation_readiness, codebase_details]`; `Standards: { design_critic: ./swarm_knowledge_base.md, implementation_readiness: implementation-readiness-standard }` |
| **7. Living Docs, Contracts & Drift Sync** | Audit `docs/`, `docs/designs/`, `contracts/openapi.yaml`, `post-mortems/` | `/egm:egm-drift-report docs/` and/or `/egm:egm-review-loop` -> `/egm:egm-resolve` | `Reviewers: [comprehension, codebase_details, structural, style]`; `Standards: { codebase_details: re-implementation-standard, structural: re-implementation-standard }` |
| **8. Codebase Bootstrap (`egm-bootstrap`)** | Per-directory contracts (*Peanuts* / *Hay*) | **Deferred by default** (`codebase-memory-mcp` indexes ~72 code files live). Only run scoped (`src/backend/agents` or `src/frontend/src`, never root `README.md`) with `target_filename="EGM.md"` if repo grows beyond ~150–200 code files | `egm-bootstrap-orchestrator` |

## 4. Persona Quick Map

| Persona (`invoke_subagent` type) | Core Focus | Best Used In eTrade For |
| :--- | :--- | :--- |
| `egm-zoom-out` | Minimalism, YAGNI, codebase reuse | Prune audits & `/ponytail` bloat removal |
| `egm-design` | Race conditions, quota economics, unmitigated risk | Binance ban safety, fail-closed Algo SL/TP, SQLite WAL, Groq budget |
| `egm-inventive-catalyst` | TRIZ contradiction elimination | Hard trade-offs (1-LLM-call budget vs signal accuracy, `$10–$150` `minNotional`, WS reconnect vs duplicate candle eval) |
| `egm-codebase-details` | Exact symbol/file verification & reuse check | Catching duplicate indicator/exit/formatter logic (`indicators.py`, `settle_and_record_exit`, `formatters.ts`) |
| `egm-implementation-readiness` | Unambiguous execution plan & testability | Pre-coding gate for critical bug patches and major features |
| `egm-comprehension` | Naive reader audit (no assumed context) | Auditing `docs/RULES.md` and `post-mortems/` for undefined formulas/acronyms |
| `egm-structural` / `egm-style` | Template compliance & plain-English brevity | Polishing permanent specs before saving under `docs/designs/` |
| `egm-synthesizer` | Parallel review compiler & deduplicator | Automatically invoked when dispatching 2+ Goldfish personas in parallel |

## 5. Power Combo #3 & #4 — Host-Instruction Hygiene & Resolution Gate
1. **Explicit Invariant Exceptions**: Because Antigravity supplies `.agents/AGENTS.md` to Goldfish subagents, if a proposal intentionally tests changing an invariant (e.g., leverage cap or SL floor), state that exception explicitly in the review prompt so Goldfish evaluates trade-offs objectively.
2. **Artifact Isolation**: Write all temporary briefs, drafts, and reports inside `.dev/egm/` (configured via `EGM artifact directory: .dev/egm` in `.agents/AGENTS.md` and ignored by Git).
3. **Strict `/egm:egm-resolve` Triage**:
   - `PROPOSE FIX` — Valid `Blocker` or `Major` findings.
   - `CONTEST` — False positives backed by verifiable `file:symbol` evidence.
   - `ESCALATE` — Trade-offs requiring human/product convention decisions.
   - `DECLINE` — `Nit` findings that add complexity violating `/ponytail`.
4. **1-Audit Convergence Cap**: Run at most **1 re-audit** per document. Record residual minor items as accepted trade-offs, then hand off implementation to `01-etrade-orchestrator`..`05-security-ops-auditor`.
