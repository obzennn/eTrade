# eTrade Design Specifications & EGM Playbook Index

> **Artifact Directory**: Temporary EGM drafts, brainstorm briefs, and review/drift reports live in `.dev/egm/` (git-ignored). Only approved, permanent specifications are saved here under `docs/designs/`.

---

## 1. Design Document Index

| Doc | Status | Scope | Last Verified |
| :--- | :--- | :--- | :--- |
| *(Belum ada spec baru)* | — | Gunakan `/egm:egm-brainstorm` -> `/egm:egm-draft` -> `/egm:egm-review` -> `/egm:egm-resolve` untuk menyimpan spec fitur besar baru di `docs/designs/<slug>.md` dan daftarkan di sini. | — |

### Living Baseline Docs
- [System Architecture](../ARCHITECTURE.md)
- [Business & Operational Rules](../RULES.md)
- [Database Schema](../SCHEMA.md)
- [Pipeline State](../../STATE.md)
- [Golden Invariants](../../swarm_knowledge_base.md)
- [API Contract](../../contracts/openapi.yaml)

---

## 2. EGM Quick-Start Prompt Templates (Copy-Paste Ready)

Gunakan template berikut sesuai skenario agar sesi tetap hemat token (menggunakan skill [06-etrade-elephant](../../.agents/skills/06-etrade-elephant/SKILL.md)):

### Template 0: Codebase Discovery & Triage ("Cari Apa yang Salah / Perlu Diperbaiki")
*(Entry point saat belum tahu mana yang perlu di-prune, adjustment, bug fix, atau improve. **Read-Only** — tidak mengubah kode apa pun.)*
```text
Gunakan skill 06-etrade-elephant untuk Discovery & Triage Audit [Fokus: Full Repo | Backend Engine | Trading Agents | Frontend Terminal | Docs & Hygiene]:
1. Elephant query codebase-memory-mcp (hotspots, boundaries, dan fungsi/method dengan 0 caller) -> tulis ringkasan 60-90 baris ke .dev/egm/health_snapshot_<YYYY-MM-DD>.md + pilih GoldfishContext (4-6 file inti + swarm_knowledge_base.md).
2. Jalankan /egm:egm-review-loop secara paralel across 3 lensa (read-only):
   - design_critic (Standard: ./swarm_knowledge_base.md) -> cari Bug Kritis & Risk Gap
   - zoom_out (Standard: zoom-out-standard) -> cari kandidat Prune & bloat (/ponytail)
   - codebase_details (Standard: ./docs/RULES.md) -> cari Adjustment & rule/SSOT drift
   (Opsional: tambahkan inventive_catalyst untuk menggali ide Improve strategi/payoff)
3. Triase hasil (verifikasi file:line aktual, buang false positive & Nit kosmetik) -> tulis ke .dev/egm/triage_board_<YYYY-MM-DD>.md dalam 4 bucket:
   - BUG FIX (arahkan ke Template 5 atau fix langsung)
   - ADJUSTMENT (arahkan ke Template 2)
   - PRUNE (arahkan ke Template 4)
   - IMPROVE (arahkan ke Template 1 / Template 3)
4. JANGAN ubah file kode apa pun. Tampilkan ringkasan prioritas dan tunggu pilihan saya.
```

