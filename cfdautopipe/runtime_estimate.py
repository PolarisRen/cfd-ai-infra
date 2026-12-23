"""Offline runtime estimation from real historical run records (read-only).

This module answers one narrow question: *what did comparable recorded runs
actually take?*  It never launches a solver, never writes to the run history and
never fabricates an ETA.  All numbers are taken from explicit timing fields in
real local run records:

* ``data/job_progress/*/progress.jsonl`` -> ``job_finished.elapsed_s``
  (generic/b1 jobs; iterations from ``iterations_completed``, dimension/time
  from the job meta budget summary; a matching run snapshot fills extra fields);
* run snapshots (v2 ``*_snapshot.json`` / ``*_result_snapshot.json`` under
  ``data/runs``) -> top-level ``wall_time_s`` + ``iterations`` + solver/case/
  input fields;
* ANSR acceptance record -> per-mesh ``total_elapsed_s`` sums of real run
  records (explicitly excludes postprocess, which is recorded separately);
* ARL stage results -> ``solver_result.json`` / ``postprocess_result.json``
  ``elapsed_s`` (kept as stage-scoped rows, never added to full-run rows).

``projects/results_db.json`` and ``output/history.jsonl`` are inspected for
provenance, but they carry no trusted elapsed field in the current schema and
are **never** used as timing samples.  Diagnostic-only/smoke runs and records
whose identifiers look synthetic (test/fake/mock/fixture) are excluded by
default; the former can be requested explicitly with ``include_diagnostic``,
the latter never.

The returned status is one of ``ok`` (enough matched sample rows; descriptive
median/quartiles/range only), ``insufficient_data`` (with a reason, no ETA) or
``invalid_query``.  Results are labelled uncalibrated historical analogues -
not a schedule commitment, convergence prediction or validation claim.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

SCHEMA_VERSION = "cfdautopipe.runtime_estimate.v1"
DEFAULT_MIN_SAMPLES = 3
MIN_ALLOWED_SAMPLES = 2
DEFAULT_ITERATION_TOLERANCE = 0.25
MAX_PLAUSIBLE_ELAPSED_S = 7 * 24 * 3600.0  # a week; larger values are rejected as outliers
LABEL = "uncalibrated_historical_analogue_only_not_an_eta_commitment"
VALID_SCOPES = ("run", "solve", "postprocess")
_DIMENSIONS = ("2d", "3d")
_TIME_MODELS = ("steady", "transient")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_SYNTHETIC_TOKENS = {"test", "tests", "fake", "mock", "dummy", "fixture",
                     "fixtures", "synthetic", "unittest", "pytest"}
_ELAPSED_LEDGER_KEYS = ("elapsed_s", "wall_time_s", "elapsed", "wall_time", "duration_s")

LIMITATIONS = [
    "uncalibrated historical analogues only; not an ETA commitment, schedule guarantee or convergence prediction",
    "elapsed values are recorded local wall-clock facts from previous runs; hardware, load, solver version and settings may differ",
    "no extrapolation, iteration-scaling or synthetic fill is performed; sparse/unmatched conditions return insufficient_data with no ETA",
    "diagnostic-only/smoke runs are excluded by default (include_diagnostic=True opts in and keeps the diagnostic label)",
    "synthetic/test-looking records and invalid/out-of-range durations are excluded (durations above 7 days count as outliers); results_db.json/history.jsonl are inspected only, never used as timing",
    "full-run rows, solver-stage rows and postprocess-stage rows are kept separate by scope and are never summed",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _rel(path: Path, base: Optional[Path]) -> str:
    try:
        if base is not None:
            return path.resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        pass
    return str(path)


def _norm_sha(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:"):]
    return text if _SHA_RE.match(text) else None


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(f):
        return None
    return f


def _positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value) if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        n = int(value.strip())
        return n if n > 0 else None
    return None


def _norm_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _iso_from_ts(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).astimezone().isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _mtime_iso(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
    except OSError:
        return None


def _new_candidate(kind: str, path: Path, record_id: str, elapsed_s: Any,
                   **kw: Any) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "kind": kind,
        "path": path,
        "record_id": str(record_id or ""),
        "elapsed_s": elapsed_s,
        "scope": kw.pop("scope", "run"),
        "iterations": kw.pop("iterations", None),
        "iterations_requested": kw.pop("iterations_requested", None),
        "case_id": kw.pop("case_id", None),
        "study_id": kw.pop("study_id", None),
        "dimension": _norm_text(kw.pop("dimension", None)),
        "time_model": _norm_text(kw.pop("time_model", None)),
        "solver_model": _norm_text(kw.pop("solver_model", None)),
        "turbulence_model": _norm_text(kw.pop("turbulence_model", None)),
        "processors": kw.pop("processors", None),
        "mesh_cells": kw.pop("mesh_cells", None),
        "case_sha256": _norm_sha(kw.pop("case_sha256", None)),
        "mesh_sha256": _norm_sha(kw.pop("mesh_sha256", None)),
        "started_at": kw.pop("started_at", None),
        "finished_at": kw.pop("finished_at", None),
        "status": kw.pop("status", None),
        "converged": kw.pop("converged", None),
        "quality_flags": list(kw.pop("quality_flags", None) or []),
        "verification_level": kw.pop("verification_level", None),
        "notes": list(kw.pop("notes", None) or []),
        "also_seen_in": [],
        "synthetic": False,
        "diagnostic_only": False,
        "_priority": kw.pop("priority", 50),
    }
    rec.update(kw)
    return rec


def _tokens(text: Any) -> set:
    return set(t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t)


def _looks_synthetic(c: Mapping[str, Any], base: Optional[Path]) -> bool:
    names = [c.get("case_id"), c.get("study_id"), c.get("record_id")]
    p = ptr_path(c)
    rel = _rel(p, base) if p is not None else ""
    for text in names + [rel]:
        if _tokens(text) & _SYNTHETIC_TOKENS:
            return True
    return False


def ptr_path(c: Mapping[str, Any]) -> Optional[Path]:
    p = c.get("path")
    return p if isinstance(p, Path) else None


def _id_related(a: Any, b: Any) -> bool:
    sa, sb = _norm_text(a), _norm_text(b)
    if not sa or not sb:
        return True
    if sa == sb or sa in sb or sb in sa:
        return True
    ta, tb = [t for t in re.split(r"[^a-z0-9]+", sa) if t], [t for t in re.split(r"[^a-z0-9]+", sb) if t]
    if not ta or not tb or ta[-1] != tb[-1]:
        return False
    # Same run recorded under a longer display name (e.g. B1 job study id
    # "b1_trial1_smoke5_final2" vs snapshot case
    # "b1_trial1_medium_stairstep2_smoke5_final2"): same trailing run token
    # plus at least two shared tokens.
    return len(set(ta) & set(tb)) >= 2


def _is_duplicate(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    if a.get("scope") != b.get("scope"):
        return False
    # The same physical run recorded by two different adapters (job_progress vs
    # snapshot vs B1 result) can report a different iteration counter (e.g. B1
    # snapshot vs job_finished); elapsed + related case/run id identify it.
    # Within one source keep the iteration count as part of the identity.
    if a.get("kind") == b.get("kind"):
        ia, ib = a.get("iterations"), b.get("iterations")
        if ia is not None and ib is not None and ia != ib:
            return False
        if (ia is None) != (ib is None):
            return False
    ea, eb = float(a["elapsed_s"]), float(b["elapsed_s"])
    if abs(ea - eb) > max(1.0, 0.005 * max(ea, eb)):
        return False
    name_a = a.get("case_id") or a.get("study_id")
    name_b = b.get("case_id") or b.get("study_id")
    return _id_related(name_a, name_b)


# ---------------------------------------------------------------------------
# adapters
# ---------------------------------------------------------------------------
def _scan_job_progress(jp_dir: Path, base: Optional[Path]) -> Dict[str, Any]:
    candidates: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    errors: List[str] = []
    files = 0
    jobs = 0
    unfinished = 0
    if not jp_dir.is_dir():
        return {"candidates": candidates, "excluded": excluded, "errors": errors,
                "files_scanned": 0, "jobs_seen": 0, "unfinished": 0}
    for jd in sorted(p for p in jp_dir.iterdir() if p.is_dir()):
        pf = jd / "progress.jsonl"
        if not pf.is_file():
            continue
        jobs += 1
        files += 1
        events: List[Dict[str, Any]] = []
        try:
            for line in pf.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    errors.append(f"{_rel(pf, base)}: malformed JSONL line")
                    continue
                if isinstance(ev, dict):
                    events.append(ev)
        except OSError as exc:
            errors.append(f"{_rel(pf, base)}: {exc}")
            continue
        finished = [e for e in events
                    if (e.get("type") or e.get("event")) == "job_finished"]
        if not finished:
            unfinished += 1
            continue
        ev = finished[-1]
        meta: Dict[str, Any] = {}
        mf = jd / "job_meta.json"
        if mf.is_file():
            try:
                loaded = json.loads(mf.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    meta = loaded
            except (OSError, json.JSONDecodeError):
                errors.append(f"{_rel(mf, base)}: unreadable job meta")
        budget = meta.get("budget_summary") if isinstance(meta.get("budget_summary"), dict) else {}
        outcome = ev.get("outcome") if isinstance(ev.get("outcome"), dict) else {}
        verification = str(outcome.get("verification_level") or ev.get("verification_level") or "")
        grade = str(outcome.get("grade") or "")
        flags: List[str] = []
        ver_upper = verification.upper()
        if ("DIAGNOSTIC_ONLY" in ver_upper or grade.lower() == "diagnostic_only"
                or "DIAGNOSTIC_ONLY" in str(ev.get("status") or "").upper()):
            flags.append("diagnostic_only")
        study_id = ev.get("study_id") or meta.get("study_id") or jd.name
        job_id = ev.get("job_id") or jd.name
        c = _new_candidate(
            "job_progress", pf, str(job_id), ev.get("elapsed_s"), scope="run",
            iterations=ev.get("iterations_completed"),
            iterations_requested=(budget.get("max_iterations") or budget.get("effective")
                                  or budget.get("cap")),
            case_id=str(study_id), study_id=str(study_id),
            dimension=budget.get("dimension"),
            time_model=budget.get("time"),
            processors=budget.get("processor_count"),
            started_at=_iso_from_ts(meta.get("started_at")),
            finished_at=_iso_from_ts(ev.get("finished_at") or ev.get("ts")),
            status=ev.get("status"), quality_flags=flags,
            verification_level=verification or None,
            notes=["elapsed from job_finished.elapsed_s"],
            priority=10,
        )
        candidates.append(c)
    return {"candidates": candidates, "excluded": excluded, "errors": errors,
            "files_scanned": files, "jobs_seen": jobs, "unfinished": unfinished}


def _is_snapshot_v2(doc: Any) -> bool:
    if not isinstance(doc, dict):
        return False
    sv = doc.get("schema_version")
    try:
        ok_schema = float(sv) == 2.0
    except (TypeError, ValueError):
        ok_schema = False
    return ok_schema and "wall_time_s" in doc and isinstance(doc.get("run"), dict)


def _snapshot_candidate(j: Mapping[str, Any], path: Path) -> Dict[str, Any]:
    run = j.get("run") if isinstance(j.get("run"), dict) else {}
    case = j.get("case") if isinstance(j.get("case"), dict) else {}
    solver = j.get("solver") if isinstance(j.get("solver"), dict) else {}
    model = j.get("model") if isinstance(j.get("model"), dict) else {}
    inp = j.get("input") if isinstance(j.get("input"), dict) else {}
    cfg_in = inp.get("config") if isinstance(inp.get("config"), dict) else {}
    b1 = j.get("b1_adapter") if isinstance(j.get("b1_adapter"), dict) else {}
    flags: List[str] = []
    ver = str(b1.get("verification_level") or j.get("verification_level") or "")
    blob = " ".join([str(ver), str(run.get("message") or ""), str(b1.get("status") or ""),
                     str(j.get("status") or "")]).lower()
    if "diagnostic_only" in blob or "diagnostic only" in blob or "smoke path diagnostic" in blob:
        flags.append("diagnostic_only")
    quality = j.get("quality") if isinstance(j.get("quality"), dict) else {}
    if quality.get("status") and str(quality.get("status")).upper() == "WARN":
        flags.append("quality_warn")
    if j.get("converged") is False:
        flags.append("not_converged")
    return _new_candidate(
        "run_snapshot", path,
        str(run.get("run_id") or case.get("case_id") or case.get("name") or path.stem),
        j.get("wall_time_s"), scope="run",
        iterations=j.get("iterations"),
        case_id=case.get("case_id") or case.get("name") or j.get("case_id"),
        dimension=cfg_in.get("dimension"),
        time_model=solver.get("time"), solver_model=solver.get("model"),
        turbulence_model=solver.get("turbulence_model"),
        processors=solver.get("parallel"),
        case_sha256=model.get("case_sha256") or model.get("mesh_sha256"),
        mesh_sha256=model.get("mesh_sha256"),
        started_at=_iso_from_ts(run.get("started_at")),
        finished_at=_iso_from_ts(run.get("finished_at")),
        status=run.get("status") or b1.get("status"),
        converged=j.get("converged"), quality_flags=flags,
        verification_level=ver or None,
        notes=["elapsed from snapshot wall_time_s"],
        priority=20,
    )


def _scan_run_records(runs_dir: Path, base: Optional[Path]) -> Dict[str, Any]:
    candidates: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    errors: List[str] = []
    files = 0
    seen_snapshot = 0
    seen_ansr = 0
    seen_arl = 0
    if not runs_dir.is_dir():
        return {"candidates": candidates, "excluded": excluded, "errors": errors,
                "files_scanned": 0, "kinds": {}}
    for p in sorted(runs_dir.rglob("*.json")):
        name = p.name.lower()
        is_snap_name = name.endswith("_snapshot.json") or "_result_snapshot" in name
        is_ansr_name = name == "ansr_a_engineering_acceptance.json"
        is_arl_name = name in ("solver_result.json", "postprocess_result.json")
        if not (is_snap_name or is_ansr_name or is_arl_name):
            continue
        try:
            if p.stat().st_size > 8_000_000:
                errors.append(f"{_rel(p, base)}: skipped (larger than 8MB)")
                continue
        except OSError:
            continue
        try:
            j = json.loads(p.read_text(encoding="utf-8-sig", errors="ignore"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{_rel(p, base)}: {exc}")
            continue
        if not isinstance(j, dict):
            continue
        if is_snap_name and _is_snapshot_v2(j):
            files += 1
            seen_snapshot += 1
            candidates.append(_snapshot_candidate(j, p))
            continue
        if is_ansr_name or j.get("schema_version") == "ansr_a_engineering_acceptance_v1":
            a3 = j.get("a3") if isinstance(j.get("a3"), dict) else None
            if a3:
                mesh_info = j.get("mesh") if isinstance(j.get("mesh"), dict) else {}
                files += 1
                for typ in ("coarse", "medium"):
                    ent = a3.get(typ)
                    if not isinstance(ent, dict) or "total_elapsed_s" not in ent:
                        continue
                    minfo = mesh_info.get(typ) if isinstance(mesh_info.get(typ), dict) else {}
                    seen_ansr += 1
                    candidates.append(_new_candidate(
                        "ansr_acceptance", p, f"ANSR-A3-{typ}", ent.get("total_elapsed_s"),
                        scope="run", iterations=ent.get("iterations_completed"),
                        case_id=f"ANSR-A3-{typ}", mesh_cells=ent.get("cells") or minfo.get("cells"),
                        mesh_sha256=minfo.get("sha256"),
                        status=str(j.get("status") or ""), converged=False,
                        quality_flags=["accepted_engineering_bounded_not_strictly_converged"],
                        notes=["total_elapsed_s = sum of recorded solver run stages for this mesh; "
                               "postprocess excluded"],
                        priority=30))
                continue
        if is_arl_name and str(j.get("schema_version") or "").startswith("arl4929"):
            plan = j.get("plan") if isinstance(j.get("plan"), dict) else {}
            solver = plan.get("solver") if isinstance(plan.get("solver"), dict) else {}
            budget = plan.get("budget") if isinstance(plan.get("budget"), dict) else {}
            mesh = plan.get("mesh") if isinstance(plan.get("mesh"), dict) else {}
            scope = "solve" if name == "solver_result.json" else "postprocess"
            steady = solver.get("steady")
            time_model = "steady" if steady is True else ("transient" if steady is False else None)
            iters = None
            if scope == "solve":
                iters = _positive_int(j.get("iterations_added")) or _positive_int(j.get("iterations_requested"))
            files += 1
            seen_arl += 1
            candidates.append(_new_candidate(
                "arl_stage_result", p, str(plan.get("run_id") or p.parent.name),
                j.get("elapsed_s"), scope=scope, iterations=iters,
                iterations_requested=budget.get("iterations_requested"),
                case_id=str(plan.get("run_id") or p.parent.name),
                time_model=time_model, solver_model=solver.get("type"),
                turbulence_model=solver.get("turbulence_model"),
                processors=budget.get("processor_count"),
                mesh_cells=mesh.get("cell_count"), mesh_sha256=mesh.get("sha256"),
                started_at=_iso_from_ts(j.get("started_at")),
                status=j.get("ok"), converged=j.get("converged"),
                notes=[f"stage-scoped ARL record ({scope}); elapsed_s from {name}"],
                priority=40))
            continue
    return {"candidates": candidates, "excluded": excluded, "errors": errors,
            "files_scanned": files, "kinds": {"snapshot": seen_snapshot,
                                               "ansr_acceptance": seen_ansr,
                                               "arl_stage": seen_arl}}


def _inspect_ledger(path: Path, kind: str, base: Optional[Path]) -> Dict[str, Any]:
    info: Dict[str, Any] = {"source": kind, "path": _rel(path, base), "inspected": False,
                            "records": 0, "malformed": 0,
                            "records_with_elapsed_field": 0, "used_for_timing": False,
                            "reason": "inspected only: ledger schema has no trusted timing/"
                                      "provenance binding; never used as elapsed samples"}
    if not path.is_file():
        info["reason"] = "file not present; not used"
        return info
    info["inspected"] = True
    try:
        if path.suffix.lower() == ".json":
            doc = json.loads(path.read_text(encoding="utf-8-sig", errors="ignore"))
            rows = doc if isinstance(doc, list) else []
            info["records"] = len(rows)
            for row in rows:
                if isinstance(row, dict) and any(k in row for k in _ELAPSED_LEDGER_KEYS):
                    info["records_with_elapsed_field"] += 1
        else:
            rows = 0
            with_elapsed = 0
            for line in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    info["malformed"] += 1
                    continue
                rows += 1
                if isinstance(row, dict) and any(k in row for k in _ELAPSED_LEDGER_KEYS):
                    with_elapsed += 1
            info["records"] = rows
            info["records_with_elapsed_field"] = with_elapsed
    except (OSError, json.JSONDecodeError) as exc:
        info["error"] = str(exc)
    return info


# ---------------------------------------------------------------------------
# collection
# ---------------------------------------------------------------------------
def collect_samples(roots: Optional[Sequence[Any]] = None, *,
                    repo_root: Optional[Any] = None,
                    include_diagnostic: bool = False) -> Dict[str, Any]:
    """Collect and dedupe historical samples (read-only).

    ``roots`` defaults to ``<repo_root>/data``.  Each root may be a data dir
    (containing ``job_progress``/``runs``), or a ``job_progress`` / ``runs``
    dir itself.  ``repo_root`` defaults to this package's parent directory and
    is used to locate the two ledger files for the (non-timing) provenance
    inspection and to shorten reported paths.
    """
    repo = Path(repo_root).resolve() if repo_root is not None else Path(__file__).resolve().parent.parent
    root_list = [Path(r).expanduser().resolve() for r in roots] if roots else [repo / "data"]
    jp_dirs: List[Path] = []
    runs_dirs: List[Path] = []
    for r in root_list:
        if r.name == "job_progress":
            jp_dirs.append(r)
        elif r.name == "runs":
            runs_dirs.append(r)
        else:
            jp_dirs.append(r / "job_progress")
            runs_dirs.append(r / "runs")

    raw: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    adapter_meta: List[Dict[str, Any]] = []
    for jd in jp_dirs:
        res = _scan_job_progress(jd, repo)
        raw.extend(res["candidates"])
        excluded.extend(res["excluded"])
        adapter_meta.append({
            "source": "job_progress", "path": _rel(jd, repo),
            "files_scanned": res["files_scanned"], "records_seen": res.get("jobs_seen", 0),
            "unfinished_jobs": res.get("unfinished", 0), "parse_errors": res["errors"],
        })
    for rd in runs_dirs:
        res = _scan_run_records(rd, repo)
        raw.extend(res["candidates"])
        excluded.extend(res["excluded"])
        adapter_meta.append({
            "source": "run_records", "path": _rel(rd, repo),
            "files_scanned": res["files_scanned"], "records_seen": len(res["candidates"]),
            "kinds": res.get("kinds", {}), "parse_errors": res["errors"],
        })

    # 1) validate durations / iteration fields
    valid: List[Dict[str, Any]] = []
    for c in raw:
        path = c["path"]
        e = _finite_number(c.get("elapsed_s"))
        reason = None
        if not isinstance(c.get("elapsed_s"), (int, float)) or isinstance(c.get("elapsed_s"), bool):
            reason = "invalid_elapsed_not_numeric"
        elif e is None:
            reason = "invalid_elapsed_non_finite"
        elif e <= 0:
            reason = "invalid_elapsed_non_positive"
        elif e > MAX_PLAUSIBLE_ELAPSED_S:
            reason = "invalid_elapsed_out_of_range"
        if reason:
            excluded.append({"source": c["kind"], "path": _rel(path, repo),
                             "record_id": c["record_id"], "reason": reason,
                             "elapsed_s": repr(c.get("elapsed_s"))})
            continue
        c["elapsed_s"] = e
        it = c.get("iterations")
        if it is not None:
            norm_it = _positive_int(it)
            if norm_it is None:
                c["notes"].append("invalid_iterations_ignored")
                c["iterations"] = None
            else:
                c["iterations"] = norm_it
        c["iterations_requested"] = _positive_int(c.get("iterations_requested")) or c.get("iterations_requested")
        c["dimension"] = c.get("dimension") if c.get("dimension") in _DIMENSIONS else None
        c["time_model"] = c.get("time_model") if c.get("time_model") in _TIME_MODELS else None
        valid.append(c)

    # 2) dedupe the same run seen via job_progress + snapshot/B1/etc.
    valid.sort(key=lambda x: (x.get("_priority", 50), str(x["kind"]), str(x["path"]), x["record_id"]))
    kept: List[Dict[str, Any]] = []
    duplicates: List[Dict[str, Any]] = []
    for c in valid:
        dup_of = None
        for k in kept:
            if _is_duplicate(k, c):
                dup_of = k
                break
        if dup_of is not None:
            for key, value in c.items():
                if key in ("kind", "path", "record_id", "also_seen_in", "_priority",
                           "elapsed_s", "notes", "quality_flags", "synthetic",
                           "diagnostic_only"):
                    continue
                if dup_of.get(key) in (None, "", [], {}) and value not in (None, "", [], {}):
                    dup_of[key] = value
            for note in c.get("notes") or []:
                if note not in dup_of["notes"]:
                    dup_of["notes"].append(note)
            for flag in c.get("quality_flags") or []:
                if flag not in dup_of["quality_flags"]:
                    dup_of["quality_flags"].append(flag)
            dup_of["also_seen_in"].append({"kind": c["kind"], "path": _rel(c["path"], repo),
                                           "record_id": c["record_id"]})
            duplicates.append({"kept": f"{dup_of['kind']}:{dup_of['record_id']}",
                               "duplicate": f"{c['kind']}:{c['record_id']}",
                               "reason": "same scope/iterations/case with elapsed within 0.5% or 1s"})
            continue
        kept.append(c)

    # 3) classify diagnostic / synthetic; build final samples
    samples: List[Dict[str, Any]] = []
    for c in kept:
        path = Path(c["path"])
        flags = list(c.get("quality_flags") or [])
        diag = "diagnostic_only" in flags
        synth = _looks_synthetic(c, repo)
        c["diagnostic_only"] = bool(diag)
        c["synthetic"] = bool(synth)
        if synth:
            excluded.append({"source": c["kind"], "path": _rel(path, repo),
                             "record_id": c["record_id"], "reason": "synthetic_or_test_marker",
                             "detail": "identifier/path contains a test/fake/mock/fixture token"})
            continue
        if diag and not include_diagnostic:
            excluded.append({"source": c["kind"], "path": _rel(path, repo),
                             "record_id": c["record_id"], "reason": "diagnostic_only"})
            continue
        samples.append({
            "sample_id": f"{c['kind']}:{c['record_id']}",
            "source": {"kind": c["kind"], "path": _rel(path, repo), "record_id": c["record_id"]},
            "elapsed_s": c["elapsed_s"], "scope": c["scope"],
            "iterations": c.get("iterations"),
            "iterations_requested": c.get("iterations_requested"),
            "case_id": c.get("case_id"), "dimension": c.get("dimension"),
            "time_model": c.get("time_model"), "solver_model": c.get("solver_model"),
            "turbulence_model": c.get("turbulence_model"),
            "processors": c.get("processors"), "mesh_cells": c.get("mesh_cells"),
            "case_sha256": c.get("case_sha256"), "mesh_sha256": c.get("mesh_sha256"),
            "started_at": c.get("started_at"), "finished_at": c.get("finished_at"),
            "status": c.get("status"), "converged": c.get("converged"),
            "quality_flags": flags, "diagnostic_only": bool(diag),
            "verification_level": c.get("verification_level"),
            "notes": c.get("notes") or [],
            "also_seen_in": c.get("also_seen_in") or [],
        })

    # source summaries: count used rows by primary sample source.
    used_by_kind: Dict[str, int] = {}
    for s in samples:
        k = s["source"]["kind"]
        used_by_kind[k] = used_by_kind.get(k, 0) + 1
    valid_by_kind: Dict[str, int] = {}
    for c in valid:
        k = c["kind"]
        valid_by_kind[k] = valid_by_kind.get(k, 0) + 1
    for meta in adapter_meta:
        if meta["source"] == "run_records":
            meta["records_used"] = sum(v for k, v in used_by_kind.items()
                                       if k in ("run_snapshot", "ansr_acceptance", "arl_stage_result"))
            meta["timing_records_valid"] = sum(v for k, v in valid_by_kind.items()
                                               if k in ("run_snapshot", "ansr_acceptance", "arl_stage_result"))
        else:
            meta["records_used"] = used_by_kind.get(meta["source"], 0)
            meta["timing_records_valid"] = valid_by_kind.get(meta["source"], 0)
        meta["samples_by_source"] = {k: v for k, v in sorted(used_by_kind.items())}

    ledgers = [
        _inspect_ledger(repo / "projects" / "results_db.json", "results_db", repo),
        _inspect_ledger(repo / "output" / "history.jsonl", "history_jsonl", repo),
    ]
    return {"samples": samples, "excluded": excluded, "duplicates": duplicates,
            "adapters": adapter_meta, "ledgers": ledgers,
            "roots": [_rel(r, repo) for r in root_list], "repo_root": str(repo)}


# ---------------------------------------------------------------------------
# query + statistics
# ---------------------------------------------------------------------------
_QUERY_KEYS = ("scope", "dimension", "time_model", "solver_model", "turbulence_model",
               "iterations", "iterations_tolerance", "case_sha256", "mesh_sha256")


def normalize_query(query: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validate/normalize a query; raises ValueError for invalid input."""
    q = dict(query or {})
    unknown = sorted(k for k in q if k not in _QUERY_KEYS)
    if unknown:
        raise ValueError(f"unknown query key(s): {unknown}")
    out: Dict[str, Any] = {k: None for k in _QUERY_KEYS}
    out["iterations_tolerance"] = DEFAULT_ITERATION_TOLERANCE
    # Default to complete-run rows: stage rows (solve/postprocess) must be
    # requested explicitly and are never mixed into a full-run estimate.
    out["scope"] = "run"
    scope = q.get("scope")
    if scope is not None:
        scope_n = str(scope).strip().lower()
        if scope_n not in VALID_SCOPES:
            raise ValueError(f"scope must be one of {list(VALID_SCOPES)}")
        out["scope"] = scope_n
    dim = q.get("dimension")
    if dim is not None:
        dim_n = str(dim).strip().lower()
        if dim_n not in _DIMENSIONS:
            raise ValueError(f"dimension must be one of {list(_DIMENSIONS)}")
        out["dimension"] = dim_n
    tm = q.get("time_model")
    if tm is not None:
        tm_n = str(tm).strip().lower()
        if tm_n not in _TIME_MODELS:
            raise ValueError(f"time_model must be one of {list(_TIME_MODELS)}")
        out["time_model"] = tm_n
    for key in ("solver_model", "turbulence_model"):
        if q.get(key) is not None:
            out[key] = _norm_text(q[key])
    it = q.get("iterations")
    if it is not None:
        norm_it = _positive_int(it)
        if norm_it is None:
            raise ValueError("iterations must be a positive integer")
        out["iterations"] = norm_it
    tol = q.get("iterations_tolerance")
    if tol is not None:
        tf = _finite_number(tol)
        if tf is None or tf < 0 or tf > 10:
            raise ValueError("iterations_tolerance must be a finite number between 0 and 10")
        out["iterations_tolerance"] = tf
    for key in ("case_sha256", "mesh_sha256"):
        if q.get(key) is not None:
            sha = _norm_sha(q[key])
            if sha is None:
                raise ValueError(f"{key} must be a 64-character hex SHA-256")
            out[key] = sha
    return out


