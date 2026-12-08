# eTrade Engineering Guidelines

Active local guidelines for all agents working in `eTrade`. Keep changes minimal (`/ponytail`), aligned with the actual stack (**FastAPI + Python 3.11 + SQLite WAL + Next.js 15 + React 19 + Tailwind v4 + Binance USD-M Futures**), and verified before completion.

## 1. 6-Stage Local Skill Workflow
Use the 6 focused skills under `.agents/skills/` and delegate generic best practices to installed global skills (`~/.agents/skills/`):

1. `01-etrade-orchestrator` — Scope `/ponytail` changes, maintain `STATE.md`, `TODO.md`, `docs/RULES.md`, `contracts/openapi.yaml` (delegates to `ponytail`, `writing-plans`, `project-skill-audit`, `skill-check`).
2. `02-quant-trading-engineer` — Backend FastAPI, SQLite WAL, Binance Futures REST/WS/Algo, All-Perp Stage 0-2 funnel, shared `indicators.py`, Hybrid 5-Agent Council (`Macro`/`Risk`/`Sniper` deterministic; `Quant`/`Reflection` LLM), and `BacktestService` (delegates to `quant-analyst`, `risk-manager`, `backtesting-frameworks`, `fastapi-pro`, `async-python-patterns`).
3. `03-frontend-terminal-engineer` — Next.js 15 terminal tabs, `use-trading-stream.ts` WS-first hook, `formatters.ts` micro-USD formatting, Lucide icons (delegates to `nextjs-best-practices`, `react-best-practices`, `tailwind-patterns`, `ui-review`).
4. `04-qa-verification-engineer` — Hermetic `pytest` suite, `deep_bot_audit.py`, `tsc --noEmit`, `npm run lint`, `npm run build` (delegates to `python-testing-patterns`, `systematic-debugging`, `vibe-code-auditor`).
5. `05-security-ops-auditor` — Localhost Zero-Trust, SSRF/CRLF guards, reflection sanitizer firewall, `secret_scan.py`, Docker, `.github/workflows/ci.yml`, Git hygiene (delegates to `security-auditor`, `api-security-best-practices`, `docker-expert`, `skill-audit`).
6. `06-etrade-elephant` — Elephant-Goldfish Model (EGM) context loader & routing matrix for major improvements, risky adjustments, `/ponytail` pruning, critical bug RCA, and doc-vs-code drift audits (delegates to EGM plugin skills `egm-brainstorm`, `egm-draft`, `egm-review`, `egm-review-loop`, `egm-resolve`, `egm-drift-report`).

## 2. Core Engineering Rules
- **Single Source of Truth**: Keep indicator math in `src/backend/utils/indicators.py`, trade exit settlement in `ExecutionService.settle_and_record_exit()`, and UI formatting in `src/frontend/src/lib/formatters.ts`.
- **Non-Negotiable Trading Invariants**: `MIN_SL_PCT >= 1.5%`, `MAX_SL_PCT <= 3.0%`, `MAX_LEVERAGE <= 5x`, `MIN_RR_RATIO >= 2.0`, `4.0%` daily killswitch, fail-closed Algo `STOP_MARKET`, and rate-limit ban gating (`is_banned()`).
- **Windows Shell Safety**: Use PowerShell-compatible commands (no bash brace expansion `{a,b}`). Never mutate workspace `.env` or live DB during `pytest`.
- **Verification Gate**: Before reporting completion, run `python -m pytest tests -q`, `python scripts/secret_scan.py`, and frontend `npx tsc --noEmit` + `npm run lint` + `npm run build`.

## 3. Elephant-Goldfish Model (EGM)
EGM artifact directory: .dev/egm

- **Routing**: For major improvements, risky parameter/strategy adjustments, `/ponytail` pruning, critical bug RCA, or doc drift audits, load `.agents/skills/06-etrade-elephant/SKILL.md` (skip EGM for simple 1-2 file bug fixes).
- **Host-Instruction Hygiene**: Keep this file limited to stable, non-negotiable invariants; if an EGM review intentionally challenges an invariant, state that exception explicitly in the review prompt.
