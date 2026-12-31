<p align="center">
  <img src="assets/logo.svg" width="120" alt="LexiSeal Logo">
</p>

<h1 align="center">LexiSeal</h1>

<p align="center">
  <strong>Bilingual Vietnamese ↔ English Legal &amp; Civil Status Dictionary</strong><br>
  <em>Từ điển Tra cứu Thuật ngữ Pháp lý &amp; Hộ tịch Song ngữ Việt ↔ Anh</em><br><br>
  <strong>Live Web App:</strong> <a href="https://lexiseal.vercel.app">https://lexiseal.vercel.app</a>
</p>

---

## Features

- **Dual-Mode Engine (Static Web + Local Desktop Binary)**:
  - **Vercel Static Web Mode**: Runs 100% client-side with zero backend—loads `/db/manifest.json` and `/db/packs/*.json` directly, with exact JS parity for 2-way search and persistence via the browser **File System Access API** (`showDirectoryPicker`) or `localStorage` fallback.
  - **Local Binary / Server Mode**: Single-file Go binary (`//go:embed` UI + default `db/`) and full-parity Python 3 stdlib fallback (`app.py`).
- **Strict 2-Way Lookup**: `Tự động` (`auto`), `Việt → Anh` (`vi-en`), and `Anh → Việt` (`en-vi`).
- **Diacritic & Typography-Tolerant Search**: Precomputed search index with NFD combining-mark stripping, explicit `đ/Đ → d` folding, typography normalization (`–`/`—` → `-`, `’`/`‘` → `'`), and punctuation-tolerant `CleanFold` (`"BAN CHINH"` → `"(BẢN CHÍNH)"` at `exact` tier).
- **Variant-First Deduplicated Ranking**: Ranks `Exact > Prefix > Token > Substring`, then `status` (`definitive > verified_sample > session_verified > corpus`), consolidating cross-pack duplicates into `shared_core` with `tags`, `occurrences[]` breakdown, `doc_year`, and `form_code` pills, plus `Tag` filtering.
- **Immutable Defaults + Layered User Data**: Built-in repository packs remain 100% immutable; user entries, custom packs, and disabled-default overrides live separately in `user-data/` (`overrides.json` + `packs/*.json`) for clean upgrades and cross-machine migration.
- **Modular Packs & Import/Export**: Atomic writes, CRUD modal, toggleable defaults, one-click copy, and JSON / Excel-friendly `utf-8-sig` BOM CSV import/export (`all`, `user`, or single pack).

## Prebuilt Binaries

