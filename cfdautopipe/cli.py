"""CFDAutoPipe command line interface.

Usage::

    python -m cfdautopipe demo                 # bundled example, end-to-end
    python -m cfdautopipe demo --offline       # artifacts only, no ANSYS
    python -m cfdautopipe run examples/pipe_flow.yaml --approve --approved-by NAME
    python -m cfdautopipe detect
    python -m cfdautopipe dry-run examples/pipe_flow.yaml
    python -m cfdautopipe report-export RUN_DIR_OR_SNAPSHOT.json --out report.md
    python -m cfdautopipe inspect-case CASE_OR_RUN_DIR [--json]   # read-only case/project info
    python -m cfdautopipe orphans              # list leftover Fluent processes
    python -m cfdautopipe batch-run STUDY_BUNDLE --out batch.json   # plan/preflight only
    python -m cfdautopipe batch-run batch.json --execute --approve --approved-by NAME
    python -m cfdautopipe approve-run case.yaml --approved-by NAME --out approval.json
    python -m cfdautopipe run case.yaml --approve --approved-by NAME
    python -m cfdautopipe estimate-runtime --yaml case.yaml --json  # offline history only

Exit codes: 0 ok, 1 run failure, 2 bad config, 3 environment problem,
4 unexpected error, 130 interrupted.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import List, Optional

from cfdautopipe import __version__
from cfdautopipe.config import ConfigError, load_sim

#: process exit codes (stable contract for scripting / batch / CI).
EXIT_OK = 0        # success
EXIT_RUN = 1       # run failure (mesh/solve/extract stage)
EXIT_CONFIG = 2    # bad/missing configuration
EXIT_ENV = 3       # environment problem (ANSYS missing / license unavailable)
EXIT_ERROR = 4     # unexpected internal error
EXIT_INTERRUPT = 130

#: message/status hints that mean "environment problem", not "bad run".
_ENV_HINTS = (
    "no ansys installation", "not installed", "not detected", "no ansys",
    "license", "awp_root", "pyfluent", "fluent executable",
    "need_install", "need_license",
)


def _classify_failure(report: dict) -> int:
    """Map a failed report to ``EXIT_ENV`` or ``EXIT_RUN``."""
    status = str(report.get("status") or report.get("error") or "").lower()
    if status in ("bad_config", "approval_required", "approval_rejected",
                  "approval_record_failed"):
        return EXIT_CONFIG
    if status in ("need_install", "need_license", "env"):
        return EXIT_ENV
    msg = str(report.get("message") or "").lower()
    if any(h in msg for h in _ENV_HINTS):
        return EXIT_ENV
    return EXIT_RUN


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )


def cmd_detect(args: argparse.Namespace) -> int:
    """List detected ANSYS installations."""
    from cfdautopipe.envprobe import check_launchers, detect_installs

    installs = detect_installs()
    if not installs:
        print("No ANSYS installation detected on this machine.")
        print("Expected roots: C:\\Program Files\\ANSYS Inc (or %ANSYSDIR%).")
        return EXIT_ENV
    from cfdautopipe.envprobe import save_root

    save_root(installs[0].root)
    print(f"Detected {len(installs)} ANSYS installation(s):\n")
    for inst in installs:
        print(f"  version   : {inst.version}  (source: {inst.source})")
        print(f"  root      : {inst.root}")
        print(f"  workbench : {inst.workbench_exe or '-'}")
        print(f"  fluent    : {inst.fluent_gui_exe or inst.fluent_launcher_exe or '-'}")
        for line in check_launchers(inst):
            print(f"    {line}")
        print()
    return 0


def cmd_dry_run(args: argparse.Namespace) -> int:
    """Validate the YAML and print the execution plan without launching ANSYS."""
    from cfdautopipe.drivers.fluent import build_journal
    from cfdautopipe.envprobe import detect_latest

    try:
        cfg = load_sim(args.yaml)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    if str(getattr(cfg, "solver", "fluent") or "fluent").strip().lower() == "starccm":
        from cfdautopipe import starccm_generic
        from cfdautopipe import starccm_sphere

        try:
            # Opt-in generic driver (geometry.parametric.starccm_generic);
            # legacy solver: starccm YAMLs still use the built-in sphere path.
            _mod = starccm_generic if starccm_generic.is_generic_case(cfg) else starccm_sphere
            pf = _mod.preflight(cfg)
            plan_doc = _mod.plan(cfg)
        except Exception as exc:  # noqa: BLE001
            print(f"STAR-CCM+ preflight error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return EXIT_CONFIG
        print(f"dry-run for STAR-CCM+ simulation '{cfg.name}' (NO solver launched)")
        print(f"  solver/template : starccm / {plan_doc.get('template')}"
              + (f" (mode={plan_doc.get('mode')})" if plan_doc.get("mode") else ""))
        print(f"  geometry        : {plan_doc.get('geometry')}")
        print(f"  mesh            : {plan_doc.get('mesh', {}).get('summary')}")
        print(f"  physics         : {plan_doc.get('physics')}")
        print(f"  realtime        : {plan_doc['parameters']['realtime']}")
        print(f"  budget/stop     : max_iterations={plan_doc['parameters']['max_iterations']}, "
              f"chunk={plan_doc['parameters']['chunk_iterations']}, "
              f"residual_target={plan_doc['parameters']['residual_target']}, "
              f"force_rel_tol={plan_doc['parameters']['force_rel_tol']}, "
              f"max_wall_ms={plan_doc['parameters']['max_wall_ms']}")
        print(f"  preflight       : {'OK' if pf.get('ok') else 'FAILED'}")
        for err in (pf.get("errors") or []):
            print(f"    ERROR: {err}")
        for warn in (pf.get("warnings") or []):
            print(f"    WARNING: {warn}")
        print("  approval        : required before any real run (no solver started)")
        return EXIT_OK if pf.get("ok") else EXIT_CONFIG

    latest = detect_latest()
    print(f"dry-run for simulation '{cfg.name}'")
    print("  ansys version : environment-determined"
          + (f" (detected: {latest.version})" if latest else " (none detected)"))
    print(f"  output dir    : {cfg.output_dir}")
    print(f"  geometry      : {cfg.geometry.file or '(parametric/none)'}")
    print(f"  mesh method   : {cfg.mesh.method}")
    print(f"  fluid model   : {cfg.fluid.model} / {cfg.fluid.viscosity_model} / {cfg.fluid.time}")
    print(f"  max iterations: {cfg.solve.max_iterations}")
    print(f"  boundaries    : {list(cfg.boundary.boundaries.keys())}")
    print(f"  results fields: {cfg.results.fields}")

    # B1: pre-flight. This is the PLANNING front door, so a missing input file is
    # reported as a warning rather than blocking a plan that launches nothing
    # (require_inputs=False). Everything else - declared-but-unwired fields,
    # shadowed input sources, numbers with no basis - is reported with the
    # severity of its consequence.
    from cfdautopipe.precheck import precheck, report_text

    rep = precheck(cfg, path=args.yaml, require_inputs=False)
    print()
    print(report_text(rep))

    print("\nplanned stages:")
    print("  1. detect ANSYS install")
    print("  2. open/create workbench project")
    print("  3. insert components (DesignModel/Geometry/Mesh/Fluent)")
    print("  4. configure fluent data model")
    print("  5. run workflow -> solve")
    print("  6. extract results + write report")
    print("\npreview of generated fluent journal:")
    journal = build_journal(cfg)
    for line in journal.splitlines():
        print(f"    {line}")
    return EXIT_OK


def result_summary(report: dict, cfg) -> dict:
    """Machine-readable run summary for the WebUI (the CLI text has no stable shape)."""
    out = {
        "name": report.get("name", getattr(cfg, "name", "")),
        "success": bool(report.get("success")),
        "message": str(report.get("message") or ""),
        "CL": report.get("CL"),
        "CD": report.get("CD"),
        "forces_complete": report.get("forces_complete"),
        "converged": report.get("converged"),
        "iterations": report.get("iterations"),
        "max_iterations": getattr(getattr(cfg, "solve", None), "max_iterations", None),
        "mesh_warnings": list(report.get("mesh_warnings") or []),
        "files": [str(f) for f in (report.get("files") or [])],
    }
    if report.get("auto_report") is not None:
        out["auto_report"] = report.get("auto_report")
    if report.get("snapshot_path") is not None:
        out["snapshot_path"] = report.get("snapshot_path")
    if report.get("snapshot_error"):
        out["snapshot_error"] = report.get("snapshot_error")
    if report.get("approval") is not None:
        out["approval"] = report.get("approval")
    if report.get("simulated"):
        out["simulated"] = True
        out["backend"] = report.get("backend") or "fake"
        if report.get("scenario"):
            out["scenario"] = report.get("scenario")
    return out

def cmd_run(args: argparse.Namespace) -> int:
    """Execute the full pipeline (requires explicit approval; delegates to service)."""
    from cfdautopipe import service
    from cfdautopipe import run_approval

    try:
        cfg = load_sim(args.yaml)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    approval = None
    try:
        approval = run_approval.resolve_args(
            cfg, approve=bool(getattr(args, "approve", False)),
            approved_by=getattr(args, "approved_by", None),
            approval_ref=getattr(args, "approval_ref", None),
            approval_file=getattr(args, "approval_file", None),
            source="cli")
    except run_approval.ApprovalError as exc:
        print(f"approval error: [{exc.code}] {exc}", file=sys.stderr)
        return EXIT_CONFIG

    if approval is None:
        # P0-1 fail-closed default: clicking/typing `run` without approval must
        # not reach the service's solver path, write a result summary, or
        # register anything.  Read-only planning is `dry-run`.
        msg = run_approval.APPROVAL_REQUIRED_MESSAGE
        print(f"approval required [approval_required]: {msg}", file=sys.stderr)
        print("hint: --approve --approved-by NAME [--approval-ref REF] or "
              "--approval-file FILE; create one with "
              "`cfdautopipe approve-run YAML --approved-by NAME --out FILE`",
              file=sys.stderr)
        return EXIT_CONFIG

    exec_kwargs = {"backend": args.backend,
                   "auto_mesh": bool(getattr(args, "auto_mesh", False))}
    exec_kwargs["approval"] = approval
    report = service.execute(cfg, **exec_kwargs)
    if isinstance(report, dict) and "approval" not in report:
        # e.g. an injected fake service in tests; never invent an approved status.
        report["approval"] = run_approval.approval_summary(approval)
    # Optional auto-report is an outer CLI concern (WebUI runs the CLI as a
    # child process too).  It never changes the solve success/exit status.
    try:
        from cfdautopipe.report_hook import attach_optional_report

        report = attach_optional_report(
            cfg, report,
            auto_report=False if bool(getattr(args, "no_report", False)) else None,
            engine=getattr(args, "report_engine", "legacy"),
            language=getattr(args, "language", None))
    except Exception as _exc:  # noqa: BLE001 - report hook must never fail a run
        report["auto_report"] = {
            "requested": not bool(getattr(args, "no_report", False)),
            "ok": False, "files": [],
            "error": f"{type(_exc).__name__}: {_exc}",
        }
        print(f"report hook failed (non-fatal): {report['auto_report']['error']}",
              file=sys.stderr)
    # a machine-readable summary for the WebUI (CL/CD were only in prose before)
    try:
        import json as _json
        from pathlib import Path as _Path

        out = _Path(str(cfg.output_dir))
        out.mkdir(parents=True, exist_ok=True)
        summary = result_summary(report, cfg)
        (out / f"{cfg.name}.result.json").write_text(
            _json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as _exc:  # noqa: BLE001 - the summary must never fail a run
        print(f"result summary skipped: {_exc}", file=sys.stderr)
    print("\n=== CFDAutoPipe run report ===")
    print(f"name    : {report.get('name', cfg.name)}")
    print(f"success : {report.get('success')}")
    if report.get("simulated"):
        print(f"simulated: true (backend={report.get('backend') or 'fake'}"
              + (f", scenario={report.get('scenario')}" if report.get("scenario") else "")
              + "；模拟运行，非真实求解)")
    print(f"message : {report.get('message')}")
    print(f"files   : {report.get('files') or '-'}")
    _approval_info = report.get("approval") if isinstance(report, dict) else None
    if isinstance(_approval_info, dict) and _approval_info.get("status") == "recorded":
        print(f"approval: recorded ({_approval_info.get('approval_id')} by "
              f"{_approval_info.get('approved_by')})")
    elif isinstance(_approval_info, dict):
        print(f"approval: {_approval_info.get('status') or 'unrecorded'}")
    auto_info = report.get("auto_report")
    if isinstance(auto_info, dict) and auto_info.get("requested"):
        if auto_info.get("ok"):
            print(f"report  : {', '.join(auto_info.get('files') or [])}")
        else:
            print(f"report failed (non-fatal): {auto_info.get('error') or 'unknown error'}",
                  file=sys.stderr)
    if report.get("success"):
        return EXIT_OK
    return _classify_failure(report)


def cmd_approve_run(args: argparse.Namespace) -> int:
    """Create a verifiable, scope-bound approval file for one YAML (no solver)."""
    from cfdautopipe import run_approval

    try:
        cfg = load_sim(args.yaml)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    try:
        record = run_approval.create_approval(
            cfg, approved_by=args.approved_by,
            source=str(getattr(args, "source", "cli") or "cli"),
            approval_ref=getattr(args, "approval_ref", None),
            timeout_s=getattr(args, "timeout_s", None))
        info = run_approval.write_approval_file(
            record, args.out, overwrite=bool(getattr(args, "force", False)))
    except run_approval.ApprovalError as exc:
        print(f"approval error: [{exc.code}] {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except OSError as exc:
        print(f"approval file write failed: {exc}", file=sys.stderr)
        return EXIT_RUN
    print("=== CFDAutoPipe approve-run ===")
    print(f"approval_id : {info.get('approval_id')}")
    print(f"approved_by : {record.get('approved_by')}")
    print(f"approved_at : {record.get('approved_at')}")
    print(f"source      : {record.get('source')}")
    print(f"yaml_sha256 : {(record.get('scope') or {}).get('yaml_sha256')}")
    print(f"config_sha256: {(record.get('scope') or {}).get('config_sha256')}")
    print(f"record_sha256: {info.get('record_sha256')}")
    print(f"file        : {info.get('path')}")
    print(f"file_sha256 : {info.get('file_sha256')}")
    print("no solver started; pass with: cfdautopipe run YAML --approval-file FILE")
    return EXIT_OK


def cmd_estimate_runtime(args: argparse.Namespace) -> int:
    """Wrapper: keep stdout a single JSON document in --json mode."""
    json_mode = bool(getattr(args, "json", False))
    prev_log_disable = logging.root.manager.disable
    if json_mode:
        logging.disable(logging.CRITICAL)
    try:
        return _cmd_estimate_runtime(args)
    finally:
        if json_mode:
            logging.disable(prev_log_disable)


def _cmd_estimate_runtime(args: argparse.Namespace) -> int:
    """Offline/read-only historical runtime estimate (never launches a solver)."""
    import json as _json

    from cfdautopipe import runtime_estimate as RE

    query = {}
    if getattr(args, "yaml", None):
        try:
            cfg = load_sim(args.yaml)
        except ConfigError as exc:
            print(f"config error: {exc}", file=sys.stderr)
            return EXIT_CONFIG
        query.update({
            "dimension": cfg.dimension,
            "time_model": cfg.fluid.time,
            "solver_model": cfg.fluid.model,
            "turbulence_model": cfg.fluid.viscosity_model,
            "iterations": cfg.solve.max_iterations,
        })
    for key in ("scope", "dimension", "time_model", "solver_model", "turbulence_model",
                "iterations", "iterations_tolerance", "case_sha256", "mesh_sha256"):
        value = getattr(args, key, None)
        if value is not None:
            query[key] = value
    if bool(getattr(args, "ignore_iterations", False)):
        query.pop("iterations", None)
    roots = list(getattr(args, "root", None) or [])
    result = RE.estimate_runtime(
        query or None, roots=roots or None,
        min_samples=int(getattr(args, "min_samples", RE.DEFAULT_MIN_SAMPLES)),
        include_diagnostic=bool(getattr(args, "include_diagnostic", False)))
    if bool(getattr(args, "json", False)):
        print(_json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=== CFDAutoPipe estimate-runtime (offline/read-only, historical analogues) ===")
        print(f"status       : {result.get('status')}")
        print(f"query        : {_json.dumps(result.get('query'), ensure_ascii=False, sort_keys=True)}")
        print(f"samples      : matched={result.get('samples_matched')} "
              f"total={result.get('samples_total')} min_samples={result.get('min_samples')}")
        if result.get("status") == "ok":
            est = result["estimate"]["elapsed_s"]
            print(f"median_s     : {est['median']}  IQR={est['iqr']}  "
                  f"(p25={est['p25']}, p75={est['p75']}, n={est['n']})")
            print(f"range_s      : {est['min']} .. {est['max']}")
            print(f"label        : {result.get('label')}")
            for warning in result["estimate"].get("warnings") or []:
                print(f"warning      : {warning}")
        elif result.get("status") == "invalid_query":
            for err in result.get("errors") or []:
                print(f"error        : {err}", file=sys.stderr)
        else:
            reason = (result.get("insufficient_reason") or {}).get("message") or "insufficient data"
            print(f"reason       : {reason}")
            print("ETA          : unavailable (nothing was estimated)")
        print(f"generated_at : {result.get('generated_at')}")
        for src in (result.get("data_sources") or {}).get("adapters") or []:
            print(f"source       : {src.get('source')} path={src.get('path')} "
                  f"files={src.get('files_scanned')} records_used={src.get('records_used')}")
        for lim in result.get("limitations") or []:
            print(f"limitation   : {lim}")
    status = result.get("status")
    if status == "invalid_query":
        return EXIT_CONFIG
    if status in ("ok", "insufficient_data"):
        return EXIT_OK
    return EXIT_RUN


def cmd_demo(args: argparse.Namespace) -> int:
    """Run the bundled example end-to-end (``--offline`` skips ANSYS/approval)."""
    from cfdautopipe import demo

    report = demo.run_demo(
        offline=args.offline, iterations=args.iterations,
        approve=bool(getattr(args, "approve", False)),
        approved_by=getattr(args, "approved_by", None),
        approval_ref=getattr(args, "approval_ref", None),
        approval_file=getattr(args, "approval_file", None),
        source="cli")
    if (isinstance(report, dict) and report.get("success")
            and not bool(getattr(args, "offline", False))):
        # Optional auto report is an outer CLI concern; offline demo remains
        # artifact-only and report failure never fails the demo.
        try:
            from cfdautopipe.report_hook import attach_optional_report

            report = attach_optional_report(
                load_sim(demo.example_config()), report,
                engine=getattr(args, "report_engine", "legacy"),
                language=getattr(args, "language", None))
        except Exception as _exc:  # noqa: BLE001
            report["auto_report"] = {
                "requested": True, "ok": False, "files": [],
                "error": f"{type(_exc).__name__}: {_exc}",
            }
        auto_info = report.get("auto_report")
        if isinstance(auto_info, dict) and auto_info.get("requested") and not auto_info.get("ok"):
            print(f"report failed (non-fatal): {auto_info.get('error') or 'unknown error'}",
                  file=sys.stderr)
    files = [str(f) for f in (report.get("files") or [])]
    print("\n=== CFDAutoPipe demo ===")
    print(f"name    : {report.get('name', '-')}")
    print(f"success : {report.get('success')}")
    print(f"message : {report.get('message')}")
    if files:
        print("产物：")
        for f in files:
            print(f"  - {f}")
        out_dir = str(Path(files[0]).parent)
        print(f"\n输出目录：{out_dir}")
        print("下一步：查看上面的 *_forces.txt / *_xy_pressure.csv，"
              "或运行 `python -m cfdautopipe.report <配置>` 生成汇总报告。")
    if report.get("success"):
        return EXIT_OK
    return _classify_failure(report)


def cmd_report(args: argparse.Namespace) -> int:
    """Build a Markdown/Word report from an existing run's artifacts."""
    from cfdautopipe.report import write_report

    try:
        cfg = load_sim(args.yaml)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    try:
        written = write_report(
            cfg, args.out or None, fmt=args.format or None,
            language=getattr(args, "language", None),
            include_evidence=not bool(getattr(args, "no_evidence", False)),
            kb_dir=getattr(args, "kb_dir", None) or None)
    except Exception as exc:  # noqa: BLE001
        print(f"report failed: {exc}", file=sys.stderr)
        return EXIT_RUN
    print(f"wrote: {written}")
    return EXIT_OK


