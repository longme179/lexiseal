#!/usr/bin/env python3
"""Backfill doc_year/form_code and merge Folders 1-4 verified entries into db/."""

import json
import re
import unicodedata
from pathlib import Path

DB_DIR = Path("/home/kimhoanglong/.gemini/antigravity/scratch/lexiseal/db")
PACKS_DIR = DB_DIR / "packs"


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s.strip())


def slugify(text: str) -> str:
    s = text.replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s.lower()).strip("-")
    return s[:48] or "item"


def infer_provenance(pack_id: str, entry: dict) -> tuple[str, str]:
    fv = entry.get("form_variant", "")
    dts = set(entry.get("doc_types", []))
    notes = entry.get("notes", "")

    if pack_id == "birth_certificates":
        if "TP/HT 3" in fv or "1993" in fv:
            return "1993", "Mẫu TP/HT 3"
        if "BTP/HT-2006-KS.1" in fv and "2008" in fv:
            return "2008", "Mẫu BTP/HT-2006-KS.1"
        if "BTP/HT-2006-KS.1.a" in fv:
            return "2006", "Mẫu BTP/HT-2006-KS.1.a"
        if "TLKS" in dts:
            return "2020", "Mẫu TLKS-BS"
        if "GKSDĐ" in dts or "2026" in fv:
            return "2026", "Mẫu GKS (Định danh 2026)"
        return "2020", "Mẫu GKS"

    if pack_id == "marriage_certificates":
        if "TP/HT6" in fv or "1997" in fv:
            return "1997", "Mẫu TP/HT6"
        return "2018", "Mẫu TP/HT-2010-KH.2"

    if pack_id == "civil_status_corrections":
        if "QDCC" in dts:
            return "2015", "Mẫu QĐCC"
        return "2020", "Mẫu TLCCHT"

    if pack_id == "police_checks":
        return "2026", "Mẫu LLTP2 (TT 101/2026/TT-BCA)"

    if pack_id == "education_military_finance_land":
        if "GBCO" in dts:
            return "2025", "Mẫu số 01-TT / TT 200/2014/TT-BTC"
        if "QSDĐ" in dts:
            return "2026", "Mẫu 01-SCT/BS"
        if "BANG" in dts:
            return "2015", "Bằng THPT (GDTX)"
        if "QDXN" in dts:
            return "2015", "QĐ Xuất ngũ"
        if "BTT" in dts:
            return "2026", "Bản tường trình"

    if pack_id == "us_legal_and_medical":
        if "US_MARRIAGE_MD" in dts:
            return "2021", "MD Circuit Court Marriage Record"
        if "US_MARRIAGE_UT" in dts:
            return "2020", "UT Marriage License & Certificate"
        if "US_COURT_TX" in dts:
            return "2011", "TX PL Feb 2007 / FBI FD-258"
        if "HEALTH_FACILITY" in dts:
            if "TT 33/2015" in fv or "TT 33/2015" in notes:
                return "2025", "TT 33/2015/TT-BYT & TT 43/2025/TT-BYT"
            return "2020", "Mẫu Nơi sinh (Bệnh viện)"
    return "", ""


def make_entry(used_ids: set, prefix: str, vi: str, en: str, doc_types: list,
               doc_year: str, form_code: str, form_variant: str,
               direction_origin: str, status: str, notes: str, source: str) -> dict:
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
        "doc_year": nfc(doc_year),
        "form_code": nfc(form_code),
        "form_variant": nfc(form_variant),
        "direction_origin": direction_origin,
        "status": status,
        "notes": nfc(notes),
        "source": nfc(source),
    }


