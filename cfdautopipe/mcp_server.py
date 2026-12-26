"""Expose CFDAutoPipe's thin workflow surface as a local MCP server (stdio).

Instead of depending on the upstream (and currently version-mismatched)
``ansys-mcp-server``, this wraps a small set of existing validated functions so
an external MCP client (IDE / agent) can drive CFDAutoPipe locally:

    python -m cfdautopipe.mcp_server        # stdio transport

The surface is deliberately thin - arguments are guarded here and all real
work stays in the existing core/service functions:

    legacy: detect_env, check_yaml_ready, run_case, render_flow_image,
            generate_report, list_runs, read_geometry, search_knowledge
    read-only / planning (MCP 2.0): get_platform_capabilities,
            estimate_boundary_layer_yplus, describe_yplus_inputs,
            get_arl4929_reference, plan_arl4929_validation,
            get_cfd_workflow_guide, get_batch_progress

Safety gate for the legacy side-effectful tools: when the environment variable
``CFDAUTOPIPE_MCP_DISABLE_HEAVY`` is truthy (the DSH bundle sets it to ``1``), they
return a structured ``needs_user_approval`` refusal and start no process/write.
When the variable is unset, real solver execution still requires a per-run
approval (``approve=True`` + ``approved_by`` or a verified ``approval_file``);
omitting it returns ``approval_required`` and starts nothing.  The new MCP 2.0
tools are pure read-only / pure calculation / dry-run planning and never launch
anything.

No LLM/advisor/chat tool is part of this server.  A missing ``mcp`` package
leaves the import usable (``--list-tools`` reports nothing and ``main`` exits
with the install hint) instead of failing at import time.
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict

try:  # mcp < 2
    from mcp.server.fastmcp import FastMCP
except Exception:  # mcp >= 2 renamed FastMCP to MCPServer
    try:
        from mcp.server.mcpserver import MCPServer as _Server  # type: ignore
    except Exception:  # pragma: no cover
        _Server = None  # type: ignore
    FastMCP = _Server


@contextmanager
def _fd_stdout_to_stderr():
    """Keep Fluent/C prints off the MCP stdout channel (they corrupt JSON-RPC)."""
    try:
        saved = os.dup(1)
    except OSError:
        yield
        return
    try:
        os.dup2(2, 1)
        yield
    finally:
        try:
            os.dup2(saved, 1)
        finally:
            os.close(saved)


def _j(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _j_strict(data: Any) -> str:
    """JSON without NaN/Infinity for the new read-only/planning tools."""
    return json.dumps(data, ensure_ascii=False, allow_nan=False, default=str)


def _run_with_timeout(fn, timeout: float, label: str, out_dir: Any = None,
                      name: Any = None, run_id: Any = None) -> Dict[str, Any]:
    """Run a heavy callable with a REAL hard timeout.

    A daemon worker thread + ``join(timeout)`` (the old
    ``with ThreadPoolExecutor(...)`` blocked in ``__exit__``, making the timeout
    a no-op). On timeout we reclaim only the descendant processes the call
    SPAWNED (ownership diff, ppid-chain reachable - P1-1), so concurrent calls
    do not kill each other. The worker thread is abandoned (daemon: never
    blocks interpreter exit; the run's own ``finally`` may still close its
    session - double-reclaim is idempotent, not a race). When ``out_dir``/
    ``name`` are given, the timeout attribution is written to the run events
    file (P1-3).
    """
    from cfdautopipe import procguard

    try:
        return procguard.run_with_timeout(fn, timeout, label)
    except procguard.ProcTimeout as to:
        msg = (f"{label} timed out after {timeout:.0f}s; reclaimed "
               f"{len(to.killed)} descendant process(es) by ownership diff; "
               f"worker abandoned (no wait, idempotent)")
        if out_dir and name:
            try:
                from cfdautopipe.service.common import append_run_event

                append_run_event(out_dir, name, {
                    "run_id": run_id, "event": "timeout", "tool": label,
                    "timeout_s": timeout, "reclaimed": len(to.killed),
                    "message": msg})
            except Exception:  # noqa: BLE001
                pass
        return {"success": False, "status": "timeout", "message": msg}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": f"{label} failed: {exc}"}


_PRIME_EXTS = {".step", ".stp", ".stl", ".scdoc", ".scdocx", ".x_t", ".igs",
               ".iges", ".sat", ".par", ".x_b", ".jt"}


def _validate_geometry(geometry_file: str) -> str:
    """Path-whitelist + existence + extension guard for geometry readers."""
    if not geometry_file or not os.path.isfile(geometry_file):
        return f"geometry_file not found: {geometry_file}"
    g = _guard_path(geometry_file, "geometry_file")
    if g:
        return g
    ext = os.path.splitext(geometry_file)[1].lower()
    if ext not in _PRIME_EXTS:
        return (f"unsupported geometry extension {ext!r}; supported: "
                f"{sorted(_PRIME_EXTS)}")
    return ""


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _mcp_allow_any() -> bool:
    """Opt-OUT of the path whitelist (explicit). Default: whitelist ON."""
    return _truthy(os.environ.get("CFDAUTOPIPE_MCP_ALLOW_ANY", ""))


HEAVY_DISABLE_ENV = "CFDAUTOPIPE_MCP_DISABLE_HEAVY"
_HEAVY_GATED_TOOLS = ("run_case", "read_geometry", "render_flow_image", "generate_report")


def _heavy_disabled() -> bool:
    """True when the operator/DSH bundle asks this MCP server to stay read-only."""
    return _truthy(os.environ.get(HEAVY_DISABLE_ENV, ""))


def _heavy_disabled_payload(tool_name: str) -> Dict[str, Any] | None:
    """Structured refusal for side-effectful legacy tools while the env gate is active."""
    if not _heavy_disabled():
        return None
    return {
        "ok": False,
        "success": False,
        "status": "needs_user_approval",
        "refused": True,
        "tool": tool_name,
        "disabled_by_env": HEAVY_DISABLE_ENV,
        "heavy_started": False,
        "message": (
            f"{tool_name} is disabled by {HEAVY_DISABLE_ENV} in this read-only MCP configuration; "
            "no process was started and no file was written. The user must explicitly approve the "
            "heavy/side-effectful action; only then unset/0 the variable for this server (and reload "
            "the MCP client), and call again with a bounded plan."
        ),
        "user_action_required": [
            "confirm the specific run/tool, inputs and bounded budget",
            "explicitly enable the legacy side-effectful tool (remove the gate env and reload)",
        ],
    }


def _mcp_allowed_roots() -> list:
    import tempfile

    env = os.environ.get("CFDAUTOPIPE_MCP_ROOTS", "")
    roots = [Path(p) for p in env.split(os.pathsep) if p.strip()] if env.strip() else []
    roots += [Path.cwd(), Path(tempfile.gettempdir())]
    out = []
    for r in roots:
        try:
            out.append(r.resolve())
        except Exception:  # noqa: BLE001
            pass
    return out


def _guard_path(path: Any, kind: str = "path") -> str:
    """Path whitelist, ON by default: reject paths outside the allowed roots.

    "默认态下该拒绝的必须拒绝": a path outside the roots is refused unless the
    operator EXPLICITLY sets ``CFDAUTOPIPE_MCP_ALLOW_ANY=1``. Extend the roots
    with ``CFDAUTOPIPE_MCP_ROOTS`` (``os.pathsep``-separated). ``""`` = OK.
    """
    if not path:
        return ""
    if _mcp_allow_any():
        return ""
    try:
        rp = Path(str(path)).resolve()
    except Exception:  # noqa: BLE001
        return f"invalid {kind}: {path!r}"
    for r in _mcp_allowed_roots():
        try:
            if rp == r or rp.is_relative_to(r):
                return ""
        except Exception:  # noqa: BLE001
            continue
    return (f"{kind} {str(path)!r} is outside the allowed MCP roots "
            f"{[str(r) for r in _mcp_allowed_roots()]}; set "
            f"CFDAUTOPIPE_MCP_ROOTS to extend, or CFDAUTOPIPE_MCP_ALLOW_ANY=1 "
            f"to disable the whitelist")


if FastMCP is not None:
    mcp = FastMCP(
        "CFDAutoPipe",
        instructions=(
            "CFDAutoPipe is the deterministic hands for local CFD workflow tasks; you are the reasoning brain. "
            "Start with get_cfd_workflow_guide (or the cfdautopipe://guides/* resources) to frame the engineering, "
            "physical and mathematical problem. Default to read-only/planning tools; ask at most 1-2 plain questions "
            "and return needs_input for missing data. Offline Y+ results are initial guesses, ARL-TR-4929 is only "
            "an adjacent CFD reference (never call it validation-level), and paper values are never convergence "
            "criteria. Heavy/side-effectful legacy tools (run_case, read_geometry, render_flow_image, generate_report) "
            "may be disabled by CFDAUTOPIPE_MCP_DISABLE_HEAVY=1 and require explicit user approval."
        ),
    )

    @mcp.tool()
    def detect_env() -> str:
        """Detect installed ANSYS products (no process started)."""
        from cfdautopipe.envprobe import detect_installs
        return _j([{"version": i.version, "root": i.root,
                    "fluent": i.fluent_gui_exe or i.fluent_launcher_exe}
                   for i in detect_installs()])

    @mcp.tool()
    def list_runs(limit: int = 20) -> str:
        """List recent recorded runs (results memory DB), compact newest-first."""
        from cfdautopipe.memory import list_runs as _lr
        rows = _lr()
        n = max(1, min(100, int(limit)))
        out = []
        keys = ("time", "name", "success", "message", "CL", "CD",
                "converged", "iterations", "max_iterations", "net_total",
                "diverged", "timeout", "errored", "simulated", "backend",
                "scenario")
        for r in list(reversed(rows))[:n]:
            item = {k: r.get(k) for k in keys if r.get(k) is not None}
            if isinstance(item.get("message"), str):
                item["message"] = item["message"][:300]
            item["files_count"] = len(r.get("files") or [])
            out.append(item)
        return _j({"ok": True, "total": len(rows), "returned": len(out),
                   "runs": out})

    @mcp.tool()
    def search_knowledge(query: str, topic: str = "", limit: int = 5) -> str:
        """检索 knowledge/ 中已核验证据（只读）：返回 claims/引文/定位/caveat。

        Only verified evidence items are returned.  An assistant must cite the
        returned evidence id/citation and respect its scope/caveats; unverified
        leads are intentionally not searchable here.
        """
        try:
            q = str(query or "").strip()
            if not q:
                return _j({"ok": False, "message": "query must not be empty"})
            n = max(1, min(20, int(limit)))
            from cfdautopipe.kb import search_kb
            rows = search_kb(q, limit=n, topic=(str(topic).strip() or None))
            return _j({"ok": True, "count": len(rows), "results": rows})
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "message": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def check_yaml_ready(yaml_path: str) -> str:
        """Preflight a YAML config; returns ok + the blocking reasons (no solve)."""
        g = _guard_path(yaml_path, "yaml_path")
        if g:
            return _j({"ok": False, "reasons": [g]})
        try:
            from cfdautopipe.config import load_sim
            from cfdautopipe.preflight import run_ready

            cfg = load_sim(yaml_path)
            res = run_ready(cfg)
            return _j({"ok": bool(res.get("ok")), "errors": res.get("errors") or [],
                       "warnings": res.get("warnings") or []})
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "reasons": [f"{type(exc).__name__}: {exc}"]})

    @mcp.tool()
    def run_case(yaml_path: str, reference_length: float,
                 domain_type: str = "with_farfield",
                 user_intent: str = "",
                 max_iterations: int = 200,
                 auto_mesh: bool = False, output_dir: str = "",
                 timeout_s: float = 1800.0,
                 approve: bool = False,
                 approved_by: str = "",
                 approval_ref: str = "",
                 approval_file: str = "") -> str:
        """Run a YAML case end to end and return a STRUCTURED result.

        Routes by the YAML top-level ``solver`` (default ``fluent``).  A
        ``solver: starccm`` YAML uses the built-in STAR-CCM+ 2306 sphere
        template behind the same approval gate: without approval it returns
        ``status="approval_required"`` plus ``plan`` / ``preflight`` and starts
        nothing; an approved call returns the project run id, job id, run
        directory, forces, stop reason and readback evidence.

        Always carries ``converged`` and ``mesh_warnings`` so a caller cannot mistake a short test run for a
        validated aerodynamic result. ``CL``/``CD`` are None when the force report failed.

        Mandatory per-run consent for real execution: ``approve=True`` with
        ``approved_by`` records a caller-declared approval bound to the
        effective config/budget; or pass a verified ``approval_file``. Without
        either, real execution returns ``status="approval_required"`` (with
        ``approval_required=true`` and ``heavy_started=false``) and starts
        nothing. Read-only planning tools never require approval.

        KNOWN LIMITS (disclosed on purpose): boundary layers are currently absent (BL=0), so viscous drag and
        separation are not trustworthy; the Prime mesher may also report "Volume search failed" while the volume
        still meshes. Check ``mesh_warnings`` before using CL/CD for any decision.
        """
        _blocked = _heavy_disabled_payload("run_case")
        if _blocked:
            return _j(_blocked)
        g = _guard_path(yaml_path, "yaml_path")
        if g:
            return _j({"ok": False, "message": g})
        try:
            import uuid

            from cfdautopipe import service
            from cfdautopipe.config import load_sim

            cfg = load_sim(yaml_path)
            # the user's characteristic length is REQUIRED (the schema has no default for it): a bbox guess
            # cannot know the chord/vehicle length and would silently produce a wrong mesh.
            if not reference_length or float(reference_length) <= 0:
                return _j({"ok": False, "message": "reference_length must be > 0"})
            cfg.geometry.reference_length = float(reference_length)
            cfg.geometry.domain_type = str(domain_type or "with_farfield")
            if user_intent:
                cfg.physics.user_intent = str(user_intent)
            cfg.solve.max_iterations = int(max_iterations)
            if output_dir:
                _g = _guard_path(output_dir, "output_dir")
                if _g:
                    return _j({"ok": False, "message": _g})
                cfg.output_dir = output_dir
            from cfdautopipe import run_approval as _run_approval

            if approval_file:
                _g = _guard_path(approval_file, "approval_file")
                if _g:
                    return _j({"ok": False, "success": False, "status": "approval_rejected",
                               "code": "approval_file_outside_roots", "message": _g})
            try:
                approval = _run_approval.resolve_args(
                    cfg, approve=bool(approve), approved_by=approved_by,
                    approval_ref=approval_ref, approval_file=approval_file,
                    source="mcp", timeout_s=float(timeout_s))
            except _run_approval.ApprovalError as exc:
                return _j({"ok": False, "success": False, "status": "approval_rejected",
                           "code": exc.code,
                           "message": f"run not started: approval rejected: {exc}",
                           "heavy_started": False,
                           "approval": _run_approval.rejection_summary(exc)})
            _solver_route = str(getattr(cfg, "solver", "fluent") or "fluent").strip().lower()
            if approval is None and _solver_route != "starccm":
                _msg = _run_approval.APPROVAL_REQUIRED_MESSAGE
                return _j({
                    "ok": False, "success": False, "status": "approval_required",
                    "code": "approval_required", "name": cfg.name,
                    "message": _msg, "approval_required": True,
                    "requires_user_confirmation": True, "heavy_started": False,
                    "run_registered": False, "files": [],
                    "approval": _run_approval.required_summary(_msg),
                })
            run_id = uuid.uuid4().hex[:12]

            def _work() -> dict:
                # Solver core never generates a report; MCP callers request it
                # explicitly through the separate ``generate_report`` tool.
                rep = service.execute(cfg, auto_mesh=bool(auto_mesh), approval=approval)
                _iters = rep.get("iterations")
                if _iters is None:
                    for _f in (rep.get("files") or []):
                        if str(_f).endswith("_residuals.json"):
                            try:
                                _d = json.loads(
                                    Path(str(_f)).read_text(encoding="utf-8"))
                                _iters = max((len(v) for v in _d.values()
                                              if isinstance(v, list)), default=None)
                            except Exception:  # noqa: BLE001
                                pass
                            break
                out = {
                    "ok": bool(rep.get("success")),
                    "message": str(rep.get("message") or ""),
                    "name": rep.get("name", cfg.name),
                    "CL": rep.get("CL"),
                    "CD": rep.get("CD"),
                    "converged": rep.get("converged"),
                    "iterations": _iters,
                    "max_iterations": int(max_iterations),
                    "forces_complete": rep.get("forces_complete"),
                    "simulated": bool(rep.get("simulated")),
                    "mesh_warnings": list(rep.get("mesh_warnings") or []),
                    "files": list(rep.get("files") or []),
                    "approval": (rep.get("approval")
                                 if isinstance(rep.get("approval"), dict)
                                 else _run_approval.approval_summary(approval)),
                }
                if rep.get("simulated"):
                    out["backend"] = rep.get("backend") or "fake"
                    if rep.get("scenario"):
                        out["scenario"] = rep.get("scenario")
                # Preserve the structured STAR-CCM+ / approval-required fields
                # without changing the legacy Fluent result keys above.
                for _extra_key in (
                    "solver", "solver_label", "template", "status", "code", "job_id",
                    "run_id", "run_dir", "approval_required",
                    "requires_user_confirmation", "heavy_started", "run_registered",
                    "plan", "preflight", "errors", "stop_reason", "readback_ok",
                    "validation_level", "Fx", "Fy", "Fz", "Cz", "final_residuals",
                    "reference", "mesh", "physics", "limits", "ui_live_url",
                    "ui_live_observations", "ui_error", "starccm_summary",
                    "readback_check",
                ):
                    if _extra_key in rep and _extra_key not in out:
                        out[_extra_key] = rep[_extra_key]
                return out

            return _j(_run_with_timeout(_work, float(timeout_s), "run_case",
                                        out_dir=cfg.output_dir, name=cfg.name,
                                        run_id=run_id))
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "message": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def render_flow_image(case_or_encas: str, out_png: str = "",
                          variable: str = "pressure") -> str:
        """Render one slice with PyVista (EnSight/vtu input); returns path + value range."""
        _blocked = _heavy_disabled_payload("render_flow_image")
        if _blocked:
            return _j(_blocked)
        g = _guard_path(case_or_encas, "case_or_encas")
        if g:
            return _j({"ok": False, "reason": g})
        from cfdautopipe.post import render_contour

        out = out_png or str(Path(case_or_encas).with_suffix(f".{variable}.png"))
        info = {}
        path, reason = render_contour(case_or_encas, out, variable, info=info)
        return _j({"ok": path is not None, "path": str(path) if path else "",
                   "reason": reason, **info})

    @mcp.tool(
        name="read_geometry",
        description=("读取 CAD 几何元信息：包围盒 dims + 面区域名 face_zones"
                     "（支持 .scdoc/.scdocx/.step/.stl），不生成网格"))
    def read_geometry(geometry_file: str, units: str = "mm",
                      timeout_s: float = 600.0) -> str:
        """Read CAD geometry metadata (bbox dims + face-zone names); no meshing."""
        _blocked = _heavy_disabled_payload("read_geometry")
        if _blocked:
            return _j(_blocked)
        err = _validate_geometry(geometry_file)
        if err:
            return _j({"success": False, "message": err})

        def _work() -> Dict[str, Any]:
            from cfdautopipe.fluent_mesh import import_geometry
            return import_geometry(geometry_file, units)

        return _j(_run_with_timeout(_work, float(timeout_s), "read_geometry"))

    @mcp.tool()
    def generate_report(config_file: str, out_md: str = "",
                        fmt: str = "md") -> str:
        """从已有产物生成整合报告（纯读取，不启动 Fluent）。

        ``fmt`` 为 ``md``（默认）或 ``docx``（Word，需 python-docx）。
        Reads workflow JSON / mesh history / residuals / forces / pressure CSV
        from the run's output dir and writes ``<name>_report.<ext>``.
        """
        _blocked = _heavy_disabled_payload("generate_report")
        if _blocked:
            return _j(_blocked)
        if not config_file or not os.path.isfile(config_file):
            return _j({"success": False,
                       "message": f"config_file not found: {config_file}"})
        g = _guard_path(config_file, "config_file") or _guard_path(out_md, "out_md")
        if g:
            return _j({"success": False, "message": g})
        try:
            from cfdautopipe.config import load_sim
            from cfdautopipe.report import write_report
            cfg = load_sim(config_file)
            path = write_report(cfg, out_md or None, fmt=fmt or None)
            return _j({"success": True, "file": path})
        except Exception as exc:  # noqa: BLE001
            return _j({"success": False, "message": str(exc)})

    # ------------------------------------------------------------------
    # MCP 2.0: small read-only / pure-compute / planning surface.
    # These tools never write real data, never launch Fluent/FTM/MPI/renderers
    # and never import the heavy workflow modules.
    # ------------------------------------------------------------------
    @mcp.tool()
    def get_platform_capabilities() -> str:
        """Read-only capability map (Chinese) for the assistant: what CFDAutoPipe MCP can do now, what it cannot/does not claim, evidence limits, and tool groups readonly/planning/heavy.

        只读能力边界：Y+ 仅为离线初值；ARL-TR-4929 仅为相邻 CFD 参考与离线计划，不是验证级；
        不提供通用三维几何识别；平台路线 B（已有网格/模型+边界命名+目标）优先，A（自动建域/画网格）暂缓；
        真求解/重型计算需用户明确批准，默认只读。返回 JSON 字符串，不暴露内部路径或密钥。
        """
        try:
            from cfdautopipe import cfd_guidance as G

            disabled = _heavy_disabled()
            caps = {
                "ok": True,
                "schema_version": "cfdautopipe.mcp.capabilities.v1",
                "platform": "CFDAutoPipe",
                "role": "Model is the reasoning brain; CFDAutoPipe MCP is the deterministic hands. Tools return facts/plans; the model must not invent platform capabilities or numbers.",
                "summary_zh": (
                    "大模型是脑子，CFDAutoPipe 是手脚。默认只读/纯计算/规划：Y+ 仅是离线平板初值，不是求解后 y+ 或壁面分布；"
                    "ARL-TR-4929 仅是相邻 CFD 参考与离线/小试计划，不是实验、不是验证级；通用三维几何识别不做；"
                    "平台路线 B 优先（已有网格/模型+边界命名+目标→工况/受控计算/结构化结果），路线 A（CAD 自动建域/画网格）暂缓；"
                    "真求解/网格/几何读取等重计算必须先给计划/预算并等用户明确批准，DSH bundle 默认用 env 禁用重工具。"
                ),
                "mode": "read_only_default_side_effect_tools_disabled" if disabled else "legacy_full_access_env_unset",
                "heavy_guard": {
                    "env_name": HEAVY_DISABLE_ENV,
                    "active_in_this_server": disabled,
                    "gated_tools": list(_HEAVY_GATED_TOOLS),
                    "when_active": "returns structured needs_user_approval; starts no process and writes no file",
                    "when_env_unset": "legacy behaviour unchanged; explicit user approval is still required for heavy work",
                },
                "can_do": [
                    {
                        "capability": "Y+ offline initial guess (flat plate)",
                        "tools": ["estimate_boundary_layer_yplus", "describe_yplus_inputs"],
                        "evidence_level": "offline formula/initial guess only; incompressible smooth zero-pressure-gradient flat plate, constant properties; not a solved y+ and not a full-wall y+ distribution; out_of_range/other statuses are preserved",
                    },
                    {
                        "capability": "ARL-TR-4929 adjacent CFD reference and offline dry-run plan",
                        "tools": ["get_arl4929_reference", "plan_arl4929_validation"],
                        "evidence_level": "paper is a CFD++ k-epsilon-R computational report, not experiment; adjacent CFD reference only, not validation-level; geometry/Re identity not pointwise confirmed; planning/read-only, no solver start",
                    },
                    {
                        "capability": "Short workflow guidance for framing an engineering request",
                        "tools": ["get_cfd_workflow_guide"],
                        "resources": sorted(G.GUIDE_RESOURCE_URIS.keys()),
                        "evidence_level": "process guidance only, not physics data",
                    },
                    {
                        "capability": "Existing local read-only helpers: environment probe, run history, verified knowledge search, YAML preflight",
                        "tools": ["detect_env", "list_runs", "search_knowledge", "check_yaml_ready"],
                        "evidence_level": "returns whatever existing local records/tools report; not a validation claim",
                    },
                    {
                        "capability": "Read-only batch run progress (existing batch record/state files)",
                        "tools": ["get_batch_progress"],
                        "evidence_level": "projects existing local batch record/state files only; paths/messages/approval identities are not returned; reads never start, resume or approve a batch",
                    },
                ],
                "cannot_or_not_claimed": [
                    "No general 3D geometry recognition/CAD reconstruction; route A automatic domain/mesh generation is postponed and not a current MCP capability.",
                    "No automatic heavy solving/meshing: run_case and other side-effectful legacy tools are refused by default in the DSH bundle env; real computation requires explicit user approval and a bounded plan.",
                    "No validation-level, experimental or direct-reproduction claim: Y+ is an initial guess; ARL-TR-4929 is a paper's own CFD, not an experiment; existing ANSR A alpha=0 SA unconverged results are not an alpha=2 paper reference; paper values never enter convergence criteria.",
                    "No guarantee of full-wall real-solver y+ distribution from the offline calculator; real y+ must be checked after a solve.",
                    "No LLM/network/auto-agent loop inside this MCP server; the model/DSH client is the reasoning layer.",
                ],
                "evidence_boundaries": {
                    "yplus": "offline initial guess only; status/warnings/validity/provenance must be shown; range guards/out_of_range preserved",
                    "arl4929": "adjacent CFD reference + offline plan only; flags is_validation_level=false, is_experimental_measurement=false; candidate axis mapping unconfirmed; no paper six-coefficient claim by default",
                    "workflow_guides": "short process guidance; tool outputs and evidence flags take precedence",
                    "existing_readonly_tools": "legacy helpers with their own existing caveats; not upgraded to validation evidence",
                },
                "route_priority": (
                    "路线 B 优先：已有网格/模型 + 边界命名 + 目标 → 工况方案/受控计算/结构化结果；"
                    "路线 A（CAD 自动建域/画网格）暂缓；通用三维识别不属于当前能力。"
                    "Note: plan_arl4929_validation(route='A'|'B') uses that research plan's own route labels; "
                    "do not confuse them with the platform route B priority."
                ),
                "tool_groups": {
                    "readonly": [
                        "detect_env", "list_runs", "search_knowledge", "check_yaml_ready",
                        "get_platform_capabilities", "describe_yplus_inputs",
                        "get_arl4929_reference", "get_cfd_workflow_guide", "get_batch_progress",
                    ],
                    "planning": ["estimate_boundary_layer_yplus", "plan_arl4929_validation"],
                    "heavy": ["run_case", "read_geometry"],
                    "legacy_artifact_writers_gated_with_heavy": ["render_flow_image", "generate_report"],
                },
                "resources": sorted(G.GUIDE_RESOURCE_URIS.keys()),
                "prompt_templates": ["cfd_problem_framing"],
                "user_confirmation_required_for": [
                    "starting any solver/meshing/geometry-reader/render/report side-effectful tool",
                    "changing files, meshes, solver settings or writing outside a user-approved plan",
                    "any use of paper values as a target/reference beyond clearly labelled adjacent CFD comparison",
                ],
                "working_style": [
                    "Ask only 1-2 plain-language questions first; return needs_input with the minimum missing items instead of guessing.",
                    "Use get_cfd_workflow_guide / resources for problem framing; use read-only/planning tools by default.",
                    "State evidence level and assumptions explicitly; never overstate capabilities or claim validation-level.",
                ],
            }
            return _j_strict(caps)
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def estimate_boundary_layer_yplus(
        velocity_m_s: float,
        characteristic_length_m: float,
        density_kg_m3: float,
        target_y_plus: float | None = None,
        dynamic_viscosity_pa_s: float | None = None,
        kinematic_viscosity_m2_s: float | None = None,
        correlation: str = "schlichting_local",
        target_location: str | None = None,
        convention: str | None = None,
        growth_ratio: float | None = None,
        estimate_layers: bool = False,
        layer_count: int | None = None,
        source: str = "unspecified",
        assumptions: str | None = None,
    ) -> str:
        """Offline flat-plate y+ initial-guess calculator (pure formula; no Fluent/solver/network). Returns the existing module's JSON as a string (status/results/warnings/validity/provenance preserved).

        中文：离线平板 Y+ 初值估算，仅公式初值，不是求解后 y+ 或壁面分布。参数均用 SI：
        velocity_m_s=U 来流/边界层外缘速度 (m/s)；characteristic_length_m=L 平板前缘到关注点的流向前向距离 (m，不是弹径)；
        density_kg_m3=rho (kg/m3)；dynamic_viscosity_pa_s=mu (Pa·s) 与 kinematic_viscosity_m2_s=nu (m2/s) 二选一、互斥；
        target_y_plus 必传且无默认值（缺省返回 status=needs_input，不静默套用目标）；
        可选 correlation（默认 schlichting_local）、target_location（wall_distance 或 cell_centroid，缺省由模块决定）、
        convention（first_cell_height 约定）、growth_ratio（层厚增长率）、estimate_layers（bool）、layer_count、
        source（输入来源标签，默认 unspecified）、assumptions。状态 out_of_range/needs_input 等原样返回；
        候选物性/目标仅作说明，不自动应用；真实 y+ 必须在求解后检查壁面分布。
        """
        try:
            from cfdautopipe.boundary_layer_yplus import estimate_boundary_layer

            kwargs: Dict[str, Any] = {
                "velocity_m_s": velocity_m_s,
                "characteristic_length_m": characteristic_length_m,
                "density_kg_m3": density_kg_m3,
                "correlation": correlation,
                "estimate_layers": estimate_layers,
                "source": source,
            }
            optional = {
                "target_y_plus": target_y_plus,
                "dynamic_viscosity_pa_s": dynamic_viscosity_pa_s,
                "kinematic_viscosity_m2_s": kinematic_viscosity_m2_s,
                "target_location": target_location,
                "convention": convention,
                "growth_ratio": growth_ratio,
                "layer_count": layer_count,
                "assumptions": assumptions,
            }
            for key, value in optional.items():
                if value is not None:
                    kwargs[key] = value
            result = estimate_boundary_layer(**kwargs)
            return _j_strict(result)
        except Exception as exc:  # noqa: BLE001
            return _j_strict({
                "ok": False,
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "message": "estimate_boundary_layer_yplus refused invalid input or failed internally; no value was fabricated.",
            })

    @mcp.tool()
    def describe_yplus_inputs(lang: str = "zh") -> str:
        """Return the offline Y+ calculator's input guide, correlation choices and candidate defaults (explanations only; nothing is auto-applied).

        中文：返回输入指南、关联式候选说明与候选默认值说明；lang 支持 zh（默认）或 en，其他值返回结构化错误。
        本工具不进行计算、不写文件、不自动套用候选默认值；target_y_plus 仍必须由用户提供。
        """
        try:
            language = str(lang).strip().lower() if isinstance(lang, str) else ""
            if language not in ("zh", "en"):
                return _j_strict({
                    "ok": False, "status": "invalid_language", "lang": lang,
                    "allowed_languages": ["zh", "en"],
                    "message": "lang must be 'zh' or 'en'",
                })
            from cfdautopipe import boundary_layer_yplus as Y

            return _j_strict({
                "ok": True,
                "language": language,
                "inputs": Y.describe_inputs(language),
                "correlations": Y.describe_correlations(language),
                "suggested_defaults_not_applied": Y.suggested_defaults(language),
                "candidate_defaults_note": "候选物性/目标/默认选项只用于向用户解释并由用户确认；本工具和计算器不会自动应用它们。",
                "target_y_plus_required": True,
            })
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def get_arl4929_reference() -> str:
        """Read-only ARL-TR-4929 paper reference: working conditions, Table A-1/A-2 values, origin/evidence flags and target-case context. No solver, no dry-run execution, no validation claim.

        中文：只读返回论文工况/表值/来源与边界 flags（来自 arl4929_validation 常量）；论文是相邻 CFD 参考而非实验，
        几何/Re 未逐点确认，论文值不得作为收敛判据；不返回或声称已验证的论文六系数映射。
        """
        try:
            import copy as _copy

            from cfdautopipe import arl4929_validation as A

            ref = _copy.deepcopy(A.PAPER_REFERENCE)
            flags = _copy.deepcopy(A.PAPER_REFERENCE_FLAGS)
            target = _copy.deepcopy(A.TARGET_CASE)
            return _j_strict({
                "ok": True,
                "schema_version": A.SCHEMA_VERSION,
                "module_version": A.MODULE_VERSION,
                "reference": ref,
                "flags": flags,
                "target_case": target,
                "reference_kind": flags.get("reference_kind"),
                "evidence_note": (
                    "ARL-TR-4929 is an adjacent CFD reference (CFD++ k-epsilon-R), not an experiment and not "
                    "validation-level; paper values are never convergence criteria. Candidate axis mappings remain "
                    "unconfirmed, so no paper six-coefficient output is asserted as validated."
                ),
                "dry_run_available": "plan_arl4929_validation",
            })
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def plan_arl4929_validation(route: str = "A") -> str:
        """Return the offline dry-run ARL-TR-4929 validation plan (budgets, convergence criteria, confirmation/gap flags). Pure planning: there is NO execute parameter, and this tool never launches Fluent/solver/subprocess or starts a heavy task.

        中文：只读返回离线 dry-run 计划/预算/收敛判据/确认与缺口 flags；route 仅支持 A（默认）或 B，其他值返回结构化错误。
        本工具不接受 execute 参数；任何真实求解都需另行用户明确批准。
        """
        try:
            from cfdautopipe import arl4929_validation as A

            route_value = str(route).strip().upper() if isinstance(route, str) else ""
            if route_value not in ("A", "B"):
                return _j_strict({
                    "ok": False,
                    "status": "invalid_route",
                    "route": route,
                    "allowed_routes": ["A", "B"],
                    "message": "route must be 'A' or 'B'; no plan was built and nothing was executed.",
                })
            plan = A.build_dry_run_plan(route_value)
            if not isinstance(plan, dict):
                return _j_strict({"ok": False, "status": "error", "error": "build_dry_run_plan returned non-dict"})
            plan["ok"] = True
            plan["mcp_execution"] = "dry_run_only_no_solver_no_subprocess"
            return _j_strict(plan)
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def get_cfd_workflow_guide(topic: str = "problem_framing", lang: str = "zh") -> str:
        """Short practical workflow guidance (Chinese or English) for using the platform honestly.

        Topics: problem_framing (default; 工程问题→物理问题→数学问题→证据/确认，只问 1–2 个白话问题，缺项 needs_input),
        supported (what the platform can/cannot do now; route B priority; heavy gated), yplus (offline initial-guess use/limits),
        validation (ARL-TR-4929 adjacent CFD reference; not experiment/validation-level). lang: zh (default) or en.
        Invalid topic/lang returns a structured error; this is process guidance, not physics data.
        """
        try:
            from cfdautopipe import cfd_guidance as G

            return _j_strict(G.get_guide(topic, lang))
        except Exception as exc:  # noqa: BLE001
            return _j({"ok": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"})

    @mcp.tool()
    def get_batch_progress(batch_id: str = "") -> str:
        """Read-only batch run progress from existing local batch records/states.

        With no batch_id, lists known batches (newest first); with batch_id,
        returns that batch or a structured not_found marker.  Returns batch id,
        status, total/completed/failed/skipped/pending_approval counts, progress
        percentage, current item and last update timestamps.  It never exposes
        local paths, error messages or approval identities, and never starts,
        resumes or approves a batch; invalid input returns a structured error.
        """
        try:
            from cfdautopipe import batch_progress as BP

            bid = batch_id.strip() if isinstance(batch_id, str) else ""
            if bid:
                data = BP.batch_detail(bid)
            else:
                data = BP.list_batches()
            return _j_strict(data)
        except Exception:  # noqa: BLE001 - never leak host paths/traceback
            return _j_strict({
                "ok": False, "read_only": True,
                "error_code": "batch_progress_unavailable",
                "message": "batch progress is temporarily unavailable",
            })

    # MCP resources: same shared guidance source as the tool above (default zh).
    if hasattr(mcp, "resource"):
        @mcp.resource(
            "cfdautopipe://guides/problem-framing",
            name="guide_problem_framing",
            description="Short framing guide: engineering -> physics -> math -> evidence/confirmation.",
            mime_type="text/plain",
        )
        def guide_problem_framing() -> str:
            from cfdautopipe.cfd_guidance import get_guide_text
            return get_guide_text("problem_framing", "zh")

        @mcp.resource(
            "cfdautopipe://guides/capabilities",
            name="guide_capabilities",
            description="Short read-only capability/limits guide for CFDAutoPipe MCP.",
            mime_type="text/plain",
        )
        def guide_capabilities() -> str:
            from cfdautopipe.cfd_guidance import get_guide_text
            return get_guide_text("supported", "zh")

        @mcp.resource(
            "cfdautopipe://guides/yplus",
            name="guide_yplus",
            description="Offline flat-plate Y+ initial-guess inputs and limitations.",
            mime_type="text/plain",
        )
        def guide_yplus() -> str:
            from cfdautopipe.cfd_guidance import get_guide_text
            return get_guide_text("yplus", "zh")

        @mcp.resource(
            "cfdautopipe://guides/validation",
            name="guide_validation",
            description="ARL-TR-4929 evidence boundaries and validation wording.",
            mime_type="text/plain",
        )
        def guide_validation() -> str:
            from cfdautopipe.cfd_guidance import get_guide_text
            return get_guide_text("validation", "zh")

    # MCP prompt template (generic MCP clients). DSH's mcp-client does not surface
    # MCP prompt templates, so get_cfd_workflow_guide(topic=...) is the equivalent tool fallback.
    if hasattr(mcp, "prompt"):
        @mcp.prompt(
            name="cfd_problem_framing",
            description="Frame a CFD user question via engineering -> physics -> mathematics -> evidence/confirmation, without inventing capabilities or numbers.",
        )
        def cfd_problem_framing(user_question: str = "") -> str:
            from cfdautopipe.cfd_guidance import build_problem_framing_prompt
            return build_problem_framing_prompt(user_question)

    def list_registered_tools() -> list:
        """Return ``[(name, description), ...]`` for the tools this server exposes."""
        import asyncio

        try:
            tools = asyncio.run(mcp.list_tools())
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"could not list tools: {exc}") from exc
        return [(getattr(t, "name", "?"), getattr(t, "description", "") or "")
                for t in tools]

    def main() -> None:
        import sys

        if "--list-tools" in sys.argv:
            for name, desc in list_registered_tools():
                print(f"{name}\t{desc.splitlines()[0] if desc else ''}")
            return
        mcp.run(transport="stdio")
else:  # pragma: no cover
    def list_registered_tools() -> list:
        return []

    def main() -> None:
        raise SystemExit("mcp package not installed: pip install mcp")


if __name__ == "__main__":
    main()
