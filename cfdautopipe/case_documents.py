"""Read-only upload inspection and normalization for cases, reports and papers.

This module is deliberately independent from the solver/runtime stack.  It only
reads user-supplied files, classifies them, verifies coarse magic/structure
signatures, extracts a small amount of document metadata when an optional
library is available, and writes *copies* with safe canonical names plus a
``manifest.json``.  Originals are never modified, moved, renamed or deleted.

It never launches Fluent/Prime/StarCCM+, never opens Word/Excel/browsers, never
executes macros/scripts and never follows links found inside documents.

Public entry points:
    normalize_documents(source_path, output_dir=None, *, dry_run=True, ...) -> dict
    inspect_file(path, ...) -> dict
    normalize_filename(filename) -> str
    validate_manifest_data(manifest) -> list[str]
    validate_manifest_file(path) -> list[str]

CLI:
    python scripts/normalize_documents.py <source> [--out DIR] [--write] [--json]
    python -m cfdautopipe.case_documents normalize <source> [--write]
    python -m cfdautopipe.case_documents validate <manifest.json>

Normalized layout (originals untouched)::

    <out_dir>/
      manifest.json
      files/
        <kind>/<canonical_name>

``kind`` is one of case/mesh/geometry/report/paper/reference/data/figure/other;
``status`` is one of accepted/quarantined/unsupported.  The manifest is an
audit/navigation aid, not a licence, copyright or validation verdict.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib
import json
import mimetypes
import os
import re
import shutil
import struct
import sys
import tempfile
import unicodedata
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:  # PyYAML is a core dependency, but keep this module importable without it.
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore[assignment]


REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_SCHEMA_ID = "cfdautopipe.case_documents.manifest.v1"
MANIFEST_FILENAME = "manifest.json"
DEFAULT_MAX_BYTES = 100 * 1024 * 1024  # 100 MiB per file (override with max_bytes/--max-bytes)
MAX_CANONICAL_STEM_CHARS = 80
MAX_CANONICAL_NAME_BYTES = 180
MAX_OOXML_ENTRIES = 10_000
MAX_OOXML_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_XML_SCAN_BYTES = 8 * 1024 * 1024

KINDS = (
    "case", "mesh", "geometry", "report", "paper",
    "reference", "data", "figure", "other",
)
STATUSES = ("accepted", "quarantined", "unsupported")
MAGIC_STRENGTHS = ("strict", "structural", "weak", "none")

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

# ext -> (default kind, mime, checker).  Multi-suffix extensions must be listed
# explicitly because they are matched before the last-dot suffix.
_ASSET_SPECS: dict[str, tuple[str, str, str]] = {
    # solver cases / meshes / geometry
    ".cas": ("case", "application/x-fluent-case", "opaque"),
    ".dat": ("case", "application/x-fluent-dat", "opaque"),
    ".cas.h5": ("case", "application/x-hdf5", "hdf5"),
    ".dat.h5": ("case", "application/x-hdf5", "hdf5"),
    ".msh": ("mesh", "application/x-fluent-mesh", "opaque"),
    ".msh.h5": ("mesh", "application/x-hdf5", "hdf5"),
    ".fmd": ("mesh", "application/x-fmd", "opaque"),
    ".mesh": ("mesh", "application/x-mesh", "opaque"),
    ".cgns": ("mesh", "application/x-cgns", "cgns"),
    ".unv": ("mesh", "application/x-unv", "opaque"),
    ".step": ("geometry", "model/step", "step"),
    ".stp": ("geometry", "model/step", "step"),
    ".x_t": ("geometry", "application/x-parasolid-text", "opaque"),
    ".x_b": ("geometry", "application/x-parasolid-binary", "opaque"),
    ".stl": ("geometry", "model/stl", "stl"),
    ".iges": ("geometry", "model/iges", "opaque"),
    ".igs": ("geometry", "model/iges", "opaque"),
    ".brep": ("geometry", "application/x-brep", "opaque"),
    ".scdoc": ("geometry", "application/x-scdoc", "opaque"),
    ".scdocx": ("geometry", "application/x-scdocx", "opaque"),
    # reports / papers / references
    ".pdf": ("paper", "application/pdf", "pdf"),
    ".docx": ("report", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    ".doc": ("report", "application/msword", "ole"),
    ".md": ("report", "text/markdown", "markdown"),
    ".txt": ("report", "text/plain", "text"),
    ".bib": ("reference", "application/x-bibtex", "text"),
    # numeric / tabular / config data
    ".csv": ("data", "text/csv", "text"),
    ".tsv": ("data", "text/tab-separated-values", "text"),
    ".xlsx": ("data", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    ".xls": ("data", "application/vnd.ms-excel", "ole"),
    ".json": ("data", "application/json", "json"),
    ".yaml": ("data", "application/yaml", "yaml"),
    ".yml": ("data", "application/yaml", "yaml"),
    # figures
    ".png": ("figure", "image/png", "png"),
    ".jpg": ("figure", "image/jpeg", "jpeg"),
    ".jpeg": ("figure", "image/jpeg", "jpeg"),
    ".gif": ("figure", "image/gif", "gif"),
    ".webp": ("figure", "image/webp", "webp"),
    ".bmp": ("figure", "image/bmp", "bmp"),
    ".tif": ("figure", "image/tiff", "tiff"),
    ".tiff": ("figure", "image/tiff", "tiff"),
    ".svg": ("figure", "image/svg+xml", "svg"),
}
_MULTI_SUFFIX_EXTS = sorted(
    (ext for ext in _ASSET_SPECS if ext.count(".") >= 2), key=len, reverse=True,
)
_DOC_HINTABLE_EXTS = {".pdf", ".docx", ".doc", ".md", ".txt"}

_PENDING_EXTS: dict[str, str] = {
    ".sim": "待确认：STAR-CCM+ .sim 暂不纳入自动规范化（需先确认格式/许可/大小策略）",
}
_EXECUTABLE_EXTS = {
    ".exe", ".dll", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".sh", ".bash",
    ".py", ".pyw", ".js", ".mjs", ".vbs", ".vbe", ".wsf", ".msi", ".msp",
    ".scr", ".lnk", ".jar", ".app", ".dmg", ".deb", ".rpm", ".apk", ".reg",
    ".hta", ".cpl", ".sys", ".drv",
}
_MACRO_EXTS = {".docm", ".xlsm", ".pptm", ".xlam", ".xltm", ".dotm", ".potm", ".ppsm"}
_ARCHIVE_EXTS = {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".iso",
    ".img", ".cab", ".msix", ".appx",
}
_SECRET_EXTS = {
    ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".gpg", ".asc",
}
_SECRET_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials", "secrets"}
_SYSTEM_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}

_PAPER_TOKENS = (
    "paper", "article", "manuscript", "preprint", "thesis", "dissertation",
    "论文", "文献", "学位论文", "期刊",
)
_REPORT_TOKENS = (
    "report", "rpt", "summary", "memo", "报告", "汇报", "周报", "月报",
    "计算书", "总结",
)
_REFERENCE_TOKENS = (
    "reference", "ref", "benchmark", "standard", "spec", "参考", "基准",
    "标准", "规范",
)

_COUNT_TOKEN_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff]|[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*"
)
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_ATX_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_SETEXT_H1_RE = re.compile(r"^=+\s*$")
_EXTERNAL_REL_RE = re.compile(
    r"""TargetMode\s*=\s*["']External["']""", re.IGNORECASE,
)


class DocumentNormalizationError(Exception):
    """User-facing refusal (bad source/output/policy)."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: str | os.PathLike[str]) -> str:
    """Stream a file and return its lowercase SHA-256 hex digest."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def _basename(raw: str) -> str:
    """Return the final path component of a possibly hostile filename."""
    text = unicodedata.normalize("NFKC", str(raw)).replace("\\", "/")
    return text.rsplit("/", 1)[-1]


