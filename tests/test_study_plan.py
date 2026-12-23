"""Route B P0 deterministic offline study plan / case matrix tests.

Pure offline Python: no Fluent, no solver, no report renderer.
Run: python tests/test_study_plan.py
"""
import ast
import copy
import hashlib
import json
import math
import sys
import tempfile
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from cfdautopipe import mesh_contract as MC  # noqa: E402
from cfdautopipe import study_plan as SP  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.validation import validate_config  # noqa: E402


def _ref():
    return {
        "S_ref_m2": 1.5, "d_ref_m": 0.5,
        "moment_center": [0.25, 0.0, 0.1],
        "moment_center_semantic": "CG",
        "x_cg_m": 0.25, "x_ref_m": 0.25,
    }


def _flow():
    return {
        "velocity_m_s": 50.0, "density_kg_m3": 1.2,
        "gauge_pressure_pa": 0.0, "operating_pressure_pa": 101325.0,
        "static_temperature_k": 288.15, "energy": False,
    }


def _axes():
    return {"lift_axis": "y", "drag_axis": "x", "moment_axis": "z"}


def _env(td, variants=None):
    td = Path(td)
    mesh = td / "base.msh.h5"
    mesh.write_bytes(b"base-mesh-bytes")
    inv = MC.MeshInventory.from_dict({
        "mesh": {"file": str(mesh), "format": "fluent_mesh", "units": "m"},
        "zones": [
            {"name": "farfield", "type": "pressure-far-field"},
            {"name": "wall_b", "type": "wall"},
            {"name": "wall_a", "type": "wall"},
        ],
        "bindings": {"farfield": "farfield", "force_wall": ["wall_b", "wall_a"]},
    })
    if variants is None:
        variants = {}
        for key, delta in (("v1", -2.0), ("v2", 0.0), ("v3", 2.0)):
            path = td / f"{key}.msh.h5"
            path.write_bytes(f"{key}-mesh-bytes".encode())
            variants[key] = {"mesh_file": str(path), "delta_deg": delta}
    return inv, variants, mesh


def _args(inv, **over):
    out = dict(
        goal={"name": "aero"},
        inventory=inv,
        outputs=["CL", "CD"],
        factors={"mach": 0.6, "alpha_deg": 0.0},
        reference=_ref(),
        flow=_flow(),
        axes=_axes(),
    )
    out.update(over)
    return out


def _question_ids(plan):
    return [q["id"] for q in plan["questions"]]


def _assert_all_cases_blocked(plan, qid):
    assert plan["questions"], plan["status"]
    assert any(q["id"] == qid and q.get("required", True) for q in plan["questions"])
    assert plan["cases"]
    for case in plan["cases"]:
        assert case["readiness"] == "needs_input", case
        assert case["readiness"] != "ready_for_review"
        assert qid in case["blocking_questions"], case["blocking_questions"]
        assert case["status"] == "NOT_RUN"
    assert SP.dry_run(plan)["ready_case_count"] == 0


def test_mesh_matrix_18_cases_sorted_dedup_and_deterministic():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, variants, _mesh = _env(td)
        kw = dict(
            goal={"name": "aero"}, inventory=inv, outputs=["CL", "CD"],
            reference=_ref(), flow=_flow(), axes=_axes(),
            mesh_variants=variants,
            factors={
                "mach": [0.8, 0.6, 0.6, 0.8],
                "alpha_deg": [2, -2, 0, 2],
                "mesh_variant_key": ["v3", "v1", "v2", "v1"],
            },
            out_dir=td / "study",
        )
        plan = SP.build_study_plan(**kw)
        assert plan["status"] == "ready_for_review", plan["questions"]
        assert plan["questions"] == []
        assert plan["case_count"] == 18 and len(plan["cases"]) == 18
        assert plan["study"]["factors"]["mach"]["values"] == [0.6, 0.8]
        assert plan["study"]["factors"]["alpha_deg"]["values"] == [-2.0, 0.0, 2.0]
        assert plan["study"]["factors"]["mesh_variant_key"]["values"] == ["v1", "v2", "v3"]

        idx = 0
        for mach in (0.6, 0.8):
            for alpha in (-2.0, 0.0, 2.0):
                for key, delta in (("v1", -2.0), ("v2", 0.0), ("v3", 2.0)):
                    idx += 1
                    case = plan["cases"][idx - 1]
                    assert case["case_id"] == f"case_{idx:04d}"
                    assert case["config_name"] == f"aero_case_{idx:04d}"
                    assert case["yaml_relpath"] == f"cases/aero_case_{idx:04d}.yaml"
                    assert case["conditions"] == {
                        "mach": mach, "alpha_deg": alpha,
                        "beta_deg": None, "spin": None,
                        "delta_deg": delta, "mesh_variant_key": key,
                    }
                    assert case["factors"] == {
                        "mach": mach, "alpha_deg": alpha,
                        "delta_deg": delta, "mesh_variant_key": key,
                    }
                    assert case["mesh_variant_key"] == key
                    assert case["variant"]["key"] == key
                    assert case["variant"]["delta_deg"] == delta
                    assert case["readiness"] == "ready_for_review"
                    assert case["blocking_questions"] == []
                    assert case["status"] == "NOT_RUN"
                    assert case["runtime"] == {
                        "executed": False, "reported": False,
                        "result_status": "NOT_RUN",
                    }
                    expected_roles = ["study_case",
                                      "control_anchor" if delta == 0.0 else "control_delta"]
                    assert case["roles"] == expected_roles
                    assert case["output_dir"] == str(
                        (td / "study" / "runs" / f"case_{idx:04d}").resolve())
        assert idx == 18

        # Same inputs -> same deterministic matrix/hash/id; no unsupported dims.
        plan2 = SP.build_study_plan(**copy.deepcopy(kw))
        assert plan2["plan_hash"] == plan["plan_hash"]
        assert plan2["plan_id"] == plan["plan_id"]
        assert plan2["cases"] == plan["cases"]
        assert SP.iter_cases(plan) == plan["cases"]
        assert SP.iter_cases(None) == []
        assert plan["case_count"] == len(plan["cases"]) == 18


