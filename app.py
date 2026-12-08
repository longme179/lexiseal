#!/usr/bin/env python3
"""LexiSeal Bilingual Legal & Civil Status Dictionary — zero-dependency Python 3 server & store."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import tempfile
import threading
import unicodedata
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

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
    "form_variant",
    "doc_year",
    "form_code",
    "direction_origin",
    "status",
    "notes",
    "source",
]

MAX_BODY_BYTES = 10 * 1024 * 1024  # 10 MB


def nfc(text: Any) -> str:
    """Normalize any value to a trimmed UTF-8 NFC string."""
    if text is None:
        return ""
    return unicodedata.normalize("NFC", str(text)).strip()


def fold_text(text: str) -> str:
    """Fold Vietnamese/Unicode text to lowercase ASCII for diacritic-insensitive search."""
    if not text:
        return ""
    replaced = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", replaced)
    stripped = "".join(ch for ch in nfd if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())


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
        os.replace(tmp_path, path)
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

    def __init__(self, db_dir: Path) -> None:
        self.db_dir = db_dir.resolve()
        self.manifest_path = self.db_dir / "manifest.json"
        self.packs_dir = self.db_dir / "packs"
        self._lock = threading.RLock()
        self._manifest: dict[str, Any] = {"schema_version": "1.0", "packs": []}
        self._packs: dict[str, dict[str, Any]] = {}
        self._entries_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
        self.reload()

    def validate_pack_id(self, pack_id: str) -> Path:
        """Validate pack_id format and ensure resolved path stays inside packs_dir."""
        pid = nfc(pack_id)
        if not PACK_ID_RE.match(pid):
            raise ValidationError(
                f"Invalid pack_id '{pack_id}'. Must match ^[a-z0-9][a-z0-9_-]{{0,63}}$."
            )
        candidate = (self.packs_dir / f"{pid}.json").resolve()
        if not candidate.is_relative_to(self.packs_dir.resolve()):
            raise ValidationError(f"Unsafe pack path for '{pack_id}'.")
        return candidate

    def _resolve_manifest_pack_file(self, pack_id: str, rel_file: str) -> Path:
        """Validate both pack_id and manifest relative file path against path traversal."""
        self.validate_pack_id(pack_id)
        rel = nfc(rel_file).replace("\\", "/")
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise ValidationError(f"Unsafe pack file path '{rel_file}'.")
        candidate = (self.db_dir / rel).resolve()
        if not candidate.is_relative_to(self.packs_dir.resolve()):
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
        elif not ENTRY_ID_RE.match(entry_id):
            raise ValidationError(
                f"Invalid entry id '{entry_id}'. Use letters, digits, '.', '_', '-'."
            )

        direction = nfc(raw.get("direction_origin")) or "vi->en"
        direction = DIRECTION_ALIASES.get(direction, direction)
        if direction not in VALID_DIRECTIONS:
            raise ValidationError(f"Invalid direction_origin '{direction}'.")

        status = nfc(raw.get("status")) or "corpus"
        if status not in VALID_STATUSES:
            raise ValidationError(f"Invalid status '{status}'.")

        doc_types = normalize_doc_types(raw.get("doc_types"))
        form_variant = nfc(raw.get("form_variant"))
        doc_year = nfc(raw.get("doc_year"))
        form_code = nfc(raw.get("form_code"))
        notes = nfc(raw.get("notes"))
        source = nfc(raw.get("source"))

        return {
            "id": entry_id,
            "vi": vi,
            "en": en,
            "doc_types": doc_types,
            "form_variant": form_variant,
            "doc_year": doc_year,
            "form_code": form_code,
            "direction_origin": direction,
            "status": status,
            "notes": notes,
            "source": source,
        }

    def reload(self) -> None:
        """Load manifest and all packs from disk under lock."""
        with self._lock:
            self.packs_dir.mkdir(parents=True, exist_ok=True)
            if not self.manifest_path.exists():
                self._manifest = {"schema_version": "1.0", "packs": []}
                self._packs = {}
                self._entries_by_id = {}
                return

            with self.manifest_path.open("r", encoding="utf-8") as fh:
                manifest = json.load(fh)

            packs_meta = manifest.get("packs", [])
            loaded_packs: dict[str, dict[str, Any]] = {}
            entries_by_id: dict[str, tuple[str, dict[str, Any]]] = {}

            for pmeta in packs_meta:
                pid = nfc(pmeta.get("id"))
                pack_path = self._resolve_manifest_pack_file(pid, pmeta.get("file", f"packs/{pid}.json"))
                if not pack_path.exists():
                    loaded_packs[pid] = {
                        "pack_id": pid,
                        "name": nfc(pmeta.get("name")) or pid,
                        "entries": [],
                    }
                    continue
                with pack_path.open("r", encoding="utf-8") as pfh:
                    pack_data = json.load(pfh)
                norm_entries: list[dict[str, Any]] = []
                for raw_entry in pack_data.get("entries", []):
                    entry = self._normalize_entry(raw_entry, pid)
                    if entry["id"] in entries_by_id:
                        raise ValidationError(f"Duplicate entry id '{entry['id']}' across packs.")
                    entries_by_id[entry["id"]] = (pid, entry)
                    norm_entries.append(entry)
                loaded_packs[pid] = {
                    "pack_id": pid,
                    "name": nfc(pack_data.get("name")) or nfc(pmeta.get("name")) or pid,
                    "entries": norm_entries,
                }

            self._manifest = {
                "schema_version": nfc(manifest.get("schema_version")) or "1.0",
                "packs": packs_meta,
            }
            self._packs = loaded_packs
            self._entries_by_id = entries_by_id

    def _save_pack(self, pack_id: str) -> None:
        """Persist a single pack atomically."""
        pack_path = self.validate_pack_id(pack_id)
        pack = self._packs[pack_id]
        atomic_write_json(
            pack_path,
            {
                "pack_id": pack_id,
                "name": pack["name"],
                "entries": pack["entries"],
            },
        )

    def _sync_manifest_and_save(self) -> None:
        """Ensure manifest doc_types reflect pack entries and persist manifest atomically."""
        meta_by_id = {nfc(p.get("id")): dict(p) for p in self._manifest.get("packs", [])}
        new_packs_meta: list[dict[str, Any]] = []
        for pid, pack in self._packs.items():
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
        self._manifest["packs"] = new_packs_meta
        atomic_write_json(self.manifest_path, self._manifest)

    def get_meta(self) -> dict[str, Any]:
        """Return pack metadata, available doc_types, statuses, and total counts."""
        with self._lock:
            doc_types: set[str] = set()
            packs_out: list[dict[str, Any]] = []
            meta_desc = {nfc(p.get("id")): nfc(p.get("description")) for p in self._manifest.get("packs", [])}
            for pid, pack in self._packs.items():
                p_dts: set[str] = set()
                for e in pack["entries"]:
                    p_dts.update(e.get("doc_types", []))
                doc_types.update(p_dts)
                packs_out.append(
                    {
                        "id": pid,
                        "name": pack["name"],
                        "description": meta_desc.get(pid, ""),
                        "count": len(pack["entries"]),
                        "doc_types": sorted(p_dts),
                    }
                )
            return {
                "schema_version": self._manifest.get("schema_version", "1.0"),
                "total_entries": len(self._entries_by_id),
                "packs": packs_out,
                "doc_types": sorted(doc_types),
                "statuses": list(VALID_STATUSES),
                "directions": ["auto", "vi-en", "en-vi"],
            }

    @staticmethod
    def _score_field(q_fold: str, q_nfc_lower: str, q_tokens: list[str], target: str) -> tuple[int, float] | None:
        """Score a query against a target string. Returns (tier, subscore) or None."""
        t_fold = fold_text(target)
        if not t_fold:
            return None
        t_nfc_lower = nfc(target).lower()

        if t_fold == q_fold:
            exact_diacritic = 1.0 if t_nfc_lower == q_nfc_lower else 0.0
            return (4, exact_diacritic)
        if t_fold.startswith(q_fold):
            return (3, -len(t_fold))
        if q_tokens:
            t_tokens = set(tokenize(t_fold))
            if set(q_tokens).issubset(t_tokens):
                return (2, -len(t_fold))
        if q_fold in t_fold:
            return (1, -len(t_fold))
        return None

    def search(
        self,
        q: str = "",
        direction: str = "auto",
        doc_type: str = "",
        pack_id: str = "",
        status: str = "",
        limit: int = 200,
    ) -> dict[str, Any]:
        """Search entries strictly 2-way (vi-en, en-vi, or auto) with ranking and filters."""
        if direction not in ("auto", "vi-en", "en-vi"):
            raise ValidationError(f"Invalid direction '{direction}'. Use auto, vi-en, or en-vi.")

        q_clean = nfc(q)
        q_fold = fold_text(q_clean)
        q_nfc_lower = q_clean.lower()
        q_tokens = tokenize(q_fold)
        dt_filter = nfc(doc_type)
        pack_filter = nfc(pack_id)
        status_filter = nfc(status)
        diacritics_in_q = has_vietnamese_diacritics(q_clean)

        with self._lock:
            scored: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
            for pid, pack in self._packs.items():
                if pack_filter and pid != pack_filter:
                    continue
                pack_name = pack["name"]
                for entry in pack["entries"]:
                    if dt_filter and dt_filter not in entry.get("doc_types", []):
                        continue
                    if status_filter and entry.get("status") != status_filter:
                        continue

                    if not q_fold:
                        item = {
                            **entry,
                            "pack_id": pid,
                            "pack_name": pack_name,
                            "matched_side": "vi" if direction != "en-vi" else "en",
                            "match_type": "all",
                        }
                        sort_key = (
                            -STATUS_RANK.get(entry["status"], 0),
                            fold_text(entry["vi"]),
                            entry["id"],
                        )
                        scored.append((sort_key, item))
                        continue

                    vi_score = (
                        self._score_field(q_fold, q_nfc_lower, q_tokens, entry["vi"])
                        if direction in ("auto", "vi-en")
                        else None
                    )
                    en_score = (
                        self._score_field(q_fold, q_nfc_lower, q_tokens, entry["en"])
                        if direction in ("auto", "en-vi")
                        else None
                    )

                    if vi_score is None and en_score is None:
                        continue

                    if vi_score is not None and en_score is not None:
                        # Prefer VI when query has Vietnamese diacritics or VI ties/beats EN
                        if diacritics_in_q or vi_score >= en_score:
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
            results = [item for _, item in scored[: max(1, min(limit, 1000))]]
            return {
                "query": q_clean,
                "direction": direction,
                "total": total,
                "results": results,
            }

    def create_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a new entry in the specified pack and persist atomically."""
        with self._lock:
            pid = nfc(payload.get("pack_id"))
            self.validate_pack_id(pid)
            if pid not in self._packs:
                raise NotFoundError(f"Pack '{pid}' not found.")
            existing_ids = set(self._entries_by_id.keys())
            entry = self._normalize_entry(payload, pid, existing_ids=existing_ids)
            if entry["id"] in self._entries_by_id:
                raise ConflictError(f"Entry id '{entry['id']}' already exists.")

            self._packs[pid]["entries"].append(entry)
            self._entries_by_id[entry["id"]] = (pid, entry)
            self._save_pack(pid)
            self._sync_manifest_and_save()
            return {**entry, "pack_id": pid, "pack_name": self._packs[pid]["name"]}

    def update_entry(self, entry_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update an existing entry (optionally moving it to another pack) atomically."""
        eid = nfc(entry_id)
        with self._lock:
            if eid not in self._entries_by_id:
                raise NotFoundError(f"Entry '{eid}' not found.")
            old_pid, old_entry = self._entries_by_id[eid]
            new_pid = nfc(payload.get("pack_id")) or old_pid
            self.validate_pack_id(new_pid)
            if new_pid not in self._packs:
                raise NotFoundError(f"Pack '{new_pid}' not found.")

            merged = {**old_entry, **payload, "id": eid}
            updated = self._normalize_entry(merged, new_pid)

            if new_pid == old_pid:
                entries = self._packs[old_pid]["entries"]
                for idx, item in enumerate(entries):
                    if item["id"] == eid:
                        entries[idx] = updated
                        break
                self._entries_by_id[eid] = (old_pid, updated)
                self._save_pack(old_pid)
            else:
                self._packs[old_pid]["entries"] = [
                    e for e in self._packs[old_pid]["entries"] if e["id"] != eid
                ]
                self._packs[new_pid]["entries"].append(updated)
                self._entries_by_id[eid] = (new_pid, updated)
                self._save_pack(old_pid)
                self._save_pack(new_pid)

            self._sync_manifest_and_save()
            return {**updated, "pack_id": new_pid, "pack_name": self._packs[new_pid]["name"]}

    def delete_entry(self, entry_id: str) -> dict[str, Any]:
        """Delete an entry by ID and persist atomically."""
        eid = nfc(entry_id)
        with self._lock:
            if eid not in self._entries_by_id:
                raise NotFoundError(f"Entry '{eid}' not found.")
            pid, old_entry = self._entries_by_id.pop(eid)
            self._packs[pid]["entries"] = [
                e for e in self._packs[pid]["entries"] if e["id"] != eid
            ]
            self._save_pack(pid)
            self._sync_manifest_and_save()
            return {"deleted": eid, "pack_id": pid, "vi": old_entry["vi"]}

    def export_json(self, pack_id: str = "all") -> dict[str, Any]:
        """Export either a single pack or the full bundle as a JSON-serializable dict."""
        with self._lock:
            if pack_id == "all" or not pack_id:
                return {
                    "schema_version": self._manifest.get("schema_version", "1.0"),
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
        """Export a single pack or all packs as UTF-8 with BOM CSV bytes for Excel."""
        with self._lock:
            if pack_id != "all" and pack_id:
                self.validate_pack_id(pack_id)
                if pack_id not in self._packs:
                    raise NotFoundError(f"Pack '{pack_id}' not found.")
                target_packs = [(pack_id, self._packs[pack_id])]
            else:
                target_packs = list(self._packs.items())

            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\r\n")
            writer.writeheader()
            for pid, pack in target_packs:
                for entry in pack["entries"]:
                    writer.writerow(
                        {
                            "id": entry["id"],
                            "pack_id": pid,
                            "vi": entry["vi"],
                            "en": entry["en"],
                            "doc_types": "|".join(entry.get("doc_types", [])),
                            "form_variant": entry.get("form_variant", ""),
                            "doc_year": entry.get("doc_year", ""),
                            "form_code": entry.get("form_code", ""),
                            "direction_origin": entry.get("direction_origin", "vi->en"),
                            "status": entry.get("status", "corpus"),
                            "notes": entry.get("notes", ""),
                            "source": entry.get("source", ""),
                        }
                    )
            return buf.getvalue().encode("utf-8-sig")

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
        if fmt == "json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValidationError(f"Invalid JSON: {exc}") from exc

            if isinstance(data, dict) and "packs" in data and isinstance(data["packs"], list):
                for p in data["packs"]:
                    pid = nfc(p.get("pack_id") or p.get("id"))
                    self.validate_pack_id(pid)
                    incoming_packs[pid] = {
                        "name": nfc(p.get("name")) or pid,
                        "entries": p.get("entries", []),
                    }
            elif isinstance(data, dict) and "entries" in data:
                pid = nfc(target_pack_id or data.get("pack_id") or data.get("id"))
                self.validate_pack_id(pid)
                incoming_packs[pid] = {
                    "name": nfc(data.get("name")) or pid,
                    "entries": data["entries"],
                }
            else:
                raise ValidationError("JSON must be a pack ({pack_id, entries}) or bundle ({packs: [...]}).")
        else:
            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames or "vi" not in reader.fieldnames or "en" not in reader.fieldnames:
                raise ValidationError("CSV must include 'vi' and 'en' columns.")
            for row in reader:
                pid = nfc(row.get("pack_id") or target_pack_id)
                self.validate_pack_id(pid)
                if pid not in incoming_packs:
                    incoming_packs[pid] = {"name": pid, "entries": []}
                incoming_packs[pid]["entries"].append(row)

        if not incoming_packs:
            raise ValidationError("No packs or entries found to import.")

        with self._lock:
            added = 0
            updated = 0
            touched_packs: list[str] = []

            for pid, pdata in incoming_packs.items():
                self.validate_pack_id(pid)
                if pid not in self._packs:
                    self._packs[pid] = {"pack_id": pid, "name": pdata["name"] or pid, "entries": []}
                elif pdata["name"] and pdata["name"] != pid:
                    self._packs[pid]["name"] = pdata["name"]

                if mode == "replace":
                    for old_e in self._packs[pid]["entries"]:
                        self._entries_by_id.pop(old_e["id"], None)
                    self._packs[pid]["entries"] = []

                existing_ids = set(self._entries_by_id.keys())
                pack_index = {e["id"]: idx for idx, e in enumerate(self._packs[pid]["entries"])}

                for raw_e in pdata["entries"]:
                    norm_e = self._normalize_entry(raw_e, pid, existing_ids=existing_ids)
                    eid = norm_e["id"]
                    existing_ids.add(eid)

                    if eid in self._entries_by_id:
                        owner_pid, _ = self._entries_by_id[eid]
                        if owner_pid != pid:
                            raise ConflictError(
                                f"Entry id '{eid}' already exists in pack '{owner_pid}'."
                            )
                        self._packs[pid]["entries"][pack_index[eid]] = norm_e
                        self._entries_by_id[eid] = (pid, norm_e)
                        updated += 1
                    else:
                        pack_index[eid] = len(self._packs[pid]["entries"])
                        self._packs[pid]["entries"].append(norm_e)
                        self._entries_by_id[eid] = (pid, norm_e)
                        added += 1

                self._save_pack(pid)
                touched_packs.append(pid)

            self._sync_manifest_and_save()
            return {
                "added": added,
                "updated": updated,
                "packs": touched_packs,
                "total_entries": len(self._entries_by_id),
            }


def make_handler(store: DictStore) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to the given DictStore."""

    class DictHandler(BaseHTTPRequestHandler):
        server_version = "LexiSeal/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover
            return

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, data: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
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

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            def qparam(name: str, default: str = "") -> str:
                vals = qs.get(name)
                return vals[0] if vals else default

            try:
                if path in ("/", "/index.html"):
                    index_path = STATIC_DIR / "index.html"
                    if not index_path.exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "UI not found"})
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        index_path.read_bytes(),
                        "text/html; charset=utf-8",
                    )
                elif path == "/assets/logo.svg":
                    logo_path = ASSETS_DIR / "logo.svg"
                    if not logo_path.exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Logo not found"})
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        logo_path.read_bytes(),
                        "image/svg+xml; charset=utf-8",
                    )
                elif path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok"})
                elif path == "/api/meta":
                    self._send_json(HTTPStatus.OK, store.get_meta())
                elif path == "/api/search":
                    limit_raw = qparam("limit", "200")
                    limit = int(limit_raw) if limit_raw.isdigit() else 200
                    res = store.search(
                        q=qparam("q"),
                        direction=qparam("dir", "auto"),
                        doc_type=qparam("doc_type"),
                        pack_id=qparam("pack"),
                        status=qparam("status"),
                        limit=limit,
                    )
                    self._send_json(HTTPStatus.OK, res)
                elif path == "/api/export":
                    fmt = qparam("format", "json").lower()
                    pack_id = qparam("pack", "all") or "all"
                    if fmt == "json":
                        data = store.export_json(pack_id)
                        filename = f"lexiseal-{pack_id}.json"
                        self._send_json(
                            HTTPStatus.OK,
                            data,
                            {"Content-Disposition": f'attachment; filename="{filename}"'},
                        )
                    elif fmt == "csv":
                        csv_bytes = store.export_csv(pack_id)
                        filename = f"lexiseal-{pack_id}.csv"
                        self._send_bytes(
                            HTTPStatus.OK,
                            csv_bytes,
                            "text/csv; charset=utf-8",
                            {"Content-Disposition": f'attachment; filename="{filename}"'},
                        )
                    else:
                        raise ValidationError("Export format must be 'json' or 'csv'.")
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
            except Exception as exc:
                self._handle_error(exc)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()
                if path == "/api/entries":
                    created = store.create_entry(body)
                    self._send_json(HTTPStatus.CREATED, created)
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
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
            except Exception as exc:
                self._handle_error(exc)

        def do_PUT(self) -> None:
            path = urlparse(self.path).path
            try:
                if not path.startswith("/api/entries/"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
                    return
                entry_id = path[len("/api/entries/"):]
                body = self._read_json_body()
                updated = store.update_entry(entry_id, body)
                self._send_json(HTTPStatus.OK, updated)
            except Exception as exc:
                self._handle_error(exc)

        def do_DELETE(self) -> None:
            path = urlparse(self.path).path
            try:
                if not path.startswith("/api/entries/"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})
                    return
                entry_id = path[len("/api/entries/"):]
                deleted = store.delete_entry(entry_id)
                self._send_json(HTTPStatus.OK, deleted)
            except Exception as exc:
                self._handle_error(exc)

    return DictHandler


def create_server(host: str = "127.0.0.1", port: int = 8765, db_dir: Path = DEFAULT_DB_DIR) -> ThreadingHTTPServer:
    """Instantiate a ThreadingHTTPServer backed by DictStore."""
    store = DictStore(db_dir)
    handler_cls = make_handler(store)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> None:
    parser = argparse.ArgumentParser(description="LexiSeal Bilingual Legal & Civil Status Dictionary Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--db-dir", type=Path, default=DEFAULT_DB_DIR, help="Path to db/ directory")
    args = parser.parse_args()

    server = create_server(args.host, args.port, args.db_dir)
    actual_host, actual_port = server.server_address[:2]
    print(f"LexiSeal running at http://{actual_host}:{actual_port} (db: {args.db_dir.resolve()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
