"""Offline, evidence-first knowledge base for CFDAutoPipe (see knowledge/README.md).

This is a *literature/evidence* registry, not the old plan-template store in
``cfdautopipe.knowledge``.  Everything here is deterministic and local: PyYAML +
the standard library only.  Agents may search/cite freely; only maintainers edit
``knowledge/catalog.yaml`` / ``evidence/*.yaml`` after checking the sources.

CLI examples (run from the repository root):
    python -m cfdautopipe.kb validate
    python -m cfdautopipe.kb build
    python -m cfdautopipe.kb search "far field 50 cal"
    python -m cfdautopipe.kb show ARL-4929-002
    python -m cfdautopipe.kb cite ARL-4929-002
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

CATALOG_SCHEMA = "cfdautopipe.knowledge.catalog.v1"
EVIDENCE_SCHEMA = "cfdautopipe.knowledge.evidence.v1"
KB_DIR = Path(__file__).resolve().parent.parent / "knowledge"
SOURCE_STATUSES = {"verified", "draft", "deprecated"}
ITEM_STATUSES = {"verified", "draft", "deprecated"}
CONFIDENCES = {"high", "medium", "low"}
SUPPORT_KINDS = {"direct", "inference"}
TRUST_TIERS = {"external_primary", "vendor_primary", "internal", "secondary"}


class KBError(RuntimeError):
    """The knowledge base is malformed or an item does not exist."""


def _read_yaml(path: Path) -> Any:
    if not path.is_file():
        raise KBError(f"missing file: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise KBError(f"expected a YAML mapping: {path}")
    return data


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_catalog(kb_dir: str | Path | None = None) -> dict[str, Any]:
    kb = Path(kb_dir) if kb_dir is not None else KB_DIR
    doc = _read_yaml(kb / "catalog.yaml")
    if doc.get("schema") != CATALOG_SCHEMA:
        raise KBError(f"catalog schema must be {CATALOG_SCHEMA!r}")
    sources = doc.get("sources")
    if not isinstance(sources, list):
        raise KBError("catalog.sources must be a list")
    return doc


def load_evidence(kb_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Flatten all evidence items, adding ``source_id``."""
    kb = Path(kb_dir) if kb_dir is not None else KB_DIR
    items: list[dict[str, Any]] = []
    for source in load_catalog(kb)["sources"]:
        rel = source.get("evidence_file")
        if not rel:
            raise KBError(f"source {source.get('id')!r} has no evidence_file")
        doc = _read_yaml(kb / rel)
        if doc.get("schema") != EVIDENCE_SCHEMA:
            raise KBError(f"{rel}: schema must be {EVIDENCE_SCHEMA!r}")
        for raw in doc.get("items") or []:
            item = dict(raw)
            item.setdefault("source_id", doc.get("source_id"))
            items.append(item)
    return items


def _sources_by_id(kb_dir: Path) -> dict[str, dict[str, Any]]:
    return {s.get("id"): s for s in load_catalog(kb_dir)["sources"]}


def _validate_item(item: dict[str, Any], rel: str, errors: list[str]) -> None:
    eid = item.get("id")
    tag = f"{rel}:{eid or '<no id>'}"
    for key in ("id", "claim", "quote", "locator", "support", "topics",
                "scope", "confidence", "status", "checked"):
        if key not in item or item.get(key) in (None, "", []):
            errors.append(f"{tag}: missing/empty field {key!r}")
    if item.get("status") not in ITEM_STATUSES:
        errors.append(f"{tag}: invalid status {item.get('status')!r}")
    if item.get("confidence") not in CONFIDENCES:
        errors.append(f"{tag}: invalid confidence {item.get('confidence')!r}")
    if item.get("support") not in SUPPORT_KINDS:
        errors.append(f"{tag}: invalid support {item.get('support')!r}")
    if not isinstance(item.get("topics"), list) or not item.get("topics"):
        errors.append(f"{tag}: topics must be a non-empty list")
    loc = item.get("locator")
    if not isinstance(loc, dict) or not any(
            loc.get(k) not in (None, "", []) for k in
            ("pdf_page", "printed_page", "section", "figure", "table", "path")):
        errors.append(f"{tag}: locator must contain a page/section/figure/table/path")


