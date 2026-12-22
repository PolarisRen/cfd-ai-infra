"""Reflection over a live Fluent session: snapshot the settings tree, sanitise it, and validate overrides.

Three rules this module exists to enforce
    * NOTHING here launches Fluent. It only inspects a session somebody else started, because a launch
      costs about 50 s (measured) and the static form must stay usable with no session at all.
    * the snapshot must be JSON-safe. ``ansys-units`` is installed, so a value can be a Quantity; a plain
      ``json.dump`` of that raises. ``_json_safe`` converts everything to primitives and marks a node it
      cannot convert as unsupported instead of failing the whole tree.
    * the YAML main fields win over overrides. ``models.viscous.model`` in Fluent is
      ``fluid.viscosity_model`` in this repository; editing it through reflection must write the MAIN field,
      otherwise the report says k-epsilon while the solver ran k-omega.

Pure module: no NiceGUI, and the tests use fake nodes, so none of it needs Fluent to verify.
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

#: Fluent settings path (dotted, relative to ``settings.setup``) -> repository config path.
#: These are the only two-way mappings; anything else lives purely in the override channel.
FLUENT_TO_REPO = {
    "models.viscous.model": "fluid.viscosity_model",
    "general.solver.time": "fluid.time",
    "models.radiation.model": "fluid.radiation_model",
    "models.multiphase.model": "fluid.multiphase",
}

#: Inverse view, used when the UI wants to show "this main field is also mirrored in Fluent".
REPO_TO_FLUENT = {v: k for k, v in FLUENT_TO_REPO.items()}

#: Fluent value -> the repository's canonical value, for paths where the vocabularies differ.
#: Mirrors ``cfdautopipe.config.VALUE_ALIASES``: a reflected edit must be canonicalised before it reaches
#: the trunk, otherwise Fluent's ``k-omega`` lands in YAML and validation calls it an unknown model.
FLUENT_VALUE_ALIASES = {
    "models.viscous.model": {"k-omega": "k-omega-standard"},
}


def canonical_value(fluent_path: str, value):
    """The value to store in the repository for a Fluent setting value."""
    mapping = FLUENT_VALUE_ALIASES.get(str(fluent_path), {})
    if isinstance(value, str):
        return mapping.get(value.strip().lower(), value)
    return value

#: Subtrees worth reflecting. The whole setup has 84+ boundary children alone; walking everything would
#: be slow and mostly useless for a config editor.
DEFAULT_SUBTREES = ("models", "materials", "boundary_conditions", "reference_values")

#: Hard budget so a pathological tree cannot hang the page.
DEFAULT_MAX_NODES = 800
DEFAULT_DEPTH = 3

#: Nodes skipped even if present: they are behaviour/meta, not settings.
_SKIP = {"after_execute", "before_execute", "child_names", "command_names", "get_state",
         "set_state", "find_object", "flproxy", "fluent_name", "get_active_child_names",
         "get_active_command_names", "get_active_query_names", "exposure_level", "add_suffix_or_prefix",
         "clear", "copy", "create", "delete", "rename", "remove", "reset", "save"}


def _json_safe(value):
    """Convert a Fluent value into JSON primitives. Returns ``(value, ok)``.

    ``ok=False`` means "this node cannot be represented"; the caller records it as unsupported rather
    than aborting the snapshot.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value, True
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            safe, ok = _json_safe(item)
            if not ok:
                return None, False
            out.append(safe)
        return out, True
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            safe, ok = _json_safe(v)
            if not ok:
                return None, False
            out[str(k)] = safe
        return out, True
    # Quantity-like: ansys.units.Quantity exposes value/magnitude and unit.
    for attr in ("value", "magnitude"):
        if hasattr(value, attr):
            try:
                num = float(getattr(value, attr))
            except (TypeError, ValueError):
                continue
            unit = str(getattr(value, "unit", "") or "")
            return {"__quantity__": num, "unit": unit}, True
    # Enums: prefer the payload, then the name.
    for attr in ("value", "name"):
        if hasattr(value, attr):
            inner = getattr(value, attr)
            if isinstance(inner, (bool, int, float, str)):
                return inner, True
    try:
        return str(value), True
    except Exception:  # noqa: BLE001
        return None, False