### Template 1: Major Improve / Fitur Baru (Full SDD + Resolve)
```text
Gunakan skill 06-etrade-elephant dan jalankan /egm:egm-brainstorm untuk fitur baru berikut:
[jelaskan ide fitur & masalah yang ingin dipecahkan]

Context baseline: STATE.md, swarm_knowledge_base.md, docs/RULES.md.
Pre-filter file kode terkait via codebase-memory-mcp sebelum spawn Goldfish.
Simpan artefak sementara di .dev/egm/.
```
Setelah brief disetujui -> susun spec:
```text
/egm:egm-draft .dev/egm/concepts_brief.md
```
Lalu audit sesuai kebutuhan preset (`uninterrupted` | `interactive` | `feature_spec` untuk Stages 5–8 saja | `implementation` untuk Stage 9 pre-coding gate saja):
```text
/egm:egm-review .dev/egm/design_draft.md
Step: uninterrupted
GoldfishContext: sertakan swarm_knowledge_base.md + 3-6 file kode inti hasil codebase-memory-mcp.
```
Tutup review dengan triase & konvergensi (maks 1x re-audit):
```text
/egm:egm-resolve .dev/egm/design_draft.md
Klasifikasikan temuan ke PROPOSE FIX / CONTEST (dengan bukti file:symbol) / ESCALATE / DECLINE (Nit melanggar /ponytail).
Setelah disetujui, simpan spec final ke docs/designs/<slug>.md dan daftarkan di docs/designs/SITEMAP.md.
```

### Template 2: Adjustment / Parameter & Strategi Tuning (Targeted + Custom Standard)
```text
Gunakan skill 06-etrade-elephant:
1. Tulis ringkasan perubahan (20-50 baris: alasan, nilai lama vs baru, dampak ke BR/TR, rencana test/backtest) ke .dev/egm/adj_<topik>.md.
2. Query codebase-memory-mcp untuk memilih 3-5 file sumber yang terdampak + swarm_knowledge_base.md sebagai GoldfishContext.
3. Jalankan /egm:egm-review-loop pada .dev/egm/adj_<topik>.md:
   - SemanticTarget: full file (atau nama header spesifik, mis. "## Proposed Changes", untuk hemat token)
   - Reviewers: [design_critic, codebase_details] (tambahkan inventive_catalyst jika ada trade-off keras)
   - Standards: { design_critic: ./swarm_knowledge_base.md, codebase_details: feature-spec-standard }
   - Catatan pengecualian invariant (jika sengaja menguji perubahan invariant): [isi atau "tidak ada"]
4. Tutup dengan /egm:egm-resolve (maks 1x re-audit), lalu validasi lewat pytest & POST /api/v1/backtest/run.
```

### Template 3: Quant Strategy / Backtest Experiment Pitch (`heilmeier-standard`)
```text
Gunakan skill 06-etrade-elephant untuk menyusun dan menguji proposal eksperimen strategi baru di .dev/egm/pitch_<strategi>.md:
1. Pastikan dokumen menjawab 8 Heilmeier Catechism Questions (Objectives bebas jargon, State of the Art, New Approach, Impact, Risks, Cost/Groq token budget, Timeline, Metrics & Backtest Exams).
2. Jalankan /egm:egm-review-loop pada .dev/egm/pitch_<strategi>.md:
   - SemanticTarget: full file
   - Reviewers: [design_critic, inventive_catalyst]
   - Standards: { design_critic: heilmeier-standard, inventive_catalyst: ./swarm_knowledge_base.md }
   - GoldfishContext: [swarm_knowledge_base.md, src/backend/agents/quant_agent.py, src/backend/services/backtest_service.py]
3. Jalankan /egm:egm-resolve sebelum menulis kode strategi atau backtest baru.
```

### Template 4: Prune & `/ponytail` Cleanup (`zoom-out-standard`)
```text
Gunakan skill 06-etrade-elephant untuk Prune Audit pada [target modul / fitur]:
1. Cek caller inbound di codebase-memory-mcp (pastikan 0 caller atau aman dihapus).
2. Tulis daftar kandidat prune di .dev/egm/prune_<topik>.md.
3. Jalankan /egm:egm-review-loop:
   - SemanticTarget: full file
   - Reviewers: [zoom_out, codebase_details]
   - Standards: { zoom_out: zoom-out-standard }
   - GoldfishContext: [STATE.md, .agents/AGENTS.md, file target]
4. Jalankan /egm:egm-resolve lalu eksekusi cleanup & verification gate.
```

