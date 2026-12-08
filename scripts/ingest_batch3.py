#!/usr/bin/env python3
"""Ingest batch 3 extracted JSONs into LexiSeal db/ (v2.0) with strict conflict-hold policy."""

import json
import re
import unicodedata
from pathlib import Path

DB_DIR = Path("/home/kimhoanglong/.gemini/antigravity/scratch/lexiseal/db")
PACKS_DIR = DB_DIR / "packs"
SCRATCH_DIR = Path("/home/kimhoanglong/.gemini/antigravity/brain/3a8e06d6-eff3-46bb-9720-45c84dda92a7/scratch")

INPUT_FILES = [
    Path("/tmp/extracted_ic_tuyen.json"),
    Path("/tmp/extracted_bctc_kimanh.json"),
]

STATUS_RANK = {
    "definitive": 4,
    "verified_sample": 3,
    "session_verified": 2,
    "corpus": 1,
}

TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

DOC_TYPE_TO_PACK = {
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
    "BC": "birth_certificates",
    "BS": "birth_certificates",
    "TLKS": "birth_certificates",
    "GKSDĐ": "birth_certificates",
    "TP/HT 3": "birth_certificates",
    "BTP/HT-2006-KS.1": "birth_certificates",
    "QDCC": "civil_status_corrections",
    "TLCC": "civil_status_corrections",
    "LLTP2": "police_checks",
    "GBCO": "education_military_finance_land",
    "BANG": "education_military_finance_land",
    "QDXN": "education_military_finance_land",
    "BTT": "education_military_finance_land",
    "QSDĐ": "education_military_finance_land",
    "US_MARRIAGE_MD": "us_legal_and_medical",
    "US_MARRIAGE_UT": "us_legal_and_medical",
    "US_COURT_TX": "us_legal_and_medical",
    "HEALTH_FACILITY": "us_legal_and_medical",
}


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", (s or "").strip())


def norm_dir(d: str) -> str:
    d = nfc(d)
    if d == "vi_to_en":
        return "vi->en"
    if d == "en_to_vi":
        return "en->vi"
    if d in {"vi->en", "en->vi", "bidirectional"}:
        return d
    return "vi->en"


def norm_tags(tags: list[str]) -> list[str]:
    out = []
    for t in tags or []:
        s = nfc(t).lower().replace("_", "-")
        s = re.sub(r"[^a-z0-9-]+", "-", s).strip("-")[:32]
        if s and TAG_RE.match(s) and s not in out:
            out.append(s)
    return sorted(out) or ["common"]


def slugify(text: str) -> str:
    s = text.replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s.lower()).strip("-")
    return s[:48] or "item"


def target_pack_for_dts(dts: list[str]) -> str:
    packs = {DOC_TYPE_TO_PACK.get(dt, "education_military_finance_land") for dt in dts}
    if len(packs) == 1:
        return next(iter(packs))
    return "shared_core"


def rebuild_aggregates(entry: dict) -> dict:
    occs = entry.get("occurrences", [])
    all_dts = set()
    years = set()
    codes = []
    variants = []
    notes_list = []
    sources = []
    best_status = "corpus"
    best_rank = 0

    for occ in occs:
        for dt in occ.get("doc_types", []):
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

    entry["doc_types"] = sorted(all_dts)
    entry["doc_year"] = ", ".join(sorted(years))
    entry["form_code"] = " | ".join(codes)
    entry["form_variant"] = variants[0] if len(variants) == 1 else f"Dùng chung {len(occs)} biểu mẫu" if variants else ""
    entry["status"] = best_status
    entry["notes"] = " | ".join(notes_list)
    entry["source"] = "; ".join(sources)
    return entry