def _split_extension(filename: str) -> tuple[str, str]:
    """Split basename into (stem, lowercase extension), honouring .cas.h5 etc."""
    base = _basename(filename).strip()
    low = base.lower()
    for ext in _MULTI_SUFFIX_EXTS:
        if low.endswith(ext) and len(base) > len(ext):
            return base[: -len(ext)], ext
    idx = base.rfind(".")
    if 0 < idx < len(base) - 1:
        return base[:idx], "." + base[idx + 1:].lower()
    if idx > 0 and idx == len(base) - 1:
        return base[:idx], ""
    return base, ""


def _sanitize_stem(stem: str) -> str:
    text = unicodedata.normalize("NFKC", stem).lower()
    chars = [
        ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_"
        for ch in text
    ]
    text = "".join(chars)
    text = re.sub(r"\s+", "_", text)
    text = re.sub(r"\.+", ".", text)
    text = re.sub(r"^[._-]+", "", text)
    text = re.sub(r"[._-]+$", "", text)
    if not text:
        text = "file"
    if text.split(".")[0] in _WINDOWS_RESERVED:
        text = "_" + text
    if len(text) > MAX_CANONICAL_STEM_CHARS:
        text = text[:MAX_CANONICAL_STEM_CHARS].rstrip("._-") or "file"
    return text


def _sanitize_ext(ext: str) -> str:
    text = unicodedata.normalize("NFKC", ext).lower()
    text = re.sub(r"[^a-z0-9._-]", "_", text)
    text = re.sub(r"\.+", ".", text)
    text = text.rstrip("._-")
    if text and not text.startswith("."):
        text = "." + text
    if len(text) > 24:
        text = text[:24].rstrip("._-")
    return text


def normalize_filename(filename: str) -> str:
    """Return a safe canonical filename (no path components, no traversal).

    * Unicode NFKC, ASCII lowercase (Chinese/Unicode letters are preserved).
    * Directory components are dropped; path separators and ``..`` cannot survive.
    * Illegal/control/whitespace characters become ``_``; runs are collapsed.
    * Windows reserved device names are prefixed with ``_``.
    * Known multi-suffix extensions (.cas.h5/.dat.h5/.msh.h5) are kept; the
      extension is lowercased.  Very long names are truncated to a safe size.
    """
    stem, ext = _split_extension(filename)
    clean_stem = _sanitize_stem(stem)
    clean_ext = _sanitize_ext(ext)
    full = clean_stem + clean_ext
    while len(full.encode("utf-8")) > MAX_CANONICAL_NAME_BYTES and len(clean_stem) > 1:
        clean_stem = clean_stem[:-1].rstrip("._-") or "f"
        full = clean_stem + clean_ext
    return full


def _dedupe_name(name: str, used: set[str]) -> str:
    """Return a unique canonical name, appending __2/__3 before the extension."""
    if name not in used:
        used.add(name)
        return name
    stem, ext = _split_extension(name)
    ext_bytes = len(ext.encode("utf-8"))
    for index in range(2, 100_000):
        suffix = f"__{index}"
        budget = MAX_CANONICAL_NAME_BYTES - ext_bytes - len(suffix)
        trimmed = stem
        while trimmed and len(trimmed.encode("utf-8")) > budget:
            trimmed = trimmed[:-1]
        trimmed = trimmed.rstrip("._-") or "f"
        candidate = f"{trimmed}{suffix}{ext}"
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise DocumentNormalizationError(f"cannot deduplicate canonical name: {name}")


def _has_traversal(rel: str) -> bool:
    """True when a manifest-relative path has traversal/absolute/drive pieces."""
    text = str(rel).replace("\\", "/")
    if not text or text.startswith("/"):
        return True
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return True
    if re.match(r"^[A-Za-z]:", parts[0]):
        return True
    return False


def _text_has_hint(text: str, tokens: Iterable[str]) -> bool:
    for token in tokens:
        if token.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text):
                return True
        elif token in text:
            return True
    return False


def _kind_hint(source_rel: str) -> str | None:
    posix = source_rel.replace("\\", "/").lower()
    parts = posix.split("/")
    candidates = [parts[-1], "/".join(parts[:-1])]
    for candidate in candidates:
        if not candidate:
            continue
        for kind, tokens in (
            ("paper", _PAPER_TOKENS),
            ("report", _REPORT_TOKENS),
            ("reference", _REFERENCE_TOKENS),
        ):
            if _text_has_hint(candidate, tokens):
                return kind
    return None


def classify_kind(source_rel: str, ext: str) -> str:
    """Best-effort kind from extension + filename/directory hints."""
    spec = _ASSET_SPECS.get(ext)
    if spec is None:
        return "other"
    default_kind = spec[0]
    if ext in _DOC_HINTABLE_EXTS:
        hint = _kind_hint(source_rel)
        if hint:
            return hint
    return default_kind


def _unsupported_reason(base_lower: str, ext: str) -> tuple[str, str] | None:
    if (
        base_lower.startswith("~$")
        or base_lower.startswith("~wrl")
        or base_lower in _SYSTEM_NAMES
        or ext == ".asv"
    ):
        return "office_temp_or_system_file", "临时/锁/系统文件，不是有效内容，不规范化"
    if (
        ext in _SECRET_EXTS
        or base_lower in _SECRET_NAMES
        or base_lower == ".env"
        or base_lower.startswith(".env.")
    ):
        return "secret_or_key_file", "密钥/凭据/环境文件禁止上传，不读取内容"
    if ext in _EXECUTABLE_EXTS:
        return "executable_or_script_extension", f"可执行文件/脚本扩展名 {ext} 不支持"
    if ext in _MACRO_EXTS:
        return "macro_enabled_office_file", f"启用宏的 Office 扩展名 {ext} 不支持"
    if ext in _ARCHIVE_EXTS:
        return "archive_not_unpacked", f"压缩包 {ext} 不自动解包；请解压后上传具体文件"
    if ext in _PENDING_EXTS:
        return "pending_confirmation", _PENDING_EXTS[ext]
    if ext not in _ASSET_SPECS:
        return "unsupported_extension", f"不支持的扩展名 {ext or '(无扩展名)'}"
    return None


def _mime_for_unsupported(ext: str) -> str:
    spec = _ASSET_SPECS.get(ext)
    if spec is not None:
        return spec[1]
    guessed, _ = mimetypes.guess_type(f"file{ext}")
    return guessed or "application/octet-stream"


def _unavailable_metadata(reason: str, extractor: str | None = None) -> dict[str, Any]:
    return {"available": False, "extractor": extractor, "reason": reason}


