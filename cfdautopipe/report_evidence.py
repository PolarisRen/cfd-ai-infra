"""Read-only, deterministic verified-evidence citation assembly for reports.

The module is intentionally conservative:

* only knowledge-base items whose own ``status`` **and** source ``status`` are
  ``verified`` are eligible;
* source metadata comes from ``knowledge/catalog.yaml`` and evidence comes
  directly from the catalog's evidence YAML files (never from cached
  ``generated/*.jsonl`` exports);
* when the catalog declares a source-file SHA-256 it must be verified against
  the actual file, otherwise the source is skipped with a path-free warning;
* matching uses an explicit, small concept registry (controlled phrases mapped
  to allowed source IDs and topic weights), not free-text lexical coincidence
  and never the report's local result numbers;
* emitted citation cards contain a strict allow-list of public fields only
  (no file paths, no snapshot/run paths, no arbitrary locator keys).

Knowledge-base ``verified`` means the citation/source/locator was reviewed
under the KB citation policy.  It is **not** a validation-grade conclusion for
the local CFD case in the report.  The renderer states this explicitly.

Public API (all pure/read-only over the KB):

``assemble_report_evidence(context, ...) -> dict``
    Build a JSON-safe evidence block.  ``loader=`` can inject a read-only
    ``{"sources": [...], "items": [...], "root": ...}`` mapping (or a callable
    returning one) for tests or a host API; the same status/hash/safety filters
    are still applied.
``attach_report_evidence(context, ...) -> dict``
    Return a copy with ``evidence_citations`` and ``evidence_matches``.
``render_evidence_appendix(block, language="zh") -> list[str]``
    Markdown lines for the report appendix (also used for DOCX via the
    Markdown-based exporter pipeline).
``normalize_evidence_block(block, cards=None) -> dict`` and
``evidence_summary(block) -> dict``
    Sanitize a persisted block and produce a manifest-safe summary.
"""
from __future__ import annotations

import hashlib
import inspect
import re
from pathlib import Path
from typing import Any, Mapping, Optional

EVIDENCE_SCHEMA = "cfdautopipe.report.evidence_citations.v1"
DEFAULT_MAX_CITATIONS = 10
MAX_CITATIONS_CAP = 12
MAX_QUOTE_CHARS = 600
MAX_FIELD_CHARS = 500
MAX_LOCATOR_CHARS = 240
MAX_TOPICS = 32

EVIDENCE_SCOPE = "literature_or_source_evidence_not_local_validation"

DISCLAIMER_EN = (
    "Knowledge-base evidence items are literature/source evidence only "
    "(method or background provenance). They are not a validation-grade "
    "conclusion for the local CFD case and do not mean the local case passed "
    "Verification & Validation. `verified` only means that this specific "
    "item's source, citation and locator were checked under the KB policy."
)
DISCLAIMER_ZH = (
    "知识库证据仅作为文献/来源证据（方法或背景依据），不是本报告本地算例的"
    "验证级结论，也不表示本算例已通过 CFD Verification & Validation；"
    "`verified` 仅表示该具体条目已按知识库政策完成来源、引文与定位核验。"
)
NO_MATCH_ZH = "未匹配到已核验知识库证据（不自动补造引用）。"
NO_MATCH_EN = "No verified knowledge-base evidence matched (no citation was fabricated)."

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")
_DRIVE_PATH_RE = re.compile(r"(?i)\b[a-z]:[\\/][^\s\"'<>|]+")
_UNC_PATH_RE = re.compile(r"\\\\[^\s\"'<>|]+")
_FILE_URL_RE = re.compile(r"(?i)file://[^\s\"'<>|]+")
_POSIX_PATH_RE = re.compile(
    r"(?<![\w:])/(?:home|Users|tmp|var|opt|mnt|srv|root|private|Volumes)/"
    r"[^\s\"'<>|]+")
_SCRATCH_PATH_RE = re.compile(
    r"(?i)(?<![\w])(?:data[/\\]scratch|runs?|output|out)/[^\s\"'<>|)]+")
_YEAR_RE = re.compile(r"^\s*(\d{4})")

_LOCATOR_KEYS = ("pdf_page", "printed_page", "section")
_RAW_CACHE: dict[Any, list[dict[str, Any]]] = {}
_HASH_CACHE: dict[Any, bool] = {}


# ---------------------------------------------------------------------------
# Text sanitising / safe field helpers
# ---------------------------------------------------------------------------
def _scrub_paths(text: str) -> str:
    s = str(text)
    s = _DRIVE_PATH_RE.sub("[local-path]", s)
    s = _UNC_PATH_RE.sub("[local-path]", s)
    s = _FILE_URL_RE.sub("[local-path]", s)
    s = _POSIX_PATH_RE.sub("[local-path]", s)
    s = _SCRATCH_PATH_RE.sub("[local-path]", s)
    return s


def _clean_text(value: Any, *, max_len: int | None = MAX_FIELD_CHARS) -> str:
    if value is None:
        return ""
    s = _CONTROL_RE.sub(" ", str(value))
    s = _scrub_paths(s)
    s = _SPACE_RE.sub(" ", s).strip()
    if max_len is not None and len(s) > max_len:
        s = s[:max_len].rstrip()
    return s


def _join_text(value: Any, *, max_len: int = MAX_FIELD_CHARS) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        parts = []
        for key in sorted(value, key=lambda k: str(k)):
            part = _join_text(value[key], max_len=max_len)
            if part:
                parts.append(part)
        return _clean_text("; ".join(parts), max_len=max_len)
    if isinstance(value, (list, tuple, set, frozenset)):
        parts = [_join_text(v, max_len=max_len) for v in value]
        return _clean_text("; ".join(p for p in parts if p), max_len=max_len)
    if isinstance(value, (str, int, float, bool)):
        return _clean_text(value, max_len=max_len)
    return ""


def _clean_scalar(value: Any, *, max_len: int) -> Any:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return value if value.is_integer() else _clean_text(value, max_len=max_len)
    text = _clean_text(value, max_len=max_len)
    return text or None


