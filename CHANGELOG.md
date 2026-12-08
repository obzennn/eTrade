# Changelog

Format mengikuti prinsip [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) dan penomoran versi mengacu pada [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-08

### Security & Bug Fixes (`BF-01`–`BF-11`, `PM-056`, `PM-057`)
- **Verified Entry Fill Lifecycle (`BF-01`)**: Polling status order `LIMIT`/`POST_ONLY` sebelum dianggap terbuka; batalkan sisa unfilled order tanpa kejar `MARKET` (`Option A`), serta hitung stop-loss/take-profit berdasarkan `executedQty` aktual pada partial fill.
- **Atomic SL Ratchet (`BF-02`)**: Tempatkan Algo `STOP_MARKET` pengganti dulu baru batalkan `algoId` SL lama via `DELETE /fapi/v1/algoOrder` tanpa menyentuh order TP, disertai penanganan `-2021` atomik.
- **Fail-Closed Pre-Flight Balance & Capital Gates (`BF-03`)**: Hapus fallback saldo `$1,000` pada mode terautentikasi, dukung saldo genuine `0.0`, patuhi ban circuit-breaker (`is_client_banned()`), dan batasi promosi Min-Notional maksimal `50%` margin & `3.0%` SL risk.
- **Close-Before-Cancel & Atomic Exit Settlement (`BF-04`, `BF-05`)**: Gunakan per-symbol lock dan SQL `WHERE id = ? AND status = 'OPEN'` agar exit bersamaan tidak ganda; salurkan emergency SL abort `TR-024` lewat SSOT `settle_and_record_exit()`.
- **Multi-Symbol Runtime & Concurrency (`BF-06`, `BF-07`, `BF-10`)**: Tambahkan `_symbol_switch_lock`, candle gate per-symbol, monitoring BE/Trailing/Stagnation multi-pair, pelacakan `_watchlist_dirty` saat throttle 60 detik, proteksi `-1021`/rate-limit retry, dan persistensi `KILLSWITCH_RESET_BASELINE` lintas restart.
- **Directional SMC, PnL Reconciliation & WS UI (`BF-08`, `BF-09`, `BF-11`)**: Skor SMC direksional di `MarketScreener`, prioritas `BR-024` alpha pair `SOLUSDT` pada mode `ALL`, agregasi `userTrades` kronologis dengan cap `qty` & penghapusan double-count komisi, serta pembersihan nested state updater & WS reconnect churn di `use-trading-stream.ts`.

### Changed (`ADJ-01`–`ADJ-04`, `PRN-01`–`PRN-03`)
- **Session & Parameter Alignment (`ADJ-01`, `ADJ-02`, `ADJ-04`)**: Pisahkan `is_asia_defense` (`00:00–06:00 UTC`) dari display `is_asia` (`00:00–08:00 UTC`) agar London Open Prime tidak terpotong; selaraskan `RiskVetoAgent` `qty_precision` & fallback step `XRP` (`0.1`); urutkan rollover UTC agar fetch `live_equity` terlebih dahulu; tambah paper guard di `cancel_all_open_orders()`.
- **API & UI Contract Sync (`ADJ-03`)**: Standarisasi `StandardErrorResponse` FastAPI (`http_exception_handler`), label `"Daily PnL (MtM)"`, filter adaptif `MarketRadarTab`, cek posisi global di `/api/v1/agents/evaluate`, dan kembalikan `realized_pnl` hasil settlement dari penutupan posisi manual.
- **`/ponytail` Codebase Pruning (`PRN-01`–`PRN-03`)**: Unifikasi pembulatan harga/presisi dari 7 modul ke `src/backend/utils/precision.py`, hapus 14 pass-through indicator wrappers (default `calculate_atr` `fallback_default=0.0`), hapus dead code (`_round_price`, `get_latest_features`, `poll_interval`, `SymbolSpec.to_dict`/`__getitem__`, cabang ban unreachable, `Event`/`EventBus.unsubscribe`), dan konsolidasikan orphan position adoption ke `TradingBot._adopt_orphaned_position()`.

### Added (`IMP-01`–`IMP-04`)
- **`Decimal` Tick & Step Quantization SSOT (`IMP-01`)**: Menambahkan `quantize_to_tick()` dan `quantize_qty_to_step()` di `src/backend/utils/precision.py` (mendukung tick/step non-kelipatan 10 seperti `0.05` dan `0.5`) untuk `BinanceFuturesClient`, `QuantStrategyAgent`, `ExecutionSniperAgent`, `RiskVetoAgent`, dan `ExecutionService`.
- **Persisted `initial_sl_dist` (`IMP-02`)**: Menambahkan kolom + migrasi idempoten `trades.initial_sl_dist` di SQLite untuk hidrasi jarak 1R yang presisi setelah restart.
- **Serialized Non-Blocking DB Write Worker (`IMP-03`)**: Menserialisasikan semua write SQLite off-loop melalui `asyncio.to_thread` + `_write_thread_lock` dan menambah guard `AND status = 'OPEN'` di `update_trade_stop_loss()`.
- **Warmup Indicator Gate & Live MtM WS Equity (`IMP-04`)**: Menghapus candle sintetis `_expand_buffer_synthetic()`, mewajibkan `MIN_INDICATOR_WARMUP_CANDLES = 30` sebelum AI Council mengevaluasi entry baru, serta menghitung ulang live `total_equity`, `daily_pnl`, `peak_equity`, dan `daily_drawdown_pct` di `use-trading-stream.ts`.
- **Test & GitHub Hygiene**: Menambahkan 37 regression unit tests baru (total **268 tests passed**, **80% backend coverage**), `CHANGELOG.md`, `SECURITY.md`, dan template PR/Issue `.github/`.

## [1.0.0] - 2026-12-05

### Added
- Rebrand penuh menjadi **eTrade** dengan Brand SSOT di `src/backend/config/settings.py` dan migrasi database ke `data/etrade.db`.
- Stage 0–2 All-Perp Market Screener (`exchangeInfo` 6h TTL, `!ticker@arr`, Top-12 `@kline_15m` + `@bookTicker`).
- Hybrid 5-Agent Council (`Macro`, `Risk`, `Sniper` deterministik; `Quant`, `Reflection` Groq LLM opsional dengan fallback rule-based).
- Terminal Next.js 15 modular dengan WebSocket streaming, backtester OHLCV 15m, dan CI GitHub Actions.
