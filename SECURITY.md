# Security Policy — eTrade

## Model Keamanan Operasional

`eTrade` dirancang untuk deployment lokal atau private VPS dengan prinsip **Zero-Trust Localhost**:

1. **Bind Lokal (`127.0.0.1`)**: Backend FastAPI dan middleware hanya melayani trafik lokal (`127.0.0.1` / `localhost`) secara default. Jangan mengekspos port API (`5000`) ke internet publik tanpa reverse proxy ber-autentikasi (TLS + auth token).
2. **Pemisahan Kredensial**: Semua API key disimpan hanya di file `.env` (masuk `.gitignore`) dan tidak pernah ditulis ke kode sumber, log, maupun frontend bundle (`NEXT_PUBLIC_*` tidak boleh berisi rahasia).
3. **Trading Invariants Fail-Closed**:
   - `STOP_MARKET` ditempatkan via Binance Algo API segera setelah fill; kegagalan penempatan SL memicu likuidasi darurat otomatis (`TR-024`).
   - Drawdown harian `4.0%` memicu killswitch persisten lintas restart.
   - Circuit breaker rate-limit (`is_banned()`) memblokir order baru secara fail-closed saat IP terkena cooldown HTTP `418`/`429`.

## Praktik Terbaik API Key Binance

Sebelum menjalankan `TRADING_MODE=live`, terapkan konfigurasi paling minimal pada Binance API Management:

- **Aktifkan**: *Enable Reading* & *Enable Futures* saja.
- **Matikan**: *Enable Withdrawals*, *Universal Transfer*, *Spot & Margin Trading*, dan *Internal Transfer*.
- **IP Restriction**: Wajib aktifkan *Restrict access to trusted IPs only* ke IP mesin/VPS Anda.
- **Uji Testnet Dulu**: Selalu jalankan `TRADING_MODE=testnet` dan periksa log + `python scripts/deep_bot_audit.py` sebelum memakai dana riil.

## Verifikasi Sebelum Push

Jalankan pemindai kredensial sebelum melakukan commit atau push:

```powershell
python scripts/secret_scan.py
```

Pastikan `.env`, `data/*.db`, `data/*.log`, dan `.dev/` tidak pernah ter-stage di Git.

## Melaporkan Celah Keamanan

Jika Anda menemukan celah keamanan (misalnya kebocoran token, bypass validasi order, atau masalah middleware):

1. **Jangan** membuka GitHub Issue publik dengan detail eksploitasi atau contoh API key/log sensitif.
2. Laporkan secara privat melalui **GitHub Security Advisories** di repositori ini, sertakan langkah reproduksi minimal dan komponen terdampak.
