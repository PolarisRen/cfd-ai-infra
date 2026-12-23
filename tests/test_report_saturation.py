# -*- coding: utf-8 -*-
"""Offline tests for the report saturation-statistics block.

No solver/Fluent/network is invoked.  Synthetic fixtures live in memory or in
``tempfile.TemporaryDirectory``; the integration tests read the existing
cylinder Re=100 evidence files read-only when present and are skipped otherwise.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from cfdautopipe import report_context as RC  # noqa: E402
from cfdautopipe import report_exporters as RE  # noqa: E402
from cfdautopipe import report_hook  # noqa: E402
from cfdautopipe import report_service as RS  # noqa: E402
from cfdautopipe import report_saturation as SAT  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402

CYL = ROOT / "data" / "runs" / "route_2d" / "cylinder_re100" / "workflow_saturation"
COMBINED = CYL / "cylinder2d_re100_saturation_combined_stats.json"
EVIDENCE = CYL / "v2_evidence" / "cylinder_v2_independent_check.json"
SNAPSHOT = CYL / "cylinder2d_re100_saturation_result_snapshot.json"
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
HAVE_REAL = all(p.is_file() for p in (COMBINED, EVIDENCE, SNAPSHOT))


def _write_json(path: Path, obj) -> Path:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _evidence_fixture():
    return {
        "main_integer_cycle_window": {
            "t_from_s": 75.0, "t_to_s": 87.0, "sample_t_first_s": 75.1,
            "sample_t_last_s": 86.9, "n": 240, "cycles": 2,
            "CD_mean": 1.4, "CD_pressure_mean": 1.0, "CD_viscous_mean": 0.4,
            "CL_mean": 0.003, "CL_rms_about_mean": 0.25, "CL_min": -0.35,
            "CL_max": 0.34, "CL_half_peak_to_peak": 0.345, "CL_ptp": 0.69,
            "T_mean_s": 6.0, "St_zero_up": 0.166667,
        },
        "raw_window_sensitivity": [
            {"label": "60-90 s", "t_from_s": 60.0, "t_to_s": 90.0, "n": 601,
             "CD_mean": 1.39, "CL_mean": 0.01, "CL_rms_about_mean": 0.24,
             "CL_half_peak_to_peak": 0.34},
            {"label": "75-90 s", "t_from_s": 75.0, "t_to_s": 90.0, "n": 301,
             "CD_mean": 1.41, "CL_mean": 0.04, "CL_rms_about_mean": 0.23,
             "CL_half_peak_to_peak": 0.34},
        ],
        "growth_5s_windows": [
            {"t_from": 0, "t_to": 5, "n": 100, "CD_mean": 1.8, "CL_mean": 0.0,
             "CL_rms": 0.01, "CL_amp_half_ptp": 0.01},
            {"t_from": 85, "t_to": 90, "n": 101, "CD_mean": 1.41, "CL_mean": 0.0,
             "CL_rms": 0.24, "CL_amp_half_ptp": 0.345},
        ],
        "snapshot_convergence": {
            "converged": False, "convergence_state": "not_converged",
            "residual_max_last": 0.0008, "threshold": 1e-5, "quality_status": "WARN",
        },
        "residual_summary": {
            "continuity": {"n": 1200, "first": 0.001, "last": 0.0008, "min": 0.0007,
                           "max": 0.0012, "median": 0.00085},
        },
    }


def _canonical_fixture(**overrides):
    block = {
        "schema_version": SAT.REPORT_SATURATION_SCHEMA,
        "primary_window": {"t_from_s": 10.0, "t_to_s": 20.0, "n_samples": 100, "n_cycles": 2},
        "force_stats": {
            "CD": {"mean": 1.2, "rms": 0.05, "amplitude": 0.1, "min": 1.1, "max": 1.3},
            "CL": {"mean": 0.0, "rms": 0.2, "amplitude": 0.3, "min": -0.3, "max": 0.3},
            "St": 0.16, "T_mean_s": 5.0,
        },
        "residuals": {
            "converged": True, "convergence_state": "converged", "threshold": 1e-5,
            "residual_max_last": 1e-6, "quality_status": "PASS", "mass_flow_status": "PASS",
            "forces_complete": True,
        },
        "assessment": {"verdict": "quasi_periodic_plateau", "text": "supplied by test"},
        "window_sensitivity": [{"label": "10-20 s", "n_samples": 100, "CD_mean": 1.2,
                                "CL_rms": 0.2, "CL_amplitude": 0.3}],
        "growth_windows": [{"t_from_s": 0.0, "t_to_s": 5.0, "CL_amplitude": 0.01},
                           {"t_from_s": 15.0, "t_to_s": 20.0, "CL_amplitude": 0.3}],
    }
    block.update(overrides)
    return block


def _inline_ctx(saturation, *, lang="zh"):
    ctx = {
        "schema_version": "1.1", "case_id": "sat-case", "domain": "cfd",
        "analysis_type": "transient_time_dependent", "status": "WARN",
        "sections": {}, "tables": {}, "figures": [],
        "meta": {"lang": lang, "generated_at": "2026-01-02T03:04:05Z"},
        "warnings": [], "errors": [], "caveats": [], "checks": [],
    }
    if saturation is not None:
        ctx["saturation"] = saturation
    ctx["context_hash"] = RC.compute_context_hash(ctx)
    return ctx


class NormalizeUnitTests(unittest.TestCase):
    def test_no_input_is_not_run_and_not_supplied(self):
        sat = SAT.normalize_saturation()
        self.assertFalse(sat["supplied"])
        self.assertFalse(sat["present"])
        self.assertEqual(sat["status"], "NOT_RUN")
        self.assertEqual(sat["grade"], "NOT_RUN")
        self.assertIs(sat["validation_grade"], False)
        self.assertIsNone(sat["primary_window"]["t_from_s"])
        self.assertIsNone(sat["force_stats"]["CD"]["mean"])
        self.assertIn("primary_window", sat["missing_fields"])
        self.assertIn("assessment.verdict", sat["missing_fields"])
        self.assertEqual(sat["sources"], [])

    def test_evidence_fixture_reads_primary_without_inventing_cd_rms(self):
        sat = SAT.normalize_saturation(stats=_evidence_fixture())
        self.assertTrue(sat["supplied"] and sat["present"])
        self.assertEqual(sat["status"], "WARN")
        self.assertEqual(sat["grade"], "not_validation_grade")
        self.assertIs(sat["validation_grade"], False)
        pw = sat["primary_window"]
        self.assertEqual((pw["t_from_s"], pw["t_to_s"]), (75.0, 87.0))
        self.assertEqual((pw["n_samples"], pw["n_cycles"]), (240, 2))
        self.assertAlmostEqual(sat["force_stats"]["CD"]["mean"], 1.4)
        self.assertAlmostEqual(sat["force_stats"]["CL"]["rms"], 0.25)
        self.assertAlmostEqual(sat["force_stats"]["CL"]["amplitude"], 0.345)
        self.assertAlmostEqual(sat["force_stats"]["St"], 0.166667)
        self.assertIsNone(sat["force_stats"]["CD"]["rms"])
        self.assertIsNone(sat["force_stats"]["CD"]["amplitude"])
        self.assertIn("CD.rms", sat["missing_fields"])
        self.assertIn("CD.amplitude", sat["missing_fields"])
        self.assertIn("assessment.verdict", sat["missing_fields"])
        self.assertFalse(sat["residuals"]["converged"])
        self.assertEqual(sat["residuals"]["convergence_state"], "not_converged")
        self.assertEqual(len(sat["window_sensitivity"]), 2)
        self.assertEqual(len(sat["growth_windows"]), 2)
        self.assertIsNotNone(sat["observations"])
        self.assertFalse(sat["assessment"]["provided"])
        self.assertIn("not_strictly_converged", sat["warnings"])
        self.assertIn("residual_max_above_threshold", sat["warnings"])
        self.assertEqual(sat["sources"][0]["origin"], "inline")

    def test_missing_evidence_fields_stay_null(self):
        sat = SAT.normalize_saturation(stats={"main_integer_cycle_window": {"n": 10, "CD_mean": 1.1}})
        self.assertEqual(sat["primary_window"]["n_samples"], 10)
        self.assertIsNone(sat["primary_window"]["n_cycles"])
        self.assertIsNone(sat["force_stats"]["CL"]["rms"])
        self.assertIsNone(sat["force_stats"]["St"])
        self.assertIsNone(sat["residuals"]["converged"])
        self.assertIn("CL.rms", sat["missing_fields"])
        self.assertIn("residuals.converged", sat["missing_fields"])
        # Mean-only partial evidence is not enough to call the block usable statistics.
        self.assertEqual(sat["status"], "WARN")
        self.assertFalse(sat["validation_grade"])

    def test_combined_stats_fallback_is_partial(self):
        combined = {
            "windows": [
                {"label": "saturated_60_90", "t_from": 60.0, "t_to": 90.0, "n": 601,
                 "CD": {"mean": 1.37, "rms_about_mean": 0.01, "amplitude_half_ptp": 0.01},
                 "CL": {"mean": 0.0, "rms_about_mean": 0.23, "amplitude_half_ptp": 0.33},
                 "osc": {"St_from_zero_up": 0.167, "mean_period_s": 5.98}},
            ],
            "growth_5s_windows": _evidence_fixture()["growth_5s_windows"],
            "saturation": {"continuity_last_residual": {"n": 1200, "final": 0.0008,
                                                         "min": 0.0007, "max": 0.001, "median": 0.0009}},
        }
        sat = SAT.normalize_saturation(stats=combined)
        self.assertTrue(sat["present"])
        self.assertEqual(sat["status"], "WARN")
        self.assertIn("primary_window", sat["missing_fields"])
        self.assertIsNone(sat["primary_window"]["t_from_s"])
        self.assertEqual(len(sat["window_sensitivity"]), 1)
        self.assertEqual(sat["window_sensitivity"][0]["CL_rms"], 0.23)
        self.assertEqual(sat["residuals"]["equations"]["continuity"]["last"], 0.0008)
        self.assertIsNone(sat["residuals"]["converged"])

    def test_snapshot_only_enriches_status_not_statistics(self):
        snap = {
            "converged": False,
            "convergence": {"state": "not_converged", "threshold": 1e-5,
                            "residual_max_last": 0.001, "severity": "major"},
            "quality": {"status": "WARN", "mass_flow": {"status": "NOT_RUN"}},
            "forces_complete": True,
        }
        sat = SAT.normalize_saturation(stats=_evidence_fixture(), snapshot=snap)
        self.assertEqual(sat["residuals"]["mass_flow_status"], "NOT_RUN")
        self.assertIs(sat["residuals"]["forces_complete"], True)
        self.assertEqual(sat["residuals"]["quality_status"], "WARN")
        self.assertIn("mass_flow_not_measured", sat["warnings"])
        only_snap = SAT.normalize_saturation(snapshot=snap)
        self.assertTrue(only_snap["present"])
        self.assertEqual(only_snap["status"], "NOT_RUN")
        self.assertIn("no_saturation_statistics", only_snap["warnings"])

    def test_sway_diagnostic_is_not_misread_as_saturation(self):
        sway = {"schema": "cfdautopipe.added_mass_3d.offline_sway.v1",
                "diagnostic_only": True, "not_a_solver_validation": True,
                "regressions": {"primary": {"slope": 1.0}}}
        sat = SAT.normalize_saturation(stats=sway)
        self.assertTrue(sat["supplied"])
        self.assertFalse(sat["present"])
        self.assertEqual(sat["status"], "NOT_RUN")
        self.assertIsNone(sat["primary_window"]["t_from_s"])
        self.assertIsNone(sat["force_stats"]["CD"]["mean"])
        self.assertIn("unsupported_diagnostic_source:stats", sat["warnings"])
        self.assertEqual(sat["sources"][0]["format"], "unsupported_diagnostic")

    def test_empty_and_unreadable_inputs_degrade_explicitly(self):
        for bad in ({}, {"foo": "bar"}):
            sat = SAT.normalize_saturation(stats=bad)
            self.assertFalse(sat["present"])
            self.assertEqual(sat["status"], "NOT_RUN")
            self.assertIsNone(sat["force_stats"]["CL"]["rms"])
            self.assertIn("primary_window", sat["missing_fields"])
        empty = SAT.normalize_saturation(stats={})
        self.assertNotIn("unrecognised_source_format:stats", empty["warnings"])
        unknown = SAT.normalize_saturation(stats={"foo": "bar"})
        self.assertIn("unrecognised_source_format:stats", unknown["warnings"])
        with tempfile.TemporaryDirectory() as td:
            missing = SAT.normalize_saturation(stats=Path(td) / "nope.json")
            self.assertFalse(missing["present"])
            self.assertEqual(missing["status"], "NOT_RUN")
            self.assertTrue(any(w.startswith("source_read_error:stats") for w in missing["warnings"]))
            broken = Path(td) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            bad = SAT.normalize_saturation(evidence=broken)
            self.assertFalse(bad["present"])
            self.assertTrue(any(w.startswith("source_read_error:evidence") for w in bad["warnings"]))
            self.assertEqual(bad["sources"][0]["path"], str(broken))
            self.assertEqual(bad["sources"][0]["bytes"], broken.stat().st_size)

    def test_converged_pass_input_is_still_not_validation_grade(self):
        canonical = SAT.normalize_saturation(_canonical_fixture())
        self.assertEqual(canonical["status"], "PASS")
        self.assertIs(canonical["validation_grade"], False)
        self.assertEqual(canonical["grade"], "not_validation_grade")
        self.assertEqual(canonical["missing_fields"], [])
        self.assertTrue(canonical["assessment"]["provided"])

    def test_canonical_idempotent_and_wrapper_container(self):
        once = SAT.normalize_saturation(_canonical_fixture())
        twice = SAT.normalize_saturation(copy.deepcopy(once))
        self.assertEqual(once["status"], twice["status"])
        self.assertEqual(once["primary_window"], twice["primary_window"])
        self.assertEqual(once["force_stats"], twice["force_stats"])
        self.assertEqual(once["residuals"], twice["residuals"])
        wrapped = SAT.normalize_saturation({"stats": _evidence_fixture()})
        self.assertEqual(wrapped["status"], "WARN")
        self.assertEqual(wrapped["primary_window"]["n_samples"], 240)

    def test_evidence_file_path_is_hashed_in_sources(self):
        with tempfile.TemporaryDirectory() as td:
            path = _write_json(Path(td) / "evidence.json", _evidence_fixture())
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            sat = SAT.normalize_saturation(evidence=str(path))
            self.assertEqual(sat["sources"][0]["path"], str(path))
            self.assertEqual(sat["sources"][0]["sha256"], digest)
            self.assertEqual(sat["sources"][0]["format"], "evidence")
            self.assertEqual(sat["sources"][0]["kind"], "evidence")


class RenderUnitTests(unittest.TestCase):
    def test_legacy_context_without_saturation_renders_unchanged(self):
        ctx = _inline_ctx(None)
        md = RE.render_markdown(ctx)
        self.assertNotIn("饱和统计与验证状态", md)
        self.assertIn("未附周期统计", md)
        self.assertIn("质量、警告与关键 Caveat", md)
        self.assertNotIn("告警", md)
        en = RE.render_markdown(ctx, language="en")
        self.assertNotIn("Saturation statistics and verification status", en)
        self.assertIn("includes no cycle statistics", en)

    def test_missing_saturation_section_is_explicit_and_bilingual(self):
        sat = SAT.normalize_saturation()
        zh = RE.render_markdown(_inline_ctx(sat), language="zh")
        i = zh.index("## 饱和统计与验证状态")
        j = zh.index("## 质量、警告与关键 Caveat")
        block = zh[i:j]
        self.assertIn("区块状态: NOT_RUN", block)
        self.assertIn("验证等级: 非验证级（NOT_RUN）", block)
        self.assertIn("主统计窗: NOT_RUN（源未提供）", block)
        self.assertIn("NOT_RUN（源未提供）", block)
        self.assertIn("缺失字段", block)
        self.assertNotIn("告警", zh)
        en = RE.render_markdown(_inline_ctx(sat, lang="en"), language="en")
        self.assertIn("## Saturation statistics and verification status", en)
        self.assertIn("validation grade: not validation-grade (NOT_RUN)", en)
        self.assertIn("NOT_RUN (not supplied by source)", en)
        self.assertIsNone(CJK_RE.search(en), en[:2000])

    def test_supported_languages_render_known_values(self):
        sat = SAT.normalize_saturation(_evidence_fixture())
        ctx = _inline_ctx(sat, lang="zh")
        zh = RE.render_markdown(ctx)
        en = RE.render_markdown(ctx, language="en")
        for value in ("75–87 s", "240", "均值 mean", "St = 0.166667", "0.345"):
            self.assertIn(value, zh)
        for value in ("t=75–87 s", "samples=240", "St = 0.166667", "0.345", "Window-choice sensitivity"):
            self.assertIn(value, en)
        self.assertIsNone(CJK_RE.search(en))
        self.assertIn("非验证级", zh)
        # Supplied non-empty assessment is transcribed verbatim.
        self.assertIn("quasi_periodic_plateau", RE.render_markdown(_inline_ctx(
            SAT.normalize_saturation(_canonical_fixture()), lang="en"), language="en"))

    def test_saturation_block_does_not_mutate_context(self):
        sat = SAT.normalize_saturation(_evidence_fixture())
        ctx = _inline_ctx(sat)
        before = json.dumps(ctx, ensure_ascii=False, sort_keys=True)
        RE.render_markdown(ctx)
        RE.render_markdown(ctx, language="en")
        self.assertEqual(before, json.dumps(ctx, ensure_ascii=False, sort_keys=True))


class ContextAndServiceUnitTests(unittest.TestCase):
    def test_context_hash_depends_on_saturation_and_legacy_has_no_key(self):
        canonical = _canonical_fixture()
        a = RC.build_report_context(saturation=canonical, generated_at="2026-01-01T00:00:00Z")
        b = RC.build_report_context(saturation=copy.deepcopy(canonical), generated_at="2026-02-01T00:00:00Z")
        changed = copy.deepcopy(canonical)
        changed["force_stats"]["CD"]["mean"] = 1.20001
        c = RC.build_report_context(saturation=changed, generated_at="2026-01-01T00:00:00Z")
        self.assertIn("saturation", a)
        self.assertEqual(a["context_hash"], b["context_hash"])
        self.assertNotEqual(a["context_hash"], c["context_hash"])
        self.assertEqual(a["saturation"]["sources"][0]["origin"], "inline")
        legacy = RC.build_report_context(generated_at="2026-01-01T00:00:00Z")
        self.assertNotIn("saturation", legacy)
        normalized = RC.normalize_report_context(legacy)
        self.assertNotIn("saturation", normalized)

    def test_options_forward_saturation(self):
        canonical = _canonical_fixture()
        ctx = RC.build_report_context(options={"saturation": canonical},
                                      generated_at="2026-01-01T00:00:00Z")
        self.assertIn("saturation", ctx)
        self.assertEqual(ctx["saturation"]["status"], "PASS")

    def test_export_service_accepts_saturation_and_keeps_no_clobber(self):
        canonical = _canonical_fixture()
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            import test_report_context as RCT
            (td / "fx").mkdir()
            snap = RCT._v2_snapshot(td / "fx", "sat-case", 2.0, clean=True)
            out_dir = td / "out"
            summary = RS.export_report_files(
                [snap], saturation=canonical, output_dir=str(out_dir),
                generated_at="2026-01-01T00:00:00Z")
            self.assertTrue(summary["ok"], summary)
            self.assertEqual(summary["context_status"], "WARN")
            text = Path(summary["output"]).read_text(encoding="utf-8")
            self.assertIn("## 饱和统计与验证状态", text)
            self.assertIn("quasi_periodic_plateau", text)
            first = Path(summary["output"])
            again = RS.export_report_files(
                [snap], saturation=canonical, output=first,
                generated_at="2026-01-01T00:00:00Z")
            self.assertFalse(again["ok"])
            self.assertTrue(any(e["code"] == "output_exists" for e in again["errors"]))
            self.assertEqual(text, first.read_text(encoding="utf-8"))


@unittest.skipUnless(HAVE_REAL, "existing cylinder Re=100 saturation evidence not present")
class CylinderRealEvidenceIntegrationTests(unittest.TestCase):
    def _sat(self):
        return SAT.normalize_saturation(
            stats=COMBINED, evidence=EVIDENCE, snapshot=SNAPSHOT)

    def test_real_evidence_values_and_missing_fields(self):
        sat = self._sat()
        self.assertTrue(sat["present"])
        self.assertEqual(sat["status"], "WARN")
        self.assertIs(sat["validation_grade"], False)
        pw = sat["primary_window"]
        self.assertAlmostEqual(pw["t_from_s"], 75.35244207619978)
        self.assertAlmostEqual(pw["t_to_s"], 87.30298682551965)
        self.assertEqual((pw["n_samples"], pw["n_cycles"]), (239, 2))
        self.assertAlmostEqual(sat["force_stats"]["CD"]["mean"], 1.3689102763616943)
        self.assertAlmostEqual(sat["force_stats"]["CL"]["mean"], 0.0025924634056148834)
        self.assertAlmostEqual(sat["force_stats"]["CL"]["rms"], 0.23515733527701577)
        self.assertAlmostEqual(sat["force_stats"]["CL"]["amplitude"], 0.3330408391152243)
        self.assertAlmostEqual(sat["force_stats"]["St"], 0.1673563876754508)
        self.assertAlmostEqual(sat["force_stats"]["T_mean_s"], 5.975272374659937)
        self.assertIsNone(sat["force_stats"]["CD"]["rms"])
        self.assertIsNone(sat["force_stats"]["CD"]["amplitude"])
        self.assertEqual(sat["residuals"]["converged"], False)
        self.assertEqual(sat["residuals"]["convergence_state"], "not_converged")
        self.assertAlmostEqual(sat["residuals"]["residual_max_last"], 0.00078362)
        self.assertEqual(sat["residuals"]["threshold"], 1e-5)
        self.assertEqual(sat["residuals"]["quality_status"], "WARN")
        self.assertEqual(sat["residuals"]["mass_flow_status"], "NOT_RUN")
        self.assertIn("continuity", sat["residuals"]["equations"])
        self.assertEqual(len(sat["window_sensitivity"]), 4)
        self.assertEqual(len(sat["growth_windows"]), 18)
        self.assertFalse(sat["assessment"]["provided"])
        for field in ("CD.rms", "CD.amplitude", "assessment.verdict"):
            self.assertIn(field, sat["missing_fields"])
        self.assertEqual([s["format"] for s in sat["sources"]],
                         ["combined_stats", "evidence", "snapshot"])

    def test_real_context_and_bilingual_render(self):
        ctx = RC.build_report_context(
            [SNAPSHOT], saturation_stats=COMBINED, saturation_evidence=EVIDENCE,
            generated_at="2026-12-23T00:00:00Z")
        self.assertEqual(ctx["status"], "WARN")
        self.assertEqual(ctx["saturation"]["status"], "WARN")
        self.assertIn("saturation", {c["id"]: c["status"] for c in ctx["checks"]})
        self.assertEqual(len(ctx["sources"]["saturation"]), 3)
        self.assertEqual(len(ctx["meta"]["source_files"]), 3)
        self.assertEqual(ctx["context_hash"], RC.compute_context_hash(ctx))
        zh = RE.render_markdown(ctx)
        en = RE.render_markdown(ctx, language="en")
        for heading in ("## 饱和统计与验证状态", "### 主统计窗", "### 窗口选择敏感度"):
            self.assertIn(heading, zh)
        for token in ("75.3524–87.303 s", "239", "周期数=2", "1.36891", "0.235157",
                      "0.333041", "St = 0.167356", "not_converged", "0.00078362",
                      "NOT_RUN（源未提供）", "非验证级", "CD.rms", "CD.amplitude", "60–90 s", "75–90 s"):
            self.assertIn(token, zh)
        self.assertNotIn("告警", zh)
        self.assertNotIn("验证级 PASS 通过", zh)
        self.assertIsNone(CJK_RE.search(en), "English report contains CJK")
        for token in ("## Saturation statistics and verification status", "Primary statistics window",
                      "Window-choice sensitivity", "not validation-grade", "not_converged",
                      "1.36891", "0.235157", "0.333041", "St = 0.167356",
                      "NOT_RUN (not supplied by source)", "CD.rms"):
            self.assertIn(token, en)

    def test_real_export_md_and_docx_new_outputs_only(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "reports"
            before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in CYL.glob("*") if p.is_file()}
            md_summary = RS.export_report_files(
                [SNAPSHOT], saturation_stats=COMBINED, saturation_evidence=EVIDENCE,
                output_dir=str(out_dir), write_manifest=False,
                generated_at="2026-12-23T00:00:00Z")
            self.assertTrue(md_summary["ok"], md_summary)
            docx_summary = RS.export_report_files(
                [SNAPSHOT], saturation_stats=COMBINED, saturation_evidence=EVIDENCE,
                exporter="docx", output_dir=str(out_dir), write_manifest=False,
                generated_at="2026-12-23T00:00:00Z")
            self.assertTrue(docx_summary["ok"], docx_summary)
            self.assertEqual(Path(md_summary["output"]).suffix, ".md")
            self.assertEqual(Path(docx_summary["output"]).suffix, ".docx")
            self.assertNotEqual(Path(md_summary["output"]).resolve().parent, CYL.resolve())
            after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in CYL.glob("*") if p.is_file()}
            self.assertEqual(before, after)
            # Inspect the DOCX through python-docx (already used by the report exporter).
            from docx import Document
            doc = Document(io.BytesIO(Path(docx_summary["output"]).read_bytes()))
            body_text = "\n".join(p.text for p in doc.paragraphs)
            table_text = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
            full = body_text + "\n" + table_text
            self.assertIn("饱和统计与验证状态", full)
            self.assertIn("75.3524–87.303", full)
            self.assertIn("1.36891", table_text)
            self.assertIn("0.235157", table_text)
            self.assertIn("not_converged", full)
            self.assertIn("非验证级", full)
            self.assertNotIn("告警", full)
            # The original run reports were not overwritten or modified.
            self.assertTrue((CYL / "cylinder2d_re100_saturation_report_v3.docx").is_file())

    def test_real_hook_forwards_saturation_from_result_and_explicit_args(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "hooked"
            out_dir.mkdir()
            cfg = SimulationConfig.from_dict({"name": "sat_hook", "output_dir": str(out_dir)})
            cfg.report.auto = True
            cfg.report.engine = "report_context"
            cfg.report.format = "md"
            result = {
                "success": True, "message": "plan executed", "files": [],
                "snapshot_path": str(SNAPSHOT),
                "saturation_stats": str(COMBINED),
                "saturation_evidence": str(EVIDENCE),
            }
            returned = report_hook.attach_optional_report(cfg, result)
            self.assertIs(returned, result)
            info = result["auto_report"]
            self.assertTrue(info["ok"], info)
            self.assertEqual(info["context_status"], "WARN")
            self.assertIs(result["success"], True)
            self.assertEqual(len(info["files"]), 1)
            md = Path(info["files"][0]).read_text(encoding="utf-8")
            self.assertIn("## 饱和统计与验证状态", md)
            self.assertIn("1.36891", md)
            self.assertIn("非验证级", md)
            self.assertTrue(Path(info["files"][0]).resolve().is_relative_to(out_dir.resolve()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
