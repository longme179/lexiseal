# Database Schema Specification

All dictionary data lives as UTF-8 **NFC**-normalized JSON files under immutable `db/` and layered `user-data/`.

## 1. `db/manifest.json` (`schema_version: "2.0"`)

```json
{
  "schema_version": "2.0",
  "packs": [
    {
      "id": "shared_core",
      "name": "Thuật ngữ dùng chung (Shared Core)",
      "description": "Các thuật ngữ và cụm từ xuất hiện ở nhiều loại văn bản khác nhau.",
      "file": "packs/shared_core.json",
      "doc_types": ["BANG", "BC", "BS", "BTT", "DKKH", "GBCO", "GCKH", "GKSDĐ", "LLTP2", "QDCC", "QDXN", "QSDĐ", "TLCC", "TLKS"]
    }
  ]
}
```

- `schema_version`: Must be `"2.0"`.
- **Zero Duplicate `(vi, en)` Pairs**: Every `(NFC(vi), NFC(en))` pair appears at most once across all packs; cross-pack terms live in `shared_core` (first in `manifest.json`).
- `packs[].id`: Must match `^[a-z0-9][a-z0-9_-]{0,63}$`.
- `packs[].file`: Relative path inside `db/packs/` (path traversal is rejected).

## 2. `db/packs/<pack_id>.json`

```json
{
  "pack_id": "birth_certificates",
  "name": "Giấy khai sinh & Trích lục",
  "entries": [
    {
      "id": "bc-que-quan-hometown",
      "vi": "Quê quán",
      "en": "Hometown",
      "doc_types": ["BC", "GCKH"],
      "doc_year": "2008",
      "form_code": "Mẫu BTP/HT-2006-KS.1",
      "form_variant": "BTP/HT-2006-KS.1 (2008) / TP/HT6 (1997)",
      "direction_origin": "vi->en",
      "status": "verified_sample",
      "notes": "Biến thể cũ; form 2006 dùng Place of origin, form mới dùng Homeland",
      "source": "media_1796625275145_55851458.docx"
    }
  ]
}
```

### Entry Fields & Constraints

| Field | Type | Required | Constraints |
|---|---|---|---|
| `id` | `string` | Yes | Globally unique across all packs; matches `^[^\s/\\]{1,128}$` |
| `vi` | `string` | Yes | Non-empty, UTF-8 NFC |
| `en` | `string` | Yes | Non-empty, UTF-8 NFC |
| `doc_types` | `string[]` | Yes | Non-empty array of document-type tags |
| `doc_year` | `string` | Yes (db) | Non-empty document year (e.g. `"2026"`, `"1997"`, or `"General"` if undated; UTF-8 NFC) |
| `form_code` | `string` | Yes (db) | Non-empty official form/circular code (e.g. `"Mẫu số 01-TT / TT 200/2014/TT-BTC"`, or `"Standard"`; UTF-8 NFC) |
| `form_variant` | `string` | No | Form edition label (UTF-8 NFC) |
| `direction_origin` | `string` | Yes | Enum: `"vi->en"`, `"en->vi"`, `"bidirectional"` |
| `status` | `string` | Yes | Enum: `"definitive"`, `"verified_sample"`, `"session_verified"`, `"corpus"` |
| `tags` | `string[]` | Yes (v2.0) | Non-empty lowercase slug array (`^[a-z0-9][a-z0-9-]{0,31}$`) |
| `occurrences` | `object[]` | Yes (v2.0) | Array of `{doc_types, form_variant, form_code, doc_year, status, source, notes}` |
| `notes` | `string` | No | Usage, form context, or disambiguation notes |
| `source` | `string` | No | Anonymized source file or reference identifier |

## 3. Layered `user-data/` Schema

- `user-data/overrides.json`:
  ```json
  {
    "disabled_defaults": ["bc-old-entry-id"]
  }
  ```
- `user-data/packs/<pack_id>.json`: Uses the exact same pack JSON schema as `db/packs/*.json`. User-created packs must not collide with immutable `db/manifest.json` pack IDs.
- In browser Static Web Mode, the same `overrides.json` and `packs/*.json` structure is written to the user-selected local folder (`showDirectoryPicker`) or `localStorage`.

## 4. CSV Import / Export Contract

- **Encoding**: Exported with **UTF-8 BOM** (`utf-8-sig`) for seamless Microsoft Excel opening; imported with BOM stripping.
- **Columns** (exact order):
  `id,pack_id,vi,en,doc_types,tags,form_variant,doc_year,form_code,direction_origin,status,notes,source`
- **Formula Injection & Round-Trip Safety**: Export prefixes cells starting with `=`, `+`, `-`, `@`, `\t`, `\r` with `'`; import strips exactly one leading `'` before those characters for lossless round-trip.
- **`doc_types` & `tags` encoding**: Pipe-delimited (`|`), e.g. `BC|GCKH` and `common|copy-status`.
- **Backwards compatibility**: CSV/JSON imports lacking `doc_year`, `form_code`, `tags`, or `occurrences` default them cleanly.

## 5. Validation, Ingestion & Generation Scripts

- **Validate** any `db/` directory (currently **10 packs**, **1,237 unique entries**):
  ```bash
  python3 scripts/validate_db.py db
  ```
  Checks `manifest.json`, `pack_id` regex, path containment inside `db/packs/`, global `id` uniqueness, zero duplicate `(NFC(vi), NFC(en))` pairs, non-empty NFC `vi`/`en`/`doc_year`/`form_code`, `doc_types`, `tags`, `occurrences`, `status`, `direction_origin`, and PII/brand hygiene.
- **Ingest new bilingual batches** (see [AI_TERMBASE_EXTRACTION_GUIDE.md](AI_TERMBASE_EXTRACTION_GUIDE.md)):
  ```bash
  python3 scripts/ingest_batch.py --input candidates.json --dry-run --strict-lint --report-dir /tmp/report
  python3 scripts/ingest_batch.py --input candidates.json --strict-lint --report-dir /tmp/report
  ```
- **Rebuild** packs from legacy source markdown:
  ```bash
  python3 scripts/build_db.py --md <path-to-translation_algorithm.md> --out-dir db
  ```
