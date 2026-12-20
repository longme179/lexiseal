#!/usr/bin/env python3
"""Comprehensive unit and live HTTP smoke tests for LexiSeal."""

from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import threading
import unittest
import unicodedata
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

_DIRECT_OPENER = build_opener(ProxyHandler({}))

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

import app  # noqa: E402


def seed_temp_db(db_dir: Path) -> None:
    """Create a minimal modular DB in a temporary directory for isolated mutation tests."""
    packs_dir = db_dir / "packs"
    packs_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "1.0",
        "packs": [
            {
                "id": "birth_certificates",
                "name": "Birth Certificates",
                "description": "Birth certificate terms",
                "file": "packs/birth_certificates.json",
                "doc_types": ["BC", "BS", "TLKS"],
            },
            {
                "id": "us_legal_and_medical",
                "name": "US Legal & Medical",
                "description": "US legal and medical terms",
                "file": "packs/us_legal_and_medical.json",
                "doc_types": ["US_COURT_TX", "HEALTH_FACILITY"],
            },
        ],
    }
    app.atomic_write_json(db_dir / "manifest.json", manifest)
    app.atomic_write_json(
        packs_dir / "birth_certificates.json",
        {
            "pack_id": "birth_certificates",
            "name": "Birth Certificates",
            "entries": [
                {
                    "id": "bc-giay-khai-sinh",
                    "vi": "GIẤY KHAI SINH",
                    "en": "BIRTH CERTIFICATE",
                    "doc_types": ["BC", "BS"],
                    "form_variant": "BTP/HT-2006",
                    "direction_origin": "vi-en",
                    "status": "definitive",
                    "notes": "Standard title",
                    "source": "translation_algorithm.md",
                },
                {
                    "id": "bc-que-quan-origin",
                    "vi": "Quê quán",
                    "en": "Place of origin",
                    "doc_types": ["BC"],
                    "form_variant": "Form cũ",
                    "direction_origin": "vi-en",
                    "status": "corpus",
                    "notes": "",
                    "source": "translation_algorithm.md",
                },
                {
                    "id": "tlks-que-quan-homeland",
                    "vi": "Quê quán",
                    "en": "Homeland",
                    "doc_types": ["TLKS"],
                    "form_variant": "Form mới",
                    "direction_origin": "vi-en",
                    "status": "definitive",
                    "notes": "Definitive TLKS",
                    "source": "TRICH LUC KHAI SINH_definitive sample.docx",
                },
                {
                    "id": "bc-nguoi-di-khai-sinh",
                    "vi": "Người đi khai sinh",
                    "en": "Full name of the Birth Declarant",
                    "doc_types": ["BC"],
                    "form_variant": "Form cũ",
                    "direction_origin": "vi-en",
                    "status": "verified_sample",
                    "notes": "",
                    "source": "translation_algorithm.md",
                },
                {
                    "id": "bc-dang-ky-lai",
                    "vi": "ĐĂNG KÝ LẠI",
                    "en": "RE-REGISTRATION",
                    "doc_types": ["BTP/HT-2006-KS.1"],
                    "form_variant": "2008 Re-registration",
                    "direction_origin": "vi-en",
                    "status": "verified_sample",
                    "notes": "",
                    "source": "media_1796625275145_55851458.docx",
                },
            ],
        },
    )
    app.atomic_write_json(
        packs_dir / "us_legal_and_medical.json",
        {
            "pack_id": "us_legal_and_medical",
            "name": "US Legal & Medical",
            "entries": [
                {
                    "id": "med-tram-y-te-xa",
                    "vi": "Trạm y tế xã",
                    "en": "Commune Health Station",
                    "doc_types": ["HEALTH_FACILITY"],
                    "form_variant": "Medical",
                    "direction_origin": "vi-en",
                    "status": "session_verified",
                    "notes": "Confirmed official term",
                    "source": "session",
                }
            ],
        },
    )


