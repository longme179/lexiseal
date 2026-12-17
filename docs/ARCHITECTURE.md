# Architecture Overview

## 1. Dual-Mode & Layered Storage Design

LexiSeal operates in **two runtime modes** sharing a single strict-CSP frontend (`static/index.html`, `static/styles.css`, `static/app.js`):
1. **Local Binary / Server Mode** (Go binary or `python3 app.py`): Probes `GET /api/health` on startup and routes all search, CRUD, toggle, and import/export requests to `/api/*`.
2. **Vercel Static Web Mode** (deployed from `web_dist/`): `scripts/build_web.py` injects `<meta name="lexiseal-runtime" content="static" />` and `<meta name="lexiseal-version" ... />` so Static Web Mode skips `/api/health` completely (zero 404s), loads `/db/manifest.json` and `/db/packs/*.json` with `cache: "no-cache"` (honoring ETag/`must-revalidate`), runs exact-parity JS search/ranking, and persists user edits, custom packs, and `overrides.json` via IndexedDB-persisted **File System Access API** (`window.showDirectoryPicker`) or `localStorage` fallback.

```mermaid
flowchart LR
  UI["Browser UI (static/index.html)"] -->|"/api/health OK"| LocalAPI["Go / Python Server (/api/*)"]
  UI -->|"Static Host (Vercel)"| StaticJS["Client-Side JS Engine"]
  LocalAPI --> Layered["Immutable db/ + user-data/ Overlay"]
  StaticJS -->|"Read-only"| StaticDB["/db/manifest.json + /db/packs/*.json"]
  StaticJS -->|"Read/Write"| BrowserStore["showDirectoryPicker() or localStorage"]
  Layered --> RepoDB["db/ (Immutable Defaults)"]
  Layered --> UserData["user-data/ (overrides.json + packs/*.json)"]
```

### Parity Matrix

| Capability | Go (`main.go` / `store.go`) | Python (`app.py`) | Static Web (`static/index.html`) |
|---|---|---|---|
| Server / Host | `net/http` | `ThreadingHTTPServer` | Static files (`web_dist/`) |
| Concurrency | `sync.RWMutex` | `threading.RLock` | Single-threaded browser |
| Unicode NFC & Folding | Pure-Go `NormalizeNFC`, `FoldText` (`đ/Đ → d`) | `unicodedata` + `đ/Đ → d` | `String.normalize('NFC'/'NFD')` + `đ/Đ → d` |
| Persistence | Atomic `os.CreateTemp` + `Sync` + `os.Rename` | Atomic `NamedTemporaryFile` + `fsync` + `os.replace` | `showDirectoryPicker` / `localStorage` |

## 2. Layered Storage & Cross-Machine Migration

Built-in repository packs (`db/manifest.json` and `db/packs/*.json`) are **100% immutable** at runtime. All user customizations live in a separate `user-data/` directory:
- `user-data/overrides.json`: `{"disabled_defaults": ["<entry_id>", ...]}`
- `user-data/packs/*.json`: User-created entries (default pack `user_custom`) and custom packs.

### Resolution Order & CLI Flags
- **Go (`lexiseal`)**: `--host` (`127.0.0.1`), `--port` (`8765`), `--db-dir` (`""`, auto-seeded from `//go:embed` if omitted), `--user-dir` (`""`, defaults to OS config dir), `--no-open` (`false`).
- **Python (`app.py`)**: `--host` (`127.0.0.1`), `--port` (`8765`), `--db-dir` (`./db`), `--user-dir` (`""`, defaults to OS config dir).

Default OS `user-data/` paths (also returned in `GET /api/meta` under `storage.os_paths`):
- **Windows**: `%APPDATA%\lexiseal\user-data\`
- **macOS**: `~/Library/Application Support/lexiseal/user-data/`
- **Linux**: `~/.config/lexiseal/user-data/`

## 3. Precomputed Search Index, Folding & Tie-Break Formula

At load, create, update, and import time, all 3 runtimes precompute normalized search fields (`viFold`, `enFold`, `viClean`, `enClean`, `viTokens`, `enTokens`) so queries perform zero per-request Unicode normalization.

Queries are normalized to NFC and folded (`–`/`—` → `-`, `’`/`‘` → `'`, `“`/`”` → `"`, `\u00A0` → space, zero-width chars stripped, `đ/Đ → d`, combining marks stripped, lowercased, whitespace collapsed). `CleanFold` additionally strips wrapping/separator punctuation (`(`, `)`, `:`, `.`, `,`) so `"BAN CHINH"` matches `"(BẢN CHÍNH)"` at `exact` tier and `"People's Committee"` matches `"People’s Committee"`. Each candidate field (`vi` and/or `en` depending on `dir=auto|vi-en|en-vi`) is scored into tiers:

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
| `GET /` or `GET /index.html` | — | `200 OK`, `text/html; charset=utf-8` (strict CSP, zero inline JS/CSS) |
| `GET /static/<styles.css\|app.js>` | — | `200 OK`, CSS / JS assets |
| `GET /assets/logo.svg`, `/assets/fonts/*` | — | `200 OK`, SVG logo & offline Be Vietnam Pro `.woff2` fonts |
| `GET /api/health` | — | `200 OK`, `{"status":"ok"}` |
| `GET /api/meta` | — | `200 OK`, `app_version`, packs, `doc_types`, `tags`, `statuses`, `directions`, `total_entries`, `storage.os_paths` |
| `GET /api/search` | `q`, `dir` (`auto\|vi-en\|en-vi`), `doc_type`, `pack`, `status`, `tag`, `include_disabled` (`false\|true`), `limit` (`1..5000`, default `200`) | `200 OK`, `SearchResponse` |
| `POST /api/entries` | JSON entry payload (defaults to `user_custom` pack; `409 Conflict` if active `(vi, en)` exists) | `201 Created`, created `user` entry |
| `PUT /api/entries/<id>` | Partial/full JSON fields (`user` entries only; `400` for `repo_default`) | `200 OK`, updated entry |
| `DELETE /api/entries/<id>` | `user` entries only (`400` for `repo_default`) | `200 OK`, deleted entry |
| `POST /api/defaults/toggle` | `{"id":"<entry_id>","disabled":true\|false}` (`404` if missing) | `200 OK`, updates `user-data/overrides.json` |
| `GET /api/export` | `format` (`json\|csv`), `pack` (`all\|user\|<pack_id>`) | `200 OK`, attachment `lexiseal-<pack>.(json\|csv)` |
| `POST /api/import` | `{"format":"json\|csv","mode":"merge\|replace","pack_id":"...","content":...}` | `200 OK`, `ImportSummary` (dedup-merges into `user-data/`) |