def _safe_locator(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key in _LOCATOR_KEYS:
        value = raw.get(key)
        if value is None or value == "" or value == []:
            continue
        if isinstance(value, (list, tuple)):
            cleaned = []
            for item in list(value)[:12]:
                v = _clean_scalar(item, max_len=MAX_LOCATOR_CHARS)
                if v is not None:
                    cleaned.append(v)
            if cleaned:
                out[key] = cleaned
            continue
        if isinstance(value, Mapping):
            continue
        v = _clean_scalar(value, max_len=MAX_LOCATOR_CHARS)
        if v is not None:
            out[key] = v
    return out


def _locator_text(locator: Mapping[str, Any]) -> str:
    parts: list[str] = []
    start = locator.get("pdf_page")
    if start not in (None, ""):
        parts.append(f"PDF p.{start}")
    printed = locator.get("printed_page")
    if printed not in (None, ""):
        if isinstance(printed, list):
            printed = ", ".join(str(v) for v in printed)
        parts.append(f"printed p.{printed}")
    section = locator.get("section")
    if section not in (None, ""):
        if isinstance(section, list):
            section = ", ".join(str(v) for v in section)
        parts.append(f"section: {section}")
    return "; ".join(parts)


def _quote_of(value: Any) -> tuple[str, bool]:
    text = _clean_text(value, max_len=None)
    if len(text) > MAX_QUOTE_CHARS:
        return text[:MAX_QUOTE_CHARS].rstrip() + "…", True
    return text, False


def _topics_of(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _clean_text(item, max_len=80)
        if text and text not in out:
            out.append(text)
        if len(out) >= MAX_TOPICS:
            break
    return out


def _year_of(source: Mapping[str, Any]) -> str:
    match = _YEAR_RE.match(str(source.get("issued") or ""))
    if match:
        return match.group(1)
    match = _YEAR_RE.match(str(source.get("year") or ""))
    return match.group(1) if match else ""


def _doi_of(source: Mapping[str, Any]) -> str:
    ids = source.get("identifiers")
    if not isinstance(ids, Mapping):
        return ""
    return _clean_text(ids.get("doi"), max_len=180)


def _card_from_evidence(item: Mapping[str, Any], source: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    eid = item.get("id")
    if not isinstance(eid, str) or not _ID_RE.match(eid):
        return None
    doi = _doi_of(source)
    locator = _safe_locator(item.get("locator"))
    quote, quote_truncated = _quote_of(item.get("quote"))
    support = _clean_text(item.get("support"), max_len=20)
    return {
        "id": eid,
        "citation_short": (
            _clean_text(source.get("citation_short"), max_len=300)
            or _clean_text(source.get("id"), max_len=100)
        ),
        "title": _clean_text(source.get("title"), max_len=500),
        "year": _year_of(source),
        "doi": doi,
        "locator": locator,
        "locator_text": _locator_text(locator),
        "quote": quote,
        "quote_truncated": bool(quote_truncated),
        "caveats": _join_text(item.get("caveats")),
        "scope": _clean_text(item.get("scope"), max_len=MAX_FIELD_CHARS),
        "topics": _topics_of(item.get("topics")),
        "support": support,
    }


def _sanitize_card(raw: Any) -> Optional[dict[str, Any]]:
    """Return a safe card from persisted/input data; unknown keys are dropped."""
    if not isinstance(raw, Mapping):
        return None
    eid = raw.get("id")
    if not isinstance(eid, str) or not _ID_RE.match(eid):
        return None
    locator = _safe_locator(raw.get("locator"))
    quote, _ = _quote_of(raw.get("quote"))
    card: dict[str, Any] = {
        "id": eid,
        "citation_short": _clean_text(raw.get("citation_short"), max_len=300),
        "title": _clean_text(raw.get("title"), max_len=500),
        "year": _clean_text(raw.get("year"), max_len=4),
        "doi": _clean_text(raw.get("doi"), max_len=180),
        "locator": locator,
        "locator_text": _locator_text(locator) if locator else _clean_text(
            raw.get("locator_text"), max_len=MAX_LOCATOR_CHARS),
        "quote": quote,
        "quote_truncated": bool(raw.get("quote_truncated")),
        "caveats": _join_text(raw.get("caveats")),
        "scope": _clean_text(raw.get("scope"), max_len=MAX_FIELD_CHARS),
        "topics": _topics_of(raw.get("topics")),
        "support": _clean_text(raw.get("support"), max_len=20),
    }
    if not card["citation_short"]:
        card["citation_short"] = card["id"]
    return card


# ---------------------------------------------------------------------------
# Corpus loading and verification
# ---------------------------------------------------------------------------
def _sha256_file(path: Path) -> Optional[str]:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _verify_source_file(source: Mapping[str, Any], root: Optional[Path]) -> str:
    """Return ``ok``, ``missing``, ``mismatch`` or ``unverifiable``.

    Only a declared SHA-256 is checked; when none is declared the source status
    check is the available gate (matching ``kb.validate_kb`` semantics).
    """
    finfo = source.get("file")
    if not isinstance(finfo, Mapping):
        return "ok"
    expected = finfo.get("sha256")
    if expected in (None, ""):
        return "ok"
    raw_path = finfo.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip() or root is None:
        return "unverifiable"
    path = Path(raw_path)
    if not path.is_absolute():
        path = root / path
    try:
        stat = path.stat()
    except OSError:
        return "missing"
    if not path.is_file():
        return "missing"
    key = (str(path), stat.st_size, stat.st_mtime_ns, str(expected).lower())
    cached = _HASH_CACHE.get(key)
    if cached is not None:
        return "ok" if cached else "mismatch"
    actual = _sha256_file(path)
    if actual is None:
        return "missing"
    ok = actual.lower() == str(expected).lower()
    _HASH_CACHE[key] = ok
    return "ok" if ok else "mismatch"


def _is_default_kb_dir(kb_path: Path, kb_module: Any) -> bool:
    try:
        return kb_path.resolve() == Path(kb_module.KB_DIR).resolve()
    except Exception:
        return False


def _load_default_corpus(kb_dir: Any) -> tuple[list[Any], list[Any], Optional[Path], list[str], bool]:
    """Return (sources, items, root, warnings, catalog_loaded) from the KB files."""
    try:
        from cfdautopipe import kb as _kb
    except Exception:
        return [], [], None, [
            "knowledge base module is unavailable; no verified evidence cited"
        ], False
    try:
        kb_path = Path(kb_dir) if kb_dir is not None else Path(_kb.KB_DIR)
    except Exception:
        return [], [], None, [
            "knowledge base directory is invalid; no verified evidence cited"
        ], False
    try:
        catalog = _kb.load_catalog(kb_path)
    except Exception:
        # Do not include the exception text (it can contain absolute paths).
        return [], [], None, [
            "knowledge base catalog is unavailable or invalid; no verified evidence "
            "cited (no fallback to cached generated files)"
        ], False
    if not isinstance(catalog, Mapping) or not isinstance(catalog.get("sources"), list):
        return [], [], None, [
            "knowledge base catalog has an invalid sources list; no verified evidence cited"
        ], False
    sources = list(catalog.get("sources") or [])
    root = kb_path.resolve().parent

    items: Optional[list[Any]] = None
    cache_key = None
    if _is_default_kb_dir(kb_path, _kb):
        stat_parts: list[Any] = []
        try:
            rels = ["catalog.yaml"] + [
                str(s.get("evidence_file")) for s in sources
                if isinstance(s, Mapping) and s.get("evidence_file")
            ]
            for rel in rels:
                p = Path(rel)
                if not p.is_absolute():
                    p = kb_path / p
                st = p.stat()
                stat_parts.append((str(p), st.st_mtime_ns, st.st_size))
            cache_key = (
                str(kb_path.resolve()),
                id(_kb.load_catalog), id(_kb.load_evidence),
                tuple(stat_parts),
            )
        except OSError:
            cache_key = None
    if cache_key is not None:
        cached_items = _RAW_CACHE.get(cache_key)
        if cached_items is not None:
            items = cached_items
    if items is None:
        try:
            loaded = _kb.load_evidence(kb_path)
        except Exception:
            return [], [], None, [
                "knowledge base evidence files are unavailable or invalid; no verified evidence cited"
            ], False
        items = list(loaded) if isinstance(loaded, (list, tuple)) else []
        if cache_key is not None:
            if len(_RAW_CACHE) >= 8:
                _RAW_CACHE.clear()
            _RAW_CACHE[cache_key] = items
    return sources, items, root, [], True


def _invoke_loader(loader: Any, kb_dir: Any) -> Any:
    if isinstance(loader, Mapping) or not callable(loader):
        return loader
    try:
        sig = inspect.signature(loader)
        accepts_positional = any(
            p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                       inspect.Parameter.POSITIONAL_OR_KEYWORD,
                       inspect.Parameter.VAR_POSITIONAL)
            for p in sig.parameters.values())
    except (TypeError, ValueError):
        accepts_positional = True
    return loader(kb_dir) if accepts_positional else loader()


def _load_injected_corpus(loader: Any, kb_dir: Any) -> tuple[list[Any], list[Any], Optional[Path], list[str], bool]:
    try:
        raw = _invoke_loader(loader, kb_dir)
    except Exception:
        return [], [], None, [
            "injected evidence loader failed; no verified evidence cited"
        ], False
    if not isinstance(raw, Mapping) and isinstance(raw, (tuple, list)) and len(raw) == 2:
        raw = {"sources": raw[0], "items": raw[1]}
    if not isinstance(raw, Mapping):
        return [], [], None, [
            "injected evidence loader returned an invalid payload; no verified evidence cited"
        ], False
    sources = raw.get("sources")
    if sources is None:
        catalog = raw.get("catalog")
        if isinstance(catalog, Mapping):
            sources = catalog.get("sources")
    items = raw.get("items")
    if not isinstance(sources, list) or not isinstance(items, list):
        return [], [], None, [
            "injected evidence loader is missing sources/items lists; no verified evidence cited"
        ], False
    root_raw = raw.get("root")
    root: Optional[Path] = None
    if root_raw is not None and str(root_raw).strip() != "":
        root = Path(str(root_raw))
    elif kb_dir is not None and str(kb_dir).strip() != "":
        root = Path(kb_dir).resolve().parent
    return list(sources), list(items), root, [], True


def _verified_cards(
    *,
    kb_dir: Any = None,
    loader: Any = None,
) -> tuple[list[tuple[dict[str, Any], str]], list[str], bool, bool]:
    """Return ``(cards_with_source_id, warnings, catalog_loaded, available)``."""
    if loader is not None:
        sources, items, root, warnings, catalog_loaded = _load_injected_corpus(loader, kb_dir)
    else:
        sources, items, root, warnings, catalog_loaded = _load_default_corpus(kb_dir)
    if not catalog_loaded:
        return [], list(warnings), False, False

    warnings = list(warnings)
    items_by_source: dict[Any, list[Mapping[str, Any]]] = {}
    malformed_items = 0
    for item in items:
        if not isinstance(item, Mapping):
            malformed_items += 1
            continue
        sid = item.get("source_id")
        items_by_source.setdefault(sid, []).append(item)
    if malformed_items:
        warnings.append(
            f"malformed evidence items excluded: {malformed_items}"
        )

    catalog_sources: dict[str, Mapping[str, Any]] = {}
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        sid = source.get("id")
        if not isinstance(sid, str) or not sid.strip() or sid in catalog_sources:
            continue
        catalog_sources[sid] = source

    accepted: dict[str, Mapping[str, Any]] = {}
    for sid in sorted(catalog_sources):
        source = catalog_sources[sid]
        count = len(items_by_source.get(sid, []))
        status = source.get("status")
        if status != "verified":
            warnings.append(
                f"source '{_clean_text(sid, max_len=80)}' excluded: status "
                f"'{_clean_text(status, max_len=24)}' is not verified"
                + (f" ({count} evidence item(s))" if count else "")
            )
            continue
        state = _verify_source_file(source, root)
        if state == "missing":
            warnings.append(
                f"source '{_clean_text(sid, max_len=80)}' excluded: declared source "
                "file is missing or unreadable (SHA-256 cannot be verified)"
                + (f" ({count} evidence item(s))" if count else "")
            )
            continue
        if state == "mismatch":
            warnings.append(
                f"source '{_clean_text(sid, max_len=80)}' excluded: source file "
                "SHA-256 mismatch"
                + (f" ({count} evidence item(s))" if count else "")
            )
            continue
        if state == "unverifiable":
            warnings.append(
                f"source '{_clean_text(sid, max_len=80)}' excluded: declared source "
                "file hash cannot be verified (missing path or verification root)"
                + (f" ({count} evidence item(s))" if count else "")
            )
            continue
        accepted[sid] = source

    # Items whose source_id is not registered at all.
    for sid in sorted(items_by_source, key=lambda k: str(k)):
        if sid in catalog_sources:
            continue
        count = len(items_by_source.get(sid) or [])
        warnings.append(
            f"source '{_clean_text(sid, max_len=80)}' is not registered in the "
            f"catalog; {count} evidence item(s) excluded"
        )

    nonverified_statuses: dict[str, int] = {}
    accepted_items: list[tuple[dict[str, Any], str]] = []
    seen_ids: set[str] = set()
    for sid in sorted(accepted):
        source = accepted[sid]
        for item in items_by_source.get(sid, []):
            item_status = item.get("status")
            if item_status != "verified":
                key = _clean_text(item_status, max_len=24) or "missing"
                nonverified_statuses[key] = nonverified_statuses.get(key, 0) + 1
                continue
            eid = item.get("id")
            if not isinstance(eid, str) or not _ID_RE.match(eid):
                warnings.append("evidence item with an invalid id excluded")
                continue
            if eid in seen_ids:
                warnings.append(
                    f"duplicate evidence id '{_clean_text(eid, max_len=80)}' excluded"
                )
                continue
            card = _card_from_evidence(item, source)
            if card is None:
                continue
            seen_ids.add(eid)
            accepted_items.append((card, sid))
    if nonverified_statuses:
        breakdown = ", ".join(
            f"{k}={nonverified_statuses[k]}" for k in sorted(nonverified_statuses)
        )
        warnings.append(
            "evidence item(s) excluded because item status is not verified: "
            + breakdown
        )
    accepted_items.sort(key=lambda pair: (pair[0]["id"], pair[1]))
    try:
        warnings = sorted(set(warnings))
    except TypeError:
        warnings = sorted({str(w) for w in warnings})
    return accepted_items, warnings, True, True


# ---------------------------------------------------------------------------
# Controlled relevance rules
# ---------------------------------------------------------------------------
def _norm_text(text: str) -> str:
    s = str(text or "").lower()
    s = s.replace("-", " ").replace("_", " ")
    return _SPACE_RE.sub(" ", s).strip()


def _norm_phrase(phrase: str) -> str:
    return _norm_text(phrase)


def _phrase_present(text_norm: str, phrase: str) -> bool:
    p = _norm_phrase(phrase)
    if not p:
        return False
    if re.search(r"[\u4e00-\u9fff]", p):
        return p in text_norm
    pattern = re.escape(p).replace(r"\ ", r"\s+")
    pre = r"(?<![a-z0-9])" if re.match(r"[a-z0-9]", p) else ""
    post = r"(?![a-z0-9])" if re.search(r"[a-z0-9]$", p) else ""
    return re.search(pre + pattern + post, text_norm) is not None


# Controlled phrases -> allowed verified source ids + topic weights + threshold.
# Deliberately small: a phrase must indicate the method/topic, a topic overlap
# must reach ``min_score`` and only the listed sources are eligible.
_CONCEPTS: tuple[dict[str, Any], ...] = (
    {
        "id": "gci_grid_convergence",
        "phrases": (
            "gci", "grid convergence index", "网格收敛指数",
            "grid convergence", "网格收敛性", "网格收敛",
            "mesh convergence", "网格收敛性检查",
            "mesh independence", "mesh independent", "网格无关性", "网格无关",
            "discretization error", "discretisation error", "离散误差",
            "richardson extrapolation", "理查森外推",
            "observed order", "apparent order", "表观阶",
        ),
        "source_ids": ("CELIK-2008-GCI",),
        "topic_weights": {
            "gci": 4, "grid-refinement": 3, "observed-order": 3,
            "representative-grid-size": 3, "richardson-extrapolation": 2,
            "approximate-relative-error": 2, "extrapolated-relative-error": 2,
            "systematic-refinement": 2, "refinement-factor": 2,
            "asymptotic-range": 2, "discretization-error": 2,
            "uncertainty-quantification": 1, "method-recommendation": 1,
        },
        "min_score": 5,
        "limit": 4,
        "source_cap": 4,
    },
    {
        "id": "wall_function_near_wall",
        "phrases": (
            "wall function", "wall-function", "wall functions", "wall-functions",
            "壁面函数", "wall shear stress", "wall shear-stress", "壁面剪应力",
            "near wall treatment", "near-wall treatment", "near wall modeling",
            "near-wall modeling", "近壁处理", "近壁建模",
            "y+", "y plus", "y-plus",
            "reattachment length", "reattachment", "再附长度", "再附",
            "backward facing step", "backward-facing step", "backward-facing-step",
            "后台阶", "rl",
        ),
        "source_ids": ("BULL-2013-IMPERIAL",),
        "topic_weights": {
            "wall-function": 5, "wall-functions": 5,
            "wall-function-limitations": 5, "standard-wall-functions": 5,
            "high-reynolds-wall-functions": 5,
            "wall-shear-stress": 3, "near-wall-modeling": 3, "y-plus": 3,
            "reattachment-length": 3, "reattachment": 2,
            "backward-facing-step": 2, "k-epsilon": 1,
            "turbulence-model-limitations": 1,
        },
        "min_score": 5,
        "limit": 4,
        "source_cap": 4,
    },
    {
        "id": "vof_free_surface",
        "phrases": (
            "vof", "volume of fluid", "volume-of-fluid", "volume fraction",
            "体积分数", "volume tracking",
            "free surface", "free-surface", "free surface flow",
            "自由液面", "自由面", "自由液面流",
            "multiphase", "multi-phase", "多相流",
            "two-phase flow", "two phase flow", "两相流",
            "interface capturing", "interface capture", "界面捕捉",
            "water wave", "水波",
        ),
        "source_ids": ("ZHONG-2019-VOF",),
        "topic_weights": {
            "vof": 5, "free-surface": 5, "multiphase-flow": 4,
            "two-phase": 4, "interface-capturing": 4,
            "sst-k-omega": 1, "grid-convergence": 1,
        },
        "min_score": 5,
        "limit": 3,
        "source_cap": 3,
    },
    {
        "id": "verification_validation_methodology",
        "phrases": (
            "verification and validation", "validation and verification",
            "verification & validation", "v&v", "v & v",
            "code verification", "solution verification",
            "verification study", "verification methodology",
            "validation methodology", "validation study",
            "computational uncertainty", "numerical uncertainty",
            "uncertainty quantification", "discretization uncertainty",
            "数值验证", "验证与确认", "方法学验证", "验证方法学",
            "不确定度量化", "数值不确定度", "不确定度评估",
        ),
        "source_ids": ("CELIK-2008-GCI",),
        "topic_weights": {
            "scope-limitation": 6, "uncertainty-reporting": 5,
            "editorial-policy": 4, "method-recommendation": 3,
            "code-verification": 3, "uncertainty-quantification": 2,
            "gci": 1, "verification": 1, "error-budget": 1,
        },
        "min_score": 5,
        "limit": 3,
        "source_cap": 3,
    },
    {
        "id": "spalart_allmaras",
        "phrases": (
            "spalart allmaras", "spalart-allmaras", "spalart & allmaras",
            "sa turbulence model", "sa model",
        ),
        "source_ids": ("SPALART-ALLMARAS-1994",),
        "topic_weights": {
            "spalart-allmaras": 5, "sa": 4, "one-equation-model": 4,
            "model-equations": 3, "model-versions": 2, "constants": 2,
            "turbulence-modeling": 2, "eddy-viscosity": 1,
            "working-variable": 1, "transport-equation": 1,
        },
        "min_score": 6,
        "limit": 3,
        "source_cap": 3,
    },
    {
        "id": "model_form_uncertainty",
        "phrases": (
            "model form uncertainty", "model-form uncertainty",
            "模型形式不确定度", "模型形式不确定性",
            "data driven turbulence", "data-driven turbulence", "数据驱动湍流",
            "rans model uncertainty", "rans model-form",
        ),
        "source_ids": ("DURAISAMY-2019",),
        "topic_weights": {
            "model-form-uncertainty": 5, "uncertainty-quantification": 3,
            "data-driven-modeling": 3, "rotational-corrections": 2,
            "near-wall-treatment": 1,
        },
        "min_score": 5,
        "limit": 2,
        "source_cap": 2,
    },
    {
        "id": "cylinder_flow_benchmark",
        "phrases": (
            "cylinder flow", "flow past a cylinder", "flow past a circular cylinder",
            "circular cylinder", "圆柱绕流", "vortex shedding", "卡门涡街",
            "strouhal number", "斯特劳哈尔",
        ),
        "source_ids": ("QU-2013-CYLINDER", "HENDERSON-1995-DRAG"),
        "topic_weights": {
            "cylinder-flow": 5, "circular-cylinder": 2, "strouhal-number": 3,
            "lift-fluctuation": 2, "recirculation-length": 2,
            "critical-reynolds-number": 3, "onset-of-vortex-shedding": 3,
            "base-pressure": 2, "time-averaging": 2, "drag-coefficient": 2,
        },
        "min_score": 6,
        "limit": 4,
        "source_cap": 2,
    },
    {
        "id": "finite_wing_benchmark",
        "phrases": (
            "finite wing", "finite-wing", "rectangular wing", "矩形翼",
            "有限翼", "wingtip vortex", "wing-tip vortex", "翼尖涡",
            "rectangular naca wing",
        ),
        "source_ids": (
            "PANDI-MITTAL-2023-FINITE-WING", "LOMBARD-2015-WINGTIP-LES",
        ),
        "topic_weights": {
            "finite-wing": 5, "wingtip-vortex": 5, "wing-tip-vortex": 5,
            "rectangular-wing": 3, "three-dimensional-wing": 2,
            "semi-span-wing": 2, "low-reynolds-number": 1,
            "direct-numerical-simulation": 1, "large-eddy-simulation": 1,
        },
        "min_score": 6,
        "limit": 4,
        "source_cap": 2,
    },
    {
        "id": "naca0012_airfoil",
        "phrases": ("naca 0012", "naca0012", "naca-0012"),
        "source_ids": ("NASA-TMR-NACA0012-2D",),
        "topic_weights": {
            "naca-0012": 5, "airfoil": 3, "two-dimensional": 2,
            "re-6-million": 1, "mach-0_15": 1, "fully-turbulent": 1,
            "validation-metrics": 3, "stall": 2, "surface-pressure": 2,
            "skin-friction": 2, "farfield-boundary": 1,
        },
        "min_score": 7,
        "limit": 3,
        "source_cap": 3,
    },
    {
        "id": "projectile_magnus_spin",
        "phrases": (
            "magnus", "magnus effect", "马格努斯", "马格努斯效应",
            "spinning projectile", "spin stabilized projectile",
            "spin-stabilized projectile", "旋转弹丸", "旋转稳定弹",
            "旋转稳定弹丸",
        ),
        "source_ids": (
            "ARL-TR-4929", "KHORMI-ALFIFI-2025", "NGUYEN-2025",
        ),
        "topic_weights": {
            "magnus-effect": 5, "spin": 4, "spinning-projectile": 3,
            "projectile-aerodynamics": 2, "ansr": 2,
            "projectile-exterior-ballistics": 2, "rotating-wall": 2,
            "turbulence-models": 1, "drag-coefficient": 1,
            "m33": 1, "m118": 1,
        },
        "min_score": 6,
        "limit": 4,
        "source_cap": 2,
    },
)


def _collect_report_text(value: Any, *, depth: int = 0) -> list[str]:
    if depth > 6:
        return []
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (int, float, bool)):
        return []
    if isinstance(value, Mapping):
        chunks: list[str] = []
        for key in sorted(value, key=lambda k: str(k)):
            k = str(key).lower()
            if k in {
                "evidence_matches", "evidence_citations", "context_hash",
                "sources", "provenance", "figures", "tables", "path",
                "path_abs", "source_files", "snapshot_path", "mesh_file",
                "config_path", "run_dir", "output_dir",
            }:
                continue
            chunks.extend(_collect_report_text(value[key], depth=depth + 1))
        return chunks
    if isinstance(value, (list, tuple, set, frozenset)):
        chunks = []
        for item in value:
            chunks.extend(_collect_report_text(item, depth=depth + 1))
        return chunks
    return []


def report_text_from_context(context: Any) -> str:
    """Extract only narrative fields used for conservative topic matching.

    Paths, tables, figures, provenance and any pre-existing evidence block are
    deliberately excluded.  Local numeric results are never used as triggers.
    """
    if isinstance(context, str):
        return context
    if not isinstance(context, Mapping):
        return ""
    parts: list[str] = []
    for key in (
        "title", "subtitle", "case_id", "summary", "abstract", "objective",
        "description", "conclusion", "conclusions", "claims", "findings",
        "text", "report_text", "body", "content",
    ):
        parts.extend(_collect_report_text(context.get(key), depth=1))
    parts.extend(_collect_report_text(context.get("sections"), depth=1))
    study = context.get("study")
    if isinstance(study, Mapping):
        for key in (
            "title", "summary", "abstract", "objective", "goal", "goal_summary",
            "description", "claims", "conclusions", "findings", "questions",
            "hypotheses",
        ):
            parts.extend(_collect_report_text(study.get(key), depth=2))
    plan = context.get("plan")
    if isinstance(plan, Mapping):
        for key in (
            "title", "summary", "abstract", "objective", "goal", "description",
            "claims", "conclusions", "methodology", "method",
        ):
            parts.extend(_collect_report_text(plan.get(key), depth=2))
    meta = context.get("meta")
    if isinstance(meta, Mapping):
        for key in ("title", "subtitle", "summary", "description"):
            parts.extend(_collect_report_text(meta.get(key), depth=2))
    return "\n".join(parts)


def _score_card(card: Mapping[str, Any], weights: Mapping[str, int]) -> int:
    score = 0
    for topic in card.get("topics") or []:
        score += int(weights.get(str(topic), 0))
    if card.get("support") == "direct":
        score += 1
    return score


def _clamp_max_citations(raw: Any) -> int:
    if raw is None:
        return DEFAULT_MAX_CITATIONS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_CITATIONS
    return max(0, min(MAX_CITATIONS_CAP, value))


def _unavailable_block(reason: str, max_citations: int) -> dict[str, Any]:
    return {
        "schema_version": EVIDENCE_SCHEMA,
        "enabled": True,
        "status": "unavailable",
        "count": 0,
        "max_citations": max_citations,
        "matches": [],
        "evidence_ids": [],
        "no_match_reason": reason,
        "warnings": [],
        "evidence_scope": EVIDENCE_SCOPE,
        "disclaimer": DISCLAIMER_EN,
        "disclaimer_zh": DISCLAIMER_ZH,
    }


def disabled_block(max_citations: Any = DEFAULT_MAX_CITATIONS) -> dict[str, Any]:
    """A JSON-safe block indicating that auto-assembly was explicitly disabled."""
    limit = _clamp_max_citations(max_citations)
    return {
        "schema_version": EVIDENCE_SCHEMA,
        "enabled": False,
        "status": "disabled",
        "count": 0,
        "max_citations": limit,
        "matches": [],
        "evidence_ids": [],
        "no_match_reason": "disabled",
        "warnings": [],
        "evidence_scope": EVIDENCE_SCOPE,
        "disclaimer": DISCLAIMER_EN,
        "disclaimer_zh": DISCLAIMER_ZH,
    }


def unavailable_block(
    reason: str = "knowledge_base_unavailable",
    *,
    max_citations: Any = DEFAULT_MAX_CITATIONS,
    warning: str = "knowledge base is unavailable; no verified evidence cited",
) -> dict[str, Any]:
    """Block used when the assembler itself could not be imported/executed."""
    block = _unavailable_block(_clean_text(reason, max_len=80), _clamp_max_citations(max_citations))
    block["warnings"] = [_clean_text(warning, max_len=240)]
    return block


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------
def assemble_report_evidence(
    context: Any = None,
    *,
    text: Optional[str] = None,
    kb_dir: Any = None,
    loader: Any = None,
    max_citations: Any = DEFAULT_MAX_CITATIONS,
) -> dict[str, Any]:
    """Return a deterministic, JSON-safe evidence block for ``context``/``text``.

    Never raises for an unavailable/malformed knowledge base; it returns an
    explicit no-match/unavailable block with path-free warnings instead.
    """
    limit = _clamp_max_citations(max_citations)
    cards_with_ids, warnings, catalog_loaded, available = _verified_cards(
        kb_dir=kb_dir, loader=loader)
    if limit == 0:
        block = _unavailable_block("max_citations_zero", limit)
        block["enabled"] = True
        block["status"] = "no_match" if available else "unavailable"
        block["warnings"] = list(warnings)
        return block
    if not available:
        block = _unavailable_block("knowledge_base_unavailable", limit)
        block["warnings"] = list(warnings)
        return block
    if not cards_with_ids:
        block = _unavailable_block("no_verified_evidence_available", limit)
        block["status"] = "no_match"
        block["warnings"] = list(warnings)
        return block

    query_text = text if text is not None else report_text_from_context(context)
    text_norm = _norm_text(query_text)
    if not text_norm:
        block = _unavailable_block("no_report_text", limit)
        block["status"] = "no_match"
        block["warnings"] = list(warnings)
        return block
    if len(text_norm) > 400000:
        text_norm = text_norm[:400000]
    triggered = [
        concept for concept in _CONCEPTS
        if any(_phrase_present(text_norm, phrase) for phrase in concept["phrases"])
    ]
    if not triggered:
        block = _unavailable_block("no_relevant_verified_evidence", limit)
        block["status"] = "no_match"
        block["warnings"] = list(warnings)
        return block

    merged: dict[str, dict[str, Any]] = {}
    for concept in triggered:
        allowed_sources = set(concept["source_ids"])
        candidates = []
        for card, sid in cards_with_ids:
            if sid not in allowed_sources:
                continue
            score = _score_card(card, concept["topic_weights"])
            if score >= int(concept["min_score"]):
                candidates.append((score, card["id"], card, sid))
        candidates.sort(key=lambda row: (-row[0], row[1]))
        selected: list[tuple[int, str, dict[str, Any], str]] = []
        per_source: dict[str, int] = {}
        for row in candidates:
            if len(selected) >= int(concept["limit"]):
                break
            sid = row[3]
            if per_source.get(sid, 0) >= int(concept["source_cap"]):
                continue
            selected.append(row)
            per_source[sid] = per_source.get(sid, 0) + 1
        for score, eid, card, sid in selected:
            existing = merged.get(eid)
            if existing is None or score > existing["score"]:
                merged[eid] = {
                    "score": score, "card": card, "source_id": sid,
                    "concepts": {concept["id"]},
                }
            else:
                existing["concepts"].add(concept["id"])

    if not merged:
        block = _unavailable_block("no_verified_evidence_above_threshold", limit)
        block["status"] = "no_match"
        block["warnings"] = list(warnings)
        return block

    ranked = sorted(merged.values(), key=lambda row: (-row["score"], row["card"]["id"]))
    final_cards: list[dict[str, Any]] = []
    final_ids: list[str] = []
    per_source: dict[str, int] = {}
    for row in ranked:
        if len(final_cards) >= limit:
            break
        sid = row["source_id"]
        if per_source.get(sid, 0) >= 4:
            continue
        per_source[sid] = per_source.get(sid, 0) + 1
        final_cards.append(dict(row["card"]))
        final_ids.append(row["card"]["id"])

    return {
        "schema_version": EVIDENCE_SCHEMA,
        "enabled": True,
        "status": "matched" if final_cards else "no_match",
        "count": len(final_cards),
        "max_citations": limit,
        "matches": final_cards,
        "evidence_ids": final_ids,
        "no_match_reason": None if final_cards else "max_citations_zero",
        "warnings": list(warnings),
        "evidence_scope": EVIDENCE_SCOPE,
        "disclaimer": DISCLAIMER_EN,
        "disclaimer_zh": DISCLAIMER_ZH,
    }


def ensure_report_evidence(
    context: Any,
    *,
    include_evidence: bool = True,
    kb_dir: Any = None,
    loader: Any = None,
    max_citations: Any = DEFAULT_MAX_CITATIONS,
) -> Optional[dict[str, Any]]:
    """Resolve the block an exporter should render (``None`` means disabled).

    A block already recorded in the context is an evidence snapshot from the
    build stage: render does not re-read the KB or mutate the caller context.
    Missing blocks are assembled on demand from the context narrative.
    """
    if not include_evidence:
        return None
    ctx = context if isinstance(context, Mapping) else {}
    existing = ctx.get("evidence_matches")
    if isinstance(existing, Mapping):
        block = normalize_evidence_block(existing, ctx.get("evidence_citations"))
        if not block.get("enabled"):
            return None
        return block
    return assemble_report_evidence(
        ctx, kb_dir=kb_dir, loader=loader, max_citations=max_citations)


def attach_report_evidence(
    context: Mapping[str, Any],
    *,
    include_evidence: bool = True,
    kb_dir: Any = None,
    loader: Any = None,
    max_citations: Any = DEFAULT_MAX_CITATIONS,
) -> dict[str, Any]:
    """Return a shallow-copied context with evidence fields set/replaced."""
    out = dict(context) if isinstance(context, Mapping) else {}
    if include_evidence:
        block = assemble_report_evidence(
            out, kb_dir=kb_dir, loader=loader, max_citations=max_citations)
    else:
        block = disabled_block(max_citations)
    out["evidence_citations"] = [dict(card) for card in block.get("matches") or []]
    out["evidence_matches"] = block
    return out


def normalize_evidence_block(
    block: Any,
    cards: Any = None,
) -> dict[str, Any]:
    """Sanitize a persisted evidence block (drop unknown keys / unsafe text)."""
    if not isinstance(block, Mapping):
        return disabled_block()
    raw_matches = block.get("matches")
    if not isinstance(raw_matches, list):
        raw_matches = block.get("citations")
    if (not isinstance(raw_matches, list) or not raw_matches) and isinstance(cards, list):
        raw_matches = cards
    if not isinstance(raw_matches, list):
        raw_matches = []
    safe_matches: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_matches:
        card = _sanitize_card(raw)
        if card is None or card["id"] in seen:
            continue
        seen.add(card["id"])
        safe_matches.append(card)
    enabled = block.get("enabled", True) is not False
    status_raw = str(block.get("status") or "").strip().lower()
    if not enabled:
        status = "disabled"
    elif safe_matches:
        status = "matched"
    elif status_raw in {"unavailable", "no_match"}:
        status = status_raw
    else:
        status = "no_match"
    warnings_raw = block.get("warnings")
    warnings: list[str] = []
    if isinstance(warnings_raw, list):
        for w in warnings_raw[:50]:
            text = _clean_text(w, max_len=300)
            if text and text not in warnings:
                warnings.append(text)
    reason_raw = block.get("no_match_reason")
    reason = None
    if not safe_matches and enabled:
        reason = _clean_text(reason_raw, max_len=80) or "no_verified_evidence_cited"
    elif not enabled:
        reason = "disabled"
    try:
        limit = _clamp_max_citations(block.get("max_citations"))
    except Exception:
        limit = DEFAULT_MAX_CITATIONS
    return {
        "schema_version": EVIDENCE_SCHEMA,
        "enabled": bool(enabled),
        "status": status,
        "count": len(safe_matches),
        "max_citations": limit,
        "matches": safe_matches,
        "evidence_ids": [c["id"] for c in safe_matches],
        "no_match_reason": reason,
        "warnings": warnings,
        "evidence_scope": EVIDENCE_SCOPE,
        "disclaimer": DISCLAIMER_EN,
        "disclaimer_zh": DISCLAIMER_ZH,
    }


def evidence_summary(block: Any) -> dict[str, Any]:
    """Manifest-safe summary (no card quotes/caveats needed; no paths)."""
    normalized = normalize_evidence_block(block)
    return {
        "schema_version": normalized["schema_version"],
        "enabled": normalized["enabled"],
        "status": normalized["status"],
        "count": normalized["count"],
        "evidence_ids": list(normalized["evidence_ids"]),
        "max_citations": normalized["max_citations"],
        "no_match_reason": normalized["no_match_reason"],
        "warnings": list(normalized["warnings"]),
        "evidence_scope": normalized["evidence_scope"],
        "disclaimer": normalized["disclaimer"],
    }


# ---------------------------------------------------------------------------
# Markdown / DOCX (via Markdown) appendix
# ---------------------------------------------------------------------------
_REASON_LABELS = {
    "knowledge_base_unavailable": (
        "知识库 catalog 缺失或无效（未回退到 generated 缓存）",
        "knowledge-base catalog is missing or invalid (no fallback to generated cache)",
    ),
    "no_report_text": (
        "报告上下文没有可用的主题文本",
        "the report context has no usable topic text",
    ),
    "no_relevant_verified_evidence": (
        "报告主题未命中受控主题规则",
        "the report topic did not match any controlled concept rule",
    ),
    "no_verified_evidence_available": (
        "知识库中没有通过校验的 verified 条目",
        "the knowledge base has no verified items that passed integrity checks",
    ),
    "no_verified_evidence_above_threshold": (
        "命中主题但没有 verified 条目达到相关度阈值",
        "a concept matched but no verified item reached the relevance threshold",
    ),
    "max_citations_zero": (
        "引用上限为 0",
        "the citation limit is 0",
    ),
    "no_verified_evidence_cited": (
        "没有可引用的已核验证据",
        "no verified evidence was available to cite",
    ),
    "disabled": (
        "本次导出已禁用知识库证据引用",
        "knowledge-base evidence citations were disabled for this export",
    ),
}


def _reason_label(reason: Any, language: str) -> str:
    key = str(reason or "")
    pair = _REASON_LABELS.get(key)
    if pair is None:
        return _clean_text(key, max_len=120)
    return pair[1] if language == "en" else pair[0]


def render_evidence_appendix(
    block: Any,
    *,
    language: str = "zh",
) -> list[str]:
    """Render the appendix lines for an evidence block or citation-card list."""
    if isinstance(block, list):
        block = normalize_evidence_block({"enabled": True, "matches": block})
    elif not isinstance(block, Mapping):
        block = disabled_block()
    else:
        block = normalize_evidence_block(block)
    if not block.get("enabled"):
        return []
    lang = "en" if str(language or "").lower().startswith("en") else "zh"
    matches = list(block.get("matches") or [])
    lines: list[str] = []
    if lang == "en":
        lines.extend(["## Knowledge-base evidence references", ""])
        lines.append("> " + DISCLAIMER_EN)
    else:
        lines.extend(["## 知识库证据引用", ""])
        lines.append("> " + DISCLAIMER_ZH)
    lines.append("")
    if not matches:
        lines.append(NO_MATCH_EN if lang == "en" else NO_MATCH_ZH)
        reason = block.get("no_match_reason")
        if reason:
            lines.append(
                ("- Reason: " if lang == "en" else "- 原因：")
                + _reason_label(reason, lang)
            )
        lines.append("")
    else:
        for card in matches:
            eid = card.get("id") or ""
            citation = card.get("citation_short") or eid
            lines.append(f"### [EV:{eid}] — {citation}")
            lines.append("")
            year = card.get("year") or ""
            doi = card.get("doi") or ""
            citation_bits = []
            if year:
                citation_bits.append(
                    ("Year: " if lang == "en" else "年份：") + str(year)
                )
            if doi:
                citation_bits.append("DOI: " + str(doi))
            if citation_bits:
                lines.append("- " + "; ".join(citation_bits))
            locator = card.get("locator_text") or ""
            lines.append(
                ("- Locator: " if lang == "en" else "- 定位：")
                + (locator or ("not provided" if lang == "en" else "未提供"))
            )
            quote = card.get("quote") or ""
            quote_line = ('"' + quote + '"') if quote else ""
            if card.get("quote_truncated"):
                quote_line += " (trimmed)" if lang == "en" else "（已截断）"
            lines.append(
                ("- Quote: " if lang == "en" else "- 引文：")
                + (quote_line or ("not provided" if lang == "en" else "未提供"))
            )
            caveats = card.get("caveats") or ""
            scope = card.get("scope") or ""
            limits = "; ".join(p for p in (caveats, scope) if p)
            lines.append(
                ("- Caveats/limits: " if lang == "en" else "- 注意事项/适用边界：")
                + (limits or ("see the cited source scope" if lang == "en"
                              else "见被引来源的适用范围"))
            )
            support = card.get("support") or ""
            topics = ", ".join(card.get("topics") or [])
            meta_bits = []
            if support:
                meta_bits.append(("support=" if lang == "en" else "支持类型=") + support)
            if topics:
                meta_bits.append(("topics=" if lang == "en" else "主题=") + topics)
            if meta_bits:
                lines.append("- " + "; ".join(meta_bits))
            lines.append("")
    warnings = list(block.get("warnings") or [])
    if warnings:
        lines.append(
            "Evidence assembly warnings:" if lang == "en"
            else "证据装配警告："
        )
        lines.append("")
        for warning in warnings:
            lines.append(f"- {warning}")
        lines.append("")
    return lines


__all__ = [
    "EVIDENCE_SCHEMA", "DEFAULT_MAX_CITATIONS", "MAX_CITATIONS_CAP",
    "MAX_QUOTE_CHARS", "EVIDENCE_SCOPE", "DISCLAIMER_EN", "DISCLAIMER_ZH",
    "NO_MATCH_EN", "NO_MATCH_ZH", "assemble_report_evidence",
    "attach_report_evidence", "ensure_report_evidence",
    "normalize_evidence_block", "evidence_summary", "report_text_from_context",
    "render_evidence_appendix", "disabled_block", "unavailable_block",
]
