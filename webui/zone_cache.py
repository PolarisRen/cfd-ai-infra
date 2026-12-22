"""Persistent boundary-extraction cache keyed by file content.

The expensive part is launching Fluent to extract zones (~30-50 s).  A cache hit
requires the SAME content hash plus the same dimension; mtime/size are recorded
for provenance and to make an obvious stale-file diagnosis possible.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def file_fingerprint(path) -> Dict[str, Any]:
    p = Path(str(path))
    st = p.stat()
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return {"path": str(p.resolve()), "size": int(st.st_size),
            "mtime_ns": int(st.st_mtime_ns), "sha256": h.hexdigest()}


def cache_dir(project_path) -> Path:
    base = Path(str(project_path or ".")) / ".cache" / "zones"
    base.mkdir(parents=True, exist_ok=True)
    return base


def cache_file(project_path, fingerprint: Dict[str, Any], dimension: str) -> Path:
    tag = f"{str(fingerprint['sha256'])[:20]}_{str(dimension or '3d')}.json"
    return cache_dir(project_path) / tag


def load(path, dimension: str = "3d", project_path=None) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Return ``(context, info)``; context is None on miss/corrupt/stale."""
    try:
        fp = file_fingerprint(path)
    except OSError as exc:
        return None, {"hit": False, "reason": f"stat/hash failed: {exc}"}
    target = cache_file(project_path, fp, dimension)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, {"hit": False, "reason": "no cache", "fingerprint": fp}
    meta = data.get("meta") if isinstance(data, dict) else None
    ctx = data.get("ctx") if isinstance(data, dict) else None
    if not isinstance(ctx, dict) or not isinstance(meta, dict):
        return None, {"hit": False, "reason": "corrupt cache", "fingerprint": fp}
    if meta.get("sha256") != fp["sha256"] or meta.get("dimension") != dimension:
        return None, {"hit": False, "reason": "stale cache", "fingerprint": fp}
    return ctx, {"hit": True, "fingerprint": fp, "cached_at": meta.get("cached_at", ""),
                 "path": str(target)}


def save(path, ctx: Dict[str, Any], dimension: str = "3d", project_path=None) -> Optional[Path]:
    try:
        fp = file_fingerprint(path)
        target = cache_file(project_path, fp, dimension)
        payload = {"meta": {"sha256": fp["sha256"], "size": fp["size"],
                            "mtime_ns": fp["mtime_ns"], "dimension": dimension,
                            "cached_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                   "ctx": ctx}
        tmp = target.with_name(target.name + ".part")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, default=str),
                       encoding="utf-8")
        os.replace(tmp, target)
        return target
    except (OSError, TypeError, ValueError):
        return None