def _quantile(sorted_vals: Sequence[float], p: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    h = (n - 1) * p
    lo = int(math.floor(h))
    hi = int(math.ceil(h))
    if lo == hi:
        return float(sorted_vals[lo])
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (h - lo))


def _summarize(values: Sequence[float]) -> Dict[str, Any]:
    vals = sorted(float(v) for v in values)
    n = len(vals)
    p25 = _quantile(vals, 0.25)
    p75 = _quantile(vals, 0.75)
    def r(x: float) -> float:
        return round(float(x), 4)
    return {"n": n, "median": r(statistics.median(vals)),
            "p25": r(p25), "p75": r(p75), "iqr": r(p75 - p25),
            "min": r(vals[0]), "max": r(vals[-1]),
            "mean": r(statistics.fmean(vals))}


def _sample_for_output(s: Mapping[str, Any]) -> Dict[str, Any]:
    return {"sample_id": s["sample_id"], "source_kind": s["source"]["kind"],
            "source_path": s["source"]["path"], "record_id": s["source"]["record_id"],
            "elapsed_s": s["elapsed_s"], "scope": s.get("scope"),
            "iterations": s.get("iterations"), "dimension": s.get("dimension"),
            "time_model": s.get("time_model"), "solver_model": s.get("solver_model"),
            "diagnostic_only": s.get("diagnostic_only"),
            "quality_flags": s.get("quality_flags") or []}


