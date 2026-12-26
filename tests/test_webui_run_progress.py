"""Pure tests for run progress event parsing."""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.run_progress import latest_progress, progress_label


def test_empty_is_preparing():
    s = latest_progress([])
    assert s["phase"] == "准备" and s["done"] is None
    assert progress_label(s) == "准备"


def test_status_maps_mesh_and_solve():
    assert latest_progress([{"event": "status", "message": "生成网格（pzm）"}])["phase"] == "网格"
    assert latest_progress([{"event": "status", "message": "Fluent 求解中"}])["phase"] == "求解"
    assert latest_progress([{"event": "status", "message": "生成报告"}])["phase"] == "报告"


def test_progress_sets_percent_and_keeps_phase():
    s = latest_progress([
        {"event": "status", "message": "Fluent 求解中"},
        {"event": "progress", "done": 150, "total": 1500},
    ])
    assert s["phase"] == "求解" and s["done"] == 150 and s["total"] == 1500
    assert abs(s["percent"] - 10.0) < 1e-9
    assert progress_label(s) == "求解 · 150/1500"


def test_mesh_stage_maps_to_label():
    s = latest_progress([{"event": "progress", "done": 2, "total": 8,
                          "stage": "surface"}])
    assert s["phase"] == "网格" and s["stage_label"] == "表面网格"
    assert progress_label(s) == "网格 · 表面网格 2/8"


def test_progress_total_zero_has_no_percent():
    s = latest_progress([{"event": "progress", "done": 3, "total": 0}])
    assert s["percent"] is None


def test_service_writes_progress_and_status_events():
    from cfdautopipe import run_approval as RA
    from cfdautopipe.config import SimulationConfig
    from cfdautopipe.service import solve

    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "demo", "output_dir": td})
        approval = RA.create_approval(
            cfg, approved_by="test", source="user_conversation")
        orig = solve._execute_impl

        def fake(cfg, **kwargs):
            kwargs["on_status"]("Fluent 求解中")
            kwargs["on_progress"](5, 10)
            return {"success": True}

        solve._execute_impl = fake
        try:
            solve.execute(cfg, approval=approval)
        finally:
            solve._execute_impl = orig
        events = [json.loads(x) for x in
                  (Path(td) / "demo.events.jsonl").read_text(encoding="utf-8").splitlines()]
        assert any(e.get("event") == "status" and "Fluent" in e.get("message", "")
                   for e in events)
        assert any(e.get("event") == "progress" and e.get("done") == 5
                   and e.get("total") == 10 for e in events)


if __name__ == "__main__":
    test_empty_is_preparing()
    test_status_maps_mesh_and_solve()
    test_progress_sets_percent_and_keeps_phase()
    test_mesh_stage_maps_to_label()
    test_progress_total_zero_has_no_percent()
    test_service_writes_progress_and_status_events()
    print("all run-progress checks passed (6)")
