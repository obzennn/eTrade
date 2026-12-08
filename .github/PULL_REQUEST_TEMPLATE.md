## Summary

<!-- Jelaskan singkat perubahan yang dibuat dan alasan/referensi (mis. BF-xx, ADJ-xx, IMP-xx, atau PM-xxx). -->

## Verification Gate Checklist

- [ ] `python -m pytest tests/ -v --cov=src/backend --cov-fail-under=70` lulus tanpa test yang gagal/dilewati
- [ ] `python scripts/secret_scan.py` melaporkan `ZERO HARDCODED SECRETS DETECTED`
- [ ] Di `src/frontend`: `npx tsc --noEmit`, `npm run lint`, dan `npm run build` semuanya exit `0`
- [ ] Tidak ada file sensitif (`.env`, `*.db`, `*.log`, `.dev/`) yang masuk ke commit

## Trading Invariants Checklist

- [ ] `MIN_SL_PCT >= 1.5%` & `MAX_SL_PCT <= 3.0%` tetap terjaga
- [ ] `MAX_LEVERAGE <= 5x` & `MIN_RR_RATIO >= 2.0` tetap terjaga
- [ ] Daily killswitch (`4.0%`), fail-closed Algo `STOP_MARKET` (`TR-024`), dan gate `is_banned()` tidak diperlemah
- [ ] Kontrak API (`contracts/openapi.yaml`) dan dokumentasi terkait ikut disinkronkan jika ada perubahan interface