def main():
    manifest = json.loads((DB_DIR / "manifest.json").read_text(encoding="utf-8"))
    used_ids = set()
    packs_data = {}

    for pmeta in manifest["packs"]:
        pid = pmeta["id"]
        pfile = DB_DIR / pmeta["file"]
        pdata = json.loads(pfile.read_text(encoding="utf-8"))
        for e in pdata["entries"]:
            used_ids.add(e["id"])
            dy, fc = infer_provenance(pid, e)
            if not e.get("doc_year"):
                e["doc_year"] = nfc(dy)
            if not e.get("form_code"):
                e["form_code"] = nfc(fc)
        packs_data[pid] = pdata

    # Helper to append if (vi_lower, en_lower) not already in pack
    def add_unique(pid: str, prefix: str, items: list):
        pdata = packs_data[pid]
        existing = {(e["vi"].lower(), e["en"].lower()) for e in pdata["entries"]}
        added = 0
        for vi, en, dts, dy, fc, fv, notes, src in items:
            if (nfc(vi).lower(), nfc(en).lower()) in existing:
                continue
            existing.add((nfc(vi).lower(), nfc(en).lower()))
            pdata["entries"].append(
                make_entry(used_ids, prefix, vi, en, dts, dy, fc, fv, "vi->en", "verified_sample", notes, src)
            )
            added += 1
        return added

    # 1. New pack: cards_and_certificates (Folder 1)
    cards_entries = []
    cards_items = [
        # GCN (2026)
        ("GIẤY CHỨNG NHẬN", "CERTIFICATE", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Tiêu đề Giấy chứng nhận học sinh Trường Trung học Thực hành Sài Gòn (2026, Số 12/GCN-THSG).", "sample:gcn_hs_2026"),
        ("Trường Trung học Thực hành Sài Gòn", "Saigon Practical High School", ["GCN", "THE_HS"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận & Thẻ học sinh (2026)", "Tên trường trực thuộc Đại học Sài Gòn trên Giấy chứng nhận & Thẻ học sinh (2026).", "sample:gcn_hs_2026"),
        ("Ban giám hiệu", "The School Administration", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Chủ thể xác nhận trên Giấy chứng nhận học sinh (2026, Số 12/GCN-THSG).", "sample:gcn_hs_2026"),
        ("Học sinh:", "Student:", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Nhãn trường thông tin học sinh trên Giấy chứng nhận (2026).", "sample:gcn_hs_2026"),
        ("Là học sinh lớp:", "Class:", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Nhãn lớp học trên Giấy chứng nhận học sinh (2026).", "sample:gcn_hs_2026"),
        ("Năm học:", "Academic Year:", ["GCN", "THE_HS"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận & Thẻ học sinh (2026)", "Nhãn năm học trên Giấy chứng nhận và Thẻ học sinh (2026).", "sample:gcn_hs_2026"),
        ("Lý do xin cấp:", "Purpose of Issuance:", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Nhãn lý do xin cấp trên Giấy chứng nhận học sinh (2026).", "sample:gcn_hs_2026"),
        ("Bổ sung hồ sơ xin visa du lịch ở Canada.", "To supplement the application documents for a Canadian tourist visa.", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Cụm lý do xin cấp visa du lịch trên Giấy chứng nhận học sinh (2026).", "sample:gcn_hs_2026"),
        ("PHÓ HIỆU TRƯỞNG", "VICE – PRINCIPAL", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Chức danh người ký Giấy chứng nhận học sinh (2026).", "sample:gcn_hs_2026"),
        ("Giấy chứng nhận này có giá trị:", "This certificate is valid", ["GCN"], "2026", "Số 12/GCN-THSG", "Giấy chứng nhận học sinh (2026)", "Dòng thời hạn hiệu lực trên Giấy chứng nhận học sinh (2026).", "sample:gcn_hs_2026"),
        # THE_HS (2026)
        ("THẺ HỌC SINH", "STUDENT CARD", ["THE_HS"], "2026", "Thẻ học sinh THSG (2026)", "Thẻ học sinh (2026)", "Tiêu đề Thẻ học sinh Trường Trung học Thực hành Sài Gòn (2026).", "sample:the_hs_2026"),
        ("Họ tên học sinh:", "FULL NAME:", ["THE_HS"], "2026", "Thẻ học sinh THSG (2026)", "Thẻ học sinh (2026)", "Nhãn họ tên học sinh trên Thẻ học sinh (2026).", "sample:the_hs_2026"),
        ("Hiệu trưởng", "PRINCIPAL", ["THE_HS"], "2026", "Thẻ học sinh THSG (2026)", "Thẻ học sinh (2026)", "Chức danh người ký trên Thẻ học sinh (2026).", "sample:the_hs_2026"),
        # BHYT (2019)
        ("BẢO HIỂM XÃ HỘI VIỆT NAM", "VIETNAM SOCIAL SECURITY", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Cơ quan phát hành Thẻ Bảo hiểm Y tế (2019).", "sample:bhyt_2019"),
        ("THẺ BẢO HIỂM Y TẾ", "HEALTH INSURANCE CARD", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Tiêu đề Thẻ Bảo hiểm Y tế (2019).", "sample:bhyt_2019"),
        ("Mã số:", "No.:", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Nhãn mã số thẻ BHYT (2019).", "sample:bhyt_2019"),
        ("Nơi ĐK KCB BĐ:", "Place of first examination & treatment registration:", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Nơi đăng ký khám chữa bệnh ban đầu trên Thẻ BHYT (2019).", "sample:bhyt_2019"),
        ("Mã:", "Code:", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Mã cơ sở khám chữa bệnh ban đầu trên Thẻ BHYT (2019).", "sample:bhyt_2019"),
        ("Giá trị sử dụng: từ ngày", "Valid from:", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Thời hạn bắt đầu hiệu lực của Thẻ BHYT (2019).", "sample:bhyt_2019"),
        ("Thời điểm đủ 05 năm liên tục: từ", "Time of enough 05 consecutive years: from", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Mốc thời gian tham gia BHYT đủ 5 năm liên tục (2019).", "sample:bhyt_2019"),
        ("GIÁM ĐỐC BHXH TP HỒ CHÍ MINH", "DIRECTOR OF THE SOCIAL SECURITY AGENCY OF HO CHI MINH CITY", ["BHYT"], "2019", "Thẻ BHYT (BHXH VN)", "Thẻ Bảo hiểm Y tế (2019)", "Chức danh người ký cấp Thẻ BHYT TP.HCM (2019).", "sample:bhyt_2019"),
    ]
    for vi, en, dts, dy, fc, fv, notes, src in cards_items:
        cards_entries.append(
            make_entry(used_ids, "card", vi, en, dts, dy, fc, fv, "vi->en", "verified_sample", notes, src)
        )
    packs_data["cards_and_certificates"] = {
        "pack_id": "cards_and_certificates",
        "name": "Thẻ & Giấy chứng nhận (BHYT, Học sinh)",
        "entries": cards_entries,
    }

    # 2. Add Folder 2 (TLKH + Birth Certificates 2022/2026) & Folder 4 (Birth Cert 1994/2025)
    bc_new = [
        ("Sao từ Cơ sở dữ liệu hộ tịch điện tử", "Copied from the Electronic Civil Status Database", ["BC", "GKSDĐ"], "2026", "GKS-BS / TT 04/2020/TT-BTP", "Giấy khai sinh (Bản sao điện tử 2026)", "Căn cứ cấp bản sao từ Cơ sở dữ liệu hộ tịch điện tử (Thông tư 04/2020/TT-BTP, mẫu 2026).", "sample:gks_bs_2026"),
        ("Ghi theo số trong Sổ đăng ký khai sinh.", "Enter the number recorded in the Birth Registration Book.", ["BC"], "2026", "GKS-BS / TT 04/2020/TT-BTP", "Giấy khai sinh (Bản sao 2026)", "Chú thích (1) mặt sau Giấy khai sinh bản sao (2026).", "sample:gks_bs_2026"),
        ("Ghi tên cơ quan cấp bản sao Giấy khai sinh.", "Enter the name of the authority issuing the copy of the Birth Certificate.", ["BC"], "2026", "GKS-BS / TT 04/2020/TT-BTP", "Giấy khai sinh (Bản sao 2026)", "Chú thích (2) mặt sau Giấy khai sinh bản sao (2026).", "sample:gks_bs_2026"),
        ("Ghi theo số trong Sổ theo dõi việc cấp bản sao của cơ quan cấp bản sao Trích lục hộ tịch.", "Enter the number recorded in the Register for Monitoring the Issuance of Copies maintained by the authority issuing the Extract of Civil Status Records.", ["BC"], "2026", "GKS-BS / TT 04/2020/TT-BTP", "Giấy khai sinh (Bản sao 2026)", "Chú thích (3) mặt sau Giấy khai sinh bản sao (2026).", "sample:gks_bs_2026"),
        ("Tuỳ theo cách thức thực hiện, ghi rõ căn cứ cấp bản sao từ: “Sổ đăng ký khai sinh” hoặc “Cơ sở dữ liệu hộ tịch điện tử”.", "Depending on the method used, specify the source from which the copy is issued: the “Birth Registration Book” or the “Electronic Civil Status Database”.", ["BC"], "2026", "GKS-BS / TT 04/2020/TT-BTP", "Giấy khai sinh (Bản sao 2026)", "Chú thích (4) mặt sau Giấy khai sinh bản sao (2026).", "sample:gks_bs_2026"),
        ("Bệnh viện nhân dân Gia Định", "Gia Dinh People's Hospital", ["BC", "HEALTH_FACILITY"], "2026", "GKS-BS / TT 04/2020/TT-BTP", "Giấy khai sinh (Bản sao 2026)", "Tên bệnh viện trong mục Nơi sinh trên Giấy khai sinh bản sao (2026).", "sample:gks_bs_2026"),
        ("Bệnh viện Từ Dũ", "Tu Du Hospital", ["BC", "HEALTH_FACILITY"], "2022", "GKS-BS (2015/2022)", "Giấy khai sinh (Bản sao 2022)", "Tên bệnh viện trong mục Nơi sinh trên Giấy khai sinh bản sao (đăng ký 2015, sao 2022).", "sample:gks_bs_2022"),
        ("KT. CHỦ TỊCH", "PP. CHAIRPERSON", ["BC", "TLKH"], "2026", "GKS-BS / TLKH-BS", "Giấy khai sinh & Trích lục kết hôn (2026)", "Ký thay Chủ tịch trên bản sao Giấy khai sinh và Trích lục kết hôn (2026).", "sample:gks_bs_2026"),
        ("Ghi bằng chữ:", "Written in words:", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Biến thể cụm ngày sinh bằng chữ trên Giấy khai sinh bản sao (1994/2025).", "sample:gks_dung"),
        ("Nơi cư trú:", "Residence place:", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Nhãn nơi cư trú của cha/mẹ trên Giấy khai sinh bản sao (1994/2025).", "sample:gks_dung"),
        ("Đã chết", "Deceased", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Ghi chú tình trạng trong mục nơi cư trú của cha trên Giấy khai sinh bản sao (1994/2025).", "sample:gks_dung"),
        ("NGƯỜI KÝ GIẤY KHAI SINH", "THE BIRTH CERTIFICATE IS SIGNED BY", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Tiêu đề người ký bản chính trên Giấy khai sinh bản sao (1994/2025).", "sample:gks_dung"),
        ("NGƯỜI KÝ", "SIGNATORY", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Tiêu đề người ký cấp bản sao trên Giấy khai sinh bản sao (1994/2025).", "sample:gks_dung"),
        ("TUQ. CHỦ TỊCH", "PP. CHAIRPERSON", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Thừa ủy quyền Chủ tịch trên Giấy khai sinh bản sao (1994/2025).", "sample:gks_dung"),
        ("TRƯỞNG PHÒNG TƯ PHÁP", "HEAD OF JUSTICE DIVISION", ["BC"], "2025", "038/1994 / 21/GKS-BS", "Giấy khai sinh (Bản sao 1994, sao 2025)", "Chức danh Trưởng phòng Tư pháp ký cấp bản sao Giấy khai sinh (1994/2025).", "sample:gks_dung"),
    ]
    add_unique("birth_certificates", "bc2", bc_new)

    tlkh_new = [
        ("TRÍCH LỤC KẾT HÔN", "EXTRACT OF MARRIAGE CERTIFICATE", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Tiêu đề Trích lục kết hôn bản sao (Thông tư 04/2020/TT-BTP, mẫu 2026).", "sample:tlkh_2026"),
        ("Họ, chữ đệm, tên vợ:", "Surname, middle name, first name of the Wife:", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Nhãn họ tên vợ trên Trích lục kết hôn (2026).", "sample:tlkh_2026"),
        ("Họ, chữ đệm, tên chồng:", "Surname, middle name, first name of the Husband:", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Nhãn họ tên chồng trên Trích lục kết hôn (2026).", "sample:tlkh_2026"),
        ("Nơi cư trú:", "Residence place:", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Nhãn nơi cư trú trên Trích lục kết hôn (2026).", "sample:tlkh_2026"),
        ("Đăng ký kết hôn tại:", "Place of marriage registration:", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Nhãn nơi đăng ký kết hôn trên Trích lục kết hôn (2026).", "sample:tlkh_2026"),
        ("Thực hiện trích lục từ: Cơ sở dữ liệu hộ tịch điện tử", "The extract is made from: the Electronic Civil Status Database", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Ghi chú nguồn trích lục từ CSDL hộ tịch điện tử (2026).", "sample:tlkh_2026"),
        ("NGƯỜI KÝ TRÍCH LỤC", "THE EXTRACT IS SIGNED BY", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Tiêu đề khối chữ ký trên Trích lục kết hôn (2026).", "sample:tlkh_2026"),
        ("(Ký, ghi rõ họ, chữ đệm, tên, chức vụ, đóng dấu)", "(Signature, surname, middle name, first name, position, and seal)", ["TLKH"], "2026", "TLKH-BS / TT 04/2020/TT-BTP", "Trích lục kết hôn (Bản sao 2026)", "Hướng dẫn ký và đóng dấu trên Trích lục kết hôn (2026).", "sample:tlkh_2026"),
    ]
    add_unique("marriage_certificates", "tlkh", tlkh_new)

    # 3. Folder 3 (GBCO 2025-2026)
    gbco_new = [
        ("((Ban hành kèm theo Thông tư số 200/2014/TT-BTC ngày 22/12/2014 của Bộ Tài chính))", "((Promulgated under Circular No. 200/2014/TT-BTC dated December 22nd, 2014 by the Ministry of Finance))", ["GBCO"], "2014", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Dòng căn cứ pháp lý ban hành Giấy báo có Mẫu 01-TT (TT 200/2014/TT-BTC, dùng trên mẫu 2025–2026).", "sample:gbco_2025_2026"),
        ("Nợ:", "Debit:", ["GBCO"], "2026", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Nhãn tài khoản Nợ kế toán trên Giấy báo có Mẫu 01-TT (2025–2026).", "sample:gbco_2025_2026"),
        ("Có:", "Credit:", ["GBCO"], "2026", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Nhãn tài khoản Có kế toán trên Giấy báo có Mẫu 01-TT (2025–2026).", "sample:gbco_2025_2026"),
        ("Số tiền:", "Paid amount:", ["GBCO"], "2026", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Nhãn số tiền thanh toán trên Giấy báo có Mẫu 01-TT (2025–2026).", "sample:gbco_2025_2026"),
        ("(Viết bằng chữ):", "(Written in words):", ["GBCO"], "2026", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Nhãn số tiền viết bằng chữ trên Giấy báo có Mẫu 01-TT (2025–2026).", "sample:gbco_2025_2026"),
        ("Bổ sung phí dịch vụ đợt 1", "Supplementary payment for the first installment of the service fee", ["GBCO"], "2025", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Lý do nộp bổ sung phí dịch vụ đợt 1 trên GBCO-00006 (2025).", "sample:gbco_2025_2026"),
        ("Phí dịch vụ đợt 2", "Second installment of the service fee", ["GBCO"], "2026", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Lý do nộp phí dịch vụ đợt 2 trên GBCO-00111 (2026).", "sample:gbco_2025_2026"),
        ("Phí dịch vụ đợt 3", "Third installment of the service fee", ["GBCO"], "2026", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Lý do nộp phí dịch vụ đợt 3 trên GBCO-00053 (2026).", "sample:gbco_2025_2026"),
        ("Thẩm định hồ sơ", "Document review", ["GBCO"], "2025", "Mẫu số 01-TT / TT 200/2014/TT-BTC", "Giấy báo có (Mẫu số 01-TT, TT 200/2014/TT-BTC)", "Lý do nộp phí thẩm định hồ sơ trên GBCO-00181 (2025).", "sample:gbco_2025_2026"),
    ]
    add_unique("education_military_finance_land", "gbco2", gbco_new)

    # Write all packs + update manifest.json
    new_manifest_packs = []
    pack_order = [p["id"] for p in manifest["packs"]] + ["cards_and_certificates"]
    meta_by_id = {p["id"]: p for p in manifest["packs"]}
    meta_by_id["cards_and_certificates"] = {
        "id": "cards_and_certificates",
        "name": "Thẻ & Giấy chứng nhận (BHYT, Học sinh)",
        "description": "Thẻ Bảo hiểm Y tế (BHYT), Thẻ học sinh (THE_HS) và Giấy chứng nhận học sinh (GCN).",
        "file": "packs/cards_and_certificates.json",
        "doc_types": [],
    }

    total_entries = 0
    for pid in pack_order:
        pdata = packs_data[pid]
        pfile = DB_DIR / meta_by_id[pid]["file"]
        pfile.write_text(json.dumps(pdata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        dts = sorted({dt for e in pdata["entries"] for dt in e["doc_types"]})
        meta_by_id[pid]["doc_types"] = dts
        new_manifest_packs.append(meta_by_id[pid])
        total_entries += len(pdata["entries"])
        print(f"Pack {pid}: {len(pdata['entries'])} entries")

    manifest["packs"] = new_manifest_packs
    (DB_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Total: {len(new_manifest_packs)} packs, {total_entries} entries.")


if __name__ == "__main__":
    main()
