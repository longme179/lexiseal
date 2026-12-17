# AGENTS.md — AI Coding Agent Guide for LexiSeal

This file gives AI coding agents everything needed to work safely, accurately, and consistently in the `lexiseal` repository.

## 1. Project Overview

**LexiSeal** (`github.com/longme179/lexiseal`) is a zero-dependency, offline-first bilingual **Vietnamese ↔ English** legal and civil-status dictionary with three parity runtimes:
- **Go single-file binary** (`main.go`, `store.go`, `unicode_vi.go`) with `//go:embed` for `VERSION`, `static/*`, `assets/logo.svg`, `assets/fonts/*`, and immutable default `db/`.
- **Python 3 stdlib fallback** (`app.py`) with 100% API, search-ranking, and import/export parity.
- **Vercel Static Web mode** (`static/index.html`, `static/styles.css`, `static/app.js` built into `web_dist/` by `scripts/build_web.py`) with client-side JS search parity, strict CSP, and IndexedDB-persisted File System Access API / `localStorage` storage.

## 2. AI Agent Termbase Expansion Framework

When asked to expand `db/` from raw bilingual documents (`.docx`, `.pdf`, scans, spreadsheets), **DO NOT write ad-hoc ingestion scripts**. Use the built-in framework:

1. **Extraction Playbook**: [docs/AI_TERMBASE_EXTRACTION_GUIDE.md](docs/AI_TERMBASE_EXTRACTION_GUIDE.md) — 6-Layer Document Sweep checklist (headers, field labels, tables/enums, clauses/paragraphs, stamps/signatures, parameterized templates), multi-granularity rules, `...` vs. typed `{slot}` placeholder standard, PII scrubbing, controlled tag vocabulary, and conflict-hold policy.
2. **Templates**:
   - [templates/extraction_batch.template.json](templates/extraction_batch.template.json) — Canonical candidate batch JSON covering all 6 granularity layers.
   - [templates/conflict_resolution.template.json](templates/conflict_resolution.template.json) — Schema for applying human-approved conflict decisions.
   - [templates/extraction_prompt.md](templates/extraction_prompt.md) — Ready-to-use brief for subagents / swarm workers ingesting document folders.
3. **Reusable Extraction & Ingestion CLIs**:
   - [scripts/extract_docx_text.py](scripts/extract_docx_text.py) — Zero-dep `.docx` full-container extractor (body, nested tables, headers, footers, footnotes, floating textboxes).
   - [scripts/ingest_batch.py](scripts/ingest_batch.py) — Lints candidates (PII, placeholder symmetry, NFC, tags, layer-coverage advisories), runs `--dry-run`, enforces conflict-hold / overwrite-with-split, promotes cross-pack terms to `shared_core`, writes atomic JSON + Markdown conflict reports, runs `validate_db.py` automatically with rollback on failure, and supports `--apply-resolutions`.

## 3. Repository File Map & Ownership Boundaries

| Path | Purpose | Runtime / Role |
| :--- | :--- | :--- |
| `VERSION` | Single source of truth for deployed app version (`vX.Y.Z`) | Release / UI |
| `main.go` | HTTP server, strict CSP & security headers, `//go:embed`, DB & `user-data/` resolution | Go binary |
| `store.go` | `DictStore`, layered defaults + `user-data/` overlay, search ranking, JSON/CSV I/O | Go binary |
| `unicode_vi.go` | Pure-Go `NormalizeNFC`, `FoldText` (`đ/Đ → d`), `HasVietnameseDiacritics`, `Tokenize` | Go binary |
| `main_test.go` | Go unit, golden-vector, CSP, and HTTP integration tests | Go tests |
| `app.py` | Python 3 stdlib server & `DictStore` mirror | Python fallback |
| `tests/test_app.py` | Python `unittest` suite & live HTTP smoke tests | Python tests |
| `tests/test_static_js.mjs` | Node.js static web engine & golden-vector regression tests | JS tests |
| `tests/test_ingest_batch.py` | Unit tests for `scripts/ingest_batch.py` & batch template | Tooling tests |
| `tests/golden_vectors.json` | Shared cross-runtime parity vectors (folding, tags, CSV, backup restore) | Shared tests |
| `static/index.html` | Strict-CSP HTML shell (zero inline `<script>` or `style="..."`) | Frontend |
| `static/styles.css` | Offline Be Vietnam Pro typography & Apple-inspired styles | Frontend |
| `static/app.js` | Dual-mode Vanilla JS UI + Static Web engine + IndexedDB folder handle | Frontend |
| `assets/logo.svg`, `assets/fonts/` | Brand SVG logo + bundled offline Be Vietnam Pro `.woff2` fonts | Brand assets |
| `db/manifest.json` | Immutable default pack index (`schema_version: "2.0"`, 10 packs) | Data |
| `db/packs/*.json` | Immutable default UTF-8 NFC dictionary packs (`shared_core` + 9 domain packs) | Data |
| `docs/AI_TERMBASE_EXTRACTION_GUIDE.md` | Full 6-layer extraction, placeholder, PII, and conflict-hold guide | Agent framework |
| `templates/*` | Candidate batch JSON, conflict resolution JSON, and agent prompt templates | Agent framework |
| `scripts/extract_docx_text.py` | Zero-dep `.docx` extractor covering body, tables, headers, footers, footnotes & textboxes | Tooling |
| `scripts/ingest_batch.py` | Generic zero-dependency lint, dry-run, ingest, and resolution CLI | Tooling |
| `scripts/validate_db.py` | Schema v2.0, 0-duplicate `(vi, en)`, `tags`, `occurrences`, NFC, and PII validator | Tooling |
| `scripts/build_web.py` | Validates DB, injects `lexiseal-runtime` & `lexiseal-version`, builds `web_dist/` | Web build |
| `scripts/build_release.sh` | Cross-compiles 7 release binaries + `SHA256SUMS.txt` | Release |
| `scripts/make_macos_universal.py` | Combines `darwin/amd64` + `darwin/arm64` into Mach-O Fat binary | Release |
| `vercel.json` | Vercel build command (`build_web.py`), `web_dist`, strict CSP & cache headers | Web deploy |
| `.github/workflows/release.yml` | CI tests (Go/Python/JS) & GitHub Release workflow on `v*` tags | CI/CD |
| `.github/workflows/deploy-vercel.yml` | CI tests (Go/Python/JS) & Vercel production deploy on `push` to `main` | CI/CD |

