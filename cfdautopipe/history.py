"""Append-only run history in JSONL (no database, no binary blobs).

One line per mesh/workflow run. Only *paths* and *parsed metrics* are stored -
never the mesh files themselves and never the full Fluent transcript. The file
is append-only: readers scan it, writers only add lines.

Default location: ``output/history.jsonl`` (override with the
``CFDAUTOPIPE_HISTORY`` env var or an explicit ``path=``).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_DEFAULT = "output/history.jsonl"

#: content hashes are prefixed so they are distinguishable from legacy hashes.
_HASH_PREFIX = "sha256:"
#: files up to this size are hashed in full; larger ones use head+tail+size.
_FULL_LIMIT = 2 * 1024 * 1024
#: head/tail window for large files.
_CHUNK = 1024 * 1024

#: the pre-0.2 hash was ``sha1(path|size|mtime)[:16]`` -> 16 lowercase hex.
#: TODO(legacy): kept only to tag/migrate old history.jsonl files. Remove the
#: legacy detection (and this regex) once no pre-0.2 history files remain,
#: i.e. after the 0.3 line has shipped and old logs have aged out.
_LEGACY_RE = re.compile(r"^[0-9a-f]{16}$")


def history_path(path: Optional[str] = None) -> Path:
    """Resolve the JSONL path (explicit > env > default)."""
    return Path(path or os.environ.get("CFDAUTOPIPE_HISTORY") or _DEFAULT)


def geometry_hash(geometry_file: str, extra: str = "") -> str:
    """Content-based id for a geometry, for grouping reruns across paths.

    Files up to 2 MB are hashed in full; larger files use
    ``head(1MB) + tail(1MB) + size`` so hashing stays fast. The result is
    prefixed with ``sha256:`` so it can be told apart from the legacy
    path+size+mtime hashes (:func:`is_legacy_hash`). ``extra`` (e.g. units) is
    folded in when provided.

    Same file content at different paths -> same hash; a one-byte change ->
    a different hash.
    """
    p = Path(geometry_file) if geometry_file else None
    h = hashlib.sha256()
    if p is not None and p.is_file():
        try:
            size = p.stat().st_size
            with p.open("rb") as f:
                if size <= _FULL_LIMIT:
                    h.update(f.read())
                else:
                    h.update(f.read(_CHUNK))
                    f.seek(-_CHUNK, os.SEEK_END)
                    h.update(f.read(_CHUNK))
            h.update(str(size).encode("utf-8"))
        except OSError:
            h.update(("path:" + str(geometry_file).lower()).encode("utf-8"))
    else:
        h.update(("path:" + str(geometry_file).lower()).encode("utf-8"))
    if extra:
        h.update(("|" + str(extra)).encode("utf-8"))
    return _HASH_PREFIX + h.hexdigest()[:16]


def is_legacy_hash(value: Any) -> bool:
    """True for pre-content hashes (``sha1(path|size|mtime)[:16]``)."""
    return bool(_LEGACY_RE.match(str(value or "")))


def append_record(record: Dict[str, Any], path: Optional[str] = None) -> str:
    """Append one record (adds a timestamp) and return the JSONL path."""
    p = history_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **record}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return str(p)


def read_records(path: Optional[str] = None) -> List[Dict[str, Any]]:
    """All records in order (skips malformed lines).

    Records whose ``hash`` predates content hashing are flagged
    ``legacy=True`` so new queries can ignore them.
    """
    p = history_path(path)
    if not p.is_file():
        return []
    out: List[Dict[str, Any]] = []
    for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict) and is_legacy_hash(rec.get("hash")):
            rec["legacy"] = True
        out.append(rec)
    return out


def find_by_hash(record_hash: str, path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Records whose (content) ``hash`` matches; legacy records are skipped."""
    return [r for r in read_records(path)
            if r.get("hash") == record_hash and not r.get("legacy")]


def list_verdicts(path: Optional[str] = None) -> Dict[str, int]:
    """Count records by ``final_verdict`` (raw histogram, not merged).

    Keys are the verdicts as stored, so ``accept`` and
    ``accept_with_warnings`` are counted separately; callers that need a
    success total should sum both.
    """
    counts: Dict[str, int] = {}
    for r in read_records(path):
        v = r.get("final_verdict") or (r.get("evaluate") or {}).get("verdict")
        key = str(v) if v else "unknown"
        counts[key] = counts.get(key, 0) + 1
    return counts
