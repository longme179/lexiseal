#!/usr/bin/env python3
"""Validate db/ and build static web_dist/ bundle for Vercel / static hosting."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
WEB_DIST = ROOT_DIR / "web_dist"


def main() -> int:
    validate_script = ROOT_DIR / "scripts" / "validate_db.py"
    db_dir = ROOT_DIR / "db"
    res = subprocess.run([sys.executable, str(validate_script), str(db_dir)], check=False)
    if res.returncode != 0:
        return res.returncode

    if WEB_DIST.exists():
        shutil.rmtree(WEB_DIST)
    WEB_DIST.mkdir(parents=True, exist_ok=True)

    shutil.copy2(ROOT_DIR / "static" / "index.html", WEB_DIST / "index.html")
    (WEB_DIST / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT_DIR / "assets" / "logo.svg", WEB_DIST / "assets" / "logo.svg")
    fonts_dir = ROOT_DIR / "assets" / "fonts"
    if fonts_dir.is_dir():
        shutil.copytree(fonts_dir, WEB_DIST / "assets" / "fonts")

    (WEB_DIST / "db" / "packs").mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_dir / "manifest.json", WEB_DIST / "db" / "manifest.json")
    for pack_file in sorted((db_dir / "packs").glob("*.json")):
        if pack_file.name.startswith(".tmp_"):
            continue
        shutil.copy2(pack_file, WEB_DIST / "db" / "packs" / pack_file.name)
    print(f"Built static web bundle at {WEB_DIST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
