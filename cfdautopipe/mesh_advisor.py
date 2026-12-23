"""Mesh-size decision chain: **recommend -> generate -> evaluate -> refine**.

Split so Fluent is launched in exactly one place:

* ``cfdautopipe.fluent_mesh.import_geometry`` (launches Fluent, import-only)
  returns ``bbox`` + ``face_zones`` and exits.
* :func:`recommend_sizing` is **pure** (no Fluent, no file IO): it takes those
  two inputs and returns a structured ``sizing_plan`` split into ``domain`` /
  ``body`` / ``boundary_layer``, and validates the body ``name_expr`` against
  the actual zone names.
* ``cfdautopipe.fluent_mesh.mesh_geometry`` (launches Fluent, full) translates
  the plan into Fluent tasks (global ``MaxSize`` + ``Add Local Sizing`` + prism
  layers) and writes a meshing log.
* :func:`mesh_quality_report` is **pure** (no Fluent): it parses the meshing
  log / quality lines into metrics + a ``verdict``.

Keeping ``recommend_sizing`` pure lets an agent re-tune it repeatedly without
paying a Fluent launch each time.
"""
from __future__ import annotations
from cfdautopipe.pyfluent_compat import launch_fluent  # noqa: E402

import fnmatch
import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger("cfdautopipe.mesh_advisor")

#: characteristic-length divisor per sizing level (smaller size = finer mesh).
_LEVEL_DIVISOR = {"coarse": 30.0, "medium": 50.0, "fine": 80.0}
_LEVEL = ("coarse", "medium", "fine")

#: domain-extent divisor for the global (farfield) MaxSize.
_DOMAIN_DIVISOR = 100.0

#: two body-size sources (analysis min_dim/25 vs advisor L/50) diverge by design;
#: a gap beyond this factor is surfaced (never silent), not forced to agree.
_DIVERGENCE_RATIO = 2.5


def sizing_divergence(a: Optional[float], b: Optional[float]) -> Dict[str, Any]:
    """Compare two suggested body sizes and flag a large divergence.

    ``a`` (analysis, facet preview) and ``b`` (advisor, CAD) use different
    formulas, so they are **not** expected to match - but a gap beyond
    ``_DIVERGENCE_RATIO`` means the two "suggestions" would mislead a user who
    sees only one. Returns ``{ratio, diverged, message}`` (``ratio`` >= 1).
    """
    if not a or not b or a <= 0 or b <= 0:
        return {"ratio": None, "diverged": False, "message": ""}
    ratio = max(a, b) / min(a, b)
    if ratio < _DIVERGENCE_RATIO:
        return {"ratio": float(f"{ratio:.3g}"), "diverged": False, "message": ""}
    msg = (f"尺寸口径分歧：面片估算(suggested_size={a:g}) 与 CAD 建议"
           f"(body={b:g}) 相差 {ratio:.1f}x（公式不同属预期；差异过大请以 "
           f"CAD/决策链建议为准）")
    return {"ratio": float(f"{ratio:.3g}"), "diverged": True, "message": msg}

#: geometry unit -> metre (sizes are in the geometry unit; BL physics in metres).
_UNIT_TO_M = {"m": 1.0, "meter": 1.0, "meters": 1.0, "metre": 1.0,
              "mm": 1e-3, "millimeter": 1e-3, "millimetre": 1e-3,
              "cm": 1e-2, "in": 0.0254, "inch": 0.0254, "ft": 0.3048}

#: default zones that must NOT receive body (local) sizing.
_DEFAULT_EXCLUDE = r"far|sym|inlet|outlet|freestream|pressure"

#: NO threshold constants live here any more, and the absence is deliberate.
#: The ACCEPT band moved into ``config.mesh.quality_targets`` (one source, user
#: settable). The FAIL band and the aspect warning are INLINED into ``_judge`` below:
#: nothing outside this module reads them, and a module-level constant that only its
#: own functions use is an implementation detail dressed as an interface.
#: ``ORTHO_REFINE`` (0.05) was deleted outright - the refine band that actually drives
#: the retarget loop is produced from the accept thresholds, so a second middle
#: threshold had no reader at all.
#: A lock enforces this shape (tests/test_c_registry_locks.py): the next threshold
#: added here must be either configurable or inlined, never exported and unread.


