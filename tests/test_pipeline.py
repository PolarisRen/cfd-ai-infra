"""Tests for config loading and journal generation (no ANSYS required)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import ConfigError, load_sim
from cfdautopipe.drivers.fluent import build_journal
from cfdautopipe.results import ResultsExtractor

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "pipe_flow.yaml"


def test_load_example_config():
    cfg = load_sim(EXAMPLE)
    assert cfg.name == "pipe_flow_steady"
    assert cfg.fluid.viscosity_model == "k-omega-sst"
    assert cfg.solve.max_iterations == 500
    assert "inlet" in cfg.boundary.boundaries
    assert cfg.output_dir  # resolved absolute path


def test_error_hierarchy():
    from cfdautopipe import errors
    from cfdautopipe.config import ConfigError
    from cfdautopipe.drivers.fluent import FluentDriverError

    assert issubclass(ConfigError, errors.CfdPipeError)
    assert issubclass(FluentDriverError, errors.DriverError)
    assert issubclass(errors.DriverError, errors.CfdPipeError)
    assert issubclass(errors.MeshError, errors.CfdPipeError)

    e = ConfigError("bad yaml", hint="check the file")
    assert e.code == "config"
    assert e.to_dict() == {"success": False, "message": "bad yaml",
                           "error": "config", "hint": "check the file"}
    assert errors.as_report(ValueError("boom")) == {
        "success": False, "message": "boom", "error": "ValueError"}
    assert errors.as_report(ConfigError("x"))["error"] == "config"


def test_toolreport_status_mapping():
    from cfdautopipe import tools
    from cfdautopipe.errors import (CfdPipeError, NeedInstallError,
                                    NeedLicenseError, NeedRefineError)

    assert tools._ok(1)["status"] == "ok"
    assert tools._err(ValueError("boom"))["status"] == "error"
    assert tools._err(CfdPipeError("x"))["status"] == "error"
    assert tools._err(NeedInstallError("no ansys"))["status"] == "need_install"
    assert tools._err(NeedLicenseError("no license"))["status"] == "need_license"
    assert tools._err(NeedRefineError("poor"))["status"] == "need_refine"
    # CfdPipeError.hint becomes next_hint
    rep = tools._err(NeedLicenseError("no license", hint="check license server"))
    assert rep["next_hint"] == "check license server"


def test_run_tool_need_license_status():
    """A license failure must surface status=need_license + a next_hint."""
    from cfdautopipe import tools
    from cfdautopipe.errors import NeedLicenseError

    def _fake_license_tool(sess):
        raise NeedLicenseError("ANSYS license unavailable",
                               hint="确认许可服务可达并已授权")

    tools.TOOLS["_fake_license"] = _fake_license_tool
    try:
        results = tools.apply_plan(None, [{"tool": "_fake_license", "args": {}}])
    finally:
        tools.TOOLS.pop("_fake_license", None)
    rep = results[0]
    assert rep["ok"] is False
    assert rep["status"] == "need_license"
    assert rep["next_hint"]

    # a plain exception still falls back to status="error"
    rep2 = tools.run_tool(lambda **kw: (_ for _ in ()).throw(ValueError("x")))
    assert rep2["status"] == "error"
    rep3 = tools.run_tool(_fake_license_tool, sess=None)
    assert rep3["status"] == "need_license" and rep3["next_hint"]


def test_missing_name_raises():
    import tempfile
    import textwrap

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as fh:
        fh.write("geometry:\n  file: foo.step\n")
        path = fh.name
    try:
        try:
            load_sim(path)
            assert False, "expected ConfigError"
        except ConfigError:
            pass
    finally:
        Path(path).unlink(missing_ok=True)


def test_journal_contains_key_sections():
    cfg = load_sim(EXAMPLE)
    journal = build_journal(cfg)
    # Only the verified, stable TUI subset is emitted as active commands.
    assert "file/read-case" in journal
    assert "solve/iterate 500" in journal
    assert "file/write-case-data" in journal
    # 8b-2: wired physics settings are now executable TUI lines (shared map)
    assert "/define/models/viscous/" in journal
    # §13: the solver type is now applied by PyFluent (no longer NOT-EXECUTED)
    assert "// solver:" in journal and "APPLIED-BY-PYFLUENT" in journal
    # genuinely unimplemented settings stay explicitly marked, never faked
    from cfdautopipe.config import SimulationConfig

    cfg_rad = SimulationConfig.from_dict({
        "name": "j", "output_dir": ".",
        "fluid": {"radiation": True, "radiation_model": "p1"}})
    assert "NOT-EXECUTED" in build_journal(cfg_rad)
    assert "inlet" in journal


def test_results_report_without_ansys(tmp_path=None):
    """ResultsExtractor should still produce a summary file with no ANSYS/pyfluent."""
    import tempfile

    cfg = load_sim(EXAMPLE)
    with tempfile.TemporaryDirectory() as td:
        cfg.output_dir = td
        report = ResultsExtractor(cfg).extract(
            {"success": True, "message": "mock solve", "residuals": {"continuity": 1e-6}}
        )
        assert report.success is True
        assert (Path(td) / "pipe_flow_steady_summary.txt").is_file()
        assert (Path(td) / "pipe_flow_steady_residuals.json").is_file()


def test_results_report_failure():
    import tempfile

    cfg = load_sim(EXAMPLE)
    with tempfile.TemporaryDirectory() as td:
        cfg.output_dir = td
        report = ResultsExtractor(cfg).extract({"success": False, "message": "boom"})
        assert report.success is False


def test_config_roundtrip_complete():
    """to_config_dict -> from_dict must preserve the key settings."""
    from cfdautopipe.config import SimulationConfig
    from cfdautopipe.service import to_config_dict

    data = {
        "name": "rt", "dimension": "2d", "mesh_mode": "manual",
        "case_file": "x.cas.h5",
        "geometry": {"file": "m.scdoc", "units": "mm"},
        "mesh": {"engine": "fluent-meshing", "method": "poly",
                 "target_size": 5.0, "bl_walls": ["wall"],
                 "refinements": [{"region": "r1", "target_size": 1.0}]},
        "fluid": {"model": "pressure-based", "viscosity_model": "k-omega-sst",
                  "time": "steady", "temperature": 283.24,
                  "operating_pressure": 0.0, "gravity_enabled": True,
                  "gravity": [0.0, -9.81, 0.0], "acoustics_fwh": True},
        "boundary": {"boundaries": {"inlet": {"type": "velocity-inlet",
                                              "magnitude": 10.0}}},
        "solve": {"max_iterations": 50, "monitors": ["lift", "drag"],
                  "convergence": {"residuals": 1e-5}, "restart_file": "p.dat"},
        "results": {"fields": ["pressure"], "export_formats": ["csv"],
                    "save_format": "h5",
                    "forces": ["airfoil_upper"],
                    "pressure_plane": {"enabled": True, "plane": "xy",
                                       "position": 0.0}},
        "output_dir": "out",
    }
    sim = SimulationConfig.from_dict(data)
    clone = SimulationConfig.from_dict(to_config_dict(sim))
    assert clone.dimension == "2d"
    assert clone.mesh_mode == "manual"
    assert clone.case_file == "x.cas.h5"
    assert clone.mesh.bl_walls == ["wall"]
    assert clone.fluid.operating_pressure == 0.0
    assert clone.fluid.gravity == [0.0, -9.81, 0.0]
    assert clone.solve.monitors == ["lift", "drag"]
    assert clone.solve.convergence.get("residuals") == 1e-5
    assert clone.solve.restart_file == "p.dat"
    assert clone.results.save_format == "h5"
    assert clone.results.pressure_plane.get("plane") == "xy"
    assert clone.boundary.boundaries["inlet"]["magnitude"] == 10.0


def test_fluent_mesh_missing_geometry():
    """Watertight wrapper must fail fast (no ANSYS launch) on bad input."""
    from cfdautopipe import fluent_mesh

    rep = fluent_mesh.mesh_geometry("does_not_exist.scdocx", "out.msh")
    assert rep["success"] is False
    assert rep["files"] == []


def test_run_mesh_dispatch_without_geometry():
    import os
    import tempfile

    from cfdautopipe.config import SimulationConfig
    from cfdautopipe import service, history

    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            cfg = SimulationConfig.from_dict(
                {"name": "m", "geometry": {"file": ""},
                 "mesh": {"engine": "auto"}, "output_dir": td})
            assert service.run_fluent_mesh(cfg)["success"] is False
            assert service.run_fluent_mesh(cfg)["engine_used"] == "fluent-meshing"
            assert service.run_prime_mesh(cfg)["engine_used"] == "ansys-meshing"
            rep = service.run_mesh(cfg, on_progress=lambda *a: None)
            assert rep["success"] is False
            assert "engine_used" in rep
            # run_mesh persists a workflow JSON + a history line (paths/metrics)
            assert rep.get("workflow_json") and Path(rep["workflow_json"]).is_file()
            recs = history.read_records()
            assert recs and recs[-1]["name"] == "m"
            assert recs[-1]["kind"] == "mesh"
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)


def test_run_mesh_chain_missing_geometry():
    import os
    import tempfile

    from cfdautopipe.config import SimulationConfig
    from cfdautopipe import service, history

    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            cfg = SimulationConfig.from_dict(
                {"name": "c", "geometry": {"file": "nope.scdoc"},
                 "output_dir": td})
            rep = service.run_mesh_chain(cfg)
            assert rep["success"] is False
            assert rep.get("workflow_json")
            assert rep.get("history")
            rec = history.read_records()[-1]
            assert rec["kind"] == "mesh_chain"
            assert rec["files"] == []
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)


def test_run_batch_summary_offline():
    """run_batch must aggregate verdicts + write a summary (no ANSYS needed)."""
    import os
    import tempfile

    from cfdautopipe.config import SimulationConfig
    from cfdautopipe import service, history

    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            base = SimulationConfig.from_dict(
                {"name": "b", "geometry": {"file": ""}, "output_dir": td})
            geoms = [str(Path(td) / "a.scdoc"), str(Path(td) / "b.step")]
            s = service.run_batch(geoms, base, output_dir=str(Path(td) / "batch"))
            assert s["total"] == 2
            assert s["accept"] == 0 and s["refine"] == 0 and s["fail"] == 2
            assert Path(s["summary_file"]).is_file()
            assert "next_hint" in s
            for r in s["results"]:
                assert {"geometry", "name", "verdict", "cells", "rounds"} <= set(r)
            # each item appended its own history record (aggregatable by hash)
            h = history.geometry_hash(geoms[0], "mm")
            assert len(history.find_by_hash(
                h, path=os.environ["CFDAUTOPIPE_HISTORY"])) == 1
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)


def test_geometry_hash_content_based():
    """Same content at different paths -> same hash; one byte -> different."""
    import tempfile

    from cfdautopipe import history

    with tempfile.TemporaryDirectory() as td:
        a = Path(td) / "a.scdoc"
        b = Path(td) / "sub" / "b.scdoc"
        b.parent.mkdir()
        data = b"CFD-GEOMETRY-BYTES" * 1000
        a.write_bytes(data)
        b.write_bytes(data)
        ha, hb = history.geometry_hash(str(a)), history.geometry_hash(str(b))
        assert ha == hb
        assert ha.startswith("sha256:")
        b.write_bytes(data[:-1] + b"X")
        assert history.geometry_hash(str(a)) != history.geometry_hash(str(b))


def test_geometry_hash_large_file_and_legacy():
    import tempfile

    from cfdautopipe import history

    with tempfile.TemporaryDirectory() as td:
        big = Path(td) / "big.stl"
        big.write_bytes(b"0" * (3 * 1024 * 1024))
        h1 = history.geometry_hash(str(big))
        assert h1.startswith("sha256:")
        big.write_bytes(b"0" * (3 * 1024 * 1024 + 1))   # size changes
        assert history.geometry_hash(str(big)) != h1

        assert history.is_legacy_hash("0123456789abcdef") is True
        assert history.is_legacy_hash(h1) is False
        assert history.is_legacy_hash("abc") is False    # not 16-hex

        p = str(Path(td) / "h.jsonl")
        history.append_record({"hash": "0123456789abcdef",
                               "final_verdict": "accept"}, path=p)
        history.append_record({"hash": h1, "final_verdict": "accept"}, path=p)
        recs = history.read_records(path=p)
        assert len(recs) == 2
        assert recs[0].get("legacy") is True
        assert recs[1].get("legacy") is None
        assert len(history.find_by_hash(h1, path=p)) == 1
        assert history.find_by_hash("0123456789abcdef", path=p) == []


def test_history_append_find_verdicts():
    import tempfile

    from cfdautopipe import history

    with tempfile.TemporaryDirectory() as td:
        p = str(Path(td) / "h.jsonl")
        history.append_record({"hash": "abc", "final_verdict": "accept",
                               "name": "n"}, path=p)
        history.append_record({"hash": "abc", "final_verdict": "refine",
                               "name": "n"}, path=p)
        history.append_record({"hash": "xyz", "final_verdict": "accept",
                               "name": "m"}, path=p)
        assert len(history.read_records(path=p)) == 3
        assert len(history.find_by_hash("abc", path=p)) == 2
        assert history.list_verdicts(path=p) == {"accept": 2, "refine": 1}


ZONES = ["origin-airfoil_upper", "origin-airfoil_lower", "origin-farfield",
         "origin-sym-1", "origin-sym-2"]


def test_recommend_sizing_pure():
    from cfdautopipe.mesh_advisor import recommend_sizing

    rec = recommend_sizing([45000.0, 60000.0, 100.0], ZONES,
                           length=1000.0, domain_length=45000.0,
                           speed=50.0, target_y_plus=1.0, level="medium",
                           body_name_expr="*airfoil*")
    assert rec["success"], rec
    assert rec["target_size"] > 0
    assert rec["boundary_layers"] >= 3
    assert rec["first_height"] and rec["first_height"] > 0
    plan = rec["sizing_plan"]
    assert plan["body"]["zones"] == ["origin-airfoil_upper",
                                     "origin-airfoil_lower"]
    assert plan["domain"]["max_size"] == 450.0      # 45000 / 100
    assert plan["domain"]["auto"] is False


def test_recommend_sizing_bad_name_expr():
    from cfdautopipe.mesh_advisor import recommend_sizing

    rec = recommend_sizing([10.0, 10.0, 1.0], ["wall", "farfield"],
                           length=1.0, body_name_expr="*nonexistent*")
    assert rec["success"] is False
    assert "matched no face zone" in rec["message"]


def test_recommend_sizing_needs_length():
    from cfdautopipe.mesh_advisor import recommend_sizing

    rec = recommend_sizing()
    assert rec["success"] is False
    assert rec["target_size"] is None


def test_mesh_quality_report_parses_log():
    import tempfile

    from cfdautopipe.mesh_advisor import mesh_quality_report

    log = ("component1-fluid  75  0  0.238518  38850\n"
           "The mesh has a minimum Orthogonal Quality of:  0.24\n"
           "38850 cells were created\n")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mesh.log"
        p.write_text(log, encoding="utf-8")
        rep = mesh_quality_report(log_file=str(p), target_size=20.0)
    assert rep["success"], rep
    assert rep["verdict"] == "accept"
    assert rep["metrics"]["min_orthogonal_quality"] > 0.1
    assert rep["metrics"]["cells"] == 38850


def test_quality_verdicts():
    from cfdautopipe.mesh_advisor import _judge, _parse_quality

    assert _judge({"min_orthogonal_quality": 0.3,
                   "max_skewness": 0.5}, 0.02)["verdict"] == "accept"
    refine = _judge({"min_orthogonal_quality": 0.07, "max_skewness": 0.5}, 0.02)
    assert refine["verdict"] == "refine"
    assert refine["next_target_size"] < 0.02
    assert _judge({"min_orthogonal_quality": 0.005}, 0.02)["verdict"] == "fail"

    text = ("Mesh Quality:\nMinimum Orthogonal Quality =  1.31809e-02\n"
            "Maximum Cell Equivolume Skewness =  9.86819e-01\n"
            "Maximum Aspect Ratio =  7.51536e+01\n"
            "25548 cells,     1 cell zone\n")
    m = _parse_quality(text)
    assert abs(m["min_orthogonal_quality"] - 1.31809e-2) < 1e-9
    assert abs(m["max_skewness"] - 0.986819) < 1e-9
    assert m["cells"] == 25548


def test_quality_parser_fluent_legacy_mesh_size_table():
    """Solver readback of a legacy .msh prints a numeric Mesh Size table.

    It must not be mistaken for the meshing volume-quality table (whose last
    two columns are quality/cells), and the real Fluent cell/face/node totals
    should be reported.
    """
    from cfdautopipe.mesh_advisor import _parse_quality

    text = (
        "    6272 triangular wall faces, zone  2, binary.\n"
        "   20349 tetrahedral cells, zone  1, binary.\n"
        "\nMesh Size\n\n"
        "Level    Cells    Faces    Nodes   Partitions\n"
        "    0    20349    43834     5055            1\n"
        "\n"
        "Mesh Quality:\n"
        "Minimum Orthogonal Quality =  3.74784e-03\n"
        "Maximum Cell Equivolume Skewness =  9.96252e-01\n"
        "Maximum Aspect Ratio =  4.30294e+01\n"
    )
    m = _parse_quality(text)
    assert m["cells"] == 20349, m
    assert m["faces"] == 43834, m
    assert m["nodes"] == 5055, m
    assert "cells_below_quality" not in m, m
    assert abs(m["min_orthogonal_quality"] - 3.74784e-3) < 1e-9
    assert abs(m["max_skewness"] - 0.996252) < 1e-9
    assert abs(m["max_aspect_ratio"] - 43.0294) < 1e-6


def test_evaluate_mesh_missing_file():
    from cfdautopipe.mesh_advisor import evaluate_quality

    rep = evaluate_quality("does_not_exist.msh")
    assert rep["success"] is False
    assert rep["verdict"] == "fail"


def test_resolve_case_prefers_h5_variants():
    """resolve_case must find .cas.h5/.msh.h5 produced by 2025 R1 meshing."""
    import tempfile

    from cfdautopipe.config import SimulationConfig
    from cfdautopipe.service import resolve_case

    cfg = SimulationConfig.from_dict(
        {"name": "job", "geometry": {"file": ""}, "output_dir": ""})
    with tempfile.TemporaryDirectory() as td:
        cfg.output_dir = td
        assert resolve_case(cfg) is None
        (Path(td) / "job.msh.h5").write_bytes(b"x")
        assert resolve_case(cfg).name == "job.msh.h5"
        (Path(td) / "job.cas.h5").write_bytes(b"x")
        assert resolve_case(cfg).name == "job.cas.h5"  # case preferred over mesh


def test_fluent_mesh_real_geometry_slow(tmp_path=None):
    """Opt-in slow test: run the watertight workflow on real CAD -> .msh.

    Launches Fluent Meshing and needs a license (~2 min, 2025 R1 verified on
    ``tests/test_case/airfoil.scdoc``). Skipped unless ``CFDAUTOPIPE_SLOW=1``.
    """
    import os
    import tempfile

    if os.environ.get("CFDAUTOPIPE_SLOW", "").lower() not in ("1", "true", "yes"):
        print("slow test skipped (set CFDAUTOPIPE_SLOW=1 to run)")
        return

    from cfdautopipe import fluent_mesh

    if not fluent_mesh.available():
        print("slow test skipped (ansys-fluent-core unavailable)")
        return
    geo = Path(__file__).resolve().parent / "test_case" / "airfoil.scdoc"
    if not geo.is_file():
        print(f"slow test skipped (geometry missing: {geo})")
        return

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "airfoil_slow.msh"
        rep = fluent_mesh.mesh_geometry(str(geo), str(out), method="poly",
                                        processor_count=2)
        assert rep["success"], rep
        assert rep["files"], rep
        mesh = Path(rep["files"][0])
        assert mesh.is_file()
        assert mesh.stat().st_size > 0
        assert ".msh" in mesh.name
        # case hand-off for the solver stage (HDF5 on 2025 R1)
        cases = [Path(f) for f in rep["files"][1:]]
        assert cases, f"no case produced: {rep}"
        assert cases[0].is_file()
        assert ".cas" in cases[0].name












def test_parse_residuals():
    from cfdautopipe import tools

    header = ("  iter  continuity  x-velocity  y-velocity  z-velocity"
              "      energy           k     epsilon     time/iter")
    lines = [
        header,
        "     1  1.0000e+00  1.7719e-04  1.6737e-04  1.3394e-04"
        "  1.2834e-05  7.6792e-01  7.2380e-01  0:00:55   19",
        "     2  5.8661e-01  7.5496e-05  6.9553e-05  6.9376e-05"
        "  1.2938e-05  7.5811e-01  7.0302e-01  0:00:51   18",
    ]
    s = tools._parse_residuals(lines)
    assert s["continuity"] == [1.0, 0.58661]
    assert s["x-velocity"] == [1.7719e-04, 7.5496e-05]
    assert "time/iter" not in s
    # a repeated header must not duplicate values
    s2 = tools._parse_residuals(lines + [header, lines[2]])
    assert len(s2["continuity"]) == 3


if __name__ == "__main__":
    test_load_example_config()
    test_error_hierarchy()
    test_toolreport_status_mapping()
    test_run_tool_need_license_status()
    test_missing_name_raises()
    test_journal_contains_key_sections()
    test_results_report_without_ansys()
    test_results_report_failure()
    test_config_roundtrip_complete()
    test_fluent_mesh_missing_geometry()
    test_run_mesh_dispatch_without_geometry()
    test_history_append_find_verdicts()
    test_geometry_hash_content_based()
    test_geometry_hash_large_file_and_legacy()
    test_run_batch_summary_offline()
    test_run_mesh_chain_missing_geometry()
    test_resolve_case_prefers_h5_variants()
    test_recommend_sizing_pure()
    test_recommend_sizing_bad_name_expr()
    test_recommend_sizing_needs_length()
    test_quality_verdicts()
    test_quality_parser_fluent_legacy_mesh_size_table()
    test_mesh_quality_report_parses_log()
    test_evaluate_mesh_missing_file()
    test_fluent_mesh_real_geometry_slow()
    test_parse_residuals()
    print("all tests passed")