def _report_export_inputs(args: argparse.Namespace) -> list:
    """Collect positional inputs plus --snapshot/--run-dir options in order."""
    items = list(getattr(args, "inputs", None) or [])
    items.extend(getattr(args, "snapshots", None) or [])
    items.extend(getattr(args, "run_dirs", None) or [])
    return items


def cmd_report_export(args: argparse.Namespace) -> int:
    """Explicitly export a built-in Markdown or DOCX report + manifest from snapshots.

    Offline/read-only over run snapshots; never launches Fluent and never
    overwrites an existing report or manifest.  Exit code 0 means the report
    was exported (``context_status`` may still be WARN/FAIL/NOT_RUN); exit
    code 1 means no report could be exported (see structured summary).
    """
    import json as _json

    from cfdautopipe.report_service import export_report_files

    export_kwargs = {}
    if str(getattr(args, "format", "md") or "md").lower() == "docx":
        export_kwargs["exporter"] = "docx"
    if bool(getattr(args, "embed_figures", False)):
        export_kwargs["embed_figures"] = True
    if getattr(args, "figure_base_dir", None):
        export_kwargs["figure_base_dir"] = getattr(args, "figure_base_dir")
    if bool(getattr(args, "no_evidence", False)):
        export_kwargs["include_evidence"] = False
    if getattr(args, "kb_dir", None):
        export_kwargs["kb_dir"] = getattr(args, "kb_dir")
    requested_language = getattr(args, "language", None)
    if requested_language is None:
        requested_language = getattr(args, "lang", None)
    summary = export_report_files(
        _report_export_inputs(args),
        plan=getattr(args, "plan", None) or None,
        stability_result=getattr(args, "stability_result", None) or None,
        output=getattr(args, "output", None) or None,
        manifest=getattr(args, "manifest", None) or None,
        output_dir=getattr(args, "output_dir", None) or None,
        write_manifest=not bool(getattr(args, "no_manifest", False)),
        language=requested_language or None,
        context_case_id=getattr(args, "context_case_id", None) or None,
        **export_kwargs,
    )
    if bool(getattr(args, "json", False)):
        print(_json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("=== CFDAutoPipe report-export ===")
        print(f"ok           : {summary.get('ok')}")
        print(f"status       : {summary.get('status')}")
        print(f"context      : {summary.get('context_status')}")
        print(f"context_hash : {summary.get('context_hash') or '-'}")
        print(f"output       : {summary.get('output') or '-'}")
        print(f"manifest     : {summary.get('manifest_path') or '-'}")
        for w in summary.get("warnings") or []:
            text = w.get("message") if isinstance(w, dict) else w
            print(f"warning: {text}", file=sys.stderr)
        for e in summary.get("errors") or []:
            if isinstance(e, dict):
                code = e.get("code") or "error"
                text = e.get("message") or ""
                print(f"error: {code}: {text}", file=sys.stderr)
            else:
                print(f"error: {e}", file=sys.stderr)
    return EXIT_OK if summary.get("ok") else EXIT_RUN


def cmd_orphans(args: argparse.Namespace) -> int:
    """List leftover Fluent processes (lists only, never kills them)."""
    from cfdautopipe import procguard

    if not procguard.available():
        print("psutil not installed: cannot scan for leftover processes",
              file=sys.stderr)
        return EXIT_ENV
    rows = procguard.scan_residue()
    if not rows:
        print("no leftover Fluent processes found")
        return EXIT_OK
    print(f"found {len(rows)} Fluent-related process(es) "
          "(listed only, nothing was killed):")
    for r in rows:
        print(f"  pid={r.get('pid')!s:<8} name={r.get('name')}")
    print("\nreclaim manually only if you are sure they are yours "
          "(e.g. `taskkill /PID <pid> /T /F` on Windows).")
    return EXIT_OK


def _batch_budget_from_args(args: argparse.Namespace) -> Optional[dict]:
    raw = {}
    if getattr(args, "max_cases", None) is not None:
        raw["max_cases"] = args.max_cases
    if getattr(args, "per_case_timeout_s", None) is not None:
        raw["per_case_timeout_s"] = args.per_case_timeout_s
    if getattr(args, "max_total_wall_s", None) is not None:
        raw["max_total_wall_s"] = args.max_total_wall_s
    return raw or None


def cmd_batch_run(args: argparse.Namespace) -> int:
    """Plan/validate a batch offline; execute only with explicit approval.

    Default (no --execute) is plan + preflight validation only: no solver
    import/launch, no state file, no output directory writes.  Execution
    requires a persisted immutable batch record (--out or an existing record
    path) plus --approve --approved-by NAME or --approval-file PATH.
    """
    import json as _json

    from cfdautopipe import batch_run as BR

    budget_args = _batch_budget_from_args(args)
    budget_override = None
    json_mode = bool(getattr(args, "json", False))
    prev_log_disable = logging.root.manager.disable
    if json_mode:
        # keep stdout a single JSON document (validation logs INFO lines)
        logging.disable(logging.CRITICAL)
    try:
        if BR.is_batch_record_file(args.source):
            record_path = Path(args.source).expanduser().resolve()
            if getattr(args, "out", None) and Path(args.out).expanduser().resolve() != record_path:
                raise BR.BatchError(
                    "--out differs from the existing batch record path; refusing",
                    code="record_path_mismatch")
            record = BR.load_batch_record(record_path)
            budget_override = budget_args
        else:
            out_arg = getattr(args, "out", None)
            out_path = Path(out_arg).expanduser().resolve() if out_arg else None
            if out_path is not None and out_path.exists():
                existing = BR.load_batch_record(out_path)
                fresh = BR.build_batch_record(args.source, budget=budget_args)
                if existing.get("plan_sha256") != fresh.get("plan_sha256"):
                    raise BR.BatchError(
                        f"batch record already exists at {out_path} with a different plan; refusing to overwrite",
                        code="record_conflict")
                record = existing
                record_path = out_path
                budget_override = budget_args
            else:
                record = BR.build_batch_record(args.source, budget=budget_args)
                record_path = out_path
                if out_path is not None:
                    BR.write_batch_record(record, out_path)
        if args.execute and record_path is None:
            raise BR.BatchError(
                "--execute requires --out <batch_record.json> (or pass an existing batch record path)",
                code="record_path_required")
        result = BR.run_batch_record(
            record_path if record_path is not None else record,
            execute=bool(args.execute),
            approve=bool(getattr(args, "approve", False)),
            approved_by=getattr(args, "approved_by", None),
            approval_ref=getattr(args, "approval_ref", None),
            approval_file=getattr(args, "approval_file", None),
            resume=bool(getattr(args, "resume", False)),
            budget_override=budget_override if args.execute else None,
        )
    except BR.BatchError as exc:
        if json_mode:
            logging.disable(prev_log_disable)
            print(_json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"refused: [{exc.code}] {exc}", file=sys.stderr)
            if isinstance(exc.details, list):
                for item in exc.details[:20]:
                    if isinstance(item, dict):
                        print(f"  - [{item.get('code', 'error')}] {item.get('case_id') or ''} "
                              f"{item.get('message', '')}", file=sys.stderr)
                    else:
                        print(f"  - {item}", file=sys.stderr)
        return EXIT_CONFIG

    if json_mode:
        logging.disable(prev_log_disable)
    if json_mode:
        print(_json.dumps(result, ensure_ascii=False, indent=2))
    elif not result.get("executed"):
        validation = result.get("validation") or {}
        print("=== CFDAutoPipe batch-run (plan/preflight only) ===")
        print(f"batch_id    : {result.get('batch_id')}")
        print(f"record      : {result.get('record_path') or '-'}")
        print(f"plan_sha256 : {result.get('plan_sha256')}")
        print(f"case_total  : {result.get('case_total')}")
        print(f"status      : {result.get('status')}  validation_ok={validation.get('ok')}")
        print(f"budget      : {_json.dumps(result.get('budget'), ensure_ascii=False)}")
        for c in result.get("cases") or []:
            print(f"  - {c.get('case_index')}. {c.get('case_id')} [{c.get('status')}] "
                  f"yaml_sha256={str((c.get('yaml') or {}).get('sha256') or '')[:12]}... "
                  f"inputs_sha256={str((c.get('inputs') or {}).get('sha256') or '')[:12]}... "
                  f"-> {c.get('output_dir')}")
            for reason in c.get("blocked_reasons") or []:
                print(f"      blocked: {reason}")
        for e in validation.get("errors") or []:
            print(f"error: [{e.get('code')}] {e.get('case_id') or ''} {e.get('message')}",
                  file=sys.stderr)
        for w in validation.get("warnings") or []:
            print(f"warning: [{w.get('case_id') or ''}] {w.get('message')}", file=sys.stderr)
        if result.get("blocked_cases"):
            print(f"blocked_cases (not in executable list): {len(result['blocked_cases'])}")
        print("no solver started. To execute (still needs explicit user approval of the real run): "
              "--execute --approve --approved-by <name> [--approval-ref REF] or --approval-file FILE")
    else:
        print("=== CFDAutoPipe batch-run ===")
        print(f"batch_id    : {result.get('batch_id')}")
        print(f"status      : {result.get('status')}  ok={result.get('ok')}  "
              f"case_total={result.get('case_total')}")
        print(f"record      : {result.get('record_path')}")
        print(f"state       : {result.get('state_path')}")
        print(f"approval    : {((result.get('approval') or {}).get('approved_by'))} "
              f"ref={((result.get('approval') or {}).get('approval_ref'))}")
        for c in result.get("cases") or []:
            extra = (" reason=" + str(c.get("not_run_reason"))) if c.get("not_run_reason") else ""
            if c.get("resumed"):
                extra += " (resumed: skipped completed)"
            print(f"  - {c.get('case_index')}. {c.get('case_id')} [{c.get('status')}] "
                  f"success={c.get('success')} elapsed_s={c.get('elapsed_s')}{extra}")
            if c.get("message") and c.get("status") not in ("completed",):
                print(f"      {str(c.get('message'))[:300]}")
    if not result.get("executed"):
        return EXIT_OK if result.get("ok") else EXIT_CONFIG
    status = str(result.get("status") or "")
    if result.get("interrupted") or status == "cancelled":
        return EXIT_INTERRUPT
    if status == "aborted_env_error":
        return EXIT_ENV
    if status == "completed" and result.get("ok"):
        return EXIT_OK
    return EXIT_RUN


def cmd_starccm_probe(args: argparse.Namespace) -> int:
    """Read-only STAR-CCM+ 2306 probe: detect / dry-run / fake status.

    This command never launches STAR-CCM+, never writes a macro and never
    starts a real or simulated solve; it only reports offline status.
    """
    json_mode = bool(getattr(args, "json", False))
    prev_log_disable = logging.root.manager.disable
    if json_mode:
        # keep stdout a single JSON document (config loading may emit logs)
        logging.disable(logging.CRITICAL)
    try:
        return _cmd_starccm_probe(args)
    finally:
        if json_mode:
            logging.disable(prev_log_disable)


def _cmd_starccm_probe(args: argparse.Namespace) -> int:
    import json as _json

    from cfdautopipe import starccm_adapter as SA

    mode = str(getattr(args, "mode", "all") or "all")
    cfg = None
    if getattr(args, "yaml", None):
        try:
            cfg = load_sim(args.yaml)
        except ConfigError as exc:
            print(f"config error: {exc}", file=sys.stderr)
            return EXIT_CONFIG

    payload = {}
    if mode in ("all", "detect"):
        payload["detect"] = SA.detect_starccm()
    if mode in ("all", "dry-run"):
        payload["dry_run"] = SA.build_dry_run_plan(
            cfg,
            yaml_path=getattr(args, "yaml", None),
            output_dir=getattr(args, "output_dir", None),
            max_iterations=getattr(args, "max_iterations", None),
            wall_time_s=getattr(args, "wall_time_s", None),
            max_cores=getattr(args, "max_cores", None),
        )
    if mode in ("all", "fake"):
        payload["fake"] = SA.fake_status()

    if bool(getattr(args, "json", False)):
        if mode == "all":
            out = {
                "schema": "starccm.probe.v1",
                "baseline_version": SA.BASELINE_VERSION,
                "read_only": True,
                "executes_solver": False,
                **payload,
            }
        else:
            key = "dry_run" if mode == "dry-run" else mode
            out = payload[key]
        print(_json.dumps(out, ensure_ascii=False, indent=2))
        return EXIT_OK

    print("=== CFDAutoPipe STAR-CCM+ 2306 probe (read-only, no solve) ===")
    if "detect" in payload:
        det = payload["detect"]
        print(f"detect.status          : {det.get('status')}")
        print(f"detect.version         : {det.get('version') or '-'} "
              f"(baseline_match={det.get('baseline_match')})")
        print(f"detect.licence         : {det.get('licence', {}).get('status')} "
              "(unverified, keys not reported)")
        print(f"detect.real_execution  : ready={det.get('real_execution_ready')} "
              "(P1 offline skeleton)")
    if "dry_run" in payload:
        plan = payload["dry_run"]
        print(f"dry_run.status         : {plan.get('status')} "
              f"(executes_solver={plan.get('executes_solver')})")
        print(f"dry_run.macro          : {plan.get('macro', {}).get('suggested_path')} "
              "(suggested only, not generated)")
        print(f"dry_run.output         : {plan.get('output', {}).get('directory')}")
        budget = plan.get("budget") or {}
        print(f"dry_run.budget         : max_iterations={budget.get('max_iterations')} "
              f"wall_time_s={budget.get('wall_time_s')} max_cores={budget.get('max_cores')}")
        print(f"dry_run.approval       : required={plan.get('approval', {}).get('required')}")
    if "fake" in payload:
        fake = payload["fake"]
        print(f"fake.backend           : {fake.get('backend')} "
              f"(simulated={fake.get('simulated')}, deterministic={fake.get('deterministic')})")
        print(f"fake.auto_selectable   : {fake.get('auto_selectable')} "
              f"(explicit_opt_in_required={fake.get('explicit_opt_in_required')})")
        print(f"fake.executes_solver   : {fake.get('executes_solver')}")
    print("no solver was launched; use --json for machine-readable output.")
    return EXIT_OK


def cmd_inspect_case(args: argparse.Namespace) -> int:
    """Read-only case / project inspection (``cfdautopipe.case_inspection.v1``).

    Delegates to :mod:`cfdautopipe.case_inspect`.  Static reading is the
    default (h5py / metadata parsing, no licence required); ``--app`` is the
    explicit opt-in for a live read-only reopen and never saves or iterates.
    """
    from cfdautopipe.case_inspect import run_cli

    return run_cli(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cfdautopipe", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    p_detect = sub.add_parser("detect", help="detect installed ANSYS products")
    p_detect.set_defaults(func=cmd_detect)

    p_dry = sub.add_parser("dry-run", help="validate YAML and print the execution plan")
    p_dry.add_argument("yaml", help="path to simulation YAML")
    p_dry.set_defaults(func=cmd_dry_run)

    p_run = sub.add_parser("run", help="execute the full simulation pipeline")
    p_run.add_argument("yaml", help="path to simulation YAML")
    p_run.add_argument(
        "--backend",
        choices=["auto", "pyfluent", "journal", "fake", "mock"],
        default="auto",
        help="fluent solve backend (default: auto). DEV/TEST ONLY: fake/mock runs "
             "a deterministic simulated session and marks all results simulated; "
             "auto never resolves to fake",
    )
    p_run.add_argument(
        "--auto-mesh",
        action="store_true",
        help="geometry-only: run the mesh decision chain first (default: off; "
             "without it a geometry-only run returns a route hint instead)",
    )
    p_run.add_argument(
        "--no-report",
        action="store_true",
        help="skip the optional post-solve report (it can still be generated "
             "explicitly with `cfdautopipe report`)",
    )
    p_run.add_argument(
        "--report-engine",
        choices=["legacy", "report-context"],
        default="legacy",
        help="post-solve report backend: legacy report.py (default, unchanged) "
             "or explicit opt-in built-in ReportContext Markdown exporter",
    )
    p_run.add_argument(
        "--language", "--lang", dest="language", choices=["zh", "en"], default=None,
        help="report language override for the optional auto-report "
             "(default: report.language from YAML, else zh)",
    )
    p_run.add_argument(
        "--approve", action="store_true",
        help="REQUIRED for real execution unless --approval-file is given: "
             "record a per-run approval bound to this YAML/config/budget "
             "(requires --approved-by; does not bypass any operator gate)")
    p_run.add_argument(
        "--approved-by", default=None,
        help="approver identity recorded with --approve (caller-declared, not SSO)")
    p_run.add_argument(
        "--approval-ref", default=None,
        help="optional approval reference/ticket recorded with --approve")
    p_run.add_argument(
        "--approval-file", default=None,
        help="REQUIRED alternative to --approve: verified approval JSON (from "
             "`approve-run`) bound to this exact YAML/effective config/budget; "
             "cannot be combined with --approve")
    p_run.set_defaults(func=cmd_run)

    p_demo = sub.add_parser("demo", help="run the bundled example end-to-end")
    p_demo.add_argument("--offline", action="store_true",
                        help="generate artifacts only, do not launch ANSYS")
    p_demo.add_argument("--iterations", type=int, default=None,
                        help="override max iterations")
    p_demo.add_argument(
        "--report-engine",
        choices=["legacy", "report-context"],
        default="legacy",
        help="post-solve report backend: legacy (default) or report-context opt-in",
    )
    p_demo.add_argument(
        "--language", "--lang", dest="language", choices=["zh", "en"], default=None,
        help="report language override (default: report.language from YAML, else zh)",
    )
    p_demo.add_argument(
        "--approve", action="store_true",
        help="REQUIRED for the real (non-offline) demo unless --approval-file is "
             "given: record a per-run approval (requires --approved-by)")
    p_demo.add_argument(
        "--approved-by", default=None,
        help="approver identity recorded with --approve (caller-declared, not SSO)")
    p_demo.add_argument(
        "--approval-ref", default=None,
        help="optional approval reference/ticket recorded with --approve")
    p_demo.add_argument(
        "--approval-file", default=None,
        help="verified approval JSON bound to the bundled demo config/budget")
    p_demo.set_defaults(func=cmd_demo)

    p_report = sub.add_parser(
        "report", help="build a Markdown/Word report from run artifacts")
    p_report.add_argument("yaml", help="path to simulation YAML")
    p_report.add_argument("--out", default="", help="output path (.md/.docx)")
    p_report.add_argument("--format", choices=["md", "docx"], default="",
                          help="output format (inferred from --out)")
    p_report.add_argument(
        "--language", "--lang", dest="language", choices=["zh", "en"], default=None,
        help="report language (default: report.language from YAML, else zh)")
    p_report.add_argument(
        "--no-evidence", action="store_true",
        help="do not auto-assemble verified knowledge-base evidence citations")
    p_report.add_argument(
        "--kb-dir", default=None,
        help="optional read-only knowledge base directory (catalog.yaml + evidence/)")
    p_report.set_defaults(func=cmd_report)

    p_report_export = sub.add_parser(
        "report-export",
        aliases=["report-context", "export-report"],
        help="on demand: export built-in Markdown or DOCX report + manifest from result snapshots")
    p_report_export.add_argument(
        "inputs", nargs="*",
        help="result snapshot JSON file(s) and/or run output directory(ies) "
             "containing *_result_snapshot*.json")
    p_report_export.add_argument(
        "--snapshot", dest="snapshots", action="append", default=[],
        help="additional snapshot file/directory (repeatable)")
    p_report_export.add_argument(
        "--run-dir", "--run-output-dir", dest="run_dirs", action="append", default=[],
        help="additional run output directory to scan for snapshots (repeatable)")
    p_report_export.add_argument(
        "--plan", default=None,
        help="optional study plan JSON/YAML path")
    p_report_export.add_argument(
        "--stability", "--stability-result", dest="stability_result", default=None,
        help="optional stability_result JSON path")
    p_report_export.add_argument(
        "--out", "--output", dest="output", default=None,
        help="report output path; must not exist (default: fresh timestamped .md/.docx file)")
    p_report_export.add_argument(
        "--manifest", default=None,
        help="manifest JSON path; must not exist (default: fresh sibling *.manifest.json)")
    p_report_export.add_argument(
        "--out-dir", dest="output_dir", default=None,
        help="directory for the default output/manifest")
    p_report_export.add_argument(
        "--no-manifest", action="store_true",
        help="do not write a manifest file (manifest is still returned in --json summary)")
    p_report_export.add_argument(
        "--language", "--lang", dest="language", choices=["zh", "en"], default=None,
        help="report render language: zh or en (default: zh)")
    p_report_export.add_argument(
        "--case-id", dest="context_case_id", default=None,
        help="optional explicit study-level context case_id")
    p_report_export.add_argument(
        "--json", action="store_true", help="print only the structured JSON summary")
    p_report_export.add_argument(
        "--format", choices=["md", "docx"], default="md",
        help="built-in report format (default: md)")
    p_report_export.add_argument(
        "--embed-figures", action="store_true",
        help="DOCX only: validate declared figure files/SHA-256 and embed them with numbered captions")
    p_report_export.add_argument(
        "--figure-base-dir", default=None,
        help="base directory used to resolve relative figure paths when embedding")
    p_report_export.add_argument(
        "--no-evidence", action="store_true",
        help="do not auto-assemble verified knowledge-base evidence citations")
    p_report_export.add_argument(
        "--kb-dir", default=None,
        help="optional read-only knowledge base directory (catalog.yaml + evidence/)")
    p_report_export.set_defaults(func=cmd_report_export)

    p_orphans = sub.add_parser(
        "orphans", help="list leftover Fluent processes (does not kill them)")
    p_orphans.set_defaults(func=cmd_orphans)

    p_batch = sub.add_parser(
        "batch-run", aliases=["run-batch"],
        help="plan/validate a multi-case batch offline; execute only with explicit approval")
    p_batch.add_argument(
        "source",
        help="study bundle directory (with plan.json), plan.json, batch manifest JSON, "
             "or an existing immutable batch record JSON")
    p_batch.add_argument(
        "--out", default=None,
        help="immutable batch record JSON to create (exclusive; never overwritten); "
             "required for --execute unless source is an existing batch record")
    p_batch.add_argument(
        "--execute", action="store_true",
        help="execute sequentially through the existing service.execute path "
             "(requires explicit approval; default is plan/preflight only)")
    p_batch.add_argument(
        "--approve", action="store_true",
        help="explicit approval for this execution (must be combined with --approved-by unless --approval-file supplies it)")
    p_batch.add_argument(
        "--approved-by", default=None,
        help="approver identity recorded in the batch state (required with --approve)")
    p_batch.add_argument(
        "--approval-ref", default=None,
        help="optional approval reference / ticket recorded in the batch state")
    p_batch.add_argument(
        "--approval-file", default=None,
        help="JSON approval file with approved_by and optional batch_id/record_sha256/plan_sha256 binding")
    p_batch.add_argument(
        "--resume", action="store_true",
        help="resume an existing batch state; refuses on any plan/YAML/mesh/inputs hash mismatch")
    p_batch.add_argument("--max-cases", type=int, default=None,
                         help="budget cap: only cases with case_index <= N may start")
    p_batch.add_argument("--per-case-timeout-s", type=float, default=None,
                         help="per-case wall timeout budget (cooperative: caps solve.stall_timeout_sec and is checked per case)")
    p_batch.add_argument("--max-total-wall-s", type=float, default=None,
                         help="invocation wall budget; no further cases start once exceeded")
    p_batch.add_argument("--json", action="store_true", help="print only the structured JSON result")
    p_batch.set_defaults(func=cmd_batch_run)

    p_approve = sub.add_parser(
        "approve-run",
        help="write a verifiable per-run approval JSON bound to one YAML/config/budget (no solver)")
    p_approve.add_argument("yaml", help="path to simulation YAML")
    p_approve.add_argument("--approved-by", required=True,
                           help="approver identity to record (caller-declared, not SSO)")
    p_approve.add_argument("--out", required=True,
                           help="approval JSON file to create (refuses to overwrite unless --force)")
    p_approve.add_argument("--approval-ref", default=None,
                           help="optional approval reference/ticket")
    p_approve.add_argument("--source", choices=["cli", "user_conversation"], default="cli",
                           help="declared approval source (default: cli)")
    p_approve.add_argument("--timeout-s", type=float, default=None,
                           help="optional timeout budget to bind (needed when an MCP caller verifies with timeout_s)")
    p_approve.add_argument("--force", action="store_true",
                           help="overwrite an existing approval file")
    p_approve.set_defaults(func=cmd_approve_run)

    p_est = sub.add_parser(
        "estimate-runtime",
        help="offline/read-only historical runtime estimate (no solver, no ETA guarantee)")
    p_est.add_argument("--yaml", default=None,
                       help="derive query conditions from a simulation YAML (read-only canonical load)")
    p_est.add_argument("--scope", choices=["run", "solve", "postprocess"], default=None,
                       help="which recorded scope to estimate (default: run)")
    p_est.add_argument("--dimension", choices=["2d", "3d"], default=None)
    p_est.add_argument("--time-model", dest="time_model",
                       choices=["steady", "transient"], default=None)
    p_est.add_argument("--solver-model", dest="solver_model", default=None,
                       help="e.g. pressure-based or density-based-implicit")
    p_est.add_argument("--turbulence-model", dest="turbulence_model", default=None,
                       help="recorded turbulence/viscosity model label, e.g. laminar")
    p_est.add_argument("--iterations", type=int, default=None)
    p_est.add_argument("--iterations-tolerance", dest="iterations_tolerance",
                       type=float, default=None,
                       help="relative iterations tolerance (default 0.25; also at least 1 iteration)")
    p_est.add_argument("--ignore-iterations", action="store_true",
                       help="do not filter by iteration count (even if --yaml supplied one)")
    p_est.add_argument("--case-sha256", dest="case_sha256", default=None)
    p_est.add_argument("--mesh-sha256", dest="mesh_sha256", default=None)
    p_est.add_argument("--min-samples", dest="min_samples", type=int, default=3,
                       help="minimum matched samples required before any statistics/estimate (>=2)")
    p_est.add_argument("--include-diagnostic", action="store_true",
                       help="include diagnostic-only/smoke runs (kept flagged; excluded by default)")
    p_est.add_argument("--root", action="append", default=[],
                       help="data directory to scan (repeatable; default: repo data/)")
    p_est.add_argument("--json", action="store_true",
                       help="print only the structured JSON result")
    p_est.set_defaults(func=cmd_estimate_runtime)

    p_starccm = sub.add_parser(
        "starccm-probe",
        help="read-only STAR-CCM+ 2306 detect / dry-run / fake status (no solver)")
    p_starccm.add_argument(
        "--mode", choices=["all", "detect", "dry-run", "fake"], default="all",
        help="which offline status to report (default: all)")
    p_starccm.add_argument(
        "--yaml", default=None,
        help="optional simulation YAML used only to fill the dry-run plan (read-only)")
    p_starccm.add_argument(
        "--output-dir", dest="output_dir", default=None,
        help="dry-run only: suggested output directory (nothing is written)")
    p_starccm.add_argument(
        "--max-iterations", dest="max_iterations", type=int, default=None,
        help="dry-run only: planned iteration budget (nothing is run)")
    p_starccm.add_argument(
        "--wall-time-s", dest="wall_time_s", type=float, default=None,
        help="dry-run only: planned wall-time budget in seconds")
    p_starccm.add_argument(
        "--max-cores", dest="max_cores", type=int, default=None,
        help="dry-run only: planned core budget")
    p_starccm.add_argument(
        "--json", action="store_true", help="print structured JSON only")
    p_starccm.set_defaults(func=cmd_starccm_probe)

    p_inspect = sub.add_parser(
        "inspect-case",
        help="read-only inspect a .sim/.cas/.cas.h5/.dat.h5/.msh/.msh.h5/.h5/.stl/.step/.scdocx "
             "file or project run directory (no solver, hashes before/after)")
    p_inspect.add_argument(
        "path",
        help="case/simulation/geometry file or project run directory "
             "(directories with runs/ resolve to the latest run)")
    p_inspect.add_argument("--json", action="store_true",
                           help="print only the structured cfdautopipe.case_inspection.v1 JSON")
    p_inspect.add_argument("--timeout-s", dest="timeout_s", type=float, default=60.0,
                           help="worker wall-clock timeout in seconds (default 60; killed on timeout)")
    p_inspect.add_argument("--app", dest="app", action="store_true",
                           help="explicit opt-in: also reopen in the real app (licence + time; "
                                "never saves, never iterates, never runs user macros)")
    p_inspect.add_argument("--no-app", dest="app", action="store_false",
                           help="static-only mode (default)")
    p_inspect.add_argument("--app-engine", dest="app_engine",
                           choices=["auto", "fluent", "starccm"], default="auto",
                           help="application used with --app (default auto by format)")
    p_inspect.add_argument("--data", dest="data_file", default=None,
                           help="optional Fluent companion .dat/.dat.h5 (default: auto-discover)")
    p_inspect.add_argument("--companion", action="append", default=[],
                           help="optional companion file(s); hashed and recorded only")
    p_inspect.add_argument("--out", default=None,
                           help="optional path to write the JSON result (must not be a source file)")
    p_inspect.add_argument("--no-bounds", dest="compute_bounds", action="store_false",
                           help="skip static node/vertex bounding-box computation")
    p_inspect.set_defaults(func=cmd_inspect_case, app=False, compute_bounds=True)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return EXIT_INTERRUPT
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("cfdautopipe.cli").exception("unexpected error")
        print(f"unexpected error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
