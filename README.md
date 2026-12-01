# ⚡ TradeEngine — Autonomous AI Crypto Trading Engine

**TradeEngine** adalah mesin perdagangan algoritmik *crypto futures* (Binance USDⓈ-M) otonom berarsitektur **Zero-Trust** yang ditenagai oleh **5-Agent AI Trading Council** (Groq Cloud LPU + Deterministic Algorithmic Fallback).

Sistem ini dirancang untuk beroperasi **24/7 di background**, mengevaluasi struktur pasar menggunakan **Smart Money Concepts (SMC)** pada penutupan *candle* 15 menit (`15m`), menerapkan manajemen risiko institusional dengan hak **Veto mutlak**, serta memelihara memori pembelajaran pasca-transaksi (*Dual-Horizon Retrospective Memory*) di database SQLite (mode WAL).

---

## 🧠 Arsitektur 5-Agent AI Trading Council

Setiap potensi transaksi pada penutupan *candle* 15 menit dievaluasi secara berurutan oleh 5 agen spesialis yang dikoordinasikan oleh `AgentCouncilCoordinator`:

### 1. **`MacroSentimentAgent` (Deterministic Regime Analyst — 0 LLM Calls)**:
   Menganalisis *funding rate*, momentum harga 24 jam, dan jarak terhadap `EMA 200` untuk mengklasifikasikan rezim pasar (`BULLISH`, `BEARISH`, atau `VOLATILE_SIDEWAYS`).
2. **`QuantStrategyAgent` (Quantitative & SMC Strategist — Primary LLM)**:
   Mengevaluasi struktur **Smart Money Concepts** (*Order Block* & *Fair Value Gap / FVG* direksional), `EMA 200`, `RSI (14)`, *Relative Volume (RVOL)*, dan `ATR (14)`. Menentukan *Entry*, *Stop Loss* (`1.5%–3.0%` / `2.0x ATR`), dan *Take Profit* dengan rasio minimum **1:2 Risk-to-Reward** (`BR-003`, `BR-022`).
3. **`RiskVetoAgent` (Deterministic Chief Risk Officer — 0 LLM Calls)**:
   Memegang **hak Veto mutlak**. Menolak transaksi jika:
   - *Daily Drawdown* mencapai batas *killswitch* **4.0%** (`BR-002`)
   - Rasio *Risk-to-Reward* di bawah **1:2** (`BR-003`)
   - Terjadi *Counter-Trend* terhadap rezim makro (`BR-020`, `BR-024`)
   - Sedang dalam jeda *Consecutive Loss Circuit Breaker* (2x *loss* berturut-turut = jeda 2 jam)
   - Menghitung ukuran posisi (*lot sizing*) untuk profil modal `$10–$150` (`minNotional` promotion) dan *leverage* dinamis (`2x`–`5x`, batas atas `5x`).
4. **`ExecutionSniperAgent` (Deterministic Order Flow Router — 0 LLM Calls)**:
   Menganalisis *bid-ask spread* dan *Order Book Imbalance (OBI)* dari `@bookTicker` untuk memilih tipe eksekusi optimal (`POST_ONLY` GTX, `LIMIT` GTC, atau `MARKET`) beserta `suggested_price` terkuantisasi `tick_size`.
5. **`ReflectionAuditAgent` (Post-Trade Auditor & Continuous Learner — LLM on Close)**:
   Melakukan audit *post-mortem* otomatis setiap kali transaksi ditutup (`WIN`, `LOSS`, `BREAKEVEN`), menyimpan evaluasi ke tabel `agent_reflections` dengan firewall sanitasi, dan menyuntikkan pelajaran historis (*Dual-Horizon Retrospective Memory*) ke evaluasi transaksi berikutnya.

---

## 🛡️ Fitur Keamanan & Manajemen Risiko Institusional

- **Multi-Tier AI Inference Cascade**:
  - **Tier 1A**: Groq Cloud LPU Primary (`openai/gpt-oss-120b`) — inferensi ultra-cepat `< 400ms` (1 call per evaluasi candle di `QuantStrategyAgent`)
  - **Tier 1B**: Groq Cloud LPU Fast Fallback (`openai/gpt-oss-20b`) saat *rate limit* (`429`)
  - **Tier 2**: Deterministic Algorithmic Rule-Based Fallback (memastikan sistem tidak pernah mati meski tanpa koneksi LLM)
- **2-Stage Dynamic Profit Protection (`BR-015`)**:
  - **Stage 1 (Breakeven Ratchet)**: Menggeser *Stop Loss* ke harga *Entry + Fee Buffer* saat profit mencapai `+0.85R` (mengunci *Zero Risk*).
  - **Stage 2 (ATR Trailing Stop)**: Mengaktifkan *Trailing Stop* dinamis (`1.2x ATR` di belakang harga puncak) saat profit mencapai `+1.5R`.
