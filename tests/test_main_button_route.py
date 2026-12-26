"""A1: a geometry-only run must not silently take the Workbench path.

- default: a structured ``need_mesh_route`` result (two real routes);
- ``auto_mesh=True``: run the mesh chain first, then solve;
- facet geometry: a readable facet message.

Run: python tests/test_main_button_route.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.service.mesh as M
import cfdautopipe.service.solve as S
from cfdautopipe.config import SimulationConfig


def _cfg(out, geo="part.step"):
    return SimulationConfig.from_dict({
        "name": "r", "output_dir": str(out),
        "geometry": {"file": str(Path(out) / geo), "units": "mm"},
        "mesh": {"engine": "auto"}})


def _patch(obj, name, val):
    old = getattr(obj, name)
    setattr(obj, name, val)
    return old, name, old


def _approval(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="test", source="user_conversation")


def test_geometry_only_returns_route_hint():
    with tempfile.TemporaryDirectory() as td:
        Path(td, "part.step").write_text("solid\n", encoding="utf-8")
        cfg = _cfg(td)
        rep = S.execute(cfg, approval=_approval(cfg), auto_mesh=False)
        assert rep["success"] is False
        assert rep["status"] == "need_mesh_route"
        assert "网格决策链" in rep["message"] and "全链条" in rep["message"]


def test_auto_mesh_runs_chain_then_solves():
    calls = {"mesh": 0, "plan": 0}

    def fake_chain(cfg, **kw):
        calls["mesh"] += 1
        case = Path(cfg.output_dir) / f"{cfg.name}.cas.h5"
        case.write_text("x", encoding="utf-8")
        return {"success": True, "files": [str(case)], "message": "ok"}

    def fake_plan(cfg, **kw):
        calls["plan"] += 1
        return {"success": True, "name": cfg.name, "message": "solved",
                "files": []}

    with tempfile.TemporaryDirectory() as td:
        Path(td, "part.step").write_text("solid\n", encoding="utf-8")
        saved_chain = M.run_mesh_chain
        saved_plan = S.run_fluent_plan
        M.run_mesh_chain = fake_chain
        S.run_fluent_plan = fake_plan
        try:
            cfg = _cfg(td)
            rep = S.execute(cfg, approval=_approval(cfg), auto_mesh=True,
                            auto_report=False)
        finally:
            M.run_mesh_chain = saved_chain
            S.run_fluent_plan = saved_plan
    assert calls["mesh"] == 1 and calls["plan"] == 1, calls
    assert rep["success"] is True, rep


def test_facet_geometry_message():
    with tempfile.TemporaryDirectory() as td:
        Path(td, "part.stl").write_text("solid\n", encoding="utf-8")
        cfg = _cfg(td, "part.stl")
        rep = S.execute(cfg, approval=_approval(cfg), auto_mesh=True,
                        auto_report=False)
        assert rep["status"] == "facet_geometry"
        assert "面片" in rep["message"]


if __name__ == "__main__":
    test_geometry_only_returns_route_hint()
    test_auto_mesh_runs_chain_then_solves()
    test_facet_geometry_message()
    print("all main-button route tests passed")