def merge_occ_into_entry(entry: dict, cand: dict) -> None:
    new_occ = {
        "doc_types": sorted({nfc(d) for d in cand["doc_types"]}),
        "form_variant": nfc(cand.get("form_variant", "")),
        "form_code": nfc(cand.get("form_code", "")),
        "doc_year": nfc(cand.get("doc_year", "")),
        "status": nfc(cand.get("status", "verified_sample")),
        "source": nfc(cand.get("source", "")),
        "notes": nfc(cand.get("notes", "")),
    }
    sig = (tuple(new_occ["doc_types"]), new_occ["form_code"], new_occ["doc_year"], new_occ["source"])
    existing_sigs = {
        (tuple(o.get("doc_types", [])), o.get("form_code", ""), o.get("doc_year", ""), o.get("source", ""))
        for o in entry.get("occurrences", [])
    }
    if sig not in existing_sigs:
        entry.setdefault("occurrences", []).append(new_occ)
    entry["tags"] = sorted(set(entry.get("tags", [])) | set(cand["tags"]))
    if norm_dir(cand.get("direction_origin", "")) != entry.get("direction_origin"):
        entry["direction_origin"] = "bidirectional"
    rebuild_aggregates(entry)


def main() -> None:
    manifest = json.loads((DB_DIR / "manifest.json").read_text(encoding="utf-8"))
    pack_meta = {p["id"]: p for p in manifest["packs"]}

    # Add new pack financial_statements_and_tax & update cards_and_certificates name
    pack_meta["cards_and_certificates"]["name"] = "Thẻ, Chứng nhận & Học bạ"
    pack_meta["cards_and_certificates"]["description"] = "Thẻ Bảo hiểm Y tế (BHYT), Thẻ học sinh (THE_HS), Giấy chứng nhận (GCN) và Học bạ THCS (HOC_BA_THCS)."
    pack_meta["financial_statements_and_tax"] = {
        "id": "financial_statements_and_tax",
        "name": "Báo cáo Tài chính & Thuế",
        "description": "Báo cáo tài chính (TT 200/2014/TT-BTC, TT 133/2016/TT-BTC), Biên lai nộp thuế TNDN & Thuế môn bài.",
        "file": "packs/financial_statements_and_tax.json",
        "doc_types": [],
    }

    pack_order = [
        "shared_core",
        "birth_certificates",
        "marriage_certificates",
        "civil_status_corrections",
        "police_checks",
        "education_military_finance_land",
        "financial_statements_and_tax",
        "cards_and_certificates",
        "us_legal_and_medical",
    ]

    # Load all existing entries into a list of (pack_id, entry)
    records: list[tuple[str, dict]] = []
    used_ids: set[str] = set()
    for p in manifest["packs"]:
        pdata = json.loads((DB_DIR / p["file"]).read_text(encoding="utf-8"))
        for e in pdata["entries"]:
            used_ids.add(e["id"])
            records.append((p["id"], e))

    # Load candidates from both extracted files
    candidates = []
    for fp in INPUT_FILES:
        items = json.loads(fp.read_text(encoding="utf-8"))
        for item in items:
            item["vi"] = nfc(item["vi"])
            item["en"] = nfc(item["en"])
            item["doc_types"] = sorted({nfc(d) for d in item.get("doc_types", []) if nfc(d)})
            item["tags"] = norm_tags(item.get("tags", []))
            item["direction_origin"] = norm_dir(item.get("direction_origin", "vi->en"))
            candidates.append(item)

    # Process overwrite candidates first, then standard candidates
    candidates.sort(key=lambda c: 0 if c.get("priority") == "overwrite" else 1)

    overwrites_log = []
    pending_conflicts = []
    conflict_seq = 1
    merged_exact = 0
    inserted_new = 0

    for cand in candidates:
        c_vi = cand["vi"]
        c_en = cand["en"]
        c_dts = set(cand["doc_types"])
        c_prio = cand.get("priority", "standard")

        # 1. Check exact (NFC(vi), NFC(en)) match
        exact_idx = None
        for idx, (pid, e) in enumerate(records):
            if e["vi"] == c_vi and e["en"] == c_en:
                exact_idx = idx
                break

        if exact_idx is not None:
            pid, e = records[exact_idx]
            merge_occ_into_entry(e, cand)
            # Promote to shared_core if doc_types now span multiple packs
            new_pid = target_pack_for_dts(e["doc_types"])
            if pid != "shared_core" and new_pid != pid:
                e["tags"] = sorted(set(e["tags"]) | {"common"})
                records[exact_idx] = ("shared_core", e)
            merged_exact += 1
            continue

        # 2. Check same normalized vi + overlapping doc_types with DIFFERENT en
        vi_lower = c_vi.lower()
        overlap_indices = [
            idx for idx, (_, e) in enumerate(records)
            if e["vi"].lower() == vi_lower and (set(e["doc_types"]) & c_dts)
        ]

        if overlap_indices:
            if c_prio == "overwrite":
                for idx in overlap_indices:
                    pid, e = records[idx]
                    e_dts = set(e["doc_types"])
                    overlap_dts = sorted(e_dts & c_dts)
                    remaining_dts = sorted(e_dts - c_dts)
                    old_en = e["en"]

                    if not remaining_dts:
                        # Overwrite entire entry's en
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
                            "split": False,
                            "source": cand.get("source", ""),
                        })
                    else:
                        # Split: keep remaining_dts in old entry, create/merge new entry for overlap_dts
                        e["doc_types"] = remaining_dts
                        e["occurrences"] = [
                            {**o, "doc_types": sorted(set(o.get("doc_types", [])) - c_dts)}
                            for o in e.get("occurrences", [])
                            if set(o.get("doc_types", [])) - c_dts
                        ]
                        rebuild_aggregates(e)

                        new_id = f"ic-{slugify(c_vi)}-{slugify(c_en)[:20]}"
                        base_id = new_id
                        k = 2
                        while new_id in used_ids:
                            new_id = f"{base_id}-{k}"
                            k += 1
                        used_ids.add(new_id)

                        new_entry = {
                            "id": new_id,
                            "vi": c_vi,
                            "en": c_en,
                            "doc_types": sorted(c_dts),
                            "doc_year": nfc(cand.get("doc_year", "")),
                            "form_code": nfc(cand.get("form_code", "")),
                            "form_variant": nfc(cand.get("form_variant", "")),
                            "direction_origin": cand["direction_origin"],
                            "status": "definitive",
                            "tags": cand["tags"],
                            "occurrences": [{
                                "doc_types": sorted(c_dts),
                                "form_variant": nfc(cand.get("form_variant", "")),
                                "form_code": nfc(cand.get("form_code", "")),
                                "doc_year": nfc(cand.get("doc_year", "")),
                                "status": "definitive",
                                "source": nfc(cand.get("source", "")),
                                "notes": nfc(cand.get("notes", "")),
                            }],
                            "notes": nfc(cand.get("notes", "")),
                            "source": nfc(cand.get("source", "")),
                        }
                        records.append((target_pack_for_dts(new_entry["doc_types"]), new_entry))
                        overwrites_log.append({
                            "id": new_id,
                            "split_from_id": e["id"],
                            "pack_id": pid,
                            "vi": c_vi,
                            "doc_types": overlap_dts,
                            "remaining_old_doc_types": remaining_dts,
                            "old_en": old_en,
                            "new_en": c_en,
                            "split": True,
                            "source": cand.get("source", ""),
                        })
                continue
            else:
                # Non-IC(1) conflict -> HOLD BACK
                pid, e = records[overlap_indices[0]]
                pending_conflicts.append({
                    "conflict_id": f"CONF-{conflict_seq:03d}",
                    "vi": c_vi,
                    "doc_types": sorted(set(e["doc_types"]) & c_dts),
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
                        "en": c_en,
                        "doc_types": cand["doc_types"],
                        "form_variant": cand.get("form_variant", ""),
                        "form_code": cand.get("form_code", ""),
                        "doc_year": cand.get("doc_year", ""),
                        "source": cand.get("source", ""),
                        "notes": cand.get("notes", ""),
                    },
                    "reason": "Same normalized Vietnamese source and overlapping doc_type with differing English translation (standard priority held back for human review).",
                })
                conflict_seq += 1
                continue

        # 3. No conflict -> insert new entry
        t_pid = target_pack_for_dts(cand["doc_types"])
        pfx = slugify(cand["doc_types"][0])[:8] if cand["doc_types"] else "entry"
        eid = f"{pfx}-{slugify(c_vi)}-{slugify(c_en)[:20]}"
        base_id = eid
        k = 2
        while eid in used_ids:
            eid = f"{base_id}-{k}"
            k += 1
        used_ids.add(eid)

        new_entry = {
            "id": eid,
            "vi": c_vi,
            "en": c_en,
            "doc_types": cand["doc_types"],
            "doc_year": nfc(cand.get("doc_year", "")),
            "form_code": nfc(cand.get("form_code", "")),
            "form_variant": nfc(cand.get("form_variant", "")),
            "direction_origin": cand["direction_origin"],
            "status": nfc(cand.get("status", "verified_sample")),
            "tags": sorted(set(cand["tags"]) | ({"common"} if t_pid == "shared_core" else set())),
            "occurrences": [{
                "doc_types": cand["doc_types"],
                "form_variant": nfc(cand.get("form_variant", "")),
                "form_code": nfc(cand.get("form_code", "")),
                "doc_year": nfc(cand.get("doc_year", "")),
                "status": nfc(cand.get("status", "verified_sample")),
                "source": nfc(cand.get("source", "")),
                "notes": nfc(cand.get("notes", "")),
            }],
            "notes": nfc(cand.get("notes", "")),
            "source": nfc(cand.get("source", "")),
        }
        records.append((t_pid, new_entry))
        inserted_new += 1

    # Post-pass: ensure zero duplicate (vi, en) pairs after IC overwrites
    dedup_map: dict[tuple[str, str], tuple[str, dict]] = {}
    for pid, e in records:
        key = (e["vi"], e["en"])
        if key not in dedup_map:
            dedup_map[key] = (pid, e)
        else:
            existing_pid, existing_e = dedup_map[key]
            for occ in e.get("occurrences", []):
                merge_occ_into_entry(existing_e, {
                    "doc_types": occ["doc_types"],
                    "form_variant": occ.get("form_variant", ""),
                    "form_code": occ.get("form_code", ""),
                    "doc_year": occ.get("doc_year", ""),
                    "status": occ.get("status", "verified_sample"),
                    "source": occ.get("source", ""),
                    "notes": occ.get("notes", ""),
                    "tags": e.get("tags", []),
                    "direction_origin": e.get("direction_origin", "vi->en"),
                })
            if existing_pid != pid:
                existing_e["tags"] = sorted(set(existing_e["tags"]) | {"common"})
                dedup_map[key] = ("shared_core", existing_e)

    # Group by pack_id and write files
    packs_out: dict[str, list[dict]] = {pid: [] for pid in pack_order}
    for pid, e in dedup_map.values():
        packs_out.setdefault(pid, []).append(e)

    manifest_packs = []
    total_entries = 0
    for pid in pack_order:
        entries = sorted(packs_out.get(pid, []), key=lambda x: x["id"])
        if not entries:
            continue
        meta = pack_meta[pid]
        (PACKS_DIR / f"{pid}.json").write_text(
            json.dumps({"pack_id": pid, "name": nfc(meta["name"]), "entries": entries}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        meta["doc_types"] = sorted({dt for e in entries for dt in e["doc_types"]})
        manifest_packs.append(meta)
        total_entries += len(entries)
        print(f"Pack {pid}: {len(entries)} entries")

    (DB_DIR / "manifest.json").write_text(
        json.dumps({"schema_version": "2.0", "packs": manifest_packs}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    (SCRATCH_DIR / "ic_overwrites_applied.json").write_text(
        json.dumps(overwrites_log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (SCRATCH_DIR / "pending_conflicts_review.json").write_text(
        json.dumps(pending_conflicts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Batch 3 complete: {len(manifest_packs)} packs, {total_entries} unique entries | "
        f"exact_merged={merged_exact}, inserted_new={inserted_new}, "
        f"ic_overwrites={len(overwrites_log)}, held_back_conflicts={len(pending_conflicts)}"
    )


if __name__ == "__main__":
    main()