def _inverse_y_plus(speed: float, nu: float, rho: float,
                    target: float) -> Optional[float]:
    """First-cell height (m) that yields ``target`` y+ (bisection)."""
    from cfdautopipe.meshing import compute_y_plus

    if speed <= 0 or nu <= 0 or target <= 0:
        return None
    lo, hi = 1e-9, 1.0
    try:
        for _ in range(80):
            mid = (lo + hi) / 2.0
            if compute_y_plus(speed, nu, mid, rho) < target:
                lo = mid
            else:
                hi = mid
    except Exception:  # noqa: BLE001
        return None
    return (lo + hi) / 2.0


#: name patterns that *hint* at a symmetry / periodic boundary (hint only, never
#: auto-applied - a wrong guess is a silent physics error).
_SYMMETRY_HINT_RE = re.compile(r"(^|[-_])sym([-_]|$)|symmetr|periodic", re.I)


def symmetry_declaration_hints(final_zones: Sequence[str],
                               declared: Optional[Dict[str, Any]] = None
                               ) -> List[str]:
    """(a) hint-only: zones that look like symmetry planes but are not declared.

    The CAD named selections carry **no** BC type (probed: import yields
    ``geometry``; the surface/describe steps default to ``wall``), so the only
    deterministic source is an explicit ``boundary.boundaries`` declaration (b).
    This returns human hints for the user to declare a type - it **never**
    applies one, because guessing is a silent-wrong-physics risk.
    """
    declared_names = set((declared or {}).keys())
    out: List[str] = []
    for z in final_zones or []:
        z = str(z)
        if z in declared_names:
            continue
        if _SYMMETRY_HINT_RE.search(z):
            out.append(
                f"检测到疑似对称/周期面 {z!r}，但 boundary.boundaries 未声明其类型；"
                "未声明时将按 wall（无滑移壁面）处理。请在配置中显式声明（如 "
                "type: symmetry），系统不自动推断物理类型。")
    return out


def diff_zone_names(prev: Sequence[str], final: Sequence[str]) -> Dict[str, Any]:
    """Honest set diff of two zone-name lists (import-only vs final).

    Deliberately does **no** rename guessing: it reports added/removed as they
    are. Callers may annotate "equal counts -> possibly renamed", but the
    decision is the user's - diff credibility comes from being literal.
    """
    p, f = set(prev or []), set(final or [])
    added = sorted(f - p)
    removed = sorted(p - f)
    return {"added": added, "removed": removed,
            "changed": bool(added or removed),
            "maybe_renamed": bool(added and removed and len(added) == len(removed))}


def _match_zones(zones: Sequence[str], include: str,
                 exclude: str = "") -> List[str]:
    """Names matching ``include`` (exact > glob > substring) and not ``exclude``.

    Exact-first: when a zone name equals ``include`` exactly, ONLY exact matches
    are returned. This prevents the substring over-match bug where
    ``include="airfoil_upper"`` also matched ``origin-airfoil_upper`` (a
    *geometry* zone) - the root of both the BL-scope contamination and the
    earlier ``final_zones`` writeback pollution (one matcher, two incidents).
    """
    inc = (include or "*").strip()

    def _excluded(z: str) -> bool:
        return bool(exclude) and bool(re.search(exclude, z, re.IGNORECASE))

    if inc not in ("", "*"):
        exact = [z for z in zones
                 if str(z).lower() == inc.lower() and not _excluded(str(z))]
        if exact:
            return exact

    out: List[str] = []
    for z in zones:
        if _excluded(str(z)):
            continue
        low = str(z).lower()
        bare = inc.strip("*").lower()
        if (inc in ("", "*") or fnmatch.fnmatch(low, inc.lower())
                or (bare and bare in low)):
            out.append(z)
    return out


