"""Runtime helpers for the ARL-TR-4929 alpha=+2 deg managed recomputation wrapper.

Pure stdlib at import time: no Fluent/PyFluent/ansys/subprocess/network imports or side
effects.  Live session helpers (``collect_*``) only use a session object supplied by the
caller; they are exercised offline with fake sessions.  The frozen ``arl4929_validation``
module is reused for all reference constants, moment shifting, conversion and the strict
convergence gate; this module never loosens those rules and never launches Fluent.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import json
import math
import os
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from cfdautopipe import arl4929_validation as V

RUNTIME_VERSION = "2.0.0"
SCHEMA_VERSION = "arl4929_alpha2_runtime.v2"
MODULE_PATH = Path(__file__).resolve()

ALPHA_DEG = float(V.ALPHA_DEG)  # +2.0
ALPHA_SIGN = 1.0
FLOW_DIRECTION = [float(x) for x in V.freestream_direction(ALPHA_DEG, sign=ALPHA_SIGN)]
FREESTREAM_NORMAL = [float(-math.sin(V.ALPHA_RAD)), float(math.cos(V.ALPHA_RAD)), 0.0]
WIND_AXES = copy.deepcopy(V.wind_axes(ALPHA_DEG, sign=ALPHA_SIGN))
MACH = float(V.MACH)
T_K = float(V.T_K)
P_PA = float(V.P_PA)
RHO = float(V.RHO_KG_M3)
V_MS = float(V.V_MS)
D_M = float(V.D_M)
AREA_M2 = float(V.AREA_M2)
Q_INF_PA = float(V.Q_INF_PA)
QA_N = float(V.QA_N)
X_REF_M = float(V.X_REF_M)
NEW_CENTER_M = [float(x) for x in V.MOMENT_REFERENCE_POINT_M]
OLD_CENTER_M = [0.0, 0.0, 0.0]
WALL_ZONE = str(V.WALL_ZONE)
FARFIELD_ZONES = ("farfield-xmin", "farfield-xmax", "farfield-ymin", "farfield-ymax", "farfield-zmin", "farfield-zmax")
SPIN_PD_OVER_2V = float(V.SPIN_PD_OVER_2V)
SPIN_OMEGA_RAD_S = SPIN_PD_OVER_2V * 2.0 * V_MS / D_M
SPIN_AXIS_ORIGIN_M = [0.0, 0.0, 0.0]
SPIN_AXIS_DIRECTION = [-1.0, 0.0, 0.0]
REFERENCE_RHO_V_A = RHO * V_MS * AREA_M2
ROLL_DENOM_NM = QA_N * D_M

ACCEPTED_MESH = {
    "basename": "ansr_A_volume_stairstep2.msh.h5",
    "sha256": "95B70A1B1814449BDF1AC42BB93D8974FC8845529EA417766F8109927B3A518B",
    "cell_count": 514226,
    "fluid_cell_count_reported": 511589,
    "solid_cell_count_reported": 2637,
    "validation_basename": "volume_validation_stairstep2.json",
    "bl_note": "existing accepted mesh: uniform 30 layers / Rate 1.15 / FirstHeight 0.001 mm / Stair Step / selected physical wall only; not regenerated or modified",
}
CHUNK = 25
MAX_ITERATIONS = 600
SOLVER_WALL_TIMEOUT_S = 1800.0
POSTPROCESS_WALL_TIMEOUT_S = 300.0
CFL_FIXED = 1.0
PROCESSOR_COUNT = 4
START_TIMEOUT_S = 600.0
RESOURCE_GUARDS = {
    "min_free_phys_gb": 4.0,
    "min_free_commit_gb": 8.0,
    "min_c_free_gb": 5.0,
    "min_data_free_gb": 20.0,
}
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

REQUIRED_CONFIRMATIONS = (
    {"dest": "confirm_adjacent_reference", "cli_flag": "--confirm-adjacent-reference",
     "description": "Accept ARL-TR-4929 as an adjacent CFD reference only (CFD++ k-epsilon-R, not experiment/validation-level; geometry 8.5 d and Re identity not confirmed)."},
    {"dest": "confirm_alpha2_convention", "cli_flag": "--confirm-alpha2-convention",
     "description": "Accept the declared offline alpha=+2 deg convention d=(cos,+sin,0), n=(-sin,cos,0), l=(0,0,1) as an assumption pending Fluent/paper axis confirmation; alpha=0 degenerates to existing A3 flow [1,0,0]."},
    {"dest": "confirm_sa_model_mismatch", "cli_flag": "--confirm-sa-model-mismatch",
     "description": "Accept Fluent Spalart-Allmaras (vorticity-based, enhanced wall treatment) only and disclose the model mismatch vs the paper's k-epsilon-R."},
    {"dest": "confirm_budget_no_retry", "cli_flag": "--confirm-budget-no-retry",
     "description": "Accept ONE bounded solver session: <=600 iterations total, chunk 25, CFL 1.0, hard 1800 s wall, no auto retry/continue/restart; optional ONE read-only postprocess session <=300 s."},
    {"dest": "confirm_raw_only_until_axis_mapping", "cli_flag": "--confirm-raw-only-until-axis-mapping",
     "description": "Accept that raw/vector quantities are reported without asserting paper-symbol coefficients until an explicit confirmed axis mapping exists; any declared hypothesis view is labelled assumed/unconfirmed."},
)
POSTPROCESS_CONFIRMATION = {
    "dest": "confirm_postprocess_readonly", "cli_flag": "--confirm-postprocess-readonly",
    "description": "One read-only Fluent load of the saved case/data (<=300 s): no initialize/iterate/write case/data; only report/field extraction.",
}

# Declared wrapper hypothesis for an optional, clearly-labelled display-only paper-symbol view.
# It is NOT passed to frozen convert_* as confirmed and is NOT a validated paper mapping.
HYPOTHESIS_MAPPINGS = [
    {
        "name": "H1_xy_inplane_normal_plusY_roll_neg_pitch_neg",
        "confirmed": False,
        "assumption_only": True,
        "status": "declared_assumption_not_confirmed",
        "basis": [
            "alpha=+2 deg is realised by far-field direction d=(cos2,+sin2,0) in our global XY plane; the in-plane transverse axis is +Y and the out-of-plane axis is +Z.",
            "ARL-TR-4929 p.40 defines x,y,z as axial, horizontal, vertical body axes; normal force lies in the plane of alpha and side/Magnus force is out of plane.",
            "The existing A3 wall spins about [-1,0,0] (clockwise viewed from rear, report p.13). Our raw roll coefficient CMx is about +X nose->tail; the hypothesis maps paper Cl with sign -1.",
            "Our raw CMz is about the out-of-plane axis; the hypothesis maps Cm with sign -1 so that a positive normal force ahead of x_ref gives positive paper Cm (xcp relation).",
            "CY and Cn signs are placeholders and remain unconfirmed; both frozen CANDIDATE_AXIS_MAPPINGS also remain confirmed=False and are listed separately.",
        ],
        "CX": {"quantity": "body_Cx", "sign": 1.0},
        "CN": {"quantity": "body_Cy", "sign": 1.0},
        "CY": {"quantity": "body_Cz", "sign": 1.0},
        "Cl": {"quantity": "CMx_xref", "sign": -1.0},
        "Cm": {"quantity": "CMz_xref", "sign": -1.0},
        "Cn": {"quantity": "CMy_xref", "sign": 1.0},
    }
]
GATE_COEFFICIENT_BASIS = {
    "CX": "body_Cx", "CN": "body_Cy", "Cl": "CMx_xref", "Cm": "CMz_xref", "Cn": "CMy_xref",
    "note": "Coordinate-explicit stability basis for frozen evaluate_convergence only. Signs are irrelevant to range checks. This does not assert paper-symbol identity; paper comparison stays needs_data until confirmed mapping.",
}

FORCE_REPORT_ARGS = {
    "option": "forces", "domain": "mixture", "wall_zones": [WALL_ZONE],
    "direction_vector": [1.0, 0.0, 0.0], "momentum_center": [0.0, 0.0, 0.0],
    "momentum_axis": [1.0, 0.0, 0.0], "pressure_coordinate": "z", "coordinate_value": 0.0,
}
MOMENT_REPORT_ARGS = dict(FORCE_REPORT_ARGS, option="moments")


# ---------------------------------------------------------------------------
# JSON / generic small helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def to_jsonable(value: Any) -> Any:
    """Convert numpy-ish/list/dict values to strict JSON types; non-finite floats -> None."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "tolist") and not isinstance(value, (str, bytes)):
        try:
            return to_jsonable(value.tolist())
        except Exception:  # noqa: BLE001
            pass
    if hasattr(value, "item") and not isinstance(value, (Mapping, list, tuple)):
        try:
            return to_jsonable(value.item())
        except Exception:  # noqa: BLE001
            pass
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    return str(value)


def strict_dumps(data: Any) -> str:
    return json.dumps(to_jsonable(data), ensure_ascii=False, allow_nan=False, indent=2)


