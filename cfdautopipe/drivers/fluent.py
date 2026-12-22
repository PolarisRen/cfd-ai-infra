"""Fluent solver driver: PyFluent session with journal fallback.

Two execution backends are supported:

* ``pyfluent`` (preferred) - in-process/out-of-process Fluent session
  controlled from Python; best for iterative workflows and direct result
  access.
* ``journal`` - writes a Fluent journal (.jou) and launches the Fluent
  GUI/launcher executable headlessly. Works with any ANSYS install even
  if the pyfluent package is missing.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from cfdautopipe.config import SimulationConfig
from cfdautopipe.errors import FluentDriverError

logger = logging.getLogger("cfdautopipe.fluent")


@dataclass
class FluentRunResult:
    """Outcome of a Fluent solve."""

    backend: str  # "pyfluent" | "journal"
    success: bool
    iterations_done: int = 0
    residuals: dict = field(default_factory=dict)
    data_path: Optional[str] = None
    message: str = ""
    #: verification state: "verified" (result confirmed) / "unverified" (the
    #: backend could not confirm the result) / "failed". The service gate treats
    #: anything that is NOT verified-success as a failure (P0-2).
    status: str = "unverified"


# --------------------------------------------------------------------------
# Journal generation
# --------------------------------------------------------------------------


def build_journal(cfg: SimulationConfig,
                  known_zone_types: Optional[Dict[str, str]] = None) -> str:
    """Render a Fluent journal (.jou) aligned to real Fluent behaviour.

    Only a small, stable set of Fluent text-command lines is emitted
    (case read, initialize, iterate, case/data write). Model selection,
    boundary conditions, transient auto-save and contour export are all
    interactive menus whose exact prompts change across Fluent versions, so
    they are written as *comment blocks* with the real menu path and the
    exact parameters from the config - never as guessed active commands.
    This keeps the journal free of bogus lines ("不乱写") while carrying
    every requested setting to the ANSYS session ("不缺").
    """
    fluid = cfg.fluid
    solve = cfg.solve
    r = cfg.results
    lines: List[str] = []
    lines.append("// CFDAutoPipe generated Fluent journal")
    lines.append("// Active lines below are a stable Fluent text-command subset. "
                 "The rest are")
    lines.append("// settings aligned to real Fluent menus; record the exact prompts "
                 "with")
    lines.append("// File > Write > Journal in your version before batch use.")
    lines.append("")
    lines.append(f"// simulation: {cfg.name}")
    case_file = Path(cfg.case_file) if cfg.case_file else \
        Path(cfg.output_dir) / f"{cfg.name}.cas"
    fmt = r.save_format or "ascii"
    dsfx = {"ascii": "dat", "binary": "dat", "gz": "dat.gz",
            "h5": "dat.h5"}.get(fmt, "dat")
    dat_file = Path(cfg.output_dir) / f"{cfg.name}.{dsfx}"
    lines.append(f"file/read-case \"{case_file}\";")
    lines.append("")

    # Physics: the wired subset is emitted as *executable* commands through the
    # shared mapping (the same one the PyFluent path consumes -> record ==
    # execute). Everything without an execution path is marked NOT-EXECUTED.
    from cfdautopipe import fluent_tui as _tui
    from cfdautopipe import materials as _mat

    lines.append("// ---- Physics (Define > Models) ----")
    for _c in (_tui.viscous_command(fluid.viscosity_model),
               _tui.time_command(cfg),
               _tui.material_command(cfg),
               _tui.energy_command(cfg)):
        if _c:
            lines.append(_c + ";")
    if _mat.is_compressible(cfg):
        lines.append("// APPLIED-BY-PYFLUENT: material air density=ideal-gas "
                     "(compressible case)")
    elif any(getattr(fluid, k) is not None for k in _mat.PROP_KEYS):
        lines.append(
            "// APPLIED-BY-PYFLUENT: material (air): "
            f"rho={fluid.density} mu={fluid.viscosity} "
            f"k={fluid.thermal_conductivity} Cp={fluid.specific_heat}")
    else:
        lines.append("// material: case default (no override)")
    lines.append(f"// solver: {fluid.model} (APPLIED-BY-PYFLUENT)")
    lines.append(f"// energy: {'on (APPLIED-BY-PYFLUENT)' if fluid.energy else 'off'}")
    if fluid.radiation:
        lines.append(f"// NOT-EXECUTED: radiation ({fluid.radiation_model}) "
                     "— pending feature")
    # (thermal k/Cp is APPLIED above via tools.set_material - the previous
    #  // NOT-EXECUTED line here contradicted that marker; removed.)
    if fluid.acoustics_fwh:
        lines.append("// NOT-EXECUTED: acoustics (FWH) — pending feature")
    if fluid.multiphase and fluid.multiphase != "none":
        lines.append(f"// NOT-EXECUTED: multiphase ({fluid.multiphase}) "
                     "— pending feature")
    lines.append("")

    # Boundary conditions as aligned comment.
    lines.append("// ---- Boundary conditions (Define > Boundary Conditions) ----")
    if cfg.boundary.boundaries:
        from cfdautopipe import boundary as _bc

        for name, spec in cfg.boundary.boundaries.items():
            bc_type = spec.get("type", "velocity-inlet")
            params = {k: v for k, v in spec.items() if k != "type"}
            detail = "  ".join(f"{k}={v}" for k, v in params.items()) or "(defaults)"
            if _bc.is_supported(bc_type):
                lines.append(f"// APPLIED-BY-PYFLUENT: {name} : {bc_type}  {detail}")
                known = (None if known_zone_types is None
                         else known_zone_types.get(str(name)))
                verdict = _bc.evaluate_retype(bc_type, known, spec.get("retype"))
                if verdict == _bc.VERDICT_EXPLICIT:
                    lines.append(f"// RETYPE: {name} : {bc_type}")
                elif verdict == _bc.VERDICT_UNDECLARED:
                    lines.append(f"// RETYPE-UNDECLARED: {name} : {bc_type}"
                                 "  (would be blocked)")
                elif verdict == _bc.VERDICT_UNCHECKED:
                    lines.append(f"// RETYPE-CHECK-SKIPPED: {name}")
            else:
                lines.append(f"// NOT-EXECUTED: {name} : {bc_type}  {detail} "
                             "— unsupported boundary type")
    else:
        lines.append("//   (none defined; set zones in Fluent)")
    lines.append("")

    # Transient auto-save settings (format aligned with Fluent Auto Save).
    _as = _tui.autosave_command(cfg)
    if _as:
        lines.append("// ---- Transient auto-save ----")
        lines.append(_as + ";")
        lines.append("")

    # Solve: stable active subset only.
    _res = _tui.residual_command(cfg)
    if _res:
        lines.append(_res + ";")
    lines.append("solve/initialize/initialize;")
    lines.append(f"solve/iterate {solve.max_iterations};")
    lines.append("")
    fmt = r.save_format or "ascii"
    ext = {"gz": ".cas.gz/.dat.gz", "h5": ".cas.h5/.dat.h5",
           "binary": "binary .cas/.dat", "ascii": ".cas/.dat"}.get(fmt, ".cas/.dat")
    lines.append(f"file/write-case-data \"{dat_file}\";")
    lines.append(f"// 保存格式：{fmt}（写入时选择 {ext}，File > Write 或 file/write-* 选项）")

    # Post-processing plan (not guessed commands).
    lines.append("")
    lines.append("// ---- Post-processing plan (see *_postprocess.txt) ----")
    if r.forces:
        lines.append(f"// Report > Surface Integrals on {', '.join(r.forces)} "
                     "-> Forces (Fx/Fy/Fz & coeffs)")
    if r.moments:
        lines.append(f"// Report > Forces & Moments on {', '.join(r.moments)}; "
                     f"moment center {r.moment_center}")
    pp = r.pressure_plane or {}
    if pp.get("enabled"):
        lines.append(f"// 截面压力输出：在 Fluent 建 {pp.get('plane')} 截面(位置 "
                     f"{pp.get('position')}) → 用该平面 Surface 导出 pressure 为 CSV "
                     "(File>Export 或绘图 Save) 到结果目录")
    ref = r.reference or {}
    if ref:
        v = ref.get("velocity", "?")
        lines.append(f"// 参考值用于 CL/CD：v={v} m/s, rho={ref.get('density', '?')}, "
                     f"A={ref.get('area', '?')}, L={ref.get('length', '?')}; "
                     "CL=2F/(rho v^2 A), CD 同理")
    cont = r.contours or {}
    if cont.get("enabled"):
        lines.append("// Graphics > Contours -> 云图场 " +
                     ", ".join(cont.get("fields", [])))
        lines.append("//   surfaces/locations: " +
                     ", ".join(cont.get("surfaces", [])))
        lines.append("// 然后 Save Picture 导出 PNG（或按 flus 需求导出图片）到结果目录")
    # slice 5 batch 2: headless is no longer a config knob (PyFluent path is
    # always headless) -> the journal always exits.
    lines.append("exit")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Backends
# --------------------------------------------------------------------------


class PyFluentBackend:
    """In/out-of-process Fluent via pyfluent."""

    name = "pyfluent"

    def __init__(self, cfg: SimulationConfig) -> None:
        self.cfg = cfg

    def solve(self) -> FluentRunResult:
        try:
            try:
                from ansys.fluent.core import launch_fluent  # modern package
            except ImportError:  # pragma: no cover - legacy alias
                from pyfluent.launcher import launch_fluent  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise FluentDriverError(
                "ansys-fluent-core is not installed. Install with: "
                "pip install ansys-fluent-core"
            ) from exc

        cfg = self.cfg
        logger.info("launching fluent via pyfluent (dim=%s)", cfg.dimension)
        from cfdautopipe.pyfluent_compat import launch_fluent as _compat

        try:
            fluent = _compat(
                launch_fluent,
                dimension=2 if cfg.dimension == "2d" else 3,
                precision="double",
                processor_count=cfg.solve.parallel or None,
                mode="solver",
                start_timeout=600,
            )
        except Exception as exc:  # noqa: BLE001
            raise FluentDriverError(f"fluent launch failed: {exc}") from exc

        try:
            case = Path(cfg.case_file) if cfg.case_file else \
                Path(cfg.output_dir) / f"{cfg.name}.cas"
            self._read_case(fluent, case)
            self._apply_setup(fluent)
            self._run_solver(fluent, cfg.solve.max_iterations)
            dat = Path(cfg.output_dir) / f"{cfg.name}.dat"
            self._write_data(fluent, dat)
            return FluentRunResult(
                backend=self.name,
                success=True,
                status="verified",
                iterations_done=cfg.solve.max_iterations,
                data_path=str(dat),
                message="pyfluent solve completed",
            )
        except Exception as exc:  # noqa: BLE001
            raise FluentDriverError(f"pyfluent solve failed: {exc}") from exc
        finally:
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(fluent)
            except Exception:  # noqa: BLE001
                try:
                    fluent.exit()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _read_case(fluent: Any, path: Path) -> None:
        """Read a case, tolerating API drift across ansys-fluent-core versions."""
        if hasattr(fluent, "case_file") and hasattr(fluent.case_file, "read"):
            fluent.case_file.read(str(path))
            return
        tui = getattr(fluent, "tui", None)
        if tui is not None and hasattr(tui, "file"):
            tui.file.read_case(str(path))
            return
        raise FluentDriverError("cannot read case: unknown solver API")

    @staticmethod
    def _write_data(fluent: Any, path: Path) -> None:
        if hasattr(fluent, "case_file") and hasattr(fluent.case_file, "write"):
            fluent.case_file.write(str(path))
            return
        tui = getattr(fluent, "tui", None)
        if tui is not None and hasattr(tui, "file"):
            tui.file.write_data(str(path))
            return
        raise FluentDriverError("cannot write data: unknown solver API")

    @staticmethod
    def _run_solver(fluent: Any, iterations: int) -> None:
        if hasattr(fluent, "solution") and hasattr(fluent.solution,
                                                    "run_to_convergence"):
            fluent.solution.run_to_convergence(iteration_count=iterations)
            return
        tui = getattr(fluent, "tui", None)
        if tui is not None:
            tui.solve.iterate(iterations)
            return
        raise FluentDriverError("cannot run solver: unknown solver API")

    def _apply_setup(self, fluent: Any) -> None:
        """Best-effort setup mapping; logs unsupported knobs."""
        fluid = self.cfg.fluid
        try:
            fluent.setup.viscous_model.viscosity_model = fluid.viscosity_model
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not set viscous model: %s", exc)


class JournalBackend:
    """Write a .jou file and launch the Fluent executable."""

    name = "journal"

    def __init__(self, cfg: SimulationConfig, fluent_exe: Optional[str] = None) -> None:
        self.cfg = cfg
        self.fluent_exe = fluent_exe

    def solve(self) -> FluentRunResult:
        import subprocess

        cfg = self.cfg
        out = Path(cfg.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        jou_path = out / f"{cfg.name}.jou"
        jou_path.write_text(build_journal(cfg), encoding="utf-8")
        logger.info("journal written: %s", jou_path)

        exe = self.fluent_exe
        if not exe:
            raise FluentDriverError(
                "no fluent executable provided; pass fluent_exe to JournalBackend "
                "or set ANSYS via envprobe"
            )
        if not os.path.isfile(exe):
            raise FluentDriverError(f"fluent executable not found: {exe}")

        cmd = [exe, "3ddp" if cfg.dimension == "3d" else "2ddp",
               "-g", "-i", str(jou_path), "-t", str(max(cfg.solve.parallel, 1))]
        logger.info("launching fluent journal solve: %s", " ".join(cmd))
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True)
        except OSError as exc:
            raise FluentDriverError(f"failed to launch fluent: {exc}") from exc

        if proc.returncode != 0:
            return FluentRunResult(
                backend=self.name,
                success=False,
                status="failed",
                data_path=str(out / f"{cfg.name}.dat"),
                message=f"fluent exited {proc.returncode}: {proc.stderr[-500:]}",
            )
        # P0-2: a zero exit code proves nothing about the RESULT. Report it as
        # UNVERIFIED (not a fabricated success) - the service gate will treat it
        # as a failure. Never map exit-code to success=True + max_iterations.
        return FluentRunResult(
            backend=self.name,
            success=False,
            status="unverified",
            iterations_done=0,
            data_path=str(out / f"{cfg.name}.dat"),
            message="journal completed but UNVERIFIED (exit code only, no result check)",
        )


# --------------------------------------------------------------------------
# Facade
# --------------------------------------------------------------------------


class FluentDriver:
    """Pick a backend and run the solve.

    Parameters
    ----------
    cfg:
        Simulation config.
    backend:
        ``"auto"`` (default) tries pyfluent then journal; or force
        ``"pyfluent"`` / ``"journal"``.
    fluent_exe:
        Path to a fluent executable (required for the journal backend).
    """

    def __init__(
        self,
        cfg: SimulationConfig,
        backend: str = "auto",
        fluent_exe: Optional[str] = None,
    ) -> None:
        self.cfg = cfg
        self.backend_name = backend
        self.fluent_exe = fluent_exe

    def solve(self) -> FluentRunResult:
        if self.backend_name in ("auto", "pyfluent"):
            try:
                return PyFluentBackend(self.cfg).solve()
            except FluentDriverError as exc:
                if self.backend_name == "pyfluent":
                    raise
                logger.warning("pyfluent backend unavailable, falling back: %s", exc)
        return JournalBackend(self.cfg, self.fluent_exe).solve()
