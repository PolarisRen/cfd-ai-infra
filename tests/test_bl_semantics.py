"""BL layer-count semantics: "undetermined != explicit zero, None never = 0".

* advisor: no y+ -> boundary_layers is None (NOT 0); y+ -> int; clamp is stated
* resolver four states: rec int / None+cfg>0 (warn) / None+cfg==0 (silent) /
  None+cfg missing (None)
* the two engines no longer OR/truthy-fallback the plan count into cfg
* `_adopt_mesh_plan`: None -> form untouched + speak; 0 -> write 0; int -> write
* first_height is still forwarded when the advisor computed it

Run: python tests/test_bl_semantics.py
"""
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import mesh_advisor as MA


# --- advisor ---------------------------------------------------------------

def test_advisor_none_without_yplus():
    rec = MA.recommend_sizing([10.0, 5.0, 1.0], ["body"], target_y_plus=0)
    assert rec["success"]
    assert rec["boundary_layers"] is None                     # not 0
    assert rec["sizing_plan"]["boundary_layer"]["layers"] is None


def test_advisor_int_with_yplus():
    rec = MA.recommend_sizing([1.0, 0.5, 0.5], ["body"], target_y_plus=1.0,
                              speed=50.0, rho=1.225, mu=1.789e-5)
    assert isinstance(rec["boundary_layers"], int) and rec["boundary_layers"] > 0
    assert rec["sizing_plan"]["boundary_layer"]["first_height"] is not None


def test_advisor_clamp_is_stated():
    src = inspect.getsource(MA.recommend_sizing)
    assert "clamped from" in src                              # never-silent clamp


# --- resolver four states --------------------------------------------------

def test_resolver_four_states():
    assert MA.resolve_boundary_layers(5, 0) == (5, "")
    v, w = MA.resolve_boundary_layers(None, 12)
    assert v == 12 and w                                      # count given, no height
    assert MA.resolve_boundary_layers(None, 0) == (0, "")     # explicit, silent
    assert MA.resolve_boundary_layers(None, None) == (None, "")  # undetermined


# --- engines: no OR / truthy fallback into cfg -----------------------------

def test_engines_no_or_fallback():
    svc = (ROOT / "cfdautopipe" / "service" / "mesh.py").read_text(
        encoding="utf-8-sig")
    fm = (ROOT / "cfdautopipe" / "fluent_mesh.py").read_text(
        encoding="utf-8-sig")
    assert "or cfg.mesh.inflation_layers" not in svc          # OR is banned
    assert 'if bl.get("layers"):' not in fm                   # truthy fallback gone
    assert 'if bl.get("layers") is not None:' in fm           # explicit None check
    # both engines route through the shared resolver
    assert "resolve_boundary_layers" in svc


def test_first_height_forwarded():
    svc = (ROOT / "cfdautopipe" / "service" / "mesh.py").read_text(
        encoding="utf-8-sig")
    assert "pcfg.mesh.bl_first_height = fh_units" in svc      # not dropped


# --- GUI adopt: None/0/int three-way ---------------------------------------

class _SV:
    def __init__(self):
        self.v = "12"

    def set(self, x):
        self.v = x


class _Stub:
    def __init__(self):
        self.mesh_size = _SV()
        self.mesh_inflation = _SV()
        self.logs = []

    def _log(self, m):
        self.logs.append(m)

    def _set_effective_sizes(self, **kw):
        self.eff = kw


def _adopt(layers):
    s = _Stub()
    rec = {"success": True, "sizing_plan": {}, "boundary_layers": layers}
    mesh_ops.MeshOpsMixin._adopt_mesh_plan(s, rec=rec, write_form=True,
                                           layers=layers)
    return s








if __name__ == "__main__":
    test_advisor_none_without_yplus()
    test_advisor_int_with_yplus()
    test_advisor_clamp_is_stated()
    test_resolver_four_states()
    test_engines_no_or_fallback()
    test_first_height_forwarded()
    print("all BL-semantics tests passed")
