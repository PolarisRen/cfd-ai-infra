"""Offline tests for upload inspection / normalization (cfdautopipe.case_documents).

Only temporary directories are written; no solver, Office app, browser or
network is used.  Run: python tests/test_case_documents.py
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import case_documents as CD  # noqa: E402
from cfdautopipe import case_library as CL  # noqa: E402

MANIFEST_SCHEMA = ROOT / "cases" / "schemas" / "document_manifest.schema.json"
_MISSING = object()


def _write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_bytes(data.encode("utf-8"))
    else:
        path.write_bytes(data)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _expect_error(fn, contains: str = "") -> str:
    try:
        fn()
    except CD.DocumentNormalizationError as exc:
        msg = str(exc)
        assert contains in msg, f"expected {contains!r} in error: {msg}"
        return msg
    raise AssertionError("expected DocumentNormalizationError was not raised")


def _jsonschema_check(instance) -> None:
    try:
        import jsonschema
    except ImportError:
        return
    schema = json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(instance=instance, schema=schema)


def _pdf_bytes(title: str | None = None, author: str | None = None, pages: int = 1) -> bytes:
    """Build a valid PDF when pypdf/PyPDF2 exists, else a magic-only stub."""
    writer_cls = None
    for module_name in ("pypdf", "PyPDF2"):
        try:
            module = __import__(module_name)
            writer_cls = getattr(module, "PdfWriter", None)
            if writer_cls is not None:
                break
        except ImportError:
            continue
    if writer_cls is None:
        return b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    writer = writer_cls()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    metadata: dict[str, str] = {}
    if title:
        metadata["/Title"] = title
    if author:
        metadata["/Author"] = author
    if metadata:
        metadata["/CreationDate"] = "D:20260102103000Z"
    if metadata:
        writer.add_metadata(metadata)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _docx_bytes(title: str | None = None, author: str | None = None) -> bytes | None:
    try:
        import docx
    except ImportError:
        return None
    document = docx.Document()
    if title:
        document.core_properties.title = title
    if author:
        document.core_properties.author = author
    document.core_properties.created = datetime(2026, 2, 3, 4, 5, 6)
    document.add_heading("Heading", level=1)
    document.add_paragraph("Body paragraph.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _zip_bytes(entries: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _minimal_docx_zip(extra: dict[str, str | bytes] | None = None) -> bytes:
    entries: dict[str, str | bytes] = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/></Types>'
        ),
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        "word/document.xml": (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>hello</w:t></w:r></w:p></w:body></w:document>"
        ),
    }
    if extra:
        entries.update(extra)
    return _zip_bytes(entries)


def _xlsx_bytes() -> bytes:
    return _zip_bytes({
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        "xl/workbook.xml": "<workbook/>",
        "xl/worksheets/sheet1.xml": "<worksheet/>",
        "docProps/core.xml": (
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/">'
            "<dc:title>XLSX Sheet</dc:title><dc:creator>Erin</dc:creator>"
            "<dcterms:created>2026-01-02T00:00:00Z</dcterms:created></cp:coreProperties>"
        ),
    })


def _binary_stl() -> bytes:
    header = b"test binary stl".ljust(80, b"\x00")
    return header + (1).to_bytes(4, "little") + b"\x00" * 50


def test_filename_normalization_blocks_traversal_and_bad_names():
    assert CD.normalize_filename(r"..\..\My Report(最终版).PDF") == "my_report_最终版.pdf"
    assert CD.normalize_filename("../../etc/Passwd.PDF") == "passwd.pdf"
    assert CD.normalize_filename("A..B.Cas.H5") == "a.b.cas.h5"
    assert CD.normalize_filename("CON.txt") == "_con.txt"
    assert CD.normalize_filename("") == "file"
    cleaned = CD.normalize_filename('bad<>:"|?*\x00name.md')
    assert cleaned.endswith(".md")
    for bad in ("/", "\\", "..", "\x00", ":"):
        assert bad not in cleaned
    long_name = CD.normalize_filename("A" * 250 + ".md")
    assert len(long_name.encode("utf-8")) <= CD.MAX_CANONICAL_NAME_BYTES
    assert long_name.endswith(".md")

    with tempfile.TemporaryDirectory(prefix="cfd_docs_traversal_") as td:
        base = Path(td)
        outside = base / "outside.txt"
        _write(outside, "secret")
        rec = CD.inspect_file(outside, source_rel="../escape/outside.txt")
        assert rec["status"] == "quarantined"
        assert rec["reason_code"] == "unsafe_path"
        assert rec["canonical_name"] == "outside.txt"
        assert rec["normalized_path"] is None
        assert rec["bytes"] == 6 and rec["sha256"] == _sha(b"secret")
        assert rec["magic"]["checked"] is False
        assert not (base / "escape").exists()


def test_valid_assets_kinds_magic_metadata_and_layout():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_valid_") as td:
        base = Path(td)
        src = base / "src"
        docx_data = _docx_bytes("Docx Report", "Carol")
        files: dict[str, bytes | str] = {
            "cases/demo.cas": b"\x01\x02case payload",
            "cases/solution.cas.h5": b"\x89HDF\r\n\x1a\n" + b"0" * 64,
            "meshes/grid.msh": b"mesh payload",
            "meshes/grid.msh.h5": b"\x89HDF\r\n\x1a\n" + b"1" * 64,
            "geometry/part.step": "ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;\n",
            "geometry/part.stl": _binary_stl(),
            "geometry/ascii.stl": (
                "solid tri\n facet normal 0 0 1\n outer loop\n"
                " vertex 0 0 0\n endloop\n endfacet\nendsolid tri\n"
            ),
            "geometry/part.x_t": b"PARASOLID TRANSMIT FILE\n",
            "geometry/part.x_b": b"\x00\x01binary parasolid payload",
            "geometry/model.scdoc": b"SCDOC proprietary payload",
            "paper/paper_demo.pdf": _pdf_bytes("Demo Paper", "Alice", pages=2),
            "reports/report.docx": docx_data if docx_data is not None else _minimal_docx_zip(),
            "reports/notes.md": (
                "# Demo Report\n\nSome words and 中文。\n\n"
                "```python\nprint('skip')\n```\n"
            ),
            "notes/plain.txt": "Plain Title\nSome plain text.\n",
            "data/table.csv": "x,y\n1,2\n",
            "data/config.yaml": "name: demo\n",
            "data/numbers.json": '{"a": [1, 2]}',
            "data/sheet.xlsx": _xlsx_bytes(),
            "figures/plot.png": b"\x89PNG\r\n\x1a\n" + b"0" * 32,
            "figures/photo.jpg": b"\xff\xd8\xff\xe0" + b"0" * 32,
            "figures/diagram.svg": (
                '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
                '<rect width="10" height="10"/></svg>'
            ),
            "reference/ref_notes.md": "# Reference Notes\n\nbody\n",
            "references/style.bib": "@article{a, title={T}}\n",
            "legacy/old.doc": bytes.fromhex("d0cf11e0a1b11ae1") + b"0" * 32,
            "legacy/old.xls": bytes.fromhex("d0cf11e0a1b11ae1") + b"1" * 32,
        }
        for rel, data in files.items():
            _write(src / rel, data)

        out = base / "normalized"
        result = CD.normalize_documents(src, out, dry_run=True, max_bytes=10_000_000)
        assert result["dry_run"] is True and result["written"] is False
        assert result["manifest_path"] is None and result["output_dir"] == str(out.resolve())
        assert not out.exists()
        assert CD.validate_manifest_data(result) == []
        _jsonschema_check(result)

        by_rel = {item["source_rel"]: item for item in result["files"]}
        assert set(by_rel) == set(files)
        expected_kinds = {
            "cases/demo.cas": "case", "cases/solution.cas.h5": "case",
            "meshes/grid.msh": "mesh", "meshes/grid.msh.h5": "mesh",
            "geometry/part.step": "geometry", "geometry/part.stl": "geometry",
            "geometry/ascii.stl": "geometry", "geometry/part.x_t": "geometry",
            "geometry/part.x_b": "geometry", "geometry/model.scdoc": "geometry",
            "paper/paper_demo.pdf": "paper", "reports/report.docx": "report",
            "reports/notes.md": "report", "notes/plain.txt": "report",
            "data/table.csv": "data", "data/config.yaml": "data",
            "data/numbers.json": "data", "data/sheet.xlsx": "data",
            "figures/plot.png": "figure", "figures/photo.jpg": "figure",
            "figures/diagram.svg": "figure", "reference/ref_notes.md": "reference",
            "references/style.bib": "reference", "legacy/old.doc": "report",
            "legacy/old.xls": "data",
        }
        for rel, kind in expected_kinds.items():
            rec = by_rel[rel]
            data = files[rel].encode("utf-8") if isinstance(files[rel], str) else files[rel]
            assert rec["status"] == "accepted", (rel, rec)
            assert rec["kind"] == kind, (rel, rec["kind"])
            assert rec["bytes"] == len(data) and rec["sha256"] == _sha(data), rel
            assert rec["normalized_path"] == f"files/{kind}/{rec['canonical_name']}", rel
            assert rec["magic"]["ok"] is True and rec["magic"]["checked"] is True, rel
            assert rec["metadata"]["available"] in (True, False), rel
        assert by_rel["cases/demo.cas"]["magic"]["strength"] == "weak"
        assert by_rel["cases/demo.cas"]["mime"] == "application/x-fluent-case"
        assert by_rel["cases/solution.cas.h5"]["magic"]["matched"] == "hdf5_signature"
        assert by_rel["geometry/part.step"]["magic"]["matched"] == "step_header"
        assert by_rel["geometry/part.stl"]["magic"]["matched"] == "stl_binary"
        assert by_rel["geometry/ascii.stl"]["magic"]["matched"] == "stl_ascii"
        assert by_rel["figures/plot.png"]["magic"]["matched"] == "png_header"
        assert by_rel["figures/photo.jpg"]["magic"]["matched"] == "jpeg_header"
        assert by_rel["figures/diagram.svg"]["magic"]["matched"] == "svg_xml"
        assert by_rel["reports/report.docx"]["magic"]["matched"] == "ooxml_zip_container"
        assert by_rel["reports/report.docx"]["magic"]["strength"] == "structural"
        assert by_rel["legacy/old.doc"]["magic"]["matched"] == "ole_header"
        assert by_rel["reports/notes.md"]["metadata"]["extractor"] == "markdown"
        assert by_rel["reports/notes.md"]["metadata"]["title"] == "Demo Report"
        assert by_rel["reports/notes.md"]["metadata"]["h1"] == "Demo Report"
        assert by_rel["reports/notes.md"]["metadata"]["word_count"] > 0

        # Optional dependency metadata when available.
        pdf_rec = by_rel["paper/paper_demo.pdf"]
        if CD._import_pdf_reader()[1] is not None:
            assert pdf_rec["metadata"]["available"] is True, pdf_rec["metadata"]
            assert pdf_rec["metadata"]["title"] == "Demo Paper"
            assert pdf_rec["metadata"]["author"] == "Alice"
            assert pdf_rec["metadata"]["pages"] == 2
            assert str(pdf_rec["metadata"]["date"]).startswith("2026-01-02")
        else:
            assert pdf_rec["metadata"]["available"] is False
            assert "pypdf" in pdf_rec["metadata"]["reason"]
        docx_rec = by_rel["reports/report.docx"]
        try:
            import docx  # noqa: F401
            has_docx = True
        except ImportError:
            has_docx = False
        if has_docx and docx_data is not None:
            assert docx_rec["metadata"]["available"] is True, docx_rec["metadata"]
            assert docx_rec["metadata"]["title"] == "Docx Report"
            assert docx_rec["metadata"]["author"] == "Carol"
            assert str(docx_rec["metadata"]["date"]).startswith("2026-02-03")
            assert docx_rec["metadata"]["external_links"] == 0
        elif not has_docx:
            assert docx_rec["metadata"]["available"] is False
            assert "python_docx_not_installed" in docx_rec["metadata"]["reason"]
        xlsx_rec = by_rel["data/sheet.xlsx"]
        assert xlsx_rec["metadata"]["available"] is True
        assert xlsx_rec["metadata"]["title"] == "XLSX Sheet"
        assert xlsx_rec["metadata"]["author"] == "Erin"
        assert xlsx_rec["metadata"]["sheets"] == 1
        assert by_rel["legacy/old.doc"]["metadata"]["available"] is False
        assert by_rel["legacy/old.xls"]["metadata"]["available"] is False

        # Real write: copies exist byte-identical and manifest is valid JSON.
        written = CD.normalize_documents(src, out, dry_run=False, max_bytes=10_000_000)
        assert written["written"] is True and written["dry_run"] is False
        assert written["manifest_path"] == str(out.resolve() / "manifest.json")
        manifest_on_disk = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert CD.validate_manifest_data(manifest_on_disk) == []
        _jsonschema_check(manifest_on_disk)
        assert manifest_on_disk["files"] == written["files"]
        assert manifest_on_disk["summary"] == written["summary"]
        for item in manifest_on_disk["files"]:
            assert item["status"] == "accepted"
            copy_path = out / item["normalized_path"]
            assert copy_path.is_file(), copy_path
            assert copy_path.read_bytes() == (files[item["source_rel"]].encode("utf-8") if isinstance(files[item["source_rel"]], str) else files[item["source_rel"]])
            assert CD.sha256_file(copy_path) == item["sha256"]


def test_spoofed_extensions_macros_and_active_content_are_quarantined():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_spoof_") as td:
        base = Path(td)
        src = base / "src"
        bad_files: dict[str, bytes | str] = {
            "fake.pdf": b"this is definitely not a PDF",
            "fake.png": _pdf_bytes("Not a PNG", "X") if CD._import_pdf_reader()[1] is not None else b"%PDF-1.4\n%%EOF\n",
            "fake.jpg": b"\x89PNG\r\n\x1a\n" + b"0" * 16,
            "fake.docx": _minimal_docx_zip({"word/vbaProject.bin": b"macro"}),
            "plain.docx": _zip_bytes({"readme.txt": "not a docx"}),
            "doctype.docx": _minimal_docx_zip({
                "word/document.xml": '<!DOCTYPE foo [<!ENTITY x "y">]><w:document xmlns:w="http://x"/>',
            }),
            "macro_type.xlsx": _zip_bytes({
                "[Content_Types].xml": '<Types><Override ContentType="application/vnd.ms-excel.sheet.macroEnabled.main+xml"/></Types>',
                "xl/workbook.xml": "<workbook/>",
            }),
            "evil.svg": '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "external.svg": '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://example.com/a.png"/></svg>',
            "notxml.svg": "hello",
            "notjson.json": "{bad",
            "notyaml.yaml": "a: [unclosed\n",
            "binary.txt": b"\x00\x01\xff\xfe",
            "gbk.txt": "中文".encode("gbk"),
            "bad.step": "hello world",
            "bad.stl": b"random bytes that are not an STL",
            "fake.cas.h5": b"not an HDF5 file at all",
            "fake.cas": b"MZ\x90\x00" + b"0" * 32,
            "html.msh": b"<!DOCTYPE html><html><body>404</body></html>",
            "empty.md": b"",
        }
        for rel, data in bad_files.items():
            _write(src / rel, data)
        result = CD.normalize_documents(src, base / "out", dry_run=True)
        by_rel = {item["source_rel"]: item for item in result["files"]}
        for rel, data in bad_files.items():
            rec = by_rel[rel]
            raw = data.encode("utf-8") if isinstance(data, str) else data
            assert rec["status"] == "quarantined", (rel, rec)
            assert rec["normalized_path"] is None, rel
            assert rec["bytes"] == len(raw) and rec["sha256"] == _sha(raw), rel
            assert rec["reason_code"] and rec["reason"], rel
            assert rec["metadata"]["available"] is False, rel
        assert by_rel["fake.pdf"]["reason_code"] == "magic_mismatch"
        assert by_rel["fake.png"]["reason_code"] == "magic_mismatch"
        assert by_rel["fake.jpg"]["reason_code"] == "magic_mismatch"
        assert by_rel["fake.docx"]["reason_code"] == "macro_enabled_office_file"
        assert by_rel["plain.docx"]["reason_code"] == "archive_structure_invalid"
        assert by_rel["doctype.docx"]["reason_code"] == "xml_doctype_not_allowed"
        assert by_rel["macro_type.xlsx"]["reason_code"] == "macro_enabled_office_file"
        assert by_rel["evil.svg"]["reason_code"] == "svg_active_content"
        assert by_rel["external.svg"]["reason_code"] == "svg_active_content"
        assert by_rel["notxml.svg"]["reason_code"] == "svg_xml_invalid"
        assert by_rel["notjson.json"]["reason_code"] == "json_invalid"
        assert by_rel["notyaml.yaml"]["reason_code"] == "yaml_invalid"
        assert by_rel["binary.txt"]["reason_code"] == "text_not_utf8"
        assert by_rel["gbk.txt"]["reason_code"] == "text_not_utf8"
        assert by_rel["bad.step"]["reason_code"] == "step_structure_invalid"
        assert by_rel["bad.stl"]["reason_code"] == "stl_structure_invalid"
        assert by_rel["fake.cas.h5"]["reason_code"] == "magic_mismatch"
        assert by_rel["fake.cas"]["reason_code"] == "magic_mismatch"
        assert by_rel["html.msh"]["reason_code"] == "magic_mismatch"
        assert by_rel["empty.md"]["reason_code"] == "empty_file"
        assert result["summary"]["accepted"] == 0
        assert not (base / "out").exists()


def test_unsupported_and_pending_types_are_not_copied():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_unsupported_") as td:
        base = Path(td)
        src = base / "src"
        files: dict[str, bytes | str] = {
            "tool.exe": b"MZ\x90\x00",
            "run.ps1": "Write-Host hi",
            "macro.docm": b"PK\x03\x04whatever",
            "macro.xlsm": b"PK\x03\x04whatever",
            "archive.zip": b"PK\x03\x04",
            "simulation.sim": b"CD-adapco_STAR-CCM+ ...",
            "~$draft.docx": b"lock file",
            "untitled.asv": b"autosave",
            ".env": "SECRET=1",
            "secret.pem": "-----BEGIN PRIVATE KEY-----",
            "noext": "no extension",
            "archive.rar": b"Rar!",
        }
        for rel, data in files.items():
            _write(src / rel, data)
        out = base / "normalized"
        result = CD.normalize_documents(src, out, dry_run=False)
        by_rel = {item["source_rel"]: item for item in result["files"]}
        assert set(by_rel) == set(files)
        for rel in files:
            rec = by_rel[rel]
            assert rec["status"] == "unsupported", (rel, rec)
            assert rec["kind"] == "other"
            assert rec["normalized_path"] is None
            assert rec["magic"]["checked"] is False
            assert rec["metadata"]["available"] is False
            assert rec["bytes"] >= 0 and len(rec["sha256"]) == 64
        assert by_rel["tool.exe"]["reason_code"] == "executable_or_script_extension"
        assert by_rel["run.ps1"]["reason_code"] == "executable_or_script_extension"
        assert by_rel["macro.docm"]["reason_code"] == "macro_enabled_office_file"
        assert by_rel["macro.xlsm"]["reason_code"] == "macro_enabled_office_file"
        assert by_rel["archive.zip"]["reason_code"] == "archive_not_unpacked"
        assert by_rel["simulation.sim"]["reason_code"] == "pending_confirmation"
        assert "待确认" in by_rel["simulation.sim"]["reason"]
        assert by_rel["~$draft.docx"]["reason_code"] == "office_temp_or_system_file"
        assert by_rel["untitled.asv"]["reason_code"] == "office_temp_or_system_file"
        assert by_rel[".env"]["reason_code"] == "secret_or_key_file"
        assert by_rel["secret.pem"]["reason_code"] == "secret_or_key_file"
        assert by_rel["noext"]["reason_code"] == "unsupported_extension"
        assert by_rel["archive.rar"]["reason_code"] == "archive_not_unpacked"
        assert result["summary"]["unsupported"] == len(files)
        assert result["summary"]["accepted"] == 0
        assert (out / "manifest.json").is_file()
        files_dir = out / "files"
        assert files_dir.is_dir() and not any(p.is_file() for p in files_dir.rglob("*"))
        assert CD.validate_manifest_data(result) == []


def test_duplicates_large_file_immutability_and_output_guards():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_dupes_") as td:
        base = Path(td)
        src = base / "src"
        h5a = b"\x89HDF\r\n\x1a\n" + b"a" * 16
        h5b = b"\x89HDF\r\n\x1a\n" + b"b" * 16
        pdf1 = _pdf_bytes("One", "A")
        pdf2 = _pdf_bytes("Two", "B")
        files: dict[str, bytes | str] = {
            "a/report.md": "# A\n\nalpha\n",
            "a/x.cas.h5": h5a,
            "b/X.CAS.H5": h5b,
            "b/report.md": "# B\n\nbeta\n",
            "big.txt": b"x" * 2048,
            "c/REPORT.MD": "# C\n\ngamma\n",
            "d/paper.pdf": pdf1,
            "e/paper.pdf": pdf2,
            "sub/report.md": "# D\n\ndelta\n",
        }
        for rel, data in files.items():
            _write(src / rel, data)
        snapshot = {
            rel: ((src / rel).read_bytes(), (src / rel).stat().st_mtime_ns)
            for rel in files
        }
        out = base / "normalized"
        result = CD.normalize_documents(src, out, dry_run=False, max_bytes=1024)
        by_rel = {item["source_rel"]: item for item in result["files"]}
        assert by_rel["a/report.md"]["canonical_name"] == "report.md"
        assert by_rel["b/report.md"]["canonical_name"] == "report__2.md"
        assert by_rel["c/REPORT.MD"]["canonical_name"] == "report__3.md"
        assert by_rel["sub/report.md"]["canonical_name"] == "report__4.md"
        assert by_rel["a/x.cas.h5"]["canonical_name"] == "x.cas.h5"
        assert by_rel["b/X.CAS.H5"]["canonical_name"] == "x__2.cas.h5"
        assert by_rel["d/paper.pdf"]["canonical_name"] == "paper.pdf"
        assert by_rel["e/paper.pdf"]["canonical_name"] == "paper__2.pdf"
        assert by_rel["big.txt"]["status"] == "quarantined"
        assert by_rel["big.txt"]["reason_code"] == "too_large"
        assert by_rel["big.txt"]["bytes"] == 2048
        assert by_rel["big.txt"]["normalized_path"] is None
        assert not (out / "files" / "report" / "big.txt").exists()
        for rel in ("a/report.md", "b/report.md", "c/REPORT.MD", "sub/report.md", "a/x.cas.h5", "b/X.CAS.H5", "d/paper.pdf", "e/paper.pdf"):
            rec = by_rel[rel]
            assert rec["status"] == "accepted", (rel, rec)
            assert (out / rec["normalized_path"]).is_file(), rel
        assert len({item["canonical_name"] for item in result["files"]}) == len(result["files"])
        # Originals untouched (content + mtime).
        for rel, (content, mtime_ns) in snapshot.items():
            assert (src / rel).read_bytes() == content, rel
            assert (src / rel).stat().st_mtime_ns == mtime_ns, rel
        assert CD.validate_manifest_data(result) == []
        _jsonschema_check(json.loads((out / "manifest.json").read_text(encoding="utf-8")))

        # Existing non-empty output refuses overwrite unless force=True.
        _expect_error(
            lambda: CD.normalize_documents(src, out, dry_run=False, max_bytes=1024),
            "already exists and is not empty",
        )
        again = CD.normalize_documents(src, out, dry_run=False, max_bytes=1024, force=True)
        assert again["written"] is True
        # Output inside source is rejected; missing source and bad limits too.
        _expect_error(
            lambda: CD.normalize_documents(src, src / "normalized", dry_run=True),
            "inside the source directory",
        )
        _expect_error(
            lambda: CD.normalize_documents(base / "missing", out, dry_run=True),
            "source not found",
        )
        _expect_error(
            lambda: CD.normalize_documents(src, out, dry_run=True, max_bytes=0),
            "max_bytes",
        )
        _expect_error(
            lambda: CD.normalize_documents(src, out, dry_run=True, kind_overrides={"big.txt": "bogus"}),
            "unknown kind override",
        )

        # Exclude patterns are listed as skipped, not as files.
        excluded = CD.normalize_documents(src, base / "out2", dry_run=True, exclude=("*.md",))
        assert all(not item["source_rel"].endswith(".md") for item in excluded["files"])
        assert sum(1 for item in excluded["skipped"] if item["reason_code"] == "excluded") == 4
        assert excluded["summary"]["skipped"] == 4
        assert excluded["summary"]["total"] == len(excluded["files"])

        # Explicit kind override changes destination kind.
        overridden = CD.normalize_documents(
            src, base / "out3", dry_run=True, kind_overrides={"a/report.md": "paper"},
        )
        rec = next(item for item in overridden["files"] if item["source_rel"] == "a/report.md")
        assert rec["kind"] == "paper"
        assert rec["normalized_path"] == "files/paper/report.md"
        assert CD.validate_manifest_data(overridden) == []

        # Symlinks are never followed (skip gracefully if the OS refuses to create one).
        outside = base / "outside.txt"
        _write(outside, "outside payload")
        link = src / "linked.txt"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            link = None
        if link is not None:
            linked = CD.normalize_documents(src, base / "out4", dry_run=True)
            assert all(item["source_rel"] != "linked.txt" for item in linked["files"])
            skipped = {item["source_rel"]: item for item in linked["skipped"]}
            assert skipped["linked.txt"]["reason_code"] == "symlink_not_followed"
            assert CD.validate_manifest_data(linked) == []


def test_markdown_metadata_front_matter_and_code_fences():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_md_") as td:
        base = Path(td)
        front = base / "front.md"
        _write(front, (
            "---\n"
            'title: "Front Title"\n'
            'authors: ["Alice", "Bob"]\n'
            "date: 2026-01-02\n"
            "---\n\n"
            "# H1 Title\n\n"
            "Some body words.\n"
        ))
        rec = CD.inspect_file(front)
        assert rec["status"] == "accepted", rec
        meta = rec["metadata"]
        assert meta["available"] is True and meta["extractor"] == "markdown"
        assert meta["title"] == "Front Title" and meta["h1"] == "H1 Title"
        assert meta["authors"] == ["Alice", "Bob"]
        assert meta["date"] == "2026-01-02"
        assert meta["word_count"] > 0 and meta["char_count"] > 0

        fenced = base / "fenced.md"
        _write(fenced, (
            "```python\n# not a heading\nprint('ignored')\n```\n\n"
            "# Real Heading\n\n"
            "hello world\n"
        ))
        rec2 = CD.inspect_file(fenced)
        meta2 = rec2["metadata"]
        assert meta2["title"] == "Real Heading" and meta2["h1"] == "Real Heading"
        # Count only prose tokens outside fenced code: Real, Heading, hello, world.
        assert meta2["word_count"] == 4, meta2

        setext = base / "setext.md"
        _write(setext, "Setext Title\n============\n\nbody text\n")
        rec3 = CD.inspect_file(setext)
        assert rec3["metadata"]["title"] == "Setext Title"
        assert rec3["metadata"]["h1"] == "Setext Title"


def test_optional_metadata_dependencies_degrade_gracefully():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_optional_") as td:
        base = Path(td)
        docx_path = base / "doc.docx"
        docx_data = _docx_bytes("Doc Title", "Author")
        _write(docx_path, docx_data if docx_data is not None else _minimal_docx_zip())
        pdf_path = base / "paper.pdf"
        _write(pdf_path, _pdf_bytes("Paper Title", "Author"))

        saved_docx = sys.modules.get("docx", _MISSING)
        sys.modules["docx"] = None  # type: ignore[assignment]
        try:
            rec = CD.inspect_file(docx_path)
            assert rec["status"] == "accepted", rec
            assert rec["metadata"]["available"] is False
            assert "python_docx_not_installed" in rec["metadata"]["reason"]
            assert rec["metadata"]["extractor"] == "python-docx"
        finally:
            if saved_docx is _MISSING:
                sys.modules.pop("docx", None)
            else:
                sys.modules["docx"] = saved_docx  # type: ignore[assignment]

        saved_pypdf = sys.modules.get("pypdf", _MISSING)
        saved_PyPDF2 = sys.modules.get("PyPDF2", _MISSING)
        sys.modules["pypdf"] = None  # type: ignore[assignment]
        sys.modules["PyPDF2"] = None  # type: ignore[assignment]
        try:
            rec = CD.inspect_file(pdf_path)
            assert rec["status"] == "accepted", rec
            assert rec["magic"]["matched"] == "pdf_header"
            assert rec["metadata"]["available"] is False
            assert "pypdf_or_PyPDF2_not_installed" in rec["metadata"]["reason"]
        finally:
            for name, saved in (("pypdf", saved_pypdf), ("PyPDF2", saved_PyPDF2)):
                if saved is _MISSING:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = saved  # type: ignore[assignment]


def test_manifest_validation_rejects_bad_fields_and_traversal():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_validate_") as td:
        base = Path(td)
        src = base / "src"
        _write(src / "notes.md", "# Notes\n\nhello\n")
        _write(src / "bad.exe", b"MZ")
        good = CD.normalize_documents(src, base / "out", dry_run=True)
        assert CD.validate_manifest_data(good) == []
        _jsonschema_check(good)

        bad = copy.deepcopy(good)
        bad["files"][0]["canonical_name"] = "../escape.md"
        errs = CD.validate_manifest_data(bad)
        assert any("canonical_name" in e for e in errs), errs

        bad = copy.deepcopy(good)
        bad["files"][0]["normalized_path"] = "files/../escape.md"
        errs = CD.validate_manifest_data(bad)
        assert any("normalized_path" in e for e in errs), errs

        bad = copy.deepcopy(good)
        bad["files"][0]["sha256"] = "not-a-sha"
        assert any("sha256" in e for e in CD.validate_manifest_data(bad))

        bad = copy.deepcopy(good)
        bad["summary"]["total"] = 99
        assert any("summary.total" in e for e in CD.validate_manifest_data(bad))

        bad = copy.deepcopy(good)
        bad["files"][0]["status"] = "accepted"
        bad["files"][0]["normalized_path"] = None
        assert any("normalized_path" in e for e in CD.validate_manifest_data(bad))

        bad = copy.deepcopy(good)
        bad["files"].append(copy.deepcopy(bad["files"][0]))
        errs = CD.validate_manifest_data(bad)
        assert any("duplicate" in e for e in errs), errs

        bad = copy.deepcopy(good)
        bad["files"][0]["status"] = "maybe"
        assert any("status" in e for e in CD.validate_manifest_data(bad))

        assert CD.validate_manifest_data("not a mapping")
        bad_json = base / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        _expect_error(lambda: CD.validate_manifest_file(bad_json), "cannot read manifest")


def test_cli_dry_run_write_validate_and_import_hook():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_cli_") as td:
        base = Path(td)
        src = base / "upload"
        _write(src / "report.md", "# Report\n\nhello world\n")
        _write(src / "tool.exe", b"MZ\x90\x00")
        _write(src / "fake.pdf", b"not a pdf")
        out = base / "normalized"

        # Default CLI is dry-run: nothing is written.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = CD.normalize_main([str(src), "--out", str(out), "--json"])
        assert rc == 0
        dry = json.loads(buf.getvalue())
        assert dry["dry_run"] is True and dry["written"] is False
        assert dry["manifest_path"] is None
        assert not out.exists()
        assert dry["summary"]["accepted"] == 1
        assert dry["summary"]["quarantined"] == 1
        assert dry["summary"]["unsupported"] == 1

        # Human summary includes kind/status/canonical_name/bytes/sha256/reason.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = CD.normalize_main([str(src), "--out", str(out)])
        text = buf.getvalue()
        assert rc == 0 and "[dry-run]" in text and "report.md" in text
        assert "bytes=" in text and "sha256=" in text and "reason[" in text
        assert "accepted" in text and "unsupported" in text
        assert not out.exists()

        # --write and --dry-run together are rejected.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = CD.normalize_main([str(src), "--out", str(out), "--write", "--dry-run"])
        assert rc == 2 and "cannot be used together" in err.getvalue()

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = CD.normalize_main([str(src), "--out", str(out), "--write", "--json"])
        assert rc == 0
        written = json.loads(buf.getvalue())
        assert written["written"] is True and written["dry_run"] is False
        manifest_path = out / "manifest.json"
        assert manifest_path.is_file()
        assert written["manifest_path"] == str(manifest_path.resolve())
        assert (out / "files" / "report" / "report.md").read_bytes() == (src / "report.md").read_bytes()
        assert CD.validate_manifest_data(json.loads(manifest_path.read_text(encoding="utf-8"))) == []

        # validate subcommand: valid -> 0, invalid -> 2.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = CD.main(["validate", str(manifest_path), "--json"])
        assert rc == 0 and json.loads(buf.getvalue())["ok"] is True
        corrupted = base / "corrupted.json"
        corrupted.write_text("{}", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = CD.main(["validate", str(corrupted)])
        assert rc == 2 and "INVALID" in err.getvalue()

        # Module normalize subcommand works too.
        out2 = base / "normalized2"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = CD.main(["normalize", str(src), "--out", str(out2), "--write", "--json"])
        assert rc == 0 and json.loads(buf.getvalue())["written"] is True
        assert (out2 / "manifest.json").is_file()

        # Missing source -> exit 2 with a readable error.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = CD.normalize_main([str(base / "missing"), "--out", str(base / "x")])
        assert rc == 2 and "source not found" in err.getvalue()

        # Import hook: dry-run previews only; write creates normalized/ and keeps input/.
        root = base / "ws"
        hook_src = base / "hook_src"
        _write(hook_src / "report.md", "# Hook Report\n\ncontent\n")
        _write(hook_src / "tool.exe", b"MZ")
        preview = CL.import_case(
            hook_src, "hook_case", root=root, dry_run=True,
            normalize_documents=True, today="2026-12-22",
        )
        assert preview["dry_run"] is True and preview["written"] is False
        assert preview["normalization"]["manifest"]["written"] is False
        assert preview["normalization"]["manifest_path"] is None
        assert not (root / "projects").exists() and not (root / "cases").exists()

        imported = CL.import_case(
            hook_src, "hook_case", root=root, dry_run=False,
            normalize_documents=True, today="2026-12-22",
        )
        assert imported["written"] is True
        assert imported["normalization"]["manifest_path"] == "projects/hook_case/normalized/manifest.json"
        manifest = root / "projects" / "hook_case" / "normalized" / "manifest.json"
        assert manifest.is_file()
        manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
        assert manifest_data["written"] is True
        assert manifest_data["summary"]["accepted"] == 1
        assert manifest_data["summary"]["unsupported"] == 1
        assert (root / "projects" / "hook_case" / "normalized" / "files" / "report" / "report.md").is_file()
        assert (root / "projects" / "hook_case" / "input" / "report.md").read_bytes() == (hook_src / "report.md").read_bytes()
        project = yaml.safe_load((root / "projects" / "hook_case" / "project.yaml").read_text(encoding="utf-8"))
        assert CL.validate_project_data(project) == []
        assert project["status"] == "draft"
        assert [item["path"] for item in project["input_files"]] == ["input/report.md", "input/tool.exe"]
        assert CL.validate_library(root)["ok"], CL.validate_library(root)
        assert CD.validate_manifest_data(manifest_data) == []
        _jsonschema_check(manifest_data)

        # CLI import with --normalize-documents previews normalization in JSON.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = CL.import_main([
                str(hook_src), "--case-id", "hook_cli", "--root", str(root),
                "--normalize-documents", "--dry-run", "--json",
            ])
        assert rc == 0
        cli_data = json.loads(buf.getvalue())
        assert cli_data["dry_run"] is True
        assert cli_data["normalization"]["manifest"]["summary"]["accepted"] == 1
        assert not (root / "projects" / "hook_cli").exists()


def test_templates_and_upload_spec_exist_and_parse():
    spec = ROOT / "docs" / "文档上传规范.md"
    assert spec.is_file()
    spec_text = spec.read_text(encoding="utf-8")
    for phrase in (
        "标题", "作者", "单位", "摘要", "关键词", "版本", "日期", "许可", "引用",
        "附件", ".sim", "100 MiB", "quarantined", "unsupported", "manifest.json",
        "涉密", "版权", "密钥",
    ):
        assert phrase in spec_text, phrase
    assert MANIFEST_SCHEMA.is_file()

    tdir = ROOT / "templates" / "documents"
    for name in (
        "README.md", "metadata.template.yaml", "case_card.template.yaml",
        "report.template.md", "paper.template.md",
    ):
        assert (tdir / name).is_file(), name
    metadata = yaml.safe_load((tdir / "metadata.template.yaml").read_text(encoding="utf-8"))
    for key in (
        "title", "authors", "affiliations", "abstract", "keywords", "version",
        "date", "license", "citation", "doi", "attachments", "figures", "tables",
    ):
        assert key in metadata, key
    card = yaml.safe_load((tdir / "case_card.template.yaml").read_text(encoding="utf-8"))
    for key in (
        "id", "title", "status", "category", "tags", "authors", "source",
        "license", "physics", "geometry", "mesh", "solver", "goal", "intake",
        "inputs", "validation", "limitations",
    ):
        assert key in card, key
    for name in ("report.template.md", "paper.template.md"):
        text = (tdir / name).read_text(encoding="utf-8")
        assert text.startswith("---\n"), name
        for key in (
            "title:", "authors:", "affiliations:", "abstract:", "keywords:",
            "version:", "date:", "license:", "citation:",
        ):
            assert key in text, (name, key)


def test_in_place_import_hook_excludes_template_readme():
    with tempfile.TemporaryDirectory(prefix="cfd_docs_inplace_") as td:
        root = Path(td)
        pdir = root / "projects" / "placeholder"
        _write(pdir / "input" / "README.md", "template readme")
        _write(pdir / "work" / "README.md", "work readme")
        _write(pdir / "input" / "raw.bin", b"raw")
        _write(pdir / "input" / "notes.md", "# Notes\n\nhello\n")
        project = CL.new_project_document(
            "placeholder", title="Placeholder", today="2026-12-22",
        )
        (pdir / "project.yaml").write_text(CL._dump_yaml(project), encoding="utf-8")
        result = CL.import_case(
            pdir / "input", "placeholder", root=root,
            normalize_documents=True, today="2026-12-22",
        )
        assert result["mode"] == "in_place" and result["written"] is True
        manifest = result["normalization"]["manifest"]
        assert [item["source_rel"] for item in manifest["files"]] == ["notes.md", "raw.bin"]
        assert manifest["skipped"] == [{
            "source_rel": "README.md",
            "reason_code": "excluded",
            "reason": "matched exclude pattern",
        }]
        assert (pdir / "normalized" / "manifest.json").is_file()
        assert (pdir / "normalized" / "files" / "report" / "notes.md").is_file()
        assert (pdir / "input" / "README.md").read_bytes() == b"template readme"
        assert (pdir / "input" / "notes.md").read_bytes() == b"# Notes\n\nhello\n"
        updated = yaml.safe_load((pdir / "project.yaml").read_text(encoding="utf-8"))
        assert CL.validate_project_data(updated) == []
        assert [item["path"] for item in updated["input_files"]] == ["input/notes.md", "input/raw.bin"]
        assert CL.validate_library(root)["ok"], CL.validate_library(root)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all case document tests passed ({len(fns)})")
