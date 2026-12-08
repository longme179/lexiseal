# AGENTS.md — AI Coding Agent Guide for LexiSeal

This file gives AI coding agents everything needed to work safely and accurately in the `lexiseal` repository.

## 1. Project Overview

**LexiSeal** (`github.com/longme179/lexiseal`) is a zero-dependency, offline-first bilingual **Vietnamese ↔ English** legal and civil-status dictionary with three runtimes:
- **Go single-file binary** (`main.go`, `store.go`, `unicode_vi.go`) with `//go:embed` for `static/index.html`, `assets/logo.svg`, and immutable default `db/`.
- **Python 3 stdlib fallback** (`app.py`) with 100% API and search-ranking parity.
- **Vercel Static Web mode** (`static/index.html` built into `web_dist/` by `scripts/build_web.py`) with client-side JS search parity and File System Access API / `localStorage` persistence.

## 2. Repository File Map & Ownership Boundaries

| Path | Purpose | Runtime / Role |
|---|---|---|
| `main.go` | HTTP server, `//go:embed`, DB & `user-data/` resolution, CLI flags | Go binary |
| `store.go` | `DictStore`, layered defaults + `user-data/` overlay, search ranking, JSON/CSV I/O | Go binary |
| `unicode_vi.go` | Pure-Go `NormalizeNFC`, `FoldText` (`đ/Đ → d`), `HasVietnameseDiacritics`, `Tokenize` | Go binary |
| `main_test.go` | Go unit & HTTP integration tests | Go tests |
| `app.py` | Python 3 stdlib server & `DictStore` mirror | Python fallback |
| `tests/test_app.py` | Python `unittest` suite & live HTTP smoke tests | Python tests |
| `static/index.html` | Dual-mode Vanilla HTML/CSS/JS UI (Local API + Static Web) | Frontend |
| `assets/logo.svg` | Brand SVG logo (served at `/assets/logo.svg`) | Brand asset |
| `db/manifest.json` | Immutable default pack index (`schema_version: "2.0"`) | Data |
| `db/packs/*.json` | Immutable default UTF-8 NFC dictionary packs (`shared_core` + 7 domain packs) | Data |
| `scripts/dedup_and_upgrade_db.py` | Deduplicates `(vi, en)` pairs into `shared_core` and upgrades DB to v2.0 | Tooling |
| `scripts/validate_db.py` | Schema v2.0, 0-duplicate `(vi, en)`, `tags`, `occurrences`, NFC, and PII validator | Tooling |
| `scripts/build_db.py` | Pack generator from source markdown + curated samples | Tooling |
| `scripts/build_web.py` | Validates DB and builds `web_dist/` for Vercel static hosting | Web build |
| `scripts/build_release.sh` | Cross-compiles 7 release binaries + `SHA256SUMS.txt` | Release |
| `scripts/make_macos_universal.py` | Combines `darwin/amd64` + `darwin/arm64` into Mach-O Fat binary | Release |
| `vercel.json` | Vercel build command (`build_web.py`), `web_dist`, `/db/` cache headers | Web deploy |
| `.github/workflows/release.yml` | CI test & GitHub Release workflow on `v*` tags | CI/CD |
| `.github/workflows/deploy-vercel.yml` | CI test & Vercel production deploy on `push` to `main` | CI/CD |

## 3. Non-Negotiable Invariants

1. **Zero External Dependencies**: `go.mod` must have zero `require` statements; `app.py` and `static/index.html` must use only stdlib / vanilla browser APIs (no npm, no pip, no CDN).
2. **3-Way Runtime Parity**: Any change to search scoring, diacritic folding, `doc_year`/`form_code` fields, or CSV format must be kept identical across `store.go`, `app.py`, and `static/index.html` (Static Web Mode).
3. **Immutable Repo Defaults + Layered `user-data/`**:
   - Never mutate `db/packs/*.json` at runtime.
   - User entries and custom packs live in `user-data/packs/*.json`; disabled default IDs live in `user-data/overrides.json` (`disabled_defaults`).
   - `PUT /api/entries/<id>` and `DELETE /api/entries/<id>` must return HTTP `400` on `repo_default` entries (directing callers to `POST /api/defaults/toggle`).
4. **Unicode Normalization & Folding**:
   - All persisted strings must be **UTF-8 NFC**.
   - Search folding must strip NFD combining marks AND explicitly fold `đ/Đ → d` (plus Latin-extended vowels).
5. **Thread Safety & Atomic Writes**:
   - Guard all store reads/writes (`sync.RWMutex` in Go, `threading.RLock` in Python).
   - Write `user-data/` files atomically (`CreateTemp`/`NamedTemporaryFile` in target dir → `fsync` → `Rename`/`os.replace`).
6. **Path-Traversal Protection**:
   - Validate `pack_id` against `^[a-z0-9][a-z0-9_-]{0,63}$`.
   - Verify resolved pack paths stay strictly inside their `packs/` directory (`isSubPath` in Go, `Path.resolve().is_relative_to(...)` in Python).
7. **CSV Contract**: Export with `utf-8-sig` BOM and `|`-joined `doc_types` (`doc_year` and `form_code` right after `form_variant`); import with BOM stripping and backwards compatibility for older CSVs lacking `doc_year`/`form_code`.
8. **Brand & Privacy Hygiene**: Zero legacy agency names, zero client PII, and zero secrets/tokens anywhere in the repo.

## 4. Verification Commands

Run all four checks before finishing any change:
```bash
python3 scripts/validate_db.py db
go test -v ./...
python3 -m unittest discover -s tests -v
python3 scripts/build_web.py
```
For release builds:
```bash
bash scripts/build_release.sh
(cd dist && sha256sum -c SHA256SUMS.txt)
```

## 5. Common Playbooks

- **Add a new default translation pack**: Create `db/packs/<pack_id>.json` (NFC UTF-8, unique `id`s, `doc_year` & `form_code`), register it in `db/manifest.json`, and run `python3 scripts/validate_db.py db`, `go test -v ./...`, and `python3 scripts/build_web.py`.
- **Conflict-Hold Database Update Policy (Batch Ingestion)**:
  - **Exact `(NFC(vi), NFC(en))` match**: Merge `doc_types`, `occurrences[]`, `tags[]`, `doc_year`, `form_code`, highest `status`, and deduplicated `notes` into 1 canonical slot (promoting to `shared_core.json` if spanning 2+ packs).
  - **Authoritative print-ready overwrite (`priority: "overwrite"`)**: Overwrite `en` (setting `status: "definitive"`) ONLY for overlapping `doc_type`s (splitting cleanly if the existing entry covers unrelated `doc_type`s), and log to `ic_overwrites_applied.json`.
  - **Standard conflict (`priority: "standard"`, same normalized `vi` + overlapping `doc_type`, different `en`)**: **Hold back** from `db/packs/*.json` without overwriting or duplicating, and log to `pending_conflicts_review.json` for human review. (Different `doc_type`s with no overlap, e.g. `BCTC` vs `BC`, are valid domain-specific variants, not conflicts.)
- **Add or modify an API endpoint**: Update `newRouter` in `main.go` and `DictHandler` in `app.py`, update `static/index.html` if used by the UI, update `docs/ARCHITECTURE.md`, and add parity tests in `main_test.go` and `tests/test_app.py`.
- **Update the UI**: Edit `static/index.html` only; verify both Local API mode and Static Web mode (`web_dist/`), plus JS syntax (`node --check`).
- **Cut a release**: Run all verification commands + `bash scripts/build_release.sh`, verify magic headers and `SHA256SUMS.txt`, then push a `v*` tag to trigger `.github/workflows/release.yml`.