def resolve_refinements(
    refinements: Optional[Sequence[Dict[str, Any]]],
    face_zones: Sequence[str],
) -> List[Dict[str, Any]]:
    """Resolve user refinement regions to concrete face zones (fail-closed).

    Each entry is ``{"region", "target_size", "growth_rate"}``; a region that
    matches no face zone raises ``ValueError`` (a silent no-op refinement is a
    never-silent violation). Returns ``[{"name","region","size","growth_rate",
    "zones"}]`` for the generate step.
    """
    out: List[Dict[str, Any]] = []
    for i, spec in enumerate(refinements or []):
        if not isinstance(spec, dict):
            continue
        region = str(spec.get("region") or "").strip()
        if not region:
            continue
        zones = _match_zones(face_zones, region, _DEFAULT_EXCLUDE)
        if not zones:
            raise ValueError(
                f"refinement region {region!r} matched no face zone "
                f"(available: {list(face_zones)})")
        size = spec.get("target_size")
        try:
            size = float(size) if size not in (None, "") else None
        except (TypeError, ValueError):
            size = None
        out.append({"name": f"refine_{i}", "region": region, "size": size,
                    "growth_rate": spec.get("growth_rate"), "zones": zones})
    return out


def recommend_sizing(
    dims: Optional[Sequence[float]] = None,
    face_zones: Optional[Sequence[str]] = None,
    *,
    length: float = 0.0,
    domain_length: float = 0.0,
    units: str = "mm",
    body_name_expr: str = "*",
    exclude_name_expr: str = _DEFAULT_EXCLUDE,
    speed: float = 0.0,
    rho: float = 1.225,
    mu: float = 1.789e-5,
    target_y_plus: float = 0.0,
    level: str = "medium",
    growth_rate: float = 1.2,
    method: str = "auto",
) -> Dict[str, Any]:
    """Pure sizing recommendation from ``bbox`` dims + ``face_zones``.

    No Fluent, no file IO. ``dims`` is the bbox extent per axis (from
    ``import_geometry``), ``face_zones`` the imported zone names. Returns a
    ``sizing_plan`` with:

    * ``domain`` - farfield global ``MaxSize`` (``domain_length/100``; ``auto``
      when the extent is unknown).
    * ``body``   - local size (``length/level_divisor``) scoped to the zones
      matching ``body_name_expr`` (minus ``exclude_name_expr``); **fails** if
      the expression matches nothing so a bad name is caught before the second
      Fluent launch.

    .. note::
       ``face_zones`` comes from the **import-only** read and is only an
       *estimate*: on a real machine ``Update Boundaries`` re-parses and may
       rename/add zones (e.g. ``origin-airfoil_upper`` -> ``airfoil_upper``), so
       the final list is authoritative. The generating session re-reads it and
       re-validates the sizing zones (see ``fluent_mesh.mesh_geometry``); this
       pre-check is a fast first guard, not the last word.
    * ``boundary_layer`` - layers / first height / growth (metres for physics).

    ``length`` / ``domain_length`` are in ``units``; sizes are returned in the
    same unit.
    """
    level = str(level).lower()
    if level not in _LEVEL:
        level = "medium"
    unit_m = _UNIT_TO_M.get(str(units).lower(), 1.0)
    rationale: List[str] = []
    warnings: List[str] = []
    dims = [float(d) for d in (dims or []) if float(d) > 0]

    # --- characteristic (body) length ------------------------------------------
    char = float(length) if length and length > 0 else (min(dims) if dims else 0.0)
    if not char:
        return {
            "success": False, "target_size": None, "sizing_plan": None,
            "geometry": {"dims": dims, "face_zones": list(face_zones or [])},
            "rationale": rationale, "warnings": warnings,
            "message": "need dims (from import_geometry) or length= to size from",
        }
    if not length and dims:
        rationale.append(f"body length = min bbox extent = {char:.4g} {units}")

    # --- body local sizing + name_expr validation -------------------------------
    matched: Optional[List[str]] = None
    if face_zones is not None:
        matched = _match_zones(face_zones, body_name_expr, exclude_name_expr)
        if not matched:
            return {
                "success": False, "target_size": None, "sizing_plan": None,
                "geometry": {"dims": dims, "face_zones": list(face_zones)},
                "rationale": rationale, "warnings": warnings,
                "message": f"body_name_expr {body_name_expr!r} matched no face "
                           f"zone (available: {list(face_zones)})",
            }
        rationale.append(
            f"body zones ({body_name_expr!r}, excluding {exclude_name_expr!r}): "
            f"{matched}")

    divisor = _LEVEL_DIVISOR[level]
    body = float(f"{char / divisor:.3g}")
    rationale.append(f"{level} body size = L/{divisor:.0f} = {body:.4g} {units}")

    # --- domain size (global MaxSize for the farfield) --------------------------
    dom = float(domain_length) if domain_length and domain_length > 0 else (
        max(dims) if dims else 0.0)
    if not domain_length and dom:
        rationale.append(f"domain extent = max bbox extent = {dom:.4g} {units}")
    domain_max = float(f"{dom / _DOMAIN_DIVISOR:.3g}") if dom > 0 else None
    if domain_max:
        rationale.append(f"domain MaxSize = domain/{_DOMAIN_DIVISOR:.0f} "
                         f"= {domain_max:.4g} {units}")
    else:
        rationale.append("domain MaxSize = auto (Fluent sizes from the bbox)")

    # --- boundary layer (physics in metres) ------------------------------------
    # ``layers`` is Optional[int]: None = UNDETERMINED (no y+ given -> we do not
    # guess), int = a decision. A bare 0 must never stand in for "undetermined".
    first_height: Optional[float] = None
    layers: Optional[int] = None
    g = float(max(1.05, min(growth_rate, 1.4)))
    if abs(g - float(growth_rate)) > 1e-9:
        rationale.append(f"growth clamped from {growth_rate:g} to "
                         f"[1.05, 1.4] -> {g:g}")
    if target_y_plus and target_y_plus > 0 and speed > 0 and rho > 0 and mu > 0:
        nu = mu / rho
        first_height = _inverse_y_plus(speed, nu, rho, target_y_plus)
        if first_height:
            total = 0.1 * char * unit_m  # ~10% of the body scale, in metres
            n = math.log(1.0 + total * (g - 1.0) / first_height) / math.log(g)
            layers = int(max(3, min(40, round(n))))
            if round(n) != layers:
                rationale.append(f"layers clamped from n={n:.1f} to "
                                 f"[3, 40] -> {layers}")
            rationale.append(
                f"boundary layer: first_height={first_height:.3e} m for "
                f"y+={target_y_plus:g} at U={speed:g} m/s; {layers} layers "
                f"(growth {g:g})")
        else:
            warnings.append("could not solve first-cell height for target y+")
    else:
        rationale.append("no boundary layer requested (target_y_plus=0): "
                         "first-cell height undefined -> layers=None")

    sizing_plan = {
        "units": units,
        "domain": {"max_size": domain_max, "auto": domain_max is None,
                   "divisor": _DOMAIN_DIVISOR},
        "body": {"size": body, "local_sizing": True, "level": level,
                 "name_expr": body_name_expr,
                 "exclude_name_expr": exclude_name_expr,
                 "zones": matched},
        "boundary_layer": {"layers": layers, "first_height": first_height,
                           "growth": g,
                           "target_y_plus": target_y_plus or None},
    }
    return {
        "success": True,
        "target_size": body,           # backward-compatible alias (body size)
        "domain_size": domain_max,
        "sizing_plan": sizing_plan,
        "growth_rate": g,
        "boundary_layers": layers,
        "first_height": first_height,
        "target_y_plus": target_y_plus or None,
        "characteristic_length": char,
        "units": units,
        "method": method,
        "geometry": {"dims": dims, "face_zones": list(face_zones or [])},
        "rationale": rationale,
        "warnings": warnings,
        "message": f"recommend body={body:.4g} {units}, "
                   f"domain={domain_max if domain_max else 'auto'} {units}, "
                   f"BL layers={layers}",
    }