def _match(s: Mapping[str, Any], q: Mapping[str, Any],
           excluded_counts: Dict[str, int]) -> bool:
    fails: List[str] = []
    if q.get("scope") and s.get("scope") != q["scope"]:
        fails.append("scope_mismatch")
    for key in ("dimension", "time_model", "solver_model", "turbulence_model"):
        want = q.get(key)
        if want:
            got = s.get(key)
            if got is None:
                fails.append(f"{key}_unknown")
            elif str(got).lower() != str(want).lower():
                fails.append(f"{key}_mismatch")
    if q.get("case_sha256"):
        if not s.get("case_sha256"):
            fails.append("case_sha256_unknown")
        elif s["case_sha256"] != q["case_sha256"]:
            fails.append("case_sha256_mismatch")
    if q.get("mesh_sha256"):
        if not s.get("mesh_sha256"):
            fails.append("mesh_sha256_unknown")
        elif s["mesh_sha256"] != q["mesh_sha256"]:
            fails.append("mesh_sha256_mismatch")
    if q.get("iterations") is not None:
        got = s.get("iterations")
        if got is None:
            fails.append("iterations_unknown")
        else:
            tol = max(1.0, float(q["iterations"]) * float(q.get("iterations_tolerance") or 0.0))
            if abs(float(got) - float(q["iterations"])) > tol:
                fails.append("iterations_outside_tolerance")
    if fails:
        for f in fails:
            excluded_counts[f] = excluded_counts.get(f, 0) + 1
        return False
    return True


