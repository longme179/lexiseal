#!/usr/bin/env python3
"""Reusable, zero-dependency termbase ingestion, linting, and conflict-resolution CLI for LexiSeal (schema v2.0).

Usage:
  # 1. Lint & dry-run a candidate JSON batch (raw array or template wrapper):
  python3 scripts/ingest_batch.py --input candidates.json --dry-run --strict-lint --report-dir /tmp/report

  # 2. Ingest into db/ with conflict-hold policy and automatic validate_db check:
  python3 scripts/ingest_batch.py --input candidates.json --strict-lint --report-dir /tmp/report

  # 3. Apply human-approved conflict resolutions:
  python3 scripts/ingest_batch.py --apply-resolutions resolutions.json --conflicts-file /tmp/report/conflicts_pending.json
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_db import BRAND_PII_RE, PACK_ID_RE, RESERVED_PACK_IDS, TAG_RE, VALID_DIR, VALID_STATUS, validate_db

STATUS_RANK = {
    "definitive": 4,
    "verified_sample": 3,
    "session_verified": 2,
    "corpus": 1,
}

# Fallback routing for doc_types not yet present in manifest.json
FALLBACK_DOC_TYPE_TO_PACK = {
    "CORP_CERT": "corporate_and_passports",
    "REG_DIRECTORS": "corporate_and_passports",
    "REG_MEMBERS": "corporate_and_passports",
    "PASSPORT": "corporate_and_passports",
    "BANK_CONFIRM": "corporate_and_passports",
    "BANKRUPTCY": "corporate_and_passports",
    "CAN_CUOC": "corporate_and_passports",
    "BCTC": "financial_statements_and_tax",
    "THUE_TNDN": "financial_statements_and_tax",
    "THUE_MON_BAI": "financial_statements_and_tax",
    "HOC_BA_THCS": "cards_and_certificates",
    "GCN": "cards_and_certificates",
    "THE_HS": "cards_and_certificates",
    "BHYT": "cards_and_certificates",
    "DKKH": "marriage_certificates",
    "GCKH": "marriage_certificates",
    "TLKH": "marriage_certificates",
    "TP/HT6": "marriage_certificates",
    "XNTTHN": "marriage_certificates",
    "BC": "birth_certificates",
    "BS": "birth_certificates",
    "TLKS": "birth_certificates",
    "TLKS_1970": "birth_certificates",
    "TLKT": "birth_certificates",
    "GKSDĐ": "birth_certificates",
    "GKS_1964": "birth_certificates",
    "GKS_BACK": "birth_certificates",
    "TP/HT 3": "birth_certificates",
    "BTP/HT-2006-KS.1": "birth_certificates",
    "THV_HT": "birth_certificates",
    "QDCC": "civil_status_corrections",
    "TLCC": "civil_status_corrections",
    "GCT": "civil_status_corrections",
    "LLTP2": "police_checks",
    "BAN_AN_HSST": "police_checks",
    "GBCO": "education_military_finance_land",
    "BANG": "education_military_finance_land",
    "BANG_PHAT_HOC": "education_military_finance_land",
    "QDXN": "education_military_finance_land",
    "BTT": "education_military_finance_land",
    "HKD": "education_military_finance_land",
    "QSDĐ": "education_military_finance_land",
    "QSDD": "education_military_finance_land",
    "SOA_FSA": "education_military_finance_land",
    "SO_HO_KHAU": "education_military_finance_land",
    "SO_TIET_KIEM": "education_military_finance_land",
    "TON_GIAO": "education_military_finance_land",
    "US_MARRIAGE_MD": "us_legal_and_medical",
    "US_MARRIAGE_UT": "us_legal_and_medical",
    "US_COURT_TX": "us_legal_and_medical",
    "HEALTH_FACILITY": "us_legal_and_medical",
}

ANY_BRACE_SLOT_RE = re.compile(r"\{([^{}]+)\}")
VALID_SLOT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
VN_PHONE_RE = re.compile(r"(?<!\d)(?:\+84|0)(?:[35789]\d{8}|2\d{8,9})(?!\d)")
ID_NUMBER_RE = re.compile(r"(?<!\d)(?:\d{12}|\d{9}|\d{10}-\d{3})(?!\d)")
SPECIFIC_DATE_RE = re.compile(r"\b(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}\b")


def nfc(val: Any) -> str:
    if val is None:
        return ""
    return unicodedata.normalize("NFC", str(val).strip())


def norm_dir(val: Any) -> str:
    d = nfc(val)
    if d in ("vi_to_en", "vi-en"):
        return "vi->en"
    if d in ("en_to_vi", "en-vi"):
        return "en->vi"
    return d


def slugify(text: str) -> str:
    s = nfc(text).replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s.lower()).strip("-")
    return s[:48] or "item"


def max_year(text: str) -> int:
    yrs = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", text or "")]
    return max(yrs) if yrs else 0


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_ingest_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_candidates(input_paths: list[Path], default_priority: str = "standard") -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for fp in input_paths:
        raw = json.loads(fp.read_text(encoding="utf-8-sig"))
        batch_priority = default_priority
        if isinstance(raw, dict):
            meta = raw.get("batch_meta") or {}
            if isinstance(meta, dict) and meta.get("default_priority") in ("standard", "overwrite"):
                batch_priority = meta["default_priority"]
            items = raw.get("candidates")
            if not isinstance(items, list):
                raise ValueError(f"{fp}: expected object with 'candidates' list or a top-level JSON array")
        elif isinstance(raw, list):
            items = raw
        else:
            raise ValueError(f"{fp}: expected JSON array or object with 'candidates'")

        for item in items:
            if not isinstance(item, dict):
                raise ValueError(f"{fp}: each candidate must be a JSON object")
            c = dict(item)
            c.setdefault("priority", batch_priority)
            candidates.append(c)
    return candidates


def _check_pii_string(text: str, label: str, errors: list[str]) -> None:
    if not text:
        return
    if BRAND_PII_RE.search(text):
        errors.append(f"{label}: contains prohibited brand or client PII pattern")
    if EMAIL_RE.search(text):
        errors.append(f"{label}: appears to contain an email address (anonymize PII)")
    if VN_PHONE_RE.search(text):
        errors.append(f"{label}: appears to contain a phone number (anonymize PII)")
    if ID_NUMBER_RE.search(text):
        errors.append(f"{label}: appears to contain a 9/12-digit ID or tax number (anonymize PII)")


def lint_candidates(candidates: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Validate candidate entries before touching db/. Returns (errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []

    if not candidates:
        errors.append("Candidate list is empty.")
        return errors, warnings

    seen_vi_dt: dict[tuple[str, str], tuple[str, int]] = {}
    has_header = False
    has_signature = False
    has_clause = False
    has_placeholder = False

    for idx, cand in enumerate(candidates):
        loc = f"candidate[{idx}]"
        vi_raw = cand.get("vi")
        en_raw = cand.get("en")
        if not isinstance(vi_raw, str) or not vi_raw.strip():
            errors.append(f"{loc}.vi: must be a non-empty string")
            vi = ""
        else:
            vi = nfc(vi_raw)
        if not isinstance(en_raw, str) or not en_raw.strip():
            errors.append(f"{loc}.en: must be a non-empty string")
            en = ""
        else:
            en = nfc(en_raw)

        dts = cand.get("doc_types")
        if not isinstance(dts, list) or not dts or not all(isinstance(d, str) and d.strip() for d in dts):
            errors.append(f"{loc}.doc_types: must be a non-empty list of strings")
            norm_dts: list[str] = []
        else:
            norm_dts = sorted({nfc(d) for d in dts})

        doc_year = nfc(cand.get("doc_year"))
        form_code = nfc(cand.get("form_code"))
        if not doc_year:
            errors.append(f"{loc}.doc_year: required non-empty string (e.g. '2026' or 'General')")
        if not form_code:
            errors.append(f"{loc}.form_code: required non-empty string (e.g. 'Mẫu ...' or 'Standard')")

        direction = norm_dir(cand.get("direction_origin", "vi->en"))
        if direction not in VALID_DIR:
            errors.append(f"{loc}.direction_origin: invalid {cand.get('direction_origin')!r} (use {sorted(VALID_DIR)})")

        status = nfc(cand.get("status", "verified_sample"))
        if status not in VALID_STATUS:
            errors.append(f"{loc}.status: invalid {status!r} (use {sorted(VALID_STATUS)})")

        tags = cand.get("tags")
        if not isinstance(tags, list) or not tags:
            errors.append(f"{loc}.tags: must be a non-empty list of lowercase slug tags")
            norm_tags: list[str] = []
        else:
            norm_tags = []
            for t in tags:
                if not isinstance(t, str) or not TAG_RE.match(t):
                    errors.append(f"{loc}.tags: invalid tag {t!r} (must match ^[a-z0-9][a-z0-9-]{{0,31}}$)")
                else:
                    norm_tags.append(t)

        tpack = nfc(cand.get("target_pack"))
        if tpack and (not PACK_ID_RE.match(tpack) or tpack.lower() in RESERVED_PACK_IDS):
            errors.append(f"{loc}.target_pack: invalid pack_id {tpack!r}")

        prio = nfc(cand.get("priority", "standard"))
        if prio not in ("standard", "overwrite"):
            errors.append(f"{loc}.priority: must be 'standard' or 'overwrite', got {prio!r}")

        # Placeholder symmetry & naming checks
        vi_raw_slots = ANY_BRACE_SLOT_RE.findall(vi)
        en_raw_slots = ANY_BRACE_SLOT_RE.findall(en)
        for s in vi_raw_slots:
            if not VALID_SLOT_NAME_RE.match(s):
                errors.append(f"{loc}.vi: invalid placeholder '{{{s}}}' (use lowercase English snake_case e.g. {{date}})")
        for s in en_raw_slots:
            if not VALID_SLOT_NAME_RE.match(s):
                errors.append(f"{loc}.en: invalid placeholder '{{{s}}}' (use lowercase English snake_case e.g. {{date}})")
        if set(vi_raw_slots) != set(en_raw_slots):
            errors.append(
                f"{loc}: mismatched {{placeholder}} slots between vi ({sorted(set(vi_raw_slots))}) and en ({sorted(set(en_raw_slots))})"
            )

        # Unbalanced single braces check (after stripping valid {slot})
        vi_no_slots = ANY_BRACE_SLOT_RE.sub("", vi)
        en_no_slots = ANY_BRACE_SLOT_RE.sub("", en)
        if "{" in vi_no_slots or "}" in vi_no_slots or "{" in en_no_slots or "}" in en_no_slots:
            errors.append(f"{loc}: unbalanced '{{' or '}}' brace in vi/en")

        # Advisory ellipsis symmetry check
        vi_dots = "..." in vi
        en_dots = "..." in en
        if vi_dots != en_dots and not vi_raw_slots:
            warnings.append(f"{loc}: ellipsis '...' appears on only one side (vi={vi!r}, en={en!r})")

        # PII checks across all text fields
        for field_name in ("vi", "en", "notes", "source", "form_variant"):
            _check_pii_string(nfc(cand.get(field_name)), f"{loc}.{field_name}", errors)

        # Advisory check for un-anonymized specific calendar date inside text
        if SPECIFIC_DATE_RE.search(vi) or SPECIFIC_DATE_RE.search(en):
            warnings.append(f"{loc}: contains specific date dd/mm/yyyy — confirm it is a legal enactment date, not client PII")

        # Intra-batch self-conflict check
        if vi and en:
            vi_key = vi.lower()
            for dt in norm_dts:
                k = (vi_key, dt)
                if k in seen_vi_dt:
                    prev_en, prev_idx = seen_vi_dt[k]
                    if prev_en != en:
                        errors.append(
                            f"{loc}: conflicts with candidate[{prev_idx}] on ({vi!r}, {dt}): {en!r} vs {prev_en!r}"
                        )
                else:
                    seen_vi_dt[k] = (en, idx)

        # Track 6-layer coverage
        tag_set = set(norm_tags)
        if tag_set & {"header", "copy-status", "form-code"}:
            has_header = True
        if tag_set & {"signature", "seal", "notarization", "apostille", "chuc-danh"}:
            has_signature = True
        if "clause" in tag_set or "legal-basis" in tag_set or len(vi) >= 60 or len(en) >= 60:
            has_clause = True
        if "placeholder" in tag_set or vi_dots or bool(vi_raw_slots):
            has_placeholder = True

    if len(candidates) >= 15:
        missing_layers = []
        if not has_header:
            missing_layers.append("Layer 1 (header/copy-status)")
        if not has_clause:
            missing_layers.append("Layer 4 (clauses/sentences)")
        if not has_signature:
            missing_layers.append("Layer 5 (signature/seal/notarization)")
        if not has_placeholder:
            missing_layers.append("Layer 6 (placeholders/templates)")
        if missing_layers:
            warnings.append(
                "Granularity coverage advisory: batch has >=15 entries but 0 entries detected for "
                + ", ".join(missing_layers)
                + ". Double-check documents for missed headers, clauses, stamps, or parameterized templates."
            )

    return errors, warnings


def build_doc_type_router(manifest: dict[str, Any]) -> dict[str, str]:
    router = dict(FALLBACK_DOC_TYPE_TO_PACK)
    for p in manifest.get("packs", []):
        pid = p.get("id", "")
        if pid == "shared_core" or not pid:
            continue
        for dt in p.get("doc_types", []):
            router[nfc(dt)] = pid
    return router


def route_pack(dts: list[str], router: dict[str, str], valid_packs: set[str], explicit_pack: str = "") -> str:
    if explicit_pack:
        if explicit_pack not in valid_packs:
            raise ValueError(
                f"target_pack {explicit_pack!r} is not registered in db/manifest.json (valid: {sorted(valid_packs)})"
            )
        return explicit_pack
    packs = {router.get(dt, "education_military_finance_land") for dt in dts}
    packs = {p if p in valid_packs else "shared_core" for p in packs}
    if len(packs) == 1:
        return next(iter(packs))
    return "shared_core"


def rebuild_aggregates(entry: dict[str, Any]) -> dict[str, Any]:
    occs = entry.get("occurrences", [])
    all_dts: set[str] = set()
    years: set[str] = set()
    codes: list[str] = []
    variants: list[str] = []
    notes_list: list[str] = []
    sources: list[str] = []
    best_status = "corpus"
    best_rank = 0

    for occ in occs:
        for dt in occ.get("doc_types", []):
            if nfc(dt):
                all_dts.add(nfc(dt))
        dy = nfc(occ.get("doc_year", ""))
        if dy:
            for part in dy.split(","):
                p = part.strip()
                if p:
                    years.add(p)
        fc = nfc(occ.get("form_code", ""))
        if fc and fc not in codes:
            codes.append(fc)
        fv = nfc(occ.get("form_variant", ""))
        if fv and fv not in variants:
            variants.append(fv)
        nt = nfc(occ.get("notes", ""))
        if nt and nt not in notes_list:
            notes_list.append(nt)
        src = nfc(occ.get("source", ""))
        if src and src not in sources:
            sources.append(src)
        st = nfc(occ.get("status", "corpus"))
        if STATUS_RANK.get(st, 0) > best_rank:
            best_rank = STATUS_RANK[st]
            best_status = st

    if all_dts:
        entry["doc_types"] = sorted(all_dts)
    if years:
        entry["doc_year"] = ", ".join(sorted(years))
    if codes:
        entry["form_code"] = " | ".join(codes)
    if variants:
        entry["form_variant"] = variants[0] if len(variants) == 1 else f"Dùng chung {len(occs)} biểu mẫu"
    entry["status"] = best_status
    entry["notes"] = " | ".join(notes_list)
    entry["source"] = "; ".join(sources)
    return entry


def merge_occ_into_entry(entry: dict[str, Any], cand: dict[str, Any]) -> None:
    new_occ = {
        "doc_types": sorted({nfc(d) for d in cand["doc_types"] if nfc(d)}),
        "form_variant": nfc(cand.get("form_variant", "")),
        "form_code": nfc(cand.get("form_code", "")),
        "doc_year": nfc(cand.get("doc_year", "")),
        "status": nfc(cand.get("status", "verified_sample")),
        "source": nfc(cand.get("source", "")),
        "notes": nfc(cand.get("notes", "")),
    }
    sig = (
        tuple(new_occ["doc_types"]),
        new_occ["form_variant"],
        new_occ["form_code"],
        new_occ["doc_year"],
        new_occ["status"],
        new_occ["source"],
        new_occ["notes"],
    )
    existing_sigs = {
        (
            tuple(o.get("doc_types", [])),
            nfc(o.get("form_variant", "")),
            nfc(o.get("form_code", "")),
            nfc(o.get("doc_year", "")),
            nfc(o.get("status", "")),
            nfc(o.get("source", "")),
            nfc(o.get("notes", "")),
        )
        for o in entry.get("occurrences", [])
    }
    if sig not in existing_sigs:
        entry.setdefault("occurrences", []).append(new_occ)
    entry["tags"] = sorted(set(entry.get("tags", [])) | set(cand["tags"]))
    c_dir = norm_dir(cand.get("direction_origin", "vi->en"))
    if c_dir and c_dir != entry.get("direction_origin"):
        entry["direction_origin"] = "bidirectional"
    rebuild_aggregates(entry)


def _next_unique_id(prefix: str, vi: str, en: str, used_ids: set[str]) -> str:
    base = f"{prefix}-{slugify(vi)}-{slugify(en)[:20]}"[:110].strip("-")
    eid = base
    k = 2
    while eid in used_ids:
        eid = f"{base}-{k}"
        k += 1
    used_ids.add(eid)
    return eid


def _normalize_candidate(item: dict[str, Any], default_priority: str) -> dict[str, Any]:
    return {
        "vi": nfc(item["vi"]),
        "en": nfc(item["en"]),
        "doc_types": sorted({nfc(d) for d in item["doc_types"] if nfc(d)}),
        "doc_year": nfc(item.get("doc_year", "")),
        "form_code": nfc(item.get("form_code", "")),
        "form_variant": nfc(item.get("form_variant", "")),
        "direction_origin": norm_dir(item.get("direction_origin", "vi->en")),
        "status": nfc(item.get("status", "verified_sample")),
        "tags": sorted({nfc(t) for t in item.get("tags", []) if nfc(t)}),
        "notes": nfc(item.get("notes", "")),
        "source": nfc(item.get("source", "")),
        "priority": nfc(item.get("priority", default_priority)) or default_priority,
        "updated_revision": bool(item.get("updated_revision", False)),
        "target_pack": nfc(item.get("target_pack", "")),
    }


def _persist_db_atomic(
    db_dir: Path,
    manifest: dict[str, Any],
    records: list[tuple[str, dict[str, Any]]],
    router: dict[str, str],
) -> tuple[int, int]:
    """Persist deduplicated records into db/ atomically and verify with validate_db; roll back on error."""
    pack_order = [p["id"] for p in manifest["packs"]]
    pack_meta = {p["id"]: copy.deepcopy(p) for p in manifest["packs"]}
    valid_packs = set(pack_order)

    # Post-pass: guarantee 0 duplicate (NFC(vi), NFC(en)) pairs globally
    dedup_map: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for pid, e in records:
        key = (nfc(e["vi"]), nfc(e["en"]))
        if key not in dedup_map:
            dedup_map[key] = (pid, e)
        else:
            existing_pid, existing_e = dedup_map[key]
            for occ in e.get("occurrences", []):
                merge_occ_into_entry(
                    existing_e,
                    {
                        "doc_types": occ["doc_types"],
                        "form_variant": occ.get("form_variant", ""),
                        "form_code": occ.get("form_code", ""),
                        "doc_year": occ.get("doc_year", ""),
                        "status": occ.get("status", "verified_sample"),
                        "source": occ.get("source", ""),
                        "notes": occ.get("notes", ""),
                        "tags": e.get("tags", []),
                        "direction_origin": e.get("direction_origin", "vi->en"),
                    },
                )
            if existing_pid != pid:
                existing_e["tags"] = sorted(set(existing_e.get("tags", [])) | {"common"})
                dedup_map[key] = ("shared_core", existing_e)

    packs_out: dict[str, list[dict[str, Any]]] = {pid: [] for pid in pack_order}
    for pid, e in dedup_map.values():
        target = pid if pid in valid_packs else route_pack(e["doc_types"], router, valid_packs)
        packs_out.setdefault(target, []).append(e)

    # Snapshot existing files for atomic rollback if validate_db fails
    manifest_path = db_dir / "manifest.json"
    snapshots: dict[Path, str] = {manifest_path: manifest_path.read_text(encoding="utf-8")}
    for p in manifest["packs"]:
        pf = db_dir / p["file"]
        if pf.is_file():
            snapshots[pf] = pf.read_text(encoding="utf-8")

    try:
        manifest_packs = []
        total_entries = 0
        for pid in pack_order:
            entries = sorted(packs_out.get(pid, []), key=lambda x: x["id"])
            if not entries:
                continue
            meta = pack_meta[pid]
            pack_path = db_dir / meta["file"]
            atomic_write_text(
                pack_path,
                json.dumps(
                    {"pack_id": pid, "name": nfc(meta["name"]), "entries": entries},
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
            )
            meta["doc_types"] = sorted({dt for e in entries for dt in e["doc_types"]})
            manifest_packs.append(meta)
            total_entries += len(entries)

        atomic_write_text(
            manifest_path,
            json.dumps({"schema_version": "2.0", "packs": manifest_packs}, ensure_ascii=False, indent=2) + "\n",
        )

        if validate_db(db_dir) != 0:
            raise RuntimeError("Post-ingestion validate_db(db_dir) failed; rolled back db/.")
        return len(manifest_packs), total_entries
    except Exception:
        for fp, raw in snapshots.items():
            atomic_write_text(fp, raw)
        raise


def _write_reports(
    report_dir: Path,
    summary: dict[str, Any],
    overwrites: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    warnings: list[str],
) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        report_dir / "overwrites_applied.json",
        json.dumps(overwrites, ensure_ascii=False, indent=2) + "\n",
    )
    atomic_write_text(
        report_dir / "conflicts_pending.json",
        json.dumps(conflicts, ensure_ascii=False, indent=2) + "\n",
    )

    lines = [
        "# LexiSeal Batch Ingestion Report",
        "",
        f"- **Mode**: `{'DRY-RUN' if summary['dry_run'] else 'APPLIED'}`",
        f"- **Candidates processed**: {summary['candidates']}",
        f"- **Exact `(vi, en)` merged**: {summary['exact_merged']}",
        f"- **Inserted new entries**: {summary['inserted_new']}",
        f"- **Authoritative overwrites**: {summary['overwrites']}",
        f"- **Held-back conflicts (pending human review)**: {summary['held_conflicts']}",
        f"- **Resulting DB**: {summary['packs']} packs, {summary['total_entries']} unique entries",
        "",
    ]
    if warnings:
        lines.append("## Advisory Warnings")
        lines.append("")
        for w in warnings:
            lines.append(f"- {w}")
        lines.append("")

    if overwrites:
        lines.append("## Overwrites Applied")
        lines.append("")
        lines.append("| ID | VI | Old EN | New EN | Doc Types | Reason |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for o in overwrites:
            lines.append(
                f"| `{o['id']}` | {o['vi']} | {o['old_en']} | {o['new_en']} | {', '.join(o['doc_types'])} | {o['reason']} |"
            )
        lines.append("")

    if conflicts:
        lines.append("## Held-Back Conflicts (Pending Review)")
        lines.append("")
        lines.append("| Conflict ID | VI | Doc Types | Existing EN (`status`, `year`) | Candidate EN (`year`) |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for c in conflicts:
            ex = c["existing"]
            ca = c["candidate"]
            lines.append(
                f"| `{c['conflict_id']}` | {c['vi']} | {', '.join(c['doc_types'])} | "
                f"{ex['en']} (`{ex['status']}`, `{ex['doc_year']}`) | {ca['en']} (`{ca['doc_year']}`) |"
            )
        lines.append("")

    atomic_write_text(report_dir / "ingestion_report.md", "\n".join(lines))


def ingest_batch(
    db_dir: Path,
    raw_candidates: list[dict[str, Any]],
    default_priority: str = "standard",
    dry_run: bool = False,
    report_dir: Path | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    manifest = json.loads((db_dir / "manifest.json").read_text(encoding="utf-8"))
    router = build_doc_type_router(manifest)
    valid_packs = {p["id"] for p in manifest["packs"]}

    records: list[tuple[str, dict[str, Any]]] = []
    used_ids: set[str] = set()
    for p in manifest["packs"]:
        pdata = json.loads((db_dir / p["file"]).read_text(encoding="utf-8"))
        for e in pdata["entries"]:
            used_ids.add(e["id"])
            records.append((p["id"], e))

    candidates = [_normalize_candidate(c, default_priority) for c in raw_candidates]

    overwrites_log: list[dict[str, Any]] = []
    pending_conflicts: list[dict[str, Any]] = []
    conflict_seq = 1
    exact_merged = 0
    inserted_new = 0

    for cand in candidates:
        c_vi = cand["vi"]
        c_en = cand["en"]
        c_dts = set(cand["doc_types"])
        c_overwrite = cand["priority"] == "overwrite" or cand["updated_revision"]
        c_year = max_year(cand["doc_year"])

        # 1. Exact (NFC(vi), NFC(en)) match -> merge metadata & promote to shared_core if cross-pack
        exact_idx = None
        for idx, (_, e) in enumerate(records):
            if e["vi"] == c_vi and e["en"] == c_en:
                exact_idx = idx
                break

        if exact_idx is not None:
            pid, e = records[exact_idx]
            merge_occ_into_entry(e, cand)
            new_pid = route_pack(e["doc_types"], router, valid_packs, cand["target_pack"])
            if pid != "shared_core" and new_pid != pid:
                e["tags"] = sorted(set(e.get("tags", [])) | {"common"})
                records[exact_idx] = ("shared_core", e)
            exact_merged += 1
            continue

        # 2. Same normalized vi + overlapping doc_type + differing en
        vi_lower = c_vi.lower()
        overlap_indices = [
            idx for idx, (_, e) in enumerate(records)
            if e["vi"].lower() == vi_lower and (set(e["doc_types"]) & c_dts)
        ]

        if overlap_indices:
            idx = overlap_indices[0]
            pid, e = records[idx]
            e_dts = set(e["doc_types"])
            overlap_dts = sorted(e_dts & c_dts)
            remaining_dts = sorted(e_dts - c_dts)
            e_year = max_year(e.get("doc_year", ""))

            allow_overwrite = c_overwrite or (
                e.get("status") != "definitive" and c_year > 0 and c_year > e_year
            )

            if allow_overwrite:
                old_en = e["en"]
                if cand["priority"] == "overwrite":
                    cand = {**cand, "status": "definitive"}
                if not remaining_dts:
                    e["en"] = c_en
                    e["occurrences"] = [
                        o for o in e.get("occurrences", [])
                        if not (set(o.get("doc_types", [])) & c_dts)
                    ]
                    merge_occ_into_entry(e, cand)
                    overwrites_log.append({
                        "id": e["id"],
                        "pack_id": pid,
                        "vi": c_vi,
                        "doc_types": overlap_dts,
                        "old_en": old_en,
                        "new_en": c_en,
                        "reason": "priority_overwrite" if c_overwrite else f"newer_doc_year ({c_year} > {e_year})",
                        "split": False,
                        "source": cand["source"],
                    })
                else:
                    e["doc_types"] = remaining_dts
                    e["occurrences"] = [
                        {**o, "doc_types": sorted(set(o.get("doc_types", [])) - c_dts)}
                        for o in e.get("occurrences", [])
                        if set(o.get("doc_types", [])) - c_dts
                    ]
                    rebuild_aggregates(e)

                    new_id = _next_unique_id("rev", c_vi, c_en, used_ids)
                    t_pid = route_pack(sorted(c_dts), router, valid_packs, cand["target_pack"])
                    new_entry = {
                        "id": new_id,
                        "vi": c_vi,
                        "en": c_en,
                        "doc_types": sorted(c_dts),
                        "doc_year": cand["doc_year"],
                        "form_code": cand["form_code"],
                        "form_variant": cand["form_variant"],
                        "direction_origin": cand["direction_origin"],
                        "status": cand["status"],
                        "tags": sorted(set(cand["tags"]) | ({"common"} if t_pid == "shared_core" else set())),
                        "occurrences": [{
                            "doc_types": sorted(c_dts),
                            "form_variant": cand["form_variant"],
                            "form_code": cand["form_code"],
                            "doc_year": cand["doc_year"],
                            "status": cand["status"],
                            "source": cand["source"],
                            "notes": cand["notes"],
                        }],
                        "notes": cand["notes"],
                        "source": cand["source"],
                    }
                    records.append((t_pid, new_entry))
                    overwrites_log.append({
                        "id": new_id,
                        "split_from_id": e["id"],
                        "pack_id": t_pid,
                        "vi": c_vi,
                        "doc_types": overlap_dts,
                        "remaining_old_doc_types": remaining_dts,
                        "old_en": old_en,
                        "new_en": c_en,
                        "reason": "priority_overwrite" if c_overwrite else f"newer_doc_year ({c_year} > {e_year})",
                        "split": True,
                        "source": cand["source"],
                    })
                continue

            pending_conflicts.append({
                "conflict_id": f"CONF-{conflict_seq:03d}",
                "vi": c_vi,
                "doc_types": overlap_dts,
                "existing": {
                    "id": e["id"],
                    "pack_id": pid,
                    "en": e["en"],
                    "form_variant": e.get("form_variant", ""),
                    "form_code": e.get("form_code", ""),
                    "doc_year": e.get("doc_year", ""),
                    "status": e.get("status", ""),
                },
                "candidate": {
                    "vi": c_vi,
                    "en": c_en,
                    "doc_types": cand["doc_types"],
                    "form_variant": cand["form_variant"],
                    "form_code": cand["form_code"],
                    "doc_year": cand["doc_year"],
                    "direction_origin": cand["direction_origin"],
                    "status": cand["status"],
                    "tags": cand["tags"],
                    "source": cand["source"],
                    "notes": cand["notes"],
                    "target_pack": cand["target_pack"],
                },
                "reason": "Same normalized Vietnamese source and overlapping doc_type with differing English translation (held back per conflict-hold policy).",
            })
            conflict_seq += 1
            continue

        # 3. No conflict -> insert new entry
        t_pid = route_pack(cand["doc_types"], router, valid_packs, cand["target_pack"])
        pfx = slugify(cand["doc_types"][0])[:8] if cand["doc_types"] else "entry"
        eid = _next_unique_id(pfx, c_vi, c_en, used_ids)
        new_entry = {
            "id": eid,
            "vi": c_vi,
            "en": c_en,
            "doc_types": cand["doc_types"],
            "doc_year": cand["doc_year"],
            "form_code": cand["form_code"],
            "form_variant": cand["form_variant"],
            "direction_origin": cand["direction_origin"],
            "status": cand["status"],
            "tags": sorted(set(cand["tags"]) | ({"common"} if t_pid == "shared_core" else set())),
            "occurrences": [{
                "doc_types": cand["doc_types"],
                "form_variant": cand["form_variant"],
                "form_code": cand["form_code"],
                "doc_year": cand["doc_year"],
                "status": cand["status"],
                "source": cand["source"],
                "notes": cand["notes"],
            }],
            "notes": cand["notes"],
            "source": cand["source"],
        }
        records.append((t_pid, new_entry))
        inserted_new += 1

    if dry_run:
        unique_pairs = {(e["vi"], e["en"]) for _, e in records}
        num_packs = len(manifest["packs"])
        total_entries = len(unique_pairs)
    else:
        num_packs, total_entries = _persist_db_atomic(db_dir, manifest, records, router)

    summary = {
        "dry_run": dry_run,
        "candidates": len(candidates),
        "exact_merged": exact_merged,
        "inserted_new": inserted_new,
        "overwrites": len(overwrites_log),
        "held_conflicts": len(pending_conflicts),
        "packs": num_packs,
        "total_entries": total_entries,
    }
    if report_dir is not None:
        _write_reports(report_dir, summary, overwrites_log, pending_conflicts, warnings or [])
    return summary


def apply_resolutions(
    db_dir: Path,
    conflicts_file: Path,
    resolutions_file: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    conflicts = json.loads(conflicts_file.read_text(encoding="utf-8-sig"))
    res_data = json.loads(resolutions_file.read_text(encoding="utf-8-sig"))
    res_list = res_data.get("resolutions") if isinstance(res_data, dict) else res_data
    if not isinstance(conflicts, list) or not isinstance(res_list, list):
        raise ValueError("Invalid conflicts or resolutions JSON structure.")

    conflict_by_id = {c["conflict_id"]: c for c in conflicts if isinstance(c, dict) and c.get("conflict_id")}

    manifest = json.loads((db_dir / "manifest.json").read_text(encoding="utf-8"))
    router = build_doc_type_router(manifest)
    valid_packs = {p["id"] for p in manifest["packs"]}

    records: list[tuple[str, dict[str, Any]]] = []
    used_ids: set[str] = set()
    for p in manifest["packs"]:
        pdata = json.loads((db_dir / p["file"]).read_text(encoding="utf-8"))
        for e in pdata["entries"]:
            used_ids.add(e["id"])
            records.append((p["id"], e))

    kept = 0
    overwritten = 0
    added_both = 0

    for r in res_list:
        cid = nfc(r.get("conflict_id"))
        action = nfc(r.get("action"))
        if cid not in conflict_by_id:
            raise ValueError(f"Unknown conflict_id {cid!r} in resolutions file.")
        conf = conflict_by_id[cid]
        cand = _normalize_candidate(conf["candidate"], default_priority="standard")
        note = nfc(r.get("note"))
        if note:
            cand["notes"] = f"{cand['notes']} | {note}" if cand["notes"] else note
        if r.get("status"):
            st = nfc(r["status"])
            if st not in VALID_STATUS:
                raise ValueError(f"Invalid status {st!r} for {cid}")
            cand["status"] = st

        if action == "keep_existing":
            kept += 1
            continue

        if action == "overwrite_with_candidate":
            cand["priority"] = "overwrite"
            ex_id = conf["existing"]["id"]
            c_dts = set(cand["doc_types"])
            for idx, (pid, e) in enumerate(records):
                if e["id"] == ex_id:
                    remaining_dts = sorted(set(e["doc_types"]) - c_dts)
                    if not remaining_dts:
                        e["en"] = cand["en"]
                        e["occurrences"] = [
                            o for o in e.get("occurrences", [])
                            if not (set(o.get("doc_types", [])) & c_dts)
                        ]
                        merge_occ_into_entry(e, cand)
                    else:
                        e["doc_types"] = remaining_dts
                        e["occurrences"] = [
                            {**o, "doc_types": sorted(set(o.get("doc_types", [])) - c_dts)}
                            for o in e.get("occurrences", [])
                            if set(o.get("doc_types", [])) - c_dts
                        ]
                        rebuild_aggregates(e)
                        new_id = _next_unique_id("rev", cand["vi"], cand["en"], used_ids)
                        t_pid = route_pack(sorted(c_dts), router, valid_packs, cand["target_pack"])
                        records.append((t_pid, {
                            "id": new_id,
                            "vi": cand["vi"],
                            "en": cand["en"],
                            "doc_types": sorted(c_dts),
                            "doc_year": cand["doc_year"],
                            "form_code": cand["form_code"],
                            "form_variant": cand["form_variant"],
                            "direction_origin": cand["direction_origin"],
                            "status": cand["status"],
                            "tags": sorted(set(cand["tags"]) | ({"common"} if t_pid == "shared_core" else set())),
                            "occurrences": [{
                                "doc_types": sorted(c_dts),
                                "form_variant": cand["form_variant"],
                                "form_code": cand["form_code"],
                                "doc_year": cand["doc_year"],
                                "status": cand["status"],
                                "source": cand["source"],
                                "notes": cand["notes"],
                            }],
                            "notes": cand["notes"],
                            "source": cand["source"],
                        }))
                    break
            overwritten += 1
            continue

        if action == "keep_both":
            distinct_dts = r.get("distinct_doc_types")
            if isinstance(distinct_dts, list) and distinct_dts:
                cand["doc_types"] = sorted({nfc(d) for d in distinct_dts if nfc(d)})
            t_pid = route_pack(cand["doc_types"], router, valid_packs, cand["target_pack"])
            pfx = slugify(cand["doc_types"][0])[:8] if cand["doc_types"] else "entry"
            new_id = _next_unique_id(pfx, cand["vi"], cand["en"], used_ids)
            records.append((t_pid, {
                "id": new_id,
                "vi": cand["vi"],
                "en": cand["en"],
                "doc_types": cand["doc_types"],
                "doc_year": cand["doc_year"],
                "form_code": cand["form_code"],
                "form_variant": cand["form_variant"],
                "direction_origin": cand["direction_origin"],
                "status": cand["status"],
                "tags": sorted(set(cand["tags"]) | ({"common"} if t_pid == "shared_core" else set())),
                "occurrences": [{
                    "doc_types": cand["doc_types"],
                    "form_variant": cand["form_variant"],
                    "form_code": cand["form_code"],
                    "doc_year": cand["doc_year"],
                    "status": cand["status"],
                    "source": cand["source"],
                    "notes": cand["notes"],
                }],
                "notes": cand["notes"],
                "source": cand["source"],
            }))
            added_both += 1
            continue

        raise ValueError(f"Unsupported resolution action {action!r} for {cid} (use keep_existing|overwrite_with_candidate|keep_both)")

    if not dry_run:
        num_packs, total_entries = _persist_db_atomic(db_dir, manifest, records, router)
    else:
        num_packs = len(manifest["packs"])
        total_entries = len({(e["vi"], e["en"]) for _, e in records})

    return {
        "dry_run": dry_run,
        "kept_existing": kept,
        "overwritten": overwritten,
        "added_both": added_both,
        "packs": num_packs,
        "total_entries": total_entries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LexiSeal reusable termbase ingestion & lint CLI (schema v2.0)")
    parser.add_argument("--db-dir", type=Path, default=ROOT_DIR / "db", help="Path to db/ directory")
    parser.add_argument("--input", type=Path, nargs="+", help="One or more candidate JSON files")
    parser.add_argument("--priority", choices=("standard", "overwrite"), default="standard", help="Default conflict priority")
    parser.add_argument("--dry-run", action="store_true", help="Lint & simulate without modifying db/")
    parser.add_argument("--strict-lint", action="store_true", help="Abort on any candidate lint error (recommended)")
    parser.add_argument("--report-dir", type=Path, default=None, help="Directory to write conflicts/overwrites/markdown report")
    parser.add_argument("--apply-resolutions", type=Path, default=None, help="Apply human-approved resolutions JSON")
    parser.add_argument("--conflicts-file", type=Path, default=None, help="Path to conflicts_pending.json for --apply-resolutions")
    args = parser.parse_args(argv)

    if args.apply_resolutions:
        if not args.conflicts_file:
            print("ERROR: --apply-resolutions requires --conflicts-file", file=sys.stderr)
            return 2
        res = apply_resolutions(args.db_dir, args.conflicts_file, args.apply_resolutions, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if not args.input:
        parser.error("Provide --input <file.json...> or --apply-resolutions <resolutions.json>.")

    candidates = load_candidates(args.input, default_priority=args.priority)
    errors, warnings = lint_candidates(candidates)

    if warnings:
        print(f"LINT WARNINGS ({len(warnings)}):")
        for w in warnings:
            print(f"  [WARN] {w}")

    if errors:
        print(f"LINT ERRORS ({len(errors)}):", file=sys.stderr)
        for err in errors[:30]:
            print(f"  [ERR] {err}", file=sys.stderr)
        if args.strict_lint:
            return 1

    summary = ingest_batch(
        db_dir=args.db_dir,
        raw_candidates=candidates,
        default_priority=args.priority,
        dry_run=args.dry_run,
        report_dir=args.report_dir,
        warnings=warnings,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