def atomic_write_new_json(path: Path, data: Any) -> None:
    """Write a new JSON evidence file atomically; refuse to overwrite an existing path."""
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"refusing overwrite: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(strict_dumps(data))
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_gzip_json_new(path: Path | str, payload: Any) -> dict[str, Any]:
    """Write complete wall y+ sample data to a NEW .json.gz; return facts."""
    p = Path(path)
    if p.exists():
        raise FileExistsError(f"refusing overwrite: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(to_jsonable(payload), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(p, "xb", compresslevel=6) as fh:
        fh.write(raw)
    return {"path": str(p), "bytes": p.stat().st_size, "sha256": sha256_file(p), "uncompressed_bytes": len(raw)}


def default_data_root(repo_root: Path | str) -> Path:
    from cfdautopipe.paths import centralized_data_root
    return Path(centralized_data_root(Path(repo_root))).resolve()


def unwrap_state_value(value: Any) -> Any:
    if isinstance(value, Mapping) and "value" in value:
        return value["value"]
    return value


def finite_float(value: Any, name: str = "value") -> float:
    v = unwrap_state_value(value)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{name} must be a real number; got {v!r}")
    out = float(v)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite; got {v!r}")
    return out


def state_vec3(value: Any, name: str = "vector") -> list[float] | None:
    v = unwrap_state_value(value)
    if isinstance(v, (str, bytes, Mapping)) or not isinstance(v, Sequence):
        return None
    try:
        vals = [finite_float(x, name) for x in v]
    except Exception:  # noqa: BLE001
        return None
    return vals if len(vals) == 3 else None


def close_num(actual: Any, expected: float, rel: float = 1e-5, abs_tol: float = 1e-9) -> bool:
    try:
        a = finite_float(actual, "actual")
    except Exception:  # noqa: BLE001
        return False
    return abs(a - float(expected)) <= max(abs_tol, rel * max(abs(float(expected)), 1.0))


def vec_close(got: Any, expected: Sequence[float], rel: float = 1e-6, abs_tol: float = 1e-8) -> bool:
    vals = state_vec3(got, "got")
    if vals is None or len(vals) != len(expected):
        return False
    return all(abs(vals[i] - float(expected[i])) <= max(abs_tol, rel * max(1.0, abs(float(expected[i])))) for i in range(len(expected)))


def safe_call(fn: Any) -> dict[str, Any]:
    try:
        return {"ok": True, "value": to_jsonable(fn())}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def set_simple(node: Any, name: str, value: Any) -> dict[str, Any]:
    """Assign then read back state; used by the fake-testable live setup path."""
    out: dict[str, Any] = {}
    try:
        setattr(node, name, value)
        out["assign"] = "ok"
    except Exception as exc:  # noqa: BLE001
        out["assign_error"] = f"{type(exc).__name__}: {exc}"
    try:
        out["state_after"] = to_jsonable(node.get_state())
    except Exception as exc:  # noqa: BLE001
        out["state_error"] = str(exc)
    return out


# ---------------------------------------------------------------------------
# Paths / mesh preflight / plans
# ---------------------------------------------------------------------------
def expected_mesh_paths(data_root: Path | str) -> tuple[Path, Path]:
    root = Path(data_root)
    return (
        root / "runs" / "ansr" / "A2" / "mesh" / ACCEPTED_MESH["basename"],
        root / "runs" / "ansr" / "A2" / ACCEPTED_MESH["validation_basename"],
    )


def run_paths(data_root: Path | str, run_id: str) -> dict[str, Path]:
    base = (Path(data_root) / "runs" / "route_a" / f"arl4929_alpha2_{run_id}").resolve()
    return {
        "run_dir": base,
        "solver_plan": base / "solver_plan.json",
        "solver_result": base / "solver_result.json",
        "case": base / "arl4929_alpha2.cas.h5",
        "data": base / "arl4929_alpha2.dat.h5",
        "solver_console": base / "solver_console.txt",
        "solver_yplus_full": base / "yplus_full_wall_samples.json.gz",
        "postprocess_plan": base / "postprocess_plan.json",
        "postprocess_result": base / "postprocess_result.json",
        "postprocess_yplus_full": base / "postprocess_yplus_full_wall_samples.json.gz",
    }


def scratch_root_for(data_root: Path | str, run_id: str, kind: str = "solver") -> Path:
    safe_run = re.sub(r"[^A-Za-z0-9_.-]", "_", str(run_id))[:40]
    return (Path(data_root).resolve() / "scratch" / "arl_validation_impl" /
            f"{kind}_{safe_run}_{time.strftime('%Y%m%dT%H%M%S')}_{os.getpid()}").resolve()


def _confirm_missing(confirmations: Mapping[str, Any] | None, extra: Sequence[Mapping[str, str]] = ()) -> list[str]:
    supplied = confirmations or {}
    return [c["cli_flag"] for c in list(REQUIRED_CONFIRMATIONS) + list(extra) if supplied.get(c["dest"]) is not True]


def verify_mesh_inputs(data_root: Path | str) -> dict[str, Any]:
    mesh, val = expected_mesh_paths(data_root)
    out: dict[str, Any] = {"mesh_path": str(mesh), "validation_path": str(val), "ok": False, "failures": []}
    if not mesh.is_file():
        out["failures"].append(f"mesh missing: {mesh}")
        return out
    actual = sha256_file(mesh)
    out["mesh_sha256_actual"] = actual
    out["mesh_bytes"] = mesh.stat().st_size
    if actual != ACCEPTED_MESH["sha256"]:
        out["failures"].append(f"mesh SHA mismatch: {actual} != {ACCEPTED_MESH['sha256']}")
    if not val.is_file():
        out["failures"].append(f"validation JSON missing: {val}")
        return out
    try:
        vdoc = json.loads(val.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        out["failures"].append(f"validation JSON unreadable: {type(exc).__name__}: {exc}")
        return out
    checks = vdoc.get("checks") if isinstance(vdoc, Mapping) else None
    if not isinstance(checks, Mapping) or checks.get("valid_volume_mesh_for_A2") is not True:
        out["failures"].append("validation checks.valid_volume_mesh_for_A2 is not true")
    if isinstance(checks, Mapping) and checks.get("no_volume_mesh_warnings") is not True:
        out["failures"].append("validation checks.no_volume_mesh_warnings is not true")
    if str(vdoc.get("mesh_sha256", "")).upper() != actual:
        out["failures"].append("validation mesh_sha256 does not match actual mesh SHA")
    try:
        if int(vdoc.get("cell_count") or 0) != int(ACCEPTED_MESH["cell_count"]):
            out["failures"].append(f"validation cell_count {vdoc.get('cell_count')!r} != accepted {ACCEPTED_MESH['cell_count']}")
    except Exception:  # noqa: BLE001
        out["failures"].append(f"validation cell_count invalid: {vdoc.get('cell_count')!r}")
    mpath = vdoc.get("mesh_path")
    if mpath and Path(str(mpath)).name != ACCEPTED_MESH["basename"]:
        out["failures"].append(f"validation mesh_path basename mismatch: {mpath!r}")
    out["ok"] = not out["failures"]
    return out


def _paths_json(paths: Mapping[str, Path]) -> dict[str, str]:
    return {k: str(v) for k, v in paths.items()}


def build_solver_plan(*, data_root: Path | str, run_id: str | None = None, iterations: int = MAX_ITERATIONS,
                      chunk: int = CHUNK, cfl: float = CFL_FIXED, timeout_s: float = SOLVER_WALL_TIMEOUT_S,
                      confirmations: Mapping[str, Any] | None = None, execute: bool = False,
                      verify_files: bool = True) -> dict[str, Any]:
    errors: list[str] = []
    stage = "arl4929_alpha2_solver"
    if run_id is not None and not RUN_ID_RE.match(str(run_id)):
        errors.append("run_id must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    try:
        iterations_i = int(iterations)
    except Exception:  # noqa: BLE001
        iterations_i = 0
        errors.append("iterations must be an integer")
    if iterations_i != iterations or not (1 <= iterations_i <= MAX_ITERATIONS):
        errors.append(f"iterations must be an integer in 1..{MAX_ITERATIONS} (got {iterations!r})")
    try:
        chunk_i = int(chunk)
    except Exception:  # noqa: BLE001
        chunk_i = 0
    if chunk_i != chunk or chunk_i != CHUNK:
        errors.append(f"chunk is frozen at {CHUNK} (got {chunk!r})")
    try:
        cfl_f = float(cfl)
    except Exception:  # noqa: BLE001
        cfl_f = float("nan")
    if not math.isfinite(cfl_f) or abs(cfl_f - CFL_FIXED) > 1e-12:
        errors.append(f"cfl is fixed at {CFL_FIXED} (got {cfl!r})")
    try:
        timeout_f = float(timeout_s)
    except Exception:  # noqa: BLE001
        timeout_f = float("nan")
    if not math.isfinite(timeout_f) or not (0.0 < timeout_f <= SOLVER_WALL_TIMEOUT_S):
        errors.append(f"timeout_s must be finite in (0, {SOLVER_WALL_TIMEOUT_S}] (got {timeout_s!r})")
    missing_conf = _confirm_missing(confirmations)
    if execute and missing_conf:
        errors.append("missing required confirmations: " + ", ".join(missing_conf))
    if execute and not run_id:
        errors.append("--run-id is required with --execute")
    root = Path(data_root).resolve()
    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "runtime_version": RUNTIME_VERSION, "stage": stage,
        "dry_run": not execute, "execute_requested": bool(execute), "heavy_processes_started": 0,
        "runtime_module": str(MODULE_PATH), "runtime_sha256": sha256_file(MODULE_PATH),
        "run_id": run_id, "data_root": str(root),
        "alpha": {
            "alpha_deg": ALPHA_DEG, "alpha_sign": ALPHA_SIGN, "alpha_rad": float(V.ALPHA_RAD),
            "flow_direction": FLOW_DIRECTION, "wind_axes": WIND_AXES,
            "convention_statement": "alpha=+2 deg: d=(cos2,+sin2,0) tilts far-field flow from +X toward +Y in global XY plane; n=(-sin2,cos2,0), l=(0,0,1). This is an offline declared assumption, NOT a Fluent/paper sign proof. At alpha=0 the same convention gives d=[1,0,0], n=[0,1,0] (existing A3 setup).",
            "needs_confirmation": ["paper/Fluent x,y,z positive senses and alpha sign mapping", "paper moment reference length tentatively d"],
        },
        "flow": {"mach": MACH, "temperature_K": T_K, "p_abs_Pa": P_PA, "density_kg_m3": RHO,
                 "velocity_m_s": V_MS, "diameter_m": D_M, "area_m2": AREA_M2,
                 "dynamic_pressure_Pa": Q_INF_PA, "q_times_area_N": QA_N},
        "spin": {"p_d_over_2V": SPIN_PD_OVER_2V, "omega_rad_s": SPIN_OMEGA_RAD_S,
                 "axis_origin_m": SPIN_AXIS_ORIGIN_M, "axis_direction": SPIN_AXIS_DIRECTION,
                 "wall_zone": WALL_ZONE, "wall_temperature_K": T_K,
                 "paper_statement": "report p.13: no-slip isothermal 288 K wall rotating clockwise viewed from rear, pd/(2V)=0.315"},
        "solver": {"type": "density-based-implicit", "steady": True, "velocity_formulation": "absolute",
                   "energy": True, "turbulence_model": "spalart-allmaras", "vorticity_based_production": True,
                   "enhanced_wall_treatment": True, "curvature_correction": False, "corner_flow_correction": False,
                   "material": "air ideal-gas + Sutherland viscosity", "gradient": "least-squares cell-based",
                   "flow_discretization": "second-order upwind", "nut_discretization": "first-order upwind",
                   "warped_face_gradient_correction": True, "cfl": CFL_FIXED,
                   "cfl_note": "candidate CFL=1.0 explicitly set and read back in this wrapper; old A3 first-stage default/readback was 5.0 and its continuation used 1.0."},
        "mesh": dict(ACCEPTED_MESH) | {"path": str(expected_mesh_paths(root)[0]), "validation_path": str(expected_mesh_paths(root)[1]),
                                        "reuse_only": True, "no_new_meshing": True},
        "reference": {"area_m2": AREA_M2, "length_m": D_M, "velocity_m_s": V_MS, "density_kg_m3": RHO,
                      "temperature_K": T_K, "pressure_gauge_Pa": 0.0, "viscosity_Pa_s": 1.7894e-5,
                      "ratio_of_specific_heats": 1.4, "yplus_reference": 0.5,
                      "moment_center_old_m": OLD_CENTER_M, "moment_center_new_m": NEW_CENTER_M,
                      "moment_ref_length_m": D_M, "q_times_area_N": QA_N, "reference_mass_flow_kg_s": REFERENCE_RHO_V_A},
        "budget": {"solver_sessions_max": 1, "total_iterations_max": MAX_ITERATIONS, "chunk": CHUNK,
                   "iterations_requested": iterations_i, "this_stage_wall_timeout_s": timeout_f,
                   "solver_wall_timeout_max_s": SOLVER_WALL_TIMEOUT_S, "start_timeout_s": START_TIMEOUT_S,
                   "processor_count": PROCESSOR_COUNT, "readonly_postprocess_sessions_max": 1,
                   "readonly_postprocess_wall_timeout_s": POSTPROCESS_WALL_TIMEOUT_S,
                   "auto_retry": False, "auto_continue": False, "auto_restart": False,
                   "single_solver_session_single_thread_budget": True},
        "resource_guards": dict(RESOURCE_GUARDS),
        "confirmations": {"required": [c["cli_flag"] for c in REQUIRED_CONFIRMATIONS], "missing": missing_conf,
                          "all_present": not missing_conf},
        "pause_conditions": [
            "missing confirmation/run-id/existing-output refusal/mesh identity or resource/lock gate failure -> no launch",
            "setup/BC/reference/CFL readback mismatch before initialize/iterate -> stop, save evidence, no retry",
            "NaN/Inf/divergence/iterate exception -> stop; keep logs; no retry",
            "hard wall timeout (1800 s) -> procguard kills descendants owned by this process; keep partial result; no retry",
            "save/cleanup failure or residue remains -> keep evidence; no retry/auto-continue",
            "bounded completion but frozen convergence gate fails -> label bounded_unconverged; no automatic more iterations",
        ],
        "not_implemented_or_limits": [
            "no continuation/restart/retry tool; one solver session only",
            "no new mesh, no k-epsilon-R/SST, no unsteady/coning/pitch-damping, no GCI",
            "paper six coefficients are NOT asserted until an explicit confirmed axis mapping exists; hypothesis view is display-only",
            "full-wall y+ field extraction depends on installed PyFluent field_data API working in the live session; if unavailable it is reported unmeasured and the convergence gate fails",
        ],
    }
    if run_id:
        paths = run_paths(root, str(run_id))
        plan["paths"] = _paths_json(paths)
        existing = {k: p.exists() for k, p in paths.items() if k != "run_dir"}
        existing["run_dir"] = paths["run_dir"].exists()
        plan["existing_outputs"] = existing
        if execute and any(existing.values()):
            errors.append("refusing overwrite: new run dir/output path(s) already exist: " + ", ".join(k for k, v in existing.items() if v))
    else:
        plan["paths"] = {k: f"<data_root>/runs/route_a/arl4929_alpha2_<run-id>/{k}" for k in ("run_dir", "solver_plan", "solver_result", "case", "data", "solver_console", "solver_yplus_full")}
    if verify_files:
        mcheck = verify_mesh_inputs(root)
        plan["mesh_check"] = mcheck
        if not mcheck.get("ok"):
            errors.extend(mcheck.get("failures", []))
    plan["errors"] = errors
    plan["ready_to_execute"] = bool(execute and not errors)
    return plan


def build_postprocess_plan(*, data_root: Path | str, run_id: str | None, timeout_s: float = POSTPROCESS_WALL_TIMEOUT_S,
                           confirmations: Mapping[str, Any] | None = None, execute: bool = False,
                           solver_result_path: Path | str | None = None) -> dict[str, Any]:
    errors: list[str] = []
    if run_id is None or not RUN_ID_RE.match(str(run_id)):
        errors.append("run_id is required and must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    try:
        timeout_f = float(timeout_s)
    except Exception:  # noqa: BLE001
        timeout_f = float("nan")
    if not math.isfinite(timeout_f) or not (0.0 < timeout_f <= POSTPROCESS_WALL_TIMEOUT_S):
        errors.append(f"timeout_s must be finite in (0, {POSTPROCESS_WALL_TIMEOUT_S}] (got {timeout_s!r})")
    extra_missing = _confirm_missing(confirmations, [POSTPROCESS_CONFIRMATION])
    if execute and extra_missing:
        errors.append("missing required confirmations: " + ", ".join(extra_missing))
    root = Path(data_root).resolve()
    rid = str(run_id) if run_id else "<run-id>"
    paths = run_paths(root, rid)
    solver_res_path = Path(solver_result_path).resolve() if solver_result_path else paths["solver_result"]
    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "runtime_version": RUNTIME_VERSION, "stage": "arl4929_alpha2_postprocess_readonly",
        "dry_run": not execute, "heavy_processes_started": 0, "run_id": run_id, "data_root": str(root),
        "runtime_module": str(MODULE_PATH), "runtime_sha256": sha256_file(MODULE_PATH),
        "inputs": {"case": str(paths["case"]), "data": str(paths["data"]), "solver_result": str(solver_res_path)},
        "outputs": {k: str(paths[k]) for k in ("postprocess_plan", "postprocess_result", "postprocess_yplus_full")},
        "readonly_policy": {"initialize_calls": 0, "iterate_calls": 0, "write_case_calls": 0, "write_data_calls": 0,
                            "case_sha256_before_after_required_equal": True},
        "extract": {"forces": "raw pressure/viscous/total vectors", "moments": "raw vectors about origin; shift to x_ref=4.036 m via frozen pure function",
                    "mass_flow": "six far-field zones, normalized by rho*V*A", "yplus": "area-weighted avg + facet max + full-wall field distribution if PyFluent field_data works",
                    "residuals": "from saved solver_result/transcript; not re-run"},
        "axis_mapping_policy": "paper six coefficients only under explicit confirmed mapping supplied to this wrapper; otherwise raw/vector quantities plus clearly-labelled unconfirmed hypothesis view",
        "confirmations": {"required": [c["cli_flag"] for c in list(REQUIRED_CONFIRMATIONS) + [POSTPROCESS_CONFIRMATION]],
                          "missing": _confirm_missing(confirmations, [POSTPROCESS_CONFIRMATION])},
        "budget": {"readonly_postprocess_sessions_max": 1, "wall_timeout_s": timeout_f,
                   "processor_count": PROCESSOR_COUNT, "start_timeout_s": START_TIMEOUT_S, "no_retry": True},
        "resource_guards": dict(RESOURCE_GUARDS),
        "errors": errors,
    }
    if run_id:
        if not paths["case"].is_file() or not paths["data"].is_file():
            errors.append("saved case/data missing for this run-id")
        else:
            plan["inputs"]["case_bytes"] = paths["case"].stat().st_size
            plan["inputs"]["data_bytes"] = paths["data"].stat().st_size
            plan["inputs"]["case_sha256"] = sha256_file(paths["case"])
            plan["inputs"]["data_sha256"] = sha256_file(paths["data"])
        if not solver_res_path.is_file():
            errors.append(f"solver_result missing: {solver_res_path}")
        else:
            try:
                srec = json.loads(solver_res_path.read_text(encoding="utf-8-sig"))
                plan["solver_result_ok"] = bool(srec.get("ok") is True)
                if srec.get("ok") is not True:
                    errors.append("solver_result ok is not true; refusing postprocess on incomplete solver run")
                for role, pth in (("case", paths["case"]), ("data", paths["data"])):
                    entry = next((e for e in (srec.get("result_files") or []) if isinstance(e, Mapping) and e.get("role") == role), None)
                    if not entry:
                        errors.append(f"solver_result has no result_files entry for {role}")
                    elif pth.is_file():
                        if entry.get("sha256") and str(entry["sha256"]).upper() != sha256_file(pth):
                            errors.append(f"solver_result sha256 for {role} does not match current file")
                        elif entry.get("bytes") is not None and int(entry["bytes"]) != pth.stat().st_size:
                            errors.append(f"solver_result bytes for {role} do not match current file")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"solver_result unreadable: {type(exc).__name__}: {exc}")
        for k in ("postprocess_plan", "postprocess_result", "postprocess_yplus_full"):
            if execute and paths[k].exists():
                errors.append(f"refusing overwrite: postprocess output already exists: {paths[k]}")
    plan["errors"] = errors
    plan["ready_to_execute"] = bool(execute and not errors)
    return plan


# ---------------------------------------------------------------------------
# Setup readback gate (alpha=+2 candidate; mirrors old A3 readback fields)
# ---------------------------------------------------------------------------
def validate_setup_readbacks_alpha2(
    rec: Mapping[str, Any],
    *,
    expected_direction: Sequence[float] = FLOW_DIRECTION,
    expected_mach: float = MACH,
    expected_T_K: float = T_K,
    expected_omega: float = SPIN_OMEGA_RAD_S,
    solver_type: str = "density-based-implicit",
    require_cfl: bool = False,
) -> dict[str, Any]:
    fail: list[str] = []
    setup = rec.get("setup") if isinstance(rec.get("setup"), Mapping) else {}
    solver = setup.get("solver_state")
    if not isinstance(solver, Mapping) or str(solver.get("type", "")).lower() != solver_type.lower():
        fail.append(f"solver type readback mismatch: {solver!r}")
    elif str(solver.get("time", "")).lower() != "steady":
        fail.append(f"solver is not steady: {solver!r}")
    energy = setup.get("energy_set")
    if not (energy is True or (isinstance(energy, Mapping) and unwrap_state_value(energy.get("enabled")) is True)):
        fail.append(f"energy not enabled: {energy!r}")
    viscous = setup.get("viscous_set")
    vmodel = str((viscous.get("model") if isinstance(viscous, Mapping) else viscous) or "").lower()
    if "spalart" not in vmodel:
        fail.append(f"viscous model is not Spalart-Allmaras: {viscous!r}")
    mat = setup.get("material_after")
    if not isinstance(mat, Mapping):
        fail.append(f"material readback missing: {mat!r}")
    else:
        dens = mat.get("density")
        vis = mat.get("viscosity")
        if not isinstance(dens, Mapping) or str(dens.get("option", "")).lower() != "ideal-gas":
            fail.append(f"material density not ideal-gas: {dens!r}")
        if not isinstance(vis, Mapping) or str(vis.get("option", "")).lower() != "sutherland":
            fail.append(f"material viscosity not sutherland: {vis!r}")
    ff = rec.get("farfield") if isinstance(rec.get("farfield"), Mapping) else {}
    names = ff.get("names_after")
    if not isinstance(names, list) or len(names) != 6 or set(names) != set(FARFIELD_ZONES):
        fail.append(f"farfield names_after is not the expected six zones: {names!r}")
    zones = ff.get("zones") if isinstance(ff.get("zones"), Mapping) else {}
    for zname in sorted(FARFIELD_ZONES):
        entry = zones.get(zname)
        if not isinstance(entry, Mapping):
            fail.append(f"farfield zone {zname} has no readback entry")
            continue
        applied = entry.get("apply")
        if isinstance(applied, Mapping) and applied.get("error"):
            fail.append(f"farfield {zname} apply failed: {applied.get('error')}")
        elif "pressure-far-field" not in str(applied).lower():
            fail.append(f"farfield {zname} was not applied as pressure-far-field: {applied!r}")
        zst = entry.get("state")
        if not isinstance(zst, Mapping):
            fail.append(f"farfield {zname} state unavailable")
            continue
        mom = zst.get("momentum") if isinstance(zst.get("momentum"), Mapping) else {}
        if not close_num(mom.get("gauge_pressure"), 0.0, abs_tol=1e-8):
            fail.append(f"farfield {zname} gauge_pressure != 0: {mom.get('gauge_pressure')!r}")
        if not close_num(mom.get("mach_number"), expected_mach, rel=1e-6, abs_tol=1e-9):
            fail.append(f"farfield {zname} mach mismatch: {mom.get('mach_number')!r}")
        if not vec_close(mom.get("flow_direction"), expected_direction, rel=1e-6):
            fail.append(f"farfield {zname} flow_direction mismatch: {mom.get('flow_direction')!r} != {list(expected_direction)!r}")
        thermal = zst.get("thermal") if isinstance(zst.get("thermal"), Mapping) else {}
        if not close_num(thermal.get("temperature"), expected_T_K, rel=1e-7, abs_tol=1e-7):
            fail.append(f"farfield {zname} temperature mismatch: {thermal.get('temperature')!r}")
        turb = zst.get("turbulence") if isinstance(zst.get("turbulence"), Mapping) else {}
        if "turbulent_viscosity_ratio_profile" in turb:
            if not close_num(turb.get("turbulent_viscosity_ratio_profile"), 10.0, rel=1e-6, abs_tol=1e-8):
                fail.append(f"farfield {zname} turbulent viscosity ratio != 10: {turb.get('turbulent_viscosity_ratio_profile')!r}")
    wall = rec.get("wall") if isinstance(rec.get("wall"), Mapping) else {}
    if wall.get("thermal_ok") is not True:
        fail.append("wall isothermal thermal_ok is not true")
    if wall.get("error"):
        fail.append(f"wall setup error: {wall.get('error')}")
    wst = wall.get("state_after")
    if not isinstance(wst, Mapping):
        fail.append(f"wall state_after unavailable: {wst!r}")
    else:
        wm = wst.get("momentum") if isinstance(wst.get("momentum"), Mapping) else {}
        if "moving" not in str(wm.get("wall_motion", "")).lower():
            fail.append(f"wall motion is not Moving Wall: {wm.get('wall_motion')!r}")
        if unwrap_state_value(wm.get("relative")) is not False:
            fail.append(f"wall relative readback is not False: {wm.get('relative')!r}")
        if unwrap_state_value(wm.get("rotating")) is not True:
            fail.append(f"wall rotating readback is not True: {wm.get('rotating')!r}")
        vspec = wm.get("velocity_spec")
        if vspec is not None and "rotat" not in str(vspec).lower():
            fail.append(f"wall velocity_spec is not Rotational: {vspec!r}")
        if not close_num(wm.get("rotation_speed"), expected_omega, rel=1e-4, abs_tol=2e-3):
            fail.append(f"wall rotation_speed mismatch: {wm.get('rotation_speed')!r} vs {expected_omega!r}")
        if not vec_close(wm.get("rotation_axis_origin"), SPIN_AXIS_ORIGIN_M, rel=1e-6):
            fail.append(f"wall rotation_axis_origin mismatch: {wm.get('rotation_axis_origin')!r}")
        if not vec_close(wm.get("rotation_axis_direction"), SPIN_AXIS_DIRECTION, rel=1e-6):
            fail.append(f"wall rotation_axis_direction mismatch: {wm.get('rotation_axis_direction')!r}")
        if "no slip" not in str(wm.get("shear_condition", "")).lower():
            fail.append(f"wall shear_condition is not No Slip: {wm.get('shear_condition')!r}")
        wth = wst.get("thermal") if isinstance(wst.get("thermal"), Mapping) else {}
        if str(wth.get("thermal_condition", "")).lower() not in ("temperature", "specified temperature"):
            fail.append(f"wall thermal condition is not isothermal Temperature: {wth.get('thermal_condition')!r}")
        if not close_num(wth.get("temperature"), expected_T_K, rel=1e-7, abs_tol=1e-7):
            fail.append(f"wall temperature mismatch: {wth.get('temperature')!r}")
    ref = rec.get("reference_state")
    if not isinstance(ref, Mapping):
        fail.append(f"reference_state missing: {ref!r}")
    else:
        expected_ref = {
            "area": (AREA_M2, 1e-8, 1e-12), "length": (D_M, 1e-8, 1e-12),
            "velocity": (V_MS, 1e-6, 1e-6), "density": (RHO, 1e-6, 1e-8),
            "temperature": (T_K, 1e-8, 1e-8), "pressure": (0.0, 0.0, 1e-6),
            "viscosity": (1.7894e-5, 1e-6, 1e-12), "ratio_of_specific_heats": (1.4, 1e-8, 1e-8),
            "yplus": (0.5, 1e-8, 1e-8),
        }
        for key, (ev, rel, abs_tol) in expected_ref.items():
            if not close_num(ref.get(key), ev, rel=rel, abs_tol=abs_tol):
                fail.append(f"reference_value {key} mismatch: got {ref.get(key)!r}, expected {ev}")
    if require_cfl:
        cfl = rec.get("cfl") if isinstance(rec.get("cfl"), Mapping) else {}
        if cfl.get("verified") is not True or not close_num(cfl.get("after"), CFL_FIXED, rel=0.0, abs_tol=1e-9):
            fail.append(f"CFL readback not verified at {CFL_FIXED}: {cfl!r}")
    return {"ok": not fail, "failures": fail, "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------------------
# Raw forces/moments -> frozen conversion
# ---------------------------------------------------------------------------
def _vec_from(raw: Mapping[str, Any], key: str) -> list[float] | None:
    v = raw.get(key)
    v = unwrap_state_value(v)
    if isinstance(v, (str, bytes, Mapping)) or not isinstance(v, Sequence) or len(v) != 3:
        return None
    try:
        return [finite_float(x, key) for x in v]
    except Exception:  # noqa: BLE001
        return None


def analyze_force_moment_raw(forces_raw: Any, moments_raw: Any, *, wall_zone: str = WALL_ZONE,
                             old_center_m: Sequence[float] = OLD_CENTER_M,
                             new_center_m: Sequence[float] = NEW_CENTER_M,
                             alpha_deg: float = ALPHA_DEG, alpha_sign: float = ALPHA_SIGN,
                             axis_mapping: Mapping[str, Any] | None = None,
                             rel_tol: float = 1.0e-7) -> dict[str, Any]:
    """Validate raw get_forces reports and apply frozen vector conversion/shift.

    Paper six coefficients are produced ONLY when a complete explicit mapping is supplied
    with confirmed=True; otherwise frozen conversion returns needs_data and only raw/vector
    quantities are present.  Missing/inconsistent raw components => status='needs_data'.
    """
    missing: list[str] = []
    if not isinstance(forces_raw, Mapping):
        missing.append("forces_raw")
    if not isinstance(moments_raw, Mapping):
        missing.append("moments_raw")
    if missing:
        return {"status": "needs_data", "missing": missing, "reason": "raw report absent; no zero-fill"}
    fz = forces_raw.get(wall_zone)
    mz = moments_raw.get(wall_zone)
    if not isinstance(fz, Mapping):
        missing.append(f"forces_raw[{wall_zone!r}]")
    if not isinstance(mz, Mapping):
        missing.append(f"moments_raw[{wall_zone!r}]")
    if missing:
        return {"status": "needs_data", "missing": missing, "reason": "exact wall zone absent in raw report"}

    def section(d: Mapping[str, Any], keys: tuple[str, str, str], label: str) -> tuple[list[float] | None, dict[str, Any]]:
        pk, vk, tk = keys
        p, v, t = _vec_from(d, pk), _vec_from(d, vk), _vec_from(d, tk)
        det: dict[str, Any] = {"present": {"pressure": p is not None, "viscous": v is not None, "total": t is not None}}
        if p is None or v is None or t is None:
            for nm, val in ((pk, p), (vk, v), (tk, t)):
                if val is None:
                    missing.append(f"{label}.{nm}")
            return None, det
        scale = max(1.0, max(abs(x) for x in p + v + t))
        diff = max(abs((p[i] + v[i]) - t[i]) for i in range(3))
        det["pressure_plus_viscous_minus_total_max_abs"] = diff
        det["rel_tol"] = rel_tol
        if diff > rel_tol * scale:
            missing.append(f"{label}.pressure+viscous_consistency(diff={diff:.3e})")
        return t, det

    F, fdet = section(fz, ("pressure-force", "viscous-force", "total-force"), "force")
    M, mdet = section(mz, ("pressure-moment", "viscous-moment", "total-moment"), "moment")
    if missing or F is None or M is None:
        return {"status": "needs_data", "missing": missing, "reason": "raw components missing/inconsistent",
                "details": {"force": fdet, "moment": mdet}}
    conv = V.convert_total_force_moment_to_paper(
        F, M, list(old_center_m), alpha_deg=alpha_deg, alpha_sign=alpha_sign,
        new_center_m=list(new_center_m), axis_mapping=axis_mapping,
    )
    vq = conv.get("computed_vector_quantities") if isinstance(conv, Mapping) else None
    shift = conv.get("moment_shift") if isinstance(conv, Mapping) else None
    return {
        "status": "ok_raw",
        "wall_zone": wall_zone,
        "raw_total_force_N": F,
        "raw_total_moment_Nm_old_center": M,
        "old_center_m": [float(x) for x in old_center_m],
        "new_center_m": [float(x) for x in new_center_m],
        "shifted_total_moment_Nm_xref": (shift or {}).get("moment_new_Nm") if isinstance(shift, Mapping) else None,
        "vector_quantities": vq,
        "conversion": conv,
        "paper_coefficients": conv.get("paper_coefficients") if isinstance(conv, Mapping) else None,
        "paper_coefficients_status": "computed_under_supplied_mapping" if conv.get("status") == "computed_under_supplied_mapping" else "needs_data",
        "still_not_validated": True,
        "validation_level_claimed": False,
        "consistency": {"force": fdet, "moment": mdet},
        "assumptions": conv.get("assumptions") if isinstance(conv, Mapping) else [],
        "needs_confirmation": conv.get("needs_confirmation") if isinstance(conv, Mapping) else [],
    }


def read_force_moment_reports(session: Any) -> tuple[Any, Any]:
    """Read raw forces and moments at the origin from a live/fake PyFluent session."""
    report = session.settings.results.report
    forces_raw = report.get_forces(**FORCE_REPORT_ARGS)
    moments_raw = report.get_forces(**MOMENT_REPORT_ARGS)
    return forces_raw, moments_raw


def collect_force_moment(session: Any, *, axis_mapping: Mapping[str, Any] | None = None) -> dict[str, Any]:
    try:
        forces_raw, moments_raw = read_force_moment_reports(session)
    except Exception as exc:  # noqa: BLE001
        return {"status": "needs_data", "missing": ["get_forces_report"], "error": f"{type(exc).__name__}: {exc}",
                "api": "sess.settings.results.report.get_forces", "forces_raw": None, "moments_raw": None}
    analysis = analyze_force_moment_raw(forces_raw, moments_raw, axis_mapping=axis_mapping)
    analysis["api"] = "sess.settings.results.report.get_forces"
    analysis["force_args"] = copy.deepcopy(FORCE_REPORT_ARGS)
    analysis["moment_args"] = copy.deepcopy(MOMENT_REPORT_ARGS)
    analysis["forces_raw"] = to_jsonable(forces_raw)
    analysis["moments_raw"] = to_jsonable(moments_raw)
    return analysis


# ---------------------------------------------------------------------------
# Residual trace parsing + convergence gate assembly
# ---------------------------------------------------------------------------
_RESIDUAL_LINE_RE = re.compile(r"^\s*(\d+)\s+((?:[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?\s+){5}[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)(?:\s|$)")
_RESIDUAL_NAMES = ("continuity", "x-velocity", "y-velocity", "z-velocity", "energy", "nut")
REQUIRED_RESIDUALS = ("continuity", "x-velocity", "y-velocity", "z-velocity", "energy")


def parse_residual_trace(text: str) -> list[dict[str, Any]]:
    """Parse Fluent console residual rows: iteration + six scientific numbers."""
    rows: list[dict[str, Any]] = []
    if not isinstance(text, str):
        return rows
    for line in text.splitlines():
        m = _RESIDUAL_LINE_RE.match(line)
        if not m:
            continue
        it = int(m.group(1))
        toks = m.group(2).split()
        if len(toks) < 6:
            continue
        try:
            vals = [float(t) for t in toks[:6]]
        except ValueError:
            continue
        if not all(math.isfinite(v) for v in vals):
            continue
        row: dict[str, Any] = {"iteration": it}
        row.update({name: vals[i] for i, name in enumerate(_RESIDUAL_NAMES)})
        rows.append(row)
    return rows


def merge_residual_rows(traces: Sequence[Any] | None) -> dict[str, Any]:
    """Merge parsed residual rows / raw text; report conflicts for duplicate iteration numbers."""
    by_it: dict[int, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []
    if not traces:
        return {"rows": [], "conflicts": [], "row_count": 0}
    for src in traces:
        if isinstance(src, str):
            rows = parse_residual_trace(src)
        elif isinstance(src, Mapping) and "iteration" in src:
            rows = [src]  # type: ignore[list-item]
        elif isinstance(src, Sequence):
            rows = [r for r in src if isinstance(r, Mapping) and "iteration" in r]
        else:
            rows = []
        for r in rows:
            try:
                it = int(r["iteration"])
                vals = tuple(finite_float(r.get(k), k) for k in _RESIDUAL_NAMES)
            except Exception:  # noqa: BLE001
                continue
            row = {"iteration": it, **{k: vals[i] for i, k in enumerate(_RESIDUAL_NAMES)}}
            if it in by_it:
                old = by_it[it]
                if any(abs(old[k] - row[k]) > 1e-12 * max(1.0, abs(old[k]), abs(row[k])) for k in _RESIDUAL_NAMES):
                    conflicts.append({"iteration": it, "existing": old, "incoming": row})
                continue
            by_it[it] = row
    rows_sorted = [by_it[k] for k in sorted(by_it)]
    return {"rows": rows_sorted, "conflicts": conflicts, "row_count": len(rows_sorted)}


def stability_coefficients_from_vector(vq: Mapping[str, Any] | None) -> dict[str, float]:
    """Gate-only coordinate-explicit coefficients (see GATE_COEFFICIENT_BASIS)."""
    if not isinstance(vq, Mapping):
        return {}
    out: dict[str, float] = {}
    for sym, key in (("CX", "body_Cx"), ("CN", "body_Cy"), ("Cl", "CMx_xref"), ("Cm", "CMz_xref"), ("Cn", "CMy_xref")):
        try:
            out[sym] = finite_float(vq.get(key), key)
        except Exception:  # noqa: BLE001
            pass
    return out


def build_gate_history(force_history: Sequence[Mapping[str, Any]], residual_rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(force_history, Sequence) or isinstance(force_history, (str, bytes)):
        return [{"iteration": None}]
    res_by_it: dict[int, Mapping[str, Any]] = {}
    if isinstance(residual_rows, Sequence) and not isinstance(residual_rows, (str, bytes)):
        for r in residual_rows:
            if not isinstance(r, Mapping):
                continue
            try:
                it = finite_float(r.get("iteration"), "residual iteration")
                if it >= 0 and float(it).is_integer():
                    res_by_it[int(it)] = r
            except Exception:  # noqa: BLE001
                continue
    history: list[dict[str, Any]] = []
    for entry in force_history:
        if not isinstance(entry, Mapping):
            history.append({"iteration": None})
            continue
        # Strictly validate every supplied iteration/added_total value; never let bad
        # numeric history crash the gate or be silently filtered.
        invalid_history = False
        for key in ("iteration", "added_total"):
            if key in entry:
                try:
                    v = finite_float(entry.get(key), key)
                    if v < 0 or not float(v).is_integer():
                        invalid_history = True
                except Exception:  # noqa: BLE001
                    invalid_history = True
        raw_it = entry.get("added_total", entry.get("iteration"))
        iteration: float | None = None
        if not invalid_history:
            try:
                val = finite_float(raw_it, "iteration")
                if val >= 0 and float(val).is_integer():
                    iteration = val
                else:
                    invalid_history = True
            except Exception:  # noqa: BLE001
                invalid_history = True
        row: dict[str, Any] = {"iteration": iteration if not invalid_history else None}
        fm = entry.get("force_moment")
        vq = fm.get("vector_quantities") if isinstance(fm, Mapping) else None
        row.update(stability_coefficients_from_vector(vq))
        rr = res_by_it.get(int(row["iteration"])) if row["iteration"] is not None else None
        if rr is not None:
            try:
                row["residuals"] = {k: finite_float(rr.get(k), k) for k in REQUIRED_RESIDUALS if k in rr}
            except Exception:  # noqa: BLE001
                row["residuals"] = {}
        history.append(row)
    return history


def evaluate_final_convergence(*, force_history: Sequence[Mapping[str, Any]], residual_rows: Sequence[Mapping[str, Any]],
                               mass_flow: Mapping[str, Any] | None, y_plus: Mapping[str, Any] | None,
                               total_iterations: int | None = None) -> dict[str, Any]:
    """Assemble frozen evaluate_convergence inputs; missing/invalid data never passes or raises.

    All supplied force-history entries and residual rows are validated strictly: non-mapping
    entries, bool/str/None/NaN/Inf iterations or added_total/coefficients/residuals, negative
    residuals and wrong containers fail closed (converged=False, bounded_unconverged) with
    input_errors recorded; they are never silently filtered into a pass.
    """
    frozen_sha = sha256_file(Path(V.__file__))

    def _fail_closed(reasons: Sequence[str], *, gate_hist: Sequence[Any] | None = None, yp_gate: Mapping[str, Any] | None = None,
                     mass_pct: float | None = None, rows_used: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
        sentinel = list(gate_hist) if gate_hist is not None else [{"iteration": None}]
        if not sentinel:
            sentinel = [{"iteration": None}]
        try:
            ev = V.evaluate_convergence(sentinel, residuals_initial=None, residuals_final=None,
                                        mass_imbalance_pct=None, y_plus=None)
        except Exception as exc:  # noqa: BLE001
            ev = {"converged": False, "label": "bounded_unconverged", "missing": ["frozen gate refused malformed sentinel"], "criteria": {}}
        ev = copy.deepcopy(ev)
        ev["converged"] = False
        ev["label"] = "bounded_unconverged"
        ev["missing"] = sorted(set(list(ev.get("missing") or []) + [f"gate_input_validity: {r}" for r in reasons]))
        return {
            "schema_version": SCHEMA_VERSION, "evaluation": ev, "converged": False, "label": "bounded_unconverged",
            "converged_from_gate": False, "still_not_validation_level": True,
            "gate_coefficient_basis": GATE_COEFFICIENT_BASIS, "gate_yplus_input": yp_gate or {"distribution_status": "unmeasured"},
            "gate_mass_imbalance_pct": mass_pct, "input_errors": list(reasons),
            "residual_rows_used": {"count": len(rows_used or []), "first_iteration": None, "last_iteration": None},
            "history_entries": len(sentinel), "paper_reference_used_in_gate": False,
            "frozen_module_sha256": frozen_sha,
        }

    input_errors: list[str] = []
    try:
        if not isinstance(force_history, Sequence) or isinstance(force_history, (str, bytes)):
            input_errors.append("force_history is not a sequence")
            force_history_seq: list[Any] = []
        else:
            force_history_seq = list(force_history)
        if residual_rows is None:
            raw_rows: list[Any] = []
        elif not isinstance(residual_rows, Sequence) or isinstance(residual_rows, (str, bytes)):
            input_errors.append("residual_rows is not a sequence")
            raw_rows = []
        else:
            raw_rows = list(residual_rows)
        rows: list[dict[str, Any]] = []
        for idx, r in enumerate(raw_rows):
            if not isinstance(r, Mapping):
                input_errors.append(f"residual_rows[{idx}] is not a mapping")
                continue
            try:
                it = finite_float(r.get("iteration"), "residual iteration")
                if it < 0 or not float(it).is_integer():
                    raise ValueError("iteration must be a non-negative integer")
            except Exception as exc:  # noqa: BLE001
                input_errors.append(f"residual_rows[{idx}].iteration invalid: {exc}")
                continue
            row: dict[str, Any] = {"iteration": it}
            bad = False
            for k in REQUIRED_RESIDUALS:
                try:
                    val = finite_float(r.get(k), k)
                    if val < 0:
                        raise ValueError("negative residual")
                    row[k] = val
                except Exception as exc:  # noqa: BLE001
                    input_errors.append(f"residual_rows[{idx}].{k} invalid: {exc}")
                    bad = True
                    break
            if not bad:
                # validate any optional nut value too if supplied (nonfinite must not hide)
                if "nut" in r:
                    try:
                        nv = finite_float(r.get("nut"), "nut")
                        if nv < 0:
                            raise ValueError("negative nut residual")
                        row["nut"] = nv
                    except Exception as exc:  # noqa: BLE001
                        input_errors.append(f"residual_rows[{idx}].nut invalid: {exc}")
                        bad = True
                if not bad:
                    rows.append(row)
        rows.sort(key=lambda x: x["iteration"])
        init = None
        final = None
        if rows:
            first, last = rows[0], rows[-1]
            init = {k: first[k] for k in REQUIRED_RESIDUALS}
            final = {k: last[k] for k in REQUIRED_RESIDUALS}
        mass_pct = None
        if isinstance(mass_flow, Mapping) and mass_flow.get("status") == "measured":
            try:
                mass_pct = finite_float(mass_flow.get("abs_net_imbalance_to_rhoVA_pct"), "mass_imbalance_pct")
            except Exception:  # noqa: BLE001
                mass_pct = None
        yp_gate: dict[str, Any]
        if isinstance(y_plus, Mapping):
            dist = y_plus.get("distribution") if isinstance(y_plus.get("distribution"), Mapping) else None
            if dist is not None and dist.get("distribution_status") == "measured":
                yp_gate = dict(dist)
            else:
                avg = y_plus.get("area_weighted_avg") if isinstance(y_plus.get("area_weighted_avg"), Mapping) else {}
                mx = y_plus.get("facet_max") if isinstance(y_plus.get("facet_max"), Mapping) else {}
                yp_gate = {"distribution_status": "unmeasured", "area_weighted_avg": avg.get("value"), "facet_max": mx.get("value")}
        else:
            yp_gate = {"distribution_status": "unmeasured"}
        gate_hist = build_gate_history(force_history_seq, rows)
        if input_errors:
            return _fail_closed(input_errors, gate_hist=None, yp_gate=yp_gate, mass_pct=mass_pct, rows_used=rows)
        evaluation = V.evaluate_convergence(gate_hist, residuals_initial=init, residuals_final=final,
                                            mass_imbalance_pct=mass_pct, y_plus=yp_gate)
    except Exception as exc:  # noqa: BLE001
        return _fail_closed([f"gate assembly exception: {type(exc).__name__}: {exc}"])
    return {
        "schema_version": SCHEMA_VERSION,
        "evaluation": evaluation,
        "converged": evaluation.get("converged") is True,
        "label": evaluation.get("label"),
        "converged_from_gate": evaluation.get("converged") is True,
        "still_not_validation_level": True,
        "gate_coefficient_basis": GATE_COEFFICIENT_BASIS,
        "gate_yplus_input": yp_gate,
        "gate_mass_imbalance_pct": mass_pct,
        "residual_rows_used": {"count": len(rows), "first_iteration": rows[0]["iteration"] if rows else None,
                               "last_iteration": rows[-1]["iteration"] if rows else None},
        "history_entries": len(gate_hist),
        "paper_reference_used_in_gate": bool(evaluation.get("paper_reference_used_in_gate", False)),
        "frozen_module_sha256": frozen_sha,
        "input_errors": [],
    }


# ---------------------------------------------------------------------------
# Mass flow
# ---------------------------------------------------------------------------
def _coerce_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        try:
            f = float(value.strip())
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    if isinstance(value, Mapping):
        for key in ("value", "mass-flow", "mass-flow-rate", "mass_flow", "mass_flow_rate"):
            if key in value:
                return _coerce_float(value[key])
    if isinstance(value, (list, tuple)) and len(value) == 1:
        return _coerce_float(value[0])
    return None


def summarize_mass_flow(raw: Any, *, zones: Sequence[str] = FARFIELD_ZONES) -> dict[str, Any]:
    try:
        raw = to_jsonable(raw)
    except Exception:  # noqa: BLE001
        pass
    if not isinstance(raw, Mapping):
        return {"status": "unavailable", "reason": "mass-flow report is not per-zone mapping", "raw": raw,
                "units": "kg/s", "included_zones": list(zones), "conservation_verified": False}
    values: dict[str, float] = {}
    missing: list[str] = []
    for z in zones:
        val = _coerce_float(raw.get(z))
        if val is None:
            missing.append(z)
        else:
            values[z] = val
    if missing:
        return {"status": "unavailable", "reason": "missing/invalid per-zone mass flow; no partial sum", "missing_zones": missing,
                "raw": raw, "units": "kg/s", "included_zones": list(zones), "conservation_verified": False}
    vals = [values[z] for z in zones]
    alg = math.fsum(vals)
    abs_sum = math.fsum(abs(v) for v in vals)
    net_abs = abs(alg)
    ratio = net_abs / REFERENCE_RHO_V_A
    pct = ratio * 100.0
    return {
        "status": "measured", "units": "kg/s", "included_zones": list(zones),
        "per_zone_kg_s": values, "farfield_algebraic_sum_kg_s": alg, "farfield_abs_zone_sum_kg_s": abs_sum,
        "mass_imbalance_abs_kg_s": net_abs, "reference_mass_flow_kg_s": REFERENCE_RHO_V_A,
        "reference_basis": "rho_ref * V_ref * A_ref (pre-registered frozen constants)",
        "abs_net_imbalance_to_rhoVA_ratio": ratio, "abs_net_imbalance_to_rhoVA_pct": pct,
        "conservation_verified": False, "measurement_scope": "api_extraction_only",
        "legacy_relative_diagnostic_only": (abs(alg) / abs_sum) if abs_sum > 0 else None,
        "note": "API extraction success only; mass conservation gate uses |sum|/(rho*V*A) <=1% inside frozen evaluate_convergence; legacy relative diagnostic never used.",
        "raw": raw,
    }


def collect_mass_flow(session: Any, zones: Sequence[str] = FARFIELD_ZONES) -> dict[str, Any]:
    attempts: list[dict[str, Any]] = []
    candidates = [
        ("fluxes.get_mass_flow", lambda: session.settings.results.report.fluxes.get_mass_flow(domain="mixture", zones=list(zones), physics=["fluid"]),
         {"domain": "mixture", "zones": list(zones), "physics": ["fluid"]}),
        ("surface_integrals.get_mass_flow_rate(no report_of)", lambda: session.settings.results.report.surface_integrals.get_mass_flow_rate(surface_names=list(zones)),
         {"surface_names": list(zones)}),
        ("surface_integrals.get_mass_flow_rate(current_domain=mixture)", lambda: session.settings.results.report.surface_integrals.get_mass_flow_rate(surface_names=list(zones), current_domain="mixture"),
         {"surface_names": list(zones), "current_domain": "mixture"}),
    ]
    for name, call, args in candidates:
        t0 = time.perf_counter()
        try:
            raw = call()
            attempt = {"name": name, "args": args, "ok": True, "elapsed_s": round(time.perf_counter() - t0, 3)}
            summary = summarize_mass_flow(raw, zones=zones)
            attempt["status"] = summary.get("status")
            if summary.get("status") != "measured":
                attempt["reason"] = summary.get("reason")
                attempt["missing_zones"] = summary.get("missing_zones")
            attempts.append(attempt)
            if summary.get("status") == "measured":
                summary["selected_api"] = name
                summary["selected_args"] = args
                summary["api_attempts"] = attempts
                return summary
        except Exception as exc:  # noqa: BLE001
            attempts.append({"name": name, "args": args, "ok": False, "elapsed_s": round(time.perf_counter() - t0, 3),
                             "error": f"{type(exc).__name__}: {exc}"})
    return {"status": "unavailable", "reason": "no tested API returned finite per-zone kg/s for all six far-field zones",
            "units": "kg/s", "included_zones": list(zones), "api_attempts": attempts, "conservation_verified": False,
            "reference_mass_flow_kg_s": REFERENCE_RHO_V_A}


# ---------------------------------------------------------------------------
# Full-wall y+ samples: geometry areas, weighted distribution, live extraction
# ---------------------------------------------------------------------------
def _flatten_numbers(value: Any, out: list[float]) -> None:
    if hasattr(value, "tolist") and not isinstance(value, (str, bytes)):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        for item in value:
            _flatten_numbers(item, out)
        return
    if isinstance(value, bool) or value is None or isinstance(value, (str, bytes, Mapping)):
        raise ValueError(f"expected numeric sequence, got {type(value).__name__}: {value!r}")
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"expected numeric value, got {type(value).__name__}: {value!r}")
    out.append(float(value))


def flatten_numbers(value: Any) -> list[float]:
    out: list[float] = []
    _flatten_numbers(value, out)
    return out


def normalize_connectivity(connectivity: Any) -> list[list[int]]:
    """Parse flat [N,v0..vN,...] or list-of-face connectivity into face vertex-index lists."""
    if hasattr(connectivity, "tolist") and not isinstance(connectivity, (str, bytes)):
        connectivity = connectivity.tolist()
    if isinstance(connectivity, Mapping):
        for key in ("faces", "connectivity", "flat"):
            if key in connectivity:
                connectivity = connectivity[key]
                break
        else:
            raise ValueError(f"connectivity mapping has no recognized key: {list(connectivity)[:5]}")
    if not isinstance(connectivity, (list, tuple)) or len(connectivity) == 0:
        raise ValueError("connectivity is empty or not a sequence")
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in connectivity):
        flat = connectivity
        faces: list[list[int]] = []
        i = 0
        while i < len(flat):
            n_raw = flat[i]
            if isinstance(n_raw, bool) or not isinstance(n_raw, (int, float)) or not math.isfinite(float(n_raw)) or float(n_raw) != int(n_raw):
                raise ValueError(f"flat connectivity vertex count invalid at {i}: {n_raw!r}")
            n = int(n_raw)
            if n < 3:
                raise ValueError(f"face has <3 vertices at flat index {i}: {n}")
            if i + 1 + n > len(flat):
                raise ValueError(f"flat connectivity truncated at flat index {i}: expected {n} indices")
            faces.append([int(x) for x in flat[i + 1:i + 1 + n]])
            i += 1 + n
        if not faces:
            raise ValueError("no faces parsed from flat connectivity")
        return faces
    faces = []
    for f in connectivity:
        if hasattr(f, "tolist"):
            f = f.tolist()
        if not isinstance(f, (list, tuple)) or len(f) < 3:
            raise ValueError(f"face connectivity entry invalid: {f!r}")
        faces.append([int(x) for x in f])
    if not faces:
        raise ValueError("no faces parsed from connectivity")
    return faces


def normalize_vertices(vertices: Any) -> list[list[float]]:
    if hasattr(vertices, "tolist") and not isinstance(vertices, (str, bytes)):
        vertices = vertices.tolist()
    if not isinstance(vertices, (list, tuple)) or len(vertices) < 3:
        raise ValueError("vertices must be a non-empty sequence of 3-vectors")
    out: list[list[float]] = []
    for i, v in enumerate(vertices):
        if hasattr(v, "tolist"):
            v = v.tolist()
        if not isinstance(v, (list, tuple)) or len(v) != 3:
            raise ValueError(f"vertex {i} is not a 3-vector: {v!r}")
        out.append([finite_float(c, f"vertices[{i}]") for c in v])
    return out


def compute_face_areas(vertices: Any, connectivity: Any) -> tuple[list[float], list[list[int]]]:
    """Polygon face areas (m^2, solver length unit) from vertices and connectivity."""
    verts = normalize_vertices(vertices)
    faces = normalize_connectivity(connectivity)
    areas: list[float] = []
    for fi, face in enumerate(faces):
        if any(idx < 0 or idx >= len(verts) for idx in face):
            raise ValueError(f"face {fi} has out-of-range vertex index: {face[:8]}")
        nx = ny = nz = 0.0
        for j in range(len(face)):
            a = verts[face[j]]
            b = verts[face[(j + 1) % len(face)]]
            nx += a[1] * b[2] - a[2] * b[1]
            ny += a[2] * b[0] - a[0] * b[2]
            nz += a[0] * b[1] - a[1] * b[0]
        area = 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)
        if not math.isfinite(area):
            raise ValueError(f"face {fi} area is non-finite")
        areas.append(area)
    return areas, faces


def summarize_weighted_yplus(values: Sequence[float], weights: Sequence[float], *, target_y_plus: float = 0.5,
                             sampling_basis: str = "supplied samples", extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Weighted full-distribution summary from validated sample/weight arrays."""
    try:
        target = finite_float(target_y_plus, "target_y_plus")
        if target <= 0:
            raise ValueError("target_y_plus must be > 0")
        vals = [finite_float(v, "y_plus sample") for v in values]
        wts = [finite_float(w, "weight") for w in weights]
        if len(vals) != len(wts) or not vals:
            raise ValueError("values/weights empty or length mismatch")
        if any(v < 0 for v in vals):
            raise ValueError("negative y-plus sample is physically invalid")
        if any(w < 0 for w in wts):
            raise ValueError("negative area weight")
        pairs = [(v, w) for v, w in zip(vals, wts) if w > 0.0]
        if not pairs:
            raise ValueError("no positive area weights")
        if len(pairs) != len(vals):
            vals = [p[0] for p in pairs]
            wts = [p[1] for p in pairs]
        pairs.sort(key=lambda p: p[0])
        total_w = math.fsum(w for _, w in pairs)
        if not math.isfinite(total_w) or total_w <= 0.0:
            raise ValueError("total weight is not positive/finite")

        def quant(q: float) -> float:
            acc = 0.0
            for v, w in pairs:
                acc += w
                if acc / total_w >= q - 1e-15:
                    return v
            return pairs[-1][0]

        edges = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.75, 1.0, 1.5, 2.0, 5.0, 10.0, math.inf]
        hist = []
        for i in range(len(edges) - 1):
            lo, hi = edges[i], edges[i + 1]
            wbin = math.fsum(w for v, w in pairs if (lo <= v < hi) or (math.isinf(hi) and v >= lo))
            hist.append({"lower": lo, "upper": None if math.isinf(hi) else hi, "weight_fraction": wbin / total_w})
        area_le = math.fsum(w for v, w in pairs if v <= target) / total_w
        weighted_mean = math.fsum(v * w for v, w in pairs) / total_w
        out: dict[str, Any] = {
            "status": "measured", "distribution_status": "measured", "variable": "y-plus",
            "target_y_plus": target, "sampling_basis": sampling_basis,
            "count": len(pairs), "min": pairs[0][0], "max": pairs[-1][0],
            "mean_area_weighted": weighted_mean, "mean_unweighted": math.fsum(v for v, _ in pairs) / len(pairs),
            "quantiles_weighted": {"p50": quant(0.50), "p90": quant(0.90), "p95": quant(0.95), "p99": quant(0.99), "p999": quant(0.999)},
            "area_fraction_le_target": area_le, "area_fraction_gt_target": 1.0 - area_le,
            "histogram": hist, "total_weight": total_w,
            "max_le_target": pairs[-1][0] <= target,
            "note": "Computed from actual live/fake wall field samples and geometric weights only; no values fabricated.",
        }
        if extra:
            out.update(to_jsonable(dict(extra)))
        return out
    except Exception as exc:  # noqa: BLE001
        return {"status": "needs_data", "distribution_status": "unmeasured", "variable": "y-plus",
                "target_y_plus": float(target_y_plus) if isinstance(target_y_plus, (int, float)) and not isinstance(target_y_plus, bool) else None,
                "reason": f"invalid full-wall y+ samples/geometry: {type(exc).__name__}: {exc}",
                "sampling_basis": sampling_basis}


def summarize_yplus_from_surface(vertices: Any, connectivity: Any, values: Any, *, node_value: bool,
                                 target_y_plus: float = 0.5) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Summarize y+ field values with face-area (or nodal incident-area) weights.

    Returns (summary, full_payload_or_None).  full_payload is only returned when the
    distribution is validly measured, for optional gzip evidence export.
    """
    try:
        areas, faces = compute_face_areas(vertices, connectivity)
        verts = normalize_vertices(vertices)
        vals = flatten_numbers(values)
        if any(v < 0 or not math.isfinite(v) for v in vals):
            raise ValueError("y-plus values contain negative/non-finite entries")
        if node_value:
            if len(vals) != len(verts):
                raise ValueError(f"nodal y+ count {len(vals)} != vertex count {len(verts)}")
            weights = [0.0] * len(verts)
            for face, area in zip(faces, areas):
                share = area / len(face)
                for idx in face:
                    weights[idx] += share
            kept_vals = [v for v, w in zip(vals, weights) if w > 0.0]
            kept_weights = [w for w in weights if w > 0.0]
            basis = f"nodal y-plus with per-vertex incident face-area share (n_vertices={len(verts)}, n_faces={len(faces)})"
            extra = {"n_vertices": len(verts), "n_faces": len(faces), "unreferenced_or_zero_weight_vertices": len(verts) - len(kept_vals), "weight_basis": "m2_incident_area_share"}
            summary = summarize_weighted_yplus(kept_vals, kept_weights, target_y_plus=target_y_plus, sampling_basis=basis, extra=extra)
        else:
            if len(vals) != len(areas):
                raise ValueError(f"face y+ count {len(vals)} != face count {len(areas)}")
            kept_vals = [v for v, w in zip(vals, areas) if w > 0.0]
            kept_weights = [w for w in areas if w > 0.0]
            basis = f"per-face y-plus with polygon face area from mesh vertices/connectivity (n_faces={len(faces)})"
            extra = {"n_vertices": len(verts), "n_faces": len(faces), "zero_area_faces_excluded": len(areas) - len(kept_weights), "weight_basis": "m2_face_area"}
            summary = summarize_weighted_yplus(kept_vals, kept_weights, target_y_plus=target_y_plus, sampling_basis=basis, extra=extra)
        if summary.get("distribution_status") != "measured":
            return summary, None
        payload = {
            "schema_version": SCHEMA_VERSION, "variable": "y-plus", "node_value": bool(node_value),
            "sampling_basis": summary.get("sampling_basis"), "target_y_plus": target_y_plus,
            "vertices": verts, "faces": faces, "face_areas_m2": areas,
            "yplus_values": vals, "summary": summary,
        }
        return summary, payload
    except Exception as exc:  # noqa: BLE001
        return {"status": "needs_data", "distribution_status": "unmeasured", "variable": "y-plus",
                "target_y_plus": target_y_plus, "reason": f"{type(exc).__name__}: {exc}"}, None


def _as_plain(value: Any) -> Any:
    return value.tolist() if hasattr(value, "tolist") and not isinstance(value, (str, bytes)) else value


def _surface_attr(sd: Any, names: Sequence[str]) -> Any:
    for name in names:
        if isinstance(sd, Mapping) and name in sd:
            return sd[name]
        if hasattr(sd, name):
            return getattr(sd, name)
    if isinstance(sd, Mapping):
        for k, v in sd.items():
            if str(getattr(k, "value", k)).lower() in [n.lower() for n in names]:
                return v
    raise KeyError(f"surface data has none of {list(names)}; type={type(sd).__name__}")


def _extract_payload(raw: Any, key: str) -> Any:
    if isinstance(raw, Mapping):
        if key in raw:
            return raw[key]
        if len(raw) == 1:
            return next(iter(raw.values()))
        raise KeyError(f"surface key {key!r} absent; keys={list(raw.keys())[:8]}")
    return raw


def _yplus_stat(session: Any, method: str, args: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"api": f"sess.settings.results.report.surface_integrals.{method}", "args": dict(args), "status": "unavailable"}
    try:
        raw = getattr(session.settings.results.report.surface_integrals, method)(**args)
        out["raw"] = to_jsonable(raw)
        if isinstance(raw, Mapping):
            if WALL_ZONE in raw:
                val, key = finite_float(raw[WALL_ZONE], "y+"), WALL_ZONE
            elif "Net" in raw and len([k for k in raw if str(k) != "Net"]) == 0:
                val, key = finite_float(raw["Net"], "y+"), "Net"
            else:
                raise KeyError(f"wall key {WALL_ZONE!r} absent; keys={list(raw.keys())}")
            out.update({"value": val, "source_key": key, "status": "measured"})
        else:
            raise ValueError(f"unexpected y+ report type {type(raw).__name__}")
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def collect_yplus(session: Any, wall_zone: str = WALL_ZONE, *, target_y_plus: float = 0.5,
                  save_full_path: Path | str | None = None) -> dict[str, Any]:
    """Collect aggregate y+ AND attempt full-wall field distribution via PyFluent field_data.

    Aggregates alone are recorded as aggregates; distribution stays 'unmeasured' unless actual
    field values + geometry yield a valid weighted distribution.  Never fabricates samples.
    """
    args = {"surface_names": [wall_zone], "report_of": "y-plus"}
    avg = _yplus_stat(session, "get_area_weighted_avg", args)
    mx = _yplus_stat(session, "get_facet_max", args)
    section: dict[str, Any] = {
        "status": "unavailable", "variable": "y-plus", "wall_zone": wall_zone, "units": "dimensionless",
        "area_weighted_avg": avg, "facet_max": mx,
        "distribution": {"status": "needs_data", "distribution_status": "unmeasured", "variable": "y-plus",
                         "reason": "full-wall field extraction not attempted/failed"},
        "field_data_attempts": [], "reference_yplus_is_not_measurement": True,
    }
    try:
        from ansys.fluent.core.fields.field_data_interfaces import (  # type: ignore
            ScalarFieldDataRequest, SurfaceDataType, SurfaceFieldDataRequest,
        )
    except Exception as exc:  # noqa: BLE001
        section["distribution"]["reason"] = f"PyFluent field_data request classes unavailable: {type(exc).__name__}: {exc}"
        section["status"] = "partial" if any(s.get("status") == "measured" for s in (avg, mx)) else "unavailable"
        return section
    try:
        fields_obj = getattr(session, "fields", None)
        fd = getattr(fields_obj, "field_data", None) if fields_obj is not None else None
        if fd is None:
            fd = getattr(session, "field_data", None)
        if fd is None:
            raise RuntimeError("session has neither fields.field_data nor field_data")
        allowed: list[str] = []
        try:
            sf = getattr(fd, "scalar_fields", None)
            allowed = [str(x) for x in (sf() if callable(sf) else sf.allowed_values())]
        except Exception:  # noqa: BLE001
            allowed = []
        yp_names = [n for n in allowed if re.sub(r"[^a-z+]", "", n.lower()) in ("yplus", "y+")]
        candidates: list[str] = []
        for n in ["y-plus"] + yp_names + ["y_plus", "yplus"]:
            if n not in candidates:
                candidates.append(n)
        geom_raw = fd.get_field_data(SurfaceFieldDataRequest(
            data_types=[SurfaceDataType.Vertices, SurfaceDataType.FacesConnectivity],
            surfaces=[wall_zone], flatten_connectivity=True,
        ))
        sd = _extract_payload(geom_raw, wall_zone)
        vertices = _as_plain(_surface_attr(sd, ("vertices", "Vertices")))
        connectivity = _as_plain(_surface_attr(sd, ("connectivity", "faces", "FacesConnectivity")))
        attempts: list[dict[str, Any]] = section["field_data_attempts"]
        best: tuple[dict[str, Any], dict[str, Any]] | None = None
        for fname in candidates[:4]:
            for node_flag in (False, True):
                att: dict[str, Any] = {"field_name": fname, "node_value": node_flag, "boundary_value": True}
                try:
                    raw = fd.get_field_data(ScalarFieldDataRequest(
                        field_name=fname, surfaces=[wall_zone], node_value=node_flag, boundary_value=True,
                    ))
                    vals = _extract_payload(raw, wall_zone)
                    vals_list = flatten_numbers(vals)
                    att["values_count"] = len(vals_list)
                    summary, payload = summarize_yplus_from_surface(vertices, connectivity, vals_list, node_value=node_flag, target_y_plus=target_y_plus)
                    att["status"] = summary.get("status")
                    att["reason"] = summary.get("reason")
                    attempts.append(att)
                    if summary.get("distribution_status") == "measured" and payload is not None:
                        best = (summary, payload)
                        att["selected"] = True
                        break
                except Exception as exc:  # noqa: BLE001
                    att["status"] = "error"
                    att["error"] = f"{type(exc).__name__}: {exc}"
                    attempts.append(att)
                if len(attempts) >= 8:
                    break
            if best is not None:
                break
        if best is not None:
            summary, payload = best
            if save_full_path is not None:
                try:
                    payload["wall_zone"] = wall_zone
                    payload["field_name"] = attempts[-1].get("field_name")
                    payload["schema_version"] = SCHEMA_VERSION
                    facts = write_gzip_json_new(Path(save_full_path), payload)
                    summary["full_samples_file"] = facts
                except Exception as exc:  # noqa: BLE001
                    summary["full_samples_file_error"] = f"{type(exc).__name__}: {exc}"
            section["distribution"] = summary
        else:
            section["distribution"] = {"status": "needs_data", "distribution_status": "unmeasured", "variable": "y-plus",
                                       "reason": "no field sample arrangement yielded finite y+ values matching wall face/node geometry",
                                       "attempts_count": len(attempts)}
        section["available_yplus_field_names"] = [n for n in allowed if re.sub(r"[^a-z+]", "", n.lower()) in ("yplus", "y+")]
    except Exception as exc:  # noqa: BLE001
        section["distribution"] = {"status": "needs_data", "distribution_status": "unmeasured", "variable": "y-plus",
                                   "reason": f"field extraction failed: {type(exc).__name__}: {exc}",
                                   "attempts_count": len(section.get("field_data_attempts") or [])}
    measured = [s.get("status") == "measured" for s in (avg, mx)]
    dist_ok = isinstance(section.get("distribution"), Mapping) and section["distribution"].get("distribution_status") == "measured"
    section["status"] = "measured" if all(measured) and dist_ok else ("partial" if any(measured) or dist_ok else "unavailable")
    return section


# ---------------------------------------------------------------------------
# Hypothesis/confirmed comparison + bounded completion gate
# ---------------------------------------------------------------------------
def apply_mapping_to_vector(vq: Mapping[str, Any], mapping: Mapping[str, Any]) -> dict[str, Any]:
    """Multiply vector quantities by a mapping for the NON-CONFIRMED hypothesis display view only.

    Never used to produce paper coefficients: confirmed paper values come exclusively from the
    frozen ``arl4929_validation.convert_total_force_moment_to_paper``. Bool/str/None signs and
    non-finite quantities are rejected as missing.
    """
    out: dict[str, Any] = {"mapping_name": mapping.get("name"), "confirmed": mapping.get("confirmed") is True,
                           "assumption_only": bool(mapping.get("assumption_only"))}
    vals: dict[str, float] = {}
    for sym in ("CX", "CN", "CY", "Cl", "Cm", "Cn"):
        spec = mapping.get(sym)
        if not isinstance(spec, Mapping):
            out["missing"] = out.get("missing", []) + [sym]
            continue
        q = spec.get("quantity")
        sign = spec.get("sign")
        if q not in vq or isinstance(sign, bool) or sign not in (-1.0, 1.0, -1, 1):
            out["missing"] = out.get("missing", []) + [sym]
            continue
        try:
            vals[sym] = float(sign) * finite_float(vq[q], q)
        except Exception:  # noqa: BLE001
            out["missing"] = out.get("missing", []) + [sym]
    out["values"] = vals
    return out


def validate_explicit_mapping(axis_mapping: Any) -> dict[str, Any]:
    """Strictly validate an explicit mapping using the frozen validator (rejects bool signs)."""
    if not isinstance(axis_mapping, Mapping):
        return {"ok": False, "missing": ["axis_mapping must be a mapping"]}
    try:
        mapping, missing = V._validate_axis_mapping(axis_mapping)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "missing": [f"axis_mapping validation error: {type(exc).__name__}: {exc}"]}
    if mapping is None or missing:
        return {"ok": False, "missing": list(missing or ["axis_mapping invalid"])}
    return {"ok": True, "missing": []}


def _paper_conversion_from_vector_quantities(vq: Mapping[str, Any], axis_mapping: Mapping[str, Any]) -> dict[str, Any]:
    """Recover frozen conversion from vector quantities; paper output is whatever frozen returns.

    This helper does not implement a second mapping formula: it reconstructs F/M in the frozen
    vector basis, calls the frozen converter, verifies the returned vector quantities match the
    supplied ones, and returns the frozen result unchanged (needs_data on any mismatch/invalid mapping).
    """
    try:
        bcx = finite_float(vq.get("body_Cx"), "body_Cx")
        bcy = finite_float(vq.get("body_Cy"), "body_Cy")
        bcz = finite_float(vq.get("body_Cz"), "body_Cz")
        cmx = finite_float(vq.get("CMx_xref"), "CMx_xref")
        cmy = finite_float(vq.get("CMy_xref"), "CMy_xref")
        cmz = finite_float(vq.get("CMz_xref"), "CMz_xref")
        F = [bcx * QA_N, bcy * QA_N, bcz * QA_N]
        M = [cmx * ROLL_DENOM_NM, cmy * ROLL_DENOM_NM, cmz * ROLL_DENOM_NM]
        conv = V.convert_total_force_moment_to_paper(
            F, M, [0.0, 0.0, 0.0], alpha_deg=ALPHA_DEG, alpha_sign=ALPHA_SIGN,
            q_times_area_N=QA_N, moment_ref_length_m=D_M, new_center_m=[0.0, 0.0, 0.0],
            axis_mapping=axis_mapping,
        )
        cv = conv.get("computed_vector_quantities") if isinstance(conv, Mapping) else None
        if not isinstance(cv, Mapping):
            return {"status": "needs_data", "missing": ["frozen_vector_conversion"], "reason": "frozen converter returned no vector quantities"}
        for key in ("body_Cx", "body_Cy", "body_Cz", "CMx_xref", "CMy_xref", "CMz_xref"):
            got = finite_float(cv.get(key), key)
            want = finite_float(vq.get(key), key)
            if abs(got - want) > 1e-9 * max(1.0, abs(want)):
                return {"status": "needs_data", "missing": ["vector_quantities_consistency"],
                        "reason": f"supplied vector quantity {key} is inconsistent with frozen conversion"}
        return conv
    except Exception as exc:  # noqa: BLE001
        return {"status": "needs_data", "missing": ["vector_quantities_or_mapping"], "reason": f"{type(exc).__name__}: {exc}"}


def build_paper_comparison(vector_quantities: Mapping[str, Any] | None = None, *,
                           force_moment_analysis: Mapping[str, Any] | None = None,
                           axis_mapping: Mapping[str, Any] | None = None,
                           hypothesis_mapping: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return paper reference vs raw/vector values; confirmed paper symbols come only from frozen conversion.

    ``force_moment_analysis`` is the dict returned by ``collect_force_moment``/``analyze_force_moment_raw``;
    its frozen ``conversion`` result is preferred.  When only vector quantities are supplied with
    an explicit ``axis_mapping``, the frozen converter is called on the reconstructed vector basis and
    its output is used verbatim.  Invalid/incomplete/unconfirmed mappings (including bool signs) yield
    needs_data and null paper coefficients.  ``hypothesis_view`` always stays confirmed=False.
    """
    paper = copy.deepcopy(V.PAPER_REFERENCE["static_coefficients"])
    deriv = copy.deepcopy(V.PAPER_REFERENCE["derivative_coefficients_optional"])
    if vector_quantities is None and isinstance(force_moment_analysis, Mapping):
        maybe_vq = force_moment_analysis.get("vector_quantities")
        if isinstance(maybe_vq, Mapping):
            vector_quantities = maybe_vq
    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "paper_reference_static": paper, "paper_reference_derivatives": deriv,
        "paper_reference_flags": copy.deepcopy(V.PAPER_REFERENCE_FLAGS),
        "our_raw_vector_quantities": copy.deepcopy(vector_quantities) if isinstance(vector_quantities, Mapping) else None,
        "paper_symbol_status": "needs_data",
        "paper_coefficients": None,
        "hypothesis_view": None,
        "reference_kind": "adjacent_cfd_reference_not_validation",
        "paper_values_never_used_in_convergence_gate": True,
        "note": "Paper values are comparison references only. Raw/vector quantities are coordinate-explicit; paper-symbol names require a confirmed axis/sign mapping. Hypothesis view is explicitly unconfirmed and must not be cited as paper-validated coefficients.",
    }
    if isinstance(vector_quantities, Mapping):
        conv: Mapping[str, Any] | None = None
        if isinstance(force_moment_analysis, Mapping) and isinstance(force_moment_analysis.get("conversion"), Mapping):
            conv = force_moment_analysis["conversion"]
            if conv.get("status") != "computed_under_supplied_mapping" and axis_mapping is not None:
                conv = _paper_conversion_from_vector_quantities(vector_quantities, axis_mapping)
        elif axis_mapping is not None:
            conv = _paper_conversion_from_vector_quantities(vector_quantities, axis_mapping)
        if (isinstance(conv, Mapping) and conv.get("status") == "computed_under_supplied_mapping"
                and conv.get("mapping_confirmed_by_caller") is True and isinstance(conv.get("paper_coefficients"), Mapping)):
            # Use frozen converter output verbatim; no wrapper-side paper formula.
            pc = copy.deepcopy(conv["paper_coefficients"])
            out["paper_symbol_status"] = "computed_under_supplied_confirmed_mapping"
            out["paper_coefficients"] = pc
            out["mapping_used"] = copy.deepcopy(conv.get("mapping_used"))
            out["still_not_validated"] = True
            out["secant_derivatives"] = copy.deepcopy(conv.get("secant_derivatives"))
            out["paper_conversion_source"] = "frozen arl4929_validation.convert_total_force_moment_to_paper"
            out["paper_frozen_note"] = conv.get("note")
        else:
            out["paper_symbol_status"] = "needs_data"
            out["paper_coefficients"] = None
            out["paper_conversion_source"] = "frozen module did not return computed_under_supplied_mapping"
            if isinstance(conv, Mapping):
                out["paper_conversion_missing"] = copy.deepcopy(conv.get("missing"))
                out["paper_conversion_reason"] = conv.get("reason")
        hm = copy.deepcopy(hypothesis_mapping) if isinstance(hypothesis_mapping, Mapping) else copy.deepcopy(HYPOTHESIS_MAPPINGS[0])
        hm["confirmed"] = False
        hm["assumption_only"] = True
        applied_h = apply_mapping_to_vector(vector_quantities, hm)
        if "missing" not in applied_h:
            hv = dict(applied_h["values"])
            xcp_h = V.xcp_from_coefficients(hv.get("Cm"), hv.get("CN"), float(V.X_REF_CAL))
            hv["xcp_cal"] = xcp_h.get("xcp_cal") if xcp_h.get("status") == "computed" else None
            out["hypothesis_view"] = {
                "status": "declared_assumption_not_confirmed", "confirmed": False, "assumption_only": True,
                "mapping": copy.deepcopy(hm), "assumed_paper_symbols": hv,
                "secant_derivatives": V.secant_derivatives(hv, ALPHA_DEG, SPIN_PD_OVER_2V),
                "still_not_validated": True,
                "warning": "DISPLAY-ONLY HYPOTHESIS VIEW: axis/sign mapping is NOT confirmed; do not present as paper-confirmed six coefficients or validation.",
            }
        f = out["paper_reference_flags"]
        out["comparison_rows"] = [
            {"symbol": sym, "paper_value": paper.get(sym), "our_confirmed_value": (out["paper_coefficients"] or {}).get(sym),
             "our_hypothesis_value": (out["hypothesis_view"] or {}).get("assumed_paper_symbols", {}).get(sym),
             "status": "confirmed_mapping" if out["paper_coefficients"] else "needs_confirmed_axis_mapping",
             "reference_kind": f.get("reference_kind"), "is_validation_level": f.get("is_validation_level")}
            for sym in ("CX", "CY", "CN", "Cl", "Cm", "Cn")
        ]
        out["reference_flags_echo"] = {k: f.get(k) for k in ("reference_kind", "is_validation_level", "is_experimental_measurement", "geometry_pointwise_identity_confirmed", "reynolds_similarity_confirmed", "not_for_convergence_criteria")}
    return out


def evaluate_completion_gate(rec: Mapping[str, Any], *, iterations_requested: int, chunk: int, offset: int,
                             wall_limit_s: float, require_yplus_measured: bool = False) -> dict[str, Any]:
    """Bounded completion gate only; convergence is judged separately by frozen evaluate_convergence."""
    reasons: list[str] = []
    if rec.get("error"):
        reasons.append(f"run error: {rec.get('error')}")
    if rec.get("wall_time_exceeded") or rec.get("timed_out"):
        reasons.append("wall_time_exceeded/timed_out flag set")
    sg = rec.get("setup_gate")
    if not isinstance(sg, Mapping) or sg.get("ok") is not True:
        reasons.append(f"setup readback gate not ok: {sg!r}")
    init = rec.get("initialize")
    if isinstance(init, Mapping) and init.get("error"):
        reasons.append(f"initialize error: {init.get('error')}")
    done = rec.get("iterations_added", rec.get("iterations_completed"))
    if done != iterations_requested:
        reasons.append(f"iterations_added={done!r} != requested {iterations_requested}")
    if rec.get("iterate_errors"):
        reasons.append(f"iterate_errors present: {rec.get('iterate_errors')!r}")
    expected_chunks = (int(iterations_requested) + int(chunk) - 1) // int(chunk)
    hist = rec.get("force_history")
    if not isinstance(hist, list) or len(hist) != expected_chunks:
        reasons.append(f"force_history length {len(hist) if isinstance(hist, list) else None!r} != expected {expected_chunks}")
    else:
        added = 0
        for idx, entry in enumerate(hist):
            if not isinstance(entry, Mapping):
                reasons.append(f"force_history[{idx}] not an object")
                continue
            step = min(int(chunk), int(iterations_requested) - idx * int(chunk))
            added += step
            if entry.get("added_iterations") != step or entry.get("added_total") != added:
                reasons.append(f"force_history[{idx}] added counts mismatch")
            if entry.get("iteration") != int(offset) + added:
                reasons.append(f"force_history[{idx}].iteration={entry.get('iteration')!r} != offset+added={int(offset) + added}")
            fm = entry.get("force_moment")
            if not isinstance(fm, Mapping) or fm.get("status") != "ok_raw":
                reasons.append(f"force_history[{idx}] lacks usable raw force/moment")
    fm_final = rec.get("force_moment_final")
    if not isinstance(fm_final, Mapping) or fm_final.get("status") != "ok_raw":
        reasons.append("force_moment_final lacks usable raw force/moment")
    for key in ("mass_flow", "y_plus"):
        if not isinstance(rec.get(key), Mapping):
            reasons.append(f"{key} missing/not object")
    if require_yplus_measured and not (isinstance(rec.get("y_plus"), Mapping) and rec["y_plus"].get("distribution", {}).get("distribution_status") == "measured"):
        reasons.append("full-wall y+ distribution not measured")
    save_case = rec.get("save_case")
    if not isinstance(save_case, Mapping) or save_case.get("ok") is not True:
        reasons.append(f"save_case not ok: {save_case!r}")
    entries = rec.get("result_files") if isinstance(rec.get("result_files"), list) else []
    by_role = {str(e.get("role")): e for e in entries if isinstance(e, Mapping)}
    for role in ("case", "data"):
        e = by_role.get(role)
        if not e:
            reasons.append(f"result_files missing role {role}")
        elif not isinstance(e.get("bytes"), int) or e["bytes"] <= 0:
            reasons.append(f"result_files role {role} empty/nonpositive bytes")
        elif e.get("fresh") is not True:
            reasons.append(f"result_files role {role} not marked fresh")
    for key in ("save_error", "lock_error", "cleanup_error"):
        if rec.get(key):
            reasons.append(f"{key}: {rec.get(key)}")
    cleanup = rec.get("cleanup")
    cleanup_ok = bool(isinstance(cleanup, Mapping) and cleanup.get("ok") is True
                      and not cleanup.get("error") and not cleanup.get("own_extra_error")
                      and not cleanup.get("residue_error"))
    if not cleanup_ok:
        reasons.append(f"cleanup not clean: {cleanup!r}")
    residue_ok = rec.get("residue_after") == []
    if not residue_ok:
        reasons.append(f"residue_after not empty: {rec.get('residue_after')!r}")
    # Scratch-tree cleanup is a required completion gate item; missing/legacy/unknown
    # fields fail closed.  A failed rmtree must never be reported as a fully clean run.
    sc = rec.get("scratch_cleanup")
    scratch_error = rec.get("scratch_cleanup_error")
    if isinstance(sc, Mapping):
        sc_ok = bool(sc.get("ok") is True and not sc.get("error") and not scratch_error)
        sc_detail = {"ok": sc.get("ok"), "error": sc.get("error"), "top_error": scratch_error}
    else:
        sc_ok = False
        sc_detail = {"missing_or_invalid": True, "top_error": scratch_error}
    if not sc_ok:
        reasons.append(f"scratch_cleanup_failed: {sc_detail!r}")
    cleanup_complete = bool(cleanup_ok and residue_ok and sc_ok)
    partial_cleanup = bool((not cleanup_complete) and (cleanup_ok or residue_ok or sc_ok))
    elapsed = rec.get("elapsed_s")
    if not isinstance(elapsed, (int, float)) or isinstance(elapsed, bool) or not math.isfinite(float(elapsed)):
        reasons.append(f"elapsed_s missing/invalid: {elapsed!r}")
    elif float(elapsed) > float(wall_limit_s) + 1e-6:
        reasons.append(f"elapsed_s {elapsed!r} > wall limit {wall_limit_s!r}")
    cleanup_prefixes = ("cleanup not clean", "residue_after not empty", "scratch_cleanup_failed")
    non_cleanup_failures = [r for r in reasons if not str(r).startswith(cleanup_prefixes)]
    return {"ok": not reasons, "failures": reasons, "non_cleanup_failures": non_cleanup_failures,
            "non_cleanup_gate_ok": not non_cleanup_failures,
            "scratch_cleanup_complete": sc_ok, "cleanup_complete": cleanup_complete,
            "partial_cleanup": partial_cleanup,
            "bounded_completion_only": True, "convergence_not_judged_here": True,
            "note": "ok=true means bounded run/save/cleanup gates pass only; convergence is the separate frozen gate label."}


def finalize_solver_result(rec: dict[str, Any], *, plan: Mapping[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
    """Attach completion + convergence + paper comparison from recorded evidence (pure)."""
    out = rec
    out["schema_version"] = SCHEMA_VERSION
    out["validation_level_claimed"] = False
    out["convergence_claimed"] = False
    out["label"] = "bounded_unconverged"
    rows = out.get("residual_history") if isinstance(out.get("residual_history"), list) else []
    conv = evaluate_final_convergence(
        force_history=out.get("force_history") if isinstance(out.get("force_history"), list) else [],
        residual_rows=rows, mass_flow=out.get("mass_flow"), y_plus=out.get("y_plus"),
    )
    out["convergence_gate"] = conv
    fm_final = out.get("force_moment_final")
    vq = fm_final.get("vector_quantities") if isinstance(fm_final, Mapping) else None
    axis_mapping = out.get("explicit_axis_mapping") if isinstance(out.get("explicit_axis_mapping"), Mapping) else None
    out["paper_comparison"] = build_paper_comparison(
        vq, force_moment_analysis=fm_final if isinstance(fm_final, Mapping) else None, axis_mapping=axis_mapping,
    )
    wall = timeout_s if timeout_s is not None else plan.get("budget", {}).get("this_stage_wall_timeout_s", SOLVER_WALL_TIMEOUT_S)
    bounded = evaluate_completion_gate(out, iterations_requested=int(plan.get("budget", {}).get("iterations_requested", 0)),
                                       chunk=int(plan.get("budget", {}).get("chunk", CHUNK)), offset=0,
                                       wall_limit_s=float(wall), require_yplus_measured=False)
    out["bounded_completion_gate"] = bounded
    computed_converged = conv.get("converged") is True
    out["converged"] = bool(computed_converged and bounded.get("ok") is True
                            and not out.get("error") and not out.get("timed_out") and not out.get("wall_time_exceeded"))
    out["convergence_evaluation_only"] = computed_converged
    if computed_converged and not out["converged"]:
        out["convergence_suppressed_reason"] = "run did not pass bounded completion/save/cleanup gates; convergence not claimed"
    out["label"] = "converged_all_preregistered_criteria_passed" if out["converged"] else "bounded_unconverged"
    out["convergence_claimed"] = bool(out["converged"])
    out["still_not_validation_level"] = True
    if out.get("timed_out") or out.get("wall_time_exceeded"):
        out["run_outcome"] = "timeout"
    elif bounded.get("ok") is True and not out.get("error"):
        out["run_outcome"] = "bounded_complete"
    elif bounded.get("non_cleanup_gate_ok") is True and bounded.get("cleanup_complete") is not True:
        out["run_outcome"] = "bounded_complete_cleanup_failed"
    else:
        out["run_outcome"] = "failed_or_incomplete"
    out["ok"] = bool(bounded.get("ok") is True and not out.get("error") and not out.get("timed_out") and not out.get("wall_time_exceeded"))
    out["bounded_complete_not_converged"] = bool(out["ok"] and not out["converged"])
    out["solver_data_valid"] = bool(bounded.get("non_cleanup_gate_ok") is True
                                    and not out.get("error") and not out.get("timed_out") and not out.get("wall_time_exceeded"))
    out["cleanup_complete"] = bounded.get("cleanup_complete") is True
    out["partial_cleanup"] = bounded.get("partial_cleanup") is True
    out["scratch_cleanup_complete"] = bounded.get("scratch_cleanup_complete") is True
    out["allowed_claim"] = (
        "满足冻结预注册判据的 alpha=2 相邻参考结果（仍非验证级/实验验证）" if out["converged"] and out["ok"]
        else ("有界未收敛的 alpha=2 对照结果（仅工程参考）" if out["ok"]
              else ("求解数据有效但清理未完成的 alpha=2 有界未收敛工程对照（不得称运行完全成功/验证级）"
                    if out["solver_data_valid"] and out["partial_cleanup"]
                    else "未完成/失败/超时的 alpha=2 试算（不得作为结果结论）"))
    )
    return out


def evaluate_postprocess_checks(rec: Mapping[str, Any], *, timeout_s: float) -> dict[str, Any]:
    """Pure read-only postprocess completion gate (cleanup includes scratch_cleanup, fail-closed)."""
    data_checks: list[str] = []
    cleanup_checks: list[str] = []
    if rec.get("error"):
        data_checks.append(f"error: {rec.get('error')}")
    if rec.get("timed_out") or rec.get("wall_time_exceeded"):
        data_checks.append("timed out")
    if rec.get("initialize_called") or rec.get("iterate_called") or rec.get("write_case_called") or rec.get("write_data_called"):
        data_checks.append("read-only policy violation flags set")
    if not isinstance(rec.get("force_moment"), Mapping) or rec["force_moment"].get("status") != "ok_raw":
        data_checks.append("force_moment raw extraction not ok")
    if not isinstance(rec.get("mass_flow"), Mapping) or rec["mass_flow"].get("status") != "measured":
        data_checks.append("mass_flow not measured")
    yp = rec.get("y_plus") if isinstance(rec.get("y_plus"), Mapping) else {}
    if not isinstance(yp.get("distribution"), Mapping) or yp["distribution"].get("distribution_status") != "measured":
        data_checks.append("full-wall y+ distribution not measured")
    if rec.get("case_data_unchanged") is not True:
        data_checks.append("case/data SHA changed during read-only postprocess")
    if not isinstance(rec.get("elapsed_s"), (int, float)) or isinstance(rec.get("elapsed_s"), bool) or float(rec["elapsed_s"]) > float(timeout_s) + 1e-6:
        data_checks.append("elapsed exceeds wall timeout")
    cleanup = rec.get("cleanup")
    cleanup_ok = bool(isinstance(cleanup, Mapping) and cleanup.get("ok") is True
                      and not cleanup.get("error") and not cleanup.get("own_extra_error")
                      and not cleanup.get("residue_error"))
    residue_ok = rec.get("residue_after") == []
    if not cleanup_ok or not residue_ok:
        cleanup_checks.append("cleanup/residue not clean")
    sc = rec.get("scratch_cleanup")
    scratch_error = rec.get("scratch_cleanup_error")
    if isinstance(sc, Mapping):
        sc_ok = bool(sc.get("ok") is True and not sc.get("error") and not scratch_error)
        sc_detail = {"ok": sc.get("ok"), "error": sc.get("error"), "top_error": scratch_error}
    else:
        sc_ok = False
        sc_detail = {"missing_or_invalid": True, "top_error": scratch_error}
    if not sc_ok:
        cleanup_checks.append(f"scratch_cleanup_failed: {sc_detail!r}")
    cleanup_complete = bool(cleanup_ok and residue_ok and sc_ok)
    partial_cleanup = bool((not cleanup_complete) and (cleanup_ok or residue_ok or sc_ok))
    failures = data_checks + cleanup_checks
    return {"ok": not failures, "failures": failures,
            "data_checks_ok": not data_checks, "cleanup_checks_ok": not cleanup_checks,
            "data_checks_failures": data_checks, "cleanup_checks_failures": cleanup_checks,
            "postprocess_data_valid": not data_checks,
            "scratch_cleanup_complete": sc_ok, "cleanup_complete": cleanup_complete,
            "partial_cleanup": partial_cleanup}


def finalize_postprocess_result(rec: dict[str, Any], *, timeout_s: float) -> dict[str, Any]:
    """Attach fail-closed postprocess checks/outcome; cleanup failure never leaves ok=true."""
    checks = evaluate_postprocess_checks(rec, timeout_s=timeout_s)
    rec["postprocess_checks"] = checks
    rec["postprocess_data_valid"] = checks["postprocess_data_valid"]
    rec["scratch_cleanup_complete"] = checks["scratch_cleanup_complete"]
    rec["cleanup_complete"] = checks["cleanup_complete"]
    rec["partial_cleanup"] = checks["partial_cleanup"]
    rec["ok"] = bool(checks["ok"])
    if checks["ok"]:
        rec["run_outcome"] = "postprocess_complete"
    elif checks["data_checks_ok"] and not checks["cleanup_checks_ok"]:
        rec["run_outcome"] = "postprocess_complete_cleanup_failed"
    else:
        rec["run_outcome"] = "postprocess_failed_or_incomplete"
    rec["still_not_validation_level"] = True
    return rec


PROGRESS_SCHEMA = "arl4929_progress.v1"


def progress_payload(*, run_id: str, stage: str, status: str, iteration: int, iterations_target: int,
                     chunk: int, chunks_total: int, started_at: str, elapsed_s: float, message: str,
                     converged: bool | None = None, label: str | None = None,
                     run_outcome: str | None = None) -> dict[str, Any]:
    """Lightweight UI progress payload (no absolute paths or sensitive environment fields)."""
    out: dict[str, Any] = {
        "schema": PROGRESS_SCHEMA, "run_id": str(run_id), "kind": "arl4929_alpha2",
        "stage": str(stage), "status": str(status), "iteration": int(iteration),
        "iterations_target": int(iterations_target), "chunk": int(chunk), "chunks_total": int(chunks_total),
        "started_at": str(started_at), "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_s": round(float(elapsed_s), 2), "message": str(message)[:300],
    }
    if converged is not None:
        out["converged"] = bool(converged)
    if label is not None:
        out["label"] = str(label)
    if run_outcome is not None:
        out["run_outcome"] = str(run_outcome)
    return out


def write_progress_json(path: Path | str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Atomic progress sidecar writer; never raises (failure is a non-fatal warning)."""
    tmp: str | None = None
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".run_progress.", suffix=".tmp", dir=str(p.parent))
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(to_jsonable(payload), fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, p)
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


__all__ = [name for name in globals() if not name.startswith("_") and name not in ("Any", "Mapping", "Sequence", "Path", "copy", "gzip", "hashlib", "json", "math", "os", "re", "tempfile", "time", "V")]