def test_plan_hash_excludes_created_review_validation_and_review_defaults():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        plan = SP.build_study_plan(**_args(inv))
        assert plan["status"] == "ready_for_review"
        h = plan["plan_hash"]
        assert h == SP.compute_plan_hash(plan)
        assert len(h) == 64

        # Review defaults: never confirmed by generation.
        assert plan["review"] == {
            "confirmed": False, "confirmed_at": None,
            "confirmed_by": None, "confirmed_plan_hash": None,
        }
        # All outputs are NOT_RUN placeholders in a dry run.
        assert set(plan["outputs"]) == {"CL", "CD"}
        for entry in plan["outputs"].values():
            assert entry["status"] == "NOT_RUN"
            assert entry["reason"] == "dry_run_not_computed"
        for case in plan["cases"]:
            assert case["status"] == "NOT_RUN"
            assert case["runtime"]["executed"] is False
            assert case["runtime"]["reported"] is False
            assert case["runtime"]["result_status"] == "NOT_RUN"

        p2 = copy.deepcopy(plan)
        p2["created_at"] = "2099-01-01T00:00:00+00:00"
        p2["review"] = {"confirmed": True, "confirmed_by": "someone"}
        p2["validation"] = {"checked_at": "2099-01-01T00:00:00+00:00", "checks": []}
        p2["plan_hash"] = "changed-on-purpose"
        assert SP.compute_plan_hash(p2) == h
        p3 = copy.deepcopy(plan)
        p3["cases"][0]["conditions"]["mach"] = 9.9
        assert SP.compute_plan_hash(p3) != h
        p4 = copy.deepcopy(plan)
        p4["outputs"]["CL"]["status"] = "PASS"
        assert SP.compute_plan_hash(p4) != h

        rebuilt = SP.build_study_plan(**_args(inv))
        assert rebuilt["plan_hash"] == h and rebuilt["plan_id"] == plan["plan_id"]
        assert rebuilt["review"]["confirmed"] is False

        try:
            SP.compute_plan_hash(["not", "mapping"])  # type: ignore[arg-type]
        except ValueError:
            pass
        else:
            raise AssertionError("non-mapping plan must fail compute_plan_hash")


def test_missing_mach_alpha_blocks_cases_without_fake_zeros():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        plan = SP.build_study_plan(**_args(inv, factors={}))
        assert plan["status"] == "needs_input"
        qids = _question_ids(plan)
        assert "study.factor.mach.missing" in qids
        assert "study.factor.alpha_deg.missing" in qids
        for q in plan["questions"]:
            if q["id"] in ("study.factor.mach.missing",
                           "study.factor.alpha_deg.missing"):
                assert q["kind"] == "missing_factor" and q["required"] is True
        assert plan["case_count"] == len(plan["cases"]) == 1
        case = plan["cases"][0]
        assert case["conditions"]["mach"] is None
        assert case["conditions"]["alpha_deg"] is None
        assert case["readiness"] == "needs_input"
        assert "study.factor.mach.missing" in case["blocking_questions"]
        assert "study.factor.alpha_deg.missing" in case["blocking_questions"]
        assert plan["study"]["factors"]["mach"]["values"] == [None]
        assert plan["study"]["factors"]["alpha_deg"]["values"] == [None]
        assert SP.render_case_solver_config(plan, case) is None
        assert SP.render_case_yaml(plan, case) is None
        summary = SP.dry_run(plan)
        assert summary["needs_input"] is True
        assert summary["ready_case_count"] == 0
        assert {"study.factor.mach.missing",
                "study.factor.alpha_deg.missing"} <= {
                    q["id"] for q in summary["missing_inputs"]}

        # No inventory is also a required explicit input, not fabricated.
        p_nom = SP.build_study_plan(
            goal={"name": "n"}, inventory=None, outputs=["CL", "CD"],
            factors={"mach": 0.6, "alpha_deg": 0.0},
            reference=_ref(), flow=_flow(), axes=_axes())
        assert p_nom["status"] == "needs_input"
        assert "mesh_inventory.missing" in _question_ids(p_nom)
        assert p_nom["mesh_inventory"] is None and p_nom["zone_binding"] is None
        _assert_all_cases_blocked(p_nom, "mesh_inventory.missing")
        assert SP.render_case_solver_config(p_nom, p_nom["cases"][0]) is None
        checks = {c["id"]: c["status"] for c in p_nom["validation"]["checks"]}
        assert checks["mesh_inventory"] == "FAIL" and checks["zone_binding"] == "NOT_RUN"


def test_missing_or_invalid_reference_flow_never_fabricates_defaults():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        plan = SP.build_study_plan(
            goal={"name": "missing"}, inventory=inv, outputs=["CL", "CD"],
            factors={"mach": 0.6, "alpha_deg": 0.0})
        assert plan["status"] == "needs_input"
        qids = _question_ids(plan)
        expected = {
            "study.reference.S_ref_m2.missing",
            "study.reference.d_ref_m.missing",
            "study.flow.velocity_m_s.missing",
            "study.flow.density_kg_m3.missing",
        }
        assert expected <= set(qids)
        _assert_all_cases_blocked(plan, "study.reference.S_ref_m2.missing")
        case = plan["cases"][0]
        for qid in expected:
            assert qid in case["blocking_questions"]
        ref = plan["reference"]
        assert ref["S_ref_m2"] is None and ref["d_ref_m"] is None
        flow = plan["flow"]
        assert flow["velocity_m_s"] is None and flow["density_kg_m3"] is None
        assert flow["gauge_pressure_pa"] is None
        assert flow["operating_pressure_pa"] is None
        assert flow["static_temperature_k"] is None
        assert flow["altitude_m"] is None and flow["reynolds"] is None
        assert plan["axes"]["assumption_defaults"] is True
        assumptions = {a["id"]: a for a in plan["assumptions"]}
        assert "A4_unknown_conditions_null" in assumptions
        assert "A6_default_axes_pending_confirmation" in assumptions
        assert assumptions["A6_default_axes_pending_confirmation"]["needs_user_confirmation"] is True
        assert "A7_optional_flow_defaults" in assumptions
        assert assumptions["A7_optional_flow_defaults"]["needs_user_confirmation"] is True
        assert SP.render_case_solver_config(plan, case) is None
        assert SP.render_case_yaml(plan, case) is None
        for entry in plan["outputs"].values():
            assert entry["status"] == "NOT_RUN"

        # Invalid values stay null and become explicit questions, not defaults.
        bad = SP.build_study_plan(
            goal={"name": "bad"}, inventory=inv, outputs=["CL", "C_pitch"],
            factors={"mach": 0.6, "alpha_deg": 0.0},
            reference={"S_ref_m2": -1, "d_ref_m": "bad",
                       "moment_center": [0.0, 1.0]},
            flow={"velocity_m_s": 0, "density_kg_m3": float("nan")},
            axes=_axes())
        assert bad["status"] == "needs_input"
        assert bad["reference"]["S_ref_m2"] is None
        assert bad["reference"]["d_ref_m"] is None
        assert bad["reference"]["moment_center"] is None
        assert bad["flow"]["velocity_m_s"] is None
        assert bad["flow"]["density_kg_m3"] is None
        bad_qids = _question_ids(bad)
        for qid in ("study.reference.S_ref_m2.invalid",
                    "study.reference.d_ref_m.invalid",
                    "study.reference.moment_center.invalid",
                    "study.flow.velocity_m_s.invalid",
                    "study.flow.density_kg_m3.invalid"):
            assert qid in bad_qids, (qid, bad_qids)
        assert bad["cases"][0]["readiness"] == "needs_input"
        assert SP.render_case_solver_config(bad, bad["cases"][0]) is None