def resolve_boundary_layers(rec_layers: Optional[int],
                            cfg_layers: Optional[int]) -> Tuple[Optional[int], str]:
    """Authority chain for the BL layer count (four states).

    ``rec_layers`` is the advisor's value: ``None`` = undetermined (no y+ given),
    ``int`` = a decision. ``cfg_layers`` is the user's explicit ``inflation_layers``.
    Returns ``(value, warning)`` where ``value`` is ``None`` (nobody decided) or
    an ``int``; the engines mesh with ``value or 0`` but never read ``None`` as a
    decision (see the "未定 ≠ 显式零" case in docs).

    * ``rec`` int              -> rec            (advisor computed from y+)
    * ``rec`` None & cfg > 0   -> cfg + warning  (count given, height undefined)
    * ``rec`` None & cfg == 0  -> 0              (explicit "no BL": silent)
    * ``rec`` None & cfg None  -> None           (nobody decided)
    """
    if rec_layers is not None:
        return int(rec_layers), ""
    try:
        cfg = int(cfg_layers) if cfg_layers is not None else None
    except (TypeError, ValueError):
        cfg = None
    if cfg and cfg > 0:
        return cfg, ("已指定 %d 层边界层，但无 y+/首层高度（bl_first_height）："
                     "层高未定义，Prime 大概率零层 → fail-closed。"
                     "请填目标 y+ 或 bl_first_height" % cfg)
    if cfg == 0:
        return 0, ""
    return None, ""


