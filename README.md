# eTrade

Bot trading otomatis untuk Binance USD-M Futures yang berjalan lokal (`127.0.0.1`), dilengkapi dashboard web Next.js 15 dan backend FastAPI.

Bot memantau pair perpetual lewat WebSocket, mengevaluasi struktur market setiap penutupan candle 15 menit (`15m`), lalu mengeksekusi order dengan batas risiko yang dikontrol secara deterministik. Semua riwayat trade dan catatan evaluasi disimpan di SQLite lokal (`data/etrade.db`).

## Cara Kerja

Setiap penutupan candle `15m`, kandidat pair dari screener diproses berurutan oleh 5 modul di `src/backend/agents/`:

1. **Macro Sentiment** (deterministik): membaca funding rate, momentum 24 jam, dan posisi harga terhadap `EMA 200` untuk menentukan kondisi market (`BULLISH`, `BEARISH`, atau `VOLATILE_SIDEWAYS`).
2. **Quant Strategy** (Groq LLM opsional, ada fallback rule-based): mengecek struktur Order Block, Fair Value Gap (FVG), `EMA 200`, `RSI (14)`, RVOL, dan `ATR (14)` untuk menyusun setup `LONG`/`SHORT` lengkap dengan Stop Loss dan Take Profit.
3. **Risk Veto** (deterministik): memvalidasi apakah setup boleh dieksekusi. Order langsung ditolak jika drawdown harian sudah menyentuh batas, rasio Risk-to-Reward di bawah `1:2`, arah transaksi melawan tren makro, atau bot sedang dalam masa jeda setelah 2 loss beruntun. Modul ini juga menghitung ukuran lot untuk modal kecil (`$10-$150`) dan menyesuaikan leverage.
4. **Execution Sniper** (deterministik): memeriksa spread dan order book imbalance dari `@bookTicker` untuk memilih tipe order (`POST_ONLY` GTX, `LIMIT` GTC, atau `MARKET`).
5. **Reflection Audit** (jalan setelah posisi ditutup): mencatat ringkasan hasil trade (`WIN`, `LOSS`, `BREAKEVEN`) ke tabel `agent_reflections` di SQLite sebagai referensi evaluasi berikutnya.

Jika `GROQ_API_KEY` tidak diisi atau API sedang limit/offline, bot otomatis beralih ke logika rule-based tanpa menghentikan loop monitoring.

## Pengaturan Risiko Default

Parameter ini bisa diubah lewat `.env`:

| Parameter | Nilai Default | Keterangan |
| :--- | :--- | :--- |
| Risiko per trade | `1.5%` (maks `$35`) | Batas rugi per posisi terhadap total equity |
| Jarak Stop Loss | `1.5%` - `3.0%` | Disesuaikan dengan ATR, tidak boleh di bawah 1.5% |
| Risk-to-Reward minimum | `1:2` (`2.0`) | Take Profit minimal 2x jarak Stop Loss |
| Leverage | `2x` - `5x` | Dihitung dinamis dari jarak SL, dibatasi maksimal `5x` |
| Daily drawdown killswitch | `4.0%` | Menghentikan entri baru selama 24 jam jika tercapai |
| Breakeven ratchet | `+0.85R` | Menggeser SL ke harga entri + buffer fee |
| ATR trailing stop | `+1.5R` | Mulai trailing `1.2x ATR` di belakang harga puncak |
| Cooldown setelah exit | `30 menit` | Jeda wajib sebelum mengevaluasi setup baru |

Selain itu, tersedia tombol **KILLSWITCH** di navbar dashboard untuk membatalkan semua open order dan menutup posisi aktif seketika lewat `POST /api/v1/panic`, serta sinkronisasi ulang posisi Binance-SQLite saat startup.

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
# Jalankan unit & integration tests (terisolasi dari DB produksi)
python -m pytest tests -q

# Cek ringkasan performa & statistik trade dari SQLite
python scripts/deep_bot_audit.py

# Pindai kebocoran API key atau kredensial di codebase
python scripts/secret_scan.py
```

Untuk verifikasi frontend di `src/frontend/`:

```powershell
npx tsc --noEmit
npm run lint
npm run build
```

## Struktur Direktori

```text
eTrade/
├── contracts/openapi.yaml       # Spesifikasi REST API & WebSocket
├── data/etrade.db               # Database SQLite WAL (dibuat saat runtime, gitignored)
├── docs/                        # Catatan arsitektur, aturan trading, dan skema DB
├── infra/docker/                # Dockerfile backend/frontend & docker-compose.yml
├── scripts/
│   ├── deep_bot_audit.py        # Laporan statistik trade dari SQLite
│   └── secret_scan.py           # Pemindai kredensial hardcoded
├── src/
│   ├── backend/                 # FastAPI, TradingBot, 5 modul agent, & client Binance
│   └── frontend/                # Dashboard Next.js 15 + Tailwind CSS v4
├── tests/                       # Suite pytest (unit & integration)
├── run.py                       # Launcher CLI (start, --status, --stop)
├── start_etrade.ps1             # Shortcut launcher PowerShell
└── stop_etrade.ps1              # Shortcut stop PowerShell
```

## Disclaimer

Proyek ini dibuat untuk keperluan pribadi dan eksplorasi teknis. Perdagangan crypto futures berisiko tinggi; selalu uji konfigurasi Anda di Binance Testnet dan pahami kode sebelum menjalankannya dengan dana riil.

## Lisensi

Dirilis di bawah lisensi [MIT](LICENSE).