def _normalize_authors(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = [value]
    out: list[str] = []
    for item in items:
        if isinstance(item, Mapping):
            item = item.get("name") or item.get("author") or ""
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def _split_keywords(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw_items = [str(v) for v in value]
    else:
        raw_items = [str(value)]
    out: list[str] = []
    for item in raw_items:
        for part in re.split(r"[;,，；]", item):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def _iso_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    text = str(value).strip()
    return text or None


def _normalize_pdf_date(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    match = re.match(
        r"^(?:D:)?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", raw,
    )
    if not match:
        return raw
    year = int(match.group(1))
    month = int(match.group(2) or 1)
    day = int(match.group(3) or 1)
    hour = int(match.group(4) or 0)
    minute = int(match.group(5) or 0)
    second = int(match.group(6) or 0)
    try:
        dt = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return raw
    if match.group(4) is None:
        return dt.date().isoformat()
    return dt.isoformat()


# ---------------------------------------------------------------------------
# text decoding + metadata extraction (read-only, optional dependencies)
# ---------------------------------------------------------------------------

def _decode_text_bytes(data: bytes) -> tuple[str | None, str | None, str | None]:
    """Decode UTF-8/UTF-16 text; return (text, encoding, error)."""
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig"), "utf-8-sig", None
        except UnicodeDecodeError:
            return None, None, "invalid UTF-8 BOM text"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16"), "utf-16", None
        except UnicodeDecodeError:
            return None, None, "invalid UTF-16 text"
    if b"\x00" in data:
        return None, None, "NUL bytes found; looks binary rather than text"
    try:
        return data.decode("utf-8"), "utf-8", None
    except UnicodeDecodeError:
        return None, None, "not valid UTF-8/UTF-16 text"


def _split_front_matter(text: str) -> tuple[str | None, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    for index in range(1, len(lines)):
        if lines[index].strip() in ("---", "..."):
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1:])
    return None, text


def _markdown_h1(body: str) -> str | None:
    lines = body.splitlines()
    in_fence: str | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        fence = _FENCE_RE.match(stripped)
        if fence:
            marker = fence.group(1)[0]
            if in_fence is None:
                in_fence = marker
                continue
            if marker == in_fence:
                in_fence = None
                continue
        if in_fence is not None:
            continue
        atx = _ATX_H1_RE.match(line)
        if atx:
            return atx.group(1).strip()
        if (
            index + 1 < len(lines)
            and stripped
            and _SETEXT_H1_RE.match(lines[index + 1].strip())
        ):
            return stripped
    return None


def _strip_markdown_for_count(body: str) -> str:
    kept: list[str] = []
    in_fence: str | None = None
    for line in body.splitlines():
        stripped = line.strip()
        fence = _FENCE_RE.match(stripped)
        if fence:
            marker = fence.group(1)[0]
            if in_fence is None:
                in_fence = marker
                continue
            if marker == in_fence:
                in_fence = None
                continue
        if in_fence is None:
            kept.append(line)
    text = "\n".join(kept)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return text


def _count_words(text: str) -> int:
    return len(_COUNT_TOKEN_RE.findall(text))


def _extract_markdown_metadata(text: str) -> dict[str, Any]:
    front_text, body = _split_front_matter(text)
    front: dict[str, Any] = {}
    if front_text and yaml is not None:
        try:
            loaded = yaml.safe_load(front_text)
            if isinstance(loaded, dict):
                front = loaded
        except Exception:
            front = {}
    h1 = _markdown_h1(body)
    front_title = front.get("title")
    title = str(front_title).strip() if isinstance(front_title, str) and front_title.strip() else h1
    authors = _normalize_authors(front.get("authors", front.get("author")))
    date_value = front.get("date", front.get("created"))
    body_for_count = _strip_markdown_for_count(body)
    return {
        "available": True,
        "extractor": "markdown",
        "title": title,
        "h1": h1,
        "author": ", ".join(authors) if authors else None,
        "authors": authors,
        "date": _iso_value(date_value),
        "word_count": _count_words(body_for_count),
        "char_count": len(re.sub(r"\s+", "", body)),
        "has_front_matter": bool(front),
    }


def _extract_text_metadata(text: str) -> dict[str, Any]:
    first_line = None
    for line in text.splitlines():
        if line.strip():
            first_line = line.strip()[:200]
            break
    return {
        "available": True,
        "extractor": "text",
        "title": first_line,
        "word_count": _count_words(text),
        "char_count": len(re.sub(r"\s+", "", text)),
    }


def _extract_docx_metadata(path: Path, info: Mapping[str, Any] | None = None) -> dict[str, Any]:
    try:
        import docx  # type: ignore[import-not-found]
    except ImportError:
        return _unavailable_metadata("python_docx_not_installed", "python-docx")
    try:
        document = docx.Document(str(path))
        props = document.core_properties
        title = (props.title or "").strip() or None
        if not title:
            for paragraph in list(document.paragraphs)[:80]:
                style = (paragraph.style.name if paragraph.style is not None else "") or ""
                if style.strip().lower() in ("title", "heading 1", "heading1") and paragraph.text.strip():
                    title = paragraph.text.strip()
                    break
        author = (props.author or "").strip() or (props.last_modified_by or "").strip() or None
        created = _iso_value(props.created)
        modified = _iso_value(props.modified)
        result: dict[str, Any] = {
            "available": True,
            "extractor": "python-docx",
            "title": title,
            "author": author,
            "authors": [author] if author else [],
            "date": created or modified,
            "created": created,
            "modified": modified,
            "subject": (props.subject or "").strip() or None,
            "keywords": _split_keywords(props.keywords),
            "category": (props.category or "").strip() or None,
            "comments": (props.comments or "").strip() or None,
            "revision": props.revision,
        }
        if info is not None:
            result["external_links"] = int(info.get("external_links", 0))
        return result
    except Exception as exc:  # noqa: BLE001 - report a safe, bounded error
        return {
            "available": False,
            "extractor": "python-docx",
            "reason": f"docx parse failed: {type(exc).__name__}",
            "error": "docx_unreadable",
        }


def _import_pdf_reader():
    for module_name in ("pypdf", "PyPDF2"):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        reader = getattr(module, "PdfReader", None)
        if reader is not None:
            return module_name, reader
    return None, None


def _extract_pdf_metadata(path: Path) -> dict[str, Any]:
    module_name, reader_cls = _import_pdf_reader()
    if reader_cls is None:
        return _unavailable_metadata("pypdf_or_PyPDF2_not_installed", "pypdf")
    try:
        reader = reader_cls(str(path), strict=False)
        if bool(getattr(reader, "is_encrypted", False)):
            return {
                "available": False,
                "extractor": module_name,
                "reason": "encrypted PDF cannot be parsed read-only",
                "error": "pdf_encrypted",
            }
        pages = len(reader.pages)
        raw_info = reader.metadata or {}
        raw: dict[str, str] = {}
        for key, value in raw_info.items():
            raw[str(key).lstrip("/")] = str(value)
        lowered = {key.lower(): value for key, value in raw.items()}

        def pick(*names: str) -> str | None:
            for name in names:
                value = lowered.get(name.lower())
                if value is not None and str(value).strip():
                    return str(value).strip()
            return None

        title = pick("Title")
        author = pick("Author")
        created = _normalize_pdf_date(pick("CreationDate"))
        modified = _normalize_pdf_date(pick("ModDate"))
        return {
            "available": True,
            "extractor": module_name,
            "title": title,
            "author": author,
            "authors": [author] if author else [],
            "date": created or modified,
            "created": created,
            "modified": modified,
            "subject": pick("Subject"),
            "keywords": _split_keywords(pick("Keywords")),
            "creator": pick("Creator"),
            "producer": pick("Producer"),
            "pages": pages,
            "raw": raw,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "extractor": module_name,
            "reason": f"PDF parse failed: {type(exc).__name__}",
            "error": "pdf_unreadable",
        }


def _extract_xlsx_metadata(path: Path, info: Mapping[str, Any] | None = None) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            sheets = len([
                name for name in names
                if re.match(r"^xl/worksheets/sheet\d+\.xml$", name)
            ])
            core_name = next((n for n in names if n.lower() == "docprops/core.xml"), None)
            title = author = created = modified = None
            if core_name is not None:
                core = zf.read(core_name)
                if len(core) > MAX_XML_SCAN_BYTES:
                    return _unavailable_metadata("xlsx_core_properties_too_large")
                import xml.etree.ElementTree as ET
                root = ET.fromstring(core)
                values: dict[str, str] = {}
                for element in root.iter():
                    local = element.tag.rsplit("}", 1)[-1]
                    if element.text and element.text.strip():
                        values.setdefault(local, element.text.strip())
                title = values.get("title")
                author = values.get("creator") or values.get("lastModifiedBy")
                created = values.get("created")
                modified = values.get("modified")
            result: dict[str, Any] = {
                "available": bool(core_name or sheets),
                "extractor": "zip-core-properties",
                "title": title,
                "author": author,
                "authors": [author] if author else [],
                "date": created or modified,
                "created": created,
                "modified": modified,
                "sheets": sheets,
            }
            if info is not None:
                result["external_links"] = int(info.get("external_links", 0))
            if not result["available"]:
                result["reason"] = "no_core_properties_or_sheets"
            return result
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "extractor": "zip-core-properties",
            "reason": f"XLSX parse failed: {type(exc).__name__}",
            "error": "xlsx_unreadable",
        }


def extract_metadata(
    path: str | os.PathLike[str],
    ext: str,
    *,
    info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract bounded, read-only metadata for a supported extension."""
    file_path = Path(path)
    if ext == ".docx":
        return _extract_docx_metadata(file_path, info)
    if ext == ".pdf":
        return _extract_pdf_metadata(file_path)
    if ext == ".xlsx":
        return _extract_xlsx_metadata(file_path, info)
    if ext == ".md":
        data = file_path.read_bytes()
        text, _encoding, error = _decode_text_bytes(data)
        if text is None:
            return {
                "available": False, "extractor": "markdown",
                "reason": error or "text decode failed", "error": "text_decode_failed",
            }
        return _extract_markdown_metadata(text)
    if ext == ".txt":
        data = file_path.read_bytes()
        text, _encoding, error = _decode_text_bytes(data)
        if text is None:
            return {
                "available": False, "extractor": "text",
                "reason": error or "text decode failed", "error": "text_decode_failed",
            }
        return _extract_text_metadata(text)
    if ext == ".doc":
        return _unavailable_metadata("legacy_doc_metadata_not_extracted")
    if ext == ".xls":
        return _unavailable_metadata("legacy_xls_metadata_not_extracted")
    return _unavailable_metadata("not_applicable")


# ---------------------------------------------------------------------------
# magic / structure checks
# ---------------------------------------------------------------------------

def _magic_dict(
    checked: bool,
    ok: bool,
    strength: str,
    matched: str | None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "checked": bool(checked),
        "ok": bool(ok),
        "strength": strength,
        "matched": matched,
        "note": note,
    }


def _fail_magic(
    strength: str, note: str, code: str = "magic_mismatch",
) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    return _magic_dict(True, False, strength, None, note), code, note, {}


def _check_ooxml(path: Path, family: str) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    """Validate a DOCX/XLSX ZIP container without extracting or executing it."""
    info: dict[str, Any] = {"external_links": 0}
    with path.open("rb") as fh:
        head = fh.read(4)
    if not head.startswith(b"PK\x03\x04"):
        return (
            _magic_dict(True, False, "structural", None, "missing PK ZIP header"),
            "magic_mismatch",
            f"OOXML requires a PK ZIP header, got {head.hex()}",
            info,
        )
    try:
        with zipfile.ZipFile(path) as zf:
            entries = zf.infolist()
            if len(entries) > MAX_OOXML_ENTRIES:
                note = "OOXML ZIP has too many entries"
                return _magic_dict(True, False, "structural", None, note), "archive_structure_invalid", note, info
            if sum(item.file_size for item in entries) > MAX_OOXML_UNCOMPRESSED_BYTES:
                note = "OOXML uncompressed size exceeds the safety limit"
                return _magic_dict(True, False, "structural", None, note), "archive_structure_invalid", note, info
            names = [item.filename for item in entries]
            lowered = {name.lower() for name in names}
            if any(name.endswith("vbaproject.bin") for name in lowered):
                note = "OOXML container includes vbaProject.bin (macro-enabled content)"
                return _magic_dict(True, False, "structural", None, note), "macro_enabled_office_file", note, info
            required = (
                {"word/document.xml"}
                if family == "word"
                else {"[content_types].xml", "xl/workbook.xml"}
            )
            missing = sorted(required - lowered)
            if missing:
                note = f"OOXML container is missing required parts: {missing}"
                return _magic_dict(True, False, "structural", None, note), "archive_structure_invalid", note, info

            external_links = 0
            for item in entries:
                low = item.filename.lower()
                if not low.endswith((".xml", ".rels")) or item.file_size > MAX_XML_SCAN_BYTES:
                    continue
                raw = zf.read(item.filename)
                upper = raw.upper()
                if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
                    note = "OOXML XML part contains DOCTYPE/ENTITY declarations"
                    return _magic_dict(True, False, "structural", None, note), "xml_doctype_not_allowed", note, info
                if low == "[content_types].xml" and b"macroenabled" in raw.lower():
                    note = "OOXML content types declare macro-enabled content"
                    return _magic_dict(True, False, "structural", None, note), "macro_enabled_office_file", note, info
                if low.endswith(".rels"):
                    external_links += len(_EXTERNAL_REL_RE.findall(raw.decode("utf-8", errors="ignore")))
            info["external_links"] = external_links
            return (
                _magic_dict(True, True, "structural", "ooxml_zip_container", "OOXML structure checked; links are never followed"),
                "ok",
                "",
                info,
            )
    except (zipfile.BadZipFile, RuntimeError, ValueError, EOFError) as exc:
        note = f"invalid ZIP container: {exc}"
        return _magic_dict(True, False, "structural", None, note), "archive_structure_invalid", note, info
    except OSError as exc:
        note = f"cannot read ZIP container: {exc}"
        return _magic_dict(True, False, "structural", None, note), "archive_structure_invalid", note, info


def _check_svg(path: Path) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    info: dict[str, Any] = {}
    try:
        raw = path.read_bytes()
    except OSError as exc:
        note = f"cannot read SVG: {exc}"
        return _magic_dict(True, False, "strict", None, note), "magic_mismatch", note, info
    text, _encoding, error = _decode_text_bytes(raw)
    if text is None:
        note = error or "SVG is not valid UTF-8/UTF-16 text"
        return _magic_dict(True, False, "strict", None, note), "text_not_utf8", note, info
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        note = "SVG contains DOCTYPE/ENTITY declarations; refusing to parse"
        return _magic_dict(True, False, "strict", None, note), "xml_doctype_not_allowed", note, info
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        note = f"SVG XML parse failed: {exc}"
        return _magic_dict(True, False, "strict", None, note), "svg_xml_invalid", note, info
    local_name = root.tag.rsplit("}", 1)[-1].lower()
    if local_name != "svg":
        note = f"XML root is <{local_name}>, not <svg>"
        return _magic_dict(True, False, "strict", None, note), "magic_mismatch", note, info
    active_patterns = (
        r"<\s*script\b",
        r"\bon[a-z]+\s*=",
        r"javascript\s*:",
        r"""href\s*=\s*["']\s*(?:https?:|//|data:text/html)""",
        r"""xlink:href\s*=\s*["']\s*(?:https?:|//)""",
        r"""url\(\s*['"]?\s*(?:https?:|//)""",
    )
    for pattern in active_patterns:
        if re.search(pattern, text, re.IGNORECASE):
            note = "SVG contains script/event handler or external resource reference"
            return _magic_dict(True, False, "strict", None, note), "svg_active_content", note, info
    return _magic_dict(True, True, "strict", "svg_xml", "SVG XML parsed read-only; no active content detected"), "ok", "", info


def _check_stl(path: Path) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    size = path.stat().st_size
    with path.open("rb") as fh:
        head = fh.read(4096)
        if size > 84:
            fh.seek(80)
            count_bytes = fh.read(4)
        else:
            count_bytes = b""
    if size >= 84 and len(count_bytes) == 4:
        triangles = struct.unpack("<I", count_bytes)[0]
        if size == 84 + 50 * triangles:
            return _magic_dict(True, True, "structural", "stl_binary", "binary STL size/count consistent"), "ok", "", {}
    stripped = head.lstrip()
    if stripped.lower().startswith(b"solid"):
        try:
            with path.open("rb") as fh:
                fh.seek(max(0, size - 4096))
                tail = fh.read()
            if b"facet" in head.lower() and b"endsolid" in tail.lower():
                return _magic_dict(True, True, "structural", "stl_ascii", "ASCII STL markers found"), "ok", "", {}
        except OSError:
            pass
    note = "STL is neither a size-consistent binary STL nor an ASCII STL with facet/endsolid markers"
    return _magic_dict(True, False, "structural", None, note), "stl_structure_invalid", note, {}


def _check_step(path: Path) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    with path.open("rb") as fh:
        head = fh.read(64 * 1024).decode("latin-1", errors="ignore")
    if "ISO-10303-21" not in head:
        note = "STEP header ISO-10303-21 not found in the first 64 KiB"
        return _magic_dict(True, False, "structural", None, note), "step_structure_invalid", note, {}
    return _magic_dict(True, True, "structural", "step_header", "STEP ISO-10303-21 header found"), "ok", "", {}


def _check_hdf5(path: Path) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    signature = b"\x89HDF\r\n\x1a\n"
    with path.open("rb") as fh:
        head = fh.read(8192 + 8)
    for offset in (0, 512, 1024, 2048, 4096, 8192):
        if head[offset:offset + 8] == signature:
            return _magic_dict(True, True, "strict", "hdf5_signature", f"HDF5 signature at offset {offset}"), "ok", "", {}
    note = "HDF5 signature not found at the start or standard user-block offsets"
    return _magic_dict(True, False, "strict", None, note), "magic_mismatch", note, {}


def _check_cgns(path: Path) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    with path.open("rb") as fh:
        head = fh.read(8192 + 8)
    if head.startswith(b"CGNS"):
        return _magic_dict(True, True, "strict", "cgns_header", "CGNS header found"), "ok", "", {}
    signature = b"\x89HDF\r\n\x1a\n"
    for offset in (0, 512, 1024, 2048, 4096, 8192):
        if head[offset:offset + 8] == signature:
            return _magic_dict(True, True, "strict", "hdf5_signature", "CGNS/HDF5 signature found"), "ok", "", {}
    note = "neither a CGNS header nor an HDF5 signature was found"
    return _magic_dict(True, False, "strict", None, note), "magic_mismatch", note, {}


_FOREIGN_OPAQUE_MAGICS = (
    b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"#!", b"<?php",
    b"%PDF-", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a",
    b"\x89HDF\r\n\x1a\n",
)


def _check_opaque(path: Path, ext: str) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    with path.open("rb") as fh:
        head = fh.read(512)
    lowered = head.lstrip().lower()
    for magic in _FOREIGN_OPAQUE_MAGICS:
        if head.startswith(magic):
            note = f"opaque {ext} file starts with a foreign magic header ({magic[:8]!r})"
            return _magic_dict(True, False, "weak", None, note), "magic_mismatch", note, {}
    if lowered.startswith((b"<html", b"<!doctype html")):
        note = f"opaque {ext} file looks like an HTML page, not a CFD asset"
        return _magic_dict(True, False, "weak", None, note), "magic_mismatch", note, {}
    if head.startswith(b"PK\x03\x04") and ext != ".scdocx":
        note = f"opaque {ext} file is a ZIP container; refusing to accept it by extension"
        return _magic_dict(True, False, "weak", None, note), "magic_mismatch", note, {}
    if head.startswith(b"PK\x03\x04"):
        return _magic_dict(True, True, "weak", "zip_container_unverified", "ZIP container accepted weakly for .scdocx; content not parsed"), "ok", "", {}
    return _magic_dict(True, True, "weak", "opaque_header_sanity", "proprietary format: extension + non-empty + header sanity only"), "ok", "", {}


def _check_magic(path: Path, ext: str, checker: str) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    """Return (magic dict, reason_code, reason_detail, info)."""
    info: dict[str, Any] = {}
    if checker == "opaque":
        return _check_opaque(path, ext)
    if checker == "docx":
        return _check_ooxml(path, "word")
    if checker == "xlsx":
        return _check_ooxml(path, "xl")
    if checker == "pdf":
        with path.open("rb") as fh:
            head = fh.read(8)
        if head.startswith(b"%PDF-"):
            return _magic_dict(True, True, "strict", "pdf_header", "%PDF- header found"), "ok", "", info
        return _fail_magic("strict", f"PDF requires a %PDF- header, got {head.hex()}")
    if checker == "ole":
        with path.open("rb") as fh:
            head = fh.read(8)
        if head == bytes.fromhex("d0cf11e0a1b11ae1"):
            return _magic_dict(True, True, "strict", "ole_header", "OLE compound document header found"), "ok", "", info
        return _fail_magic("strict", f"legacy Office file requires an OLE header, got {head.hex()}")
    if checker == "png":
        with path.open("rb") as fh:
            head = fh.read(8)
        if head == b"\x89PNG\r\n\x1a\n":
            return _magic_dict(True, True, "strict", "png_header", "PNG signature found"), "ok", "", info
        return _fail_magic("strict", f"PNG requires the PNG signature, got {head.hex()}")
    if checker == "jpeg":
        with path.open("rb") as fh:
            head = fh.read(3)
        if head == b"\xff\xd8\xff":
            return _magic_dict(True, True, "strict", "jpeg_header", "JPEG SOI marker found"), "ok", "", info
        return _fail_magic("strict", f"JPEG requires ff d8 ff, got {head.hex()}")
    if checker == "gif":
        with path.open("rb") as fh:
            head = fh.read(6)
        if head in (b"GIF87a", b"GIF89a"):
            return _magic_dict(True, True, "strict", "gif_header", "GIF header found"), "ok", "", info
        return _fail_magic("strict", f"GIF requires GIF87a/GIF89a, got {head!r}")
    if checker == "webp":
        with path.open("rb") as fh:
            head = fh.read(12)
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return _magic_dict(True, True, "strict", "webp_header", "RIFF/WEBP header found"), "ok", "", info
        return _fail_magic("strict", f"WebP requires RIFF....WEBP, got {head[:12]!r}")
    if checker == "bmp":
        with path.open("rb") as fh:
            head = fh.read(2)
        if head == b"BM":
            return _magic_dict(True, True, "strict", "bmp_header", "BMP header found"), "ok", "", info
        return _fail_magic("strict", f"BMP requires BM, got {head.hex()}")
    if checker == "tiff":
        with path.open("rb") as fh:
            head = fh.read(4)
        if head in (b"II*\x00", b"MM\x00*"):
            return _magic_dict(True, True, "strict", "tiff_header", "TIFF header found"), "ok", "", info
        return _fail_magic("strict", f"TIFF requires II*\\0 or MM\\0*, got {head.hex()}")
    if checker == "svg":
        return _check_svg(path)
    if checker == "stl":
        return _check_stl(path)
    if checker == "step":
        return _check_step(path)
    if checker == "hdf5":
        return _check_hdf5(path)
    if checker == "cgns":
        return _check_cgns(path)
    if checker in ("text", "markdown", "json", "yaml"):
        raw = path.read_bytes()
        text, encoding, error = _decode_text_bytes(raw)
        if text is None:
            return _fail_magic("strict", error or "not valid UTF-8/UTF-16 text", "text_not_utf8")
        matched = "text_utf8" if encoding in ("utf-8", "utf-8-sig") else "text_utf16"
        if checker == "json":
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                return _fail_magic("strict", f"invalid JSON: {exc.msg}", "json_invalid")
            matched = "json_text"
        elif checker == "yaml" and yaml is not None:
            try:
                yaml.safe_load(text)
            except yaml.YAMLError as exc:
                return _fail_magic("strict", f"invalid YAML: {type(exc).__name__}", "yaml_invalid")
            matched = "yaml_text"
        return _magic_dict(True, True, "strict", matched, f"decoded as {encoding}"), "ok", "", info
    raise DocumentNormalizationError(f"internal error: unknown checker {checker!r}")


# ---------------------------------------------------------------------------
# per-file inspection
# ---------------------------------------------------------------------------

def inspect_file(
    path: str | os.PathLike[str],
    *,
    source_rel: str | None = None,
    used_names: set[str] | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    kind_override: str | None = None,
    extract_document_metadata: bool = True,
) -> dict[str, Any]:
    """Classify and inspect one file without modifying it."""
    file_path = Path(path)
    rel = (source_rel if source_rel is not None else file_path.name).replace("\\", "/")
    raw_name = rel.rsplit("/", 1)[-1]
    canonical = normalize_filename(raw_name)
    if used_names is not None:
        canonical = _dedupe_name(canonical, used_names)
    size, digest = _hash_file(file_path)
    base_lower = _basename(raw_name).lower()
    _stem, ext = _split_extension(raw_name)
    if kind_override is not None and kind_override not in KINDS:
        raise DocumentNormalizationError(f"unknown kind override {kind_override!r}; allowed: {list(KINDS)}")

    def record(
        *,
        kind: str,
        mime: str,
        magic: dict[str, Any],
        status: str,
        reason_code: str,
        reason: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "source_rel": rel,
            "kind": kind,
            "canonical_name": canonical,
            "normalized_path": f"files/{kind}/{canonical}" if status == "accepted" else None,
            "bytes": size,
            "sha256": digest,
            "mime": mime,
            "magic": magic,
            "status": status,
            "reason_code": reason_code,
            "reason": reason,
            "metadata": metadata,
        }

    if _has_traversal(rel):
        return record(
            kind=kind_override or ("other" if ext not in _ASSET_SPECS else classify_kind(rel, ext)),
            mime=_mime_for_unsupported(ext),
            magic=_magic_dict(False, False, "none", None, "unsafe path; not inspected"),
            status="quarantined",
            reason_code="unsafe_path",
            reason="relative path contains traversal/absolute/empty segments",
            metadata=_unavailable_metadata("skipped_quarantined"),
        )

    unsupported = _unsupported_reason(base_lower, ext)
    if unsupported is not None:
        code, reason = unsupported
        return record(
            kind=kind_override or "other",
            mime=_mime_for_unsupported(ext),
            magic=_magic_dict(False, False, "none", None, "extension unsupported; magic not checked"),
            status="unsupported",
            reason_code=code,
            reason=reason,
            metadata=_unavailable_metadata("not_supported"),
        )

    spec_kind, mime, checker = _ASSET_SPECS[ext]
    kind = kind_override or classify_kind(rel, ext)
    if size == 0:
        return record(
            kind=kind, mime=mime,
            magic=_magic_dict(False, False, "none", None, "empty file"),
            status="quarantined", reason_code="empty_file", reason="file is empty (0 bytes)",
            metadata=_unavailable_metadata("skipped_quarantined"),
        )
    if size > max_bytes:
        return record(
            kind=kind, mime=mime,
            magic=_magic_dict(False, False, "none", None, "size limit exceeded; not inspected"),
            status="quarantined", reason_code="too_large",
            reason=f"file is {size} bytes, exceeding max_bytes={max_bytes}",
            metadata=_unavailable_metadata("skipped_quarantined"),
        )
    magic, code, detail, info = _check_magic(file_path, ext, checker)
    if not magic["ok"]:
        return record(
            kind=kind, mime=mime, magic=magic,
            status="quarantined", reason_code=code, reason=detail,
            metadata=_unavailable_metadata("skipped_quarantined"),
        )
    if extract_document_metadata:
        metadata = extract_metadata(file_path, ext, info=info)
    else:
        metadata = _unavailable_metadata("metadata_extraction_disabled")
    if metadata.get("error"):
        return record(
            kind=kind, mime=mime, magic=magic,
            status="quarantined", reason_code=str(metadata["error"]),
            reason=str(metadata.get("reason") or metadata["error"]),
            metadata=metadata,
        )
    meta_note = (
        f"metadata extracted ({metadata.get('extractor')})"
        if metadata.get("available")
        else f"metadata unavailable ({metadata.get('reason')})"
    )
    return record(
        kind=kind, mime=mime, magic=magic,
        status="accepted", reason_code="accepted",
        reason=f"accepted; magic ok ({magic['matched']}); {meta_note}",
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# normalization run
# ---------------------------------------------------------------------------

def _is_excluded(rel: str, patterns: Sequence[str]) -> bool:
    name = rel.rsplit("/", 1)[-1].lower()
    rel_lower = rel.lower()
    return any(
        fnmatch.fnmatchcase(rel_lower, pattern.lower())
        or fnmatch.fnmatchcase(name, pattern.lower())
        for pattern in patterns
    )


def _collect_entries(
    src: Path,
    exclude: Sequence[str],
    skipped: list[dict[str, str]],
) -> list[tuple[Path, str]]:
    if src.is_file():
        if _is_excluded(src.name, exclude):
            skipped.append({"source_rel": src.name, "reason_code": "excluded", "reason": "matched exclude pattern"})
            return []
        return [(src, src.name)]
    if not src.is_dir():
        raise DocumentNormalizationError(f"source is neither a file nor a directory: {src}")
    root_resolved = src.resolve()
    entries: list[tuple[Path, str]] = []
    for root, dirs, files in os.walk(src, topdown=True, followlinks=False):
        root_path = Path(root)
        kept_dirs: list[str] = []
        for dirname in sorted(dirs):
            dir_path = root_path / dirname
            if dir_path.is_symlink():
                skipped.append({
                    "source_rel": dir_path.relative_to(src).as_posix(),
                    "reason_code": "symlink_not_followed",
                    "reason": "symlinked directory is not followed",
                })
            else:
                kept_dirs.append(dirname)
        dirs[:] = kept_dirs
        files.sort()
        for name in files:
            full = root_path / name
            rel = full.relative_to(src).as_posix()
            if _is_excluded(rel, exclude):
                skipped.append({"source_rel": rel, "reason_code": "excluded", "reason": "matched exclude pattern"})
                continue
            if full.is_symlink():
                skipped.append({"source_rel": rel, "reason_code": "symlink_not_followed", "reason": "symlink is not followed"})
                continue
            if not full.is_file():
                skipped.append({"source_rel": rel, "reason_code": "not_regular_file", "reason": "not a regular file"})
                continue
            try:
                resolved = full.resolve()
                if not resolved.is_relative_to(root_resolved):
                    skipped.append({"source_rel": rel, "reason_code": "unsafe_path", "reason": "resolves outside source directory"})
                    continue
            except OSError as exc:
                skipped.append({"source_rel": rel, "reason_code": "unreadable", "reason": f"cannot resolve path: {type(exc).__name__}"})
                continue
            entries.append((full, rel))
    entries.sort(key=lambda item: item[1])
    return entries


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _copy_and_verify(src: Path, dest: Path, expected_sha256: str) -> None:
    """Copy src to dest via a temp file, verifying the SHA-256 while copying."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    digest = hashlib.sha256()
    try:
        with src.open("rb") as src_fh, os.fdopen(fd, "wb") as dst_fh:
            for chunk in iter(lambda: src_fh.read(1 << 20), b""):
                digest.update(chunk)
                dst_fh.write(chunk)
        if digest.hexdigest() != expected_sha256:
            raise DocumentNormalizationError(
                f"source changed during normalization (sha256 mismatch): {src}"
            )
        os.replace(tmp_name, dest)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def normalize_documents(
    source_path: str | os.PathLike[str],
    output_dir: str | os.PathLike[str] | None = None,
    *,
    dry_run: bool = True,
    max_bytes: int = DEFAULT_MAX_BYTES,
    force: bool = False,
    kind_overrides: Mapping[str, str] | None = None,
    exclude: Sequence[str] = (),
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Inspect ``source_path`` and optionally write normalized copies + manifest.

    ``dry_run=True`` (the default) writes nothing.  With ``dry_run=False`` the
    accepted files are copied to ``<output_dir>/files/<kind>/<canonical_name>``
    and ``<output_dir>/manifest.json`` is written.  Originals are only read.
    """
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise DocumentNormalizationError("max_bytes must be a positive integer")
    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise DocumentNormalizationError(f"source not found: {src}")
    out_path = Path(output_dir).expanduser().resolve() if output_dir is not None else None
    if out_path is not None:
        if src.is_dir() and out_path.is_relative_to(src):
            raise DocumentNormalizationError("output directory must not be inside the source directory")
        if out_path.exists() and not out_path.is_dir():
            raise DocumentNormalizationError(f"output path exists and is not a directory: {out_path}")
        if not dry_run and out_path.exists() and any(out_path.iterdir()) and not force:
            raise DocumentNormalizationError(
                f"output directory already exists and is not empty: {out_path} "
                "(refusing to overwrite; pass force/--force to rebuild normalized output)"
            )
    elif not dry_run:
        raise DocumentNormalizationError("output_dir is required when dry_run=False")

    overrides: dict[str, str] = {}
    for key, value in dict(kind_overrides or {}).items():
        if value not in KINDS:
            raise DocumentNormalizationError(f"unknown kind override {value!r} for {key!r}")
        overrides[str(key).replace("\\", "/")] = value
    exclude_patterns = tuple(str(pattern) for pattern in exclude)

    skipped: list[dict[str, str]] = []
    entries = _collect_entries(src, exclude_patterns, skipped)
    if not entries and not skipped:
        raise DocumentNormalizationError(f"source contains no files to normalize: {src}")

    used_names: set[str] = set()
    records: list[dict[str, Any]] = []
    source_map: list[Path] = []
    for file_path, rel in entries:
        override = overrides.get(rel)
        records.append(inspect_file(
            file_path,
            source_rel=rel,
            used_names=used_names,
            max_bytes=max_bytes,
            kind_override=override,
        ))
        source_map.append(file_path)

    accepted = [r for r in records if r["status"] == "accepted"]
    summary = {
        "total": len(records),
        "accepted": len(accepted),
        "quarantined": sum(1 for r in records if r["status"] == "quarantined"),
        "unsupported": sum(1 for r in records if r["status"] == "unsupported"),
        "skipped": len(skipped),
        "total_bytes": sum(int(r["bytes"]) for r in records),
        "accepted_bytes": sum(int(r["bytes"]) for r in accepted),
    }
    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA_ID,
        "generated_at": generated_at or _utc_now(),
        "source": {"name": src.name, "type": "directory" if src.is_dir() else "file"},
        "policy": {
            "max_bytes": max_bytes,
            "follow_symlinks": False,
            "extract_metadata": True,
        },
        "dry_run": bool(dry_run),
        "written": False,
        "summary": summary,
        "files": records,
        "skipped": skipped,
    }
    if dry_run:
        result = dict(manifest)
        result["manifest_path"] = None
        result["output_dir"] = str(out_path) if out_path is not None else None
        return result

    assert out_path is not None
    out_path.mkdir(parents=True, exist_ok=True)
    files_root = out_path / "files"
    if force and (out_path / MANIFEST_FILENAME).is_file() and files_root.is_dir():
        if files_root.resolve().is_relative_to(out_path.resolve()):
            shutil.rmtree(files_root)
    files_root.mkdir(parents=True, exist_ok=True)
    for record, file_path in zip(records, source_map):
        if record["status"] != "accepted":
            continue
        dest = out_path / record["normalized_path"]
        if not dest.resolve().is_relative_to(out_path.resolve()):
            raise DocumentNormalizationError(f"unsafe normalized path: {record['normalized_path']}")
        _copy_and_verify(file_path, dest, record["sha256"])
    manifest["dry_run"] = False
    manifest["written"] = True
    manifest_path = out_path / MANIFEST_FILENAME
    _atomic_write_json(manifest_path, manifest)
    result = dict(manifest)
    result["manifest_path"] = str(manifest_path)
    result["output_dir"] = str(out_path)
    return result


# ---------------------------------------------------------------------------
# manifest validation
# ---------------------------------------------------------------------------

def validate_manifest_data(manifest: Any) -> list[str]:
    """Pure validation of a manifest mapping; returns a list of errors."""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    if manifest.get("schema") != MANIFEST_SCHEMA_ID:
        errors.append(f"schema must be {MANIFEST_SCHEMA_ID!r}")
    if not isinstance(manifest.get("generated_at"), str) or not manifest.get("generated_at"):
        errors.append("generated_at must be a non-empty string")
    source = manifest.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("name"), str) or source.get("type") not in ("file", "directory"):
        errors.append("source must be {name: string, type: file|directory}")
    policy = manifest.get("policy")
    if not isinstance(policy, dict):
        errors.append("policy must be an object")
    else:
        max_bytes = policy.get("max_bytes")
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            errors.append("policy.max_bytes must be a positive integer")
        for key in ("follow_symlinks", "extract_metadata"):
            if not isinstance(policy.get(key), bool):
                errors.append(f"policy.{key} must be a boolean")
    for key in ("dry_run", "written"):
        if not isinstance(manifest.get(key), bool):
            errors.append(f"{key} must be a boolean")
    files = manifest.get("files")
    if not isinstance(files, list):
        errors.append("files must be a list")
        files = []
    skipped = manifest.get("skipped", [])
    if not isinstance(skipped, list):
        errors.append("skipped must be a list")
        skipped = []
    counts = {status: 0 for status in STATUSES}
    total_bytes = 0
    accepted_bytes = 0
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    for index, item in enumerate(files):
        prefix = f"files[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} must be an object")
            continue
        for field in (
            "source_rel", "kind", "canonical_name", "normalized_path", "bytes",
            "sha256", "mime", "magic", "status", "reason_code", "reason", "metadata",
        ):
            if field not in item:
                errors.append(f"{prefix} missing field: {field}")
        rel = item.get("source_rel")
        if not isinstance(rel, str) or _has_traversal(rel):
            errors.append(f"{prefix}.source_rel must be a safe relative POSIX path")
        kind = item.get("kind")
        if kind not in KINDS:
            errors.append(f"{prefix}.kind must be one of {list(KINDS)}")
        status = item.get("status")
        if status not in STATUSES:
            errors.append(f"{prefix}.status must be one of {list(STATUSES)}")
        else:
            counts[status] += 1
        name = item.get("canonical_name")
        if (
            not isinstance(name, str) or not name
            or "/" in name or "\\" in name or ".." in name
            or name != normalize_filename(name)
        ):
            errors.append(f"{prefix}.canonical_name must be a safe canonical filename")
        else:
            if name.lower() in seen_names:
                errors.append(f"{prefix}.canonical_name duplicate: {name}")
            seen_names.add(name.lower())
        normalized_path = item.get("normalized_path")
        if status == "accepted":
            expected_path = f"files/{kind}/{name}"
            if normalized_path != expected_path:
                errors.append(f"{prefix}.normalized_path must be {expected_path!r} for accepted files")
            elif _has_traversal(str(normalized_path)):
                errors.append(f"{prefix}.normalized_path is unsafe")
            else:
                if normalized_path in seen_paths:
                    errors.append(f"{prefix}.normalized_path duplicate: {normalized_path}")
                seen_paths.add(normalized_path)
        elif normalized_path is not None:
            errors.append(f"{prefix}.normalized_path must be null when status is {status!r}")
        size = item.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            errors.append(f"{prefix}.bytes must be a non-negative integer")
        else:
            total_bytes += size
            if status == "accepted":
                accepted_bytes += size
        sha = item.get("sha256")
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            errors.append(f"{prefix}.sha256 must be 64 lowercase hex characters")
        mime = item.get("mime")
        if not isinstance(mime, str) or not mime.strip():
            errors.append(f"{prefix}.mime must be a non-empty string")
        magic = item.get("magic")
        if not isinstance(magic, dict):
            errors.append(f"{prefix}.magic must be an object")
        else:
            for key in ("checked", "ok"):
                if not isinstance(magic.get(key), bool):
                    errors.append(f"{prefix}.magic.{key} must be a boolean")
            if magic.get("strength") not in MAGIC_STRENGTHS:
                errors.append(f"{prefix}.magic.strength must be one of {list(MAGIC_STRENGTHS)}")
            if magic.get("matched") is not None and not isinstance(magic.get("matched"), str):
                errors.append(f"{prefix}.magic.matched must be a string or null")
        metadata = item.get("metadata")
        if not isinstance(metadata, dict) or not isinstance(metadata.get("available"), bool):
            errors.append(f"{prefix}.metadata must be an object with boolean available")
        for field in ("reason_code", "reason"):
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{prefix}.{field} must be a non-empty string")

    for index, item in enumerate(skipped):
        if not isinstance(item, dict):
            errors.append(f"skipped[{index}] must be an object")
            continue
        if not isinstance(item.get("source_rel"), str) or _has_traversal(str(item.get("source_rel"))):
            errors.append(f"skipped[{index}].source_rel must be a safe relative path")
        if not isinstance(item.get("reason_code"), str) or not isinstance(item.get("reason"), str):
            errors.append(f"skipped[{index}] requires reason_code and reason strings")

    summary = manifest.get("summary")
    if not isinstance(summary, dict):
        errors.append("summary must be an object")
    else:
        expected_summary = {
            "total": len(files),
            "accepted": counts["accepted"],
            "quarantined": counts["quarantined"],
            "unsupported": counts["unsupported"],
            "skipped": len(skipped),
            "total_bytes": total_bytes,
            "accepted_bytes": accepted_bytes,
        }
        for key, value in expected_summary.items():
            if summary.get(key) != value:
                errors.append(f"summary.{key} must be {value}, got {summary.get(key)!r}")
    return errors


