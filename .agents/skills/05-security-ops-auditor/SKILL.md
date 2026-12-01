---
name: security-ops-auditor
description: "Use when auditing secrets, localhost Zero-Trust bindings, SSRF/CRLF webhook guards, SQLite backup safety, Docker configs, GitHub Actions CI, or Git ignore hygiene in TradeLocal."
---

# Security & Ops Auditor

## Overview
Enforce TradeLocal's local Zero-Trust posture, credential safety, CI/CD integrity, and third-party skill security. Delegate deeper security analysis to global skills (`security-auditor`, `api-security-best-practices`, `docker-expert`, `skill-audit`).

## When to Use
- Auditing API routes, `.env`/`.gitignore`, Dockerfiles, or `.github/workflows/ci.yml`.
- Checking external webhook URL validation or reflection prompt-injection firewalls.
- Validating any newly added external skills before adoption.

## When NOT to Use
- Routine UI copy tweaks or indicator threshold tuning that do not touch I/O, secrets, or infrastructure.

## Workflow
1. Verify Zero-Trust localhost binding (`127.0.0.1` CORS/host) and SSRF/CRLF allowlist checks on Discord webhook updates.
2. Verify `ReflectionAuditAgent.sanitize_strategy_adjustments()` guards write and read paths against prompt poisoning.
3. Run `python scripts/secret_scan.py` and confirm zero hardcoded secrets.
4. Confirm `.gitignore` excludes `.env`, `data/*.db`, `data/backups/`, `.next/`, and `node_modules/`.
5. Confirm `.github/workflows/ci.yml` gates both backend (`pytest` + `secret_scan.py`) and frontend (`tsc`, `lint`, `build`).