def test_optional_flow_values_omitted_not_defaulted_in_rendered_yaml():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        flow = {"velocity_m_s": 50.0, "density_kg_m3": 1.2}
        plan = SP.build_study_plan(
            goal={"name": "optional"}, inventory=inv, outputs=["CL", "CD"],
            factors={"mach": 0.6, "alpha_deg": 0.0},
            reference=_ref(), flow=flow, axes=_axes())
        assert plan["status"] == "ready_for_review", plan["questions"]
        assert plan["questions"] == []
        assert plan["flow"]["gauge_pressure_pa"] is None
        assert plan["flow"]["operating_pressure_pa"] is None
        assert plan["flow"]["static_temperature_k"] is None
        assumptions = {a["id"]: a for a in plan["assumptions"]}
        assert assumptions["A7_optional_flow_defaults"]["needs_user_confirmation"] is True
        case = plan["cases"][0]
        cfg = SP.render_case_solver_config(plan, case)
        assert cfg is not None
        far = cfg["boundary"]["boundaries"]["farfield"]
        assert "gauge_pressure" not in far and "temperature" not in far
        assert set(far) == {"type", "mach", "direction"}
        assert "fluid" not in cfg
        text = SP.render_case_yaml(plan, case).lower()
        for token in ("gauge_pressure", "temperature", "101325", "288.15", "298.15"):
            assert token not in text, (token, text)
        assert validate_config(SimulationConfig.from_dict(cfg)).ok


def test_unsupported_factors_do_not_expand_cases_and_values_stay_null():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        plan = SP.build_study_plan(**_args(
            inv,
            factors={
                "mach": [0.6, 0.8], "alpha_deg": [0, 2],
                "beta": [5, 10], "spin_rpm": [100], "roll_rate": [1, 2],
                "sideslip_deg": [3], "weird_factor": [7],
            },
        ))
        assert plan["status"] == "needs_input"
        # Only Mach x alpha x baseline choices: never expanded by beta/spin/rates.
        assert plan["case_count"] == len(plan["cases"]) == 4
        qids = _question_ids(plan)
        for key in ("beta_deg", "spin", "roll_rate", "weird_factor"):
            qid = f"study.factor.{key}.unsupported"
            assert qid in qids, (key, qids)
            _assert_all_cases_blocked(plan, qid)
        # sideslip_deg is an alias of beta_deg, so it is a duplicate alias conflict.
        assert "study.factor.beta_deg.duplicate_alias" in qids
        for case in plan["cases"]:
            assert case["readiness"] == "needs_input"
            assert case["conditions"]["beta_deg"] is None
            assert case["conditions"]["spin"] is None
            assert "roll_rate" not in case["conditions"]
            assert "beta_deg" not in case["factors"]
            assert case["status"] == "NOT_RUN"
            for qid in ("study.factor.beta_deg.unsupported",
                        "study.factor.spin.unsupported",
                        "study.factor.roll_rate.unsupported",
                        "study.factor.weird_factor.unsupported"):
                assert qid in case["blocking_questions"]
        unsupported = plan["study"]["unsupported_factors"]
        assert {"beta_deg", "spin", "roll_rate", "weird_factor"} <= set(unsupported)
        assert unsupported["beta_deg"]["requested_values"] == [5, 10]
        assert unsupported["beta_deg"]["supported"] is False
        assert unsupported["beta_deg"]["status"] == "NOT_RUN"
        assert unsupported["beta_deg"]["question_id"] == "study.factor.beta_deg.unsupported"
        assert unsupported["spin"]["requested_values"] == [100]
        assert unsupported["roll_rate"]["requested_values"] == [1, 2]
        assert unsupported["weird_factor"]["status"] == "NOT_RUN"
        unmodeled = plan["study"]["unmodeled_conditions"]
        assert unmodeled["beta_deg"]["status"] == "NOT_RUN"
        assert unmodeled["beta_deg"]["value"] is None
        assert unmodeled["beta_deg"]["supported"] is False
        assert unmodeled["spin"]["status"] == "NOT_RUN"
        assert unmodeled["spin"]["value"] is None
        assert plan["study"]["factors"]["beta_deg"]["supported"] is False
        assert plan["study"]["factors"]["beta_deg"]["requested_as"] == [5, 10]
        assert SP.render_case_solver_config(plan, plan["cases"][0]) is None
        summary = SP.dry_run(plan)
        assert summary["needs_input"] is True
        assert "beta_deg" in summary["unsupported_factors"]
        assert summary["ready_case_count"] == 0


