"""Tests for Fluent Meshing task severity (critical vs optional).

Run: python tests/test_fluent_mesh_severity.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_mesh as fm


class _Task:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.Arguments = self

    def set_state(self, _state) -> None:
        if self.fail:
            raise RuntimeError("set_state boom")

    def Execute(self) -> None:
        if self.fail:
            raise RuntimeError("execute boom")


class _Workflow:
    def __init__(self, tasks) -> None:
        self.TaskObject = tasks


class _Meshing:
    def __init__(self, tasks) -> None:
        self.workflow = _Workflow(tasks)


def test_execute_critical_raises():
    m = _Meshing({"T": _Task(fail=True)})
    try:
        fm._execute(m, "T", severity="critical")
        assert False, "critical failure must raise"
    except RuntimeError:
        pass
    # a missing critical task also aborts
    try:
        fm._execute(m, "missing", severity="critical")
        assert False, "missing critical task must raise"
    except RuntimeError:
        pass


def test_execute_optional_warns():
    m = _Meshing({"T": _Task(fail=True)})
    warns: list = []
    ok = fm._execute(m, "T", severity="optional", warnings=warns)
    assert ok is False and warns
    ok2 = fm._execute(m, "missing", severity="optional", warnings=warns)
    assert ok2 is False and len(warns) >= 2


def test_execute_success():
    m = _Meshing({"T": _Task(fail=False)})
    warns: list = []
    assert fm._execute(m, "T", severity="critical", warnings=warns) is True
    assert warns == []


def test_add_local_sizing_zone_mismatch_is_critical():
    m = _Meshing({"Add Local Sizing": _Task(fail=True)})
    warns: list = []
    try:
        fm._add_local_sizing(m, 1.0, zones=["airfoil"], warnings=warns)
        assert False, "zone-scoped local sizing failure must raise"
    except RuntimeError:
        pass


def test_add_local_sizing_curvature_optional():
    m = _Meshing({"Add Local Sizing": _Task(fail=True)})
    warns: list = []
    out = fm._add_local_sizing(m, 1.0, zones=None, warnings=warns)
    assert out == "" and warns


def test_add_local_sizing_zone_success():
    m = _Meshing({"Add Local Sizing": _Task(fail=False)})
    warns: list = []
    out = fm._add_local_sizing(m, 1.0, zones=["airfoil"], warnings=warns)
    assert out == "face size" and warns == []


class _RecordingTask:
    def __init__(self) -> None:
        self.Arguments = self
        self.states = []
        self.children = 0

    def set_state(self, state) -> None:
        self.states.append(dict(state))

    def AddChildAndUpdate(self, DeferUpdate=False) -> None:
        assert DeferUpdate is False
        self.children += 1


def test_multiple_refinements_each_add_child_with_exact_state():
    task = _RecordingTask()
    m = _Meshing({"Add Local Sizing": task})
    warns: list = []
    out = fm._add_local_sizings(
        m,
        [{"region": "te", "name": "refine_1", "size": 2.0,
          "zones": ["airfoil_te"], "growth_rate": 1.2},
         {"region": "le", "name": "refine_2", "size": 1.0,
          "zones": ["airfoil_le"], "growth_rate": 1.1}],
        warnings=warns)
    assert out == "refine_1,refine_2"
    assert task.children == 2
    assert task.states[0]["BOIExecution"] == "Face Size"
    assert task.states[0]["BOIFaceLabelList"] == ["airfoil_te"]
    assert task.states[0]["BOISize"] == 2.0
    assert task.states[1]["BOIFaceLabelList"] == ["airfoil_le"]
    assert task.states[1]["BOISize"] == 1.0
    assert len(warns) == 2  # per-region growth_rate is not silently dropped


def test_warnings_accumulate_with_task_names():
    """V3: several optional failures must accumulate (append), each named."""
    m = _Meshing({"A": _Task(fail=True), "B": _Task(fail=True)})
    warns: list = []
    fm._execute(m, "A", severity="optional", warnings=warns)
    fm._execute(m, "B", severity="optional", warnings=warns)
    assert len(warns) == 2
    assert any(w.startswith("A") for w in warns)
    assert any(w.startswith("B") for w in warns)
    assert all("boom" in w for w in warns)   # readable error, not a traceback


def test_critical_raise_still_exits_session():
    """V2: a critical raise must not leak the Fluent session (finally: exit)."""
    import tempfile

    from cfdautopipe import pyfluent_compat as pc

    class _WF:
        @staticmethod
        def InitializeWorkflow(**_kw):
            raise RuntimeError("init boom")

    class _Sess:
        def __init__(self) -> None:
            self.exited = False
            self.transcript = self
            self.workflow = _WF()

        def register_callback(self, _cb) -> None:
            pass

        def start(self) -> None:
            pass

        def exit(self) -> None:
            self.exited = True

    sess = _Sess()
    orig_launch, orig_awp = pc.launch_fluent, fm._ensure_awp_root
    pc.launch_fluent = lambda *a, **k: sess
    fm._ensure_awp_root = lambda: None
    try:
        with tempfile.TemporaryDirectory() as td:
            g = Path(td) / "g.step"
            g.write_text("solid\n", encoding="utf-8")
            rep = fm.mesh_geometry(str(g), str(Path(td) / "o.msh"),
                                   str(Path(td) / "o.cas"))
            assert rep["success"] is False
            assert "warnings" in rep          # V2: warnings survive a failure
            assert sess.exited is True        # session reclaimed on the raise
    finally:
        pc.launch_fluent, fm._ensure_awp_root = orig_launch, orig_awp


def test_import_geometry_call_path():
    """Regression: import_geometry must use the severity kwarg (no `required=`)."""
    import tempfile

    from cfdautopipe import pyfluent_compat as pc

    class _Task:
        def __init__(self) -> None:
            self.Arguments = self

        def set_state(self, _state) -> None:
            pass

        def Execute(self) -> None:
            pass

    class _WF:
        TaskObject = {fm._T_IMPORT: _Task()}

        @staticmethod
        def InitializeWorkflow(**_kw):
            pass

    class _Sess:
        """Session whose zone list is emitted by ``list()`` (async-style)."""

        def __init__(self) -> None:
            self.exited = False
            self._cb = None
            self.workflow = _WF()
            self.tui = type("T", (), {"boundary": type("B", (), {"manage": self})()})()

        @property
        def transcript(self):
            return self

        def register_callback(self, cb):
            self._cb = cb
            return cb

        def start(self) -> None:
            for line in ("x-coordinate: min = 0.0, max = 1.0",
                         "y-coordinate: min = -0.5, max = 0.5",
                         "z-coordinate: min = 0.0, max = 0.1"):
                self._cb(line)

        def list(self) -> None:            # tui.boundary.manage.list()
            self._cb("  1  airfoil  wall  10  20  30")

        def execute_tui(self, *_a) -> None:
            pass

        def exit(self) -> None:
            self.exited = True

    sess = _Sess()
    orig_launch, orig_awp = pc.launch_fluent, fm._ensure_awp_root
    pc.launch_fluent = lambda *a, **k: sess
    fm._ensure_awp_root = lambda: None
    try:
        with tempfile.TemporaryDirectory() as td:
            g = Path(td) / "g.step"
            g.write_text("solid\n", encoding="utf-8")
            rep = fm.import_geometry(str(g))
            assert rep["success"] is True, rep.get("message")
            assert rep["face_zones"] == ["airfoil"]
            assert rep["dims"]
            assert sess.exited is True
    finally:
        pc.launch_fluent, fm._ensure_awp_root = orig_launch, orig_awp


def test_read_face_zones_slices_only_new_output():
    """Item-7 secondary check: re-read the live zone list without stale lines."""
    transcript = ["  9  stale  wall  1  2  3"]     # pre-existing output

    class _List:
        def list(self):
            transcript.append("  1  airfoil_upper  wall  10  20  0")
            transcript.append("  2  origin-sym-1  symmetry  3  4  0")

    class _M:
        tui = type("T", (), {"boundary": type("B", (), {"manage": _List()})()})()

    assert fm._read_face_zones(_M(), transcript) == ["airfoil_upper", "origin-sym-1"]


def test_read_face_zones_failure_returns_empty():
    class _Boom:
        def list(self):
            raise RuntimeError("no boundary/manage")

    class _M:
        tui = type("T", (), {"boundary": type("B", (), {"manage": _Boom()})()})()

    assert fm._read_face_zones(_M(), []) == []


def test_validate_sizing_zones():
    final = ["origin-airfoil_upper", "airfoil_lower", "farfield"]
    # import-only name survived -> ok
    assert fm._validate_sizing_zones(["origin-airfoil_upper"], final) == []
    # substring match against the final list -> ok
    assert fm._validate_sizing_zones(["airfoil_lower"], final) == []
    # genuinely absent -> reported (caller raises)
    assert fm._validate_sizing_zones(["no_such_zone"], final) == ["no_such_zone"]


class _ListCmd:
    """Fake ``tui.boundary.manage`` whose output arrives after N calls."""

    def __init__(self, transcript, rows=None, after=1, output=None):
        self.transcript = transcript
        self.rows = rows or []
        self.after = after
        self.output = output
        self.calls = 0

    def list(self):
        self.calls += 1
        if self.calls >= self.after:
            if self.output is not None:
                self.transcript.append(self.output)
            else:
                self.transcript.extend(self.rows)


def _mesh_with_list(cmd):
    tui = type("T", (), {"boundary": type("B", (), {"manage": cmd})()})()
    return type("M", (), {"tui": tui})()


def test_wait_face_zones_delayed_delivery():
    """Rows land only on the resend (async chunk): must wait, not parse empty."""
    transcript = []
    cmd = _ListCmd(transcript, rows=["  1  origin-airfoil_upper  geometry  61  61  0"],
                   after=2)
    zones, kind = fm._wait_face_zones(_mesh_with_list(cmd), transcript,
                                      timeout=2.0, resend_at=0.1)
    assert zones == ["origin-airfoil_upper"] and kind == "ok"
    assert cmd.calls >= 2          # the resend fired


def test_wait_face_zones_no_output():
    cmd = _ListCmd([], after=999)   # never produces anything
    zones, kind = fm._wait_face_zones(_mesh_with_list(cmd), [],
                                      timeout=0.3, resend_at=0.1)
    assert zones == [] and kind == "no_output"


def test_wait_face_zones_unparseable():
    transcript = []
    cmd = _ListCmd(transcript, output="some output that is not a zone table")
    zones, kind = fm._wait_face_zones(_mesh_with_list(cmd), transcript,
                                      timeout=0.3, resend_at=0.1)
    assert zones == [] and kind == "unparseable"


def test_import_geometry_no_zone_output_is_loud():
    """P0/P1: a missing zone list must fail with a stage+kind, not silently."""
    import tempfile

    from cfdautopipe import pyfluent_compat as pc

    class _Task:
        Arguments = None

        def __init__(self):
            self.Arguments = self

        def set_state(self, _s):
            pass

        def Execute(self):
            pass

    class _WF:
        TaskObject = {fm._T_IMPORT: _Task()}

        @staticmethod
        def InitializeWorkflow(**_kw):
            pass

    class _Sess:
        def __init__(self):
            self.workflow = _WF()
            self.tui = _mesh_with_list(_ListCmd([], after=999)).tui
            self._cb = None

        @property
        def transcript(self):
            return self

        def register_callback(self, cb):
            self._cb = cb

        def start(self):
            pass

        def execute_tui(self, *_a):
            pass

        def exit(self):
            pass

    sess = _Sess()
    orig = (pc.launch_fluent, fm._ensure_awp_root,
            fm._ZONE_LIST_TIMEOUT_S, fm._ZONE_LIST_RESEND_AT_S)
    pc.launch_fluent = lambda *a, **k: sess
    fm._ensure_awp_root = lambda: None
    fm._ZONE_LIST_TIMEOUT_S = 0.3
    fm._ZONE_LIST_RESEND_AT_S = 0.1
    try:
        with tempfile.TemporaryDirectory() as td:
            g = Path(td) / "g.step"
            g.write_text("solid\n", encoding="utf-8")
            rep = fm.import_geometry(str(g))
        assert rep["success"] is False
        assert rep["failure_stage"] == "read_face_zones"
        assert rep["failure_kind"] == "no_output"
        assert "no face-zone list output" in rep["message"]
    finally:
        (pc.launch_fluent, fm._ensure_awp_root,
         fm._ZONE_LIST_TIMEOUT_S, fm._ZONE_LIST_RESEND_AT_S) = orig


def test_batch_counts_accept_with_warnings_as_success():
    """V1: accept_with_warnings must land on the success side of the batch."""
    import os
    import tempfile

    from cfdautopipe import service
    from cfdautopipe.service import mesh as mesh_svc
    from cfdautopipe.config import SimulationConfig

    def fake_chain(_cfg, on_progress=None, **_kw):
        return {
            "success": True, "final_verdict": "accept_with_warnings",
            "rounds": [{"round": 1, "target_size": 1.0,
                        "evaluate": {"verdict": "accept",
                                     "metrics": {"cells": 10}}}],
            "files": [], "warnings": ["Update Regions: boom"], "message": "ok",
        }

    orig = mesh_svc.run_mesh_chain
    mesh_svc.run_mesh_chain = fake_chain
    try:
        with tempfile.TemporaryDirectory() as td:
            os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
            try:
                base = SimulationConfig.from_dict(
                    {"name": "b", "geometry": {"file": ""}, "output_dir": td})
                geoms = [str(Path(td) / "a.step"), str(Path(td) / "b.step")]
                s = service.run_batch(geoms, base,
                                      output_dir=str(Path(td) / "batch"))
                assert s["total"] == 2
                assert s["accept"] == 2 and s["accept_with_warnings"] == 2
                assert s["refine"] == 0 and s["fail"] == 0
                assert s["accept"] + s["refine"] + s["fail"] == s["total"]
            finally:
                os.environ.pop("CFDAUTOPIPE_HISTORY", None)
    finally:
        mesh_svc.run_mesh_chain = orig


if __name__ == "__main__":
    test_execute_critical_raises()
    test_execute_optional_warns()
    test_execute_success()
    test_add_local_sizing_zone_mismatch_is_critical()
    test_add_local_sizing_curvature_optional()
    test_add_local_sizing_zone_success()
    test_multiple_refinements_each_add_child_with_exact_state()
    test_warnings_accumulate_with_task_names()
    test_critical_raise_still_exits_session()
    test_import_geometry_call_path()
    test_read_face_zones_slices_only_new_output()
    test_read_face_zones_failure_returns_empty()
    test_validate_sizing_zones()
    test_wait_face_zones_delayed_delivery()
    test_wait_face_zones_no_output()
    test_wait_face_zones_unparseable()
    test_import_geometry_no_zone_output_is_loud()
    test_batch_counts_accept_with_warnings_as_success()
    print("all fluent_mesh severity tests passed")
