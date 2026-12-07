#!/usr/bin/env python3
"""Build modular JSON dictionary packs for lexiseal from translation_algorithm.md + verified samples."""

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path

SECTION_TO_PACK = {
    "6.1": ("birth_certificates", ["BC", "BS"], "BTP/HT-2006-KS.1.a (Form cũ)", "corpus"),
    "6.2": ("birth_certificates", ["TLKS"], "Trích lục khai sinh (Definitive)", "definitive"),
    "6.3": ("birth_certificates", ["GKSDĐ"], "Giấy khai sinh định danh (2026 Definitive)", "definitive"),
    "6.4": ("civil_status_corrections", ["QDCC"], "Quyết định cải chính hộ tịch", "corpus"),
    "6.5": ("civil_status_corrections", ["TLCC"], "Trích lục cải chính hộ tịch", "corpus"),
    "6.6": ("marriage_certificates", ["GCKH", "DKKH"], "Giấy chứng nhận kết hôn (Definitive)", "definitive"),
    "6.7": ("police_checks", ["LLTP2"], "LLTP2 Mẫu 2026 (Definitive)", "definitive"),
    "6.8": ("education_military_finance_land", ["BANG"], "Bằng tốt nghiệp THPT (GDTX)", "corpus"),
    "6.9": ("education_military_finance_land", ["QDXN"], "Quyết định xuất ngũ", "corpus"),
    "6.10": ("education_military_finance_land", ["GBCO"], "Giấy báo có / Phiếu thu (Happy Citizen)", "corpus"),
    "6.11": ("education_military_finance_land", ["BTT"], "Bản tường trình", "corpus"),
}

PACK_META = [
    ("birth_certificates", "Giấy khai sinh & Trích lục", "Biểu mẫu khai sinh bản chính/bản sao, trích lục, định danh và mẫu 1993/2008."),
    ("marriage_certificates", "Giấy chứng nhận Kết hôn", "Giấy chứng nhận kết hôn, đăng ký kết hôn các thời kỳ (TP/HT6, TP/HT-2010, mẫu mới)."),
    ("civil_status_corrections", "Cải chính Hộ tịch", "Quyết định cải chính và Trích lục cải chính hộ tịch."),
    ("police_checks", "Lý lịch Tư pháp số 2", "Phiếu Lý lịch Tư pháp số 2 (Police Check # 2 - Mẫu 2026)."),
    ("education_military_finance_land", "Giáo dục, Quân đội, Tài chính & Đất đai", "Bằng THPT, Quyết định xuất ngũ, Giấy báo có, Bản tường trình, QSDĐ."),
    ("us_legal_and_medical", "Tư pháp Hoa Kỳ & Cơ sở Y tế (ENG ↔ VIE)", "Hồ sơ kết hôn Maryland/Utah, Tòa án & Thẻ vân tay Texas, và chuẩn cơ sở y tế Bộ Y tế."),
]


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s.strip())


def slugify(text: str) -> str:
    s = text.replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s.lower()).strip("-")
    return s[:48] or "item"


def make_entry(used_ids: set, prefix: str, vi: str, en: str, doc_types: list,
               form_variant: str, direction_origin: str, status: str,
               notes: str = "", source: str = "") -> dict:
    base = f"{prefix}-{slugify(vi)}-{slugify(en)[:20]}"
    eid = base
    idx = 2
    while eid in used_ids:
        eid = f"{base}-{idx}"
        idx += 1
    used_ids.add(eid)
    return {
        "id": eid,
        "vi": nfc(vi),
        "en": nfc(en),
        "doc_types": [nfc(d) for d in doc_types],
        "form_variant": nfc(form_variant),
        "direction_origin": direction_origin,
        "status": status,
        "notes": nfc(notes),
        "source": nfc(source),
    }