### Template 5: Critical Bug Fix / Post-Mortem RCA (`implementation-readiness-standard`)
```text
Gunakan skill 06-etrade-elephant untuk RCA bug kritis berikut:
[jelaskan gejala bug / log error]

1. Lacak call chain via codebase-memory-mcp dan tulis draft RCA + rencana patch ke post-mortems/PM-XXX-<slug>.md (atau .dev/egm/fix_<slug>.md).
2. Sebelum menyentuh kode engine, jalankan /egm:egm-review-loop:
   - SemanticTarget: ## Detailed Implementation Plan (atau full file)
   - Reviewers: [design_critic, implementation_readiness, codebase_details]
   - Standards: { design_critic: ./swarm_knowledge_base.md, implementation_readiness: implementation-readiness-standard }
   - GoldfishContext: [swarm_knowledge_base.md, file sumber terkait, unit test terkait]
Fokuskan audit pada second-order failures (rate-limit ban, race condition WS, partial fill, SQLite lock).
3. Jalankan /egm:egm-resolve sebelum patch kode dan tulis regression test.
```

### Template 6: Living Docs / Contract Quality Audit (`re-implementation-standard`)
```text
Gunakan skill 06-etrade-elephant untuk mengaudit kualitas & kejelasan [docs/RULES.md | docs/ARCHITECTURE.md | contracts/openapi.yaml | post-mortems/PM-XXX.md]:
1. Jalankan /egm:egm-review-loop:
   - SemanticTarget: [nama header section atau "full file"]
   - Reviewers: [comprehension, codebase_details, structural, style]
   - Standards: { codebase_details: re-implementation-standard, structural: re-implementation-standard }
   - GoldfishContext: [3-6 file kode yang dirujuk oleh section target]
2. Tutup dengan /egm:egm-resolve untuk memperbaiki celah definisi, simbol usang, atau asumsi implisit.
```

### Template 7: Weekly Doc-to-Code Drift Check (`/egm:egm-drift-report`)
```text
Jalankan /egm:egm-drift-report untuk direktori docs/ (atau file spesifik seperti docs/RULES.md).
Simpan laporan ke .dev/egm/ dan laporkan hanya divergensi nyata terhadap kode sumber aktual.
Setelah memilih item yang ingin diselaraskan, jalankan /egm:egm-resolve pada dokumen target.
```

### Template 8 (Opsional — Deferred): Scoped Directory Contracts (`/egm:egm-bootstrap`)
*(Hanya dipakai jika ukuran repo melampaui ~150–200 file kode. Jangan timpa `README.md` utama berbahasa Indonesia.)*
```text
Jalankan /egm:egm-bootstrap dengan cakupan terbatas:
- path: src/backend/agents (atau src/frontend/src)
- target_filename: EGM.md
```

---

## 3. Referensi Standard & Preset EGM

| Standard / Preset | Lokasi / Nilai | Kapan Dipakai di eTrade |
| :--- | :--- | :--- |
| `feature-spec-standard` | Built-in EGM | Desain fitur baru & adjustment (wajib membandingkan alternatif & risiko). |
| `implementation-readiness-standard` | Built-in EGM | Gate pra-coding untuk patch bug kritis & rencana implementasi multi-file (*Zero-Decision Rule*). |
| `zoom-out-standard` | Built-in EGM | Prune audit, YAGNI check, & penghapusan abstraksi berlebih (`/ponytail`). |
| `heilmeier-standard` | Built-in EGM | Pitch strategi trading / eksperimen backtest baru sebelum menulis kode. |
| `re-implementation-standard` | Built-in EGM | Audit living docs, schema, & kontrak API (*Zero-Assumption Rule*). |
| **Custom Standard Path** | `./swarm_knowledge_base.md` atau `./docs/RULES.md` | Audit proposal langsung terhadap invariant trading & risk keras eTrade. |
| **Preset `egm-review`** | `uninterrupted` \| `interactive` \| `feature_spec` \| `implementation` | Pilih `feature_spec` (Stages 5–8) untuk review ide awal atau `implementation` (Stage 9) tepat sebelum coding. |