def estimate_runtime(query: Optional[Mapping[str, Any]] = None, *,
                     roots: Optional[Sequence[Any]] = None,
                     repo_root: Optional[Any] = None,
                     min_samples: int = DEFAULT_MIN_SAMPLES,
                     include_diagnostic: bool = False) -> Dict[str, Any]:
    """Return a descriptive estimate from recorded run timings, or insufficient_data.

    Read-only; never starts a solver and never writes files.
    """
    generated_at = now_iso()
    errors: List[str] = []
    try:
        if isinstance(min_samples, bool) or not isinstance(min_samples, int) \
                or min_samples < MIN_ALLOWED_SAMPLES:
            raise ValueError(f"min_samples must be an integer >= {MIN_ALLOWED_SAMPLES}")
        q = normalize_query(query)
    except ValueError as exc:
        return {"ok": False, "status": "invalid_query", "schema_version": SCHEMA_VERSION,
                "errors": [str(exc)], "query": dict(query or {}), "estimate": None,
                "generated_at": generated_at}

    collected = collect_samples(roots, repo_root=repo_root,
                                include_diagnostic=bool(include_diagnostic))
    samples = collected["samples"]
    excluded_counts: Dict[str, int] = {}
    matched = [s for s in samples if _match(s, q, excluded_counts)]
    matched.sort(key=lambda s: (str(s.get("finished_at") or ""), s["sample_id"]))

    base_result: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "generated_at": generated_at,
        "as_of": generated_at, "query": {k: v for k, v in q.items() if v is not None},
        "min_samples": min_samples, "include_diagnostic": bool(include_diagnostic),
        "samples_total": len(samples), "samples_matched": len(matched),
        "estimate": None, "label": LABEL, "calibrated": False,
        "is_eta_commitment": False, "extrapolated": False,
        "roots": collected["roots"],
        "data_sources": {"adapters": collected["adapters"],
                         "inspected_not_used_for_timing": collected["ledgers"]},
        "excluded": {"records": collected["excluded"],
                     "duplicates_merged": collected["duplicates"],
                     "filter_exclusions": excluded_counts},
        "limitations": list(LIMITATIONS),
    }
    if matched:
        base_result["matched_samples"] = [_sample_for_output(s) for s in matched[:50]]
    latest = [s.get("finished_at") for s in matched if s.get("finished_at")]
    base_result["data_cutoff"] = {"computed_at": generated_at,
                                  "latest_matched_record_finished_at": max(latest) if latest else None}

    if len(matched) < min_samples:
        if not samples:
            code = "no_timing_samples_found"
            msg = ("no usable recorded timing samples were found; nothing is estimated and no ETA "
                   "is produced")
        else:
            code = "sample_count_below_minimum"
            msg = (f"only {len(matched)} comparable recorded sample(s) matched, below min_samples="
                   f"{min_samples}; no ETA is produced")
        base_result.update({
            "ok": False, "status": "insufficient_data",
            "insufficient_reason": {"code": code, "message": msg,
                                    "matched_samples": len(matched), "min_samples": min_samples},
        })
        return base_result

    values = [float(s["elapsed_s"]) for s in matched]
    stats = _summarize(values)
    iters = sorted(int(s["iterations"]) for s in matched if s.get("iterations") is not None)
    warnings: List[str] = []
    if len(matched) < 5:
        warnings.append("small_sample_n_lt_5: descriptive only; do not treat as a calibrated prediction")
    if any(s.get("diagnostic_only") for s in matched):
        warnings.append("includes_diagnostic_only_runs: these are smoke/diagnostic timings, not production timings")
    if any(s.get("converged") is False for s in matched):
        warnings.append("includes_unconverged_runs: elapsed is real wall time, convergence is not implied")
    if q.get("iterations") is None and iters:
        warnings.append("iterations_not_filtered: matched rows may span different iteration counts; "
                        "the elapsed spread reflects that")
    if iters and len(set(iters)) > 1:
        warnings.append("matched_iterations_vary: see matched samples; no iteration scaling was applied")
    estimate = {
        "elapsed_s": stats,
        "label": LABEL,
        "units": "seconds (recorded wall-clock elapsed)",
        "iterations_matched": {"min": iters[0], "max": iters[-1],
                               "distinct": sorted(set(iters))} if iters else None,
        "warnings": warnings,
        "note": ("descriptive statistics of comparable historical records only; "
                 "not an ETA promise and not extrapolated to other settings"),
    }
    base_result.update({"ok": True, "status": "ok", "estimate": estimate})
    return base_result