## 4. Non-Negotiable Invariants

1. **Zero External Dependencies**: `go.mod` must have zero `require` statements; `app.py`, `scripts/*.py`, and `static/app.js` must use only stdlib / vanilla browser APIs (no npm, no pip, no CDN).
2. **3-Way Runtime Parity**: Any change to search scoring, diacritic folding, `doc_year`/`form_code` fields, CSV formula round-trip, or import/backup restore must stay identical across `store.go`, `app.py`, and `static/app.js` and pass `tests/golden_vectors.json`.
3. **Strict CSP (Zero Inline Code/Style)**: `static/index.html` must never contain inline `<script>` or `style="..."` attributes; all CSS belongs in `static/styles.css` and all JS in `static/app.js`.
4. **Immutable Repo Defaults + Layered `user-data/`**:
   - Never mutate `db/packs/*.json` at runtime.
   - User entries and custom packs live in `user-data/packs/*.json`; disabled default IDs/packs live in `user-data/overrides.json`.
   - When restoring backups with `overrides`, always stage `incomingOverrides` **before** running the pack import loop.
5. **Unicode Normalization & Folding**:
   - All persisted strings must be **UTF-8 NFC**.
   - Search folding must strip NFD combining marks AND explicitly fold `đ/Đ → d`.
6. **Thread Safety & Atomic Writes**:
   - Guard all store reads/writes (`sync.RWMutex` in Go, `threading.RLock` in Python).
   - Write files atomically (temp file in target dir → `fsync` → atomic rename).
7. **Path-Traversal & CSRF Protection**:
   - Validate `pack_id` against `^[a-z0-9][a-z0-9_-]{0,63}$` (excluding reserved names `all`, `user`, Windows device names).
   - Keep `withLocalSecurity` / `_check_api_security` loopback Host/Origin/Sec-Fetch-Site/Content-Type checks intact.
8. **CSV Contract**: Export with `utf-8-sig` BOM, formula-cell neutralization (`'` prefix before `= + - @ \t \r`), and lossless unescape on import; exact column order `id,pack_id,vi,en,doc_types,tags,form_variant,doc_year,form_code,direction_origin,status,notes,source`.
9. **Brand & Privacy Hygiene**: Zero legacy agency names, zero client PII, and zero secrets/tokens anywhere in the repo or `.git/config`.

## 5. Verification Commands

Run all five checks before finishing any change:
```bash
python3 scripts/validate_db.py db
go test -count=1 -race ./...
python3 -m unittest discover -s tests -v
node tests/test_static_js.mjs
python3 scripts/build_web.py
```
For release builds:
```bash
bash scripts/build_release.sh
(cd dist && sha256sum -c SHA256SUMS.txt)
```

## 6. Common Playbooks

- **Expand the database from documents**: Follow [docs/AI_TERMBASE_EXTRACTION_GUIDE.md](docs/AI_TERMBASE_EXTRACTION_GUIDE.md) → draft candidates using [templates/extraction_batch.template.json](templates/extraction_batch.template.json) → run `scripts/ingest_batch.py --dry-run --strict-lint` → ingest → review held conflicts with user → run full Verification Gate.
- **Add or modify an API endpoint**: Update `newRouter` in `main.go`, `DictHandler` in `app.py`, `static/app.js` if used by UI, `docs/ARCHITECTURE.md`, and parity tests in `main_test.go` + `tests/test_app.py`.
- **Update the UI**: Edit `static/index.html`, `static/styles.css`, and `static/app.js` (zero inline scripts/styles); verify `node tests/test_static_js.mjs` and both Local API mode and Static Web mode (`web_dist/`).
- **Cut a release**: Bump `VERSION` and fallback text in `static/index.html`, run all verification commands + `bash scripts/build_release.sh`, verify `SHA256SUMS.txt`, commit, and push tag `vX.Y.Z`.
