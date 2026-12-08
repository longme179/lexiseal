#!/usr/bin/env python3
"""Validate lexiseal modular JSON database packs and manifest (schema v2.0)."""

import json
import re
import sys
import unicodedata
from pathlib import Path

VALID_STATUS = {"definitive", "verified_sample", "session_verified", "corpus"}
VALID_DIR = {"vi->en", "en->vi", "bidirectional"}
PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
BRAND_PII_RE = re.compile(
    r"viet.?uc|việt.?úc|kim anh|minh khôi|minh khoi|bích thủy|bich thuy|"
    r"hoàng vũ|hoang vu|trí dũng|tri dung|7933196246|024552911|023914361",
    re.IGNORECASE,
)


def check_nfc(val: object, label: str, errors: list[str], allow_empty: bool = False) -> None:
    if not isinstance(val, str):
        errors.append(f"{label}: must be a string")
        return
    if not allow_empty and not val.strip():
        errors.append(f"{label}: must be non-empty")
        return
    if unicodedata.normalize("NFC", val) != val:
        errors.append(f"{label}: not UTF-8 NFC normalized")


def validate_db(db_dir: Path) -> int:
    manifest_path = db_dir / "manifest.json"
    if not manifest_path.is_file():
        print(f"FAIL: missing {manifest_path}")
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "2.0" or not isinstance(manifest.get("packs"), list):
        print("FAIL: invalid manifest.json schema (expected schema_version == '2.0')")
        return 1

    seen_ids: set[str] = set()
    seen_pairs: dict[tuple[str, str], str] = {}
    total_entries = 0
    errors: list[str] = []

    for pmeta in manifest["packs"]:
        pid = pmeta.get("id", "")
        if not PACK_ID_RE.match(pid):
            errors.append(f"Invalid pack id: {pid!r}")
            continue
        pfile = (db_dir / pmeta.get("file", "")).resolve()
        if not pfile.is_relative_to((db_dir / "packs").resolve()) or not pfile.is_file():
            errors.append(f"Invalid/missing pack file for {pid}: {pmeta.get('file')}")
            continue

        raw_text = pfile.read_text(encoding="utf-8")
        if BRAND_PII_RE.search(raw_text):
            errors.append(f"Pack {pid}: contains prohibited brand or client PII string")

        pack = json.loads(raw_text)
        if pack.get("pack_id") != pid:
            errors.append(f"Pack {pid}: pack_id mismatch ({pack.get('pack_id')})")
        entries = pack.get("entries", [])
        if not isinstance(entries, list) or not entries:
            errors.append(f"Pack {pid}: empty or invalid entries")
            continue

        for i, e in enumerate(entries):
            eid = e.get("id", "")
            if not eid or eid in seen_ids:
                errors.append(f"Pack {pid}[{i}]: duplicate or empty id {eid!r}")
            seen_ids.add(eid)

            check_nfc(e.get("vi"), f"Entry {eid}.vi", errors)
            check_nfc(e.get("en"), f"Entry {eid}.en", errors)
            if isinstance(e.get("vi"), str) and isinstance(e.get("en"), str):
                pair = (unicodedata.normalize("NFC", e["vi"].strip()), unicodedata.normalize("NFC", e["en"].strip()))
                if pair in seen_pairs:
                    errors.append(f"Entry {eid}: duplicate (vi, en) pair already in {seen_pairs[pair]}")
                else:
                    seen_pairs[pair] = f"{pid}:{eid}"

            if not isinstance(e.get("doc_types"), list) or not e["doc_types"]:
                errors.append(f"Entry {eid}: doc_types must be non-empty list")
            if e.get("status") not in VALID_STATUS:
                errors.append(f"Entry {eid}: invalid status {e.get('status')!r}")
            if e.get("direction_origin") not in VALID_DIR:
                errors.append(f"Entry {eid}: invalid direction_origin {e.get('direction_origin')!r}")

            check_nfc(e.get("doc_year"), f"Entry {eid}.doc_year", errors)
            check_nfc(e.get("form_code"), f"Entry {eid}.form_code", errors)
            check_nfc(e.get("form_variant", ""), f"Entry {eid}.form_variant", errors, allow_empty=True)
            check_nfc(e.get("notes", ""), f"Entry {eid}.notes", errors, allow_empty=True)
            check_nfc(e.get("source", ""), f"Entry {eid}.source", errors, allow_empty=True)

            tags = e.get("tags")
            if not isinstance(tags, list) or not tags:
                errors.append(f"Entry {eid}: tags must be a non-empty list")
            else:
                for t in tags:
                    if not isinstance(t, str) or not TAG_RE.match(t):
                        errors.append(f"Entry {eid}: invalid tag {t!r}")

            occs = e.get("occurrences")
            if not isinstance(occs, list) or not occs:
                errors.append(f"Entry {eid}: occurrences must be a non-empty list")
            else:
                for j, occ in enumerate(occs):
                    if not isinstance(occ, dict):
                        errors.append(f"Entry {eid}.occurrences[{j}]: must be an object")
                        continue
                    if not isinstance(occ.get("doc_types"), list) or not occ["doc_types"]:
                        errors.append(f"Entry {eid}.occurrences[{j}]: doc_types must be non-empty list")
                    if occ.get("status") not in VALID_STATUS:
                        errors.append(f"Entry {eid}.occurrences[{j}]: invalid status {occ.get('status')!r}")
                    for k in ("form_variant", "form_code", "doc_year", "source", "notes"):
                        check_nfc(occ.get(k, ""), f"Entry {eid}.occurrences[{j}].{k}", errors, allow_empty=True)

            total_entries += 1

    if errors:
        print("VALIDATION FAILED:")
        for err in errors[:25]:
            print(" -", err)
        return 1

    print(f"VALIDATION PASSED: {len(manifest['packs'])} packs, {total_entries} unique entries (schema v2.0), 0 errors.")
    return 0


if __name__ == "__main__":
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "db"
    sys.exit(validate_db(db_path))
