# Architecture Overview

## 1. Dual-Runtime Design

LexiSeal runs identically on either a compiled **Go** binary (default distribution) or **Python 3** (`app.py`). Both runtimes serve the same `static/index.html` UI, `assets/logo.svg`, and `db/` JSON packs over an identical REST API.

```mermaid
flowchart LR
  UI["Browser UI (static/index.html)"] -->|HTTP JSON / CSV| Router
  subgraph Runtime ["Go Binary (main.go) OR Python (app.py)"]
    Router["HTTP Router"] --> Store["DictStore (RLock / RWMutex)"]
    Store --> Unicode["NFC + đ/Đ->d Folding & Scoring"]
    Store --> Atomic["Atomic Temp+Fsync+Rename"]
  end
  Atomic --> DB["db/manifest.json + db/packs/*.json"]
  Embed["//go:embed (Go only)"] -.->|Seeds on first run| DB
```

### Parity Matrix

| Capability | Go Implementation | Python Implementation |
|---|---|---|
| HTTP Server | `net/http` (`main.go`) | `http.server.ThreadingHTTPServer` (`app.py`) |
| Store & Concurrency | `DictStore` + `sync.RWMutex` (`store.go`) | `DictStore` + `threading.RLock` (`app.py`) |
| Unicode NFC & Folding | Pure-Go `NormalizeNFC`, `FoldText` (`unicode_vi.go`) | `unicodedata.normalize`, explicit `đ/Đ → d` (`app.py`) |
| Atomic Persistence | `os.CreateTemp` + `Sync` + `os.Rename` (`store.go`) | `tempfile.NamedTemporaryFile` + `fsync` + `os.replace` (`app.py`) |
| Embedded Assets | `//go:embed static/index.html db/manifest.json db/packs/*.json` | Reads local `static/` & `db/` on disk |

## 2. Embedded Assets & DB Resolution Order

In the Go binary (`resolveAndSeedDB` in `main.go`), the database directory is resolved in this exact order:
1. `--db-dir <path>`: Uses the specified path; if `manifest.json` is missing, seeds it from `embeddedFS`.
2. `./db`: Uses `./db` in the current working directory if `db/manifest.json` exists.
3. `<exe_dir>/db`: Checks next to the executable; if missing, attempts to seed `<exe_dir>/db` from `embeddedFS`.
4. `<UserConfigDir>/lexiseal/db` *(or configured fallback dir)*: Seeds from `embeddedFS` if `<exe_dir>` is not writable.

### CLI Flags
- **Go (`lexiseal`)**: `--host` (`127.0.0.1`), `--port` (`8765`), `--db-dir` (`""`, auto-seeded), `--no-open` (`false`).
- **Python (`app.py`)**: `--host` (`127.0.0.1`), `--port` (`8765`), `--db-dir` (`./db`).

## 3. Search Scoring & Tie-Break Formula

Queries are normalized to NFC and folded (`đ/Đ → d`, combining marks stripped, lowercased, whitespace collapsed). Each candidate field (`vi` and/or `en` depending on `dir=auto|vi-en|en-vi`) is scored into tiers:

| Tier | Match Type | Subscore |
|---|---|---|
| `4` | `exact` | `1.0` if NFC-lowercase exact match, else `0.0` (folded exact) |
| `3` | `prefix` | `-len(folded_target)` (shorter phrases rank higher) |
| `2` | `token` | `-len(folded_target)` (all query tokens present in target) |
| `1` | `substring` | `-len(folded_target)` |

When `dir=auto` matches both `vi` and `en`, `vi` is chosen if `HasVietnameseDiacritics(q)` is true or `vi` scores higher/equal; otherwise `en` is chosen. Results sort by:
1. `tier` (descending)
2. `subscore` (descending)
3. `statusRank` (`definitive: 4 > verified_sample: 3 > session_verified: 2 > corpus: 1`)
4. `FoldText(vi)` (ascending), then `id` (ascending)

## 4. HTTP API Reference

| Method & Path | Query / Body | Response |
|---|---|---|
| `GET /` or `GET /index.html` | — | `200 OK`, `text/html; charset=utf-8` |
| `GET /assets/logo.svg` | — | `200 OK`, `image/svg+xml; charset=utf-8` |
| `GET /api/health` | — | `200 OK`, `{"status":"ok"}` |
| `GET /api/meta` | — | `200 OK`, packs, `doc_types`, `statuses`, `directions`, `total_entries` |
| `GET /api/search` | `q`, `dir` (`auto\|vi-en\|en-vi`), `doc_type`, `pack`, `status`, `limit` (`1..1000`, default `200`) | `200 OK`, `SearchResponse` |
| `POST /api/entries` | JSON entry payload (`pack_id`, `vi`, `en`, `doc_types`, ...) | `201 Created`, created entry |
| `PUT /api/entries/<id>` | Partial/full JSON entry fields | `200 OK`, updated entry |
| `DELETE /api/entries/<id>` | — | `200 OK`, deleted entry |
| `GET /api/export` | `format` (`json\|csv`), `pack` (`all\|<pack_id>`) | `200 OK`, attachment `lexiseal-<pack>.(json\|csv)` |
| `POST /api/import` | `{"format":"json\|csv","mode":"merge\|replace","pack_id":"...","content":...}` | `200 OK`, `ImportSummary` |