def _safe_getattr(obj, name, default=None):
    """``getattr`` that also survives the exceptions Fluent raises for inactive nodes.

    ``getattr(obj, name, default)`` only swallows ``AttributeError``; an inactive settings node raises
    ``RuntimeError``/``InactiveObjectError`` from its own ``__getattr__`` (measured), which would abort the
    whole walk for one dead branch.
    """
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001
        return default


def _child_names(node) -> list:
    """Best-effort child enumeration: prefer the API's own list, fall back to dir()."""
    for getter in ("get_active_child_names", "child_names"):
        fn = _safe_getattr(node, getter, None)
        if fn is None:
            continue
        try:
            names = fn() if callable(fn) else fn
            if names:
                return [str(n) for n in names]
        except Exception:  # noqa: BLE001
            continue
    try:
        return [n for n in dir(node) if not n.startswith("_")]
    except Exception:  # noqa: BLE001
        return []


def _node_meta(node) -> dict:
    """``{kind, allowed, default, current}`` for one leaf, all JSON-safe."""
    allowed = []
    fn = _safe_getattr(node, "allowed_values", None)
    if callable(fn):
        try:
            allowed = [s for s, ok in (_json_safe(v) for v in fn()) if ok]
        except Exception:  # noqa: BLE001
            allowed = []
    default = None
    fn = _safe_getattr(node, "default_value", None)
    if callable(fn):
        try:
            default, _ok = _json_safe(fn())
        except Exception:  # noqa: BLE001
            default = None
    current = None
    ok = True
    fn = _safe_getattr(node, "get_state", None)
    if callable(fn):
        try:
            current, ok = _json_safe(fn())
        except Exception:  # noqa: BLE001
            ok = False
    if allowed:
        kind = "enum"
    elif isinstance(current, bool):
        kind = "bool"
    elif isinstance(current, (int, float)):
        kind = "number"
    elif isinstance(current, dict) and "__quantity__" in current:
        kind = "quantity"
    else:
        kind = "text"
    return {"kind": kind, "allowed": allowed, "default": default,
            "current": current, "ok": ok}


def snapshot(sess, *, subtrees=DEFAULT_SUBTREES, depth: int = DEFAULT_DEPTH,
             max_nodes: int = DEFAULT_MAX_NODES) -> dict:
    """Walk ``sess.settings.setup`` and return ``{path: meta}``.

    Never raises for a single bad node: an unreadable branch is recorded as ``{"error": ...}`` and the walk
    continues, because "the tree has one inactive corner" must not cost the operator the whole panel.
    """
    out: dict = {}
    try:
        root = sess.settings.setup
    except Exception as exc:  # noqa: BLE001
        return {"__error__": {"kind": "error",
                              "current": f"{type(exc).__name__}: {exc}"}}

    def walk(node, prefix: str, level: int) -> None:
        if len(out) >= max_nodes or level > depth:
            return
        names = [n for n in _child_names(node) if n not in _SKIP]
        if not names:
            # A container that exposes no readable children is the shape an INACTIVE node takes
            # (dir() yields only its own methods). Record it, so "section missing" is visible.
            out.setdefault(prefix, {"kind": "error", "current": "no readable children / inactive",
                                    "allowed": [], "default": None, "ok": False})
            return
        for name in names:
            if name in _SKIP or len(out) >= max_nodes:
                continue
            path = f"{prefix}.{name}" if prefix else name
            try:
                child = getattr(node, name)
            except Exception as exc:  # noqa: BLE001
                out[path] = {"kind": "error", "current": f"{type(exc).__name__}: {exc}",
                             "allowed": [], "default": None, "ok": False}
                continue
            is_container = any(hasattr(child, c) for c in ("get_state", "child_names",
                                                           "get_active_child_names"))
            meta = _node_meta(child)
            if meta["kind"] == "text" and not meta["allowed"] and is_container and level < depth:
                walk(child, path, level + 1)
                continue
            out[path] = meta

    for name in subtrees:
        if len(out) >= max_nodes:
            break
        try:
            node = _safe_getattr(root, name)
        except Exception as exc:  # noqa: BLE001
            out[name] = {"kind": "error", "current": f"{type(exc).__name__}: {exc}",
                         "allowed": [], "default": None, "ok": False}
            continue
        if node is None:
            # An inactive/unreachable subtree must be VISIBLE as an error: dropping it silently would
            # make the panel look complete while a whole section is missing.
            out[name] = {"kind": "error", "current": "unreachable / inactive",
                         "allowed": [], "default": None, "ok": False}
            continue
        walk(node, name, 1)
    return out