# ---------------------------------------------------------------------------
# Quality report (pure: parses logs / mesh-check output; no Fluent)
# ---------------------------------------------------------------------------

_NUM = r"([-+]?\d+\.?\d*(?:[eE][-+]?\d+)?)"


def _parse_quality(text: str) -> Dict[str, Any]:
    """Parse solver ``mesh/quality`` and meshing volume-mesher quality lines."""
    out: Dict[str, Any] = {}
    for key, pat in (
        ("min_orthogonal_quality",
         rf"Minimum Orthogonal Quality\s*[=:]\s*{_NUM}"),
        ("max_skewness",
         rf"Maximum (?:Cell )?(?:Equivolume )?Skewness\s*=\s*{_NUM}"),
        ("max_aspect_ratio", rf"Maximum Aspect Ratio\s*=\s*{_NUM}"),
        ("min_orthogonal_quality",
         rf"minimum Orthogonal Quality of:\s*{_NUM}"),
    ):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            try:
                out[key] = float(m.group(1))
            except ValueError:
                pass
    # Solver ``mesh/size-info`` table (legacy .msh readback prints this):
    #     Level    Cells    Faces    Nodes   Partitions
    #         0    20349    43834     5055            1
    m = re.search(r"^\s*Level\s+Cells\s+Faces\s+Nodes\s+Partitions\s*$\s*"
                  r"^\s*\d+[ \t]+(\d+)[ \t]+(\d+)[ \t]+(\d+)[ \t]+\d+\s*$",
                  text, re.MULTILINE)
    if m:
        out.setdefault("cells", int(m.group(1)))
        out.setdefault("faces", int(m.group(2)))
        out.setdefault("nodes", int(m.group(3)))
    # meshing volume table: <name> <id> <cells_below> <min_quality> <cells>.
    # The name must contain a letter/underscore: without this requirement the
    # generic ``\S+`` also matched the numeric solver size-info row above and
    # reported its partition count (1) as the cell count (observed on a legacy
    # Fluent 2025 R1 .msh readback).
    m = re.search(r"^\s*(?:[^\s]*[A-Za-z_][^\s]*)[ \t]+\d+[ \t]+(\d+)[ \t]+"
                  + _NUM + r"[ \t]+(\d+)\s*$",
                  text, re.MULTILINE)
    if m:
        out.setdefault("cells_below_quality", int(m.group(1)))
        out.setdefault("min_orthogonal_quality", float(m.group(2)))
        out.setdefault("cells", int(m.group(3)))
    m = re.search(r"(\d+)\s+cells were created", text)
    if m:
        out.setdefault("cells", int(m.group(1)))
    for key, pat in (("cells", r"(\d+)[ \t]+cells\b"),
                     ("nodes", r"(\d+)[ \t]+nodes\b"),
                     ("faces", r"(\d+)[ \t]+faces\b")):
        m = re.search(pat, text)
        if m:
            out.setdefault(key, int(m.group(1)))
    return out


