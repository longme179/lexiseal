# AI Termbase Extraction & Database Expansion Guide

This guide defines the standard framework for AI coding agents and subagents expanding LexiSeal's bilingual **Vietnamese ↔ English** legal & civil-status database (`db/`) from source documents (`.docx`, `.pdf`, scanned images, spreadsheets).

**Goal**: Maximize recall across every granularity level (terms, field labels, tables, clauses, paragraphs, stamps, and parameterized templates) while enforcing **zero client PII**, **zero duplicate `(vi, en)` pairs**, and **strict schema v2.0 compliance**.

---

## 1. The 6-Layer Document Sweep (Anti-Omission Checklist)

Never extract only the obvious field labels (`Họ và tên` ↔ `Full name`). Every bilingual document pair MUST be swept across **all 6 layers** in order:

| Layer | What to Extract | Common Omissions to Watch For | Recommended Tags |
| :--- | :--- | :--- | :--- |
| **1. Document Chrome & Headers** | National motto, issuing authority banners, form codes (`Mẫu số...`), document titles, subtitles, copy status (`(BẢN CHÍNH)`, `(BẢN SAO)`), page headers/footers | Parenthetical subtitles, circular/decree references in top-right form boxes, `(Ban hành kèm theo Thông tư số ...)` | `header`, `copy-status`, `form-code` |
| **2. Field Labels & Parentheticals** | Every printed form field label, inline instructions, checkbox/option labels | Parenthetical instructions like `(ghi bằng chữ)` / `(in words)`, `(nếu có)` / `(if any)`, `(Ký, ghi rõ họ tên)` | `personal-info`, `date-time`, `address`, `identity`, `field-label` |
| **3. Tables, Ledgers & Enums** | Every column header, row label, subtotal/total line, accounting item code, unit, and standardized field value (gender, marital status, ethnicity, academic grade, military rank) | Footnote markers `*`, `(1)`, `(2)`, units (`Đơn vị tính: Đồng`), status enums (`Độc thân`, `Đã kết hôn`, `Không có án tích`), user-filled field values & address/ID templates | `table-header`, `enum`, `field-value`, `accounting`, `finance`, `education` |
| **4. Clauses, Sentences & Paragraphs** | Legal recitals (`Căn cứ...`), operative articles (`Điều 1...`), validity periods, alteration prohibitions, explanatory notes, footnotes | Multi-sentence disclaimers on the back of certificates, numbered footnote explanations `(1)... (2)...` | `clause`, `legal-basis`, `footnote` |
| **5. Stamps, Seals & Signatures** | Signature blocks (`TM.`, `KT.`, `TL.`, `TUQ.`), official titles, ink stamp text, notary/translator certification blocks, Apostille text | Round red seal text, square `"ĐÃ KÝ VÀ ĐÓNG DẤU"` / `"SIGNED AND SEALED"`, translator/notary certification paragraphs | `signature`, `seal`, `notarization`, `apostille`, `chuc-danh` |
| **6. Parameterized Templates (Placeholders)** | Boilerplate sentences/clauses containing client-specific variables (dates, names, numbers, places, authorities, amounts) | Skipping an entire legal clause just because it contains a client's name or date—always anonymize into a reusable template instead | `placeholder`, `clause` |

> **DOCX Extraction Tool**: Always run `python3 scripts/extract_docx_text.py <file_or_folder>` on `.docx` sources instead of ad-hoc parsers. It extracts **every** XML container—body paragraphs, nested tables, `word/header*.xml`, `word/footer*.xml`, footnotes/endnotes, and floating textboxes (`w:txbxContent`) where official stamps and form codes frequently live.

---

## 2. Multi-Granularity & Atomicity Rules

Translators search LexiSeal at different zoom levels—sometimes pasting a full sentence, sometimes typing a 2-word phrase. Follow these rules:

