# -*- coding: utf-8 -*-
"""Offline tests for verified-EV report citation assembly.

Uses only synthetic evidence cards (plus the public Celik evidence seed when
present).  No private knowledge-base cards or local paths are referenced.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import cli  # noqa: E402
from cfdautopipe import report as legacy_report  # noqa: E402
from cfdautopipe import report_context as RC  # noqa: E402
from cfdautopipe import report_evidence as RE  # noqa: E402
from cfdautopipe import report_exporters as REXP  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _item(eid: str, **overrides):
    item = {
        "id": eid,
        "status": "verified",
        "support": "direct",
        "topics": ["gci", "grid-refinement", "observed-order"],
        "claim": "grid convergence guidance",
        "quote": (
            "Grid convergence index (GCI) quote with local paths "
            "C:/fixture/example/scratch/paper.pdf, output/local.pdf and "
            "/tmp/example/private/paper.pdf"
        ),
        "locator": {
            "pdf_page": 5,
            "printed_page": "078001-5",
            "section": "Step 2",
            "path": "C:/fixture/example/private/paper.pdf",
            "url": "https://example.invalid/private",
        },
        "scope": "Discretization-error estimation scope.",
        "caveats": "Not a validation of the local case.",
    }
    item.update(overrides)
    return item


def _write_kb(root: Path) -> Path:
    kb_dir = root / "knowledge"
    ev_dir = kb_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    (root / "paper.txt").write_text("verified public fixture", encoding="utf-8")
    (root / "tampered.txt").write_text("tampered public fixture", encoding="utf-8")
    good_sha = hashlib.sha256((root / "paper.txt").read_bytes()).hexdigest()
    catalog = {
        "schema": "cfdautopipe.knowledge.catalog.v1",
        "sources": [
            {
                "id": "CELIK-2008-GCI", "status": "verified",
                "citation_short": "Celik et al. (2008)",
                "title": "Procedure for Estimation and Reporting of Uncertainty",
                "issued": "2008-07",
                "identifiers": {"doi": "10.1115/1.2960953"},
                "file": {"path": "paper.txt", "sha256": good_sha},
                "evidence_file": "evidence/celik.yaml",
            },
            {
                "id": "DRAFT-SOURCE", "status": "draft",
                "citation_short": "Draft source", "title": "Draft",
                "issued": "2020",
                "file": {"path": "paper.txt", "sha256": good_sha},
                "evidence_file": "evidence/draft.yaml",
            },
            {
                "id": "BAD-HASH", "status": "verified",
                "citation_short": "Bad hash", "title": "Bad hash",
                "issued": "2020",
                "file": {"path": "tampered.txt", "sha256": "0" * 64},
                "evidence_file": "evidence/bad.yaml",
            },
            {
                "id": "MISSING-FILE", "status": "verified",
                "citation_short": "Missing file", "title": "Missing",
                "issued": "2020",
                "file": {"path": "missing.txt", "sha256": "1" * 64},
                "evidence_file": "evidence/missing.yaml",
            },
        ],
    }
    (kb_dir / "catalog.yaml").write_text(
        yaml.safe_dump(catalog, sort_keys=False, allow_unicode=True),
        encoding="utf-8")

    def doc(source_id, items):
        return {
            "schema": "cfdautopipe.knowledge.evidence.v1",
            "source_id": source_id,
            "items": items,
        }

    (ev_dir / "celik.yaml").write_text(
        yaml.safe_dump(doc("CELIK-2008-GCI", [
            _item("SYN-VERIFIED-001"),
            _item("SYN-DRAFT-001", status="draft"),
            _item("SYN-UNREGISTERED-001", source_id="NOT-IN-CATALOG"),
        ]), sort_keys=False), encoding="utf-8")
    (ev_dir / "draft.yaml").write_text(
        yaml.safe_dump(doc("DRAFT-SOURCE", [
            _item("SYN-SOURCE-DRAFT-001"),
        ]), sort_keys=False), encoding="utf-8")
    (ev_dir / "bad.yaml").write_text(
        yaml.safe_dump(doc("BAD-HASH", [
            _item("SYN-BAD-HASH-001"),
        ]), sort_keys=False), encoding="utf-8")
    (ev_dir / "missing.yaml").write_text(
        yaml.safe_dump(doc("MISSING-FILE", [
            _item("SYN-MISSING-001"),
        ]), sort_keys=False), encoding="utf-8")
    return kb_dir


def _context(text: str = "Grid convergence index (GCI) study"):
    ctx = RC.normalize_report_context({
        "schema_version": "1.0",
        "case_id": "evidence-study",
        "sections": {
            "objective": text,
            "setup": "steady RANS; local results stay unchanged",
            "warnings": "existing warning",
        },
        "tables": {"forces_rows": [["wall", "1", "2"]]},
        "figures": [],
        "meta": {"lang": "zh", "generated_at": "2026-01-01T00:00:00Z"},
        "status": "WARN",
        "warnings": ["existing warning"],
        "errors": [],
    })
    ctx["context_hash"] = RC.compute_context_hash(ctx)
    return ctx


def test_only_verified_items_and_verified_hashed_sources_are_emitted():
    with tempfile.TemporaryDirectory() as td:
        kb_dir = _write_kb(Path(td))
        block = RE.assemble_report_evidence(
            {"title": "Grid convergence index (GCI) study"}, kb_dir=kb_dir)
        assert block["status"] == "matched"
        assert block["evidence_ids"] == ["SYN-VERIFIED-001"]
        text = json.dumps(block, ensure_ascii=False)
        for forbidden in (
            "SYN-DRAFT-001", "SYN-UNREGISTERED-001",
            "SYN-SOURCE-DRAFT-001", "SYN-BAD-HASH-001", "SYN-MISSING-001",
            "C:/fixture", "output/local.pdf", "/tmp/example",
            "example.invalid",
        ):
            assert forbidden not in text
        warnings = "\n".join(block["warnings"])
        assert "DRAFT-SOURCE" in warnings and "not verified" in warnings
        assert "BAD-HASH" in warnings and "SHA-256 mismatch" in warnings
        assert "MISSING-FILE" in warnings and "missing" in warnings
        assert "NOT-IN-CATALOG" in warnings and "not registered" in warnings
        card = block["matches"][0]
        assert set(card["locator"]) == {"pdf_page", "printed_page", "section"}
        assert card["citation_short"] == "Celik et al. (2008)"
        assert card["year"] == "2008" and card["doi"] == "10.1115/1.2960953"
        assert card["support"] == "direct" and card["topics"]
        assert len(card["quote"]) <= RE.MAX_QUOTE_CHARS + 1
        assert "[local-path]" in card["quote"]
        assert card["caveats"] and card["scope"]

        unrelated = RE.assemble_report_evidence(
            {"title": "Color palette and typography only"}, kb_dir=kb_dir)
        assert unrelated["status"] == "no_match"
        assert unrelated["count"] == 0 and unrelated["matches"] == []
        assert unrelated["no_match_reason"] == "no_relevant_verified_evidence"
        assert RE.NO_MATCH_ZH in "\n".join(RE.render_evidence_appendix(unrelated))


def test_missing_catalog_is_explicit_no_match_not_an_exception():
    with tempfile.TemporaryDirectory() as td:
        kb_dir = Path(td) / "knowledge"
        (kb_dir / "evidence").mkdir(parents=True)
        block = RE.assemble_report_evidence(
            {"title": "Grid convergence index (GCI) study"}, kb_dir=kb_dir)
        assert block["status"] == "unavailable"
        assert block["count"] == 0 and block["matches"] == []
        assert any("catalog" in w for w in block["warnings"])
        appendix = "\n".join(RE.render_evidence_appendix(block))
        assert RE.NO_MATCH_ZH in appendix
        assert "[EV:" not in appendix


def test_public_celik_seed_is_used_as_a_verified_subset():
    seed = ROOT / "knowledge" / "evidence" / "celik-2008-gci.yaml"
    if not seed.is_file():
        pytest.skip("public Celik evidence seed not present")
    doc = yaml.safe_load(seed.read_text(encoding="utf-8"))
    seed_items = doc.get("items") or []
    seed_ids = {it.get("id") for it in seed_items if it.get("status") == "verified"}
    assert seed_ids
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        kb_dir = root / "knowledge"
        (kb_dir / "evidence").mkdir(parents=True)
        shutil.copyfile(seed, kb_dir / "evidence" / "celik.yaml")
        (root / "paper.txt").write_text("public seed fixture", encoding="utf-8")
        sha = hashlib.sha256((root / "paper.txt").read_bytes()).hexdigest()
        catalog = {
            "schema": "cfdautopipe.knowledge.catalog.v1",
            "sources": [{
                "id": "CELIK-2008-GCI", "status": "verified",
                "citation_short": "Celik et al., ASME J. Fluids Eng. 130(7) (2008)",
                "title": "Procedure for Estimation and Reporting of Uncertainty",
                "issued": "2008-07",
                "identifiers": {"doi": "10.1115/1.2960953"},
                "file": {"path": "paper.txt", "sha256": sha},
                "evidence_file": "evidence/celik.yaml",
            }],
        }
        (kb_dir / "catalog.yaml").write_text(
            yaml.safe_dump(catalog, sort_keys=False), encoding="utf-8")
        block = RE.assemble_report_evidence(
            {"title": "Grid convergence index (GCI) study"}, kb_dir=kb_dir)
        assert block["status"] == "matched" and block["count"] > 0
        ids = set(block["evidence_ids"])
        assert ids <= seed_ids
        assert all(i.startswith("CELIK-GCI-") for i in ids)
        assert len(ids) == len(block["evidence_ids"])
        assert all("path" not in c["locator"] and "url" not in c["locator"]
                   for c in block["matches"])


def test_markdown_docx_appendix_and_disabled_no_match_behaviour():
    with tempfile.TemporaryDirectory() as td:
        kb_dir = _write_kb(Path(td))
        ctx = _context()
        before = copy.deepcopy(ctx)
        block = RE.assemble_report_evidence(ctx, kb_dir=kb_dir)
        assert block["matches"]
        card = block["matches"][0]
        quote_probe = card["quote"][:80]

        md = REXP.render_markdown(ctx, kb_dir=kb_dir)
        assert ctx == before, "render_markdown must not mutate the context"
        assert "## 知识库证据引用" in md
        assert "[EV:" + card["id"] + "]" in md
        assert card["locator_text"] in md and quote_probe in md
        assert "文献/来源证据" in md and "不是本报告本地算例的验证级结论" in md
        assert "validation_passed" not in md
        assert "Overall context status: WARN" in md
        assert ctx["status"] == "WARN" and ctx["warnings"] == ["existing warning"]

        try:
            from docx import Document
        except Exception as exc:
            pytest.skip(f"python-docx unavailable: {exc}")
        data = REXP.render_docx_bytes(ctx, kb_dir=kb_dir)
        doc = Document(io.BytesIO(data))
        doc_text = "\n".join(p.text for p in doc.paragraphs)
        assert "知识库证据引用" in doc_text
        assert "[EV:" + card["id"] + "]" in doc_text
        assert card["locator_text"] in doc_text and quote_probe in doc_text
        assert "文献/来源证据" in doc_text
        assert "validation_passed" not in doc_text
        assert ctx == before

        disabled = REXP.render_markdown(ctx, kb_dir=kb_dir, include_evidence=False)
        assert "知识库证据引用" not in disabled and "[EV:" not in disabled

        nomatch = REXP.render_markdown(_context("Color palette only"), kb_dir=kb_dir)
        assert RE.NO_MATCH_ZH in nomatch and "[EV:" not in nomatch

        en = REXP.render_markdown(ctx, language="en", kb_dir=kb_dir)
        assert "## Knowledge-base evidence references" in en
        assert "literature/source evidence only" in en


def test_deterministic_order_dedup_and_no_accumulation(tmp_path):
    kb_dir = _write_kb(tmp_path / "fixture")
    ctx = _context()
    block1 = RE.assemble_report_evidence(ctx, kb_dir=kb_dir, max_citations=3)
    block2 = RE.assemble_report_evidence(ctx, kb_dir=kb_dir, max_citations=3)
    assert json.dumps(block1, sort_keys=True, ensure_ascii=False) == \
        json.dumps(block2, sort_keys=True, ensure_ascii=False)
    ids = block1["evidence_ids"]
    assert len(ids) == len(set(ids)) and len(ids) <= 3
    md1 = REXP.render_markdown(ctx, kb_dir=kb_dir, max_citations=3)
    md2 = REXP.render_markdown(ctx, kb_dir=kb_dir, max_citations=3)
    assert md1 == md2
    out1, out2 = tmp_path / "one.md", tmp_path / "two.md"
    man1 = REXP.export_report(
        ctx, out1, generated_at="2026-01-02T00:00:00Z", kb_dir=kb_dir)
    man2 = REXP.export_report(
        ctx, out2, generated_at="2026-01-02T00:00:00Z", kb_dir=kb_dir)
    assert out1.read_bytes() == out2.read_bytes()
    assert man1["evidence"]["count"] == man2["evidence"]["count"] > 0
    assert man1["evidence"]["evidence_ids"] == man2["evidence"]["evidence_ids"]
    assert man1["context_hash"] == ctx["context_hash"]
    assert "知识库证据引用" in out1.read_text(encoding="utf-8")
    assert out1.read_text(encoding="utf-8").count("## 知识库证据引用") == 1
    assert ctx == _context()


def _legacy_cfg(td: Path, name: str) -> SimulationConfig:
    return SimulationConfig.from_dict({
        "name": name,
        "output_dir": str(td),
        "geometry": {"file": "g.scdoc", "units": "mm"},
        "fluid": {"viscosity_model": "k-omega-sst", "time": "steady"},
    })


def test_legacy_report_appends_verified_evidence_and_can_disable(tmp_path):
    kb_dir = _write_kb(tmp_path / "fixture")
    cfg = _legacy_cfg(tmp_path, "GCI grid convergence study")
    md = legacy_report.build_report(cfg, no_timestamp=True, kb_dir=kb_dir)
    assert "## 知识库证据引用" in md
    assert "### [EV:SYN-VERIFIED-001]" in md
    assert "PDF p.5; printed p.078001-5; section: Step 2" in md
    assert "文献/来源证据" in md and "不是本报告本地算例的验证级结论" in md
    assert "validation_passed" not in md
    assert "C:/fixture" not in md and "/tmp/example" not in md
    assert md.count("## 知识库证据引用") == 1

    md_no = legacy_report.build_report(
        cfg, no_timestamp=True, kb_dir=kb_dir, include_evidence=False)
    assert "知识库证据引用" not in md_no and "[EV:" not in md_no

    out = tmp_path / "legacy.md"
    legacy_report.write_report(
        cfg, path=str(out), fmt="md", no_timestamp=True, kb_dir=kb_dir)
    assert "### [EV:SYN-VERIFIED-001]" in out.read_text(encoding="utf-8")

    try:
        from docx import Document
    except Exception as exc:
        pytest.skip(f"python-docx unavailable: {exc}")
    docx_path = legacy_report.write_report(
        cfg, path=str(tmp_path / "legacy.docx"), fmt="docx",
        no_timestamp=True, kb_dir=kb_dir)
    doc_text = "\n".join(p.text for p in Document(docx_path).paragraphs)
    assert "知识库证据引用" in doc_text
    assert "[EV:SYN-VERIFIED-001]" in doc_text

    en = legacy_report.build_report(
        cfg, no_timestamp=True, language="en", kb_dir=kb_dir)
    assert "## Knowledge-base evidence references" in en
    assert "[EV:SYN-VERIFIED-001]" in en

    unrelated = _legacy_cfg(tmp_path, "Color palette only")
    no_match = legacy_report.build_report(
        unrelated, no_timestamp=True, kb_dir=kb_dir)
    assert RE.NO_MATCH_ZH in no_match and "[EV:" not in no_match

    # The public knowledge directory currently has no catalog: an explicit
    # unavailable/no-match appendix is emitted, never a fabricated citation.
    missing_kb = tmp_path / "empty_knowledge"
    (missing_kb / "evidence").mkdir(parents=True)
    unavailable = legacy_report.build_report(
        cfg, no_timestamp=True, kb_dir=missing_kb)
    assert "## 知识库证据引用" in unavailable
    assert RE.NO_MATCH_ZH in unavailable and "[EV:" not in unavailable


def test_legacy_cli_report_evidence_default_and_off(tmp_path):
    kb_dir = _write_kb(tmp_path / "fixture")
    config_path = tmp_path / "case.yaml"
    config_path.write_text(yaml.safe_dump({
        "name": "GCI grid convergence study",
        "output_dir": str(tmp_path),
        "geometry": {"file": "g.scdoc", "units": "mm"},
        "fluid": {"viscosity_model": "k-omega-sst", "time": "steady"},
    }, sort_keys=False), encoding="utf-8")
    out_default = tmp_path / "cli_default.md"
    rc = cli.main([
        "report", str(config_path), "--out", str(out_default),
        "--kb-dir", str(kb_dir),
    ])
    assert rc == 0
    assert "### [EV:SYN-VERIFIED-001]" in out_default.read_text(encoding="utf-8")

    out_off = tmp_path / "cli_off.md"
    rc_off = cli.main([
        "report", str(config_path), "--out", str(out_off),
        "--kb-dir", str(kb_dir), "--no-evidence",
    ])
    assert rc_off == 0
    text_off = out_off.read_text(encoding="utf-8")
    assert "知识库证据引用" not in text_off and "[EV:" not in text_off
