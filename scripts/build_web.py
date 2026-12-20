#!/usr/bin/env python3
"""Validate db/ and build static web_dist/ bundle for Vercel / static hosting."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
WEB_DIST = ROOT_DIR / "web_dist"


def resolve_deploy_version() -> str:
    version_file = ROOT_DIR / "VERSION"
    ver = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "dev"
    sha = (os.environ.get("VERCEL_GIT_COMMIT_SHA") or os.environ.get("GITHUB_SHA") or "").strip()[:7]
    if not sha:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            sha = res.stdout.strip()[:7]
    return f"{ver} · {sha}" if sha else ver


def main() -> int:
    validate_script = ROOT_DIR / "scripts" / "validate_db.py"
    db_dir = ROOT_DIR / "db"
    res = subprocess.run([sys.executable, str(validate_script), str(db_dir)], check=False)
    if res.returncode != 0:
        return res.returncode

    if WEB_DIST.exists():
        shutil.rmtree(WEB_DIST)
    WEB_DIST.mkdir(parents=True, exist_ok=True)

    index_html = (ROOT_DIR / "static" / "index.html").read_text(encoding="utf-8")
    deploy_version = resolve_deploy_version()
    injected_meta = (
        '  <meta name="lexiseal-runtime" content="static" />\n'
        f'  <meta name="lexiseal-version" content="{deploy_version}" />\n'
    )
    if 'name="lexiseal-runtime"' not in index_html:
        index_html = index_html.replace("</head>", f"{injected_meta}</head>", 1)
    (WEB_DIST / "index.html").write_text(index_html, encoding="utf-8")

    (WEB_DIST / "static").mkdir(parents=True, exist_ok=True)
    for asset_name in ("styles.css", "app.js"):
        asset_src = ROOT_DIR / "static" / asset_name
        if asset_src.is_file():
            shutil.copy2(asset_src, WEB_DIST / "static" / asset_name)
    (WEB_DIST / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT_DIR / "assets" / "logo.svg", WEB_DIST / "assets" / "logo.svg")
    og_preview = ROOT_DIR / "assets" / "og-preview.jpg"
    if og_preview.is_file():
        shutil.copy2(og_preview, WEB_DIST / "og-preview.jpg")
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