Download standalone executables (no Go or Python installation required) from [GitHub Releases](https://github.com/longme179/lexiseal/releases/latest):

| Platform | Architecture | Binary |
|---|---|---|
| macOS (Universal) | Apple Silicon + Intel (`arm64` + `amd64`) | `lexiseal-darwin-universal` |
| macOS | Apple Silicon (`arm64`) | `lexiseal-darwin-arm64` |
| macOS | Intel (`amd64`) | `lexiseal-darwin-amd64` |
| Linux | x86_64 (`amd64`) | `lexiseal-linux-amd64` |
| Linux | ARM64 (`arm64`) | `lexiseal-linux-arm64` |
| Windows | x86_64 (`amd64`) | `lexiseal-windows-amd64.exe` |
| Windows | ARM64 (`arm64`) | `lexiseal-windows-arm64.exe` |

## Quick Start

### 1. Prebuilt Binary
```bash
chmod +x lexiseal-linux-amd64
./lexiseal-linux-amd64
```
On first run, the binary serves the embedded defaults and stores user customizations in your OS config `user-data/` folder, opening `http://127.0.0.1:8765`. Use `--no-open` in headless environments.

### 2. Build & Run from Source (Go)
```bash
go build -o lexiseal .
./lexiseal --host 127.0.0.1 --port 8765
```

### 3. Python 3 Fallback (Zero Dependencies)
```bash
python3 app.py --host 127.0.0.1 --port 8765
```

### 4. Static Web Build (Vercel / Any Static Host)
```bash
python3 scripts/build_web.py
# Outputs static site to web_dist/
```

## Cross-Machine User Data Paths

Your custom packs (`packs/*.json`) and disabled-default overrides (`overrides.json`) are stored separately from the immutable built-in dictionary:

| OS | Default `user-data/` Path |
|---|---|
| Windows | `%APPDATA%\lexiseal\user-data\` |
| macOS | `~/Library/Application Support/lexiseal/user-data/` |
| Linux | `~/.config/lexiseal/user-data/` |

Copy that folder (or export/import `pack=user` JSON) to migrate your personal dictionary across machines.

## Modular Database (`db/`)

`db/manifest.json` (`schema_version: "2.0"`) indexes **10 packs** (**1,407 unique deduplicated entries**) with `tags[]`, `occurrences[]`, `doc_year`, and `form_code` provenance:

| Pack ID | Name | Document Types |
|---|---|---|
| `shared_core` | Thuật ngữ dùng chung (Shared Core) | `BANG`, `BC`, `BCTC`, `BS`, `BTT`, `DKKH`, `GBCO`, `GCKH`, `GCN`, `GKSDĐ`, `HOC_BA_THCS`, `LLTP2`, `QDCC`, `QDXN`, `QSDD`, `QSDĐ`, `THE_HS`, `THUE_MON_BAI`, `THUE_TNDN`, `TLCC`, `TLKS` |
| `birth_certificates` | Giấy khai sinh & Trích lục | `BC`, `BS`, `BTP/HT-2006-KS.1`, `GKSDĐ`, `HEALTH_FACILITY`, `TLKS`, `TP/HT 3` |
| `marriage_certificates` | Kết hôn & Tình trạng Hôn nhân | `DKKH`, `GCKH`, `TLKH`, `TP/HT6`, `XNTTHN` |
| `civil_status_corrections` | Cải chính Hộ tịch | `QDCC`, `TLCC` |
| `police_checks` | Lý lịch Tư pháp số 2 | `LLTP2` |
| `education_military_finance_land` | Giáo dục, Quân đội, Tài chính & Đất đai | `BANG`, `BTT`, `GBCO`, `GIAY_CHO_TANG`, `HDMBN`, `HKD`, `PHIEU_THU`, `QDXN`, `QSDD`, `QSDĐ`, `SO_TIET_KIEM` |
| `financial_statements_and_tax` | Báo cáo Tài chính & Thuế | `BCTC`, `NSNN_RECEIPT`, `THUE_MON_BAI`, `THUE_TNDN` |
| `cards_and_certificates` | Thẻ, Chứng nhận & Học bạ | `BHYT`, `GCN`, `HOC_BA_THCS`, `THE_HS` |
| `corporate_and_passports` | Hồ sơ Doanh nghiệp & Hộ chiếu | `CORP_CERT`, `PASSPORT`, `REG_DIRECTORS` |
| `us_legal_and_medical` | Tư pháp Hoa Kỳ & Cơ sở Y tế (ENG ↔ VIE) | `BC`, `GKSDĐ`, `HEALTH_FACILITY`, `MED_DEVICE`, `TLKS`, `US_COURT_TX`, `US_DEATH_IL`, `US_MARRIAGE_CA`, `US_MARRIAGE_MD`, `US_MARRIAGE_UT` |

## Documentation

- [AGENTS.md](AGENTS.md) — Guide for AI coding agents (invariants, file ownership, playbooks)
- [docs/AI_TERMBASE_EXTRACTION_GUIDE.md](docs/AI_TERMBASE_EXTRACTION_GUIDE.md) — 6-layer extraction framework, placeholder & PII standards, and batch ingestion CLI (`scripts/ingest_batch.py`)
- [templates/](templates/) — Candidate batch JSON, conflict resolution JSON, and agent prompt templates
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Dual-mode architecture, layered storage, search ranking, HTTP API
- [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) — `manifest.json`, pack schema, `overrides.json`, CSV contract, validation
- [docs/CONTRIBUTING_AND_RELEASE.md](docs/CONTRIBUTING_AND_RELEASE.md) — Dev loop, cross-compilation, Vercel & GitHub Release workflows