def _judge(metrics: Dict[str, Any], target_size: float = 0.0,
           min_orthogonality: float = 0.10, max_skewness: float = 0.85) -> Dict[str, Any]:
    """Three-band verdict. The ACCEPT thresholds are PARAMETERS, not constants.

    They are passed in from ``config.mesh.quality_targets`` so the number the user
    can set is the number that judges. The defaults reproduce the values the retired
    constants held, which keeps direct calls (and the test suite) behaving as before
    while the config remains the single source on every production path.
    """
    ortho = metrics.get("min_orthogonal_quality")
    skew = metrics.get("max_skewness")
    aspect = metrics.get("max_aspect_ratio")
    problems: List[str] = []

    # FAIL band and the aspect warning are INLINED, not module constants: nothing
    # outside this function reads them, and exporting them would advertise an
    # interface that does not exist. The ACCEPT band arrives as parameters because
    # it IS an interface - the user sets it through config.mesh.quality_targets.
    _ORTHO_FAIL, _SKEW_FAIL, _ASPECT_WARN = 0.01, 0.98, 200.0

    if ortho is not None and ortho < _ORTHO_FAIL:
        problems.append(f"min orthogonal quality {ortho:g} < {_ORTHO_FAIL:g}")
    if skew is not None and skew > _SKEW_FAIL:
        problems.append(f"max skewness {skew:g} > {_SKEW_FAIL:g}")

    if problems:
        verdict = "fail"
    elif ((ortho is not None and ortho < min_orthogonality)
          or (skew is not None and skew > max_skewness)):
        verdict = "refine"
        if ortho is not None and ortho < min_orthogonality:
            problems.append(
                f"min orthogonal quality {ortho:g} below target {min_orthogonality:g}")
        if skew is not None and skew > max_skewness:
            problems.append(f"max skewness {skew:g} above target {max_skewness:g}")
    else:
        verdict = "accept"

    if aspect is not None and aspect > _ASPECT_WARN:
        problems.append(f"max aspect ratio {aspect:g} > {_ASPECT_WARN:g} "
                        "(common with boundary layers; check visually)")

    factor = None
    next_size = None
    if verdict == "refine":
        if ortho is not None and ortho > 0:
            factor = max(0.6, min(0.85, 0.5 + ortho))
        else:
            factor = 0.75
        if target_size and target_size > 0:
            next_size = float(f"{target_size * factor:.3g}")
    return {"verdict": verdict, "problems": problems,
            "refine_factor": factor, "next_target_size": next_size}


def mesh_quality_report(log_file: str = "", mesh_file: str = "",
                        target_size: float = 0.0,
                        min_orthogonality: float = 0.10,
                        max_skewness: float = 0.85) -> Dict[str, Any]:
    """Pure quality report from a meshing log (and/or mesh-check text).

    No Fluent launch. Returns ``{"success", "verdict", "metrics", "problems",
    "advice", "next_target_size", "source"}``; feed ``next_target_size`` back to
    the generate step when the verdict is ``refine``.
    """
    text = ""
    source = ""
    for cand in (log_file, mesh_file):
        if cand and Path(cand).is_file() and Path(cand).suffix.lower() != ".h5":
            try:
                text = Path(cand).read_text(encoding="utf-8", errors="ignore")
                source = str(cand)
                break
            except OSError:
                continue
    if not text:
        return {"success": False, "verdict": "fail", "metrics": {},
                "problems": ["no readable log/mesh-check text"],
                "advice": "", "next_target_size": None, "source": source,
                "message": "no meshing log to parse (pass log_file=)"}

    metrics = _parse_quality(text)
    if not metrics:
        return {"success": False, "verdict": "fail", "metrics": {},
                "problems": ["no quality metrics found in the log"],
                "advice": "", "next_target_size": None, "source": source,
                "message": "no quality metrics found in the log"}
    info = _judge(metrics, target_size, min_orthogonality, max_skewness)
    if info["verdict"] == "accept":
        advice = "quality is acceptable; proceed to the solver"
    elif info["verdict"] == "refine":
        advice = (f"quality below target; refine body size to about "
                  f"{info['next_target_size']} and regenerate")
    else:
        advice = "quality too low; fix geometry/connectivity before refining"
    return {"success": True, "verdict": info["verdict"], "metrics": metrics,
            "problems": info["problems"], "advice": advice,
            "next_target_size": info["next_target_size"], "source": source,
            "message": f"verdict={info['verdict']}: {advice}"}