def validate_manifest_file(path: str | os.PathLike[str]) -> list[str]:
    """Load a manifest JSON file and validate it; raises on unreadable JSON."""
    manifest_path = Path(path)
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DocumentNormalizationError(f"cannot read manifest {manifest_path}: {exc}") from exc
    return validate_manifest_data(data)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _add_normalize_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("source_path", help="用户上传文件或目录（只读；原件不改动）")
    parser.add_argument(
        "--out", dest="output_dir", default="normalized",
        help="规范化输出目录（默认 ./normalized；写入 files/<kind>/<canonical_name> 与 manifest.json）",
    )
    parser.add_argument("--write", action="store_true", help="真正写入规范化副本与 manifest.json（默认 dry-run）")
    parser.add_argument("--dry-run", action="store_true", help="仅预览，不写文件（默认行为）")
    parser.add_argument("--force", action="store_true", help="允许写入非空输出目录；已有 manifest.json 时重建 files/")
    parser.add_argument(
        "--max-bytes", dest="max_bytes", type=int, default=DEFAULT_MAX_BYTES,
        help=f"单文件字节上限（默认 {DEFAULT_MAX_BYTES}；超限文件 quarantined，不复制）",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON 清单")


def _print_normalize_result(result: dict[str, Any]) -> None:
    summary = result["summary"]
    mode = "[dry-run] 将" if result["dry_run"] else "已"
    print(
        f"{mode}规范化 {summary['total']} 个文件：accepted={summary['accepted']} "
        f"quarantined={summary['quarantined']} unsupported={summary['unsupported']} "
        f"skipped={summary['skipped']}"
    )
    if result.get("output_dir"):
        suffix = "（dry-run：未写任何文件）" if result["dry_run"] else ""
        print(f"  输出目录: {result['output_dir']}{suffix}")
    for item in result["files"]:
        print(
            f"  {item['status']:<11} {item['kind']:<9} {item['canonical_name']}  "
            f"bytes={item['bytes']}  sha256={item['sha256']}"
        )
        print(f"      reason[{item['reason_code']}]: {item['reason']}")
        meta = item.get("metadata") or {}
        if meta.get("available"):
            bits: list[str] = []
            if meta.get("title"):
                bits.append(f"title={meta['title']!r}")
            if meta.get("author"):
                bits.append(f"author={meta['author']!r}")
            if meta.get("date"):
                bits.append(f"date={meta['date']}")
            if meta.get("pages") is not None:
                bits.append(f"pages={meta['pages']}")
            if meta.get("word_count") is not None:
                bits.append(f"word_count={meta['word_count']}")
            if bits:
                print(f"      metadata: {', '.join(bits)}")
        elif meta.get("reason") not in (None, "not_applicable", "not_supported", "skipped_quarantined"):
            print(f"      metadata unavailable: {meta.get('reason')}")
    for item in result.get("skipped") or []:
        print(f"  skipped     {item['source_rel']}  reason[{item['reason_code']}]: {item['reason']}")
    if result["dry_run"]:
        print("  （dry-run：未写任何文件；加 --write 才写入规范化副本与 manifest.json）")


def _run_normalize(args: argparse.Namespace) -> int:
    if args.write and args.dry_run:
        print("normalize_documents error: --write and --dry-run cannot be used together", file=sys.stderr)
        return 2
    dry_run = not bool(args.write)
    try:
        result = normalize_documents(
            args.source_path,
            args.output_dir,
            dry_run=dry_run,
            max_bytes=args.max_bytes,
            force=args.force,
        )
    except (DocumentNormalizationError, OSError, ValueError) as exc:
        print(f"normalize_documents error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_normalize_result(result)
    return 0


def _run_validate_manifest(args: argparse.Namespace) -> int:
    try:
        errors = validate_manifest_file(args.manifest_path)
    except DocumentNormalizationError as exc:
        print(f"validate_manifest error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(
            {"ok": not errors, "errors": errors, "manifest": str(args.manifest_path)},
            ensure_ascii=False, indent=2,
        ))
    elif errors:
        print(f"INVALID: {len(errors)} error(s)", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
    else:
        print(f"OK: manifest valid ({args.manifest_path})")
    return 0 if not errors else 2


def normalize_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``scripts/normalize_documents.py`` (no subcommand)."""
    parser = argparse.ArgumentParser(
        prog="normalize_documents.py",
        description=(
            "只读盘点用户上传的算例/报告/论文，生成安全规范名副本与 manifest.json；"
            "默认 dry-run，不修改原件，不启动任何求解。"
        ),
    )
    _add_normalize_arguments(parser)
    args = parser.parse_args(list(argv) if argv is not None else None)
    return _run_normalize(args)


def main(argv: Sequence[str] | None = None) -> int:
    """Module CLI: ``python -m cfdautopipe.case_documents {normalize,validate} ...``."""
    parser = argparse.ArgumentParser(
        prog="python -m cfdautopipe.case_documents",
        description="上传文档/算例文件规范化与 manifest 校验（只读原件，不启动求解）。",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_normalize = sub.add_parser("normalize", help="盘点/规范化文件（默认 dry-run）")
    _add_normalize_arguments(p_normalize)
    p_normalize.set_defaults(func=_run_normalize)
    p_validate = sub.add_parser("validate", help="校验 manifest.json")
    p_validate.add_argument("manifest_path", help="manifest.json 路径")
    p_validate.add_argument("--json", dest="as_json", action="store_true", help="print JSON report")
    p_validate.set_defaults(func=_run_validate_manifest)
    args = parser.parse_args(list(argv) if argv is not None else None)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
