# Database Schema Specification

All dictionary data lives as UTF-8 **NFC**-normalized JSON files under immutable `db/` and layered `user-data/`.

## 1. `db/manifest.json`

```json
{
  "schema_version": "1.0",
  "packs": [
    {
      "id": "birth_certificates",
      "name": "Giấy khai sinh & Trích lục",
      "description": "Biểu mẫu khai sinh bản chính/bản sao, trích lục, định danh và mẫu 1993/2008.",
      "file": "packs/birth_certificates.json",
      "doc_types": ["BANG", "BC", "BS", "BTP/HT-2006-KS.1", "GCKH", "GKSDĐ", "LLTP2", "TLKS", "TP/HT 3"]
    }
  ]
}
```

- `schema_version`: Must be `"1.0"`.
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
| `doc_year` | `string` | No | Document year (e.g. `"2026"`, `"1997"`; UTF-8 NFC) |
| `form_code` | `string` | No | Official form/circular code (e.g. `"Mẫu số 01-TT / TT 200/2014/TT-BTC"`; UTF-8 NFC) |
| `form_variant` | `string` | No | Form edition label (UTF-8 NFC) |
| `direction_origin` | `string` | Yes | Enum: `"vi->en"`, `"en->vi"`, `"bidirectional"` |
| `status` | `string` | Yes | Enum: `"definitive"`, `"verified_sample"`, `"session_verified"`, `"corpus"` |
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
  `id,pack_id,vi,en,doc_types,form_variant,doc_year,form_code,direction_origin,status,notes,source`
- **`doc_types` encoding**: Pipe-delimited (`|`), e.g. `BC|GCKH`.
- **Backwards compatibility**: CSV/JSON imports lacking `doc_year` or `form_code` default those fields to `""`.

## 5. Validation & Generation Scripts

- **Validate** any `db/` directory:
  ```bash
  python3 scripts/validate_db.py db
  ```
  Checks `manifest.json`, `pack_id` regex, path containment inside `db/packs/`, global `id` uniqueness, non-empty NFC `vi`/`en`, `doc_year`/`form_code` NFC strings, `doc_types`, `status`, and `direction_origin`.
- **Rebuild** packs from source markdown + curated entries:
  ```bash
  python3 scripts/build_db.py --md <path-to-translation_algorithm.md> --out-dir db
  ```
