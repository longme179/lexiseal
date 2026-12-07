# AGENTS.md — AI Coding Agent Guide for LexiSeal

This file gives AI coding agents everything needed to work safely and accurately in the `lexiseal` repository.

## 1. Project Overview

**LexiSeal** (`github.com/longme179/lexiseal`) is a zero-dependency, offline-first bilingual **Vietnamese ↔ English** legal and civil-status dictionary. It ships both:
- A **Go** single-file binary (`main.go`, `store.go`, `unicode_vi.go`) with `//go:embed` for `static/index.html` and default `db/`.
- A **Python 3** stdlib fallback server (`app.py`) with 100% API and search-ranking parity.

## 2. Repository File Map & Ownership Boundaries

| Path | Purpose | Runtime / Role |
|---|---|---|
| `main.go` | HTTP server, `//go:embed`, DB resolution/seeding, CLI flags | Go binary |
| `store.go` | `DictStore`, thread-safe CRUD, search ranking, JSON/CSV import/export | Go binary |
| `unicode_vi.go` | Pure-Go `NormalizeNFC`, `FoldText` (`đ/Đ → d`), `HasVietnameseDiacritics`, `Tokenize` | Go binary |
| `main_test.go` | Go unit & HTTP integration tests | Go tests |
| `app.py` | Python 3 stdlib server & `DictStore` mirror | Python fallback |
| `tests/test_app.py` | Python `unittest` suite & live HTTP smoke tests | Python tests |
| `static/index.html` | Single-file Vanilla HTML/CSS/JS UI (shared by Go & Python) | Frontend |
| `assets/logo.svg` | Brand SVG logo (served at `/assets/logo.svg`) | Brand asset |
| `db/manifest.json` | Pack index (`schema_version: "1.0"`) | Data |
| `db/packs/*.json` | Modular UTF-8 NFC dictionary packs | Data |
| `scripts/validate_db.py` | Schema, NFC, uniqueness, and path validator | Tooling |
| `scripts/build_db.py` | Pack generator from source markdown + curated samples | Tooling |
| `scripts/build_release.sh` | Cross-compiles 7 release binaries + `SHA256SUMS.txt` | Release |
| `scripts/make_macos_universal.py` | Combines `darwin/amd64` + `darwin/arm64` into Mach-O Fat binary | Release |
| `.github/workflows/release.yml` | CI test & GitHub Release workflow on `v*` tags | CI/CD |

## 3. Non-Negotiable Invariants

1. **Zero External Dependencies**: `go.mod` must have zero `require` statements; `app.py` and `static/index.html` must use only stdlib / vanilla browser APIs (no npm, no pip, no CDN).
2. **100% Go ↔ Python Parity**: Any change to HTTP endpoints, query params, JSON payloads, search scoring, or CSV format must be implemented identically in both `main.go`/`store.go` and `app.py`.
3. **Unicode Normalization & Folding**:
   - All persisted strings must be **UTF-8 NFC**.
   - Search folding must strip NFD combining marks AND explicitly fold `đ/Đ → d` (plus Latin-extended vowels).
4. **Thread Safety & Atomic Writes**:
   - Guard all store reads/writes (`sync.RWMutex` in Go, `threading.RLock` in Python).
   - Write `db/packs/*.json` and `db/manifest.json` atomically (`CreateTemp`/`NamedTemporaryFile` in target dir → `fsync` → `Rename`/`os.replace`).
5. **Path-Traversal Protection**:
   - Validate `pack_id` against `^[a-z0-9][a-z0-9_-]{0,63}$`.
   - Verify resolved pack paths stay strictly inside `db/packs/` (`isSubPath` in Go, `Path.resolve().is_relative_to(...)` in Python).
6. **CSV Contract**: Export with `utf-8-sig` BOM and `|`-joined `doc_types`; import stripping BOM so Excel-edited CSVs round-trip cleanly.
7. **No Legacy Internal Branding**: Keep all code, docs, filenames, and responses under the `lexiseal` brand.

## 4. Verification Commands

Run all three checks before finishing any change:
```bash
python3 scripts/validate_db.py db
go test -v ./...
python3 -m unittest discover -s tests -v
```
For release builds:
```bash
bash scripts/build_release.sh
(cd dist && sha256sum -c SHA256SUMS.txt)
```

## 5. Common Playbooks

- **Add a new translation pack**: Create `db/packs/<pack_id>.json` (NFC UTF-8, unique `id`s), register it in `db/manifest.json`, and run `python3 scripts/validate_db.py db` + `go test -v ./...` (since `//go:embed` compiles `db/` into the binary).
- **Add or modify an API endpoint**: Update `newRouter` in `main.go` and `DictHandler` in `app.py`, update `docs/ARCHITECTURE.md`, and add parity tests in both `main_test.go` and `tests/test_app.py`.
- **Update the UI**: Edit `static/index.html` only; verify both Go (`./lexiseal`) and Python (`python3 app.py`) serve it cleanly.
- **Cut a release**: Run all 3 verification commands + `bash scripts/build_release.sh`, verify magic headers and `SHA256SUMS.txt`, then push a `v*` tag to trigger `.github/workflows/release.yml`.
