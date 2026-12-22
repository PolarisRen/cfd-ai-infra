"""Read-only verified-evidence service and citation/reference exports.

Scope (deliberately small and evidence-first):
* browse/search/select only evidence whose item *and* source status is ``verified``;
* expose copyable citation, full reference, locator, claim/quote, scope/caveats;
* export an evidence pack as Markdown/text/JSON and references as RIS, BibTeX or
  simple EndNote XML for EndNote/Zotero/Word/report consumers;
* never read ``knowledge/leads.md``, never return catalog ``file`` paths, notes or
  rights text, and never write to the knowledge base.

Existing ``kb.search_kb`` / ``kb.search_knowledge`` behaviour is untouched.
Use by the local HTTP bridge or directly::

    from cfdautopipe.knowledge_service import build_evidence_pack, get_evidence
    pack = build_evidence_pack(ids=["ARL-4929-002", "ARL-4929-006"])
    print(pack["markdown"])

    python -m cfdautopipe.knowledge_service --ids ARL-4929-002 --format markdown
    python -m cfdautopipe.kb export --topic farfield --format ris
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from xml.etree import ElementTree as ET

from cfdautopipe import kb

VERSION = "1.0"
PACK_SCHEMA = "cfdautopipe.knowledge.evidence_pack.v1"
MAX_QUERY_LEN = 256
MAX_FILTER_LEN = 80
MAX_EXPORT_ITEMS = 200
MAX_SEARCH_SCAN = 10000
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

EMPTY_MESSAGE = "未找到已核验证据（no verified evidence found）；不要用记忆补引用。"

FORMAT_CONTENT_TYPES = {
    "json": "application/json; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "text": "text/plain; charset=utf-8",
    "bibtex": "application/x-bibtex; charset=utf-8",
    "ris": "application/x-research-info-systems; charset=utf-8",
    "endnote_xml": "application/xml; charset=utf-8",
}
_FORMAT_ALIASES = {
    "json": "json",
    "markdown": "markdown", "md": "markdown",
    "text": "text", "txt": "text", "plain": "text",
    "bibtex": "bibtex", "bib": "bibtex",
    "ris": "ris",
    "endnote_xml": "endnote_xml", "endnote": "endnote_xml",
    "endnote-xml": "endnote_xml", "xml": "endnote_xml",
}

POLICY = {
    "read_only": True,
    "policy_ref": "knowledge/CITATION_POLICY.md",
    "verified_meaning": (
        "status=verified 表示来源登记和证据条目已按知识库 CITATION_POLICY 完成来源、引文与定位核验；"
        "它不等于 CFD 验证等级（V&V），不证明任何算例、网格、模型、求解或报告结论正确。"
    ),
    "cannot_claim": [
        "不得把 verified 写成“已通过 CFD 验证/达到验证级/本算例获外部实验验证”。",
        "vendor_primary 只对软件自身行为、界面、实现说明有效，不替代独立验证。",
        "secondary 只作背景/方法线索，关键结论应回溯原始文献。",
        "internal 只是项目内部记录或内部观察，不是外部验证。",
        "不得超出本条 scope/caveats 所限定的模型、工况、几何和求解器边界；support=inference 必须标为推断并写明前提。",
        "未入库的 leads/搜索摘要不是证据，不得据此生成引用或结论。",
        "引用与导出只证明知识库中已核验条目可被定位；改写、推断与工程采用由报告作者负责并保留边界。",
    ],
}

TRUST_POLICY = {
    "external_primary": {
        "label": "外部原始来源",
        "can_support": "同行评议原始论文、公开技术报告、原始数据；可用于主要理论/方法/基准依据，但受本条 scope/caveats 限制。",
        "do_not_claim": "不得写成超出原文工况、模型、几何或求解器的普适结论，也不等于本算例的 CFD 验证结果。",
    },
    "vendor_primary": {
        "label": "厂商原始文档",
        "can_support": "软件官方手册/帮助，只对其自身行为、界面、实现说明、字段语义有效；可用于工具行为与工作流依据。",
        "do_not_claim": "不替代独立验证，不作为物理模型精度或本算例正确性的证明。",
    },
    "internal": {
        "label": "项目内部记录",
        "can_support": "本项目产出的记录、内部对照与观察；用于复现说明、内部观察与工程决策，须标注非外部验证。",
        "do_not_claim": "不是外部实验/独立基准，不能写成外部验证通过。",
    },
    "secondary": {
        "label": "二手来源",
        "can_support": "综述、教材、转述；仅作方法背景与发现线索，关键结论应回溯原始文献。",
        "do_not_claim": "不得把综述转述当作原始实验/弹体验证或独立复现。",
    },
}

_KIND_META = {
    "journal_article": ("期刊论文", "literature"),
    "review_article": ("综述文章", "literature"),
    "report": ("公开技术报告", "report"),
    "vendor_manual": ("厂商手册", "vendor_manual"),
    "vendor_help": ("厂商帮助文档", "vendor_help"),
    "internal_record": ("项目内部记录", "internal_record"),
}
_SAFE_IDENTIFIER_KEYS = (
    "report_no", "doi", "url", "journal", "volume", "issue", "pages",
    "article_number", "arxiv", "available_online", "pages_formal",
    "pages_local_pdf",
)
_RIS_TYPES = {
    "journal_article": "JOUR", "review_article": "JOUR", "report": "RPRT",
    "vendor_manual": "BOOK", "vendor_help": "BOOK", "internal_record": "GEN",
}
_ENDNOTE_REF_TYPES = {
    "journal_article": ("Journal Article", "17"),
    "review_article": ("Journal Article", "17"),
    "report": ("Report", "30"),
    "vendor_manual": ("Book", "6"),
    "vendor_help": ("Book", "6"),
    "internal_record": ("Generic", "0"),
}


# ---------------------------------------------------------------------------
# Small sanitising/formatting helpers
# ---------------------------------------------------------------------------
def normalize_format(fmt: Any) -> str:
    """Return a canonical export format name or raise ``ValueError``."""
    key = _CONTROL_RE.sub("", str(fmt or "")).strip().lower()
    if key not in _FORMAT_ALIASES:
        raise ValueError(f"unsupported format: {key[:40]!r}")
    return _FORMAT_ALIASES[key]


def clean_query(value: Any, *, max_len: int = MAX_QUERY_LEN) -> str:
    """Strip control characters/outer whitespace and bound length (no path use)."""
    s = _CONTROL_RE.sub(" ", str(value if value is not None else ""))
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[:max_len].strip()
    return s


def _clean_text(value: Any, *, max_len: int | None = None) -> str:
    s = _CONTROL_RE.sub(" ", str(value if value is not None else ""))
    s = re.sub(r"\s+", " ", s).strip()
    if max_len is not None and len(s) > max_len:
        s = s[:max_len].rstrip()
    return s


def _safe_identifiers(source: Mapping[str, Any]) -> dict[str, str]:
    raw = source.get("identifiers")
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for key in _SAFE_IDENTIFIER_KEYS:
        val = raw.get(key)
        if val is None:
            continue
        text = _clean_text(val)
        if text:
            out[key] = text
    return out


def year_of(source: Mapping[str, Any]) -> str:
    issued = source.get("issued")
    match = re.match(r"\s*(\d{4})", str(issued or ""))
    return match.group(1) if match else "unknown"


def _venue_of(source: Mapping[str, Any]) -> str:
    ids = _safe_identifiers(source)
    return ids.get("journal") or _clean_text(source.get("publisher"))


def _trust_view(tier: Any) -> dict[str, str]:
    key = str(tier or "")
    entry = TRUST_POLICY.get(key, {
        "label": key or "未标明",
        "can_support": "见 knowledge/CITATION_POLICY.md；不得超出本条 scope/caveats。",
        "do_not_claim": "不得把该等级夸大为 CFD 验证通过或外部实验验证。",
    })
    return {"tier": key, "label": entry["label"], "can_support": entry["can_support"],
            "do_not_claim": entry["do_not_claim"]}


def reference_of(source: Mapping[str, Any]) -> str:
    """Assemble a deterministic full reference from existing catalog fields only."""
    ids = _safe_identifiers(source)
    creators = [_clean_text(c) for c in (source.get("creators") or []) if _clean_text(c)]
    authors = ", ".join(creators)
    year = year_of(source)
    year_text = "n.d." if year == "unknown" else year
    title = _clean_text(source.get("title")) or "(untitled)"
    text = f"{authors} ({year_text}). {title}." if authors else f"({year_text}). {title}."
    journal = ids.get("journal")
    if journal:
        detail = journal
        bits: list[str] = []
        volume, issue = ids.get("volume"), ids.get("issue")
        if volume:
            bits.append(str(volume) + (f"({issue})" if issue else ""))
        elif issue:
            bits.append(f"({issue})")
        pages = ids.get("pages") or ids.get("article_number") or ids.get("pages_formal")
        if pages:
            bits.append(str(pages))
        if bits:
            detail += ", " + ", ".join(bits)
        text += f" {detail}."
    else:
        publisher = _clean_text(source.get("publisher"))
        if publisher:
            text += f" {publisher}."
    report_no = ids.get("report_no")
    if report_no and report_no not in text:
        text += f" Report {report_no}."
    doi = ids.get("doi")
    if doi:
        if doi.lower().startswith("http"):
            text += f" {doi}."
        else:
            text += f" DOI: {doi}."
    elif ids.get("url"):
        text += f" {ids['url']}."
    elif ids.get("arxiv"):
        text += f" arXiv:{ids['arxiv']}."
    return _clean_text(text)


def locator_text(item: Mapping[str, Any]) -> str:
    """Human-readable rendering of every locator field present in the item."""
    loc = item.get("locator") or {}
    if not isinstance(loc, Mapping):
        return _clean_text(loc)
    parts: list[str] = []
    used: set[str] = set()

    def val_text(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            return ", ".join(str(v) for v in value)
        if isinstance(value, Mapping):
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        return str(value)

    def present(key: str) -> Any:
        val = loc.get(key)
        if val is None or val == "" or val == []:
            return None
        return val

    if present("pdf_page") is not None:
        start = present("pdf_page")
        end = present("pdf_page_end")
        if end is not None and str(end) != str(start):
            parts.append(f"PDF pp.{start}–{end}")
        else:
            parts.append(f"PDF p.{start}")
        used.update({"pdf_page", "pdf_page_end"})
    if present("printed_page") is not None:
        parts.append(f"printed p.{val_text(loc['printed_page'])}")
        used.add("printed_page")
    simple = (
        ("pages", "pages"), ("section", "section"), ("figure", "figure"),
        ("figures", "figures"), ("table", "table"), ("equations", "equations"),
        ("formula_note", "formula note"), ("line", "line"), ("lines", "lines"),
        ("path", "path"),
    )
    for key, label in simple:
        val = present(key)
        if val is None:
            continue
        parts.append(f"{label}: {val_text(val)}")
        used.add(key)
    for key in sorted(loc):
        if key in used or key == "pdf_page_end":
            continue
        val = present(key)
        if val is None:
            continue
        parts.append(f"{key}: {val_text(val)}")
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# Verified corpus and safe views
# ---------------------------------------------------------------------------
def _verified_corpus(kb_dir: str | Path | None = None) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Only items whose own status AND source status are ``verified``."""
    catalog = kb.load_catalog(kb_dir)
    items = kb.load_evidence(kb_dir)
    sources = {s.get("id"): s for s in (catalog.get("sources") or [])
               if isinstance(s, Mapping) and s.get("status") == "verified" and s.get("id")}
    verified: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, Mapping) or raw.get("status") != "verified":
            continue
        sid = raw.get("source_id")
        if sid not in sources:
            continue
        eid = raw.get("id")
        if not isinstance(eid, str) or not _ID_RE.match(eid):
            continue
        verified.append(dict(raw))
    return verified, sources