def test_delta_only_expands_through_existing_declared_mesh_variants():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, variants, _mesh = _env(td)
        plan = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": 0.0,
                     "delta_deg": [2, 0, -2, 2]},
        ))
        assert plan["status"] == "ready_for_review", plan["questions"]
        assert plan["questions"] == []
        assert plan["case_count"] == 3
        got = [(c["conditions"]["mesh_variant_key"], c["conditions"]["delta_deg"],
                c["variant"]["mesh_file"], c["roles"])
               for c in plan["cases"]]
        assert got == [
            ("v1", -2.0, variants["v1"]["mesh_file"], ["study_case", "control_delta"]),
            ("v2", 0.0, variants["v2"]["mesh_file"], ["study_case", "control_anchor"]),
            ("v3", 2.0, variants["v3"]["mesh_file"], ["study_case", "control_delta"]),
        ]
        for case in plan["cases"]:
            cfg = SP.render_case_solver_config(plan, case)
            assert cfg["case_file"] == variants[case["mesh_variant_key"]]["mesh_file"]
            assert "delta_deg" not in cfg
            assert validate_config(SimulationConfig.from_dict(cfg)).ok

        # Without a declared variant for the requested delta -> blocked, no guess.
        missing = SP.build_study_plan(**_args(
            inv, mesh_variants={},
            factors={"mach": 0.6, "alpha_deg": 0.0, "delta_deg": 5}))
        assert missing["status"] == "needs_input"
        assert "study.variant.delta_deg.5.missing" in _question_ids(missing)
        q = next(q for q in missing["questions"]
                 if q["id"] == "study.variant.delta_deg.5.missing")
        assert q["kind"] == "missing_delta_variant" and q["candidates"] == []
        _assert_all_cases_blocked(missing, "study.variant.delta_deg.5.missing")
        assert missing["cases"][0]["conditions"]["mesh_variant_key"] is None
        assert missing["cases"][0]["variant"]["mesh_file"] is None
        assert SP.render_case_solver_config(missing, missing["cases"][0]) is None

        # Multiple variants declared for the same delta -> ambiguous question.
        amb_vars = {
            "b_delta": {"mesh_file": variants["v2"]["mesh_file"], "delta_deg": 1.0},
            "a_delta": {"mesh_file": variants["v3"]["mesh_file"], "delta_deg": 1.0},
        }
        ambiguous = SP.build_study_plan(**_args(
            inv, mesh_variants=amb_vars,
            factors={"mach": 0.6, "alpha_deg": 0.0, "delta_deg": 1}))
        assert ambiguous["status"] == "needs_input"
        qid = "study.variant.delta_deg.1.ambiguous"
        assert qid in _question_ids(ambiguous)
        q = next(q for q in ambiguous["questions"] if q["id"] == qid)
        assert q["kind"] == "ambiguous_delta_variant"
        assert q["candidates"] == ["a_delta", "b_delta"]
        _assert_all_cases_blocked(ambiguous, qid)


def test_variant_key_delta_errors_and_missing_variant_file_block():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, variants, _mesh = _env(td)
        variants["v_und"] = {"mesh_file": variants["v1"]["mesh_file"]}
        variants["bad_file"] = {"mesh_file": str(td / "missing.msh.h5"),
                                "delta_deg": 0.0}

        missing = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": 0.0, "mesh_variant_key": "nope"}))
        qid = "study.variant.nope.missing"
        assert qid in _question_ids(missing)
        q = next(q for q in missing["questions"] if q["id"] == qid)
        assert q["kind"] == "missing_mesh_variant"
        assert q["candidates"] == ["bad_file", "v1", "v2", "v3", "v_und"]
        _assert_all_cases_blocked(missing, qid)

        undeclared = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": 0.0,
                     "mesh_variant_key": "v_und", "delta_deg": 1.5}))
        qid_u = "study.variant.v_und.delta_undeclared"
        assert qid_u in _question_ids(undeclared)
        q_u = next(q for q in undeclared["questions"] if q["id"] == qid_u)
        assert q_u["kind"] == "variant_delta_undeclared"
        assert q_u["requested_delta_deg"] == 1.5
        _assert_all_cases_blocked(undeclared, qid_u)

        mismatch = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": 0.0,
                     "mesh_variant_key": "v1", "delta_deg": 2}))
        qid_m = "study.variant.v1.delta_mismatch"
        assert qid_m in _question_ids(mismatch)
        q_m = next(q for q in mismatch["questions"] if q["id"] == qid_m)
        assert q_m["kind"] == "variant_delta_mismatch"
        assert q_m["requested_delta_deg"] == 2.0
        assert q_m["declared_delta_deg"] == -2.0
        _assert_all_cases_blocked(mismatch, qid_m)
        assert mismatch["cases"][0]["variant"]["key"] == "v1"
        assert SP.render_case_solver_config(mismatch, mismatch["cases"][0]) is None

        missing_file = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": 0.0,
                     "mesh_variant_key": "bad_file"}))
        qid_f = "study.mesh_variants.bad_file.file_not_found"
        assert qid_f in _question_ids(missing_file)
        q_f = next(q for q in missing_file["questions"] if q["id"] == qid_f)
        assert q_f["kind"] == "mesh_file_not_found"
        assert q_f["variant"] == "bad_file"
        _assert_all_cases_blocked(missing_file, qid_f)
        assert missing_file["cases"][0]["variant"]["exists"] is False
        assert missing_file["cases"][0]["variant"]["sha256"] is None


