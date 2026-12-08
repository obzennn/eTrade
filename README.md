# eTrade

[![CI](https://github.com/obzennn/eTrade/actions/workflows/ci.yml/badge.svg)](https://github.com/obzennn/eTrade/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green.svg)

Bot trading otomatis untuk Binance USD-M Futures yang berjalan lokal (`127.0.0.1`), dilengkapi dashboard web Next.js 15 dan backend FastAPI.

Bot memantau pair perpetual lewat WebSocket, mengevaluasi struktur market setiap penutupan candle 15 menit (`15m`), lalu mengeksekusi order dengan batas risiko yang dikontrol secara deterministik. Semua riwayat trade, snapshot equity, dan catatan evaluasi disimpan di SQLite lokal (`data/etrade.db`).

## Arsitektur Singkat

```mermaid
flowchart LR
    WS["Binance Futures WS (!ticker@arr, @kline_15m, @bookTicker)"] --> DF["DataFetcher (Warmup Gate >= 30 candles)"]
    DF --> MS["MarketScreener (Stage 0-2 All-Perp Funnel)"]
    MS --> AC["Hybrid 5-Agent Council (Macro / Quant / Risk / Sniper / Reflection)"]
    AC --> EX["ExecutionService (Decimal SSOT + Fail-Closed Algo SL/TP)"]
    EX --> DB["SQLite WAL (Serialized Worker + Atomic Settlement)"]
    DB --> UI["Next.js 15 Terminal (WS Live MtM Equity)"]
```

## Cara Kerja

Setiap penutupan candle `15m`, kandidat pair dari screener diproses berurutan oleh 5 modul di `src/backend/agents/`:

1. **Macro Sentiment** (deterministik): membaca funding rate, momentum 24 jam, dan posisi harga terhadap `EMA 200` untuk menentukan kondisi market (`BULLISH`, `BEARISH`, atau `VOLATILE_SIDEWAYS`).
2. **Quant Strategy** (Groq LLM opsional, ada fallback rule-based): mengecek struktur Order Block, Fair Value Gap (FVG) direksional, `EMA 200`, `RSI (14)`, RVOL, dan `ATR (14)` untuk menyusun setup `LONG`/`SHORT` lengkap dengan Stop Loss dan Take Profit.
3. **Risk Veto** (deterministik): memvalidasi apakah setup boleh dieksekusi. Order langsung ditolak jika drawdown harian sudah menyentuh batas, rasio Risk-to-Reward di bawah `1:2`, arah transaksi melawan tren makro, atau bot sedang dalam masa jeda setelah 2 loss beruntun. Modul ini juga menghitung ukuran lot untuk modal kecil (`$10-$150`) dengan step/notional presisi `Decimal` dan leverage dinamis.
4. **Execution Sniper** (deterministik): memeriksa spread dan order book imbalance dari `@bookTicker` untuk memilih tipe order (`POST_ONLY` GTX, `LIMIT` GTC, atau `MARKET`).
5. **Reflection Audit** (jalan setelah posisi ditutup): mencatat ringkasan hasil trade (`WIN`, `LOSS`, `BREAKEVEN`) ke tabel `agent_reflections` di SQLite sebagai referensi evaluasi berikutnya (dilindungi sanitizer firewall anti-bypass).

Jika `GROQ_API_KEY` tidak diisi atau API sedang limit/offline, bot otomatis beralih ke logika rule-based tanpa menghentikan loop monitoring.

## Keamanan & Reliability (`v1.1.0`)

- **Verified Entry Fill Lifecycle (`PM-056`)**: Order `LIMIT`/`POST_ONLY` dipolling singkat sebelum dianggap terbuka; order yang tetap `NEW` (0 fill) dibatalkan tanpa kejar `MARKET`, sedangkan partial fill dijaga tepat sesuai `executedQty`.
- **Atomic SL Ratchet & Fail-Closed Brackets**: Stage 1 Breakeven dan Stage 2 Trailing menempatkan `STOP_MARKET` pengganti dulu baru membatalkan `algoId` SL lama tanpa menyentuh TP; jika SL entry ditolak bursa (`TR-024`), posisi langsung ditutup lewat SSOT settlement.
- **`Decimal` Precision SSOT**: Kuantisasi tick/step bursa (termasuk tick non-kelipatan 10 seperti `0.05` dan `0.5`) terpusat di [precision.py](src/backend/utils/precision.py).
- **Multi-Pair Monitoring & Persistensi `initial_sl_dist`**: Setiap posisi aktif di multi-pair tetap mendapat monitoring BE/Trailing/Stagnation dan jarak 1R awal dipersist di SQLite sehingga akurat setelah restart.
- **Non-Blocking Serialized SQLite WAL + Warmup Gate**: Operasi tulis SQLite dijalankan off-loop secara terserialisasi (`asyncio.to_thread` + `_write_thread_lock`) dengan transisi `OPEN -> CLOSED` atomik; evaluasi AI Council menunggu buffer mencapai minimal `30` candle asli tanpa distorsi candle sintetis.
- **WS-First Terminal + Live MtM Equity**: Frontend menghitung ulang `unrealized_pnl`, `total_equity`, `daily_pnl`, dan `daily_drawdown_pct` secara real-time saat tick `kline_update` masuk, dengan dukungan `emergency_panic` dan rate-limit cooldown circuit breaker (`is_banned()`).

## Pengaturan Risiko Default

Parameter ini bisa diubah lewat `.env`:

| Parameter | Nilai Default | Keterangan |
| :--- | :--- | :--- |
| Risiko per trade | `1.5%` (maks `$35`) | Batas rugi per posisi terhadap total equity |
| Jarak Stop Loss | `1.5%` - `3.0%` | Disesuaikan dengan ATR, tidak boleh di bawah 1.5% |
| Risk-to-Reward minimum | `1:2` (`2.0`) | Take Profit minimal 2x jarak Stop Loss |
| Leverage | `2x` - `5x` | Dihitung dinamis dari jarak SL, dibatasi maksimal `5x` |
| Daily drawdown killswitch | `4.0%` | Menghentikan entri baru selama 24 jam jika tercapai (persisten lintas restart) |
| Breakeven ratchet | `+0.85R` | Menggeser SL ke harga entri + buffer fee |
| ATR trailing stop | `+1.5R` | Mulai trailing `1.2x ATR` di belakang harga puncak |
| Cooldown setelah exit | `30 menit` | Jeda wajib sebelum mengevaluasi setup baru |

Selain itu, tersedia tombol **KILLSWITCH** di navbar dashboard untuk membatalkan semua open order dan menutup posisi aktif seketika lewat `POST /api/v1/panic`, serta rekonsiliasi otomatis posisi Binance-SQLite saat startup dan runtime.

## Kebutuhan

- Python `3.11+`
- Node.js `20+`
- API Key Binance Futures (disarankan mulai dari **Testnet**)
- Groq API Key (opsional, untuk inference LLM di `QuantStrategyAgent` dan `ReflectionAuditAgent`)
- Discord Webhook URL (opsional, untuk notifikasi entri/exit/error)

## Menjalankan Secara Lokal

### 1. Siapkan `.env`

```bash
cp .env.example .env
```

Isi `TESTNET_API_KEY` dan `TESTNET_API_SECRET` di `.env` (default `TRADING_MODE=testnet`). Kalau file `.env` belum ada, `run.py` juga akan menyalin `.env.example` secara otomatis saat pertama kali dijalankan.

### 2. Jalankan Backend & Dashboard

Di Windows PowerShell:

```powershell
.\start_etrade.ps1
# atau langsung:
python run.py
```

Perintah tersebut menjalankan dashboard Next.js di `http://localhost:3000` (background) dan backend FastAPI + bot di `http://127.0.0.1:5000` (foreground). Tab browser bisa ditutup kapan saja; bot tetap jalan selama proses `run.py` di terminal masih aktif.

Untuk mengecek status atau menghentikan proses:

```powershell
python run.py --status

.\stop_etrade.ps1
# atau:
python run.py --stop
```

### Alternatif Docker

```bash
docker compose -f infra/docker/docker-compose.yml up -d --build
```

## Pengujian & Audit

```powershell
# Jalankan suite unit & integration tests beserta cek coverage CI (>= 70%)
python -m pytest tests/ -q --cov=src/backend --cov-fail-under=70

# Cek ringkasan performa & statistik trade dari SQLite
python scripts/deep_bot_audit.py

# Pindai kebocoran API key atau kredensial di codebase
python scripts/secret_scan.py
```

Baseline terbaru: **268 tests passed** (`80%` backend coverage) dan **0 hardcoded secrets detected**.

Untuk verifikasi frontend di `src/frontend/`:

```powershell
npx tsc --noEmit
npm run lint
npm run build
```

## Struktur Direktori

```text
eTrade/
├── .github/workflows/ci.yml     # GitHub Actions CI (pytest + secret_scan + Next.js build)
├── contracts/openapi.yaml       # Spesifikasi REST API & WebSocket
├── data/etrade.db               # Database SQLite WAL (dibuat saat runtime, gitignored)
├── docs/                        # Arsitektur, aturan trading, skema DB, desain workflow
├── infra/docker/                # Dockerfile backend/frontend & docker-compose.yml
├── post-mortems/                # Laporan RCA & hardening (PM-055, PM-056, PM-057, dst.)
├── scripts/
│   ├── deep_bot_audit.py        # Laporan statistik trade dari SQLite
│   └── secret_scan.py           # Pemindai kredensial hardcoded
├── src/
│   ├── backend/
│   │   ├── agents/              # Hybrid 5-Agent Council + LLMClient
│   │   ├── config/              # Konfigurasi & Brand SSOT
│   │   ├── core/                # TradingBot loop & EventBus
│   │   ├── middleware/          # Zero-Trust localhost & StandardErrorResponse handler
│   │   ├── models/              # Pydantic schemas
│   │   ├── routes/              # FastAPI REST & WebSocket endpoints
│   │   ├── services/            # BinanceFuturesClient, Execution, Risk, Screener, DB
│   │   └── utils/               # indicators.py (SSOT) & precision.py (Decimal SSOT)
│   └── frontend/                # Dashboard Next.js 15 + Tailwind CSS v4
├── tests/                       # 268 pytest unit & integration tests (hermetic)
├── CHANGELOG.md                 # Riwayat rilis
├── SECURITY.md                  # Panduan keamanan API key & Zero-Trust lokal
├── run.py                       # Launcher CLI (start, --status, --stop)
├── start_etrade.ps1             # Shortcut launcher PowerShell
└── stop_etrade.ps1              # Shortcut stop PowerShell
```

## Disclaimer

Proyek ini dibuat untuk keperluan pribadi dan eksplorasi teknis. Perdagangan crypto futures berisiko tinggi; selalu uji konfigurasi Anda di Binance Testnet, baca [SECURITY.md](SECURITY.md), dan pahami kode sebelum menjalankannya dengan dana riil.

## Lisensi

Dirilis di bawah lisensi [MIT](LICENSE).
