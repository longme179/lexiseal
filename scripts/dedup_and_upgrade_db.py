#!/usr/bin/env python3
"""Deduplicate db/packs/*.json and upgrade LexiSeal DB from schema v1.0 to v2.0."""

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

DB_DIR = Path("/home/kimhoanglong/.gemini/antigravity/scratch/lexiseal/db")
PACKS_DIR = DB_DIR / "packs"

STATUS_RANK = {
    "definitive": 4,
    "verified_sample": 3,
    "session_verified": 2,
    "corpus": 1,
}

TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", (s or "").strip())


def assign_tags(vi: str, en: str, doc_types: list[str], pack_id: str) -> list[str]:
    v = vi.lower()
    e = en.lower()
    dts = set(doc_types)
    tags: list[str] = []

    def add(t: str) -> None:
        if t not in tags:
            tags.append(t)

    if pack_id == "shared_core":
        add("common")

    # Header & emblem
    if any(k in v for k in ("cộng hòa", "độc lập", "quốc huy", "ủy ban nhân dân", "uỷ ban nhân dân", "bộ công an", "bộ giáo dục", "bảo hiểm xã hội", "trường trung học", "tên:", "số:", "quyển số", "mẫu số", "form ")) or any(k in e for k in ("socialist republic", "independence", "national emblem", "people's committee", "people’s committee", "ministry of", "social security")):
        add("header")

    # Copy / original / extract status
    if any(k in v for k in ("bản sao", "bản chính", "sao y", "trích lục", "sao từ", "đăng ký lại", "chú thích")) or any(k in e for k in ("the copy", "the original", "certified true copy", "extract", "re-registration", "copied from")):
        add("copy-status")

    # Signature
    if any(k in v for k in ("đã ký", "ký tên", "chữ ký", "người ký", "người lập", "chủ tịch", "phó chủ tịch", "giám đốc", "hiệu trưởng", "trưởng phòng", "chánh văn phòng", "thư ký", "đại tá", "thượng tá", "trung tá", "trung đoàn", "cán bộ", "chỉ huy", "thừa ủy quyền", "tuq.", "kt.", "tm.", "t/l", "pp.")) or any(k in e for k in ("signed", "signature", "chairperson", "director", "principal", "clerk", "commander", "registrar", "chief of office", "head of", "notary public")):
        add("signature")

    # Seal
    if any(k in v for k in ("đóng dấu", "con dấu", "dấu nổi", "quốc huy")) or any(k in e for k in ("seal", "sealed", "emblem")):
        add("seal")

    # Personal info
    if any(k in v for k in ("họ và tên", "họ, chữ đệm", "họ tên", "tên gọi khác", "giới tính", "nam hay nữ", "dân tộc", "quốc tịch", "cmnd", "cccd", "định danh", "giấy tờ tùy thân", "hộ chiếu", "nghề nghiệp", "tuổi", "làm vườn", "an sinh xã hội", "ảnh")) or any(k in e for k in ("full name", "surname", "first name", "gender", "sex", "ethnic", "nationality", "identity", "identification", "passport", "occupation", "gardener", "social security", "photo")):
        add("personal-info")

    # Civil status / family / marriage / birth / death
    if any(k in v for k in ("kết hôn", "khai sinh", "hôn nhân", "độc thân", "vợ", "chồng", "cha", "mẹ", "người đi khai sinh", "người đứng khai", "quan hệ", "huyết thống", "cải chính", "đã chết", "quê quán", "nơi sinh")) or any(k in e for k in ("marriage", "birth", "marital", "single", "wife", "husband", "father", "mother", "declarant", "relationship", "correction", "deceased", "homeland", "place of origin", "hometown")):
        add("civil-status")

    # Address / location
    if any(k in v for k in ("địa chỉ", "nơi cư trú", "nơi thường trú", "tạm trú", "nơi ở", "xã", "phường", "huyện", "quận", "tỉnh", "thành phố", "tiểu bang", "hạt", "nơi nhận")) or any(k in e for k in ("address", "residence", "commune", "ward", "district", "province", "city", "county", "state")):
        add("address")

    # Date / time
    if any(k in v for k in ("ngày", "tháng", "năm", "sinh ngày", "năm sinh", "giá trị sử dụng", "thời điểm", "hiệu lực", "bằng chữ")) or any(k in e for k in ("date", "year of birth", "valid from", "written in words")):
        add("date-time")

    # Legal basis / decrees / laws / judicial
    if any(k in v for k in ("căn cứ", "luật", "nghị định", "thông tư", "quyết định", "ban hành", "án tích", "cấm đảm nhiệm", "lý lịch tư pháp", "điều 1", "điều 2", "điều 3", "nghiêm cấm", "chứng nhận")) or any(k in e for k in ("pursuant to", "decree", "circular", "law on", "decision", "criminal conviction", "prohibited", "hereby certifies", "article ")):
        add("legal-basis")

    # Finance / accounting
    if "GBCO" in dts or any(k in v for k in ("nợ", "có:", "số tiền", "phí dịch vụ", "thủ quỹ", "kế toán", "giao dịch", "chứng từ", "lương", "phụ cấp", "tiền", "trợ cấp")) or any(k in e for k in ("debit", "credit", "paid amount", "cashier", "accountant", "allowance", "salary")):
        add("finance")

    # Medical / health
    if dts & {"BHYT", "HEALTH_FACILITY"} or any(k in v for k in ("bệnh viện", "trạm y tế", "y tế", "bảo hiểm y tế", "khám chữa bệnh", "thương binh", "bệnh binh", "suy giảm khả năng")) or any(k in e for k in ("hospital", "health station", "health insurance", "health center", "examination & treatment")):
        add("medical")

    # Education
    if dts & {"BANG", "THE_HS", "GCN"} or any(k in v for k in ("tốt nghiệp", "học sinh", "năm học", "lớp", "trường", "hội đồng thi", "kỳ thi", "bằng")) or any(k in e for k in ("diploma", "student", "school", "academic year", "examination", "graduation")):
        add("education")

    # Court / US legal / military
    if dts & {"US_COURT_TX", "US_MARRIAGE_MD", "US_MARRIAGE_UT", "QDXN"} or any(k in v for k in ("tòa án", "công chứng", "vân tay", "trọng tội", "tội nhẹ", "phụ lục", "quân nhân", "xuất ngũ", "nhập ngũ")) or any(k in e for k in ("court", "notary", "fingerprint", "felony", "misdemeanor", "exhibit", "soldier", "demobilization")):
        add("court")

    if not tags:
        add("common")

    return sorted(t for t in tags if TAG_RE.match(t))


