"""A3: per-step results stream live; launch status is emitted before the wait.

Run: python tests/test_a3_step_stream.py
"""
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.service.solve as S
import cfdautopipe.tools as tools
from cfdautopipe.config import SimulationConfig


def _cfg(out):
    case = Path(out) / "c.cas.h5"
    case.write_text("x", encoding="utf-8")
    # Pin C (③ B案): a case with no YAML boundaries must declare it explicitly.
    return SimulationConfig.from_dict({
        "name": "c", "output_dir": str(out), "case_file": str(case),
        "boundary": {"use_case_bcs": True},
        "solve": {"max_iterations": 5}})


def test_execute_forwards_callbacks():
    captured = {}

    def fake_plan(cfg, on_progress=None, pause_event=None, on_step=None,
                  on_status=None, **kwargs):
        captured["step"] = on_step
        captured["status"] = on_status
        captured["approval"] = kwargs.get("approval")
        captured["token"] = kwargs.get("_verified_token")
        return {"success": True, "name": cfg.name, "message": "ok", "files": []}

    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="test", source="user_conversation")
        old = S.run_fluent_plan
        S.run_fluent_plan = fake_plan
        try:
            S.execute(cfg, approval=approval, on_step=lambda s, r: None,
                      on_status=lambda t: None, auto_report=False)
        finally:
            S.run_fluent_plan = old
    assert callable(captured["step"]) and callable(captured["status"])
    assert captured["approval"]["approval_id"] == approval["approval_id"]
    assert captured["token"] is not None


def test_run_fluent_plan_streams_status_and_steps():
    statuses = []
    steps = []

    class _CB:
        def register_callback(self, cb):
            return 1

        def start(self):
            pass

        def stop(self):
            pass

        def unregister_callback(self, cb):
            pass

    class _Sess:
        def __init__(self):
            self.transcript = _CB()

        def exit(self):
            pass

    def fake_apply(sess, plan, **kw):
        cb = kw.get("on_step")
        res = [{"step": {"tool": "iterate"}, "ok": True,
                "data": {"residuals": {"continuity": [1.0]},
                         "converged": True, "residual_source": "transcript"}}]
        if cb:
            cb({"tool": "iterate"}, res[0])
        return res

    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="test", source="user_conversation")
        old_launch = S.launch_fluent
        old_apply = tools.apply_plan
        old_close = None
        try:
            from cfdautopipe import procguard

            old_close = procguard.GUARD.close
            procguard.GUARD.close = lambda s: None
            S.launch_fluent = lambda *a, **k: _Sess()
            tools.apply_plan = fake_apply
            rep = S.run_fluent_plan(cfg, approval=approval,
                                    on_step=lambda s, r: steps.append(s),
                                    on_status=statuses.append)
        finally:
            S.launch_fluent = old_launch
            tools.apply_plan = old_apply
            if old_close is not None:
                procguard.GUARD.close = old_close
    assert rep.get("success") is True, rep
    assert any("启动 Fluent" in s for s in statuses), statuses
    assert steps and steps[0].get("tool") == "iterate", steps


if __name__ == "__main__":
    test_execute_forwards_callbacks()
    test_run_fluent_plan_streams_status_and_steps()
    print("all A3 step-stream tests passed")
