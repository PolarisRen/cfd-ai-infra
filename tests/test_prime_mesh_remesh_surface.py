"""Offline locks for the opt-in ``remesh_surface`` route in prime_mesh.

Run: .venv\\Scripts\\python.exe tests\\test_prime_mesh_remesh_surface.py
No Prime launch, no Fluent, no file writes outside a temp dir.
"""
import inspect
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.prime_mesh as pm


class _R:
    def __init__(self, ec=0):
        self.error_code = ec


def test_remesh_surface_is_opt_in():
    sig = inspect.signature(pm.mesh_geometry)
    assert "remesh_surface" in sig.parameters
    assert sig.parameters["remesh_surface"].default is False


def test_remesh_helper_calls_face_zonelets_and_handles_errors():
    seen = {}

    class _S:
        def remesh_face_zonelets(self, **k):
            seen.update(k)
            return _R(0)

    class _P:
        SurferParams = staticmethod(lambda **k: {"params": k})

        def Surfer(self, model):
            return _S()

    class _Part:
        id = 2

    r = pm._remesh_face_zonelets_with_timeout(
        _P(), None, _Part(), [7, 8], 0.012, timeout=2.0)
    assert getattr(r, "error_code", None) == 0
    assert seen["part_id"] == 2
    assert list(seen["face_zonelets"]) == [7, 8]
    assert list(seen["edge_zonelets"]) == []
    assert seen["params"]["params"]["constant_size"] == 0.012

    class _Bad(_P):
        def Surfer(self, model):
            class _S2:
                def remesh_face_zonelets(self, **k):
                    raise RuntimeError("boom")
            return _S2()

    assert pm._remesh_face_zonelets_with_timeout(
        _Bad(), None, _Part(), [7], 0.012, timeout=2.0) is None

    class _Slow(_P):
        def Surfer(self, model):
            class _S3:
                def remesh_face_zonelets(self, **k):
                    time.sleep(0.4)
                    return _R(0)
            return _S3()

    assert pm._remesh_face_zonelets_with_timeout(
        _Slow(), None, _Part(), [7], 0.012, timeout=0.05) is pm._TIMEOUT


def _fake_prime(record):
    """Minimal fake PyPrimeMesh exercising mesh_geometry end-to-end."""
    mod = types.ModuleType("ansys.meshing.prime")

    class LengthUnit:
        M = types.SimpleNamespace(name="M")
        MM = types.SimpleNamespace(name="MM")
        CM = types.SimpleNamespace(name="CM")
        UM = types.SimpleNamespace(name="UM")
        IN = types.SimpleNamespace(name="IN")
        FT = types.SimpleNamespace(name="FT")

    class CellQualityMeasure:
        SKEWNESS = 0
        ASPECTRATIO = 1
        INVERSEORTHOGONAL = 2

    class VolumeFillType:
        TET = 0

    class Params:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class Part:
        id = 2
        name = "closed_cylinder"

        def __init__(self, zonelets=(11,)):
            self._zonelets = list(zonelets)

        def get_summary(self, params):
            return types.SimpleNamespace(
                n_topo_faces=0, n_face_zonelets=len(self._zonelets),
                n_cells=1, n_prism_cells=0)

        def get_topo_faces(self):
            return []

        def get_face_zonelets(self):
            return list(self._zonelets)

        def get_labels(self):
            return []

    class Model:
        def __init__(self):
            self.parts = [Part()]

    class Surfer:
        def __init__(self, model):
            self.model = model

        def mesh_topo_faces(self, **kw):
            record.append(("topo", kw))
            return _R(0)

        def remesh_face_zonelets(self, **kw):
            record.append(("remesh", kw))
            return _R(0)

    class FileIO:
        def __init__(self, model):
            self.model = model

        def import_cad(self, path, params):
            record.append(("import", params.length_unit.name))
            return _R(0)

        def export_fluent_meshing_mesh(self, path, params):
            record.append(("export", params.cff_format))
            Path(path).write_bytes(b"fake-msh")
            return _R(0)

    class AutoMesh:
        def __init__(self, model):
            self.model = model

        def mesh(self, part_id, automesh_params):
            record.append(("automesh", automesh_params.max_size))
            return _R(0)

    class VolumeSearch:
        def __init__(self, model):
            self.model = model

        def get_volume_quality_summary(self, params):
            return types.SimpleNamespace(
                error_code=0,
                quality_results_part=[types.SimpleNamespace(
                    measure_name="Skewness", quality_limit=0.9,
                    n_found=0, min_quality=0.0, max_quality=0.5)])

    class Ps:
        def __init__(self):
            self.model = Model()

    class Ctx:
        def __enter__(self):
            return Ps()

        def __exit__(self, *a):
            return False

    mod.LengthUnit = LengthUnit
    mod.CellQualityMeasure = CellQualityMeasure
    mod.VolumeFillType = VolumeFillType
    mod.ImportCadParams = Params
    mod.PartSummaryParams = Params
    mod.PartSummaryResults = types.SimpleNamespace
    mod.SurferParams = Params
    mod.Surfer = Surfer
    mod.FileIO = FileIO
    mod.AutoMesh = AutoMesh
    mod.AutoMeshParams = Params
    mod.PrismParams = Params
    mod.TetParams = Params
    mod.VolumeSearch = VolumeSearch
    mod.VolumeQualitySummaryParams = Params
    mod.ExportFluentMeshingMeshParams = Params
    mod.NamePatternParams = Params
    mod.launch_prime = lambda **kw: Ctx()

    cfgmod = types.ModuleType("ansys.meshing.prime.internals.config")
    cfgmod.ConnectionType = types.SimpleNamespace(GRPC_INSECURE="grpc")
    internals = types.ModuleType("ansys.meshing.prime.internals")
    internals.config = cfgmod
    return mod, internals, cfgmod


