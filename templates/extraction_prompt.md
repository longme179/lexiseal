# AI Agent Prompt Template — LexiSeal Termbase Expansion

Copy and adapt this brief when assigning an AI agent or subagent to ingest a new batch of bilingual documents into LexiSeal.

---

```text
TASK: Expand LexiSeal's bilingual VI ↔ EN database (`db/`) from the following source folder(s):
- <PATH_TO_SOURCE_FOLDER_1>
- <PATH_TO_SOURCE_FOLDER_2>

PRIORITY MODE: standard | overwrite (use "overwrite" ONLY for print-ready authoritative documents explicitly marked by the user)

MANDATORY READING BEFORE STARTING:
1. Read `AGENTS.md`
2. Read `docs/AI_TERMBASE_EXTRACTION_GUIDE.md`
3. Inspect `templates/extraction_batch.template.json` and `db/manifest.json`

EXECUTION CHECKLIST:
1. Read EVERY file in the source folder(s). For `.docx`, run `python3 scripts/extract_docx_text.py <folder> --out /tmp/docx_dump.md` so body paragraphs, nested tables, headers, footers, footnotes, and floating textboxes (`w:txbxContent`) are all captured. For scanned PDFs/images, verify diacritics, numbers, and form codes carefully; never guess illegible text.
2. Perform a complete 6-Layer Sweep on every document pair so nothing is missed:
   - Layer 1: Document chrome, headers, titles, subtitles, form codes, `(BẢN CHÍNH)`/`(BẢN SAO)`
   - Layer 2: Field labels & parenthetical instructions (`(ghi bằng chữ)`, `(nếu có)`)
   - Layer 3: Table headers, row items, units, standardized enum values
   - Layer 4: Full clauses, legal recitals (`Căn cứ...`), operative articles, validity notices, footnotes
   - Layer 5: Stamps, seals, signature titles (`TM.`, `KT.`, `TL.`), notary/translator certifications, Apostille blocks
   - Layer 6: Parameterized templates — anonymize client-specific PII into `...` (same-order blanks) or typed `{slot}` placeholders (`{name}`, `{date}`, `{number}`, `{authority}`, `{place}`, `{address}`, `{role}`, `{org}`, `{amount}`, `{period}`, `{document}`, `{code}`) with identical `{slot}` sets on both VI and EN sides.
3. Also extract reusable sub-phrases inside long clauses (multi-granularity rule) without adding trivial single-word noise.
4. Scrub ALL client PII (names, CCCD/CMND, passport/tax/bank numbers, phone/email, street addresses) and legacy agency names. Use anonymized `source` identifiers.
5. Write extracted candidates to a temporary JSON file following `templates/extraction_batch.template.json` (ensure UTF-8 NFC, non-empty `doc_year` and `form_code`, valid lowercase slug `tags`).
6. Run strict lint + dry-run first:
   python3 scripts/ingest_batch.py --input <candidates.json> --dry-run --strict-lint --report-dir <report_dir>
   Resolve all lint errors and inspect any layer-coverage warnings.
7. Run ingestion:
   python3 scripts/ingest_batch.py --input <candidates.json> --strict-lint --report-dir <report_dir>
8. Run full verification gate:
   python3 scripts/validate_db.py db
   go test -count=1 -race ./...
   python3 -m unittest discover -s tests -v
   node tests/test_static_js.mjs
   python3 scripts/build_web.py
9. Report exact stats (`added`, `exact_merged`, `overwrites`, `held_conflicts`) and present `<report_dir>/ingestion_report.md` to the user for approval on any held conflicts before pushing conflict resolutions.
```
