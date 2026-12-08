#!/usr/bin/env python3
"""Validate lexiseal modular JSON database packs and manifest."""

import json
import re
import sys
import unicodedata
from pathlib import Path

VALID_STATUS = {"definitive", "verified_sample", "session_verified", "corpus"}
VALID_DIR = {"vi->en", "en->vi", "bidirectional"}
PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def validate_db(db_dir: Path) -> int:
    manifest_path = db_dir / "manifest.json"
    if not manifest_path.is_file():
        print(f"FAIL: missing {manifest_path}")
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0" or not isinstance(manifest.get("packs"), list):
        print("FAIL: invalid manifest.json schema")
        return 1

    seen_ids = set()
    total_entries = 0
    errors = []

    for pmeta in manifest["packs"]:
        pid = pmeta.get("id", "")
        if not PACK_ID_RE.match(pid):
            errors.append(f"Invalid pack id: {pid!r}")
            continue
        pfile = (db_dir / pmeta.get("file", "")).resolve()
        if not pfile.is_relative_to((db_dir / "packs").resolve()) or not pfile.is_file():
            errors.append(f"Invalid/missing pack file for {pid}: {pmeta.get('file')}")
            continue

        pack = json.loads(pfile.read_text(encoding="utf-8"))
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

            for field in ("vi", "en"):
                val = e.get(field, "")
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"Entry {eid}: empty {field}")
                elif unicodedata.normalize("NFC", val) != val:
                    errors.append(f"Entry {eid}: {field} is not NFC normalized")

            if not isinstance(e.get("doc_types"), list) or not e["doc_types"]:
                errors.append(f"Entry {eid}: doc_types must be non-empty list")
            if e.get("status") not in VALID_STATUS:
                errors.append(f"Entry {eid}: invalid status {e.get('status')!r}")
            if e.get("direction_origin") not in VALID_DIR:
                errors.append(f"Entry {eid}: invalid direction_origin {e.get('direction_origin')!r}")
            for opt_field in ("doc_year", "form_code"):
                if opt_field in e and e[opt_field] is not None:
                    oval = e[opt_field]
                    if not isinstance(oval, str):
                        errors.append(f"Entry {eid}: {opt_field} must be a string")
                    elif unicodedata.normalize("NFC", oval) != oval:
                        errors.append(f"Entry {eid}: {opt_field} is not NFC normalized")
            total_entries += 1

    if errors:
        print("VALIDATION FAILED:")
        for err in errors[:20]:
            print(" -", err)
        return 1

    print(f"VALIDATION PASSED: {len(manifest['packs'])} packs, {total_entries} unique entries, 0 errors.")
    return 0


if __name__ == "__main__":
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "db"
    sys.exit(validate_db(db_path))