def _run(record, flag):
    mod, internals, cfgmod = _fake_prime(record)
    ansys_mod = types.ModuleType("ansys")
    meshing_mod = types.ModuleType("ansys.meshing")
    ansys_mod.meshing = meshing_mod
    meshing_mod.prime = mod
    mod.internals = internals
    internals.config = cfgmod
    keys = ("ansys", "ansys.meshing", "ansys.meshing.prime",
            "ansys.meshing.prime.internals",
            "ansys.meshing.prime.internals.config")
    fake = {"ansys": ansys_mod, "ansys.meshing": meshing_mod,
            "ansys.meshing.prime": mod,
            "ansys.meshing.prime.internals": internals,
            "ansys.meshing.prime.internals.config": cfgmod}
    saved = {k: sys.modules.get(k) for k in keys}
    sys.modules.update(fake)
    orig_root = pm._prime_root
    pm._prime_root = lambda: "fake-root"
    try:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.stl"
            src.write_bytes(b"solid fake")
            out = Path(td) / "out.msh"
            rep = pm.mesh_geometry(str(src), str(out), target_size=0.012,
                                   units="m", stage_timeout=5.0,
                                   remesh_surface=flag)
            assert out.is_file()
            return rep
    finally:
        pm._prime_root = orig_root
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def test_mesh_geometry_remesh_surface_routes_to_remesh_face_zonelets():
    rec = []
    rep = _run(rec, True)
    assert rep["success"] is True, rep
    assert rep["surface_strategy"] == "remesh_face_zonelets"
    assert any(k == "remesh" for k, _ in rec)
    assert not any(k == "topo" for k, _ in rec)
    import_kw = [v for k, v in rec if k == "import"][0]
    assert import_kw == "M"
    remesh_kw = [v for k, v in rec if k == "remesh"][0]
    assert remesh_kw["part_id"] == 2
    assert list(remesh_kw["face_zonelets"]) == [11]
    assert list(remesh_kw["edge_zonelets"]) == []
    assert remesh_kw["params"].constant_size == 0.012


def test_mesh_geometry_default_preserves_topo_path():
    rec = []
    rep = _run(rec, False)
    assert rep["success"] is True, rep
    assert rep["surface_strategy"] == "mesh_topo_faces"
    assert any(k == "topo" for k, _ in rec)
    assert not any(k == "remesh" for k, _ in rec)


if __name__ == "__main__":
    test_remesh_surface_is_opt_in()
    test_remesh_helper_calls_face_zonelets_and_handles_errors()
    test_mesh_geometry_remesh_surface_routes_to_remesh_face_zonelets()
    test_mesh_geometry_default_preserves_topo_path()
    print("all prime remesh-surface tests passed")
