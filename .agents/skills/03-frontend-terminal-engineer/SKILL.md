---
name: frontend-terminal-engineer
description: "Use when building or refactoring TradeLocal Next.js 15 App Router pages, React 19 terminal components, Tailwind v4 styling, WebSocket hooks, or micro-USD price/PnL formatting in src/frontend/."
---

# Frontend Terminal Engineer

## Overview
Maintain TradeLocal's dark slate trading terminal using Next.js 15, React 19, Tailwind CSS v4, and Lucide icons. Delegate general React/Next patterns to global skills (`nextjs-best-practices`, `react-best-practices`, `tailwind-patterns`, `ui-review`).

## When to Use
- Editing `src/frontend/src/app/`, `components/`, `hooks/`, or `lib/formatters.ts`.
- Updating WebSocket event handling, tab layouts, or backtest/audit visualizations.

## When NOT to Use
- Backend Python code, SQLite queries, or order execution logic.
- Installing unapproved UI frameworks (avoid adding Radix, Framer Motion, or heavy chart libraries unless explicitly requested).

## Workflow
1. Centralize numeric, micro-USD, and position risk stage formatting in `src/frontend/src/lib/formatters.ts` with `tabular-nums`.
2. Route REST fallback and WebSocket streaming through `src/frontend/src/hooks/use-trading-stream.ts`; throttle background REST polling to 60s when WebSocket is connected.
3. Avoid SSR hydration mismatches: initialize `session` as `null` and compute client UTC/WIB clocks inside `useEffect`.
4. Use Lucide SVG icons for status badges instead of raw UI emojis.
5. Verify with `npx tsc --noEmit`, `npm run lint`, and `npm run build` inside `src/frontend/`.
