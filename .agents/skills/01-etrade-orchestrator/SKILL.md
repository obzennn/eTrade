---
name: etrade-orchestrator
description: "Use when scoping multi-file eTrade changes, enforcing /ponytail minimalism, updating living docs (STATE.md, docs/RULES.md, contracts/openapi.yaml), or sequencing backend, frontend, QA, and security tasks."
---

# eTrade Orchestrator

## Overview
Coordinate eTrade engineering changes with minimal complexity, strict contract alignment, and zero speculative bloat. Delegate generic planning and skill hygiene to installed global skills (`ponytail`, `writing-plans`, `project-skill-audit`, `skill-check`).

## When to Use
- Scoping features or refactors touching backend, frontend, database, or risk rules.
- Updating `STATE.md`, `TODO.md`, `docs/RULES.md`, or `contracts/openapi.yaml`.
- Sequencing work across Quant/Backend, Frontend, QA, and Security skills.

## When NOT to Use
- Single-file typos, pure Q&A, or isolated unit test additions.

## Workflow
1. Read `STATE.md`, `swarm_knowledge_base.md`, and `docs/RULES.md` before changing behavior.
2. Apply `/ponytail`: delete dead code first, reuse `src/backend/utils/indicators.py`, `src/backend/config/settings.py` (`APP_NAME` / `APP_SLUG`), and `ExecutionService.settle_and_record_exit()`, avoid new abstractions unless repeated.
3. Sequence changes by dependency: Schema/Rules -> Backend/Agents -> Frontend -> QA -> SecOps.
4. Keep `contracts/openapi.yaml` and `STATE.md` synchronized with code changes.
5. Refuse completion until QA and SecOps checks pass with exit code 0.