def validate_kb(kb_dir: str | Path | None = None, *, check_files: bool = True,
                check_generated: bool = True) -> list[str]:
    """Return a list of problems (empty list means valid)."""
    kb = Path(kb_dir) if kb_dir is not None else KB_DIR
    repo_root = kb.parent
    errors: list[str] = []
    try:
        catalog = load_catalog(kb)
    except KBError as exc:
        return [str(exc)]

    sources = catalog["sources"]
    seen_sources: set[str] = set()
    for src in sources:
        sid = src.get("id") or "<no id>"
        if sid in seen_sources:
            errors.append(f"duplicate source id: {sid}")
        seen_sources.add(sid)
        for key in ("id", "kind", "trust_tier", "citation_short", "title",
                    "creators", "file", "evidence_file", "status", "topics"):
            if key not in src or src.get(key) in (None, "", []):
                errors.append(f"catalog:{sid}: missing/empty field {key!r}")
        if src.get("trust_tier") not in TRUST_TIERS:
            errors.append(f"catalog:{sid}: invalid trust_tier {src.get('trust_tier')!r}")
        if src.get("status") not in SOURCE_STATUSES:
            errors.append(f"catalog:{sid}: invalid status {src.get('status')!r}")
        finfo = src.get("file") or {}
        if finfo.get("path") and finfo.get("sha256") and check_files:
            fp = (repo_root / finfo["path"])
            if not fp.is_file():
                errors.append(f"catalog:{sid}: referenced file missing: {finfo['path']}")
            else:
                actual = _sha256(fp)
                if actual.lower() != str(finfo["sha256"]).lower():
                    errors.append(f"catalog:{sid}: SHA-256 mismatch for {finfo['path']}")
        if not check_files:
            continue
        rel = src.get("evidence_file")
        try:
            doc = _read_yaml(kb / rel)
        except KBError as exc:
            errors.append(f"catalog:{sid}: {exc}")
            continue
        if doc.get("schema") != EVIDENCE_SCHEMA:
            errors.append(f"{rel}: wrong evidence schema")
        if doc.get("source_id") != sid:
            errors.append(f"{rel}: source_id {doc.get('source_id')!r} != catalog id {sid!r}")
        items = doc.get("items") or []
        if not isinstance(items, list):
            errors.append(f"{rel}: items must be a list")
            continue
        for item in items:
            _validate_item(item, rel, errors)

    # cross-file evidence ID uniqueness and topic references
    try:
        evidence = load_evidence(kb)
    except KBError as exc:
        errors.append(str(exc))
        evidence = []
    ids = [it.get("id") for it in evidence]
    counts = Counter(ids)
    for eid, n in counts.items():
        if eid and n > 1:
            errors.append(f"duplicate evidence id: {eid}")
    known = set(ids)
    for md in sorted((kb / "topics").glob("*.md")):
        text = md.read_text(encoding="utf-8")
        for eid in re.findall(r"`((?:ARL-4929|ANSYS-VERIF|INTERNAL-GRID)-\d{3})`", text):
            if eid not in known:
                errors.append(f"topics/{md.name}: unknown evidence id {eid}")

    if check_generated and not errors:
        rendered = _render_outputs(kb)
        gen = kb / "generated"
        for name, content in rendered.items():
            p = gen / name
            if not p.is_file():
                errors.append(f"generated/{name} is missing (run: python -m cfdautopipe.kb build)")
            elif p.read_text(encoding="utf-8") != content:
                errors.append(f"generated/{name} is stale (run: python -m cfdautopipe.kb build)")
    return errors


