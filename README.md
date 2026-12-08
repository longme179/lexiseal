<p align="center">
  <img src="assets/logo.svg" width="120" alt="LexiSeal Logo">
</p>

<h1 align="center">LexiSeal</h1>

<p align="center">
  <strong>Bilingual Vietnamese ↔ English Legal &amp; Civil Status Dictionary</strong><br>
  <em>Từ điển Tra cứu Thuật ngữ Pháp lý &amp; Hộ tịch Song ngữ Việt ↔ Anh</em>
</p>

---

## Features

- **Strict 2-Way Lookup**: `Tự động` (`auto`), `Việt → Anh` (`vi-en`), and `Anh → Việt` (`en-vi`).
- **Diacritic-Insensitive Search**: NFD combining-mark stripping + explicit `đ/Đ → d` folding (`giay khai sinh` → `Giấy khai sinh`, `di khai sinh` → `đi khai sinh`).
- **Variant-First Ranking**: Ranks `Exact > Prefix > Token > Substring`, then `status` (`definitive > verified_sample > session_verified > corpus`), surfacing all form variants (`TP/HT 3`, `BTP/HT-2006-KS.1`, `TP/HT6`, `TLKS`, `GKSDĐ`, `LLTP2`, US court/civil forms) for the same source phrase.
- **Zero-Dependency Dual Runtime**: Single-file Go binary (`//go:embed` UI + default `db/` with automatic seeding) and full-parity Python 3 stdlib fallback (`app.py`).
- **Modular Packs & Import/Export**: Atomic writes, CRUD modal, one-click copy, and JSON / Excel-friendly `utf-8-sig` BOM CSV import/export.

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
On first run without an existing `./db`, the binary automatically seeds `db/` from its embedded copy and opens `http://127.0.0.1:8765`. Use `--no-open` in headless environments.

### 2. Build & Run from Source (Go)
```bash
go build -o lexiseal .
./lexiseal --host 127.0.0.1 --port 8765
```

### 3. Python 3 Fallback (Zero Dependencies)
```bash
python3 app.py --host 127.0.0.1 --port 8765
```

## Modular Database (`db/`)

`db/manifest.json` (`schema_version: "1.0"`) indexes **7 packs** (**427 entries**) with `doc_year` and `form_code` provenance:

| Pack ID | Name | Document Types |
|---|---|---|
| `birth_certificates` | Giấy khai sinh & Trích lục | `BANG`, `BC`, `BS`, `BTP/HT-2006-KS.1`, `GCKH`, `GKSDĐ`, `LLTP2`, `TLKS`, `TP/HT 3` |
| `marriage_certificates` | Giấy chứng nhận Kết hôn | `DKKH`, `GCKH`, `TP/HT6` |
| `civil_status_corrections` | Cải chính Hộ tịch | `QDCC`, `TLCC` |
| `police_checks` | Lý lịch Tư pháp số 2 | `LLTP2` |
| `education_military_finance_land` | Giáo dục, Quân đội, Tài chính & Đất đai | `BANG`, `BTT`, `GBCO`, `QDXN`, `QSDĐ` |
| `us_legal_and_medical` | Tư pháp Hoa Kỳ & Cơ sở Y tế (ENG ↔ VIE) | `BC`, `GKSDĐ`, `HEALTH_FACILITY`, `TLKS`, `US_COURT_TX`, `US_MARRIAGE_MD`, `US_MARRIAGE_UT` |

## Documentation

- [AGENTS.md](AGENTS.md) — Guide for AI coding agents (invariants, file ownership, playbooks)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Dual-runtime architecture, DB resolution, search ranking, HTTP API
- [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) — `manifest.json`, pack schema, CSV contract, validation
- [docs/CONTRIBUTING_AND_RELEASE.md](docs/CONTRIBUTING_AND_RELEASE.md) — Dev loop, cross-compilation, CI release workflow