class TestDictStoreIsolated(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.tmp.name) / "db"
        seed_temp_db(self.db_dir)
        self.store = app.DictStore(self.db_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_diacritic_and_d_bar_folding(self) -> None:
        res1 = self.store.search("giay khai sinh", direction="vi-en")
        self.assertEqual(res1["total"], 1)
        self.assertEqual(res1["results"][0]["en"], "BIRTH CERTIFICATE")

        # đ / Đ -> d folding
        res2 = self.store.search("di khai sinh", direction="vi-en")
        self.assertEqual(res2["total"], 1)
        self.assertEqual(res2["results"][0]["id"], "bc-nguoi-di-khai-sinh")

        res3 = self.store.search("dang ky lai", direction="vi-en")
        self.assertEqual(res3["total"], 1)
        self.assertEqual(res3["results"][0]["en"], "RE-REGISTRATION")

        # Punctuation & typography-tolerant matching
        self.assertEqual(app.clean_fold(app.fold_text("(BẢN CHÍNH)")), "ban chinh")
        self.assertEqual(
            app.clean_fold(app.fold_text("People’s Committee")),
            app.clean_fold(app.fold_text("People's Committee")),
        )
        self.assertEqual(
            app.clean_fold(app.fold_text("Independence – Freedom – Happiness")),
            app.clean_fold(app.fold_text("Independence - Freedom - Happiness")),
        )

    def test_strict_two_way_and_ranking(self) -> None:
        # vi-en should NOT match English-only query "RE-REGISTRATION"
        vi_only = self.store.search("RE-REGISTRATION", direction="vi-en")
        self.assertEqual(vi_only["total"], 0)

        # en-vi matches English and returns matched_side="en"
        en_only = self.store.search("RE-REGISTRATION", direction="en-vi")
        self.assertEqual(en_only["total"], 1)
        self.assertEqual(en_only["results"][0]["matched_side"], "en")

        # Variant ranking: Quê quán definitive (Homeland) ranks before corpus (Place of origin)
        variants = self.store.search("que quan", direction="auto")
        self.assertEqual(variants["total"], 2)
        self.assertEqual(variants["results"][0]["en"], "Homeland")
        self.assertEqual(variants["results"][1]["en"], "Place of origin")

    def test_atomic_crud_and_nfc_normalization(self) -> None:
        # Repo defaults are immutable
        repo_res = self.store.search("Quê quán", direction="vi-en")
        repo_id = repo_res["results"][0]["id"]
        with self.assertRaises(app.ValidationError):
            self.store.update_entry(repo_id, {"en": "Hacked"})
        with self.assertRaises(app.ValidationError):
            self.store.delete_entry(repo_id)

        # Dedup check: creating exact (vi, en) of active repo_default raises ConflictError
        repo_vi = repo_res["results"][0]["vi"]
        repo_en = repo_res["results"][0]["en"]
        with self.assertRaises(app.ConflictError):
            self.store.create_entry({"vi": repo_vi, "en": repo_en})

        # Toggle repo_default off -> overrides.json persists & include_disabled works
        ov = self.store.toggle_default({"entry_id": repo_id, "disabled": True})
        self.assertIn(repo_id, ov["disabled_defaults"])
        self.assertTrue((self.db_dir / "user-data" / "overrides.json").exists())
        hidden = self.store.search("Quê quán", direction="vi-en", include_disabled=False)
        self.assertNotIn(repo_id, [r["id"] for r in hidden["results"]])
        shown = self.store.search("Quê quán", direction="vi-en", include_disabled=True)
        self.assertTrue(any(r["id"] == repo_id and r["disabled"] for r in shown["results"]))

        # NFD input should be stored as NFC in user_custom (routing off repo_default pack)
        nfd_vi = unicodedata.normalize("NFD", "Họ và tên")
        created = self.store.create_entry(
            {
                "pack_id": "birth_certificates",
                "vi": nfd_vi,
                "en": "Full name",
                "doc_types": ["BC"],
                "form_variant": "Form cũ",
                "doc_year": "2008",
                "form_code": unicodedata.normalize("NFD", "Mẫu BTP/HT-2006"),
                "status": "definitive",
            }
        )
        self.assertEqual(created["pack_id"], "user_custom")
        self.assertEqual(created["origin"], "user")
        self.assertEqual(created["vi"], unicodedata.normalize("NFC", "Họ và tên"))
        self.assertTrue(unicodedata.is_normalized("NFC", created["vi"]))
        self.assertEqual(created["doc_year"], "2008")
        self.assertEqual(created["form_code"], unicodedata.normalize("NFC", "Mẫu BTP/HT-2006"))

        # Reload from disk to verify persistence
        reloaded = app.DictStore(self.db_dir)
        found = reloaded.search("Ho va ten", direction="vi-en")
        self.assertEqual(found["total"], 1)

        # Update & move to custom user pack
        updated = reloaded.update_entry(
            created["id"],
            {
                "en": "Full Name",
                "pack_id": "my_user_pack",
                "status": "verified_sample",
                "doc_year": "2024",
                "form_code": "Mẫu 01-TT",
            },
        )
        self.assertEqual(updated["pack_id"], "my_user_pack")
        self.assertEqual(updated["en"], "Full Name")
        self.assertEqual(updated["doc_year"], "2024")
        self.assertEqual(updated["form_code"], "Mẫu 01-TT")

        # Export pack=user JSON & CSV
        user_json = reloaded.export_json("user")
        self.assertTrue(any(p["pack_id"] == "my_user_pack" and len(p["entries"]) == 1 for p in user_json["packs"]))
        self.assertIn(repo_id, user_json["overrides"]["disabled_defaults"])
        user_csv = reloaded.export_csv("user")
        self.assertTrue(user_csv.startswith(b"\xef\xbb\xbf"))

        # Delete
        deleted = reloaded.delete_entry(created["id"])
        self.assertEqual(deleted["deleted"], created["id"])
        self.assertEqual(app.DictStore(self.db_dir).search("Ho va ten")["total"], 0)

    def test_path_traversal_protection(self) -> None:
        for bad_id in ["../evil", "../../etc/passwd", "packs/evil", "BadUpper", "", "a/b", "con", "nul", "com1", "lpt9"]:
            with self.assertRaises(app.ValidationError):
                self.store.validate_pack_id(bad_id)
            with self.assertRaises(app.ValidationError):
                self.store.export_json(bad_id if bad_id else "../x")

    def test_json_and_csv_bom_round_trip(self) -> None:
        # Export CSV and verify UTF-8 BOM
        csv_bytes = self.store.export_csv("birth_certificates")
        self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))

        rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 5)

        # Import into a new pack via CSV (with doc_year & form_code)
        new_csv = (
            "\ufeffid,pack_id,vi,en,doc_types,form_variant,doc_year,form_code,direction_origin,status,notes,source\r\n"
            'custom-1,custom_pack,"Giấy xác nhận, bản chính","Confirmation Letter, Original","CUSTOM|CERT",2026,2026,"Mẫu 01",vi-en,session_verified,"Ghi chú tiếng Việt",manual\r\n'
        )
        summary = self.store.import_data("csv", new_csv.encode("utf-8"), mode="merge")
        self.assertEqual(summary["added"], 1)
        self.assertIn("custom_pack", summary["packs"])

        # Backwards-compatible CSV import without doc_year/form_code columns
        legacy_csv = (
            "id,pack_id,vi,en,doc_types,form_variant,direction_origin,status,notes,source\r\n"
            'custom-legacy,custom_pack,"Giấy cũ","Legacy Letter","CUSTOM",2008,vi-en,corpus,"",legacy\r\n'
        )
        summary_legacy = self.store.import_data("csv", legacy_csv.encode("utf-8"), mode="merge")
        self.assertEqual(summary_legacy["added"], 1)

        # Export bundle JSON and re-import in replace mode
        bundle = self.store.export_json("all")
        self.assertEqual(len(bundle["packs"]), 3)
        rep = self.store.import_data("json", json.dumps(bundle, ensure_ascii=False), mode="replace")
        self.assertEqual(rep["total_entries"], 8)