def cache_key(case_path, dimension: str = "3d") -> str:
    """Cache identity: the case file, its mtime and the dimension. A changed case must not reuse a snapshot."""
    p = Path(str(case_path)).expanduser()
    try:
        stamp = int(p.stat().st_mtime)
    except OSError:
        stamp = 0
    return f"{p.name}-{stamp}-{dimension}"


def save_snapshot(data: dict, cache_dir, key: str) -> Path:
    d = Path(str(cache_dir))
    d.mkdir(parents=True, exist_ok=True)
    target = d / f"fluent_snapshot_{key}.json"
    payload = {"saved": datetime.datetime.now().isoformat(timespec="seconds"),
               "key": key, "nodes": data}
    tmp = target.with_suffix(".json.part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def load_snapshot(cache_dir, key: str) -> dict:
    target = Path(str(cache_dir)) / f"fluent_snapshot_{key}.json"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    nodes = data.get("nodes")
    return nodes if isinstance(nodes, dict) else {}


def validate_overrides(overrides: dict, snap: dict) -> list:
    """``[{"path","reason"}]`` for overrides a snapshot cannot accept. Empty means fine."""
    problems = []
    for path, value in (overrides or {}).items():
        meta = (snap or {}).get(str(path))
        if not isinstance(meta, dict) or meta.get("kind") == "error":
            problems.append({"path": str(path), "reason": "路径不在快照里（节点不存在或未激活）"})
            continue
        allowed = meta.get("allowed") or []
        if allowed and value not in allowed:
            problems.append({"path": str(path),
                             "reason": f"取值 {value!r} 不在允许值 {allowed[:8]} 内"})
            continue
        expected = {"bool": bool, "number": (int, float), "text": str}
        want = expected.get(str(meta.get("kind")))
        if want and not isinstance(value, want):
            problems.append({"path": str(path),
                             "reason": f"类型不符：需要 {meta.get('kind')}，收到 {type(value).__name__}"})
    return problems


def precedence_target(fluent_path: str, editable_paths) -> str:
    """The repository field an override should be written to instead, or ``""``.

    "Main wins" is the rule: when a reflection edit lands on a main field, writing it into the override
    channel would create two books - YAML says k-epsilon, the solver ran k-omega.
    """
    repo = FLUENT_TO_REPO.get(str(fluent_path), "")
    if repo and repo in set(editable_paths or ()):
        return repo
    return ""


def conflicts(draft: dict, overrides: dict) -> list:
    """Main-field values that disagree with an override for the same setting."""
    out = []
    for path, value in (overrides or {}).items():
        repo = FLUENT_TO_REPO.get(str(path))
        if not repo:
            continue
        cur = draft
        for part in repo.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur is None:
            continue
        if str(cur) != str(value):
            out.append({"path": str(path), "main": repo, "main_value": cur,
                        "override_value": value})
    return out


def filter_paths(paths, query: str, limit: int = 50) -> list:
    """Case-insensitive substring filter over path strings. Pure, so it is cheap to debounce.

    Deliberately operates on the KEYS only - filtering must never build widgets.
    """
    q = str(query or "").strip().lower()
    items = [str(p) for p in (paths or ())]
    if not q:
        return items[:limit]
    hits = [p for p in items if q in p.lower()]
    return hits[:limit]
