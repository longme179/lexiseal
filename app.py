#!/usr/bin/env python3
"""LexiSeal Bilingual Legal & Civil Status Dictionary — zero-dependency Python 3 server & store."""

from __future__ import annotations

import argparse
import copy
import csv
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

ORIGIN_REPO_DEFAULT = "repo_default"
ORIGIN_USER = "user"
DEFAULT_USER_PACK_ID = "user_custom"
DEFAULT_USER_PACK_NAME = "Mục từ người dùng (User Custom)"

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
ASSETS_DIR = APP_DIR / "assets"
DEFAULT_DB_DIR = APP_DIR / "db"

PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ENTRY_ID_RE = re.compile(r"^[^\s/\\]{1,128}$")

VALID_DIRECTIONS = ("vi->en", "en->vi", "bidirectional")
DIRECTION_ALIASES = {"vi-en": "vi->en", "en-vi": "en->vi"}
VALID_STATUSES = ("definitive", "verified_sample", "session_verified", "corpus")
STATUS_RANK = {
    "definitive": 4,
    "verified_sample": 3,
    "session_verified": 2,
    "corpus": 1,
}

CSV_COLUMNS = [
    "id",
    "pack_id",
    "vi",
    "en",
    "doc_types",
    "tags",
    "form_variant",
    "doc_year",
    "form_code",
    "direction_origin",
    "status",
    "notes",
    "source",
]

WINDOWS_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

ZERO_WIDTH_TRANS = str.maketrans("", "", "\u200b\u200c\u200d\ufeff")
TYPOGRAPHY_TRANS = str.maketrans({
    "\u2013": "-",
    "\u2014": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u00a0": " ",
})
PUNCT_CLEAN_TRANS = str.maketrans({ch: " " for ch in "()[]:.,;!?\"'-/"})

MAX_BODY_BYTES = 10 * 1024 * 1024  # 10 MB


def nfc(text: Any) -> str:
    """Normalize any value to a trimmed UTF-8 NFC string (stripping zero-width chars)."""
    if text is None:
        return ""
    cleaned = str(text).translate(ZERO_WIDTH_TRANS)
    return unicodedata.normalize("NFC", cleaned).strip()


def fold_text(text: str) -> str:
    """Normalize typography and fold Vietnamese/Unicode text to lowercase ASCII."""
    if not text:
        return ""
    replaced = (
        text.translate(ZERO_WIDTH_TRANS)
        .translate(TYPOGRAPHY_TRANS)
        .replace("đ", "d")
        .replace("Đ", "D")
    )
    nfd = unicodedata.normalize("NFD", replaced)
    stripped = "".join(ch for ch in nfd if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())


def clean_fold(folded: str) -> str:
    """Strip wrapping/separator punctuation from folded text."""
    if not folded:
        return ""
    return " ".join(folded.translate(PUNCT_CLEAN_TRANS).split())


def tokenize(folded: str) -> list[str]:
    """Split folded text into alphanumeric word tokens."""
    return re.findall(r"[a-z0-9]+", folded)


def has_vietnamese_diacritics(text: str) -> bool:
    """Return True if text contains đ/Đ or combining diacritics."""
    if "đ" in text or "Đ" in text:
        return True
    nfd = unicodedata.normalize("NFD", text)
    return any(unicodedata.combining(ch) for ch in nfd)


def slugify_id(prefix: str, text: str, existing_ids: set[str]) -> str:
    """Generate a unique slug ID from prefix and phrase text."""
    base_tokens = tokenize(fold_text(text))[:6]
    slug_body = "-".join(base_tokens) if base_tokens else "entry"
    candidate = f"{prefix}-{slug_body}"[:120]
    if candidate not in existing_ids:
        return candidate
    idx = 2
    while f"{candidate[:110]}-{idx}" in existing_ids:
        idx += 1
    return f"{candidate[:110]}-{idx}"


def normalize_doc_types(raw: Any) -> list[str]:
    """Normalize doc_types from list or pipe/comma string into deduplicated list."""
    if isinstance(raw, list):
        items = [nfc(x) for x in raw]
    elif isinstance(raw, str):
        sep = "|" if "|" in raw else ","
        items = [nfc(x) for x in raw.split(sep)]
    else:
        items = []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def normalize_tags(raw: Any) -> list[str]:
    """Normalize tags from list or pipe/comma string into deduplicated lowercase slugs."""
    if isinstance(raw, list):
        items = [str(x) for x in raw]
    elif isinstance(raw, str):
        sep = "|" if "|" in raw else ","
        items = raw.split(sep)
    else:
        items = []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        folded = fold_text(item)
        slug = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")
        if slug and slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out


