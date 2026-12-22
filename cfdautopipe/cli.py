"""CFDAutoPipe command line interface.

Usage::

    python -m cfdautopipe demo                 # bundled example, end-to-end
    python -m cfdautopipe demo --offline       # artifacts only, no ANSYS
    python -m cfdautopipe run examples/pipe_flow.yaml
    python -m cfdautopipe detect
    python -m cfdautopipe dry-run examples/pipe_flow.yaml
    python -m cfdautopipe report-export RUN_DIR_OR_SNAPSHOT.json --out report.md
    python -m cfdautopipe orphans              # list leftover Fluent processes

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
    if status == "bad_config":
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
    if report.get("simulated"):
        out["simulated"] = True
        out["backend"] = report.get("backend") or "fake"
        if report.get("scenario"):
            out["scenario"] = report.get("scenario")
    return out

def cmd_run(args: argparse.Namespace) -> int:
    """Execute the full pipeline (delegates to the shared service layer)."""
    from cfdautopipe import service

    try:
        cfg = load_sim(args.yaml)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    report = service.execute(cfg, backend=args.backend,
                             auto_mesh=bool(getattr(args, "auto_mesh", False)))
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


def cmd_demo(args: argparse.Namespace) -> int:
    """Run the bundled example end-to-end (``--offline`` skips ANSYS)."""
    from cfdautopipe import demo

    report = demo.run_demo(offline=args.offline, iterations=args.iterations)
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
            language=getattr(args, "language", None))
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
    p_report_export.set_defaults(func=cmd_report_export)

    p_orphans = sub.add_parser(
        "orphans", help="list leftover Fluent processes (does not kill them)")
    p_orphans.set_defaults(func=cmd_orphans)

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