def parse_md_sections(md_path: Path, packs: dict, used_ids: set):
    lines = md_path.read_text(encoding="utf-8").splitlines()
    cur_sec = None
    in_table = False
    for line in lines:
        m = re.match(r"^###\s+(6\.\d+)\s+", line)
        if m:
            cur_sec = m.group(1)
            in_table = False
            continue
        if line.startswith("## ") and cur_sec:
            cur_sec = None
            in_table = False
            continue
        if not cur_sec or cur_sec not in SECTION_TO_PACK:
            continue
        if line.strip().startswith("| VIE | ENG |"):
            in_table = True
            continue
        if in_table:
            if line.strip().startswith("|---"):
                continue
            if not line.strip().startswith("|"):
                in_table = False
                continue
            cols = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cols) >= 2 and cols[0] and cols[1]:
                pack_id, doc_types, variant, status = SECTION_TO_PACK[cur_sec]
                packs[pack_id].append(
                    make_entry(
                        used_ids, doc_types[0].lower(), cols[0], cols[1],
                        doc_types, variant, "vi->en", status,
                        notes="", source="translation_algorithm.md",
                    )
                )


def add_curated_entries(packs: dict, used_ids: set):
    # 1. Core shared header / emblem entries
    shared = [
        ("birth_certificates", "bc", "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", "SOCIALIST REPUBLIC OF VIETNAM",
         ["BC", "BS", "TLKS", "GKSDĐ", "GCKH", "LLTP2", "BANG"], "Quốc hiệu chuẩn", "vi->en", "definitive", "", "translation_algorithm.md"),
        ("birth_certificates", "bc", "Độc lập - Tự do - Hạnh phúc", "Independence – Freedom – Happiness",
         ["BC", "BS", "TLKS", "GKSDĐ", "GCKH", "LLTP2", "BANG"], "Tiêu ngữ chuẩn", "vi->en", "definitive", "", "translation_algorithm.md"),
        ("birth_certificates", "bc", "Quốc huy", "(National Emblem)",
         ["BC", "BS", "GKSDĐ", "GCKH"], "Biểu tượng Quốc huy", "vi->en", "definitive", "", "translation_algorithm.md"),
    ]
    for pid, pfx, vi, en, dts, fv, dori, st, nt, src in shared:
        packs[pid].append(make_entry(used_ids, pfx, vi, en, dts, fv, dori, st, nt, src))

    # 2. New verified sample: TP/HT 3 (1993 Birth Certificate Copy)
    tpht3 = [
        ("Nam hay Nữ", "Male or Female", "TP/HT 3 (1993)", "Biến thể giới tính mẫu 1993"),
        ("Phần khai về cha, mẹ", "Parents' records", "TP/HT 3 (1993)", "Tiêu đề bảng cha mẹ"),
        ("Người mẹ", "MOTHER", "TP/HT 3 (1993)", "Cột bảng cha mẹ"),
        ("Người cha", "FATHER", "TP/HT 3 (1993)", "Cột bảng cha mẹ"),
        ("Tuổi", "Age", "TP/HT 3 (1993)", "Ghi năm sinh của cha/mẹ trong ô Tuổi"),
        ("Nghề nghiệp", "Occupation", "TP/HT 3 (1993)", ""),
        ("Làm vườn", "Gardener", "TP/HT 3 (1993)", "Nghề nghiệp nông thôn"),
        ("Nơi thường trú", "Permanent residence", "TP/HT 3 (1993)", ""),
        ("Họ tên, tuổi, nơi thường trú, số giấy chứng minh của người đứng khai", "Full name, age, permanent residence, Identity Card No. of the Birth Declarant", "TP/HT 3 (1993)", ""),
        ("CHA ĐỨNG KHAI", "FATHER AS THE DECLARANT", "TP/HT 3 (1993)", ""),
        ("Người đứng khai ký", "Birth Declarant", "TP/HT 3 (1993)", "Kèm (Signed)"),
        ("CHỨNG NHẬN SAO Y BẢN CHÍNH", "CERTIFIED TRUE COPY OF THE ORIGINAL", "TP/HT 3 (1993)", "Cụm chứng thực sao y bản chính"),
        ("T/M UBND KÝ TÊN ĐÓNG DẤU", "ON BEHALF OF PEOPLE'S COMMITTEE", "TP/HT 3 (1993)", ""),
        ("T/L CHỦ TỊCH", "PP. CHAIRPERSON", "TP/HT 3 (1993)", "Thừa lệnh Chủ tịch"),
        ("CHÁNH VĂN PHÒNG", "CHIEF OF OFFICE", "TP/HT 3 (1993)", "Chức danh ký chứng thực"),
    ]
    for vi, en, fv, nt in tpht3:
        packs["birth_certificates"].append(
            make_entry(used_ids, "tpht3", vi, en, ["BS", "TP/HT 3"], fv, "vi->en", "verified_sample", nt, "media_1796625275145_3df496b6.docx")
        )

    # 3. New verified sample: BTP/HT-2006-KS.1 (2008 Re-registration Birth Certificate)
    ks2008 = [
        ("ĐĂNG KÝ LẠI", "RE-REGISTRATION", "BTP/HT-2006-KS.1 (2008)", "Dấu đỏ đăng ký lại khai sinh"),
        ("Quê quán", "Hometown", "BTP/HT-2006-KS.1 (2008)", "Biến thể mới bên cạnh Place of origin và Homeland"),
        ("Quan hệ với người được khai sinh", "Relation with the person named on the Birth Certificate", "BTP/HT-2006-KS.1 (2008)", "Biến thể của Relationship with..."),
        ("Chữ ký của người đi khai sinh", "Birth Declarant's Signature", "BTP/HT-2006-KS.1 (2008)", ""),
        ("Cán bộ Tư pháp hộ tịch", "Judicial-Civil Status Registrar", "BTP/HT-2006-KS.1 (2008)", ""),
        ("Giấy khai sinh này phải được giữ gìn cẩn thận. Nghiêm cấm việc tự ý tẩy xoá, sửa chữa nội dung trong Giấy khai sinh.", "The Birth Certificate must be preserved carefully. Any intentional erasures and amendments made thereto are prohibited.", "BTP/HT-2006-KS.1 (2008)", "Ghi chú cuối biểu mẫu"),
    ]
    for vi, en, fv, nt in ks2008:
        packs["birth_certificates"].append(
            make_entry(used_ids, "ks08", vi, en, ["BC", "BTP/HT-2006-KS.1"], fv, "vi->en", "verified_sample", nt, "media_1796625275145_55851458.docx")
        )

    # 4. New verified sample: TP/HT6 (1997 Marriage Certificate)
    tpht6 = [
        ("CHỨNG NHẬN KẾT HÔN", "MARRIAGE CERTIFICATE", "TP/HT6 (1997)", "Mẫu chứng nhận kết hôn 1997"),
        ("Mẫu TP/HT6", "Form: TP/HT6", "TP/HT6 (1997)", ""),
        ("Họ tên vợ", "Full Name of the Wife", "TP/HT6 (1997)", ""),
        ("Họ tên chồng", "Full Name of the Husband", "TP/HT6 (1997)", ""),
        ("Sinh ngày", "Date of birth", "TP/HT6 (1997)", ""),
        ("Quê quán", "Hometown", "TP/HT6 (1997)", "Dùng Hometown tương tự mẫu 2008"),
        ("Nơi thường trú", "Permanent Residence", "TP/HT6 (1997)", ""),
        ("Nghề nghiệp", "Occupation", "TP/HT6 (1997)", ""),
        ("Làm vườn", "Gardener", "TP/HT6 (1997)", ""),
        ("Số CMND hoặc Hộ chiếu", "ID Card or Passport No.", "TP/HT6 (1997)", ""),
        ("Chữ ký người vợ", "Signature of the Wife", "TP/HT6 (1997)", ""),
        ("Chữ ký người chồng", "Signature of the Husband", "TP/HT6 (1997)", ""),
    ]
    for vi, en, fv, nt in tpht6:
        packs["marriage_certificates"].append(
            make_entry(used_ids, "tpht6", vi, en, ["GCKH", "TP/HT6"], fv, "vi->en", "verified_sample", nt, "media_1796625275145_bf2c7e35.docx")
        )

    # 5. Land Use Rights / Certified True Copy (from definitive sample in folder)
    packs["education_military_finance_land"].append(
        make_entry(
            used_ids, "qsdd",
            "CHỨNG NHẬN SAO Y BẢN CHÍNH", "CERTIFIED TRUE COPY OF THE ORIGINAL",
            ["QSDĐ"], "Giấy chứng nhận QSDĐ (2026 Definitive)", "vi->en", "definitive",
            "Kèm Cert. No., Book No., Date", "GIAY CHUNG NHAN QUYEN SU DUNG DAT_definitive sample.docx"
        )
    )
    packs["education_military_finance_land"].append(
        make_entry(
            used_ids, "qsdd",
            "PHÓ GIÁM ĐỐC TRUNG TÂM PHỤC VỤ HÀNH CHÍNH CÔNG XÃ", "DEPUTY DIRECTOR OF THE PUBLIC ADMINISTRATION SERVICE CENTER OF COMMUNE",
            ["QSDĐ"], "Giấy chứng nhận QSDĐ (2026 Definitive)", "vi->en", "definitive",
            "", "GIAY CHUNG NHAN QUYEN SU DUNG DAT_definitive sample.docx"
        )
    )

    # 6. Session-verified ENG -> VIE & Medical Facility Terms
    us_med = [
        # Maryland & Utah Marriage
        ("Bản sao Chứng thực Hồ sơ Kết hôn", "Certified Copy of Marriage Record", ["US_MARRIAGE_MD"], "Maryland Marriage Record", "en->vi", "session_verified", "Tiêu đề hồ sơ kết hôn bang Maryland", "session:maryland_marriage"),
        ("Giấy phép và Giấy chứng nhận Kết hôn", "Marriage License and Certificate", ["US_MARRIAGE_UT"], "Utah Marriage Certificate", "en->vi", "session_verified", "Tiêu đề giấy kết hôn bang Utah", "session:utah_marriage"),
        ("Số Hồ sơ Kết hôn", "Marriage Record Number", ["US_MARRIAGE_MD"], "Maryland Marriage Record", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("Tiểu bang", "State", ["US_MARRIAGE_MD", "US_MARRIAGE_UT", "US_COURT_TX"], "US State", "en->vi", "session_verified", "", "session:us_forms"),
        ("Hạt", "County", ["US_MARRIAGE_MD", "US_MARRIAGE_UT", "US_COURT_TX"], "US County", "en->vi", "session_verified", "", "session:us_forms"),
        ("Tòa án Lưu động", "Circuit Court", ["US_MARRIAGE_MD"], "Maryland Circuit Court", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("Phó Thư ký", "Deputy Clerk", ["US_MARRIAGE_MD", "US_COURT_TX"], "US Court Clerk", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("Thư ký Tòa án Lưu động", "Clerk Of The Circuit Court", ["US_MARRIAGE_MD"], "Maryland Circuit Court", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("Thư ký Hạt", "County Clerk", ["US_MARRIAGE_UT"], "Utah County Clerk", "en->vi", "session_verified", "", "session:utah_marriage"),
        ("Người chủ hôn", "Officiant", ["US_MARRIAGE_UT"], "Utah Marriage Certificate", "en->vi", "session_verified", "", "session:utah_marriage"),
        ("Nhân chứng", "Witness", ["US_MARRIAGE_UT"], "Utah Marriage Certificate", "en->vi", "session_verified", "", "session:utah_marriage"),
        ("Tình trạng hôn nhân", "Marital Status", ["US_MARRIAGE_MD", "US_MARRIAGE_UT"], "US Marriage Record", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("ĐỘC THÂN", "SINGLE", ["US_MARRIAGE_MD", "US_MARRIAGE_UT"], "US Marriage Record", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("Quan hệ huyết thống hoặc hôn nhân giữa các bên: KHÔNG CÓ", "Relationship of the parties by blood or marriage: NONE", ["US_MARRIAGE_MD"], "Maryland Marriage Record", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("Họ tên Viên chức có thẩm quyền", "Name of Authorized Official", ["US_MARRIAGE_MD"], "Maryland Marriage Record", "en->vi", "session_verified", "", "session:maryland_marriage"),
        ("(Đóng dấu nổi)", "(Embossed Seal)", ["US_MARRIAGE_MD"], "Dấu nổi góc trái dưới", "en->vi", "session_verified", "", "session:maryland_marriage"),
        # Texas Name Change & FBI Fingerprint Card
        ("Đơn xin Đổi tên của Người thành niên", "Petition to Change the Name of an Adult", ["US_COURT_TX"], "Texas Court Form", "en->vi", "session_verified", "Bỏ dòng tiếng Tây Ban Nha trùng lặp", "session:texas_name_change"),
        ("Người nộp đơn", "Petitioner", ["US_COURT_TX"], "Texas Court Form", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Thư ký Tòa án Khu vực", "District Clerk", ["US_COURT_TX"], "Texas District Court", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Tòa án Khu vực số 131", "131st District Court", ["US_COURT_TX"], "Bexar County, Texas", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("tội nhẹ loại A hoặc B hoặc trọng tội", "Class A or B misdemeanor or a felony", ["US_COURT_TX"], "Texas Criminal History", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Cơ quan Tư pháp Hình sự Texas (TDCJ)", "Texas Department of Criminal Justice (TDCJ)", ["US_COURT_TX"], "Texas Court Form", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Công chứng viên Tiểu bang Texas", "Notary Public, State of Texas", ["US_COURT_TX"], "Texas Notary Block", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Phụ lục A / B / C", "Exhibit A / B / C", ["US_COURT_TX"], "Texas Court Attachments", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Thẻ lăn dấu vân tay", "Fingerprint Card", ["US_COURT_TX"], "FBI Applicant Card", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Lý do lăn dấu vân tay: ĐỔI TÊN", "Reason Fingerprinted: NAME CHANGE", ["US_COURT_TX"], "FBI Applicant Card", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Số An sinh Xã hội", "Social Security Number", ["US_COURT_TX"], "US SSN", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Chữ ký của Viên chức lấy dấu vân tay", "Signature of Official Taking Fingerprints", ["US_COURT_TX"], "FBI Applicant Card", "en->vi", "session_verified", "", "session:texas_name_change"),
        ("Bốn ngón tay trái / phải lăn đồng thời", "Left / Right Four Fingers Taken Simultaneously", ["US_COURT_TX"], "FBI Applicant Card", "en->vi", "session_verified", "", "session:texas_name_change"),
        # Medical / Health Facilities
        ("Trạm y tế xã", "Commune Health Station", ["HEALTH_FACILITY", "BC", "TLKS"], "Chuẩn Bộ Y tế (TT 33/2015 & 43/2025/TT-BYT)", "bidirectional", "session_verified", "Tuyến y tế cơ sở xã/phường; phân biệt với Trung tâm Y tế (Health Center)", "session:medical_research"),
        ("Trạm y tế xã Tam Phú", "Tam Phu Commune Health Station", ["HEALTH_FACILITY", "BC"], "Chuẩn Nơi sinh Hộ tịch + Bộ Y tế", "bidirectional", "session_verified", "Trật tự từ chuẩn: [Tên xã] Commune Health Station", "session:medical_research"),
        ("Bệnh viện Đa khoa", "General Hospital", ["HEALTH_FACILITY", "BC", "GKSDĐ"], "Theo mẫu Vạn Hạnh / Cái Nước trong corpus", "vi->en", "corpus", "VD: Van Hanh General Hospital, Cai Nuoc District General Hospital", "corpus:civil_status"),
    ]
    for vi, en, dts, fv, dori, st, nt, src in us_med:
        packs["us_legal_and_medical"].append(
            make_entry(used_ids, "usmed", vi, en, dts, fv, dori, st, nt, src)
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--md", required=True, help="Path to translation_algorithm.md")
    parser.add_argument("--out-dir", required=True, help="Path to lexiseal/db")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    packs_dir = out_dir / "packs"
    packs_dir.mkdir(parents=True, exist_ok=True)

    packs = {pid: [] for pid, _, _ in PACK_META}
    used_ids = set()

    parse_md_sections(Path(args.md), packs, used_ids)
    add_curated_entries(packs, used_ids)

    manifest_packs = []
    for pid, pname, pdesc in PACK_META:
        entries = packs[pid]
        doc_types = sorted({dt for e in entries for dt in e["doc_types"]})
        pack_obj = {
            "pack_id": pid,
            "name": nfc(pname),
            "entries": entries,
        }
        pack_path = packs_dir / f"{pid}.json"
        pack_path.write_text(json.dumps(pack_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest_packs.append({
            "id": pid,
            "name": nfc(pname),
            "description": nfc(pdesc),
            "file": f"packs/{pid}.json",
            "doc_types": doc_types,
        })

    manifest = {
        "schema_version": "1.0",
        "packs": manifest_packs,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    total = sum(len(v) for v in packs.values())
    print(f"Built {len(manifest_packs)} packs with {total} total entries in {out_dir}")


if __name__ == "__main__":
    main()