def source_view(source: Mapping[str, Any]) -> dict[str, Any]:
    """Safe bibliographic view (never exposes catalog file paths/notes/rights)."""
    sid = str(source.get("id") or "")
    kind = str(source.get("kind") or "")
    kind_label, source_type = _KIND_META.get(kind, (kind or "未标明", "other"))
    ids = _safe_identifiers(source)
    trust = _trust_view(source.get("trust_tier"))
    return {
        "id": sid,
        "title": _clean_text(source.get("title")),
        "creators": [_clean_text(c) for c in (source.get("creators") or []) if _clean_text(c)],
        "issued": source.get("issued"),
        "year": year_of(source),
        "publisher": _clean_text(source.get("publisher")),
        "kind": kind,
        "kind_label": kind_label,
        "source_type": source_type,
        "trust_tier": trust["tier"],
        "trust_label": trust["label"],
        "status": source.get("status"),
        "citation_short": _clean_text(source.get("citation_short")),
        "venue": _venue_of(source),
        "identifiers": ids,
        "bibtex_key": kb._bib_key(sid),
        "reference": reference_of(source),
    }


def evidence_view(item: Mapping[str, Any], source: Mapping[str, Any], *, score: int = 0) -> dict[str, Any]:
    """Read-only evidence card with legacy search fields plus citation details."""
    eid = str(item.get("id") or "")
    sid = str(source.get("id") or item.get("source_id") or "")
    trust = _trust_view(source.get("trust_tier"))
    caveats = item.get("caveats")
    ref = reference_of(source)
    kind = str(source.get("kind") or "")
    kind_label, source_type = _KIND_META.get(kind, (kind or "未标明", "other"))
    return {
        # --- existing search_kb-compatible fields -------------------------
        "score": int(score),
        "id": eid,
        "source_id": sid,
        "trust_tier": trust["tier"],
        "citation": kb.citation_of(dict(item), dict(source)),
        "claim": item.get("claim"),
        "locator": copy.deepcopy(item.get("locator")),
        "confidence": item.get("confidence"),
        "scope": item.get("scope"),
        "caveats": caveats,
        # --- citation / evidence pack additions ---------------------------
        "evidence_id": eid,
        "stable_key": f"EV-{eid}",
        "citation_key": f"[EV-{eid}]",
        "inline_key": f"[{eid}]",
        "reference": ref,
        "full_reference": ref,
        "quote": item.get("quote"),
        "quote_note": item.get("quote_note"),
        "locator_text": locator_text(item),
        "limitations": caveats,
        "support": item.get("support"),
        "checked": item.get("checked"),
        "status": item.get("status"),
        "source_status": source.get("status"),
        "trust_label": trust["label"],
        "trust": trust,
        "topics": list(item.get("topics") or []),
        "year": year_of(source),
        "venue": _venue_of(source),
        "kind": kind,
        "kind_label": kind_label,
        "source_type": source_type,
        "bibtex_key": kb._bib_key(sid),
        "source": source_view(source),
    }


