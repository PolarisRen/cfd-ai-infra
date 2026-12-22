"""C9 acceptance (slow): Prime engine produces a .msh WITH boundary layers.

    service.run_mesh(airfoil.yaml, engine=ansys-meshing)
      -> .msh produced AND n_prism_cells > 0 AND engine_used == ansys-meshing

Skipped unless CFDAUTOPIPE_SLOW=1 (launches Prime, ~1-2 min).
Run: set CFDAUTOPIPE_SLOW=1 && python tests/test_prime_e2e_slow.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    if os.environ.get("CFDAUTOPIPE_SLOW", "").lower() not in ("1", "true", "yes"):
        print("slow test skipped (set CFDAUTOPIPE_SLOW=1 to run)")
        return 0
    import cfdautopipe.service as service
    from cfdautopipe.config import load_sim

    cfg = load_sim(ROOT / "tests" / "test_case" / "airfoil.yaml")
    cfg.output_dir = str(ROOT / "output" / "prime_e2e")
    cfg.mesh.engine = "ansys-meshing"
    rep = service.run_mesh(cfg)
    print("report:", {k: rep.get(k) for k in
                      ("success", "engine_used", "n_prism_cells",
                       "failure_stage", "message")})
    assert rep.get("success"), rep
    assert rep.get("engine_used") == "ansys-meshing", rep
    assert int(rep.get("n_prism_cells", 0) or 0) > 0, \
        "C9 requires prism cells > 0 (a green control is not a delivery)"
    mshes = [f for f in (rep.get("files") or []) if str(f).endswith(".msh")]
    assert mshes and Path(mshes[0]).stat().st_size > 0, mshes
    print(f"C9 acceptance OK: {mshes[0]} "
          f"n_prism_cells={rep.get('n_prism_cells')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
