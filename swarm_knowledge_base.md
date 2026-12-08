# eTrade Swarm Knowledge Base (Golden Invariants)

Full historical logs archived at `docs/archive/swarm_knowledge_base_archive.md`.

## Core Trading & Risk Invariants
- **BR-002 (Killswitch)**: Halt trading when intraday drawdown from `day_peak_equity` reaches `4.0%`.
- **BR-003 (Min RR)**: Enforce minimum `1:2` Risk-to-Reward (`abs(TP - Entry) >= 2.0 * abs(Entry - SL)`).
- **BR-014 / TR-036 (All-Perp $10-$150 Tier)**: Hydrate `/fapi/v1/exchangeInfo` (6h TTL) on startup; `!ticker@arr` Stage 1 funnel screens active USDT-M perps (`>= $25M` mainnet / `$1M` testnet 24h volume) into Top-12 `@kline_15m` + `@bookTicker` streams. Allow `$5` `minNotional` contracts for `$10-$150` accounts with `<= 5x` leverage and `1.5%-3.0%` SL bounds (`BR-022`, `BR-023`).
- **BR-015 / TR-033 (Profit Protection)**: Stage 1 Breakeven ratchet at `+0.85R` (`entry + fee_buffer`), Stage 2 ATR trailing stop (`1.2x ATR`) at `+1.5R`. Atomic SL ratchet places replacement `STOP_MARKET` first before cancelling old `algoId`, and persists immutable `trades.initial_sl_dist` across restarts.
- **BR-017 (Anti-FOMO Cooldown)**: 30-minute cooldown after trade exit (`POST_TRADE_COOLDOWN_SECONDS=1800`).
- **BR-020 / BR-024 (Regime Alignment)**: Align trade direction with macro regime; allow extreme counter-trend reversal only at `RSI <= 25` (LONG) or `RSI >= 75` (SHORT).

## Engineering & Safety Patterns
- **TR-002 / TR-024 (Fail-Closed Brackets & Precision SSOT)**: Use `/fapi/v1/algoOrder` for `STOP_MARKET` and `TAKE_PROFIT_MARKET`, verify `LIMIT`/`POST_ONLY` fill status before bracket placement, and quantize ticks/steps strictly via `src/backend/utils/precision.py` (`Decimal`). If SL placement fails after retry, immediately settle exit via `settle_and_record_exit()`.
- **TR-029 / TR-030 (Reflection Firewall)**: Run `ReflectionAuditAgent.sanitize_strategy_adjustments()` on write and read to prevent prompt poisoning (`< 1.5%` SL, `> 5x` leverage, or unmeasured timeframes).
- **TR-032 / IMP-04 (Ban Resilience & Warmup Gate)**: Respect `BinanceFuturesClient.is_banned()`, pace REST calls, defer AI Council evaluation until `MIN_INDICATOR_WARMUP_CANDLES` (30 genuine candles) without synthetic candle distortion, and never overwrite SQLite open trades on transient API timeouts.
- **DR-001 (SQLite Concurrency)**: Enforce `PRAGMA journal_mode=WAL`, `busy_timeout=5000`, off-loop serialized writes (`asyncio.to_thread` + `_write_thread_lock`), and atomic `WHERE id = ? AND status = 'OPEN'` guards.