def get_evidence(eid: Any, kb_dir: str | Path | None = None) -> dict[str, Any]:
    """Return one verified evidence card; unknown/unverified/malformed -> safe 404 marker."""
    raw = str(eid if eid is not None else "")
    if (not raw or raw != raw.strip() or _CONTROL_RE.search(raw)
            or len(raw) > 64 or not _ID_RE.match(raw)):
        return {"ok": False, "not_found": True, "read_only": True, "message": "evidence not found"}
    items, sources = _verified_corpus(kb_dir)
    for item in items:
        if item.get("id") == raw:
            view = evidence_view(item, sources[item["source_id"]], score=0)
            return {"ok": True, "read_only": True, "schema": PACK_SCHEMA,
                    "evidence_id": raw, "data": view, "evidence": view,
                    "policy": POLICY}
    return {"ok": False, "not_found": True, "read_only": True, "message": "evidence not found"}


# ---------------------------------------------------------------------------
# Reference formats: RIS / EndNote XML (BibTeX entries come from kb)
# ---------------------------------------------------------------------------
def _ris_line(tag: str, value: Any) -> str | None:
    text = _clean_text(value)
    return f"{tag}  - {text}" if text else None


def _split_pages(pages: str) -> tuple[str, str]:
    text = _clean_text(pages)
    for dash in ("–", "—"):
        if dash in text:
            left, right = text.split(dash, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    match = re.match(r"^(\d+)\s*-\s*(\d+)$", text)
    if match:
        return match.group(1), match.group(2)
    return text, ""


def _ris_record(source: Mapping[str, Any], evidence_ids: Sequence[str]) -> str:
    sid = str(source.get("id") or "")
    ids = _safe_identifiers(source)
    lines: list[str | None] = [
        "TY  - " + _RIS_TYPES.get(str(source.get("kind") or ""), "GEN"),
        _ris_line("ID", sid),
    ]
    for creator in source.get("creators") or []:
        lines.append(_ris_line("AU", creator))
    lines.append(_ris_line("TI", source.get("title")))
    journal = ids.get("journal")
    if journal:
        lines.append(_ris_line("JO", journal))
    lines.append(_ris_line("PY", year_of(source) if year_of(source) != "unknown" else None))
    if source.get("issued"):
        issued = _clean_text(source.get("issued"))
        if re.match(r"^\d{4}-\d{2}", issued):
            lines.append(_ris_line("DA", issued[:7].replace("-", "/")))
    if ids.get("volume"):
        lines.append(_ris_line("VL", ids["volume"]))
    if ids.get("issue"):
        lines.append(_ris_line("IS", ids["issue"]))
    pages = ids.get("pages") or ids.get("pages_formal") or ids.get("article_number")
    if pages:
        sp, ep = _split_pages(pages)
        lines.append(_ris_line("SP", sp))
        if ep:
            lines.append(_ris_line("EP", ep))
    if ids.get("report_no"):
        lines.append(_ris_line("AN", ids["report_no"]))
    if ids.get("doi"):
        lines.append(_ris_line("DO", ids["doi"]))
    if ids.get("url"):
        lines.append(_ris_line("UR", ids["url"]))
    elif ids.get("arxiv"):
        lines.append(_ris_line("UR", f"https://arxiv.org/abs/{str(ids['arxiv']).split()[0]}"))
    if source.get("publisher"):
        lines.append(_ris_line("PB", source.get("publisher")))
    for topic in source.get("topics") or []:
        lines.append(_ris_line("KW", topic))
    if evidence_ids:
        keys = ", ".join(f"[EV-{eid}]" for eid in evidence_ids)
        lines.append(_ris_line("N1", f"Evidence keys: {keys}"))
    lines = [ln for ln in lines if ln]
    lines.append("ER  - ")
    return "\n".join(lines)


def render_ris(sources: Sequence[Mapping[str, Any]], evidence_by_source: Mapping[str, Sequence[str]] | None = None) -> str:
    """Render one RIS record per source (UTF-8, CRLF-free), with EV keys in N1."""
    evidence_by_source = evidence_by_source or {}
    records = [_ris_record(src, list(evidence_by_source.get(str(src.get("id") or ""), [])))
               for src in sources]
    return "\n\n".join(records) + ("\n" if records else "")


def render_endnote_xml(sources: Sequence[Mapping[str, Any]],
                       evidence_by_source: Mapping[str, Sequence[str]] | None = None) -> str:
    """Render simple EndNote-style XML (well-formed, UTF-8) for the given sources."""
    evidence_by_source = evidence_by_source or {}
    root = ET.Element("xml")
    records = ET.SubElement(root, "records")
    for source in sources:
        sid = str(source.get("id") or "")
        ids = _safe_identifiers(source)
        ref_name, ref_code = _ENDNOTE_REF_TYPES.get(str(source.get("kind") or ""), ("Generic", "0"))
        rec = ET.SubElement(records, "record")
        rt = ET.SubElement(rec, "ref-type", {"name": ref_name})
        rt.text = ref_code
        contributors = ET.SubElement(rec, "contributors")
        authors = ET.SubElement(contributors, "authors")
        for creator in source.get("creators") or []:
            author = ET.SubElement(authors, "author")
            author.text = _clean_text(creator)
        titles = ET.SubElement(rec, "titles")
        title = ET.SubElement(titles, "title")
        title.text = _clean_text(source.get("title"))
        if ids.get("journal"):
            secondary = ET.SubElement(titles, "secondary-title")
            secondary.text = ids["journal"]
        pages = ids.get("pages") or ids.get("pages_formal") or ids.get("article_number")
        if pages:
            ET.SubElement(rec, "pages").text = pages
        if ids.get("volume"):
            ET.SubElement(rec, "volume").text = ids["volume"]
        if ids.get("issue"):
            ET.SubElement(rec, "number").text = ids["issue"]
        dates = ET.SubElement(rec, "dates")
        year = year_of(source)
        if year != "unknown":
            ET.SubElement(dates, "year").text = year
        if source.get("issued"):
            pub_dates = ET.SubElement(dates, "pub-dates")
            ET.SubElement(pub_dates, "date").text = _clean_text(source.get("issued"))
        if source.get("publisher"):
            ET.SubElement(rec, "publisher").text = _clean_text(source.get("publisher"))
        if ids.get("report_no"):
            ET.SubElement(rec, "accession-num").text = ids["report_no"]
        if ids.get("doi"):
            ET.SubElement(rec, "electronic-resource-num").text = ids["doi"]
        url = ids.get("url")
        if not url and ids.get("arxiv"):
            url = f"https://arxiv.org/abs/{str(ids['arxiv']).split()[0]}"
        if url:
            urls = ET.SubElement(rec, "urls")
            related = ET.SubElement(urls, "related-urls")
            ET.SubElement(related, "url").text = url
        topics = [t for t in (_clean_text(x) for x in (source.get("topics") or [])) if t]
        if topics:
            keywords = ET.SubElement(rec, "keywords")
            for topic in topics:
                ET.SubElement(keywords, "keyword").text = topic
        ev_ids = list(evidence_by_source.get(sid, []))
        notes_text = f"Evidence keys: {', '.join(f'[EV-{eid}]' for eid in ev_ids)}" if ev_ids else f"Source ID: {sid}"
        ET.SubElement(rec, "notes").text = notes_text
    if hasattr(ET, "indent"):
        ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode", short_empty_elements=True)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"


# ---------------------------------------------------------------------------
# Evidence pack selection and rendering
# ---------------------------------------------------------------------------
def _warning(code: str, message: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "message": message}
    out.update(extra)
    return out


def _normalise_limit(raw: Any, warnings: list[dict[str, Any]]) -> int:
    if raw is None or raw == "":
        return MAX_EXPORT_ITEMS
    try:
        n = int(raw)
    except (TypeError, ValueError):
        warnings.append(_warning("invalid_limit", f"limit ignored; using {MAX_EXPORT_ITEMS}"))
        return MAX_EXPORT_ITEMS
    if n < 1:
        warnings.append(_warning("limit_clamped", f"limit raised to 1 (max {MAX_EXPORT_ITEMS})"))
        return 1
    if n > MAX_EXPORT_ITEMS:
        warnings.append(_warning("limit_clamped", f"limit lowered to {MAX_EXPORT_ITEMS}"))
        return MAX_EXPORT_ITEMS
    return n


def _selector_text(value: Any, field: str, warnings: list[dict[str, Any]]) -> str:
    s = _clean_text(value)
    if len(s) > MAX_FILTER_LEN:
        s = s[:MAX_FILTER_LEN].strip()
        warnings.append(_warning("filter_truncated", f"{field} truncated to {MAX_FILTER_LEN} characters", field=field))
    return s


def _matches(item: Mapping[str, Any], source: Mapping[str, Any], *, topic: str,
             source_id: str, trust_tier: str, kind: str) -> bool:
    if source_id and item.get("source_id") != source_id:
        return False
    if trust_tier and source.get("trust_tier") != trust_tier:
        return False
    if kind and source.get("kind") != kind:
        return False
    if topic and topic not in (item.get("topics") or []) and topic not in (source.get("topics") or []):
        return False
    return True


def _error(code: str, message: str, *, http_status: int = 400, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "read_only": True, "code": code,
                           "message": message, "http_status": http_status}
    out.update(extra)
    return out


def build_evidence_pack(*, ids: Sequence[str] | str | None = None, query: str = "",
                        topic: str = "", source_id: str = "", trust_tier: str = "",
                        kind: str = "", limit: Any = None,
                        kb_dir: str | Path | None = None) -> dict[str, Any]:
    """Select verified evidence and build a deterministic citation/evidence pack.

    Selection precedence:
    * ``ids`` (explicit evidence ids; order kept, duplicates removed): unknown,
      malformed or unverified ids make the whole request fail safely (404/400
      marker), never a partial silent export.  Only ``ids=None`` means "not
      specified"; an explicit empty value (``""``/``[]``/``()``) is an invalid
      ids request, never a request to export the whole verified library;
    * otherwise ``query`` (same deterministic lexical scoring as ``kb.search_kb``)
      AND optional topic/source_id/trust_tier/kind filters;
    * otherwise browse verified evidence in corpus order with those filters.

    The function is read-only.  It never reads ``leads.md`` or catalog ``file`` paths.
    """
    warnings: list[dict[str, Any]] = []
    topic_s = _selector_text(topic, "topic", warnings)
    source_s = _selector_text(source_id, "source_id", warnings)
    tier_s = _selector_text(trust_tier, "trust_tier", warnings)
    kind_s = _selector_text(kind, "kind", warnings)
    q_raw = _clean_text(query)
    if len(q_raw) > MAX_QUERY_LEN:
        q_raw = q_raw[:MAX_QUERY_LEN].strip()
        warnings.append(_warning("query_truncated", f"query truncated to {MAX_QUERY_LEN} characters"))
    eff_limit = _normalise_limit(limit, warnings)

    # Explicit id list: string or sequence; entries may be comma/whitespace separated.
    want_ids = False
    raw_ids: list[str] = []
    if ids is not None:
        want_ids = True
        if isinstance(ids, str):
            raw_ids = [p for p in re.split(r"[,\s]+", ids.strip()) if p]
        elif isinstance(ids, (list, tuple, set)):
            for entry in ids:
                if entry is None:
                    continue
                raw_ids.extend(p for p in re.split(r"[,\s]+", str(entry).strip()) if p)
        else:
            return _error("invalid_ids", "ids must be a string or a list of evidence ids", http_status=400)
    if want_ids and not raw_ids:
        return _error("invalid_ids", "no valid evidence ids were provided", http_status=400)
    if len(raw_ids) > MAX_EXPORT_ITEMS * 2:
        return _error("too_many_ids", f"at most {MAX_EXPORT_ITEMS} evidence ids may be exported per request", http_status=400)

    cleaned_ids: list[str] = []
    seen: set[str] = set()
    invalid_count = 0
    if want_ids:
        for raw in raw_ids:
            candidate = str(raw).strip()
            if (not candidate or _CONTROL_RE.search(candidate)
                    or len(candidate) > 64 or not _ID_RE.match(candidate)):
                invalid_count += 1
                continue
            if candidate not in seen:
                seen.add(candidate)
                cleaned_ids.append(candidate)
        if invalid_count:
            return _error("invalid_evidence_id", "one or more evidence ids are malformed", http_status=400,
                          invalid_ids=invalid_count)
        if len(cleaned_ids) > MAX_EXPORT_ITEMS:
            return _error("too_many_ids", f"at most {MAX_EXPORT_ITEMS} evidence ids may be exported per request", http_status=400)

    items, sources = _verified_corpus(kb_dir)
    by_id = {it["id"]: it for it in items}
    selected: list[tuple[dict[str, Any], int]] = []
    mode = "ids" if want_ids else ("query" if q_raw else "browse")

    if want_ids:
        missing = [eid for eid in cleaned_ids if eid not in by_id]
        if missing:
            return _error("unknown_evidence_id", "one or more requested evidence ids are unknown or not verified",
                          http_status=404, missing_ids=missing)
        selected = [(by_id[eid], 0) for eid in cleaned_ids]
    elif q_raw:
        rows = kb.search_kb(q_raw, kb_dir=kb_dir, limit=MAX_SEARCH_SCAN)
        for row in rows:
            item = by_id.get(row.get("id"))
            if not item:
                continue
            source = sources.get(item.get("source_id"), {})
            if _matches(item, source, topic=topic_s, source_id=source_s, trust_tier=tier_s, kind=kind_s):
                selected.append((item, int(row.get("score") or 0)))
        selected = selected[:eff_limit]
    else:
        for item in items:
            source = sources.get(item.get("source_id"), {})
            if _matches(item, source, topic=topic_s, source_id=source_s, trust_tier=tier_s, kind=kind_s):
                selected.append((item, 0))
        selected = selected[:eff_limit]

    views = [evidence_view(item, sources[item["source_id"]], score=score) for item, score in selected]
    evidence_by_source: dict[str, list[str]] = {}
    for view in views:
        evidence_by_source.setdefault(view["source_id"], []).append(view["id"])

    references: list[dict[str, Any]] = []
    for sid, eids in evidence_by_source.items():
        source = sources[sid]
        sv = source_view(source)
        references.append({
            "source_id": sid,
            "bibtex_key": kb._bib_key(sid),
            "citation_short": sv["citation_short"],
            "reference": sv["reference"],
            "full_reference": sv["reference"],
            "trust_tier": sv["trust_tier"],
            "trust_label": sv["trust_label"],
            "kind": sv["kind"],
            "status": sv["status"],
            "evidence_ids": list(eids),
            "evidence_keys": [f"[EV-{eid}]" for eid in eids],
            "source": sv,
        })

    ordered_sources = [sources[sid] for sid in evidence_by_source]
    bibtex = "\n".join(kb._bibtex_entry(src, include_file=False, public=True) for src in ordered_sources)
    ris = render_ris(ordered_sources, evidence_by_source)
    endnote_xml = render_endnote_xml(ordered_sources, evidence_by_source)

    selection: dict[str, Any] = {
        "mode": mode,
        "ids": cleaned_ids if want_ids else [],
        "query": q_raw,
        "topic": topic_s,
        "source_id": source_s,
        "trust_tier": tier_s,
        "kind": kind_s,
        "limit": eff_limit,
        "verified_only": True,
    }
    pack: dict[str, Any] = {
        "ok": True,
        "schema": PACK_SCHEMA,
        "version": VERSION,
        "read_only": True,
        "empty": not views,
        "count": len(views),
        "source_count": len(references),
        "message": "" if views else EMPTY_MESSAGE,
        "selection": selection,
        "warnings": warnings,
        "policy": POLICY,
        "items": views,
        "references": references,
        "citation_keys": {view["citation_key"]: view["inline_key"] for view in views},
        "bibtex": bibtex,
        "ris": ris,
        "endnote_xml": endnote_xml,
    }
    pack["markdown"] = _format_markdown(pack)
    pack["text"] = _format_text(pack)
    return pack


def _scope_label(view: Mapping[str, Any]) -> str:
    return f"evidence={view.get('status')}；source={view.get('source_status')}；trust_tier={view.get('trust_tier')}"


def _usage_lines() -> list[str]:
    return [str(x) for x in POLICY["cannot_claim"]]


def _format_markdown(pack: Mapping[str, Any]) -> str:
    items = pack.get("items") or []
    refs = pack.get("references") or []
    lines: list[str] = ["# 已核验证据包（Evidence Pack）", ""]
    lines.append(f"> {POLICY['verified_meaning']}")
    lines.append("")
    sel = pack.get("selection") or {}
    if sel.get("mode") == "ids":
        lines.append(f"- 选择方式：evidence id 列表（{pack.get('count', 0)} 条）")
    elif sel.get("mode") == "query":
        lines.append(f"- 选择方式：检索 `{sel.get('query', '')}`（仅 verified；{pack.get('count', 0)} 条）")
    else:
        lines.append(f"- 选择方式：已核验证据浏览/过滤（{pack.get('count', 0)} 条）")
    if sel.get("topic"):
        lines.append(f"- topic：`{sel['topic']}`")
    if sel.get("source_id"):
        lines.append(f"- source_id：`{sel['source_id']}`")
    if sel.get("trust_tier"):
        lines.append(f"- trust_tier：`{sel['trust_tier']}`")
    if sel.get("kind"):
        lines.append(f"- kind：`{sel['kind']}`")
    warnings = pack.get("warnings") or []
    for w in warnings:
        lines.append(f"- 警告（{w.get('code')}）：{w.get('message')}")
    lines.append("")
    if not items:
        lines += [f"**{EMPTY_MESSAGE}**", ""]
    else:
        lines += ["## 引用与证据清单", ""]
        for v in items:
            lines.append(f"### {v['citation_key']} · {v['evidence_id']}")
            lines.append("")
            lines.append(f"- 稳定引用键：`{v['citation_key']}`（正文可写 `{v['inline_key']}`；键名 `{v['stable_key']}`）")
            lines.append(f"- 短引用（可直接复制）：{v['citation']}")
            lines.append(f"- 完整参考文献：{v['reference']}")
            lines.append(f"- 来源：`{v['source_id']}`｜类型：{v['kind_label']}｜可信等级：`{v['trust_tier']}`（{v['trust_label']}）")
            lines.append(f"- 状态与支持：{_scope_label(v)}；support=`{v['support']}`；confidence=`{v['confidence']}`")
            lines.append(f"- 原文定位：{v['locator_text']}")
            lines.append(f"- BibTeX key：`{v['bibtex_key']}`｜引用键：`{v['citation_key']}`｜RIS 记录 ID：`{v['source_id']}`")
            lines.append(f"- claim：{v['claim']}")
            quote = _clean_text(v.get("quote"))
            lines.append(f"- quote：{quote}")
            if v.get("quote_note"):
                lines.append(f"- quote_note：{_clean_text(v['quote_note'])}")
            lines.append(f"- scope（适用范围）：{_clean_text(v.get('scope'))}")
            lines.append(f"- caveats（限制）：{_clean_text(v.get('caveats'))}")
            lines.append(f"- 不得宣称：{v['trust']['do_not_claim']}")
            lines.append("")
        lines += ["## 参考文献清单", ""]
        for ref in refs:
            lines.append(f"- `{ref['bibtex_key']}`：{ref['reference']}　证据：{', '.join(ref['evidence_keys'])}")
        lines.append("")
        if pack.get("bibtex"):
            lines += ["## BibTeX（可导入 Zotero/EndNote）", "", "```bibtex", str(pack["bibtex"]).rstrip(), "```", ""]
    lines += ["## 使用边界（不得删改）", ""]
    for note in _usage_lines():
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def _format_text(pack: Mapping[str, Any]) -> str:
    items = pack.get("items") or []
    refs = pack.get("references") or []
    lines: list[str] = ["已核验证据包（Evidence Pack）", "=" * 32, POLICY["verified_meaning"], ""]
    if not items:
        lines += [EMPTY_MESSAGE, ""]
    else:
        for v in items:
            lines.append(f"{v['citation_key']}  （正文可写 {v['inline_key']}；{v['stable_key']}）")
            lines.append(f"短引用：{v['citation']}")
            lines.append(f"完整参考文献：{v['reference']}")
            lines.append(f"来源：{v['source_id']} | 类型：{v['kind_label']} | 可信等级：{v['trust_tier']}（{v['trust_label']}）")
            lines.append(f"状态：{_scope_label(v)} | support={v['support']} | confidence={v['confidence']}")
            lines.append(f"原文定位：{v['locator_text']}")
            lines.append(f"BibTeX key：{v['bibtex_key']} | citation：{v['citation_key']} | RIS ID：{v['source_id']}")
            lines.append(f"claim：{v['claim']}")
            lines.append(f"quote：{_clean_text(v.get('quote'))}")
            if v.get("quote_note"):
                lines.append(f"quote_note：{_clean_text(v['quote_note'])}")
            lines.append(f"scope：{_clean_text(v.get('scope'))}")
            lines.append(f"caveats：{_clean_text(v.get('caveats'))}")
            lines.append(f"不得宣称：{v['trust']['do_not_claim']}")
            lines.append("")
        lines.append("参考文献清单：")
        for ref in refs:
            lines.append(f"- [{ref['bibtex_key']}] {ref['reference']}  证据：{', '.join(ref['evidence_keys'])}")
        lines.append("")
    lines.append("使用边界（不得删改）：")
    for note in _usage_lines():
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def render_export(pack: Mapping[str, Any], fmt: Any = "json") -> tuple[str, str]:
    """Return ``(content_type, body_text)`` for a successful pack and canonical format."""
    canonical = normalize_format(fmt)
    content_type = FORMAT_CONTENT_TYPES[canonical]
    if canonical == "json":
        body = json.dumps(pack, ensure_ascii=False, indent=2) + "\n"
    elif canonical in ("markdown", "text"):
        body = str(pack.get(canonical) or "")
        if not pack.get("items") and EMPTY_MESSAGE not in body:
            body = EMPTY_MESSAGE + "\n\n" + body
    else:
        body = str(pack.get(canonical) or "")
    return content_type, body


def export_to_text(*, fmt: str = "markdown", ids: Sequence[str] | str | None = None,
                   query: str = "", topic: str = "", source_id: str = "",
                   trust_tier: str = "", kind: str = "", limit: Any = None,
                   kb_dir: str | Path | None = None) -> tuple[str, dict[str, Any]]:
    """Convenience wrapper for CLI/scripts; raises ``ValueError`` on bad request/format."""
    canonical = normalize_format(fmt)
    pack = build_evidence_pack(ids=ids, query=query, topic=topic, source_id=source_id,
                               trust_tier=trust_tier, kind=kind, limit=limit, kb_dir=kb_dir)
    if not pack.get("ok"):
        raise ValueError(str(pack.get("message") or "invalid export request"))
    _ctype, body = render_export(pack, canonical)
    return body, pack


# ---------------------------------------------------------------------------
# CLI: python -m cfdautopipe.knowledge_service ...
# ---------------------------------------------------------------------------
def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CFDAutoPipe read-only verified-evidence export")
    parser.add_argument("--format", "-f", default="markdown",
                        help="json|markdown|md|text|txt|plain|bibtex|bib|ris|endnote_xml|xml|endnote|endnote-xml")
    parser.add_argument("--ids", nargs="+", default=None, help="evidence ids (space or comma separated)")
    parser.add_argument("--topic", default="")
    parser.add_argument("--source", default="", help="source id filter")
    parser.add_argument("--trust-tier", default="")
    parser.add_argument("--kind", default="")
    parser.add_argument("--query", "-q", default="")
    parser.add_argument("--limit", default=None)
    parser.add_argument("--out", default="", help="optional output file (UTF-8); stdout if omitted")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    try:
        text, pack = export_to_text(fmt=args.format, ids=args.ids, query=args.query,
                                    topic=args.topic, source_id=args.source,
                                    trust_tier=args.trust_tier, kind=args.kind, limit=args.limit)
    except Exception as exc:  # noqa: BLE001
        print(f"export failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {out} ({pack.get('count', 0)} evidence items, {pack.get('source_count', 0)} sources, "
              f"format={normalize_format(args.format)})", file=sys.stderr)
    else:
        sys.stdout.write(text)
        if text and not text.endswith("\n"):
            sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
