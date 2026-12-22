"""Data-driven physics checks (no per-case ``if`` in Python).

Rules live in ``physics_rules.json``; this module only evaluates them. Supported ``when`` forms:

* ``{"path": ..., "op": ..., "value": ...}``
* ``{"any": [...]}"`` / ``{"all": [...]}``
* ``{"match_boundary_pattern": "sym*"}`` (expands ``{name}`` in require/fix paths)

Returned suggestions carry the message, the current value, and the exact fixes, so a UI can offer
"one-click repair" without knowing any particular physics.
"""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_RULES_FILE = Path(__file__).with_name("physics_rules.json")
_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_.]+)(?::([^}]+))?\}")


def load_rules() -> List[Dict[str, Any]]:
    try:
        data = json.loads(_RULES_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a broken rules file must not crash preflight
        return []
    return [r for r in data if isinstance(r, dict)]


def _get(config: Any, path: str) -> Any:
    cur = config
    for part in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            cur = getattr(cur, part, None)
        if cur is None:
            return None
    return cur


def _set(config: Dict[str, Any], path: str, value: Any) -> None:
    parts = str(path).split(".")
    cur = config
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def _fmt(value: Any, spec: Optional[str]) -> str:
    if spec:
        try:
            return format(value, spec)
        except (TypeError, ValueError):
            pass
    return str(value)


def _render(template: str, config: Any) -> str:
    def rep(m):
        path, spec = m.group(1), m.group(2)
        return _fmt(_get(config, path), spec)

    return _PLACEHOLDER.sub(rep, str(template or ""))


def _compare(op: str, actual: Any, expected: Any) -> bool:
    op = str(op or "==")
    try:
        if op == ">":
            return actual is not None and float(actual) > float(expected)
        if op == ">=":
            return actual is not None and float(actual) >= float(expected)
        if op == "<":
            return actual is not None and float(actual) < float(expected)
        if op == "<=":
            return actual is not None and float(actual) <= float(expected)
        if op == "==":
            return actual == expected
        if op == "!=":
            return actual != expected
        if op == "in":
            return actual in expected
        if op == "contains":
            return expected in str(actual or "")
        if op == "exists":
            return bool(actual) is bool(expected)
    except (TypeError, ValueError):
        return False
    return False


def _when(cond: Dict[str, Any], config: Any) -> bool:
    if not isinstance(cond, dict):
        return False
    if "any" in cond:
        return any(_when(c, config) for c in (cond.get("any") or []))
    if "all" in cond:
        return all(_when(c, config) for c in (cond.get("all") or []))
    return _compare(cond.get("op"), _get(config, str(cond.get("path"))), cond.get("value"))


def _boundary_names(config: Any, pattern: str) -> List[str]:
    bnd = _get(config, "boundary.boundaries") or {}
    if not isinstance(bnd, dict):
        return []
    return [n for n in bnd if fnmatch.fnmatch(str(n).lower(), str(pattern).lower())]


def check_physics_rules(config: Dict[str, Any], user_intent: str = "") -> List[Dict[str, Any]]:
    """Return one suggestion per violated requirement (empty = nothing to fix)."""
    cfg = dict(config or {})
    cfg["user_intent"] = str(user_intent or "")
    if user_intent:
        cfg.setdefault("physics", {})["user_intent"] = str(user_intent)
    out: List[Dict[str, Any]] = []
    for rule in load_rules():
        when = rule.get("when") or {}
        names: List[Optional[str]] = [None]
        if "match_boundary_pattern" in when:
            names = _boundary_names(cfg, str(when["match_boundary_pattern"])) or []
            if not names:
                continue
        elif not _when(when, cfg):
            continue
        for name in names:
            for req in (rule.get("require") or []):
                path = str(req.get("path", "")).replace("{name}", str(name or ""))
                actual = _get(cfg, path)
                if _compare(req.get("op", "=="), actual, req.get("value")):
                    continue
                fixes = []
                for fix in (rule.get("fixes") or []):
                    fpath = str(fix.get("path", "")).replace("{name}", str(name or ""))
                    fixes.append({"path": fpath, "value": fix.get("value")})
                out.append({
                    "id": rule.get("id", ""),
                    "severity": str(rule.get("severity", "error")),
                    "message": _render(str(rule.get("message", "")), cfg)
                               + (f"（边界 {name}）" if name else ""),
                    "path": path,
                    "current": actual,
                    "fixes": fixes,
                })
    # de-duplicate identical (rule, path)
    seen = set()
    uniq = []
    for s in out:
        key = (s["id"], s["path"])
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return uniq


def apply_suggestions(config: Dict[str, Any], suggestions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply the fixes of the given suggestions; returns a NEW dict (no mutation)."""
    out = json.loads(json.dumps(config or {}, default=str))
    for s in suggestions or []:
        for fix in s.get("fixes") or []:
            _set(out, str(fix.get("path")), fix.get("value"))
    return out
