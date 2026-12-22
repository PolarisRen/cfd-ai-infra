"""Read-only knowledge-map projections for the CFD workbench.

Two curated, offline JSON snapshots live under ``docs/``:

* ``internal_v0`` - internal project knowledge map v0 (status + theme schema)
* ``pilot_review`` - review-paper knowledge-map pilot (kind + evidence schema)

This module is a small, read-only adapter.  It never writes, never accepts a
caller-supplied path, and always resolves a fixed whitelist of map ids.  The
projection separates a node's evidence/status semantics from its kind, marks
the pilot's project-mapping links as ``suggested_unverified`` (amber dashed),
and strips host absolute paths from every returned string.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_LIST = "cfdautopipe.knowledge_maps.v1"
SCHEMA_DETAIL = "cfdautopipe.knowledge_map.v1"
MAX_MAP_BYTES = 8 * 1024 * 1024
MAX_LIST_ITEMS = 120

# Fixed whitelist: map id -> (kind, relative path segments, default short title).
_MAP_SPECS: Dict[str, Dict[str, Any]] = {
    "internal_v0": {
        "kind": "internal",
        "rel": ("docs", "知识地图_内部_v0", "内网知识地图_数据.json"),
        "short_title": "内部知识网 v0",
    },
    "pilot_review": {
        "kind": "pilot",
        "rel": ("docs", "知识地图_试点", "综述知识地图_数据.json"),
        "short_title": "论文试点地图",
    },
}
MAP_IDS: Tuple[str, ...] = ("internal_v0", "pilot_review")

_CACHE: Dict[Tuple[str, str], Tuple[Tuple[int, int], Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()

_ALLOWED_TONES = {
    "indigo", "blue", "slate", "amber", "sky", "violet", "cyan",
    "sand", "magenta", "rose", "teal", "navy",
}
_SAFE_ROOTS = {
    "data", "docs", "runs", "output", "projects", "knowledge", "examples",
    "integrations", "cfdautopipe", "tests", "scripts",
}
# A drive prefix may sit directly next to CJK text (where ``\b`` does not fire),
# so only exclude a preceding ASCII letter: that avoids treating the last letter
# of an ``http://`` / ``https://`` scheme as a drive.  ``(?![\\/])`` also keeps
# ``x://...`` style URI text out of the drive matcher.
_DRIVE_RE = re.compile(r"(?i)(?<![A-Za-z])[A-Za-z]:[\\/](?![\\/])[^\s\"'<>|]*")
# Forward-slash UNC uses the same leading ``//host/share`` form as a
# protocol-relative URL.  Exclude scheme colons (``http://`` etc.) and adjacent
# path slashes, then redact the ambiguous ``//host/...`` form as a UNC path:
# failing closed is safer than preserving an internal server/share name.
_FWD_UNC_RE = re.compile(r"(?<![A-Za-z0-9:/\\])//[^/\\\s\"'<>|]+/[^\s\"'<>|]+")
_UNC_RE = re.compile(r"\\\\[^\\/\s\"'<>|]+\\[^\s\"'<>|]+")


class _SchemaError(ValueError):
    """Internal marker: the JSON snapshot failed basic map validation."""


def _tone(value: Any) -> str:
    tone = str(value or "").strip().lower()
    return tone if tone in _ALLOWED_TONES else "slate"


def _text(value: Any, *, max_len: int = 8000) -> str:
    """Return display-safe text with host absolute paths rewritten relatively."""
    if value is None:
        return ""
    s = str(value)

    def _replace(match: "re.Match[str]") -> str:
        original = match.group(0)
        is_unc = original.startswith("//") or original.startswith("\\\\")
        parts = [p for p in original.replace("\\", "/").split("/") if p and not re.match(r"^[A-Za-z]:$", p)]
        if is_unc:
            # Never let the host fall through into the fallback form.  Keep at
            # most the share name when the UNC match has no deeper component.
            share = parts[1] if len(parts) > 1 else ""
            tail = parts[2:] if len(parts) > 2 else []
            if not tail:
                return ("…/" + share) if share else "…"
            parts = tail
        if not parts:
            return ""
        for i, part in enumerate(parts):
            if part.lower() in _SAFE_ROOTS:
                return "/".join(parts[i:])
        return "…/" + "/".join(parts[-2:]) if len(parts) > 1 else "…/" + parts[-1]

    s = _DRIVE_RE.sub(_replace, s)
    s = _FWD_UNC_RE.sub(_replace, s)
    s = _UNC_RE.sub(_replace, s)
    if len(s) > max_len:
        s = s[: max(0, max_len - 1)] + "…"
    return s


def _path_text(value: Any) -> str:
    s = _text(value, max_len=400).strip()
    if not s:
        return ""
    if not re.match(r"^[A-Za-z]:[\\/]", s) and not s.startswith("/") and "\\" in s:
        s = s.replace("\\", "/")
    return s


def _str_list(value: Any, *, max_items: int = MAX_LIST_ITEMS) -> List[str]:
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value[:max_items]:
        if isinstance(item, str):
            s = _text(item, max_len=600).strip()
            if s:
                out.append(s)
    return out


def _paths_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value[:MAX_LIST_ITEMS]:
        if isinstance(item, str):
            s = _path_text(item)
            if s:
                out.append(s)
    return out


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _error_payload(code: str, message: str, http_status: int) -> Dict[str, Any]:
    return {
        "ok": False,
        "error": {"code": code, "message": message},
        "http_status": http_status,
    }


def _file_path(map_id: str, root: Optional[Path] = None) -> Optional[Path]:
    spec = _MAP_SPECS.get(map_id)
    if spec is None:
        return None
    base = Path(root).resolve() if root is not None else ROOT
    return base.joinpath(*spec["rel"])


# ---------------------------------------------------------------------------
# Schema adaptation constants for the review-paper pilot (the source JSON has
# kinds/evidence_status/relations but no meta definitions block).
# ---------------------------------------------------------------------------
_PILOT_KIND_LABELS = {
    "root_review": "根综述",
    "theme": "主题",
    "method": "方法",
    "finding": "发现",
    "gap": "空白/展望",
    "direction": "试点方向",
    "project_anchor": "项目锚点",
}
_PILOT_KIND_TAGS = {
    "root_review": "综",
    "theme": "题",
    "method": "法",
    "finding": "发",
    "gap": "空",
    "direction": "向",
    "project_anchor": "项",
}
_PILOT_GROUPS = {
    "root_review": ("paper_root", "根综述", 1),
    "theme": ("paper_themes", "研究主题", 2),
    "method": ("paper_methods", "方法与证据", 3),
    "finding": ("paper_findings", "发现 · 空白/展望", 4),
    "gap": ("paper_findings", "发现 · 空白/展望", 4),
    "project_anchor": ("project_anchors", "项目锚点", 5),
    "direction": ("directions", "试点方向 · 待确认", 6),
}
_PILOT_STATUS = {
    "externally_verified_quote": {
        "label": "外部核验 · 短引文", "symbol": "引", "shape": "seal", "tone": "blue",
        "description": "论文原文短引文，已按源综述定位核验；仅代表论文所述范围，不代表平台 CFD 验证或已验收功能。",
    },
    "externally_verified_paraphrase": {
        "label": "外部核验 · 释义", "symbol": "释", "shape": "circle", "tone": "blue",
        "description": "对源综述的释义，已按页码/章节定位核验；仅代表论文所述范围。",
    },
    "project_fact": {
        "label": "项目内部事实", "symbol": "项", "shape": "square", "tone": "indigo",
        "description": "当前内部文档支持的项目事实；不是外部论文证据，也不是平台验证级结论。",
    },
    "suggested_unverified": {
        "label": "试点映射 · 待确认", "symbol": "待", "shape": "dashedDiamond", "tone": "amber",
        "description": "试点方向或映射建议，待人工确认；不是论文结论，不是平台已验证证据，也不代表能力升级或验收。",
    },
}
_PILOT_RELATIONS = {
    "includes": {"label": "包含", "semantics": "源综述内部的主题包含关系（论文结构）。"},
    "supports": {"label": "支撑", "semantics": "主题对方法/发现的论文内部支撑关系（论文结构）。"},
    "has_gap": {"label": "指出空白/展望", "semantics": "主题指向研究空白或作者未来展望（论文内部结构）。"},
    "relates_to_project": {"label": "关联项目", "semantics": "试点映射：把论文内容关联到内部项目锚点，待人工确认。"},
    "suggests_application": {"label": "提示可能应用", "semantics": "试点建议：可能的应用/研究方向，待人工确认；不是已实现、已验证或论文结论。"},
}
_PILOT_EDGE_STATUS = {
    "determined": {
        "label": "论文内部结构（确定）", "line": "solid",
        "description": "源综述内部的主题/方法/发现/空白结构边；源 schema 不给 evidence_status，按论文结构绘制实线。",
    },
    "suggested_unverified": {
        "label": "待确认建议", "line": "dashed",
        "description": "项目映射边：suggested_unverified；地图上用琥珀虚线并标注待确认，不得当作论文结论、已实现或已验证证据。",
    },
}
_PILOT_PAPER_RELATIONS = {"includes", "supports", "has_gap"}
_PILOT_PROJECT_KINDS = {"direction", "project_anchor"}


def _normalize_definitions(raw: Any, pilot: bool, meta: Mapping[str, Any]) -> Dict[str, Any]:
    if pilot:
        return {
            "kinds": {k: {"label": v, "tag": _PILOT_KIND_TAGS.get(k, "?")} for k, v in _PILOT_KIND_LABELS.items()},
            "themes": {},
            "statuses": {k: dict(v) for k, v in _PILOT_STATUS.items()},
            "relations": {k: dict(v) for k, v in _PILOT_RELATIONS.items()},
            "edge_statuses": {k: dict(v) for k, v in _PILOT_EDGE_STATUS.items()},
            "legend_notes": [
                "论文节点、项目锚点与试点方向分开标记；颜色、符号与文字同时使用，颜色不是唯一语义载体。",
                "实线 = 论文内部结构/项目事实；琥珀虚线 = 试点映射待确认（suggested_unverified），不是论文结论或已验证证据。",
                "本页不设绿色状态节点；没有平台级验证结论，也不代表 knowledge/ 已核验证据入库。",
                "离线数据快照，只读展示；不连接实时系统，不自动更新。",
            ],
        }
    defs = raw if isinstance(raw, Mapping) else {}
    meta_defs = meta if isinstance(meta, Mapping) else {}
    kinds: Dict[str, Any] = {}
    for k, v in (meta_defs.get("kind_definitions") or {}).items():
        if isinstance(v, Mapping):
            kinds[_text(str(k), max_len=160)] = {"label": _text(v.get("label") or k, max_len=120), "description": _text(v.get("description"), max_len=600)}
    themes: Dict[str, Any] = {}
    for k, v in (meta_defs.get("theme_definitions") or {}).items():
        if isinstance(v, Mapping):
            themes[_text(str(k), max_len=160)] = {
                "label": _text(v.get("label") or k, max_len=120),
                "short": _text(v.get("short") or v.get("label") or k, max_len=80),
                "order": _int_or_none(v.get("order")) if _int_or_none(v.get("order")) is not None else 99,
                "description": _text(v.get("description"), max_len=600),
            }
    statuses: Dict[str, Any] = {}
    for k, v in (meta_defs.get("status_definitions") or {}).items():
        if isinstance(v, Mapping):
            statuses[_text(str(k), max_len=160)] = {
                "label": _text(v.get("label") or k, max_len=120),
                "symbol": _text(v.get("symbol") or "·", max_len=4),
                "shape": _text(v.get("shape") or "circle", max_len=30),
                "tone": _tone(v.get("tone")),
                "description": _text(v.get("description"), max_len=800),
            }
    relations: Dict[str, Any] = {}
    for k, v in (meta_defs.get("relation_definitions") or {}).items():
        if isinstance(v, Mapping):
            relations[_text(str(k), max_len=160)] = {"label": _text(v.get("label") or k, max_len=120), "semantics": _text(v.get("semantics"), max_len=600)}
    edge_statuses: Dict[str, Any] = {}
    for k, v in (meta_defs.get("edge_evidence_status_definitions") or {}).items():
        if isinstance(v, Mapping):
            edge_statuses[_text(str(k), max_len=160)] = {
                "label": _text(v.get("label") or k, max_len=120),
                "line": "dashed" if str(v.get("line") or "") == "dashed" else "solid",
                "description": _text(v.get("description"), max_len=800),
            }
    return {
        "kinds": kinds,
        "themes": themes,
        "statuses": statuses,
        "relations": relations,
        "edge_statuses": edge_statuses,
        "legend_notes": _str_list(meta_defs.get("legend_notes"), max_items=30),
    }


def _normalize_nodes(raw_nodes: List[Any], spec: Mapping[str, Any], defs: Mapping[str, Any], warnings: List[str]) -> List[Dict[str, Any]]:
    pilot = spec["kind"] == "pilot"
    seen: set = set()
    nodes: List[Dict[str, Any]] = []
    skipped = 0
    for item in raw_nodes:
        if not isinstance(item, Mapping):
            skipped += 1
            continue
        nid = _text(item.get("id"), max_len=160).strip()
        if not nid or nid in seen:
            skipped += 1
            continue
        seen.add(nid)
        label = _text(item.get("label") or nid, max_len=400).strip() or nid
        kind = _text(item.get("kind") or "other", max_len=60)
        kind_label = _text((defs["kinds"].get(kind) or {}).get("label") or (_PILOT_KIND_LABELS.get(kind) if pilot else "") or kind, max_len=120)
        common: Dict[str, Any] = {
            "id": nid,
            "label": label,
            "kind": kind,
            "kind_label": kind_label,
            "summary": _text(item.get("summary"), max_len=6000),
            "caveat": _text(item.get("caveat"), max_len=3000),
            "notes": _text(item.get("notes"), max_len=3000),
            "period": _text(item.get("period"), max_len=300),
            "locator": _text(item.get("locator") or item.get("source_locator"), max_len=500),
            "source_paths": _paths_list(item.get("source_paths")),
        }
        if pilot:
            raw_status = _text(item.get("evidence_status"), max_len=80)
            status_def = defs["statuses"].get(raw_status)
            if status_def is None:
                if raw_status:
                    warnings.append("node_unknown_evidence_status")
                raw_status = "suggested_unverified"
                status_def = defs["statuses"][raw_status]
                common["status_unverified"] = True
            group_key, group_label, group_order = _PILOT_GROUPS.get(kind, ("other", kind_label, 9))
            common.update({
                "theme": "",
                "theme_label": "",
                "status": raw_status,
                "status_label": status_def["label"],
                "status_symbol": status_def["symbol"],
                "status_tone": _tone(status_def.get("tone")),
                "status_shape": status_def["shape"],
                "status_description": status_def.get("description", ""),
                "symbol": _PILOT_KIND_TAGS.get(kind, "?"),
                "evidence_status": raw_status,
                "evidence_label": status_def["label"],
                "evidence_class": "suggested" if raw_status == "suggested_unverified" else "evidenced",
                "group_key": group_key,
                "group_label": group_label,
                "group_order": group_order,
                "parent": _text(item.get("parent"), max_len=160),
                "evidence_quote": _text(item.get("evidence_quote"), max_len=4000),
                "project_link": _text(item.get("project_link"), max_len=400),
                "pdf_pages": [n for n in (item.get("pdf_pages") if isinstance(item.get("pdf_pages"), list) else []) if isinstance(n, int) and not isinstance(n, bool) and n >= 0][:60],
                "project_anchor_ids": _str_list(item.get("project_anchor_ids"), max_items=30),
                "basis_node_ids": _str_list(item.get("basis_node_ids"), max_items=30),
                "related_decisions": [],
                "lessons": [],
            })
        else:
            status_key = _text(item.get("status") or "unknown", max_len=80)
            status_def = defs["statuses"].get(status_key)
            if status_def is None:
                if status_key != "unknown":
                    warnings.append("node_unknown_status")
                status_def = {
                    "label": (status_key if status_key != "unknown" else "状态未声明"),
                    "symbol": "?", "shape": "circle", "tone": "slate", "description": "",
                }
            theme_key = _text(item.get("theme") or "other", max_len=80)
            theme_def = defs["themes"].get(theme_key)
            if theme_def is None:
                theme_def = {"label": theme_key, "short": theme_key, "order": 99}
            ev_key = _text(item.get("evidence_status"), max_len=80)
            common.update({
                "theme": theme_key,
                "theme_label": theme_def["label"],
                "status": status_key,
                "status_label": status_def["label"],
                "status_symbol": status_def["symbol"],
                "status_tone": _tone(status_def.get("tone")),
                "status_shape": status_def.get("shape") or "circle",
                "status_description": status_def.get("description", ""),
                "symbol": status_def["symbol"],
                "evidence_status": ev_key,
                "evidence_label": "",
                "evidence_class": "suggested" if status_key in ("pending_input", "candidate_draft", "experimental_unverified", "suggested_unverified") else "evidenced",
                "group_key": theme_key,
                "group_label": theme_def["label"],
                "group_order": theme_def["order"],
                "parent": "",
                "evidence_quote": "",
                "project_link": "",
                "pdf_pages": [],
                "project_anchor_ids": [],
                "basis_node_ids": [],
                "related_decisions": _str_list(item.get("related_decisions"), max_items=30),
                "lessons": _str_list(item.get("lessons"), max_items=30),
            })
        nodes.append(common)
    if not nodes:
        raise _SchemaError("no valid nodes")
    if skipped:
        warnings.append("malformed_nodes_skipped:%d" % skipped)
    return nodes


def _normalize_edges(raw_edges: List[Any], pilot: bool, defs: Mapping[str, Any], node_map: Mapping[str, Mapping[str, Any]], warnings: List[str]) -> List[Dict[str, Any]]:
    edges: List[Dict[str, Any]] = []
    seen_ids: set = set()
    skipped = 0
    dangling = 0
    for idx, item in enumerate(raw_edges):
        if not isinstance(item, Mapping):
            skipped += 1
            continue
        source, target = _text(item.get("source"), max_len=160).strip(), _text(item.get("target"), max_len=160).strip()
        relation = _text(item.get("relation"), max_len=100).strip()
        if not source or not target or not relation:
            skipped += 1
            continue
        if source not in node_map or target not in node_map:
            dangling += 1
            continue
        if source == target:
            skipped += 1
            continue
        raw_ev = _text(item.get("evidence_status"), max_len=80).strip()
        if pilot:
            if raw_ev == "suggested_unverified":
                ev_key, ev_class = "suggested_unverified", "suggested"
            elif not raw_ev and relation in _PILOT_PAPER_RELATIONS and node_map[source]["kind"] not in _PILOT_PROJECT_KINDS and node_map[target]["kind"] not in _PILOT_PROJECT_KINDS:
                ev_key, ev_class = "determined", "evidenced"
            else:
                # Unknown/explicitly asserted status on a pilot mapping edge is
                # never promoted to solid/verified: show it as pending.
                ev_key, ev_class = "suggested_unverified", "suggested"
                warnings.append("edge_unconfirmed_downgraded")
            ev_def = defs["edge_statuses"].get(ev_key) or _PILOT_EDGE_STATUS["suggested_unverified"]
        else:
            if raw_ev == "evidenced":
                ev_key, ev_class = "evidenced", "evidenced"
            elif raw_ev == "suggested_unverified":
                ev_key, ev_class = "suggested_unverified", "suggested"
            else:
                ev_key, ev_class = "suggested_unverified", "suggested"
                warnings.append("edge_missing_or_unknown_status_downgraded")
            ev_def = defs["edge_statuses"].get(ev_key) or {
                "label": ("有依据" if ev_key == "evidenced" else "待确认建议"),
                "line": ("solid" if ev_key == "evidenced" else "dashed"),
                "description": "",
            }
        line = "dashed" if ev_class == "suggested" else "solid"
        rel_def = defs["relations"].get(relation) or {"label": relation, "semantics": ""}
        eid = _text(item.get("id") or ("p%d" % (idx + 1)), max_len=120).strip() or ("e%d" % (idx + 1))
        if not pilot and not str(item.get("id") or "").strip():
            eid = "e%02d" % (idx + 1)
        while eid in seen_ids:
            eid += "_" + str(idx + 1)
        seen_ids.add(eid)
        edges.append({
            "id": eid,
            "source": source,
            "target": target,
            "source_label": node_map[source]["label"],
            "target_label": node_map[target]["label"],
            "relation": relation,
            "relation_label": rel_def.get("label") or relation,
            "relation_semantics": rel_def.get("semantics") or "",
            "evidence_status": ev_key,
            "evidence_label": ev_def.get("label") or ev_key,
            "evidence_description": ev_def.get("description") or "",
            "evidence_class": ev_class,
            "line": line,
            "pending": ev_class == "suggested",
            "rationale": _text(item.get("rationale"), max_len=2000),
            "source_paths": _paths_list(item.get("source_paths")),
        })
    if skipped:
        warnings.append("malformed_edges_skipped:%d" % skipped)
    if dangling:
        warnings.append("edges_with_unknown_endpoints_skipped:%d" % dangling)
    return edges


def _normalize_reading_paths(raw_paths: Any, pilot: bool, node_map: Mapping[str, Mapping[str, Any]], warnings: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw_paths, list):
        if raw_paths is not None:
            warnings.append("reading_paths_not_a_list")
        return out
    for idx, item in enumerate(raw_paths):
        if not isinstance(item, Mapping):
            continue
        raw_steps = item.get("steps") if isinstance(item.get("steps"), list) else []
        if not raw_steps and isinstance(item.get("node_ids"), list):
            raw_steps = [{"node": nid, "note": ""} for nid in item.get("node_ids") or []]
        steps: List[Dict[str, Any]] = []
        skipped = 0
        for step in raw_steps:
            if isinstance(step, str):
                nid, note = step, ""
            elif isinstance(step, Mapping):
                nid, note = step.get("node") or step.get("node_id") or step.get("id"), step.get("note") or ""
            else:
                skipped += 1
                continue
            nid = _text(nid, max_len=160).strip()
            if not nid or nid not in node_map:
                skipped += 1
                continue
            steps.append({"index": len(steps), "node": nid, "label": node_map[nid]["label"], "note": _text(note, max_len=1200)})
        if skipped:
            warnings.append("reading_path_steps_skipped:%d" % skipped)
        if not steps:
            continue
        out.append({
            "id": _text(item.get("id") or ("path_%d" % (idx + 1)), max_len=120),
            "title": _text(item.get("title") or ("路线 %d" % (idx + 1)), max_len=300),
            "description": _text(item.get("description"), max_len=2000),
            "audience": _text(item.get("audience"), max_len=300),
            "minutes": _int_or_none(item.get("minutes")),
            "steps": steps,
            "node_ids": [s["node"] for s in steps],
        })
    return out


def _normalize_timeline(raw: Any, defs: Mapping[str, Any], node_map: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        status = _text(item.get("status") or "unknown", max_len=80)
        sd = defs["statuses"].get(status) or {}
        out.append({
            "id": _text(item.get("id") or ("tl%02d" % (idx + 1)), max_len=80),
            "at": _text(item.get("at"), max_len=80),
            "title": _text(item.get("title"), max_len=500),
            "status": status,
            "status_label": _text(sd.get("label") or status, max_len=120),
            "status_symbol": _text(sd.get("symbol") or "·", max_len=4),
            "status_tone": _tone(sd.get("tone")),
            "summary": _text(item.get("summary"), max_len=3000),
            "node_ids": [n for n in _str_list(item.get("node_ids"), max_items=30) if n in node_map],
            "source_paths": _paths_list(item.get("source_paths")),
        })
    return out


def _normalize_lessons(raw: Any, node_map: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        out.append({
            "id": _text(item.get("id") or ("L%d" % (idx + 1)), max_len=80),
            "title": _text(item.get("title"), max_len=500),
            "period": _text(item.get("period"), max_len=200),
            "what_happened": _text(item.get("what_happened"), max_len=4000),
            "lesson": _text(item.get("lesson"), max_len=3000),
            "guard_now": _text(item.get("guard_now"), max_len=3000),
            "node_ids": [n for n in _str_list(item.get("node_ids"), max_items=30) if n in node_map],
            "source_paths": _paths_list(item.get("source_paths")),
        })
    return out


def _normalize_questions(raw: Any, defs: Mapping[str, Any], node_map: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        status = _text(item.get("status") or "unknown", max_len=80)
        sd = defs["statuses"].get(status) or {}
        out.append({
            "id": _text(item.get("id") or ("OQ%02d" % (idx + 1)), max_len=80),
            "question": _text(item.get("question"), max_len=1200),
            "detail": _text(item.get("detail"), max_len=3000),
            "status": status,
            "status_label": _text(sd.get("label") or status, max_len=120),
            "status_symbol": _text(sd.get("symbol") or "?", max_len=4),
            "status_tone": _tone(sd.get("tone")),
            "node_ids": [n for n in _str_list(item.get("node_ids"), max_items=30) if n in node_map],
            "source_paths": _paths_list(item.get("source_paths")),
        })
    return out


def _normalize_change_log(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:50]:
        if not isinstance(item, Mapping):
            continue
        out.append({
            "version": _text(item.get("version"), max_len=80),
            "date": _text(item.get("date"), max_len=80),
            "data_cut": _text(item.get("data_cut"), max_len=200),
            "summary": _text(item.get("summary"), max_len=2000),
            "notes": _text(item.get("notes"), max_len=1200),
        })
    return out


def _normalize_map(map_id: str, spec: Mapping[str, Any], raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise _SchemaError("root is not an object")
    raw_nodes, raw_edges = raw.get("nodes"), raw.get("edges")
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise _SchemaError("nodes/edges must be lists")
    pilot = spec["kind"] == "pilot"
    meta = raw.get("meta") if isinstance(raw.get("meta"), Mapping) else {}
    defs = _normalize_definitions(meta, pilot, meta)
    warnings: List[str] = []
    nodes = _normalize_nodes(raw_nodes, spec, defs, warnings)
    node_map = {n["id"]: n for n in nodes}
    edges = _normalize_edges(raw_edges, pilot, defs, node_map, warnings)
    reading_paths = _normalize_reading_paths(raw.get("reading_paths"), pilot, node_map, warnings)
    timeline = _normalize_timeline(raw.get("timeline"), defs, node_map) if not pilot else []
    lessons = _normalize_lessons(raw.get("lessons"), node_map) if not pilot else []
    open_questions = _normalize_questions(raw.get("open_questions"), defs, node_map) if not pilot else []
    change_log = _normalize_change_log(raw.get("change_log")) if not pilot else []
    evidenced_n = sum(1 for e in edges if e["evidence_class"] == "evidenced")
    suggested_n = sum(1 for e in edges if e["evidence_class"] == "suggested")
    pending_nodes = sum(1 for n in nodes if n["evidence_class"] == "suggested")
    if pilot:
        title = _text(meta.get("title") or "从栅格翼导弹CFD综述到弹体研究方向：知识地图试点", max_len=300)
        short_title = "论文试点地图 · 栅格翼导弹 CFD 综述"
        subtitle = _text(meta.get("purpose"), max_len=1000)
        version = _text(meta.get("schema_version") or "pilot/1.0", max_len=120)
        schema_version = version
        access_date = _text(meta.get("access_date"), max_len=80)
        data_cut = ("数据截止 " + access_date).strip() if access_date else ""
        data_cut_iso = access_date
        sampled_window = ""
        authority = "论文试点地图：论文结论、项目内部事实与试点映射分开标记；不是平台已验证功能或 knowledge/ 已核验证据。"
        boundary_statement = "；".join(_str_list(meta.get("not_covered_by_seed"), max_items=20))
        integration_note = "离线数据底座只读投影：论文试点地图；不连接实时系统，未接实时自动更新。"
        extra_meta = {
            "seed_title": _text(meta.get("seed_title"), max_len=500),
            "seed_doi": _text(meta.get("seed_doi"), max_len=120),
            "license": _text(meta.get("license"), max_len=120),
            "seed_evidence_tier": _text(meta.get("seed_evidence_tier"), max_len=300),
            "not_platform_verified": bool(meta.get("not_platform_verified", True)),
            "semantics_notes": [
                {"key": _text(k, max_len=200), "text": _text(v, max_len=2000)}
                for k, v in (meta.get("semantics_notes") if isinstance(meta.get("semantics_notes"), Mapping) else {}).items()
            ],
        }
    else:
        title = _text(meta.get("title") or "内部项目知识地图 v0", max_len=300)
        short_title = _text(meta.get("short_title") or "内部项目知识网 v0", max_len=120)
        subtitle = _text(meta.get("subtitle") or meta.get("purpose"), max_len=1000)
        version = _text(meta.get("version") or "v0", max_len=80)
        schema_version = _text(meta.get("schema_version"), max_len=120)
        data_cut = _text(meta.get("data_cut"), max_len=200)
        data_cut_iso = _text(meta.get("data_cut_iso"), max_len=80)
        sampled_window = _text(meta.get("sampled_window"), max_len=400)
        authority = _text(meta.get("authority"), max_len=1000)
        boundary_statement = _text(meta.get("boundary_statement"), max_len=2000)
        integration_note = "离线数据底座只读投影（内部知识网 v0）：不连接实时系统，未接实时自动更新；页面不写入、不修改源 JSON。"
        extra_meta = {
            "purpose": _text(meta.get("purpose"), max_len=1200),
            "version_date": _text(meta.get("version_date"), max_len=80),
            "non_authoritative": bool(meta.get("non_authoritative", True)),
            "curated_snapshot": bool(meta.get("curated_snapshot", True)),
            "maintenance_note": _text(meta.get("maintenance_note"), max_len=1200),
        }
    counts = {
        "nodes": len(nodes),
        "edges": len(edges),
        "evidenced_edges": evidenced_n,
        "suggested_edges": suggested_n,
        "pending_nodes": pending_nodes,
        "reading_paths": len(reading_paths),
        "timeline": len(timeline),
        "lessons": len(lessons),
        "open_questions": len(open_questions),
    }
    return {
        "ok": True,
        "schema": SCHEMA_DETAIL,
        "read_only": True,
        "map_id": map_id,
        "kind": spec["kind"],
        "title": title,
        "short_title": spec.get("short_title") or short_title,
        "subtitle": subtitle,
        "version": version,
        "schema_version": schema_version,
        "data_cut": data_cut,
        "data_cut_iso": data_cut_iso,
        "sampled_window": sampled_window,
        "authority": authority,
        "boundary_statement": boundary_statement,
        "integration_note": integration_note,
        "source_mode": "offline_snapshot",
        "snapshot": True,
        "live_auto_update": False,
        "counts": counts,
        "definitions": defs,
        "nodes": nodes,
        "edges": edges,
        "reading_paths": reading_paths,
        "timeline": timeline,
        "lessons": lessons,
        "open_questions": open_questions,
        "change_log": change_log,
        "extra_meta": extra_meta,
        "warnings": sorted(set(warnings)),
    }


def _summary_from_payload(payload: Mapping[str, Any], spec: Mapping[str, Any]) -> Dict[str, Any]:
    c = payload.get("counts") or {}
    return {
        "id": payload["map_id"],
        "title": payload.get("title", ""),
        "short_title": payload.get("short_title") or spec.get("short_title") or "",
        "subtitle": payload.get("subtitle", ""),
        "kind": spec["kind"],
        "version": payload.get("version", ""),
        "schema_version": payload.get("schema_version", ""),
        "data_cut": payload.get("data_cut", ""),
        "data_cut_iso": payload.get("data_cut_iso", ""),
        "node_count": int(c.get("nodes") or 0),
        "edge_count": int(c.get("edges") or 0),
        "evidenced_edge_count": int(c.get("evidenced_edges") or 0),
        "suggested_edge_count": int(c.get("suggested_edges") or 0),
        "reading_path_count": int(c.get("reading_paths") or 0),
        "timeline_count": int(c.get("timeline") or 0),
        "lesson_count": int(c.get("lessons") or 0),
        "open_question_count": int(c.get("open_questions") or 0),
        "read_only": True,
        "available": True,
        "live_auto_update": False,
        "source_mode": "offline_snapshot",
        "error": None,
    }


def _load_map(map_id: str, *, root: Optional[Path] = None) -> Dict[str, Any]:
    spec = _MAP_SPECS.get(map_id)
    if spec is None:
        return {"ok": False, "not_found": True, "message": "knowledge map not found", "http_status": 404}
    path = _file_path(map_id, root)
    if path is None:
        return {"ok": False, "not_found": True, "message": "knowledge map not found", "http_status": 404}
    try:
        st = path.stat()
    except FileNotFoundError:
        return _error_payload("map_unavailable", "knowledge map data is currently unavailable", 503)
    except OSError:
        return _error_payload("map_unavailable", "knowledge map data is currently unavailable", 503)
    if not path.is_file():
        return _error_payload("map_unavailable", "knowledge map data is currently unavailable", 503)
    if st.st_size > MAX_MAP_BYTES:
        return _error_payload("map_invalid", "knowledge map data failed validation", 500)
    signature = (int(st.st_mtime_ns), int(st.st_size))
    cache_key = (map_id, str(path))
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
    if cached and cached[0] == signature:
        return cached[1]
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _error_payload("map_unavailable", "knowledge map data is currently unavailable", 503)
    except (OSError, UnicodeError):
        return _error_payload("map_invalid", "knowledge map data failed validation", 500)
    try:
        raw = json.loads(text)
    except (ValueError, TypeError):
        return _error_payload("map_invalid", "knowledge map data failed validation", 500)
    try:
        payload = _normalize_map(map_id, spec, raw)
    except _SchemaError:
        return _error_payload("map_invalid", "knowledge map data failed validation", 500)
    except Exception:  # noqa: BLE001 - never leak paths or tracebacks to the API
        return _error_payload("map_invalid", "knowledge map data failed validation", 500)
    with _CACHE_LOCK:
        _CACHE[cache_key] = (signature, payload)
    return payload


def get_map(map_id: Any, *, root: Optional[Path] = None) -> Dict[str, Any]:
    """Return one normalized map by whitelisted id (never raises for callers)."""
    try:
        mid = str(map_id or "").strip()
        if mid not in _MAP_SPECS:
            return {"ok": False, "not_found": True, "message": "knowledge map not found", "http_status": 404}
        return _load_map(mid, root=root)
    except Exception:  # noqa: BLE001
        return _error_payload("maps_unavailable", "knowledge maps are temporarily unavailable", 503)


def list_maps(*, root: Optional[Path] = None) -> Dict[str, Any]:
    """List the two whitelisted maps with availability and counts (no paths)."""
    maps: List[Dict[str, Any]] = []
    try:
        for mid in MAP_IDS:
            spec = _MAP_SPECS[mid]
            payload = _load_map(mid, root=root)
            if payload.get("ok") is True:
                maps.append(_summary_from_payload(payload, spec))
            else:
                err = payload.get("error") if isinstance(payload.get("error"), Mapping) else {}
                maps.append({
                    "id": mid,
                    "title": spec["short_title"],
                    "short_title": spec["short_title"],
                    "subtitle": "",
                    "kind": spec["kind"],
                    "version": "",
                    "schema_version": "",
                    "data_cut": "",
                    "data_cut_iso": "",
                    "node_count": 0, "edge_count": 0, "evidenced_edge_count": 0, "suggested_edge_count": 0,
                    "reading_path_count": 0, "timeline_count": 0, "lesson_count": 0, "open_question_count": 0,
                    "read_only": True, "available": False, "live_auto_update": False, "source_mode": "offline_snapshot",
                    "error": {"code": str(err.get("code") or "map_unavailable"), "message": str(err.get("message") or "knowledge map data is currently unavailable")},
                })
        return {"ok": True, "schema": SCHEMA_LIST, "read_only": True, "maps": maps}
    except Exception:  # noqa: BLE001
        return {"ok": False, "message": "knowledge maps are temporarily unavailable", "maps": []}


__all__ = ["ROOT", "MAP_IDS", "SCHEMA_LIST", "SCHEMA_DETAIL", "list_maps", "get_map"]