class TestLiveHttpAndLiveDb(unittest.TestCase):
    """Live HTTP smoke tests against the real db/ built by @style-researcher."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.live_db = APP_ROOT / "db"
        if not (cls.live_db / "manifest.json").exists():
            raise unittest.SkipTest("Live db/manifest.json not present yet.")
        cls.server = app.create_server("127.0.0.1", 0, cls.live_db)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "server"):
            cls.server.shutdown()
            cls.server.server_close()

    def _get_json(self, path: str) -> tuple[int, dict]:
        with _DIRECT_OPENER.open(f"{self.base_url}{path}") as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_ui_and_meta(self) -> None:
        with _DIRECT_OPENER.open(f"{self.base_url}/") as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("LexiSeal", html)

        with _DIRECT_OPENER.open(f"{self.base_url}/assets/logo.svg") as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("image/svg+xml", resp.headers.get("Content-Type", ""))
            svg = resp.read().decode("utf-8")
            self.assertIn("<svg", svg)

        with _DIRECT_OPENER.open(f"{self.base_url}/assets/fonts/BeVietnamPro-Regular.woff2") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Type"), "font/woff2")
            self.assertIn("immutable", resp.headers.get("Cache-Control", ""))
            font_bytes = resp.read()
            self.assertGreater(len(font_bytes), 1000)
            self.assertTrue(font_bytes.startswith(b"wOF2"))

        for bad_font in ("/assets/fonts/OFL.txt", "/assets/fonts/..%2Flogo.svg", "/assets/fonts/"):
            with self.assertRaises(HTTPError) as ctx:
                _DIRECT_OPENER.open(f"{self.base_url}{bad_font}")
            self.assertEqual(ctx.exception.code, 404)

        status, meta = self._get_json("/api/meta")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(meta["total_entries"], 836)
        self.assertEqual(len(meta["packs"]), 10)
        self.assertGreater(len(meta["tags"]), 0)
        self.assertIn("os_paths", meta["storage"])
        self.assertIn("windows", meta["storage"]["os_paths"])

    def test_required_live_queries(self) -> None:
        vi_queries = [
            "Họ và tên",
            "Quê quán",
            "Chứng nhận sao y bản chính",
            "Trạm y tế xã",
        ]
        for q in vi_queries:
            status, data = self._get_json(f"/api/search?q={quote(q)}&dir=vi-en")
            self.assertEqual(status, 200)
            self.assertGreater(data["total"], 0, f"Expected VI->EN results for {q}")

        en_queries = [
            "Hometown",
            "RE-REGISTRATION",
            "Certified Copy of Marriage Record",
            "Petition to Change the Name of an Adult",
        ]
        for q in en_queries:
            status, data = self._get_json(f"/api/search?q={quote(q)}&dir=en-vi")
            self.assertEqual(status, 200)
            self.assertGreater(data["total"], 0, f"Expected EN->VI results for {q}")

    def test_live_export_and_path_traversal_http(self) -> None:
        with _DIRECT_OPENER.open(f"{self.base_url}/api/export?format=csv&pack=all") as resp:
            self.assertEqual(resp.status, 200)
            raw = resp.read()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))

        req = Request(f"{self.base_url}/api/export?format=json&pack=../../etc")
        with self.assertRaises(HTTPError) as ctx:
            _DIRECT_OPENER.open(req)
        self.assertEqual(ctx.exception.code, 400)

    def test_audit_security_and_http_edge_cases(self) -> None:
        # HEAD / and HEAD /api/health
        req_head = Request(f"{self.base_url}/api/health", method="HEAD")
        with _DIRECT_OPENER.open(req_head) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), b"")

        # 405 Method Not Allowed with Allow header
        req_get_entries = Request(f"{self.base_url}/api/entries", method="GET")
        with self.assertRaises(HTTPError) as ctx:
            _DIRECT_OPENER.open(req_get_entries)
        self.assertEqual(ctx.exception.code, 405)
        self.assertIn("POST", ctx.exception.headers.get("Allow", ""))

        # POST unknown route must return 404 before body validation
        req_404 = Request(
            f"{self.base_url}/api/nonexistent",
            data=b"",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            _DIRECT_OPENER.open(req_404)
        self.assertEqual(ctx.exception.code, 404)

        # CSRF & Content-Type guards
        req_plain = Request(
            f"{self.base_url}/api/entries",
            data=b'{"vi":"a","en":"b"}',
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            _DIRECT_OPENER.open(req_plain)
        self.assertEqual(ctx.exception.code, 415)

        req_cross = Request(
            f"{self.base_url}/api/entries",
            data=b'{"vi":"a","en":"b"}',
            headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            _DIRECT_OPENER.open(req_cross)
        self.assertEqual(ctx.exception.code, 403)

        req_bad_origin = Request(
            f"{self.base_url}/api/entries",
            data=b'{"vi":"a","en":"b"}',
            headers={"Content-Type": "application/json", "Origin": "https://evil.example.com"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            _DIRECT_OPENER.open(req_bad_origin)
        self.assertEqual(ctx.exception.code, 403)


class TestAuditStoreAndScriptsRegression(unittest.TestCase):
    """Regression tests for all Python backend, validation, build_web, and Mach-O bugs."""

    def test_atomic_import_phantom_pack_corrupt_json_and_occ_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "db"
            user_dir = Path(tmp) / "user-data"
            seed_temp_db(db_dir)
            store = app.DictStore(db_dir, user_dir=user_dir)

            # Reserved pack IDs 'all' and 'user' rejected
            for bad in ("all", "user"):
                with self.assertRaises(app.ValidationError):
                    store.create_entry({"pack_id": bad, "vi": f"A {bad}", "en": f"B {bad}"})

            # '..' rejected in entry id on create
            with self.assertRaises(app.ValidationError):
                store.create_entry({"id": "bad..id", "vi": "X", "en": "Y"})

            # Invalid occurrence status rejected
            with self.assertRaises(app.ValidationError):
                store.create_entry({
                    "vi": "Mục sai", "en": "Bad Occ",
                    "occurrences": [{"doc_types": ["BC"], "status": "bogus_status"}],
                })

            created = store.create_entry({"pack_id": "user_custom", "vi": "Mục gốc", "en": "Root"})

            # UpdateEntry must not create phantom pack on validation failure
            with self.assertRaises(app.ValidationError):
                store.update_entry(created["id"], {"pack_id": "ghost_pack", "vi": ""})
            self.assertNotIn("ghost_pack", [p["id"] for p in store.get_meta()["packs"]])

            # Atomic import rollback on replace error
            bad_replace = json.dumps({
                "packs": [{"pack_id": "user_custom", "entries": [
                    {"id": "ok-1", "vi": "Hợp lệ", "en": "Valid"},
                    {"id": "bad-2", "vi": "", "en": "Invalid"},
                ]}]
            })
            with self.assertRaises(app.ValidationError):
                store.import_data("json", bad_replace, mode="replace")
            # Original entry must still exist
            res = store.search("Mục gốc", direction="vi-en", pack_id="user_custom")
            self.assertEqual(res["total"], 1)

            # Duplicate pack_id in bundle accumulates both + occurrences dedup on re-import
            dup_bundle = json.dumps({
                "packs": [
                    {"pack_id": "dup_p", "entries": [{"id": "d1", "vi": "Một", "en": "One", "occurrences": [{"doc_types": ["BC"], "status": "corpus"}]}]},
                    {"pack_id": "dup_p", "entries": [{"id": "d2", "vi": "Hai", "en": "Two"}]},
                ]
            })
            summary = store.import_data("json", dup_bundle, mode="merge")
            self.assertEqual(summary["added"], 2)
            store.import_data("json", dup_bundle, mode="merge")
            entry_d1 = store._entries_by_id["d1"][2]
            self.assertEqual(len(entry_d1["occurrences"]), 1)

            # CSV formula neutralization
            store.create_entry({"id": "eq-1", "pack_id": "user_custom", "vi": "=1+1", "en": "Eq"})
            csv_out = store.export_csv("user_custom").decode("utf-8-sig")
            self.assertIn("'=1+1", csv_out)

            # Corrupted user JSON with wrong top-level types must not crash reload
            (user_dir / "manifest.json").write_text("[]", encoding="utf-8")
            store.reload()
            (user_dir / "manifest.json").write_text(json.dumps({"packs": [{"id": "user_custom", "file": "packs/user_custom.json"}]}), encoding="utf-8")
            (user_dir / "packs" / "user_custom.json").write_text('{"entries": null}', encoding="utf-8")
            store.reload()

    def test_validate_db_build_web_and_macho_scripts(self) -> None:
        import importlib.util

        # 1. validate_db catches orphan packs & bad IDs
        spec_v = importlib.util.spec_from_file_location("validate_db", APP_ROOT / "scripts" / "validate_db.py")
        val_mod = importlib.util.module_from_spec(spec_v)
        spec_v.loader.exec_module(val_mod)
        with tempfile.TemporaryDirectory() as tmp:
            tdb = Path(tmp) / "db"
            (tdb / "packs").mkdir(parents=True)
            (tdb / "manifest.json").write_text(json.dumps({"schema_version": "2.0", "packs": []}), encoding="utf-8")
            (tdb / "packs" / "orphan.json").write_text('{"pack_id":"orphan","entries":[]}', encoding="utf-8")
            self.assertEqual(val_mod.validate_db(tdb), 1)

        # 2. make_macos_universal rejects non-Mach-O / swapped arch slices
        spec_m = importlib.util.spec_from_file_location("make_macos_universal", APP_ROOT / "scripts" / "make_macos_universal.py")
        mac_mod = importlib.util.module_from_spec(spec_m)
        spec_m.loader.exec_module(mac_mod)
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "a"
            p2 = Path(tmp) / "b"
            pout = Path(tmp) / "u"
            p1.write_bytes(b"NOTMACHO12345678")
            p2.write_bytes(b"NOTMACHO12345678")
            with self.assertRaises(ValueError):
                mac_mod.build_universal(p1, p2, pout)

        # 3. build_web never leaks db/user-data into web_dist/db and injects static runtime meta
        spec_b = importlib.util.spec_from_file_location("build_web", APP_ROOT / "scripts" / "build_web.py")
        bw_mod = importlib.util.module_from_spec(spec_b)
        spec_b.loader.exec_module(bw_mod)
        self.assertEqual(bw_mod.main(), 0)
        self.assertFalse((APP_ROOT / "web_dist" / "db" / "user-data").exists())
        self.assertTrue((APP_ROOT / "web_dist" / "static" / "styles.css").is_file())
        self.assertTrue((APP_ROOT / "web_dist" / "static" / "app.js").is_file())
        og_dist = APP_ROOT / "web_dist" / "og-preview.jpg"
        self.assertTrue(og_dist.is_file(), "web_dist/og-preview.jpg missing")
        og_bytes = og_dist.read_bytes()
        self.assertLess(len(og_bytes), 250 * 1024, "og-preview.jpg must be < 250 KB")
        self.assertTrue(og_bytes.startswith(b"\xff\xd8"), "og-preview.jpg must be valid JPEG")
        self.assertIn(b"\xff\xc0", og_bytes, "og-preview.jpg must be baseline JPEG (SOF0)")
        self.assertNotIn(b"\xff\xc2", og_bytes, "og-preview.jpg must not be progressive JPEG (SOF2)")
        built_html = (APP_ROOT / "web_dist" / "index.html").read_text(encoding="utf-8")
        self.assertIn('name="lexiseal-runtime" content="static"', built_html)
        self.assertIn('name="lexiseal-version" content="v', built_html)
        self.assertIn('property="og:image" content="https://lexiseal.vercel.app/og-preview.jpg"', built_html)
        self.assertIn('name="twitter:card" content="summary_large_image"', built_html)

    def test_golden_vectors_l1_l3_and_security_headers(self) -> None:
        # Shared golden vectors
        gv = json.loads((APP_ROOT / "tests" / "golden_vectors.json").read_text(encoding="utf-8"))
        for c in gv["fold_cases"]:
            self.assertEqual(app.fold_text(c["input"]), c["expected_fold"])
            self.assertEqual(app.clean_fold(app.fold_text(c["input"])), c["expected_clean"])
        for c in gv["tag_cases"]:
            self.assertEqual(app.normalize_tags(c["input"]), c["expected"])
        for c in gv["csv_roundtrip_cases"]:
            self.assertEqual(app.DictStore._csv_unescape_cell(c["escaped"]), c["raw"])

        # Golden import_restore_cases (overrides staged before pack import loop)
        for rc in gv["import_restore_cases"]:
            with tempfile.TemporaryDirectory() as tmp:
                db_dir = Path(tmp) / "db"
                user_dir = Path(tmp) / "user-data"
                (db_dir / "packs").mkdir(parents=True)
                re_entry = rc["repo_entry"]
                (db_dir / "manifest.json").write_text(
                    json.dumps({"schema_version": "2.0", "packs": [{"id": re_entry["pack_id"], "name": re_entry["pack_id"], "file": f"packs/{re_entry['pack_id']}.json"}]}),
                    encoding="utf-8",
                )
                (db_dir / "packs" / f"{re_entry['pack_id']}.json").write_text(
                    json.dumps({"pack_id": re_entry["pack_id"], "name": re_entry["pack_id"], "entries": [{"id": re_entry["id"], "vi": re_entry["vi"], "en": re_entry["en"], "status": "definitive"}]}),
                    encoding="utf-8",
                )
                rstore = app.DictStore(db_dir, user_dir=user_dir)
                rsum = rstore.import_data("json", json.dumps(rc["backup_bundle"]), mode="merge")
                self.assertEqual(rsum["added"], rc["expected_added"], rc["name"])
                self.assertEqual(rsum["skipped"], rc["expected_skipped"], rc["name"])
                if rc.get("followup_merge") and rc.get("expected_after_merge"):
                    rstore.import_data("json", json.dumps(rc["followup_merge"]), mode="merge")
                    exp = rc["expected_after_merge"]
                    got = rstore._entries_by_id[exp["id"]][2]
                    self.assertEqual(got["vi"], exp["vi"], rc["name"])
                    self.assertEqual(got["en"], exp["en"], rc["name"])
                    self.assertEqual(got["notes"], exp["notes"], rc["name"])
                    self.assertEqual(got["doc_year"], exp["doc_year"], rc["name"])

        # L1 merge updates + L3 CSV round-trip
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "db"
            user_dir = Path(tmp) / "user-data"
            seed_temp_db(db_dir)
            store = app.DictStore(db_dir, user_dir=user_dir)
            store.create_entry({"id": "py-m1", "pack_id": "user_custom", "vi": "- Mục gốc", "en": "=SUM(1)", "notes": "Old note"})
            # L1 update non-empty fields on ID match
            store.import_data(
                "json",
                json.dumps({"pack_id": "user_custom", "entries": [{"id": "py-m1", "vi": "- Mục mới", "en": "=SUM(2)", "notes": "New note", "doc_year": "2026"}]}),
                mode="merge",
            )
            e = store._entries_by_id["py-m1"][2]
            self.assertEqual(e["vi"], "- Mục mới")
            self.assertEqual(e["en"], "=SUM(2)")
            self.assertEqual(e["notes"], "New note")
            self.assertEqual(e["doc_year"], "2026")
            # L3 CSV Export -> Import lossless round-trip
            csv_bytes = store.export_csv("user_custom")
            self.assertIn("'- Mục mới", csv_bytes.decode("utf-8-sig"))
            store.import_data("csv", csv_bytes, mode="replace", target_pack_id="user_custom")
            e2 = store._entries_by_id["py-m1"][2]
            self.assertEqual(e2["vi"], "- Mục mới")
            self.assertEqual(e2["en"], "=SUM(2)")

        # S1 security headers & /static/ assets on Python HTTP server
        import http.client

        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "db"
            seed_temp_db(db_dir)
            srv = app.create_server("127.0.0.1", 0, db_dir)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                for path_url in ("/", "/static/styles.css", "/static/app.js", "/og-preview.jpg"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", path_url)
                    resp = conn.getresponse()
                    body = resp.read()
                    self.assertEqual(resp.status, 200, path_url)
                    if path_url == "/og-preview.jpg":
                        self.assertEqual(resp.getheader("Content-Type"), "image/jpeg")
                        self.assertEqual(resp.getheader("Cache-Control"), "public, max-age=86400")
                        self.assertTrue(body.startswith(b"\xff\xd8"))
                    self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                    csp = resp.getheader("Content-Security-Policy") or ""
                    self.assertIn("script-src 'self'", csp)
                    self.assertNotIn("unsafe-inline", csp)
                    conn.close()
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