def _bib_key(source_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", source_id)


def _bib_escape(text: Any) -> str:
    return str(text).replace("{", "\\{").replace("}", "\\}").strip()


_LOCAL_PATH_IN_TEXT_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|(?:^|[\s,;(])(?:\.{0,2}/)?"
    r"(?:benchmarks|data|knowledge|docs|tests|scripts|cfdautopipe|integrations)[\\/]"
    r"|[^\s,;]+\.(?:md|pdf|xml|ya?ml|json|txt|csv|docx?|xlsx?)\b)",
    re.IGNORECASE,
)


def _public_howpublished(s: dict[str, Any]) -> str:
    """Safe public source description for new exports (no local file paths)."""
    if s.get("kind") == "internal_record":
        return "CFDAutoPipe internal"
    text = str(s.get("citation_short") or "").strip()
    if _LOCAL_PATH_IN_TEXT_RE.search(text):
        parts = [p.strip() for p in re.split(r"[;,]", text) if p.strip()]
        kept = [p for p in parts if not _LOCAL_PATH_IN_TEXT_RE.search(p)]
        return "; ".join(kept) if kept else "CFDAutoPipe knowledge base"
    return text


def _bibtex_entry(s: dict[str, Any], *, include_file: bool = True,
                  public: bool = False) -> str:
    """Render one existing-style BibTeX entry for a catalog source.

    Default arguments preserve the legacy generated/references.bib semantics
    (including local ``file``/``howpublished`` paths).  New read-only exports
    pass ``include_file=False, public=True`` to omit local paths without
    changing catalog metadata.
    """
    key = _bib_key(s["id"])
    fields: list[tuple[str, str]] = []
    creators = " and ".join(s.get("creators") or [])
    if creators:
        fields.append(("author", creators))
    if s.get("title"):
        fields.append(("title", _bib_escape(s["title"])))
    issued = s.get("issued") or ""
    if issued[:4].isdigit():
        fields.append(("year", issued[:4]))
    ids = s.get("identifiers") or {}
    if s.get("kind") == "report":
        if s.get("publisher"):
            fields.append(("institution", _bib_escape(s["publisher"])))
        if ids.get("report_no"):
            fields.append(("number", _bib_escape(ids["report_no"])))
        entry_type = "techreport"
    elif s.get("kind") == "vendor_manual":
        if s.get("publisher"):
            fields.append(("organization", _bib_escape(s["publisher"])))
        fields.append(("note", "Release " + str(s.get("issued", "")) + "; internal reference"))
        entry_type = "manual"
    else:
        howpublished = _public_howpublished(s) if public else s.get("citation_short", "")
        fields.append(("howpublished", _bib_escape(howpublished)))
        entry_type = "misc"
    if ids.get("doi"):
        fields.append(("doi", str(ids["doi"])))
    if ids.get("url"):
        fields.append(("url", str(ids["url"])))
    if include_file and s.get("file", {}).get("path"):
        fields.append(("file", str(s["file"]["path"])))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@{entry_type}{{{key},\n{body}\n}}\n"


def _render_outputs(kb: Path) -> dict[str, str]:
    catalog = load_catalog(kb)
    sources = catalog["sources"]
    evidence = load_evidence(kb)
    by_source: dict[str, list[dict[str, Any]]] = {}
    for it in evidence:
        by_source.setdefault(it.get("source_id"), []).append(it)

    cat_lines: list[str] = []
    for s in sources:
        row = dict(s)
        row["evidence_ids"] = [it["id"] for it in by_source.get(s["id"], [])]
        cat_lines.append(json.dumps(row, ensure_ascii=False, sort_keys=True))

    ev_lines: list[str] = []
    for it in evidence:
        src = next((s for s in sources if s["id"] == it.get("source_id")), {})
        row = {
            "id": it.get("id"), "source_id": it.get("source_id"),
            "citation_short": src.get("citation_short"), "trust_tier": src.get("trust_tier"),
            "claim": it.get("claim"), "quote": it.get("quote"),
            "quote_note": it.get("quote_note"), "locator": it.get("locator"),
            "support": it.get("support"), "topics": it.get("topics"),
            "scope": it.get("scope"), "confidence": it.get("confidence"),
            "caveats": it.get("caveats"), "status": it.get("status"),
            "checked": it.get("checked"),
        }
        ev_lines.append(json.dumps(row, ensure_ascii=False, sort_keys=True))

    bib: list[str] = [_bibtex_entry(s) for s in sources]

    # Derived, verified-only interchange files for EndNote/Zotero import.
    # The legacy catalog.jsonl/evidence.jsonl/references.bib outputs above are
    # unchanged; these two additions never add evidence or alter catalog data.
    from cfdautopipe.knowledge_service import render_endnote_xml, render_ris
    verified_sources = [s for s in sources if s.get("status") == "verified"]
    verified_ids = {
        s["id"]: [it["id"] for it in by_source.get(s["id"], []) if it.get("status") == "verified"]
        for s in verified_sources
    }
    return {
        "catalog.jsonl": "\n".join(cat_lines) + ("\n" if cat_lines else ""),
        "evidence.jsonl": "\n".join(ev_lines) + ("\n" if ev_lines else ""),
        "references.bib": "\n".join(bib),
        "references.ris": render_ris(verified_sources, verified_ids),
        "references.xml": render_endnote_xml(verified_sources, verified_ids),
    }


def build_kb(kb_dir: str | Path | None = None,
             out_dir: str | Path | None = None) -> dict[str, Any]:
    kb = Path(kb_dir) if kb_dir is not None else KB_DIR
    errors = validate_kb(kb, check_generated=False)
    if errors:
        raise KBError("knowledge base invalid:\n- " + "\n- ".join(errors))
    out = Path(out_dir) if out_dir is not None else kb / "generated"
    out.mkdir(parents=True, exist_ok=True)
    rendered = _render_outputs(kb)
    for name, content in rendered.items():
        (out / name).write_text(content, encoding="utf-8")
    sources = load_catalog(kb)["sources"]
    evidence = load_evidence(kb)
    return {"sources": len(sources), "evidence": len(evidence), "out_dir": str(out),
            "files": sorted(rendered)}


def _tokens(text: str) -> list[str]:
    """Deterministic ASCII words/numbers + CJK bigrams."""
    low = (text or "").lower()
    toks = re.findall(r"[a-z0-9][a-z0-9_.+-]*", low)
    for run in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return toks


def citation_of(item: dict[str, Any], source: dict[str, Any]) -> str:
    loc = item.get("locator") or {}
    parts: list[str] = []
    if loc.get("pdf_page") not in (None, ""):
        parts.append(f"PDF p.{loc['pdf_page']}")
    if loc.get("printed_page") not in (None, ""):
        parts.append(f"printed p.{loc['printed_page']}")
    if loc.get("section"):
        parts.append(str(loc["section"]))
    if loc.get("figure"):
        parts.append(str(loc["figure"]))
    if loc.get("table"):
        parts.append(str(loc["table"]))
    if loc.get("path"):
        parts.append(str(loc["path"]))
    where = "; ".join(parts)
    base = str(source.get("citation_short") or source.get("id"))
    return f"{base}; {where} [{item.get('id')}]" if where else f"{base} [{item.get('id')}]"


def search_kb(query: str, kb_dir: str | Path | None = None, *,
              topic: str | None = None, limit: int = 5,
              include_nonverified: bool = False) -> list[dict[str, Any]]:
    kb = Path(kb_dir) if kb_dir is not None else KB_DIR
    q = _tokens(query)
    if not q:
        return []
    sources = _sources_by_id(kb)
    evidence = load_evidence(kb)
    qset = set(q)
    results: list[dict[str, Any]] = []
    for it in evidence:
        if not include_nonverified and (it.get("status") != "verified" or
                                        sources.get(it.get("source_id"), {}).get("status") != "verified"):
            continue
        src = sources.get(it.get("source_id"), {})
        if topic and topic not in (it.get("topics") or []) and topic not in (src.get("topics") or []):
            continue
        bag: Counter[str] = Counter()
        weighted = [
            (3, str(src.get("title") or "") + " " + " ".join(src.get("topics") or [])),
            (2, str(src.get("citation_short") or "")),
            (4, str(it.get("claim") or "")),
            (2, str(it.get("quote") or "")),
            (2, " ".join(it.get("topics") or [])),
            (1, str(it.get("scope") or "")),
            (1, str(it.get("caveats") or "")),
            (3, str(it.get("id") or "")),
        ]
        for weight, text in weighted:
            for tok, n in Counter(_tokens(text)).items():
                bag[tok] += weight * n
        score = sum(bag.get(tok, 0) for tok in qset)
        if score > 0:
            results.append({
                "score": score, "id": it.get("id"), "source_id": it.get("source_id"),
                "trust_tier": src.get("trust_tier"),
                "citation": citation_of(it, src),
                "claim": it.get("claim"), "locator": it.get("locator"),
                "confidence": it.get("confidence"), "scope": it.get("scope"),
                "caveats": it.get("caveats"),
            })
    results.sort(key=lambda r: (-r["score"], str(r["id"])))
    return results[:max(0, int(limit))]


def get_item(eid: str, kb_dir: str | Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    kb = Path(kb_dir) if kb_dir is not None else KB_DIR
    sources = _sources_by_id(kb)
    for it in load_evidence(kb):
        if it.get("id") == eid:
            return it, sources.get(it.get("source_id"), {})
    raise KBError(f"unknown evidence id: {eid}")


def cite(eid: str, kb_dir: str | Path | None = None) -> str:
    item, source = get_item(eid, kb_dir)
    return citation_of(item, source)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="CFDAutoPipe offline evidence knowledge base")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="validate catalog, evidence, SHA-256 and generated index")
    sub.add_parser("build", help="regenerate generated/ index files")
    sp = sub.add_parser("search", help="lexical search over verified evidence")
    sp.add_argument("query")
    sp.add_argument("--topic")
    sp.add_argument("--limit", type=int, default=5)
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--include-nonverified", action="store_true")
    sh = sub.add_parser("show", help="show a full evidence entry")
    sh.add_argument("evidence_id")
    sh.add_argument("--json", action="store_true")
    ci = sub.add_parser("cite", help="print a formatted citation for an evidence id")
    ci.add_argument("evidence_id")
    ex = sub.add_parser("export", help="export verified evidence pack / RIS / BibTeX / EndNote XML")
    ex.add_argument("--format", "-f", default="markdown",
                    help="json|markdown|md|text|txt|plain|bibtex|bib|ris|endnote_xml|xml|endnote|endnote-xml")
    ex.add_argument("--ids", nargs="+", default=None, help="evidence ids (space or comma separated)")
    ex.add_argument("--topic", default="")
    ex.add_argument("--source", default="", help="source id filter")
    ex.add_argument("--trust-tier", default="")
    ex.add_argument("--kind", default="")
    ex.add_argument("--query", "-q", default="")
    ex.add_argument("--limit", default=None)
    ex.add_argument("--out", default="", help="optional output file (UTF-8); stdout if omitted")
    args = p.parse_args(argv)

    if args.cmd == "validate":
        errors = validate_kb()
        if errors:
            for e in errors:
                print("ERROR:", e)
            return 1
        srcs = len(load_catalog()["sources"])
        evs = len(load_evidence())
        print(f"KB OK: {srcs} verified sources, {evs} evidence items, generated index in sync.")
        return 0
    if args.cmd == "build":
        info = build_kb()
        print(f"built knowledge/generated: {info['sources']} sources, {info['evidence']} evidence items")
        return 0
    if args.cmd == "search":
        hits = search_kb(args.query, topic=args.topic, limit=args.limit,
                         include_nonverified=args.include_nonverified)
        if args.json:
            print(json.dumps(hits, ensure_ascii=False, indent=2))
            return 0
        if not hits:
            print("未找到已核验证据（no verified evidence found）。不要用记忆补引用。")
            return 0
        for h in hits:
            print(f"[{h['score']}] {h['id']} | {h['citation']} | confidence={h['confidence']}")
            print(f"    {h['claim']}")
            if h.get("caveats"):
                print(f"    caveat: {h['caveats']}")
        return 0
    if args.cmd == "cite":
        print(cite(args.evidence_id))
        return 0
    if args.cmd == "export":
        from cfdautopipe.knowledge_service import export_to_text
        try:
            text, pack = export_to_text(fmt=args.format, ids=args.ids, query=args.query,
                                        topic=args.topic, source_id=args.source,
                                        trust_tier=args.trust_tier, kind=args.kind,
                                        limit=args.limit)
        except ValueError as exc:
            print("ERROR:", exc)
            return 2
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {out} ({pack.get('count', 0)} evidence items, "
                  f"{pack.get('source_count', 0)} sources)")
        else:
            print(text, end="" if text.endswith("\n") or not text else "\n")
        return 0
    if args.cmd == "show":
        item, source = get_item(args.evidence_id)
        if args.json:
            print(json.dumps({"evidence": item, "source": source}, ensure_ascii=False, indent=2))
        else:
            print(yaml.safe_dump(item, allow_unicode=True, sort_keys=False))
            print("SOURCE:", source.get("citation_short"), "|", source.get("file", {}).get("path"))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