def merge_entries(group: list[tuple[str, dict]], target_pack_id: str) -> dict:
    # Sort so highest-ranked status (and earliest/cleanest id) comes first
    sorted_group = sorted(
        group,
        key=lambda item: (-STATUS_RANK.get(item[1].get("status", "corpus"), 0), item[1]["id"]),
    )
    primary = sorted_group[0][1]

    occurrences = []
    all_dts = set()
    years = set()
    codes = []
    variants = []
    notes_list = []
    sources = []
    dirs = set()
    best_status = "corpus"
    best_rank = 0

    for _, e in sorted_group:
        dts = sorted({nfc(d) for d in e.get("doc_types", []) if nfc(d)})
        fv = nfc(e.get("form_variant", ""))
        fc = nfc(e.get("form_code", ""))
        dy = nfc(e.get("doc_year", ""))
        st = nfc(e.get("status", "corpus"))
        src = nfc(e.get("source", ""))
        nt = nfc(e.get("notes", ""))

        occurrences.append({
            "doc_types": dts,
            "form_variant": fv,
            "form_code": fc,
            "doc_year": dy,
            "status": st,
            "source": src,
            "notes": nt,
        })

        all_dts.update(dts)
        if dy:
            for part in dy.split(","):
                p = part.strip()
                if p:
                    years.add(p)
        if fc and fc not in codes:
            codes.append(fc)
        if fv and fv not in variants:
            variants.append(fv)
        if nt and nt not in notes_list:
            notes_list.append(nt)
        if src and src not in sources:
            sources.append(src)
        if e.get("direction_origin"):
            dirs.add(e["direction_origin"])
        if STATUS_RANK.get(st, 0) > best_rank:
            best_rank = STATUS_RANK[st]
            best_status = st

    if len(dirs) == 1:
        dir_origin = next(iter(dirs))
    else:
        dir_origin = "bidirectional"

    if len(variants) == 1:
        merged_variant = variants[0]
    elif len(variants) > 1:
        merged_variant = f"Dùng chung {len(occurrences)} biểu mẫu"
    else:
        merged_variant = ""

    sorted_dts = sorted(all_dts)
    vi = nfc(primary["vi"])
    en = nfc(primary["en"])

    return {
        "id": primary["id"],
        "vi": vi,
        "en": en,
        "doc_types": sorted_dts,
        "doc_year": ", ".join(sorted(years)),
        "form_code": " | ".join(codes),
        "form_variant": merged_variant,
        "direction_origin": dir_origin,
        "status": best_status,
        "tags": assign_tags(vi, en, sorted_dts, target_pack_id),
        "occurrences": occurrences,
        "notes": " | ".join(notes_list),
        "source": "; ".join(sources),
    }