1. **Preserve the Full Reusable Unit**: If a document has a recurring legal sentence, disclaimer, or certification block, extract the **complete sentence/paragraph** as its own entry (with placeholders for any variable parts).
2. **Also Extract Reusable Sub-Phrases**: When a full sentence contains distinct reusable legal terms or agency titles (e.g., `Sở Tư pháp`, `Công chứng viên`, `Cơ sở dữ liệu hộ tịch điện tử`), extract those sub-phrases as **separate entries** as well.
3. **Never Split Indivisible Idioms**: Do not artificially chop fixed phrases where word-by-word translation is misleading (e.g., keep `Đăng ký khai sinh quá hạn` ↔ `Late birth registration` intact).
4. **Preserve Official Casing & Punctuation**:
   - Keep capitalization that carries legal/form conventions (e.g., `(BẢN CHÍNH)` ↔ `(THE ORIGINAL)`).
   - Strip trailing colons ONLY when inconsistent; keep colons when part of an explicit placeholder template (`Số: ... / Quyển số: ...` ↔ `No.: ... / Book No.: ...`).
   - Normalize typography to standard UTF-8 NFC (straight quotes unless legally paired, single spaces, no zero-width characters or stray OCR line breaks).
5. **No Single-Word Trivial Noise**: Skip isolated generic words with no legal/domain specificity (e.g., `và` ↔ `and`, `của` ↔ `of`) unless they carry a specific form/table meaning.

---

## 3. Placeholder & PII Anonymization Standard

### 3.1 When to Use `...` vs. Typed `{slot}` Placeholders

LexiSeal supports **two** clean placeholder formats:

1. **Ellipsis `...` (3 ASCII dots)** — Use for standard form blanks and single/same-order slots (matches LexiSeal's existing corpus convention):
   - `Số: ... / Quyển số: ...` ↔ `No.: ... / Book No.: ...`
   - `Ủy ban nhân dân ...` ↔ `People's Committee of ...`
   - `Căn cứ Nghị định số ...` ↔ `Pursuant to Decree No. ...`
2. **Typed `{slot}` Placeholders** — Use whenever a sentence/clause has **2+ variable slots whose order changes** between Vietnamese and English, or where slot meaning would be ambiguous with bare `...`:
   - `Quyết định số {number} ngày {date} của {authority}` ↔ `Decision No. {number} of {authority} dated {date}`
   - `Cấp ngày {date} tại {place}` ↔ `Issued on {date} at {place}`
   - `Chứng thực chữ ký của {role} là người dịch` ↔ `Certification of the signature of {role} as the translator`

### 3.2 Canonical `{slot}` Vocabulary

Always use **lowercase English `snake_case`** slot names (identical in both `vi` and `en`):

| Slot Token | Meaning | Example Substitution |
| :--- | :--- | :--- |
| `{name}` | Person's full name | `NGUYEN VAN A` → `{name}` |
| `{org}` | Company / organization / school / hospital name | `Công ty TNHH ABC` → `{org}` |
| `{authority}` | Government / court / police issuing authority | `UBND Quận 1` → `{authority}` |
| `{role}` | Official title / capacity | `Chủ tịch`, `Công chứng viên` → `{role}` |
| `{number}` | Document / certificate / case / ID / book number | `123/2024/QĐ` → `{number}` |
| `{code}` | Form code / tax code / circular code | `TP/HT-2010-KH.2` → `{code}` |
| `{date}` | Full date | `12/05/2024` / `May 12, 2024` → `{date}` |
| `{day}`, `{month}`, `{year}` | Split date components (when form separates `ngày ... tháng ... năm ...`) | `ngày {day} tháng {month} năm {year}` |
| `{place}` | City / province / district / ward / country | `TP. Hồ Chí Minh` → `{place}` |
| `{address}` | Full street address | `123 Lê Lợi...` → `{address}` |
| `{amount}` | Monetary amount or quantity | `500.000.000 VND` → `{amount}` |
| `{period}` | Duration / validity / fiscal period | `06 tháng`, `năm 2024` → `{period}` |
| `{document}` | Referenced document title | `Giấy khai sinh` → `{document}` |

**Mandatory Symmetry Rule**: Every `{slot}` appearing in `vi` MUST appear in `en` with the exact same spelling (enforced automatically by `scripts/ingest_batch.py --strict-lint`).

### 3.3 Strict Zero-PII & Brand Hygiene

Before writing any candidate batch, verify **zero** occurrences of:
- Client or family personal names (replace with `{name}` or omit example row).
- Personal ID numbers: CCCD (12 digits), CMND (9 digits), passport numbers, social security / tax IDs (MST), bank account numbers, phone numbers, email addresses.
- Specific street/house numbers (`123 Nguyễn Trãi...` → `{address}`).
- Legacy translation agency names or internal staff names.
- Raw client filenames in `source` — always anonymize `source` (e.g., `"batch_2026_12_gckh_sample"` instead of `"Ho_so_Nguyen_Van_A.docx"`).

---

## 4. OCR & Document Fidelity Protocol

1. **Prefer Authoritative Text Sources**: Use print-ready `.docx` / text-layer `.pdf` first; only OCR scanned PDFs/images when no text layer exists.
2. **Verify Low-Confidence OCR**: Re-inspect blurred scans visually (or with high-resolution crop/OCR) for:
   - Vietnamese diacritics (`ă/â`, `ô/ơ`, `ư`, `đ`, tone marks `hỏi/ngã/nặng`).
   - Official form codes (`BTP/HT-2006-KS.1`, `TP/HT-2010-KH.2`, `TT 200/2014/TT-BTC`) and document years.
3. **Never Hallucinate Missing Translations**: Only add pairs actually attested in the fed documents (or explicitly verified official equivalents). If one side is illegible in a scan, skip it and note it in the batch summary for the user.

---

## 5. Schema v2.0 Metadata, Tagging & Pack Routing

### 5.1 Required Candidate Fields

Every candidate fed to `scripts/ingest_batch.py` MUST provide:
- `vi` (string, non-empty, UTF-8 NFC)
- `en` (string, non-empty, UTF-8 NFC)
- `doc_types` (`string[]`, non-empty — uppercase document code, e.g. `["BC"]`, `["BCTC"]`)
- `doc_year` (string, non-empty — e.g. `"2026"`, `"2014"`, or `"General"` if genuinely undated)
- `form_code` (string, non-empty — e.g. `"Mẫu TP/HT-2010-KH.2"`, `"TT 200/2014/TT-BTC"`, or `"Standard"` if no printed code)
- `direction_origin` (`"vi->en"` | `"en->vi"` | `"bidirectional"`)
- `status` (`"definitive"` | `"verified_sample"` | `"session_verified"` | `"corpus"`)
- `tags` (`string[]`, non-empty, lowercase slugs matching `^[a-z0-9][a-z0-9-]{0,31}$`)
- Optional: `form_variant`, `notes`, `source` (anonymized), `priority` (`"standard"` | `"overwrite"`), `updated_revision` (`bool`), `target_pack` (override automatic pack routing).

### 5.2 Status Hierarchy

1. `definitive` — Official print-ready / agency-approved standard translation (`priority: "overwrite"`).
2. `verified_sample` — Attested in a verified completed bilingual translation sample from the company.
3. `session_verified` — Verified manually with the user in a review session.
4. `corpus` — Extracted from general reference corpora or older legacy templates.

### 5.3 Controlled Tag Vocabulary

Reuse existing tags to keep UI Tag filtering clean (combine 1 domain tag + 1–2 structural tags):
- **Structural tags**: `header`, `field-label`, `field-value`, `table-header`, `clause`, `placeholder`, `signature`, `seal`, `notarization`, `apostille`, `legal-basis`, `copy-status`, `footnote`, `enum`, `print-ready`, `common`
- **Content/Topic tags**: `personal-info`, `date-time`, `address`, `identity`, `chuc-danh`
- **Domain tags**: `civil-status`, `birth`, `marriage`, `criminal-record`, `police-check`, `court`, `toa-an`, `finance`, `accounting`, `ngan-hang`, `credit-note`, `education`, `corporate`, `doanh-nghiep`, `bvi`, `hksar`, `governance`, `register-of-directors`, `medical`, `tax`, `land`, `military`

### 5.4 Current Pack Routing Table (10 Packs)

`scripts/ingest_batch.py` reads `db/manifest.json` dynamically to route `doc_types`:

| Pack ID | Domain | Representative `doc_types` |
| :--- | :--- | :--- |
| `shared_core` | Cross-pack shared terms (auto-promoted when spanning 2+ packs) | *(auto-managed)* |
| `birth_certificates` | Birth certificates & extracts | `BC`, `BS`, `BTP/HT-2006-KS.1`, `GKSDĐ`, `GKS_1964`, `GKS_BACK`, `TLKS`, `TLKS_1970`, `TLKT`, `TP/HT 3` |
| `marriage_certificates` | Marriage & marital status | `DKKH`, `GCKH`, `TLKH`, `TP/HT6`, `XNTTHN` |
| `civil_status_corrections` | Civil status corrections | `GCT`, `QDCC`, `TLCC` |
| `police_checks` | Criminal record / Police Check #2 | `LLTP2`, `BAN_AN_HSST` |
| `education_military_finance_land` | Education, military, bank notices, land, household | `BANG`, `BANG_PHAT_HOC`, `BTT`, `GBCO`, `GIAY_CHO_TANG`, `HDMBN`, `HKD`, `QDXN`, `QSDĐ`, `SOA_FSA`, `SO_HO_KHAU`, `SO_TIET_KIEM`, `TON_GIAO` |
| `financial_statements_and_tax` | Financial statements & tax receipts | `BCTC`, `NSNN_RECEIPT`, `THUE_MON_BAI`, `THUE_TNDN` |
| `cards_and_certificates` | Health insurance, student cards, transcripts | `BHYT`, `GCN`, `HOC_BA_THCS`, `THE_HS` |
| `corporate_and_passports` | Corporate certs (BVI/HK), Apostille, passports, bank confirm | `BANKRUPTCY`, `BANK_CONFIRM`, `CAN_CUOC`, `CORP_CERT`, `PASSPORT`, `REG_DIRECTORS`, `REG_MEMBERS` |
| `us_legal_and_medical` | US court/marriage/death & MoH medical facilities | `HEALTH_FACILITY`, `MED_DEVICE`, `US_COURT_TX`, `US_DEATH_IL`, `US_MARRIAGE_CA`, `US_MARRIAGE_MD`, `US_MARRIAGE_UT` |

**When to create a new pack**: Only when adding a substantial new document domain (typically 20+ entries) that does not fit any existing pack. Register the new pack in `db/manifest.json` (matching `^[a-z0-9][a-z0-9_-]{0,63}$`) before ingesting, or pass `target_pack` after registering it.

---

## 6. Conflict-Hold & Overwrite Decision Matrix

| Scenario | Behavior of `scripts/ingest_batch.py` |
| :--- | :--- |
| Exact `(NFC(vi), NFC(en))` match | Merges `doc_types`, `occurrences[]`, `tags[]`, highest `status`, `direction_origin`, and promotes to `shared_core` if spanning 2+ packs. |
| Same normalized `vi`, **no overlapping `doc_type`** | Inserted as a valid domain-specific variant (not a conflict). |
| Same normalized `vi` + overlapping `doc_type`, different `en`, **`priority: "overwrite"`** (or `updated_revision: true`, or newer `doc_year` vs non-`definitive` entry) | Overwrites `en` for overlapping `doc_types` (splitting cleanly if existing entry covers unrelated `doc_types`) and logs to `overwrites_applied.json`. |
| Same normalized `vi` + overlapping `doc_type`, different `en`, **`priority: "standard"`** | **Held back** from `db/` and written to `conflicts_pending.json` + `ingestion_report.md` for human approval. |

---

## 7. Standard 5-Step Agent Execution Pipeline

1. **Extract**: Read fed documents across all 6 layers and write a candidate JSON file following [templates/extraction_batch.template.json](../templates/extraction_batch.template.json) (outside `db/`, e.g. in scratch/temp).
2. **Lint & Dry-Run**:
   ```bash
   python3 scripts/ingest_batch.py --input /path/to/candidates.json --dry-run --strict-lint --report-dir /tmp/lexiseal_report
   ```
   Fix every lint error (PII, placeholder mismatch, missing `doc_year`/`form_code`, invalid tags) and review any coverage advisory warnings (e.g., missing `header`, `signature`, `clause`, or `placeholder` layers).
3. **Ingest**:
   ```bash
   python3 scripts/ingest_batch.py --input /path/to/candidates.json --strict-lint --report-dir /tmp/lexiseal_report
   ```
   The script atomically updates `db/packs/*.json` + `db/manifest.json` and runs `scripts/validate_db.py db` automatically.
4. **Report & Resolve Conflicts (if any)**:
   - Present `/tmp/lexiseal_report/ingestion_report.md` (and `conflicts_pending.json`) to the user.
   - Once the user approves decisions, record them using [templates/conflict_resolution.template.json](../templates/conflict_resolution.template.json) and apply:
     ```bash
     python3 scripts/ingest_batch.py \
       --apply-resolutions /tmp/lexiseal_report/resolutions.json \
       --conflicts-file /tmp/lexiseal_report/conflicts_pending.json
     ```
5. **Full Verification Gate** (required before commit/push):
   ```bash
   python3 scripts/validate_db.py db
   go test -count=1 -race ./...
   python3 -m unittest discover -s tests -v
   node tests/test_static_js.mjs
   python3 scripts/build_web.py
   ```
