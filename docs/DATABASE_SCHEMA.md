# Database Schema Specification

All dictionary data lives under `db/` as UTF-8 **NFC**-normalized JSON files.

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
| `form_variant` | `string` | No | Form code or edition label (UTF-8 NFC) |
| `doc_year` | `string` | No | Document year provenance (e.g. `"2024"`, UTF-8 NFC) |
| `form_code` | `string` | No | Official form code (e.g. `"Mẫu BTP/HT-2006-KS.1"`, UTF-8 NFC) |
| `direction_origin` | `string` | Yes | Enum: `"vi->en"`, `"en->vi"`, `"bidirectional"` |
| `status` | `string` | Yes | Enum: `"definitive"`, `"verified_sample"`, `"session_verified"`, `"corpus"` |
| `notes` | `string` | No | Usage or disambiguation notes |
| `source` | `string` | No | Source file or reference identifier |

## 3. CSV Import / Export Contract

- **Encoding**: Exported with **UTF-8 BOM** (`utf-8-sig`) for seamless Microsoft Excel opening; imported with BOM stripping.
- **Columns** (exact order): `id,pack_id,vi,en,doc_types,form_variant,doc_year,form_code,direction_origin,status,notes,source`
- **Backwards compatibility**: Older JSON/CSV imports omitting `doc_year` or `form_code` default to `""`.
- **`doc_types` encoding**: Pipe-delimited (`|`), e.g. `BC|GCKH`.

## 4. Validation & Generation Scripts

- **Validate** any `db/` directory:
  ```bash
  python3 scripts/validate_db.py db
  ```
  Checks `manifest.json`, `pack_id` regex, path containment inside `db/packs/`, global `id` uniqueness, non-empty NFC `vi`/`en`, `doc_types`, `status`, and `direction_origin`.
- **Rebuild** packs from source markdown + curated entries:
  ```bash
  python3 scripts/build_db.py --md <path-to-translation_algorithm.md> --out-dir db
  ```