def test_unknown_output_duplicate_factor_and_mixed_invalid_are_plan_blocks():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, _variants, _mesh = _env(td)

        # Unknown output token is a required plan-level question -> all blocked.
        unknown = SP.build_study_plan(**_args(inv, outputs=["CL", "mystery value"]))
        assert unknown["status"] == "needs_input"
        qid_out = "study.output.mystery_value.unsupported"
        assert qid_out in _question_ids(unknown)
        q_out = next(q for q in unknown["questions"] if q["id"] == qid_out)
        assert q_out["kind"] == "unsupported_output" and q_out["required"] is True
        _assert_all_cases_blocked(unknown, qid_out)
        assert unknown["outputs"]["CL"]["status"] == "NOT_RUN"
        assert unknown["outputs"]["mystery_value"] == {
            "id": "mystery_value", "requested_as": "mystery value",
            "owner": None, "unit": None, "needs": [],
            "status": "NOT_RUN", "reason": "unsupported_output",
        }
        assert unknown["goal"]["canonical_outputs"] == ["CL"]
        assert unknown["goal"]["requested_outputs"] == ["CL", "mystery value"]
        out_dir = td / "bundle_unknown"
        bundle = SP.write_study_bundle(unknown, out_dir)
        assert bundle["case_yaml_written"] == []
        assert bundle["skipped_cases"] == [c["case_id"] for c in unknown["cases"]]
        assert sorted(p.name for p in out_dir.iterdir()) == ["plan.json", "plan.md"]
        assert SP.render_case_solver_config(unknown, unknown["cases"][0]) is None
        assert SP.render_case_yaml(unknown, unknown["cases"][0]) is None

        # Duplicate factor alias is a plan-level conflict -> all cases blocked.
        dup = SP.build_study_plan(**_args(
            inv, factors={"mach": [0.6], "mach_number": [0.8], "alpha_deg": [0.0]}))
        assert dup["status"] == "needs_input"
        qid_dup = "study.factor.mach.duplicate_alias"
        assert qid_dup in _question_ids(dup)
        q_dup = next(q for q in dup["questions"] if q["id"] == qid_dup)
        assert q_dup["kind"] == "duplicate_factor_alias"
        assert q_dup["factor"] == "mach" and q_dup["required"] is True
        assert dup["cases"][0]["conditions"]["mach"] == 0.6
        _assert_all_cases_blocked(dup, qid_dup)
        assert SP.render_case_solver_config(dup, dup["cases"][0]) is None
        assert SP.render_case_yaml(dup, dup["cases"][0]) is None

        # Same value declared twice via canonical aliases is still a conflict.
        dup_same = SP.build_study_plan(**_args(
            inv, factors={"mach": [0.6], "mach_number": [0.6],
                          "alpha_deg": [0.0]}))
        assert dup_same["status"] == "needs_input"
        assert qid_dup in _question_ids(dup_same)
        _assert_all_cases_blocked(dup_same, qid_dup)
        assert SP.render_case_solver_config(dup_same, dup_same["cases"][0]) is None
        assert SP.render_case_yaml(dup_same, dup_same["cases"][0]) is None

        # Mixed valid + invalid value in one factor is a plan-level block.
        mixed = SP.build_study_plan(**_args(
            inv, factors={"mach": [0.6, "bad"], "alpha_deg": [0.0]}))
        assert mixed["status"] == "needs_input"
        qid_inv = "study.factor.mach.invalid_value"
        assert qid_inv in _question_ids(mixed)
        q_inv = next(q for q in mixed["questions"] if q["id"] == qid_inv)
        assert q_inv["kind"] == "invalid_factor_value"
        assert q_inv["values"] == ["bad"] and q_inv["required"] is True
        assert mixed["study"]["factors"]["mach"]["values"] == [0.6]
        assert mixed["case_count"] == 1
        assert mixed["cases"][0]["conditions"]["mach"] == 0.6
        _assert_all_cases_blocked(mixed, qid_inv)
        assert SP.render_case_solver_config(mixed, mixed["cases"][0]) is None
        assert SP.render_case_yaml(mixed, mixed["cases"][0]) is None


def test_derived_outputs_remain_not_run_but_do_not_block_ready_cases():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        outs = ["CL", "CD", "CY", "C_roll", "C_pitch", "C_yaw",
                "static_margin", "center_of_pressure", "neutral_point",
                "trim_deflection", "static_stability"]
        plan = SP.build_study_plan(**_args(
            inv, outputs=outs,
            factors={"mach": 0.6, "alpha_deg": 2.0},
            solver_setup={"model": "pressure-based",
                          "viscosity_model": "k-omega-sst",
                          "time": "steady", "energy": False,
                          "dimension": "2d", "mesh_mode": "manual",
                          "geometry_units": "mm"}))
        assert plan["status"] == "ready_for_review", plan["questions"]
        assert plan["questions"] == []
        assert plan["goal"]["canonical_outputs"] == outs
        assert set(plan["outputs"]) == set(outs)
        for cid in outs:
            entry = plan["outputs"][cid]
            assert entry["status"] == "NOT_RUN", (cid, entry)
            assert entry["reason"] == "dry_run_not_computed"
        case = plan["cases"][0]
        assert case["readiness"] == "ready_for_review"
        assert case["blocking_questions"] == []
        cfg = SP.render_case_solver_config(plan, case)
        assert cfg is not None
        text = SP.render_case_yaml(plan, case)
        assert text is not None
        for token in ("stability", "static_margin", "trim_deflection",
                      "center_of_pressure", "neutral_point", "static_stability",
                      "C_roll", "C_pitch", "C_yaw", "static_stability"):
            assert token.lower() not in text.lower(), token
        # Solver YAML only carries the original solver-relevant config.
        assert set(cfg["results"]) == {
            "forces", "moments", "moment_center", "reference"}
        assert validate_config(SimulationConfig.from_dict(cfg)).ok