def normalize_occurrences(raw: Any) -> list[dict[str, Any]]:
    """Normalize occurrences array for v2.0 entries."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for occ in raw:
        if not isinstance(occ, dict):
            continue
        st = nfc(occ.get("status")) or "corpus"
        if st not in VALID_STATUSES:
            raise ValidationError(f"Invalid occurrence status '{st}'.")
        norm = {
            "doc_types": normalize_doc_types(occ.get("doc_types")),
            "form_variant": nfc(occ.get("form_variant")),
            "form_code": nfc(occ.get("form_code")),
            "doc_year": nfc(occ.get("doc_year")),
            "status": st,
            "source": nfc(occ.get("source")),
            "notes": nfc(occ.get("notes")),
        }
        key = (
            tuple(norm["doc_types"]),
            norm["form_variant"],
            norm["form_code"],
            norm["doc_year"],
            norm["status"],
            norm["source"],
            norm["notes"],
        )
        if key not in seen:
            seen.add(key)
            out.append(norm)
    return out


def _build_search_index(entry: dict[str, Any]) -> dict[str, Any]:
    """Precompute folded, punctuation-clean, and tokenized fields for fast search."""
    vi_fold = fold_text(entry["vi"])
    en_fold = fold_text(entry["en"])
    vi_clean = clean_fold(vi_fold)
    en_clean = clean_fold(en_fold)
    return {
        "vi_fold": vi_fold,
        "en_fold": en_fold,
        "vi_clean": vi_clean,
        "en_clean": en_clean,
        "vi_nfc_lower": entry["vi"].lower(),
        "en_nfc_lower": entry["en"].lower(),
        "vi_tokens": set(tokenize(vi_clean)),
        "en_tokens": set(tokenize(en_clean)),
        "tags_set": set(entry.get("tags", [])),
        "doc_set": set(entry.get("doc_types", [])),
    }


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write JSON to path using temp file in same directory + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(path.parent),
            prefix=".tmp_",
            suffix=".json",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            json.dump(payload, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        attempts = 3 if sys.platform == "win32" else 1
        for attempt in range(attempts):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if attempt + 1 >= attempts:
                    raise
                time.sleep(0.015)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


class ValidationError(ValueError):
    """Raised when user input or DB schema validation fails."""


class NotFoundError(KeyError):
    """Raised when a requested entry or pack does not exist."""


class ConflictError(ValueError):
    """Raised when creating an entry with a duplicate ID."""


class DictStore:
    """Thread-safe modular pack dictionary store backed by db/manifest.json and db/packs/*.json."""

    def __init__(self, db_dir: Path, user_dir: Path | None = None) -> None:
        self.db_dir = db_dir.resolve()
        self.manifest_path = self.db_dir / "manifest.json"
        self.packs_dir = self.db_dir / "packs"
        self.user_dir = (user_dir.resolve() if user_dir is not None else (self.db_dir / "user-data").resolve())
        self.user_manifest_path = self.user_dir / "manifest.json"
        self.user_packs_dir = self.user_dir / "packs"
        self.overrides_path = self.user_dir / "overrides.json"
        self._lock = threading.RLock()
        self._repo_manifest: dict[str, Any] = {"schema_version": "1.0", "packs": []}
        self._user_manifest: dict[str, Any] = {"schema_version": "1.0", "packs": []}
        self._packs: dict[str, dict[str, Any]] = {}
        self._pack_origin: dict[str, str] = {}
        self._repo_pack_ids: set[str] = set()
        self._entries_by_id: dict[str, tuple[str, str, dict[str, Any]]] = {}
        self._disabled_defaults: set[str] = set()
        self._disabled_default_packs: set[str] = set()
        self.reload()

    def _validate_pack_id_in_dir(self, packs_dir: Path, pack_id: str) -> Path:
        pid = nfc(pack_id)
        if not PACK_ID_RE.match(pid):
            raise ValidationError(
                f"Invalid pack_id '{pack_id}'. Must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
            )
        base = pid.removesuffix(".json").lower()
        if base in ("all", "user"):
            raise ValidationError(f"Invalid pack_id '{pack_id}': reserved bundle selector.")
        if base in WINDOWS_RESERVED_NAMES:
            raise ValidationError(f"Invalid pack_id '{pack_id}': reserved OS filename.")
        candidate = (packs_dir / f"{pid}.json").resolve()
        if not candidate.is_relative_to(packs_dir.resolve()):
            raise ValidationError(f"Unsafe pack path for '{pack_id}'.")
        return candidate

    def validate_pack_id(self, pack_id: str) -> Path:
        """Validate pack_id format and ensure resolved path stays inside packs_dir."""
        return self._validate_pack_id_in_dir(self.packs_dir, pack_id)

    def _resolve_manifest_pack_file_in_dir(
        self, base_dir: Path, packs_dir: Path, pack_id: str, rel_file: str
    ) -> Path:
        self._validate_pack_id_in_dir(packs_dir, pack_id)
        rel = nfc(rel_file).replace("\\", "/")
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise ValidationError(f"Unsafe pack file path '{rel_file}'.")
        candidate = (base_dir / rel).resolve()
        if not candidate.is_relative_to(packs_dir.resolve()):
            raise ValidationError(f"Pack file '{rel_file}' escapes packs directory.")
        return candidate

    def _normalize_entry(self, raw: dict[str, Any], pack_id: str, existing_ids: set[str] | None = None) -> dict[str, Any]:
        """Validate and normalize a single dictionary entry to UTF-8 NFC."""
        vi = nfc(raw.get("vi"))
        en = nfc(raw.get("en"))
        if not vi:
            raise ValidationError("Field 'vi' must be non-empty.")
        if not en:
            raise ValidationError("Field 'en' must be non-empty.")

        entry_id = nfc(raw.get("id"))
        if not entry_id:
            if existing_ids is None:
                raise ValidationError("Field 'id' must be non-empty.")
            entry_id = slugify_id(pack_id, vi, existing_ids)
        elif not ENTRY_ID_RE.match(entry_id) or ".." in entry_id:
            raise ValidationError(
                f"Invalid entry id '{entry_id}'. Use letters, digits, '.', '_', '-' (no '..')."
            )

        direction = nfc(raw.get("direction_origin")) or "vi->en"
        direction = DIRECTION_ALIASES.get(direction, direction)
        if direction not in VALID_DIRECTIONS:
            raise ValidationError(f"Invalid direction_origin '{direction}'.")

        status = nfc(raw.get("status")) or "corpus"
        if status not in VALID_STATUSES:
            raise ValidationError(f"Invalid status '{status}'.")

        doc_types = normalize_doc_types(raw.get("doc_types"))
        tags = normalize_tags(raw.get("tags"))
        form_variant = nfc(raw.get("form_variant"))
        doc_year = nfc(raw.get("doc_year"))
        form_code = nfc(raw.get("form_code"))
        notes = nfc(raw.get("notes"))
        source = nfc(raw.get("source"))
        occurrences = normalize_occurrences(raw.get("occurrences"))

        return {
            "id": entry_id,
            "vi": vi,
            "en": en,
            "doc_types": doc_types,
            "tags": tags,
            "form_variant": form_variant,
            "doc_year": doc_year,
            "form_code": form_code,
            "direction_origin": direction,
            "status": status,
            "notes": notes,
            "source": source,
            "occurrences": occurrences,
        }

    def _load_layer(
        self,
        manifest_path: Path,
        base_dir: Path,
        packs_dir: Path,
        origin: str,
        tolerate_corruption: bool,
        loaded_packs: dict[str, dict[str, Any]],
        pack_origin: dict[str, str],
        entries_by_id: dict[str, tuple[str, str, dict[str, Any]]],
    ) -> dict[str, Any]:
        if not manifest_path.exists():
            return {"schema_version": "2.0", "packs": []}
        try:
            with manifest_path.open("r", encoding="utf-8") as fh:
                manifest = json.load(fh)
        except Exception as exc:
            if tolerate_corruption:
                print(f"Warning: corrupted user manifest {manifest_path} ({exc}); ignoring.", file=sys.stderr)
                return {"schema_version": "2.0", "packs": []}
            raise
        if not isinstance(manifest, dict) or not isinstance(manifest.get("packs", []), list):
            if tolerate_corruption:
                print(f"Warning: corrupted user manifest {manifest_path} (invalid structure); ignoring.", file=sys.stderr)
                return {"schema_version": "2.0", "packs": []}
            raise ValidationError(f"Invalid manifest structure in {manifest_path}.")
        packs_meta = [p for p in manifest.get("packs", []) if isinstance(p, dict)]
        if len(packs_meta) != len(manifest.get("packs", [])) and not tolerate_corruption:
            raise ValidationError(f"Invalid pack entry in manifest {manifest_path}.")
        for pmeta in packs_meta:
            pid = nfc(pmeta.get("id"))
            try:
                pack_path = self._resolve_manifest_pack_file_in_dir(
                    base_dir, packs_dir, pid, pmeta.get("file", f"packs/{pid}.json")
                )
            except Exception as exc:
                if tolerate_corruption:
                    print(f"Warning: skipping invalid user pack {pid!r} ({exc}).", file=sys.stderr)
                    continue
                raise
            if pid in loaded_packs:
                continue
            pack_origin[pid] = origin
            if not pack_path.exists():
                loaded_packs[pid] = {
                    "pack_id": pid,
                    "name": nfc(pmeta.get("name")) or pid,
                    "entries": [],
                }
                continue
            try:
                with pack_path.open("r", encoding="utf-8") as pfh:
                    pack_data = json.load(pfh)
                if not isinstance(pack_data, dict) or not isinstance(pack_data.get("entries", []), list):
                    raise ValidationError("Invalid pack file structure.")
            except Exception as exc:
                if tolerate_corruption:
                    print(f"Warning: corrupted user pack {pack_path} ({exc}); falling back to empty pack.", file=sys.stderr)
                    loaded_packs[pid] = {
                        "pack_id": pid,
                        "name": nfc(pmeta.get("name")) or pid,
                        "entries": [],
                    }
                    continue
                raise
            norm_entries: list[dict[str, Any]] = []
            for raw_entry in pack_data.get("entries", []):
                try:
                    if not isinstance(raw_entry, dict):
                        raise ValidationError("Entry must be a JSON object.")
                    entry = self._normalize_entry(raw_entry, pid)
                except Exception as exc:
                    if tolerate_corruption:
                        print(f"Warning: skipping invalid user entry in {pid} ({exc}).", file=sys.stderr)
                        continue
                    raise
                if entry["id"] in entries_by_id:
                    if tolerate_corruption:
                        print(f"Warning: skipping duplicate user entry id '{entry['id']}'.", file=sys.stderr)
                        continue
                    raise ValidationError(f"Duplicate entry id '{entry['id']}' across packs.")
                entries_by_id[entry["id"]] = (pid, origin, entry)
                self._search_index[entry["id"]] = _build_search_index(entry)
                norm_entries.append(entry)
            loaded_packs[pid] = {
                "pack_id": pid,
                "name": nfc(pack_data.get("name")) or nfc(pmeta.get("name")) or pid,
                "entries": norm_entries,
            }
        return {
            "schema_version": nfc(manifest.get("schema_version")) or "2.0",
            "packs": packs_meta,
        }

    def reload(self) -> None:
        """Load immutable repo packs and mutable user-data packs + overrides under lock."""
        with self._lock:
            loaded_packs: dict[str, dict[str, Any]] = {}
            pack_origin: dict[str, str] = {}
            entries_by_id: dict[str, tuple[str, str, dict[str, Any]]] = {}
            self._search_index: dict[str, dict[str, Any]] = {}

            repo_manifest = self._load_layer(
                self.manifest_path,
                self.db_dir,
                self.packs_dir,
                ORIGIN_REPO_DEFAULT,
                False,
                loaded_packs,
                pack_origin,
                entries_by_id,
            )
            repo_pack_ids = set(loaded_packs.keys())
            user_manifest = self._load_layer(
                self.user_manifest_path,
                self.user_dir,
                self.user_packs_dir,
                ORIGIN_USER,
                True,
                loaded_packs,
                pack_origin,
                entries_by_id,
            )

            disabled_defaults: set[str] = set()
            disabled_default_packs: set[str] = set()
            if self.overrides_path.exists():
                try:
                    with self.overrides_path.open("r", encoding="utf-8") as ofh:
                        ov = json.load(ofh)
                    disabled_defaults = {nfc(x) for x in ov.get("disabled_defaults", []) if nfc(x)}
                    disabled_default_packs = {nfc(x) for x in ov.get("disabled_default_packs", []) if nfc(x)}
                except Exception as exc:
                    print(
                        f"Warning: corrupted overrides file {self.overrides_path} ({exc}); falling back to empty overrides.",
                        file=sys.stderr,
                    )

            self._repo_manifest = repo_manifest
            self._user_manifest = user_manifest
            self._packs = loaded_packs
            self._pack_origin = pack_origin
            self._repo_pack_ids = repo_pack_ids
            self._entries_by_id = entries_by_id
            self._disabled_defaults = disabled_defaults
            self._disabled_default_packs = disabled_default_packs

    def _save_user_pack(self, pack_id: str) -> None:
        """Persist a single user pack atomically inside user_packs_dir."""
        if pack_id in self._repo_pack_ids:
            raise ValidationError(f"Cannot write to immutable repo_default pack '{pack_id}'.")
        pack_path = self._validate_pack_id_in_dir(self.user_packs_dir, pack_id)
        pack = self._packs[pack_id]
        atomic_write_json(
            pack_path,
            {
                "pack_id": pack_id,
                "name": pack["name"],
                "entries": pack["entries"],
            },
        )

    def _sync_user_manifest_and_save(self) -> None:
        """Persist user-data/manifest.json atomically for user packs only."""
        meta_by_id = {nfc(p.get("id")): dict(p) for p in self._user_manifest.get("packs", [])}
        new_packs_meta: list[dict[str, Any]] = []
        for pid, pack in self._packs.items():
            if self._pack_origin.get(pid) != ORIGIN_USER:
                continue
            doc_types_set: set[str] = set()
            for e in pack["entries"]:
                doc_types_set.update(e.get("doc_types", []))
            existing_meta = meta_by_id.get(pid, {})
            new_packs_meta.append(
                {
                    "id": pid,
                    "name": pack["name"],
                    "description": nfc(existing_meta.get("description")),
                    "file": f"packs/{pid}.json",
                    "doc_types": sorted(doc_types_set) if doc_types_set else existing_meta.get("doc_types", []),
                }
            )
        self._user_manifest["packs"] = new_packs_meta
        atomic_write_json(self.user_manifest_path, self._user_manifest)

    def _save_overrides(self) -> None:
        atomic_write_json(
            self.overrides_path,
            {
                "disabled_defaults": sorted(self._disabled_defaults),
                "disabled_default_packs": sorted(self._disabled_default_packs),
            },
        )

    def _is_entry_disabled(self, pack_id: str, origin: str, entry_id: str) -> bool:
        if origin != ORIGIN_REPO_DEFAULT:
            return False
        return pack_id in self._disabled_default_packs or entry_id in self._disabled_defaults

    def toggle_default(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Toggle a repo_default entry or pack, or reset all overrides atomically."""
        with self._lock:
            if payload.get("reset_all"):
                self._disabled_defaults.clear()
                self._disabled_default_packs.clear()
            elif nfc(payload.get("entry_id")):
                eid = nfc(payload.get("entry_id"))
                if eid not in self._entries_by_id or self._entries_by_id[eid][1] != ORIGIN_REPO_DEFAULT:
                    raise NotFoundError(f"Repo default entry '{eid}' not found.")
                if payload.get("disabled"):
                    self._disabled_defaults.add(eid)
                else:
                    self._disabled_defaults.discard(eid)
            elif nfc(payload.get("pack_id")):
                pid = nfc(payload.get("pack_id"))
                if pid not in self._repo_pack_ids:
                    raise NotFoundError(f"Repo default pack '{pid}' not found.")
                if payload.get("disabled"):
                    self._disabled_default_packs.add(pid)
                else:
                    self._disabled_default_packs.discard(pid)
            else:
                raise ValidationError("Specify entry_id, pack_id, or reset_all.")

            try:
                self._save_overrides()
            except OSError:
                self.reload()
                raise
            return {
                "disabled_defaults": sorted(self._disabled_defaults),
                "disabled_default_packs": sorted(self._disabled_default_packs),
            }

    def get_meta(self) -> dict[str, Any]:
        """Return pack metadata, overrides, storage info, doc_types, tags, and total counts."""
        with self._lock:
            doc_types: set[str] = set()
            all_tags: set[str] = set()
            packs_out: list[dict[str, Any]] = []
            meta_desc = {
                nfc(p.get("id")): nfc(p.get("description"))
                for p in (self._repo_manifest.get("packs", []) + self._user_manifest.get("packs", []))
            }
            for pid, pack in self._packs.items():
                p_dts: set[str] = set()
                for e in pack["entries"]:
                    p_dts.update(e.get("doc_types", []))
                    all_tags.update(e.get("tags", []))
                doc_types.update(p_dts)
                packs_out.append(
                    {
                        "id": pid,
                        "name": pack["name"],
                        "description": meta_desc.get(pid, ""),
                        "count": len(pack["entries"]),
                        "doc_types": sorted(p_dts),
                        "origin": self._pack_origin.get(pid, ORIGIN_REPO_DEFAULT),
                    }
                )
            version_file = Path(__file__).resolve().parent / "VERSION"
            app_version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "dev"
            return {
                "app_version": app_version,
                "schema_version": self._repo_manifest.get("schema_version", "2.0"),
                "total_entries": len(self._entries_by_id),
                "packs": packs_out,
                "doc_types": sorted(doc_types),
                "tags": sorted(all_tags),
                "statuses": list(VALID_STATUSES),
                "directions": ["auto", "vi-en", "en-vi"],
                "disabled_defaults": sorted(self._disabled_defaults),
                "disabled_default_packs": sorted(self._disabled_default_packs),
                "storage": {
                    "mode": "local-server",
                    "user_data_dir": str(self.user_dir),
                    "os_paths": {
                        "windows": "%APPDATA%\\lexiseal\\user-data\\",
                        "macos": "~/Library/Application Support/lexiseal/user-data/",
                        "linux": "~/.config/lexiseal/user-data/",
                    },
                },
            }

    @staticmethod
    def _score_indexed_field(
        q_fold: str,
        q_clean: str,
        q_nfc_lower: str,
        q_tokens: list[str],
        t_fold: str,
        t_clean: str,
        t_nfc_lower: str,
        t_tokens: set[str],
    ) -> tuple[int, float] | None:
        """Score a query against a precomputed target index. Returns (tier, subscore) or None."""
        if not t_fold and not t_clean:
            return None
        if t_fold == q_fold:
            exact_diacritic = 1.0 if t_nfc_lower == q_nfc_lower else 0.5
            return (4, exact_diacritic)
        if q_clean and t_clean == q_clean:
            return (4, 0.0)
        if t_fold.startswith(q_fold) or (q_clean and t_clean.startswith(q_clean)):
            return (3, -len(t_clean))
        if q_tokens and set(q_tokens).issubset(t_tokens):
            return (2, -len(t_clean))
        if q_fold in t_fold or (q_clean and q_clean in t_clean):
            return (1, -len(t_clean))
        return None

    def search(
        self,
        q: str = "",
        direction: str = "auto",
        doc_type: str = "",
        pack_id: str = "",
        status: str = "",
        tag: str = "",
        include_disabled: bool = False,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Search entries strictly 2-way (vi-en, en-vi, or auto) with ranking and filters."""
        if direction not in ("auto", "vi-en", "en-vi"):
            raise ValidationError(f"Invalid direction '{direction}'. Use auto, vi-en, or en-vi.")
        if limit < 1:
            limit = 200
        elif limit > 5000:
            limit = 5000

        q_clean_raw = nfc(q)
        q_fold = fold_text(q_clean_raw)
        q_clean = clean_fold(q_fold)
        q_nfc_lower = q_clean_raw.lower()
        q_tokens = tokenize(q_clean)
        dt_filter = nfc(doc_type)
        pack_filter = nfc(pack_id)
        status_filter = nfc(status)
        tag_filter_list = normalize_tags([tag]) if tag else []
        tag_filter = tag_filter_list[0] if tag_filter_list else ""
        diacritics_in_q = has_vietnamese_diacritics(q_clean_raw)

        with self._lock:
            scored: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
            for pid, pack in self._packs.items():
                if pack_filter and pid != pack_filter:
                    continue
                pack_name = pack["name"]
                origin = self._pack_origin.get(pid, ORIGIN_REPO_DEFAULT)
                for entry in pack["entries"]:
                    disabled = self._is_entry_disabled(pid, origin, entry["id"])
                    if disabled and not include_disabled:
                        continue
                    idx = self._search_index.get(entry["id"]) or _build_search_index(entry)
                    if dt_filter and dt_filter not in idx["doc_set"]:
                        continue
                    if status_filter and entry.get("status") != status_filter:
                        continue
                    if tag_filter and tag_filter not in idx["tags_set"]:
                        continue

                    if not q_fold:
                        item = {
                            **entry,
                            "pack_id": pid,
                            "pack_name": pack_name,
                            "origin": origin,
                            "disabled": disabled,
                            "matched_side": "vi" if direction != "en-vi" else "en",
                            "match_type": "all",
                        }
                        sort_key = (
                            -STATUS_RANK.get(entry["status"], 0),
                            idx["vi_fold"],
                            entry["id"],
                        )
                        scored.append((sort_key, item))
                        continue

                    vi_score = (
                        self._score_indexed_field(
                            q_fold, q_clean, q_nfc_lower, q_tokens,
                            idx["vi_fold"], idx["vi_clean"], idx["vi_nfc_lower"], idx["vi_tokens"],
                        )
                        if direction in ("auto", "vi-en")
                        else None
                    )
                    en_score = (
                        self._score_indexed_field(
                            q_fold, q_clean, q_nfc_lower, q_tokens,
                            idx["en_fold"], idx["en_clean"], idx["en_nfc_lower"], idx["en_tokens"],
                        )
                        if direction in ("auto", "en-vi")
                        else None
                    )

                    if vi_score is None and en_score is None:
                        continue

                    if vi_score is not None and en_score is not None:
                        # Only break ties with Vietnamese diacritics; never downgrade a higher-tier EN match
                        vi_better = vi_score[0] > en_score[0] or (
                            vi_score[0] == en_score[0] and (diacritics_in_q or vi_score[1] >= en_score[1])
                        )
                        if vi_better:
                            best_score = vi_score
                            matched_side = "vi"
                        else:
                            best_score = en_score
                            matched_side = "en"
                    elif vi_score is not None:
                        best_score = vi_score
                        matched_side = "vi"
                    else:
                        best_score = en_score  # type: ignore[assignment]
                        matched_side = "en"

                    tier, subscore = best_score
                    match_label = {4: "exact", 3: "prefix", 2: "token", 1: "substring"}[tier]
                    item = {
                        **entry,
                        "pack_id": pid,
                        "pack_name": pack_name,
                        "origin": origin,
                        "disabled": disabled,
                        "matched_side": matched_side,
                        "match_type": match_label,
                    }
                    sort_key = (
                        -tier,
                        -subscore,
                        -STATUS_RANK.get(entry["status"], 0),
                        fold_text(entry["vi"]),
                        entry["id"],
                    )
                    scored.append((sort_key, item))

            scored.sort(key=lambda pair: pair[0])
            total = len(scored)
            results = [item for _, item in scored[:limit]]
            return {
                "query": q_clean_raw,
                "direction": direction,
                "total": total,
                "results": results,
            }

    def _ensure_user_pack(self, pid: str, name: str = "") -> dict[str, Any]:
        if pid in self._packs:
            return self._packs[pid]
        resolved_name = name or (DEFAULT_USER_PACK_NAME if pid == DEFAULT_USER_PACK_ID else pid)
        pack = {"pack_id": pid, "name": resolved_name, "entries": []}
        self._packs[pid] = pack
        self._pack_origin[pid] = ORIGIN_USER
        return pack

    def _has_active_pair(self, vi: str, en: str, exclude_id: str = "") -> str | None:
        vi_key = nfc(vi).lower()
        en_key = nfc(en).lower()
        for eid, (pid, origin, entry) in self._entries_by_id.items():
            if eid == exclude_id:
                continue
            if nfc(entry["vi"]).lower() == vi_key and nfc(entry["en"]).lower() == en_key:
                if origin == ORIGIN_USER or not self._is_entry_disabled(pid, origin, eid):
                    return eid
        return None

    def create_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a new entry in user-data/packs/ and persist atomically."""
        with self._lock:
            pid = nfc(payload.get("pack_id"))
            if not pid or pid in self._repo_pack_ids:
                pid = DEFAULT_USER_PACK_ID
            self._validate_pack_id_in_dir(self.user_packs_dir, pid)
            existing_ids = set(self._entries_by_id.keys())
            entry = self._normalize_entry(payload, pid, existing_ids=existing_ids)
            if entry["id"] in self._entries_by_id:
                raise ConflictError(f"Entry id '{entry['id']}' already exists.")
            dup_id = self._has_active_pair(entry["vi"], entry["en"])
            if dup_id:
                raise ConflictError(f"Entry pair ({entry['vi']!r}, {entry['en']!r}) already exists as '{dup_id}'.")

            self._ensure_user_pack(pid)
            self._packs[pid]["entries"].append(entry)
            self._entries_by_id[entry["id"]] = (pid, ORIGIN_USER, entry)
            self._search_index[entry["id"]] = _build_search_index(entry)
            try:
                self._save_user_pack(pid)
                self._sync_user_manifest_and_save()
            except OSError:
                self.reload()
                raise
            return {
                **entry,
                "pack_id": pid,
                "pack_name": self._packs[pid]["name"],
                "origin": ORIGIN_USER,
                "disabled": False,
            }

    def update_entry(self, entry_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update an existing user entry atomically; reject immutable repo_default entries."""
        eid = nfc(entry_id)
        with self._lock:
            if eid not in self._entries_by_id:
                raise NotFoundError(f"Entry '{eid}' not found.")
            old_pid, origin, old_entry = self._entries_by_id[eid]
            if origin == ORIGIN_REPO_DEFAULT:
                raise ValidationError(
                    "Repo default entries are immutable. Use POST /api/defaults/toggle to disable or hide them."
                )
            new_pid = nfc(payload.get("pack_id")) or old_pid
            if new_pid in self._repo_pack_ids:
                raise ValidationError(
                    f"Cannot move user entry into immutable repo_default pack '{new_pid}'."
                )
            self._validate_pack_id_in_dir(self.user_packs_dir, new_pid)

            merged = {**old_entry, **payload, "id": eid}
            updated = self._normalize_entry(merged, new_pid)
            dup_id = self._has_active_pair(updated["vi"], updated["en"], exclude_id=eid)
            if dup_id:
                raise ConflictError(f"Entry pair ({updated['vi']!r}, {updated['en']!r}) already exists as '{dup_id}'.")

            self._ensure_user_pack(new_pid)

            try:
                if new_pid == old_pid:
                    entries = self._packs[old_pid]["entries"]
                    for idx, item in enumerate(entries):
                        if item["id"] == eid:
                            entries[idx] = updated
                            break
                    self._entries_by_id[eid] = (old_pid, ORIGIN_USER, updated)
                    self._search_index[eid] = _build_search_index(updated)
                    self._save_user_pack(old_pid)
                else:
                    self._packs[old_pid]["entries"] = [
                        e for e in self._packs[old_pid]["entries"] if e["id"] != eid
                    ]
                    self._packs[new_pid]["entries"].append(updated)
                    self._entries_by_id[eid] = (new_pid, ORIGIN_USER, updated)
                    self._search_index[eid] = _build_search_index(updated)
                    # Save destination pack first so a failure cannot drop the entry from old_pid.
                    self._save_user_pack(new_pid)
                    self._save_user_pack(old_pid)

                self._sync_user_manifest_and_save()
            except OSError:
                self.reload()
                raise
            return {
                **updated,
                "pack_id": new_pid,
                "pack_name": self._packs[new_pid]["name"],
                "origin": ORIGIN_USER,
                "disabled": False,
            }

    def delete_entry(self, entry_id: str) -> dict[str, Any]:
        """Delete a user entry by ID atomically; reject immutable repo_default entries."""
        eid = nfc(entry_id)
        with self._lock:
            if eid not in self._entries_by_id:
                raise NotFoundError(f"Entry '{eid}' not found.")
            pid, origin, old_entry = self._entries_by_id[eid]
            if origin == ORIGIN_REPO_DEFAULT:
                raise ValidationError(
                    "Repo default entries are immutable. Use POST /api/defaults/toggle to disable or hide them."
                )
            self._entries_by_id.pop(eid)
            self._search_index.pop(eid, None)
            self._packs[pid]["entries"] = [
                e for e in self._packs[pid]["entries"] if e["id"] != eid
            ]
            try:
                self._save_user_pack(pid)
                self._sync_user_manifest_and_save()
            except OSError:
                self.reload()
                raise
            return {"deleted": eid, "pack_id": pid, "vi": old_entry["vi"]}

    def export_json(self, pack_id: str = "all") -> dict[str, Any]:
        """Export a single pack, user data + overrides, or the full bundle as JSON."""
        with self._lock:
            sv = self._repo_manifest.get("schema_version", "1.0")
            if pack_id == "user":
                return {
                    "schema_version": sv,
                    "packs": [
                        {
                            "pack_id": pid,
                            "name": pack["name"],
                            "entries": list(pack["entries"]),
                        }
                        for pid, pack in self._packs.items()
                        if self._pack_origin.get(pid) == ORIGIN_USER
                    ],
                    "overrides": {
                        "disabled_defaults": sorted(self._disabled_defaults),
                        "disabled_default_packs": sorted(self._disabled_default_packs),
                    },
                }
            if pack_id == "all" or not pack_id:
                return {
                    "schema_version": sv,
                    "packs": [
                        {
                            "pack_id": pid,
                            "name": pack["name"],
                            "entries": list(pack["entries"]),
                        }
                        for pid, pack in self._packs.items()
                    ],
                }
            self.validate_pack_id(pack_id)
            if pack_id not in self._packs:
                raise NotFoundError(f"Pack '{pack_id}' not found.")
            pack = self._packs[pack_id]
            return {
                "pack_id": pack_id,
                "name": pack["name"],
                "entries": list(pack["entries"]),
            }

    def export_csv(self, pack_id: str = "all") -> bytes:
        """Export a single pack, user packs, or all packs as UTF-8 with BOM CSV bytes."""
        with self._lock:
            if pack_id == "user":
                target_packs = [
                    (pid, pack)
                    for pid, pack in self._packs.items()
                    if self._pack_origin.get(pid) == ORIGIN_USER
                ]
            elif pack_id != "all" and pack_id:
                self.validate_pack_id(pack_id)
                if pack_id not in self._packs:
                    raise NotFoundError(f"Pack '{pack_id}' not found.")
                target_packs = [(pack_id, self._packs[pack_id])]
            else:
                target_packs = list(self._packs.items())

            def csv_safe(val: str) -> str:
                if val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
                    return "'" + val
                return val

            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\r\n")
            writer.writeheader()
            for pid, pack in target_packs:
                for entry in pack["entries"]:
                    writer.writerow(
                        {
                            "id": csv_safe(entry["id"]),
                            "pack_id": csv_safe(pid),
                            "vi": csv_safe(entry["vi"]),
                            "en": csv_safe(entry["en"]),
                            "doc_types": csv_safe("|".join(entry.get("doc_types", []))),
                            "tags": csv_safe("|".join(entry.get("tags", []))),
                            "form_variant": csv_safe(entry.get("form_variant", "")),
                            "doc_year": csv_safe(entry.get("doc_year", "")),
                            "form_code": csv_safe(entry.get("form_code", "")),
                            "direction_origin": csv_safe(entry.get("direction_origin", "vi->en")),
                            "status": csv_safe(entry.get("status", "corpus")),
                            "notes": csv_safe(entry.get("notes", "")),
                            "source": csv_safe(entry.get("source", "")),
                        }
                    )
            return buf.getvalue().encode("utf-8-sig")

    @staticmethod
    def _csv_unescape_cell(val: Any) -> Any:
        if isinstance(val, str) and len(val) >= 2 and val[0] == "'" and val[1] in ("=", "+", "-", "@", "\t", "\r"):
            return val[1:]
        return val

    @staticmethod
    def _merge_entries(
        existing: dict[str, Any],
        incoming: dict[str, Any],
        is_id_match: bool = False,
    ) -> dict[str, Any]:
        merged = dict(existing)
        if is_id_match:
            if incoming.get("vi"):
                merged["vi"] = incoming["vi"]
            if incoming.get("en"):
                merged["en"] = incoming["en"]
        if incoming.get("direction_origin"):
            merged["direction_origin"] = incoming["direction_origin"]
        merged["doc_types"] = normalize_doc_types(existing.get("doc_types", []) + incoming.get("doc_types", []))
        merged["tags"] = normalize_tags(existing.get("tags", []) + incoming.get("tags", []))
        if incoming.get("occurrences"):
            merged["occurrences"] = normalize_occurrences(
                existing.get("occurrences", []) + incoming.get("occurrences", [])
            )
        if STATUS_RANK.get(incoming.get("status", ""), 0) > STATUS_RANK.get(existing.get("status", ""), 0):
            merged["status"] = incoming["status"]
        for k in ("form_variant", "doc_year", "form_code", "notes", "source"):
            if incoming.get(k):
                merged[k] = incoming[k]
        return merged

    def import_data(
        self,
        fmt: str,
        raw_content: str | bytes,
        mode: str = "merge",
        target_pack_id: str = "",
    ) -> dict[str, Any]:
        """Import a JSON pack/bundle or UTF-8(-BOM) CSV into the store atomically."""
        if mode not in ("merge", "replace"):
            raise ValidationError("Import mode must be 'merge' or 'replace'.")
        if fmt not in ("json", "csv"):
            raise ValidationError("Import format must be 'json' or 'csv'.")

        text = (
            raw_content.decode("utf-8-sig")
            if isinstance(raw_content, (bytes, bytearray))
            else raw_content.lstrip("\ufeff")
        )

        # Parse into pack_id -> {"name": str, "entries": list[dict]}
        incoming_packs: dict[str, dict[str, Any]] = {}
        incoming_overrides: dict[str, Any] | None = None
        if fmt == "json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValidationError(f"Invalid JSON: {exc}") from exc

            if isinstance(data, dict):
                if "overrides" in data and data["overrides"] is not None:
                    if not isinstance(data["overrides"], dict):
                        raise ValidationError("Field 'overrides' must be a JSON object.")
                    ov = data["overrides"]
                    for ov_key in ("disabled_defaults", "disabled_default_packs"):
                        if ov_key in ov and ov[ov_key] is not None and not isinstance(ov[ov_key], list):
                            raise ValidationError(f"Field 'overrides.{ov_key}' must be a list.")
                    incoming_overrides = ov
                if "packs" in data and isinstance(data["packs"], list):
                    for p in data["packs"]:
                        if not isinstance(p, dict):
                            raise ValidationError("Each item in 'packs' must be a JSON object.")
                        entries_raw = p.get("entries", [])
                        if not isinstance(entries_raw, list):
                            raise ValidationError("Pack 'entries' must be a list.")
                        pid = nfc(p.get("pack_id") or p.get("id"))
                        self._validate_pack_id_in_dir(self.user_packs_dir, pid)
                        pname = nfc(p.get("name")) or pid
                        if pid not in incoming_packs:
                            incoming_packs[pid] = {"name": pname, "entries": list(entries_raw)}
                        else:
                            if pname != pid and incoming_packs[pid]["name"] == pid:
                                incoming_packs[pid]["name"] = pname
                            incoming_packs[pid]["entries"].extend(entries_raw)
                elif "entries" in data:
                    if not isinstance(data["entries"], list):
                        raise ValidationError("Field 'entries' must be a list.")
                    pid = nfc(target_pack_id or data.get("pack_id") or data.get("id")) or DEFAULT_USER_PACK_ID
                    self._validate_pack_id_in_dir(self.user_packs_dir, pid)
                    incoming_packs[pid] = {
                        "name": nfc(data.get("name")) or pid,
                        "entries": list(data["entries"]),
                    }
                elif incoming_overrides is None:
                    raise ValidationError("JSON must be a pack ({pack_id, entries}) or bundle ({packs: [...]}).")
            else:
                raise ValidationError("JSON must be a pack ({pack_id, entries}) or bundle ({packs: [...]}).")
        else:
            try:
                reader = csv.DictReader(io.StringIO(text))
                if not reader.fieldnames or "vi" not in reader.fieldnames or "en" not in reader.fieldnames:
                    raise ValidationError("CSV must include 'vi' and 'en' columns.")
                for row in reader:
                    row_copy = {k: self._csv_unescape_cell(v) for k, v in row.items() if k is not None}
                    pid = nfc(row_copy.get("pack_id") or target_pack_id) or DEFAULT_USER_PACK_ID
                    self._validate_pack_id_in_dir(self.user_packs_dir, pid)
                    if pid not in incoming_packs:
                        incoming_packs[pid] = {"name": pid, "entries": []}
                    if "doc_types" in row_copy and isinstance(row_copy["doc_types"], str):
                        row_copy["doc_types"] = [x for x in row_copy["doc_types"].split("|") if x.strip()]
                    incoming_packs[pid]["entries"].append(row_copy)
            except csv.Error as exc:
                raise ValidationError(f"CSV parse error: {exc}") from exc

        if not incoming_packs and incoming_overrides is None:
            raise ValidationError("No packs or entries found to import.")

        with self._lock:
            # Stage all mutations on deep copies so validation/conflict errors never corrupt state.
            staged_packs = {
                k: {"pack_id": v["pack_id"], "name": v["name"], "entries": copy.deepcopy(v["entries"])}
                for k, v in self._packs.items()
            }
            staged_pack_origin = dict(self._pack_origin)
            staged_entries_by_id = dict(self._entries_by_id)
            staged_search_index = dict(self._search_index)

            def ensure_staged_user_pack(pid: str, name: str = "") -> dict[str, Any]:
                if pid in staged_packs and staged_pack_origin.get(pid) == ORIGIN_USER:
                    return staged_packs[pid]
                resolved_name = name or (DEFAULT_USER_PACK_NAME if pid == DEFAULT_USER_PACK_ID else pid)
                pack = {"pack_id": pid, "name": resolved_name, "entries": []}
                staged_packs[pid] = pack
                staged_pack_origin[pid] = ORIGIN_USER
                return pack

            staged_disabled_defaults = set() if (incoming_overrides is not None and mode == "replace") else set(self._disabled_defaults)
            staged_disabled_default_packs = set() if (incoming_overrides is not None and mode == "replace") else set(self._disabled_default_packs)
            if incoming_overrides is not None:
                staged_disabled_defaults.update(
                    nfc(x) for x in (incoming_overrides.get("disabled_defaults") or []) if nfc(x)
                )
                staged_disabled_default_packs.update(
                    nfc(x) for x in (incoming_overrides.get("disabled_default_packs") or []) if nfc(x)
                )

            def has_staged_active_pair(vi: str, en: str, exclude_id: str = "") -> str | None:
                vi_key = nfc(vi).lower()
                en_key = nfc(en).lower()
                for eid_k, (p_k, o_k, e_k) in staged_entries_by_id.items():
                    if exclude_id and eid_k == exclude_id:
                        continue
                    if nfc(e_k["vi"]).lower() == vi_key and nfc(e_k["en"]).lower() == en_key:
                        if o_k == ORIGIN_USER or (p_k not in staged_disabled_default_packs and eid_k not in staged_disabled_defaults):
                            return eid_k
                return None

            added = 0
            updated = 0
            skipped = 0
            touched_packs: list[str] = []
            cleared_packs: set[str] = set()

            if mode == "replace":
                for orig_pid, pdata in incoming_packs.items():
                    if orig_pid in self._repo_pack_ids:
                        continue
                    ensure_staged_user_pack(orig_pid, pdata["name"])
                    if pdata["name"] and pdata["name"] != orig_pid:
                        staged_packs[orig_pid]["name"] = pdata["name"]
                    if orig_pid not in cleared_packs:
                        for old_e in staged_packs[orig_pid]["entries"]:
                            staged_entries_by_id.pop(old_e["id"], None)
                            staged_search_index.pop(old_e["id"], None)
                        staged_packs[orig_pid]["entries"] = []
                        cleared_packs.add(orig_pid)
                    if orig_pid not in touched_packs:
                        touched_packs.append(orig_pid)

            for orig_pid, pdata in incoming_packs.items():
                is_repo = orig_pid in self._repo_pack_ids
                dest_pid = DEFAULT_USER_PACK_ID if is_repo else orig_pid
                dest_name = "" if is_repo else pdata["name"]

                if not is_repo:
                    ensure_staged_user_pack(dest_pid, dest_name)
                    if dest_name and dest_name != dest_pid:
                        staged_packs[dest_pid]["name"] = dest_name
                    if dest_pid not in touched_packs:
                        touched_packs.append(dest_pid)

                existing_ids = set(staged_entries_by_id.keys())

                for raw_e in pdata["entries"]:
                    if not isinstance(raw_e, dict):
                        raise ValidationError("Each entry must be a JSON object.")
                    norm_e = self._normalize_entry(raw_e, dest_pid, existing_ids=existing_ids)
                    eid = norm_e["id"]
                    existing_ids.add(eid)

                    if eid in staged_entries_by_id:
                        owner_pid, owner_origin, owner_entry = staged_entries_by_id[eid]
                        if owner_origin == ORIGIN_REPO_DEFAULT:
                            skipped += 1
                            continue
                        if owner_pid != dest_pid:
                            raise ConflictError(
                                f"Entry id '{eid}' already exists in pack '{owner_pid}'."
                            )
                        merged = self._merge_entries(owner_entry, norm_e, is_id_match=True)
                        conflict_id = has_staged_active_pair(merged["vi"], merged["en"], exclude_id=eid)
                        if conflict_id:
                            raise ConflictError(
                                f"Entry pair ({merged['vi']!r}, {merged['en']!r}) already exists as '{conflict_id}'."
                            )
                        entries_list = staged_packs[dest_pid]["entries"]
                        for idx, existing_e in enumerate(entries_list):
                            if existing_e["id"] == eid:
                                entries_list[idx] = merged
                                break
                        staged_entries_by_id[eid] = (dest_pid, ORIGIN_USER, merged)
                        staged_search_index[eid] = _build_search_index(merged)
                        updated += 1
                        if dest_pid not in touched_packs:
                            touched_packs.append(dest_pid)
                    else:
                        dup_id = has_staged_active_pair(norm_e["vi"], norm_e["en"])
                        if dup_id:
                            dup_pid, dup_origin, dup_entry = staged_entries_by_id[dup_id]
                            if dup_origin == ORIGIN_REPO_DEFAULT:
                                skipped += 1
                                continue
                            if dup_pid == dest_pid:
                                merged = self._merge_entries(dup_entry, norm_e, is_id_match=False)
                                entries_list = staged_packs[dest_pid]["entries"]
                                for idx, existing_e in enumerate(entries_list):
                                    if existing_e["id"] == dup_id:
                                        entries_list[idx] = merged
                                        break
                                staged_entries_by_id[dup_id] = (dest_pid, ORIGIN_USER, merged)
                                staged_search_index[dup_id] = _build_search_index(merged)
                                updated += 1
                                if dest_pid not in touched_packs:
                                    touched_packs.append(dest_pid)
                                continue
                            skipped += 1
                            continue
                        ensure_staged_user_pack(dest_pid, dest_name)
                        staged_packs[dest_pid]["entries"].append(norm_e)
                        staged_entries_by_id[eid] = (dest_pid, ORIGIN_USER, norm_e)
                        staged_search_index[eid] = _build_search_index(norm_e)
                        added += 1
                        if dest_pid not in touched_packs:
                            touched_packs.append(dest_pid)

            # Commit staged state and persist with rollback on disk error.
            self._packs = staged_packs
            self._pack_origin = staged_pack_origin
            self._entries_by_id = staged_entries_by_id
            self._search_index = staged_search_index

            try:
                for pid in touched_packs:
                    self._save_user_pack(pid)
                if touched_packs:
                    self._sync_user_manifest_and_save()

                if incoming_overrides is not None:
                    self._disabled_defaults = staged_disabled_defaults
                    self._disabled_default_packs = staged_disabled_default_packs
                    self._save_overrides()
            except OSError:
                self.reload()
                raise

            return {
                "added": added,
                "updated": updated,
                "skipped": skipped,
                "packs": touched_packs,
                "total_entries": len(self._entries_by_id),
            }


def make_handler(store: DictStore) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to the given DictStore."""

    def _is_loopback_host(host_port: str) -> bool:
        if not host_port:
            return True
        h = host_port.strip()
        if h.startswith("["):
            h = h.split("]", 1)[0].lstrip("[")
        elif ":" in h:
            h = h.rsplit(":", 1)[0]
        return h.lower() in ("localhost", "127.0.0.1", "::1")

    class DictHandler(BaseHTTPRequestHandler):
        server_version = "LexiSeal/1.1"
        timeout = 30

        def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover
            return

        def _check_api_security(self, path: str, require_json: bool = False) -> bool:
            if not path.startswith("/api/"):
                return True
            host_hdr = self.headers.get("Host", "")
            if not _is_loopback_host(host_hdr):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host header."})
                return False
            sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sfs and sfs not in ("same-origin", "none"):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-site API requests are forbidden."})
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed_orig = urlparse(origin)
                orig_host = parsed_orig.netloc
                if not _is_loopback_host(orig_host) or (host_hdr and orig_host.lower() != host_hdr.strip().lower()):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin API requests are forbidden."})
                    return False
            if require_json:
                ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ct != "application/json":
                    self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Content-Type must be application/json."})
                    return False
            return True

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
            cache_control: str = "no-store",
            head_only: bool = False,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
            )
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def _send_json(
            self,
            status: int,
            data: Any,
            extra_headers: dict[str, str] | None = None,
            head_only: bool = False,
        ) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers, head_only=head_only)

        def _read_json_body(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except (TypeError, ValueError) as exc:
                raise ValidationError("Invalid Content-Length header.") from exc
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValidationError("Request body empty or exceeds 10 MB limit.")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValidationError(f"Invalid JSON body: {exc}") from exc
            if not isinstance(data, dict):
                raise ValidationError("JSON body must be an object.")
            return data

        def _handle_error(self, exc: Exception) -> None:
            if isinstance(exc, ValidationError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            elif isinstance(exc, NotFoundError):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            elif isinstance(exc, ConflictError):
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            else:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def _handle_get_or_head(self, head_only: bool) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            if not self._check_api_security(path, require_json=False):
                return

            def qparam(name: str, default: str = "") -> str:
                vals = qs.get(name)
                return vals[0] if vals else default

            try:
                if path in ("/", "/index.html"):
                    index_path = STATIC_DIR / "index.html"
                    if not index_path.exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "UI not found"}, head_only=head_only)
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        index_path.read_bytes(),
                        "text/html; charset=utf-8",
                        head_only=head_only,
                    )
                elif path.startswith("/static/"):
                    asset_name = unquote(path[len("/static/"):])
                    if not asset_name or "/" in asset_name or "\\" in asset_name or ".." in asset_name:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"}, head_only=head_only)
                        return
                    if asset_name.endswith(".css"):
                        content_type = "text/css; charset=utf-8"
                    elif asset_name.endswith(".js"):
                        content_type = "application/javascript; charset=utf-8"
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"}, head_only=head_only)
                        return
                    static_root = STATIC_DIR.resolve()
                    asset_path = (static_root / asset_name).resolve()
                    if not asset_path.is_relative_to(static_root) or not asset_path.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"}, head_only=head_only)
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        asset_path.read_bytes(),
                        content_type,
                        head_only=head_only,
                    )
                elif path == "/og-preview.jpg":
                    og_path = ASSETS_DIR / "og-preview.jpg"
                    if not og_path.exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Preview image not found"}, head_only=head_only)
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        og_path.read_bytes(),
                        "image/jpeg",
                        cache_control="public, max-age=86400",
                        head_only=head_only,
                    )
                elif path == "/assets/logo.svg":
                    logo_path = ASSETS_DIR / "logo.svg"
                    if not logo_path.exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Logo not found"}, head_only=head_only)
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        logo_path.read_bytes(),
                        "image/svg+xml; charset=utf-8",
                        head_only=head_only,
                    )
                elif path.startswith("/assets/fonts/"):
                    font_name = unquote(path[len("/assets/fonts/"):])
                    if (
                        not font_name
                        or "/" in font_name
                        or "\\" in font_name
                        or ".." in font_name
                    ):
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Font not found"}, head_only=head_only)
                        return
                    if font_name.endswith(".woff2"):
                        content_type = "font/woff2"
                    elif font_name.endswith(".ttf"):
                        content_type = "font/ttf"
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Font not found"}, head_only=head_only)
                        return
                    fonts_root = (ASSETS_DIR / "fonts").resolve()
                    font_path = (fonts_root / font_name).resolve()
                    if not font_path.is_relative_to(fonts_root) or not font_path.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Font not found"}, head_only=head_only)
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        font_path.read_bytes(),
                        content_type,
                        cache_control="public, max-age=31536000, immutable",
                        head_only=head_only,
                    )
                elif path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok"}, head_only=head_only)
                elif path == "/api/meta":
                    self._send_json(HTTPStatus.OK, store.get_meta(), head_only=head_only)
                elif path == "/api/search":
                    limit_raw = qparam("limit", "200")
                    try:
                        limit = int(limit_raw) if limit_raw else 200
                    except ValueError:
                        limit = 200
                    if limit < 1:
                        limit = 200
                    elif limit > 5000:
                        limit = 5000
                    inc_raw = qparam("include_disabled", "false").lower()
                    include_disabled = inc_raw in ("true", "1", "yes")
                    res = store.search(
                        q=qparam("q"),
                        direction=qparam("dir", "auto"),
                        doc_type=qparam("doc_type"),
                        pack_id=qparam("pack"),
                        status=qparam("status"),
                        tag=qparam("tag"),
                        include_disabled=include_disabled,
                        limit=limit,
                    )
                    self._send_json(HTTPStatus.OK, res, head_only=head_only)
                elif path == "/api/export":
                    fmt = qparam("format", "json").lower()
                    pack_id = qparam("pack", "all") or "all"
                    safe_pid = re.sub(r"[^A-Za-z0-9_.-]", "_", pack_id)
                    if fmt == "json":
                        data = store.export_json(pack_id)
                        filename = f"lexiseal-{safe_pid}.json"
                        self._send_json(
                            HTTPStatus.OK,
                            data,
                            {"Content-Disposition": f'attachment; filename="{filename}"'},
                            head_only=head_only,
                        )
                    elif fmt == "csv":
                        csv_bytes = store.export_csv(pack_id)
                        filename = f"lexiseal-{safe_pid}.csv"
                        self._send_bytes(
                            HTTPStatus.OK,
                            csv_bytes,
                            "text/csv; charset=utf-8",
                            {"Content-Disposition": f'attachment; filename="{filename}"'},
                            head_only=head_only,
                        )
                    else:
                        raise ValidationError("Export format must be 'json' or 'csv'.")
                elif path in ("/api/entries", "/api/import", "/api/defaults/toggle"):
                    self._send_method_not_allowed("POST")
                elif path.startswith("/api/entries/"):
                    self._send_method_not_allowed("PUT, DELETE")
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"}, head_only=head_only)
            except Exception as exc:
                self._handle_error(exc)

        def do_GET(self) -> None:
            self._handle_get_or_head(head_only=False)

        def do_HEAD(self) -> None:
            self._handle_get_or_head(head_only=True)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if not self._check_api_security(path, require_json=True):
                return
            try:
                if path in ("/", "/index.html", "/og-preview.jpg", "/assets/logo.svg", "/api/health", "/api/meta", "/api/search", "/api/export") or path.startswith("/assets/fonts/") or path.startswith("/static/"):
                    self._send_method_not_allowed("GET, HEAD")
                    return
                if path.startswith("/api/entries/"):
                    self._send_method_not_allowed("PUT, DELETE")
                    return
                if path not in ("/api/entries", "/api/defaults/toggle", "/api/import"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
                    return
                body = self._read_json_body()
                if path == "/api/entries":
                    created = store.create_entry(body)
                    self._send_json(HTTPStatus.CREATED, created)
                elif path == "/api/defaults/toggle":
                    ov = store.toggle_default(body)
                    self._send_json(HTTPStatus.OK, ov)
                elif path == "/api/import":
                    fmt = nfc(body.get("format")) or "json"
                    mode = nfc(body.get("mode")) or "merge"
                    target_pack = nfc(body.get("pack_id"))
                    content = body.get("content")
                    if isinstance(content, dict):
                        content_str = json.dumps(content, ensure_ascii=False)
                    elif isinstance(content, str):
                        content_str = content
                    else:
                        raise ValidationError("Import 'content' must be a string or JSON object.")
                    summary = store.import_data(fmt, content_str, mode=mode, target_pack_id=target_pack)
                    self._send_json(HTTPStatus.OK, summary)
            except Exception as exc:
                self._handle_error(exc)

        def _send_method_not_allowed(self, allow: str) -> None:
            self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed"}, {"Allow": allow})

        def do_PATCH(self) -> None:
            path = urlparse(self.path).path
            if not self._check_api_security(path, require_json=False):
                return
            if path.startswith("/api/entries/"):
                self._send_method_not_allowed("PUT, DELETE")
            elif path in ("/api/entries", "/api/import", "/api/defaults/toggle"):
                self._send_method_not_allowed("POST")
            else:
                self._send_method_not_allowed("GET, HEAD")

        def do_OPTIONS(self) -> None:
            self._send_method_not_allowed("GET, HEAD, POST, PUT, DELETE")

        def do_PUT(self) -> None:
            path = urlparse(self.path).path
            if not self._check_api_security(path, require_json=True):
                return
            try:
                if path in ("/api/entries", "/api/import", "/api/defaults/toggle"):
                    self._send_method_not_allowed("POST")
                    return
                if path in ("/", "/index.html", "/og-preview.jpg", "/assets/logo.svg", "/api/health", "/api/meta", "/api/search", "/api/export") or path.startswith("/assets/fonts/") or path.startswith("/static/"):
                    self._send_method_not_allowed("GET, HEAD")
                    return
                if not path.startswith("/api/entries/"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
                    return
                entry_id = unquote(path[len("/api/entries/"):])
                if not entry_id.strip() or "/" in entry_id or "\\" in entry_id or ".." in entry_id:
                    raise ValidationError("Invalid entry id.")
                body = self._read_json_body()
                updated = store.update_entry(entry_id, body)
                self._send_json(HTTPStatus.OK, updated)
            except Exception as exc:
                self._handle_error(exc)

        def do_DELETE(self) -> None:
            path = urlparse(self.path).path
            if not self._check_api_security(path, require_json=False):
                return
            try:
                if path in ("/api/entries", "/api/import", "/api/defaults/toggle"):
                    self._send_method_not_allowed("POST")
                    return
                if path in ("/", "/index.html", "/og-preview.jpg", "/assets/logo.svg", "/api/health", "/api/meta", "/api/search", "/api/export") or path.startswith("/assets/fonts/") or path.startswith("/static/"):
                    self._send_method_not_allowed("GET, HEAD")
                    return
                if not path.startswith("/api/entries/"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
                    return
                entry_id = unquote(path[len("/api/entries/"):])
                if not entry_id.strip() or "/" in entry_id or "\\" in entry_id or ".." in entry_id:
                    raise ValidationError("Invalid entry id.")
                deleted = store.delete_entry(entry_id)
                self._send_json(HTTPStatus.OK, deleted)
            except Exception as exc:
                self._handle_error(exc)

    return DictHandler


def default_os_user_dir() -> Path:
    """Return the OS-standard user-data directory for LexiSeal."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "lexiseal" / "user-data"


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_dir: Path = DEFAULT_DB_DIR,
    user_dir: Path | None = None,
) -> ThreadingHTTPServer:
    """Instantiate a ThreadingHTTPServer backed by DictStore."""
    store = DictStore(db_dir, user_dir=user_dir)
    handler_cls = make_handler(store)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> None:
    parser = argparse.ArgumentParser(description="LexiSeal Bilingual Legal & Civil Status Dictionary Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--db-dir", type=Path, default=None, help="Path to db/ directory")
    parser.add_argument("--user-dir", type=Path, default=None, help="Path to user-data/ directory")
    args = parser.parse_args()

    db_dir = args.db_dir if args.db_dir is not None else DEFAULT_DB_DIR
    if args.user_dir is not None:
        user_dir = args.user_dir
    elif args.db_dir is not None:
        user_dir = db_dir / "user-data"
    else:
        user_dir = default_os_user_dir()

    server = create_server(args.host, args.port, db_dir, user_dir=user_dir)
    actual_host, actual_port = server.server_address[:2]
    print(f"LexiSeal running at http://{actual_host}:{actual_port} (db: {db_dir.resolve()}, user-data: {user_dir.resolve()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
