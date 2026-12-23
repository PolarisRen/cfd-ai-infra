"""Real-solver contract checks (layer: real-solver, opt-in only).

Runs only in the dedicated real-Fluent job or with ``--include-real`` on a
machine where ``ansys-fluent-core`` is installed.  The no-ANSYS development
baseline skips this file explicitly.

Optional full smoke (explicit opt-in, never implicit):
    CFDAUTOPIPE_REAL_SMOKE_YAML=<case.yaml> python tests/test_real_solver_contract.py

# layer: real-solver

Run: python tests/test_real_solver_contract.py
"""
import inspect
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import skip  # noqa: E402


def test_ansys_fluent_core_contract_surface():
    try:
        import ansys.fluent.core as fl
        from ansys.fluent.core.launcher.launch_options import UIMode
    except Exception as exc:  # noqa: BLE001
        skip(f"requires licensed ANSYS / ansys-fluent-core: {exc}")
        return
    assert UIMode.GUI.value == "gui"
    assert "show_gui" not in inspect.signature(fl.launch_fluent).parameters
    from cfdautopipe.pyfluent_compat import launch_fluent

    assert callable(launch_fluent)


def test_real_smoke_opt_in():
    yaml_path = os.environ.get("CFDAUTOPIPE_REAL_SMOKE_YAML", "").strip()
    if not yaml_path:
        print("SKIP: set CFDAUTOPIPE_REAL_SMOKE_YAML to run the real Fluent smoke")
        return
    try:
        import ansys.fluent.core  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        skip(f"requires licensed ANSYS / ansys-fluent-core: {exc}")
        return
    from cfdautopipe import service
    from cfdautopipe.config import load_sim

    cfg = load_sim(yaml_path)
    rep = service.execute(cfg, backend="pyfluent", auto_report=False)
    assert rep.get("success") is True, rep
    assert not rep.get("simulated")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"real-solver contract checks passed ({len(fns)})")