def evaluate_quality(
    mesh_file: str,
    dimension: str = "3d",
    *,
    target_size: float = 0.0,
    processor_count: int = 2,
    min_orthogonality: float = 0.10,
    max_skewness: float = 0.85,
) -> Dict[str, Any]:
    """Optional Fluent-based quality check (solver ``mesh/check`` + ``quality``).

    More metrics than :func:`mesh_quality_report` (skewness / aspect ratio) but
    costs a Fluent launch; the chain uses the pure report by default.
    """
    path = Path(str(mesh_file)).resolve() if mesh_file else None
    if path is None or not path.is_file():
        return {"success": False, "verdict": "fail", "metrics": {},
                "advice": "", "problems": [f"mesh not found: {mesh_file}"],
                "next_target_size": None, "message": f"mesh not found: {mesh_file}"}

    try:
        import ansys.fluent.core as fl
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "verdict": "fail", "metrics": {},
                "advice": "", "problems": [f"ansys-fluent-core missing: {exc}"],
                "next_target_size": None,
                "message": f"ansys-fluent-core not installed: {exc}"}

    dim = 2 if str(dimension).lower().startswith("2") else 3
    lines: List[str] = []
    sess = None
    try:
        sess = launch_fluent(fl, 
            mode="solver", dimension=dim, precision="double",
            processor_count=processor_count or 2, start_timeout=600,
            cleanup_on_exit=True)
        try:
            sess.transcript.register_callback(lambda m: lines.append(str(m)))
            sess.transcript.start()
        except Exception:  # noqa: BLE001
            pass
        if path.name.lower().endswith((".msh", ".msh.h5")):
            sess.settings.file.read_mesh(file_name=str(path))       # absolute: Fluent uses its own cwd
        else:
            sess.tui.file.read_case(f'"{path}"')
        try:
            sess.tui.mesh.check_verbosity(2)
        except Exception:  # noqa: BLE001
            pass
        sess.tui.mesh.check()
        try:
            sess.tui.mesh.quality()
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "verdict": "fail", "metrics": {},
                "advice": "", "problems": [str(exc)],
                "next_target_size": None,
                "message": f"mesh evaluation failed: {exc}"}
    finally:
        if sess is not None:
            # procguard snapshots the tree BEFORE exiting (MPI children get
            # reparented on exit), then reclaims it; exit() alone can leak them
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(sess)
            except Exception:  # noqa: BLE001
                try:
                    sess.exit()
                except Exception:  # noqa: BLE001
                    pass

    text = "\n".join(lines)
    metrics = _parse_quality(text)
    check_errors = [ln.strip() for ln in text.splitlines()
                    if re.search(r"\bError\b", ln, re.IGNORECASE)]
    metrics["check_errors"] = len(check_errors)
    info = _judge(metrics, target_size, min_orthogonality, max_skewness)
    if check_errors or info["verdict"] == "fail":
        advice = ("mesh check reported errors - fix the geometry/connectivity "
                  "before refining")
    elif info["verdict"] == "refine":
        advice = (f"quality below target; refine target_size to about "
                  f"{info['next_target_size']} and regenerate")
    else:
        advice = "quality is acceptable; proceed to the solver"
    return {"success": True, "verdict": info["verdict"], "metrics": metrics,
            "problems": check_errors[:5] + info["problems"],
            "refine_factor": info["refine_factor"],
            "next_target_size": info["next_target_size"], "advice": advice,
            "message": f"verdict={info['verdict']}: {advice}"}