def test_render_case_yaml_roles_direction_mach_moments_and_no_leak():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, mesh = _env(td)
        plan = SP.build_study_plan(
            goal={"name": "render"}, inventory=inv,
            outputs=["CL", "CD", "C_pitch", "static_margin", "trim_deflection"],
            factors={"mach": [0.75], "alpha_deg": [-3.5, 0.0, 2.0]},
            reference=_ref(), flow=_flow(), axes=_axes(),
            solver_setup={"model": "pressure-based",
                          "viscosity_model": "k-omega-sst", "time": "steady",
                          "energy": False, "dimension": "2d",
                          "mesh_mode": "manual", "geometry_units": "mm",
                          "stability": "must_not_leak"},
            solve={"max_iterations": 150,
                   "convergence": {"residuals": 1e-5}},
        )
        assert plan["status"] == "ready_for_review", plan["questions"]
        assert plan["questions"] == []
        assert [c["conditions"]["alpha_deg"] for c in plan["cases"]] == [-3.5, 0.0, 2.0]
        assert [c["conditions"]["mach"] for c in plan["cases"]] == [0.75] * 3
        forbidden_keys = {
            "stability", "static_margin", "trim", "trim_deflection", "formula",
            "review", "plan_hash", "plan_id", "validation", "assumptions",
            "delta_deg", "mesh_variant_key", "outputs", "conclusions",
        }

        def walk_keys(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield str(k)
                    yield from walk_keys(v)
            elif isinstance(obj, list):
                for v in obj:
                    yield from walk_keys(v)

        for case, alpha in zip(plan["cases"], (-3.5, 0.0, 2.0)):
            cfg = SP.render_case_solver_config(plan, case)
            assert cfg is not None
            assert not (set(walk_keys(cfg)) & forbidden_keys), set(walk_keys(cfg)) & forbidden_keys
            assert cfg["name"] == case["config_name"]
            assert cfg["case_file"] == str(mesh)
            assert cfg["dimension"] == "2d" and cfg["mesh_mode"] == "manual"
            assert cfg["geometry"] == {
                "file": "", "units": "mm", "reference_length": 0.5}
            assert cfg["report"] == {"auto": False, "format": "md"}
            assert cfg["output_dir"] == case["output_dir"]
            assert cfg["solve"] == {
                "max_iterations": 150, "convergence": {"residuals": 1e-5}}
            b = cfg["boundary"]["boundaries"]
            assert set(b) == {"farfield", "wall_a", "wall_b"}
            assert b["wall_a"] == {"type": "wall"}
            assert b["wall_b"] == {"type": "wall"}
            far = b["farfield"]
            assert far["type"] == "pressure-far-field"
            assert far["mach"] == 0.75
            assert far["gauge_pressure"] == 0.0 and far["temperature"] == 288.15
            rad = math.radians(alpha)
            assert far["direction"] == [math.cos(rad), math.sin(rad), 0.0]
            assert math.isclose(far["direction"][0] ** 2 + far["direction"][1] ** 2,
                                1.0, rel_tol=1e-12)
            res = cfg["results"]
            assert res["forces"] == ["wall_a", "wall_b"]
            assert res["moments"] == ["wall_a", "wall_b"]
            assert res["moment_center"] == [0.25, 0.0, 0.1]
            assert res["reference"] == {
                "area": 1.5, "length": 0.5, "velocity": 50.0, "density": 1.2,
                "lift_axis": "y", "drag_axis": "x", "moment_axis": "z",
            }
            assert cfg["fluid"] == {
                "model": "pressure-based", "viscosity_model": "k-omega-sst",
                "time": "steady", "energy": False,
                "operating_pressure": 101325.0, "temperature": 288.15,
            }
            text = SP.render_case_yaml(plan, case)
            assert isinstance(text, str) and text
            assert yaml.safe_load(text) == cfg
            lowered = text.lower()
            for token in ("stability", "static_margin", "trim_deflection",
                          "trim", "formula", "review", "plan_hash", "delta_deg",
                          "mesh_variant_key", "must_not_leak"):
                assert token not in lowered, (token, text)
            parsed = SimulationConfig.from_dict(yaml.safe_load(text))
            vr = validate_config(parsed)
            assert vr.ok, [(i.code, i.message) for i in vr.errors]
            assert validate_config(SimulationConfig.from_dict(cfg)).ok


def test_render_case_config_returns_none_for_blocked_or_forged_cases():
    with tempfile.TemporaryDirectory() as td:
        inv, variants, _mesh = _env(td)
        plan = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": 0.0, "mesh_variant_key": ["v1", "v2"]}))
        good = plan["cases"][0]
        assert SP.render_case_solver_config(plan, good) is not None
        assert SP.render_case_yaml(plan, good) is not None

        blocked = copy.deepcopy(good)
        blocked["readiness"] = "needs_input"
        assert SP.render_case_solver_config(plan, blocked) is None
        assert SP.render_case_yaml(plan, blocked) is None

        forged = copy.deepcopy(good)
        forged["blocking_questions"] = ["study.some.question"]
        assert SP.render_case_solver_config(plan, forged) is None
        assert SP.render_case_yaml(plan, forged) is None

        for cond in ({"mach": None}, {"alpha_deg": None}):
            missing_cond = copy.deepcopy(good)
            missing_cond["conditions"].update(cond)
            assert SP.render_case_solver_config(plan, missing_cond) is None

        no_mesh = copy.deepcopy(good)
        no_mesh["variant"]["mesh_file"] = None
        assert SP.render_case_solver_config(plan, no_mesh) is None

        for mutated_plan in (
            {**plan, "zone_binding": {"bindings": {}}},
            {**plan, "zone_binding": {"bindings": {"farfield": {"zones": ["f"]}}}},
            {**plan, "zone_binding": {"bindings": {"farfield": {"zones": ["f1", "f2"]},
                                                    "force_wall": {"zones": ["w"]}}}},
        ):
            assert SP.render_case_solver_config(mutated_plan, good) is None
        assert SP.render_case_solver_config(None, good) is None
        assert SP.render_case_solver_config(plan, None) is None


def test_write_study_bundle_only_writes_plan_and_ready_yaml_and_skips_others():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, variants, _mesh = _env(td)
        variants["bad_file"] = {"mesh_file": str(td / "missing.msh.h5"),
                                "delta_deg": 1.0}
        plan = SP.build_study_plan(**_args(
            inv, mesh_variants=variants,
            factors={"mach": 0.6, "alpha_deg": [0.0, 2.0],
                     "mesh_variant_key": ["v1", "bad_file"]}))
        assert plan["status"] == "needs_input"
        cases = plan["cases"]
        assert len(cases) == 4
        ready = [c for c in cases if c["readiness"] == "ready_for_review"]
        blocked = [c for c in cases if c["readiness"] == "needs_input"]
        assert [c["mesh_variant_key"] for c in ready] == ["v1", "v1"]
        assert [c["mesh_variant_key"] for c in blocked] == ["bad_file", "bad_file"]
        assert all("study.mesh_variants.bad_file.file_not_found"
                   in c["blocking_questions"] for c in blocked)

        out_dir = td / "bundle"
        result = SP.write_study_bundle(plan, out_dir)
        assert result["out_dir"] == str(out_dir.resolve())
        assert result["plan_hash"] == plan["plan_hash"]
        assert result["executed"] is False and result["report_written"] is False
        assert result["skipped_cases"] == [c["case_id"] for c in blocked]
        assert result["case_yaml_written"] == [
            str(out_dir / c["yaml_relpath"]) for c in ready]
        assert result["plan_json"] == str(out_dir / "plan.json")
        assert result["plan_md"] == str(out_dir / "plan.md")
        expected_files = {"plan.json", "plan.md"} | {
            c["yaml_relpath"] for c in ready}
        actual_files = {p.relative_to(out_dir).as_posix()
                        for p in out_dir.rglob("*") if p.is_file()}
        assert actual_files == expected_files, actual_files
        for c in blocked:
            assert not (out_dir / c["yaml_relpath"]).exists()
        assert json.loads((out_dir / "plan.json").read_text(encoding="utf-8")) == plan
        assert (out_dir / "plan.md").read_text(encoding="utf-8") == SP.render_plan_markdown(plan)
        for c in ready:
            yml = yaml.safe_load((out_dir / c["yaml_relpath"]).read_text(encoding="utf-8"))
            assert yml == SP.render_case_solver_config(plan, c)

        # All-blocked plans write only plan.json/plan.md and skip every case.
        bad = SP.build_study_plan(**_args(inv, factors={}))
        out_bad = td / "bundle_blocked"
        res_bad = SP.write_study_bundle(bad, out_bad)
        assert res_bad["case_yaml_written"] == []
        assert res_bad["skipped_cases"] == [c["case_id"] for c in bad["cases"]]
        assert sorted(p.relative_to(out_bad).as_posix()
                      for p in out_bad.rglob("*") if p.is_file()) == [
            "plan.json", "plan.md"]
        assert not (out_bad / "cases").exists()

        # write_yaml=False writes only plan.json/plan.md, no case files.
        ok = SP.build_study_plan(**_args(inv))
        out_noyaml = td / "bundle_noyaml"
        res_noyaml = SP.write_study_bundle(ok, out_noyaml, write_yaml=False)
        assert res_noyaml["case_yaml_written"] == []
        assert sorted(p.relative_to(out_noyaml).as_posix()
                      for p in out_noyaml.rglob("*") if p.is_file()) == [
            "plan.json", "plan.md"]
        assert not (out_noyaml / "cases").exists()


def test_dry_run_does_not_write_and_reports_counts_and_missing_inputs():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, _variants, mesh = _env(td)
        before = sorted(p.name for p in td.iterdir())
        args = dict(
            goal={"name": "dry"}, inventory=inv, outputs=["CL", "CD"],
            reference=_ref(), flow=_flow(), axes=_axes(),
            factors={"mach": [0.6, 0.8], "alpha_deg": [0.0, 2.0]},
            out_dir=td / "never_created",
        )
        plan = SP.build_study_plan(**args)
        summary = SP.dry_run(plan)
        assert summary["plan_id"] == plan["plan_id"]
        assert summary["plan_hash"] == plan["plan_hash"]
        assert summary["status"] == "ready_for_review"
        assert summary["case_count"] == 4
        assert summary["ready_case_count"] == 4
        assert summary["blocked_case_count"] == 0
        assert summary["needs_input"] is False
        assert summary["missing_inputs"] == []
        assert summary["unsupported_factors"] == {}
        assert set(summary["unmodeled_conditions"]) == {"beta_deg", "spin"}
        assert [c["case_id"] for c in summary["case_preview"]] == [
            c["case_id"] for c in plan["cases"]]
        assert summary["case_preview"][0]["conditions"]["mach"] == 0.6
        assert summary["case_preview"][0]["readiness"] == "ready_for_review"
        assert summary["case_preview"][0]["status"] == "NOT_RUN"
        assert summary["executed"] is False
        assert summary["solver_started"] is False
        assert summary["report_generated"] is False
        assert summary["artifacts_written"] is False

        # Building via dry_run(goal, ...) also writes nothing, including out_dir.
        summary2 = SP.dry_run(args.pop("goal"), **args)
        assert summary2["plan_hash"] == summary["plan_hash"]
        assert summary2["case_count"] == 4
        assert sorted(p.name for p in td.iterdir()) == before
        assert not (td / "never_created").exists()
        assert all(p.is_file() for p in td.iterdir())

        # Blocked plan lists only required missing inputs / actions.
        blocked = SP.build_study_plan(**_args(inv, factors={}))
        bsum = SP.dry_run(blocked)
        assert bsum["needs_input"] is True
        assert bsum["ready_case_count"] == 0
        assert bsum["blocked_case_count"] == 1
        assert {q["id"] for q in bsum["missing_inputs"]} >= {
            "study.factor.mach.missing", "study.factor.alpha_deg.missing"}
        assert all(q.get("required", True) for q in bsum["missing_inputs"])


def test_default_outputs_prompt_is_review_only_and_empty_outputs_default_cl_cd():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        for outputs in (None, []):
            kwargs = _args(inv, factors={"mach": 0.5, "alpha_deg": 0.0})
            if outputs is not None:
                kwargs["outputs"] = outputs
            else:
                kwargs["outputs"] = None
            plan = SP.build_study_plan(**kwargs)
            assert plan["status"] == "ready_for_review", plan["questions"]
            assert plan["goal"]["requested_outputs"] == ["CL", "CD"]
            assert plan["goal"]["canonical_outputs"] == ["CL", "CD"]
            assert set(plan["outputs"]) == {"CL", "CD"}
            for entry in plan["outputs"].values():
                assert entry["status"] == "NOT_RUN"
                assert entry["reason"] == "dry_run_not_computed"
            default_qs = [q for q in plan["questions"] if q["id"] == "goal.outputs.defaulted"]
            assert len(default_qs) == 1, plan["questions"]
            assert default_qs[0]["kind"] == "outputs_defaulted"
            assert default_qs[0]["required"] is False
            assert "默认" in default_qs[0]["prompt"]
            assert not any(q.get("required", True) for q in plan["questions"])
            assert plan["cases"][0]["readiness"] == "ready_for_review"
            assert plan["cases"][0]["blocking_questions"] == []
            assert SP.render_case_solver_config(plan, plan["cases"][0]) is not None
            summary = SP.dry_run(plan)
            assert summary["needs_input"] is False
            assert summary["missing_inputs"] == []
            md = SP.render_plan_markdown(plan)
            assert "goal.outputs.defaulted" in md
            assert "默认请求 CL 与 CD" in md


def test_moment_center_required_only_for_moment_outputs_and_axes_questions():
    with tempfile.TemporaryDirectory() as td:
        inv, _variants, _mesh = _env(td)
        no_center_ref = {"S_ref_m2": 1.5, "d_ref_m": 0.5}
        axes_only = _args(
            inv, outputs=["CL", "CD"], reference=no_center_ref,
            factors={"mach": 0.6, "alpha_deg": 0.0})
        force_plan = SP.build_study_plan(**axes_only)
        assert force_plan["status"] == "ready_for_review", force_plan["questions"]
        assert not any("moment_center" in qid for qid in _question_ids(force_plan))
        cfg_force = SP.render_case_solver_config(force_plan, force_plan["cases"][0])
        assert "moments" not in cfg_force["results"]
        assert "moment_center" not in cfg_force["results"]

        moment_plan = SP.build_study_plan(**{
            **axes_only, "outputs": ["CL", "C_pitch", "static_margin"]})
        assert moment_plan["status"] == "needs_input"
        qid = "study.reference.moment_center.missing"
        assert qid in _question_ids(moment_plan)
        q = next(q for q in moment_plan["questions"] if q["id"] == qid)
        assert q["kind"] == "missing_reference"
        assert q["field"] == "reference.moment_center"
        _assert_all_cases_blocked(moment_plan, qid)
        assert moment_plan["reference"]["moment_center"] is None
        assert SP.render_case_solver_config(moment_plan, moment_plan["cases"][0]) is None

        # Supplying a real center unlocks the derived outputs as NOT_RUN plan.
        with_center = SP.build_study_plan(**{
            **axes_only, "outputs": ["CL", "C_pitch", "static_margin"],
            "reference": _ref()})
        assert with_center["status"] == "ready_for_review", with_center["questions"]
        cfg = SP.render_case_solver_config(with_center, with_center["cases"][0])
        assert cfg["results"]["moments"] == ["wall_a", "wall_b"]
        assert cfg["results"]["moment_center"] == [0.25, 0.0, 0.1]
        assert validate_config(SimulationConfig.from_dict(cfg)).ok

        # Explicit axes remove the default-axis confirmation assumption.
        no_axes = SP.build_study_plan(**{
            k: v for k, v in axes_only.items() if k != "axes"})
        assert no_axes["axes"]["assumption_defaults"] is True
        assert any(a["id"] == "A6_default_axes_pending_confirmation"
                   and a["needs_user_confirmation"] is True
                   for a in no_axes["assumptions"])
        explicit_plan = SP.build_study_plan(**axes_only)
        assert explicit_plan["axes"]["assumption_defaults"] is False
        assert not any(a["id"] == "A6_default_axes_pending_confirmation"
                       for a in explicit_plan["assumptions"])

        bad_axes = SP.build_study_plan(**{**axes_only, "axes": {"lift_axis": "w"}})
        assert bad_axes["status"] == "needs_input"
        assert "study.axes.lift_axis.invalid" in _question_ids(bad_axes)
        qa = next(q for q in bad_axes["questions"]
                  if q["id"] == "study.axes.lift_axis.invalid")
        assert qa["kind"] == "invalid_axis" and qa["required"] is True
        assert bad_axes["axes"]["lift_axis"] == "y"  # normalized diagnostic fallback


def test_role_overlap_and_explicit_bindings_override_in_study_plan():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        mesh = td / "one.msh.h5"
        mesh.write_bytes(b"one-wall")
        inv = MC.MeshInventory.from_dict({
            "mesh": {"file": str(mesh)},
            "zones": [{"name": "both_zone", "type": "wall"},
                      {"name": "other_wall", "type": "wall"}],
            "bindings": {"farfield": "both_zone", "force_wall": ["other_wall"]},
        })
        overlap = SP.build_study_plan(**_args(
            inv, bindings={"farfield": "both_zone",
                           "force_wall": ["both_zone"]}))
        assert overlap["status"] == "needs_input"
        qid = "zone_binding.role_overlap"
        assert qid in _question_ids(overlap)
        q = next(q for q in overlap["questions"] if q["id"] == qid)
        assert q["kind"] == "role_overlap" and q["candidates"] == ["both_zone"]
        assert q["required"] is True
        _assert_all_cases_blocked(overlap, qid)
        checks = {c["id"]: c["status"] for c in overlap["validation"]["checks"]}
        assert checks["zone_binding"] == "FAIL"
        assert SP.render_case_solver_config(overlap, overlap["cases"][0]) is None
        assert SP.render_case_yaml(overlap, overlap["cases"][0]) is None

        # Explicit plan bindings override manifest bindings without overlap.
        override = SP.build_study_plan(**_args(
            inv, bindings={"farfield": "both_zone",
                           "force_wall": ["other_wall"]}))
        assert override["status"] == "ready_for_review", override["questions"]
        cfg = SP.render_case_solver_config(override, override["cases"][0])
        assert cfg is not None
        assert set(cfg["boundary"]["boundaries"]) == {"both_zone", "other_wall"}
        assert cfg["results"]["forces"] == ["other_wall"]
        assert validate_config(SimulationConfig.from_dict(cfg)).ok


def test_study_plan_layer_imports_are_pure_and_work_without_report_or_solver():
    for rel in ("cfdautopipe/mesh_contract.py", "cfdautopipe/study_plan.py"):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
                imports.extend(a.name for a in node.names)
        for mod in imports:
            low = str(mod).lower()
            assert not low.startswith((
                "cfdautopipe.service", "cfdautopipe.solve",
                "cfdautopipe.report", "cfdautopipe.report_hook",
                "cfdautopipe.results_json", "ansys", "fluent",
            )), (rel, mod)
        if rel.endswith("study_plan.py"):
            from_cfd = {m for m in imports if str(m).startswith("cfdautopipe")}
            assert from_cfd == {"cfdautopipe.mesh_contract"}, from_cfd

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inv, variants, _mesh = _env(td)
        blocked_modules = {
            "cfdautopipe.report": None, "cfdautopipe.report_hook": None,
            "cfdautopipe.service": None, "cfdautopipe.service.solve": None,
            "cfdautopipe.results_json": None,
        }
        with mock.patch.dict(sys.modules, blocked_modules):
            plan = SP.build_study_plan(**_args(
                inv, mesh_variants=variants,
                factors={"mach": 0.6, "alpha_deg": [0.0, 2.0],
                         "mesh_variant_key": ["v1", "v2"]},
                outputs=["CL", "CD", "static_margin"]))
            dry = SP.dry_run(plan)
            bundle = SP.write_study_bundle(plan, td / "bundle")
            cfg_dict = SP.render_case_solver_config(plan, plan["cases"][0])
            yaml_text = SP.render_case_yaml(plan, plan["cases"][0])
        assert dry["ready_case_count"] == 4 and dry["case_count"] == 4
        assert bundle["executed"] is False and bundle["report_written"] is False
        assert len(bundle["case_yaml_written"]) == 4
        assert cfg_dict and yaml_text
        assert validate_config(SimulationConfig.from_dict(yaml.safe_load(yaml_text))).ok
        files = {p.relative_to(td / "bundle").as_posix()
                 for p in (td / "bundle").rglob("*") if p.is_file()}
        assert "plan.json" in files and "plan.md" in files
        assert all(f.startswith("cases/") or f in ("plan.json", "plan.md")
                   for f in files)
        assert not any(tok in f.lower() for f in files
                       for tok in ("report", "result", "solver", "log"))


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all study-plan tests passed ({len(fns)})")