- **Self-Healing Position Reconciliation (`BR-009`)**:
  Sinkronisasi 2 arah otomatis antara posisi aktif Binance Futures dan database SQLite saat *startup* maupun *runtime* (menutup *ghost trades* dan mengadopsi posisi yatim dengan proteksi Algo Order `STOP_MARKET` & `TAKE_PROFIT_MARKET`).
- **All-Perp Stage 0–2 Market Funnel & Real OHLCV Backtester**:
  Stage 0 `/fapi/v1/exchangeInfo` (6h TTL), Stage 1 `!ticker@arr` All-Perp Radar, dan Stage 2 Top-12 `@kline_15m` + `@bookTicker` ter-multiplex untuk modal `$10–$150`, dilengkapi **15m OHLCV Candle Backtester** (`POST /api/v1/backtest/run`) dan **Historical Trade Audit** (`GET /api/v1/trades/audit`).
- **Emergency Panic Button & Daily Killswitch**:
  Tombol **KILLSWITCH** satu klik di dashboard web untuk membatalkan seluruh *open order* dan menutup semua posisi terbuka secara instan.

---

## 🚀 Cara Menjalankan (Single-Terminal Launcher)

### 1. Konfigurasi `.env`
Salin `.env.example` menjadi `.env` (otomatis dibuat jika belum ada saat menjalankan `run.py`):
```bash
cp .env.example .env
```
Isi kredensial **Binance Futures Testnet / Live**, **Groq API Key** (opsional untuk mode hybrid), dan **Discord Webhook URL** di file `.env`.

### 2. Menjalankan TradeEngine
Gunakan *launcher* satu klik pada Windows PowerShell / Command Prompt:
```powershell
.\start_tradeengine.ps1
# atau
python run.py
```
Perintah di atas akan:
1. Menjalankan **Next.js 15 Web Dashboard** di *background* pada `http://localhost:3000`
2. Membuka *browser* secara otomatis ke `http://localhost:3000`
3. Menjalankan **FastAPI Backend & Autonomous TradingBot** di terminal utama pada `http://127.0.0.1:5000`

> **Catatan Operasional 24/7**: Anda bebas menutup tab *browser* kapan saja. Selama terminal utama tetap berjalan, `TradeEngine` tetap aktif memantau pasar, mengelola *Stop Loss / Take Profit*, dan mengirim notifikasi ke Discord.

### 3. Cek Status & Menghentikan Sistem
```powershell
# Cek status sistem & posisi terbuka via CLI
python run.py --status

# Menghentikan seluruh proses backend (:5000) & frontend (:3000)
.\stop_tradeengine.ps1
# atau
python run.py --stop
```

---

## 🧪 Pengujian & Audit Keamanan

Jalankan seluruh rangkaian pengujian (*227 Unit & Integration Tests*) dan pemindaian keamanan:
```powershell
# Jalankan test suite lengkap
python -m pytest tests -q

# Jalankan audit performa trading mendalam dari SQLite
python scripts/deep_bot_audit.py

# Jalankan pemindaian kebocoran kredensial (SecOps)
python scripts/secret_scan.py
```

---

## 📂 Struktur Direktori Proyek

```text
TradeEngine/
├── contracts/
│   └── openapi.yaml             # Kontrak REST & WebSocket API (OpenAPI 3.1.0)
├── data/
│   └── tradeengine.db           # Database SQLite WAL (trades, agent_logs, reflections, pnl_snapshots)
├── docs/                        # Living Documentation (PRD, ARCHITECTURE, DESIGN, SCHEMA, RULES)
├── handoffs/                    # Dokumen serah terima tata kelola multi-fase
├── infra/                       # Konfigurasi Docker & CI/CD Pipeline
├── scripts/
│   ├── deep_bot_audit.py        # Utilitas audit statistik & performa trading SQLite
│   └── secret_scan.py           # Pemindai keamanan kredensial & API key
├── src/
│   ├── backend/                 # FastAPI Server, TradingBot, 5-Agent Council, & Binance Services
│   └── frontend/                # Next.js 15 App Router Dashboard (Tailwind CSS v4)
├── tests/
│   ├── integration/             # Pengujian endpoint REST API & alur kerja bot
│   └── unit/                    # Pengujian unit terisolasi per domain
├── run.py                       # Single-Terminal CLI Launcher & Process Manager
├── start_tradeengine.ps1        # PowerShell One-Click Launcher
└── stop_tradeengine.ps1         # PowerShell Graceful Stopper
```
