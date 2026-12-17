#!/usr/bin/env python3
"""Zero-dependency DOCX full-container text extractor for AI termbase audits.

Reads ALL text containers inside a .docx file (or directory of .docx files) so AI agents
never miss stamps, form codes, or legal clauses hidden in headers, footers, footnotes,
nested tables, or floating textboxes (w:txbxContent).

Usage:
  python3 scripts/extract_docx_text.py /path/to/file.docx
  python3 scripts/extract_docx_text.py /path/to/folder --out /tmp/dump.md
"""

from __future__ import annotations

import argparse
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W_P = f"{{{W_NS}}}p"
W_T = f"{{{W_NS}}}t"
W_TAB = f"{{{W_NS}}}tab"
W_BR = f"{{{W_NS}}}br"
W_TBL = f"{{{W_NS}}}tbl"
W_TR = f"{{{W_NS}}}tr"
W_TC = f"{{{W_NS}}}tc"
W_TXBX = f"{{{W_NS}}}txbxContent"


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _para_text(p_elem: ET.Element, skip_txbx: bool = True) -> str:
    """Extract paragraph text cleanly while avoiding double-counting nested textboxes."""
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        if skip_txbx and node.tag == W_TXBX:
            return
        if node.tag == W_T and node.text:
            parts.append(node.text)
        elif node.tag == W_TAB:
            parts.append("\t")
        elif node.tag == W_BR:
            parts.append("\n")
        for child in node:
            walk(child)

    walk(p_elem)
    raw = "".join(parts)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    return _nfc("\n".join(line for line in lines if line))


def _extract_container_lines(container: ET.Element, skip_txbx: bool = True) -> list[str]:
    out: list[str] = []
    for child in container:
        if child.tag == W_P:
            txt = _para_text(child, skip_txbx=skip_txbx)
            if txt:
                out.append(txt)
        elif child.tag == W_TBL:
            out.extend(_extract_table_lines(child, skip_txbx=skip_txbx))
    return out


def _extract_table_lines(tbl: ET.Element, skip_txbx: bool = True) -> list[str]:
    rows_out: list[str] = []
    for tr in tbl.findall(W_TR):
        cells: list[str] = []
        for tc in tr.findall(W_TC):
            cell_lines = _extract_container_lines(tc, skip_txbx=skip_txbx)
            cell_txt = " / ".join(line.replace("\n", " ") for line in cell_lines if line)
            cells.append(cell_txt)
        if any(cells):
            rows_out.append("| " + " | ".join(cells) + " |")
    return rows_out


def _extract_xml_part(xml_bytes: bytes) -> tuple[list[str], list[str]]:
    """Return (main_lines, textbox_lines) for a WordprocessingML XML part."""
    root = ET.fromstring(xml_bytes)
    body = root.find(f"{{{W_NS}}}body")
    main_container = body if body is not None else root
    main_lines = _extract_container_lines(main_container, skip_txbx=True)

    if not main_lines:
        for child in root:
            if child.tag.endswith(("}footnote", "}endnote")):
                fn_lines = _extract_container_lines(child, skip_txbx=True)
                main_lines.extend(fn_lines)

    txbx_lines: list[str] = []
    for txbx in root.iter(W_TXBX):
        lines = _extract_container_lines(txbx, skip_txbx=False)
        if lines:
            txbx_lines.append(" / ".join(line.replace("\n", " ") for line in lines))

    return main_lines, txbx_lines


def extract_docx(docx_path: Path) -> dict[str, list[str]]:
    """Extract all text sections from a single .docx file."""
    sections: dict[str, list[str]] = {
        "headers": [],
        "body": [],
        "footers": [],
        "footnotes": [],
        "textboxes": [],
    }
    with zipfile.ZipFile(docx_path, "r") as zf:
        names = sorted(zf.namelist())
        part_groups = [
            ("headers", [n for n in names if n.startswith("word/header") and n.endswith(".xml")]),
            ("body", ["word/document.xml"] if "word/document.xml" in names else []),
            ("footers", [n for n in names if n.startswith("word/footer") and n.endswith(".xml")]),
            (
                "footnotes",
                [n for n in ("word/footnotes.xml", "word/endnotes.xml") if n in names],
            ),
        ]
        for section_key, part_names in part_groups:
            for pname in part_names:
                main_lines, txbx_lines = _extract_xml_part(zf.read(pname))
                sections[section_key].extend(main_lines)
                sections["textboxes"].extend(txbx_lines)
    return sections


def format_docx_markdown(docx_path: Path, sections: dict[str, list[str]]) -> str:
    lines = [f"# File: {docx_path.name}", ""]
    labels = [
        ("headers", "Headers (word/header*.xml)"),
        ("body", "Body & Tables (word/document.xml)"),
        ("textboxes", "Floating Textboxes & Stamps (w:txbxContent)"),
        ("footnotes", "Footnotes & Endnotes"),
        ("footers", "Footers (word/footer*.xml)"),
    ]
    for key, title in labels:
        items = sections.get(key) or []
        if not items:
            continue
        lines.append(f"## {title}")
        for item in items:
            lines.append(item)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract full DOCX text (body, tables, headers, footers, footnotes, textboxes)")
    parser.add_argument("target", type=Path, help="Path to a .docx file or a directory containing .docx files")
    parser.add_argument("--out", type=Path, default=None, help="Optional output markdown file path (prints to stdout if omitted)")
    args = parser.parse_args(argv)

    if args.target.is_file():
        files = [args.target]
    elif args.target.is_dir():
        files = sorted(p for p in args.target.rglob("*.docx") if not p.name.startswith("~$"))
    else:
        print(f"ERROR: path not found: {args.target}", file=sys.stderr)
        return 1

    if not files:
        print(f"No .docx files found under {args.target}", file=sys.stderr)
        return 1

    chunks = [format_docx_markdown(fp, extract_docx(fp)) for fp in files]
    output = "\n---\n\n".join(chunks)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8")
        print(f"Extracted {len(files)} .docx file(s) -> {args.out}")
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