def main() -> None:
    manifest = json.loads((DB_DIR / "manifest.json").read_text(encoding="utf-8"))
    old_pack_meta = {p["id"]: p for p in manifest["packs"]}
    old_pack_order = [p["id"] for p in manifest["packs"] if p["id"] != "shared_core"]

    by_pair = defaultdict(list)
    total_before = 0
    for pid in old_pack_order:
        pdata = json.loads((DB_DIR / old_pack_meta[pid]["file"]).read_text(encoding="utf-8"))
        for e in pdata["entries"]:
            total_before += 1
            key = (nfc(e["vi"]), nfc(e["en"]))
            by_pair[key].append((pid, e))

    new_packs: dict[str, list[dict]] = {"shared_core": []}
    for pid in old_pack_order:
        new_packs[pid] = []

    cross_pack_dups = 0
    intra_pack_dups = 0

    for _, group in by_pair.items():
        pack_ids = {pid for pid, _ in group}
        if len(pack_ids) > 1:
            cross_pack_dups += 1
            target_pid = "shared_core"
        else:
            target_pid = next(iter(pack_ids))
            if len(group) > 1:
                intra_pack_dups += 1
        new_packs[target_pid].append(merge_entries(group, target_pid))

    # Deterministic sort inside each pack by id
    for pid in new_packs:
        new_packs[pid].sort(key=lambda e: e["id"])

    # Ensure globally unique IDs just in case
    seen_ids = set()
    for pid in ["shared_core", *old_pack_order]:
        for e in new_packs[pid]:
            if e["id"] in seen_ids:
                base = e["id"]
                idx = 2
                while f"{base}-{idx}" in seen_ids:
                    idx += 1
                e["id"] = f"{base}-{idx}"
            seen_ids.add(e["id"])

    pack_names = {
        "shared_core": "Thuật ngữ dùng chung (Shared Core)",
        **{pid: old_pack_meta[pid]["name"] for pid in old_pack_order},
    }
    pack_descs = {
        "shared_core": "Các thuật ngữ và cụm từ xuất hiện ở nhiều loại văn bản khác nhau.",
        **{pid: old_pack_meta[pid]["description"] for pid in old_pack_order},
    }

    manifest_packs = []
    total_after = 0
    for pid in ["shared_core", *old_pack_order]:
        entries = new_packs[pid]
        if not entries:
            continue
        pack_obj = {
            "pack_id": pid,
            "name": nfc(pack_names[pid]),
            "entries": entries,
        }
        (PACKS_DIR / f"{pid}.json").write_text(
            json.dumps(pack_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        dts = sorted({dt for e in entries for dt in e["doc_types"]})
        manifest_packs.append({
            "id": pid,
            "name": nfc(pack_names[pid]),
            "description": nfc(pack_descs[pid]),
            "file": f"packs/{pid}.json",
            "doc_types": dts,
        })
        total_after += len(entries)
        print(f"Pack {pid}: {len(entries)} entries")

    new_manifest = {
        "schema_version": "2.0",
        "packs": manifest_packs,
    }
    (DB_DIR / "manifest.json").write_text(
        json.dumps(new_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Upgraded to schema_version 2.0: {total_before} -> {total_after} unique entries "
        f"across {len(manifest_packs)} packs (merged {cross_pack_dups} cross-pack + {intra_pack_dups} intra-pack duplicates)."
    )


if __name__ == "__main__":
    main()
