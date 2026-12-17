#!/usr/bin/env python3
"""Unit tests for the LexiSeal AI Termbase Expansion Framework (scripts/ingest_batch.py & templates/)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = APP_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import extract_docx_text  # noqa: E402
import ingest_batch  # noqa: E402
from validate_db import validate_db  # noqa: E402


def make_seed_db(db_dir: Path) -> None:
    (db_dir / "packs").mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "2.0",
        "packs": [
            {
                "id": "shared_core",
                "name": "Thuật ngữ dùng chung",
                "description": "Shared core terms",
                "file": "packs/shared_core.json",
                "doc_types": ["BC", "GCKH"],
            },
            {
                "id": "birth_certificates",
                "name": "Giấy khai sinh",
                "description": "Birth certificates",
                "file": "packs/birth_certificates.json",
                "doc_types": ["BC"],
            },
            {
                "id": "financial_statements_and_tax",
                "name": "Báo cáo Tài chính & Thuế",
                "description": "Financial statements",
                "file": "packs/financial_statements_and_tax.json",
                "doc_types": ["BCTC"],
            },
        ],
    }
    (db_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    shared_pack = {
        "pack_id": "shared_core",
        "name": "Thuật ngữ dùng chung",
        "entries": [
            {
                "id": "sc-ho-va-ten",
                "vi": "Họ và tên",
                "en": "Full name",
                "doc_types": ["BC", "GCKH"],
                "doc_year": "2020",
                "form_code": "Mẫu chung",
                "form_variant": "Dùng chung",
                "direction_origin": "vi->en",
                "status": "definitive",
                "tags": ["common", "personal-info"],
                "occurrences": [
                    {
                        "doc_types": ["BC", "GCKH"],
                        "form_variant": "Dùng chung",
                        "form_code": "Mẫu chung",
                        "doc_year": "2020",
                        "status": "definitive",
                        "source": "seed",
                        "notes": "",
                    }
                ],
                "notes": "",
                "source": "seed",
            }
        ],
    }
    bc_pack = {
        "pack_id": "birth_certificates",
        "name": "Giấy khai sinh",
        "entries": [
            {
                "id": "bc-que-quan",
                "vi": "Quê quán",
                "en": "Hometown",
                "doc_types": ["BC"],
                "doc_year": "2024",
                "form_code": "Mẫu BC-2024",
                "form_variant": "GKS 2024",
                "direction_origin": "vi->en",
                "status": "definitive",
                "tags": ["birth", "address"],
                "occurrences": [
                    {
                        "doc_types": ["BC"],
                        "form_variant": "GKS 2024",
                        "form_code": "Mẫu BC-2024",
                        "doc_year": "2024",
                        "status": "definitive",
                        "source": "seed",
                        "notes": "",
                    }
                ],
                "notes": "",
                "source": "seed",
            },
            {
                "id": "bc-ghi-chu-multi",
                "vi": "Ghi chú",
                "en": "Remarks",
                "doc_types": ["BC", "TLKS"],
                "doc_year": "2020",
                "form_code": "Mẫu 2020",
                "form_variant": "GKS 2020",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["birth"],
                "occurrences": [
                    {
                        "doc_types": ["BC", "TLKS"],
                        "form_variant": "GKS 2020",
                        "form_code": "Mẫu 2020",
                        "doc_year": "2020",
                        "status": "verified_sample",
                        "source": "seed",
                        "notes": "",
                    }
                ],
                "notes": "",
                "source": "seed",
            },
        ],
    }
    bctc_pack = {
        "pack_id": "financial_statements_and_tax",
        "name": "Báo cáo Tài chính & Thuế",
        "entries": [
            {
                "id": "bctc-tai-san",
                "vi": "Tài sản ngắn hạn",
                "en": "Current assets",
                "doc_types": ["BCTC"],
                "doc_year": "2014",
                "form_code": "TT 200/2014/TT-BTC",
                "form_variant": "B01-DN",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["finance", "accounting"],
                "occurrences": [
                    {
                        "doc_types": ["BCTC"],
                        "form_variant": "B01-DN",
                        "form_code": "TT 200/2014/TT-BTC",
                        "doc_year": "2014",
                        "status": "verified_sample",
                        "source": "seed",
                        "notes": "",
                    }
                ],
                "notes": "",
                "source": "seed",
            }
        ],
    }
    (db_dir / "packs" / "shared_core.json").write_text(json.dumps(shared_pack, ensure_ascii=False, indent=2), encoding="utf-8")
    (db_dir / "packs" / "birth_certificates.json").write_text(json.dumps(bc_pack, ensure_ascii=False, indent=2), encoding="utf-8")
    (db_dir / "packs" / "financial_statements_and_tax.json").write_text(json.dumps(bctc_pack, ensure_ascii=False, indent=2), encoding="utf-8")


class TestIngestBatchFramework(unittest.TestCase):
    def test_template_batch_passes_strict_lint_and_live_dry_run(self) -> None:
        tpl_path = APP_ROOT / "templates" / "extraction_batch.template.json"
        self.assertTrue(tpl_path.is_file())
        cands = ingest_batch.load_candidates([tpl_path])
        errors, warnings = ingest_batch.lint_candidates(cands)
        self.assertEqual(errors, [], f"Template has lint errors: {errors}")
        self.assertEqual(warnings, [], f"Template has unexpected lint warnings: {warnings}")

        with tempfile.TemporaryDirectory() as tmp:
            rc = ingest_batch.main([
                "--db-dir", str(APP_ROOT / "db"),
                "--input", str(tpl_path),
                "--dry-run",
                "--strict-lint",
                "--report-dir", tmp,
            ])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "ingestion_report.md").is_file())
            self.assertTrue((Path(tmp) / "conflicts_pending.json").is_file())
            self.assertTrue((Path(tmp) / "overwrites_applied.json").is_file())

    def test_lint_catches_pii_placeholders_self_conflicts_and_coverage_warnings(self) -> None:
        bad_candidates = [
            # Placeholder mismatch ({date} missing in EN)
            {
                "vi": "Quyết định số {number} ngày {date}",
                "en": "Decision No. {number}",
                "doc_types": ["QDCC"],
                "doc_year": "2026",
                "form_code": "Mẫu QDCC",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["placeholder"],
            },
            # Invalid non-ASCII slot name + missing form_code
            {
                "vi": "Cấp cho {Họ tên}",
                "en": "Issued to {Họ tên}",
                "doc_types": ["BC"],
                "doc_year": "2026",
                "form_code": "",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["placeholder"],
            },
            # PII leaks (12-digit CCCD, email, phone, brand)
            {
                "vi": "Số CCCD 079123456789 email test@example.com ĐT 0901234567",
                "en": "ID 079123456789 by Việt Úc",
                "doc_types": ["BC"],
                "doc_year": "2026",
                "form_code": "Mẫu BC",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["identity"],
            },
            # Intra-batch self-conflict on same (vi, doc_type)
            {
                "vi": "Nơi sinh",
                "en": "Place of birth",
                "doc_types": ["BC"],
                "doc_year": "2026",
                "form_code": "Mẫu BC",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["birth"],
            },
            {
                "vi": "Nơi sinh",
                "en": "Birthplace",
                "doc_types": ["BC"],
                "doc_year": "2026",
                "form_code": "Mẫu BC",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["birth"],
            },
        ]
        errors, _ = ingest_batch.lint_candidates(bad_candidates)
        joined = "\n".join(errors)
        self.assertIn("mismatched {placeholder}", joined)
        self.assertIn("invalid placeholder", joined)
        self.assertIn("form_code", joined)
        self.assertIn("9/12-digit ID", joined)
        self.assertIn("email address", joined)
        self.assertIn("phone number", joined)
        self.assertIn("prohibited brand", joined)
        self.assertIn("conflicts with candidate[3]", joined)

        # Coverage advisory when >=15 flat field-label entries miss headers/clauses/signatures/placeholders
        flat_batch = [
            {
                "vi": f"Mục {i}",
                "en": f"Field {i}",
                "doc_types": ["BC"],
                "doc_year": "2026",
                "form_code": "Mẫu BC",
                "direction_origin": "vi->en",
                "status": "verified_sample",
                "tags": ["field-label"],
            }
            for i in range(16)
        ]
        errs, warns = ingest_batch.lint_candidates(flat_batch)
        self.assertEqual(errs, [])
        self.assertTrue(any("Granularity coverage advisory" in w for w in warns))

    def test_ingest_merge_promotion_conflict_hold_overwrite_split_and_resolutions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_dir = tmp_path / "db"
            report_dir = tmp_path / "report"
            make_seed_db(db_dir)
            self.assertEqual(validate_db(db_dir), 0)

            batch = {
                "batch_meta": {"batch_name": "unit_test_batch", "default_priority": "standard"},
                "candidates": [
                    # 1. Exact (vi, en) match spanning into BCTC -> merges & promotes to shared_core!
                    {
                        "vi": "Quê quán",
                        "en": "Hometown",
                        "doc_types": ["BCTC"],
                        "doc_year": "2026",
                        "form_code": "TT 200",
                        "direction_origin": "en->vi",
                        "status": "verified_sample",
                        "tags": ["finance"],
                        "source": "sample_bctc",
                    },
                    # 2. Same vi, NO overlapping doc_type -> valid domain variant (inserted)
                    {
                        "vi": "Quê quán",
                        "en": "Domicile",
                        "doc_types": ["BCTC"],
                        "doc_year": "2026",
                        "form_code": "TT 200",
                        "direction_origin": "vi->en",
                        "status": "verified_sample",
                        "tags": ["finance"],
                        "source": "sample_bctc",
                    },
                    # 3. Standard conflict on BC ("Quê quán" already definitive "Hometown") -> HELD BACK
                    {
                        "vi": "Quê quán",
                        "en": "Native place",
                        "doc_types": ["BC"],
                        "doc_year": "2026",
                        "form_code": "Mẫu BC-2026",
                        "direction_origin": "vi->en",
                        "status": "verified_sample",
                        "tags": ["birth"],
                        "source": "sample_bc_conflict",
                    },
                    # 4. Authoritative overwrite on subset of doc_types (BC only out of BC+TLKS) -> SPLITS cleanly!
                    {
                        "vi": "Ghi chú",
                        "en": "Notes",
                        "doc_types": ["BC"],
                        "doc_year": "2026",
                        "form_code": "Mẫu BC-2026",
                        "direction_origin": "vi->en",
                        "status": "definitive",
                        "priority": "overwrite",
                        "tags": ["birth", "print-ready"],
                        "source": "sample_ic_print",
                    },
                    # 5. Brand-new parameterized template with typed placeholders
                    {
                        "vi": "Quyết định số {number} ngày {date} của {authority}",
                        "en": "Decision No. {number} of {authority} dated {date}",
                        "doc_types": ["BC"],
                        "doc_year": "2026",
                        "form_code": "Mẫu BC-2026",
                        "direction_origin": "vi->en",
                        "status": "verified_sample",
                        "tags": ["placeholder", "clause", "birth"],
                        "source": "sample_bc_tpl",
                    },
                ],
            }
            cand_file = tmp_path / "candidates.json"
            cand_file.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")

            # Candidate[1] vs Candidate[0] on same vi "Quê quán" + BCTC would self-conflict in lint,
            # so use a separate non-overlapping doc_type "GCKH" for #2 to test valid domain variant cleanly.
            batch["candidates"][1]["doc_types"] = ["GCKH"]
            cand_file.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")

            # Dry-run first: disk must remain unchanged
            before_manifest = (db_dir / "manifest.json").read_text(encoding="utf-8")
            rc_dry = ingest_batch.main([
                "--db-dir", str(db_dir),
                "--input", str(cand_file),
                "--dry-run",
                "--strict-lint",
                "--report-dir", str(report_dir),
            ])
            self.assertEqual(rc_dry, 0)
            self.assertEqual((db_dir / "manifest.json").read_text(encoding="utf-8"), before_manifest)

            # Real ingest
            cands = ingest_batch.load_candidates([cand_file])
            errs, warns = ingest_batch.lint_candidates(cands)
            self.assertEqual(errs, [])
            summary = ingest_batch.ingest_batch(db_dir, cands, dry_run=False, report_dir=report_dir, warnings=warns)
            self.assertEqual(summary["exact_merged"], 1)
            self.assertEqual(summary["inserted_new"], 2)  # Domicile (GCKH) + placeholder template (BC)
            self.assertEqual(summary["overwrites"], 1)    # Ghi chú split for BC
            self.assertEqual(summary["held_conflicts"], 1)
            self.assertEqual(validate_db(db_dir), 0)

            # Verify shared_core promotion + bidirectional upgrade for "Quê quán" -> "Hometown"
            shared_entries = json.loads((db_dir / "packs" / "shared_core.json").read_text(encoding="utf-8"))["entries"]
            qq = next(e for e in shared_entries if e["id"] == "bc-que-quan")
            self.assertEqual(qq["doc_types"], ["BC", "BCTC"])
            self.assertEqual(qq["direction_origin"], "bidirectional")
            self.assertIn("common", qq["tags"])
            self.assertEqual(len(qq["occurrences"]), 2)

            # Verify split overwrite: old bc-ghi-chu-multi keeps TLKS only, new rev-* has BC -> "Notes"
            bc_entries = json.loads((db_dir / "packs" / "birth_certificates.json").read_text(encoding="utf-8"))["entries"]
            old_gc = next(e for e in bc_entries if e["id"] == "bc-ghi-chu-multi")
            self.assertEqual(old_gc["doc_types"], ["TLKS"])
            self.assertEqual(old_gc["en"], "Remarks")
            new_gc = next(e for e in bc_entries if e["vi"] == "Ghi chú" and e["en"] == "Notes")
            self.assertEqual(new_gc["doc_types"], ["BC"])
            self.assertEqual(new_gc["status"], "definitive")

            # Verify held conflict file & apply resolution ("keep_both")
            conflicts_file = report_dir / "conflicts_pending.json"
            conflicts = json.loads(conflicts_file.read_text(encoding="utf-8"))
            self.assertEqual(len(conflicts), 1)
            cid = conflicts[0]["conflict_id"]

            resolutions_file = tmp_path / "resolutions.json"
            resolutions_file.write_text(
                json.dumps({
                    "resolutions": [
                        {
                            "conflict_id": cid,
                            "action": "keep_both",
                            "distinct_doc_types": ["BC"],
                            "note": "Legacy variant kept for older forms",
                        }
                    ]
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            res_summary = ingest_batch.apply_resolutions(db_dir, conflicts_file, resolutions_file, dry_run=False)
            self.assertEqual(res_summary["added_both"], 1)
            self.assertEqual(validate_db(db_dir), 0)

            bc_entries_after = json.loads((db_dir / "packs" / "birth_certificates.json").read_text(encoding="utf-8"))["entries"]
            self.assertTrue(any(e["vi"] == "Quê quán" and e["en"] == "Native place" for e in bc_entries_after))

            # Verify overwrite_with_candidate & keep_existing resolution actions + unknown target_pack error
            res_keep = tmp_path / "res_keep.json"
            res_keep.write_text(json.dumps({"resolutions": [{"conflict_id": cid, "action": "keep_existing"}]}), encoding="utf-8")
            s_keep = ingest_batch.apply_resolutions(db_dir, conflicts_file, res_keep, dry_run=False)
            self.assertEqual(s_keep["kept_existing"], 1)

            res_ow = tmp_path / "res_ow.json"
            res_ow.write_text(
                json.dumps({"resolutions": [{"conflict_id": cid, "action": "overwrite_with_candidate", "status": "definitive"}]}),
                encoding="utf-8",
            )
            s_ow = ingest_batch.apply_resolutions(db_dir, conflicts_file, res_ow, dry_run=False)
            self.assertEqual(s_ow["overwritten"], 1)
            self.assertEqual(validate_db(db_dir), 0)

            with self.assertRaises(ValueError):
                ingest_batch.ingest_batch(
                    db_dir,
                    [{
                        "vi": "Gói lạ",
                        "en": "Unknown pack",
                        "doc_types": ["BC"],
                        "doc_year": "2026",
                        "form_code": "Mẫu BC",
                        "direction_origin": "vi->en",
                        "status": "verified_sample",
                        "tags": ["birth"],
                        "target_pack": "nonexistent_pack",
                    }],
                    dry_run=True,
                )

    def test_extract_docx_all_containers(self) -> None:
        w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        doc_xml = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<w:document {w}><w:body>'
            f'<w:p><w:r><w:t>GIẤY KHAI SINH</w:t></w:r>'
            f'<w:r><w:pict><w:txbxContent><w:p><w:r><w:t>ĐÃ KÝ VÀ ĐÓNG DẤU</w:t></w:r></w:p></w:txbxContent></w:pict></w:r>'
            f'</w:p>'
            f'<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Họ và tên</w:t></w:r></w:p></w:tc>'
            f'<w:tc><w:p><w:r><w:t>Full name</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            f'</w:body></w:document>'
        )
        header_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:hdr {w}><w:p><w:r><w:t>Mẫu BTP/HT-2006-KS.1</w:t></w:r></w:p></w:hdr>'
        footer_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:ftr {w}><w:p><w:r><w:t>Trang 1/1</w:t></w:r></w:p></w:ftr>'
        fn_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:footnotes {w}><w:footnote w:id="1"><w:p><w:r><w:t>(1) Ghi rõ cơ quan cấp.</w:t></w:r></w:p></w:footnote></w:footnotes>'

        with tempfile.TemporaryDirectory() as tmp:
            docx_path = Path(tmp) / "sample.docx"
            out_md = Path(tmp) / "dump.md"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
                zf.writestr("word/header1.xml", header_xml.encode("utf-8"))
                zf.writestr("word/footer1.xml", footer_xml.encode("utf-8"))
                zf.writestr("word/footnotes.xml", fn_xml.encode("utf-8"))

            sections = extract_docx_text.extract_docx(docx_path)
            self.assertEqual(sections["headers"], ["Mẫu BTP/HT-2006-KS.1"])
            self.assertEqual(sections["body"], ["GIẤY KHAI SINH", "| Họ và tên | Full name |"])
            self.assertEqual(sections["textboxes"], ["ĐÃ KÝ VÀ ĐÓNG DẤU"])
            self.assertEqual(sections["footnotes"], ["(1) Ghi rõ cơ quan cấp."])
            self.assertEqual(sections["footers"], ["Trang 1/1"])

            rc = extract_docx_text.main([str(docx_path), "--out", str(out_md)])
            self.assertEqual(rc, 0)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("Floating Textboxes & Stamps", md_text)
            self.assertIn("ĐÃ KÝ VÀ ĐÓNG DẤU", md_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
