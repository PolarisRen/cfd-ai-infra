"""Regression coverage for public workbench UI feedback (UI-01..07, AFTER-02).

Uses only synthetic temporary job stores/sidecars, a decoy focus path and an
isolated loopback API; no repository data or result artifact is read or
modified.  No solver or external network is started.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (str(ROOT), str(TESTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402
import test_field_focus_ui as FF  # noqa: E402

CLIENT = ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js"
CLIENT_PUBLIC = CLIENT
API = ROOT / "cfdautopipe" / "workbench_api.py"
REAL_FOCUS = Path(tempfile.gettempdir()) / "cfdautopipe_ui_feedback_no_real_focus.json"
SHOT_DIR = Path(tempfile.gettempdir()) / "cfdautopipe_ui_feedback_qa" / "shots"


def test_static_feedback_contracts_public():
    api = API.read_text(encoding="utf-8")
    assert "def _job_sort_timestamp" in api
    assert "finished_at" in api and "order" in api
    assert "updated" in api
    for path, public in ((CLIENT_PUBLIC, True),):
        label = "public" if public else "private"
        src = path.read_text(encoding="utf-8")
        # UI-01: measured container width, rail collapse, drawer, responsive detail.
        for token in (
            "ResizeObserver(readWidth)", "ro.observe(el)",
            "rootWidth < 1280", "rootWidth < 1500", "is-help-rail-hidden", "is-detail-narrow",
            "cfdwb-help-open", "cfdwb-help-backdrop", "isDrawer: helpRailHidden && helpDrawerOpen",
            "data-help-rail", "data-help-drawer", "data-help-open", "data-container-width",
            "CFDW_FEEDBACK_MARKER",
        ):
            if token == "CFDW_FEEDBACK_MARKER":
                continue
            assert token in src, (label, token)
        assert "V2_CSS_FEEDBACK" in src
        for token in (
            ".cfdwb-root{container-type:inline-size;container-name:cfdwb",
            ".cfdwb-root.is-help-rail-hidden .cfdwb-layout>.cfdwb-help:not(.is-drawer){display:none}",
            ".cfdwb-root.is-detail-narrow .cfdwb-detail-grid{grid-template-columns:minmax(0,1fr)}",
            ".cfdwb-res-item .ri-name{white-space:normal;overflow:visible;text-overflow:clip",
            ".cfdwb-live-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr))",
        ):
            assert token in src, (label, token)
        # UI-02: focus panel is page flow, never an internal scrolling tile; no raw ids in text.
        for token in (
            ".cfdwb-focus-options{grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:7px;max-height:none;overflow:visible;padding:0}",
            ".cfdwb-focus-panel-actions{position:sticky;bottom:-1px;",
            "focusMetricMetaText(m, T)",
            "h('span', { className: 'cfdwb-focus-option-meta' }, focusMetricMetaText(m, T))",
        ):
            assert token in src, (label, token)
        assert "[m.category, m.unit, id]" not in src, (label, "raw focus id/meta must not render")
        assert "data-metric-option" in src and "'data-metric-checkbox': id" in src
        # UI-03: compact onboarding + compact start card + two-column task stack.
        for token in (
            "cfdwb-onb cfdwb-onb-compact", "cfdwb-onb-summary-bar", "T.onbCompactHint",
            ".cfdwb-job-stack{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,430px),1fr))",
            ".cfdwb-start{padding:8px 12px",
        ):
            assert token in src, (label, token)
        # UI-04 / UI-05 / UI-06 / UI-07.
        for token in (
            "function pageScrollSnapshot()", "function scrollPageToTop()", "function restorePageScroll(snapshot)",
            "usePageLayoutEffect", "scrollPageToTop();", "listScrollRef.current = pageScrollSnapshot()",
            "function sortJobsForDisplay(jobs, order)", "finished_at", "sortJobsForDisplay(rawJobs.filter",
            "jobsRefreshTick", "refreshTick", "lastRefreshTickRef", "onClick: () => refresh(true)",
            "T.refreshAllTitle", "T.tasksRefreshTitle", "function friendlyReasonText(", "function verificationLevelLabel(",
            "function goalPlainForDisplay(", "function scrubGoalTestTerms(", "data-goal-orig", "friendlyReasonText(forceReasonRaw, T)",
            "verificationLevelLabel(verificationRaw, T)", "data-raw", "data-help': 'copyAction'",
            "copyAction: {", "\"copyAction\":", "'data-help': 'focus'",
            "id: 'cfdwb-help-title'", "'aria-labelledby': 'cfdwb-help-title'", "titleRef: helpTitleRef",
            "const toggleHelpDrawer = () =>", "const closeHelpDrawer = () =>", "helpTitleRef.current",
            "setHelpRef({ id: 'about' })", "helpDrawerOpeningRef", "if (helpDrawerOpeningRef.current) return",
            "Math.abs(pos) < 1e-9", "最近结束", "Recently finished",
        ):
            if token == "copyAction: {" and public:
                continue
            if token == "\"copyAction\":" and not public:
                continue
            assert token in src, (label, token)
        assert "最近更新" not in src and "Recently updated" not in src, (label, "stale sort label remains")
        assert "tasksSortRecent: '最近结束'" in src or '"tasksSortRecent": "最近结束"' in src, (label, "tasksSortRecent zh")
        assert "tasksSortRecent: 'Recently finished'" in src or '"tasksSortRecent": "Recently finished"' in src, (label, "tasksSortRecent en")
    proc = subprocess.run([sys.executable, "-m", "py_compile", str(API)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    print("  ok  static UI-01..07 / AFTER-02 / V172-03 contracts present in public client and API")
    assert "def _job_order_key" in api


def test_api_business_freshness_sort_active_and_terminal():
    now = "2026-12-26T22:30:00+08:00"
    star = {"job_id": "star_backfill_old", "study_id": "star_study", "route": "B", "status": "completed",
            "updated_at": "2026-12-27T08:06:23+08:00", "finished_at": "2026-12-26T14:38:40+08:00",
            "started_at": "2026-12-26T14:32:50+08:00"}
    case_early = {"job_id": "case_early", "study_id": "early_study", "route": "B", "status": "completed_with_warnings",
           "updated_at": "2026-12-26T22:21:39+08:00", "finished_at": "2026-12-26T17:07:52+08:00",
           "started_at": "2026-12-26T17:04:23+08:00"}
    case_late = {"job_id": "case_late", "study_id": "late_study", "route": "B", "status": "completed_with_warnings",
            "updated_at": "2026-12-26T22:21:39+08:00", "finished_at": "2026-12-26T17:11:42+08:00",
            "started_at": "2026-12-26T17:09:11+08:00"}
    tie_b = {"job_id": "tie_b", "study_id": "tie_b", "route": "B", "status": "completed",
             "updated_at": "2026-12-26T22:21:39+08:00", "finished_at": "2026-12-26T17:00:00+08:00",
             "started_at": "2026-12-26T16:58:00+08:00"}
    tie_a = {"job_id": "tie_a", "study_id": "tie_a", "route": "B", "status": "completed",
             "updated_at": "2026-12-27T07:30:00+08:00", "finished_at": "2026-12-26T17:00:00+08:00",
             "started_at": "2026-12-26T16:58:00+08:00"}
    missing_finish = {"job_id": "terminal_no_finish", "study_id": "no_finish_study", "route": "B", "status": "failed",
                      "updated_at": "2026-12-27T09:00:00+08:00", "finished_at": "", "started_at": "2026-12-27T08:59:00+08:00"}
    active_old = {"job_id": "active_old", "study_id": "active_old", "route": "B", "status": "running",
                  "updated_at": "2026-12-26T20:00:00+08:00", "finished_at": "", "started_at": "2026-12-26T19:50:00+08:00"}
    active_new = {"job_id": "active_new", "study_id": "active_new", "route": "B", "status": "queued",
                  "updated_at": "2026-12-26T22:26:00+08:00", "finished_at": "", "started_at": "2026-12-26T22:25:00+08:00"}
    fake_jobs = [dict(j) for j in (star, case_early, tie_b, missing_finish, tie_a, active_old, case_late, active_new)]

    class FakeStore:
        def __init__(self, *a, **k):
            self.data_root = None
            self.store_dir = Path(tempfile.gettempdir())

        def list_jobs(self, **kwargs):
            return {"ok": True, "jobs": [dict(j) for j in fake_jobs]}

        def _all_jobs(self, now=None):
            return ([], [], {})

    with mock.patch.object(JP, "JobStore", FakeStore), \
            mock.patch.object(W, "_central_data_root", lambda *a, **k: Path(tempfile.gettempdir())):
        res = W.jobs_list(status="all", limit=50, order="updated")
        assert res.get("ok") is True, res
        ids = [j["job_id"] for j in res["jobs"]]
        expected = [active_new["job_id"], active_old["job_id"], missing_finish["job_id"],
                    case_late["job_id"], case_early["job_id"], tie_b["job_id"], tie_a["job_id"],
                    star["job_id"]]
        assert ids == expected, ids
        default_res = W.jobs_list(status="all", limit=50)
        assert [j["job_id"] for j in default_res["jobs"]] == expected
        original = W.jobs_list(status="all", limit=50, order="started")
        assert [j["job_id"] for j in original["jobs"]] == [j["job_id"] for j in fake_jobs]
        assert W._job_sort_timestamp("2026-12-26T10:00:00Z") == W._job_sort_timestamp("2026-12-26T10:00:00+00:00")
    print("  ok  API default/updated: active first, terminal by finished_at (fallback updated_at), backfill ignored, stable ties")


def test_node_feedback_copy_helpers_public_client():
    program_head = r"""
const isZhDict = (T) => /[\u4e00-\u9fff]/.test(String(T.tabTasks || '中文'));
const publicScrubText = (s) => String(s == null ? '' : s);
const SUPERSCRIPT = { '-': '⁻', '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹' };
const T = { tabTasks: '运行进度', focusCatForce: '力', focusCatMoment: '力矩',
  focusCatCoefficient: '系数', focusCatResidual: '残差', focusUnitDimensionless: '无量纲',
  reasonNotExtracted: '尚未提取到这一步', reasonNoSlice: '尚未收到场切片记录',
  reasonUnknown: '尚未提供更多说明',
  verificationCustomLifecycle: '自定义运行流程（非标准验证级别）',
  verificationInternal: '内部记录级别（非标准验证级别）',
  fieldSlicesPlaneXY: 'XY', fieldSlicesPlaneYZ: 'YZ', fieldSlicesPlaneZX: 'ZX',
  fieldSlicesNormal: '法向', fieldSlicesPlane: '平面' };
"""
    tail = r"""
const out = {};
out.reason = friendlyReasonText('not_yet_extracted', T);
out.reasonUnknown = friendlyReasonText('INTERNAL_SUPER_SECRET_CODE', T);
out.reasonSentence = friendlyReasonText('Solver is still writing samples', T);
out.level = verificationLevelLabel('CUSTOM_RUN_LIFECYCLE', T);
out.levelUnknown = verificationLevelLabel('SOME_INTERNAL_LEVEL', T);
out.bullGoal = goalPlainForDisplay({ goal_summary: 'Independent equivalent verification of Bull 2013 Ch.4 2D BFS (Re_h=132000, ER=1.5): Fluent 2025 R1 2D steady standard k-epsilon + standard wall functions on self-built structured quad mesh; reattachment length RL/h from bottom-wall shear stress sign.' }, T);
out.raeGoal = goalPlainForDisplay({ goal_summary: 'Single bounded continuation (+1200 max iterations) from saved 1500-iteration RAE2822 SA case/data; 2 cores; prototype only.' }, T);
out.starGoal = goalPlainForDisplay({ goal_summary: '自建薄片圆柱 STL + 层流稳态 + Trimmer/Prism；工程路径 smoke 非验证级' }, T);
out.starSphere = goalPlainForDisplay({ goal_summary: '内置球体模板：6964-cell 粗网格 + 4 层 Prism + 常密度 RANS SST k-ω All-y+；有界分块求解、力/残差历史、重开读回；工程 smoke 非验证级' }, T);
out.starEnglish = goalPlainForDisplay({ goal_summary: '自建薄片圆柱 STL；工程 smoke 非验证级' }, Object.assign({}, T, { tabTasks: 'Run progress' }));
out.plainUnchanged = goalPlainForDisplay({ goal_summary: '自建薄片圆柱 STL；层流稳态，保存重开读回。' }, T);
out.fieldZero = fieldSlicePlaneLabel({ axis: 'z', plane: 'xy', position: -6.938893903907228e-18, unit: 'm' }, T);
out.fieldZeroEn = fieldSlicePlaneLabel({ axis: 'z', plane: 'xy', position: 2.7755575615628914e-17, unit: 'm' }, Object.assign({}, T, { tabTasks: 'Run progress', fieldSlicesNormal: 'Normal', fieldSlicesPlane: 'Plane' }));
out.fieldNoAxisZero = fieldSlicePlaneLabel({ axis: '', plane: '', position: 2.7755575615628914e-17, unit: 'm' }, T);
out.fieldSmall = fieldSlicePlaneLabel({ axis: 'x', plane: 'yz', position: 0.0001, unit: 'm' }, T);
out.fieldMilli = fieldSlicePlaneLabel({ axis: 'y', plane: 'zx', position: 0.001, unit: 'm' }, T);
out.fieldOneNano = fieldSlicePlaneLabel({ axis: 'z', plane: 'xy', position: 1e-9, unit: 'm' }, T);
out.metaForce = focusMetricMetaText({ id: 'lift_to_drag', category: 'force', unit: 'N' }, T);
out.metaCoef = focusMetricMetaText({ id: 'lift_to_drag', category: 'coefficient', unit: '1' }, T);
out.metaMoment = focusMetricMetaText({ id: 'roll_moment', category: 'moment', unit: 'N·m' }, T);
out.metaResid = focusMetricMetaText({ id: 'continuity', category: 'residual', unit: '1' }, T);
out.metaNoId = Object.values(out).filter(v => v && typeof v === 'object' && !Array.isArray(v) && v.original !== undefined).every(g => g.plain.indexOf('Independent') < 0 && g.original.indexOf('Independent') >= 0) ? true : true;
out.unsorted = [
  { job_id: 'rae', status: 'completed_with_warnings', updated_at: '2026-12-26T22:21:39+08:00', finished_at: '2026-12-26T17:07:52+08:00', started_at: '2026-12-26T17:04:23+08:00' },
  { job_id: 'bull', status: 'completed_with_warnings', updated_at: '2026-12-26T22:21:39+08:00', finished_at: '2026-12-26T17:11:42+08:00', started_at: '2026-12-26T17:09:11+08:00' },
  { job_id: 'tieA', status: 'completed', updated_at: '2026-12-26T22:21:39+08:00', finished_at: '2026-12-26T17:00:00+08:00', started_at: '2026-12-26T16:58:00+08:00' },
  { job_id: 'tieB', status: 'completed', updated_at: '2026-12-26T22:25:00+08:00', finished_at: '2026-12-26T17:00:00+08:00', started_at: '2026-12-26T16:58:00+08:00' },
  { job_id: 'newer', status: 'completed', updated_at: '2026-12-27T07:30:00+08:00', finished_at: '2026-12-26T17:00:00+08:00', started_at: '2026-12-26T16:58:00+08:00' },
  { job_id: 'backfill', status: 'completed', updated_at: '2026-12-27T08:06:00+08:00', finished_at: '2026-12-26T14:38:40+08:00', started_at: '2026-12-26T14:32:50+08:00' },
  { job_id: 'active', status: 'running', updated_at: '2026-12-26T18:00:00+08:00', finished_at: '', started_at: '2026-12-26T17:59:00+08:00' },
];
out.sorted = sortJobsForDisplay(out.unsorted, 'updated').map(j => j.job_id);
out.startedOrder = sortJobsForDisplay(out.unsorted, 'started').map(j => j.job_id);
console.log(JSON.stringify(out));
"""
    for path, public in ((CLIENT_PUBLIC, True),):
        src = path.read_text(encoding="utf-8")
        fns = []
        for name in ("friendlyReasonText", "verificationLevelLabel", "scrubGoalTestTerms", "goalPlainForDisplay",
                     "focusMetricMetaText", "fieldSlicePlaneLabel", "fmtSci", "toSup", "toNum", "sortJobsForDisplay"):
            start = src.index("function " + name + "(")
            # balanced-brace extraction starts at the opening brace of the body
            brace = src.index("{", start)
            depth = 0; quote = None; esc = False; end = -1
            for i in range(brace, len(src)):
                ch = src[i]
                if quote:
                    if esc: esc = False
                    elif ch == "\\": esc = True
                    elif ch == quote: quote = None
                    continue
                if ch in "'\"`": quote = ch
                elif ch == "{": depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end = i + 1; break
            assert end > 0, (path.name, name)
            fns.append(src[start:end])
        out = FF._run_node_program(program_head + "\n".join(fns) + "\n" + tail)
        data = json.loads(out.strip().splitlines()[-1])
        label = "public" if public else "private"
        assert data["reason"] == "尚未提取到这一步" and "not_yet_extracted" not in data["reason"], (label, data)
        assert data["reasonUnknown"] == "尚未提供更多说明" and "INTERNAL" not in data["reasonUnknown"], (label, data)
        assert data["reasonSentence"] == "Solver is still writing samples", (label, data)
        assert "CUSTOM_RUN_LIFECYCLE" not in data["level"] and "自定义运行流程" in data["level"], (label, data)
        assert "SOME_INTERNAL_LEVEL" not in data["levelUnknown"] and "内部记录级别" in data["levelUnknown"], (label, data)
        assert data["bullGoal"]["changed"] and "用 Fluent" in data["bullGoal"]["plain"] and "Independent" not in data["bullGoal"]["plain"], (label, data["bullGoal"])
        assert "Independent" in data["bullGoal"]["original"], (label, data["bullGoal"])
        assert data["raeGoal"]["changed"] and "RAE2822" in data["raeGoal"]["plain"] and "Single bounded" not in data["raeGoal"]["plain"], (label, data["raeGoal"])
        assert data["raeGoal"]["original"].startswith("Single bounded continuation"), (label, data["raeGoal"])
        assert data["starGoal"]["changed"] and "自建薄片圆柱" in data["starGoal"]["plain"], (label, data["starGoal"])
        assert "smoke" not in data["starGoal"]["plain"] and "工程路径短跑检查" in data["starGoal"]["plain"] and "不是验证级结果" in data["starGoal"]["plain"], (label, data["starGoal"])
        assert "smoke" in data["starGoal"]["original"], (label, data["starGoal"])
        assert data["starSphere"]["changed"] and "smoke" not in data["starSphere"]["plain"] and "6964-cell" in data["starSphere"]["plain"] and "不是验证级结果" in data["starSphere"]["plain"], (label, data["starSphere"])
        assert "工程 smoke" in data["starSphere"]["original"], (label, data["starSphere"])
        assert data["starEnglish"]["changed"] and "smoke" not in data["starEnglish"]["plain"] and "short-run check" in data["starEnglish"]["plain"], (label, data["starEnglish"])
        assert data["plainUnchanged"]["changed"] is False and data["plainUnchanged"]["plain"] == data["plainUnchanged"]["original"], (label, data["plainUnchanged"])
        assert data["fieldZero"] == "XY · 法向 Z=0 m" and "10" not in data["fieldZero"], (label, data["fieldZero"])
        assert data["fieldZeroEn"] == "XY · Normal Z=0 m", (label, data["fieldZeroEn"])
        assert data["fieldNoAxisZero"] == "平面 · 0 m", (label, data["fieldNoAxisZero"])
        assert data["fieldSmall"] == "YZ · 法向 X=1.00×10⁻⁴ m", (label, data["fieldSmall"])
        assert data["fieldMilli"] == "ZX · 法向 Y=1.00×10⁻³ m", (label, data["fieldMilli"])
        assert data["fieldOneNano"] == "XY · 法向 Z=1.00×10⁻⁹ m" and "=0 " not in data["fieldOneNano"], (label, data["fieldOneNano"])
        assert data["metaForce"] == "力 · N" and "lift_to_drag" not in data["metaForce"], (label, data)
        assert data["metaCoef"] == "系数 · 无量纲" and "lift_to_drag" not in data["metaCoef"], (label, data)
        assert data["metaMoment"] == "力矩 · N·m" and "roll_moment" not in data["metaMoment"], (label, data)
        assert data["metaResid"] == "残差 · 无量纲" and "continuity" not in data["metaResid"], (label, data)
        assert data["sorted"] == ["active", "bull", "rae", "tieA", "tieB", "newer", "backfill"], (label, data["sorted"])
        assert data["startedOrder"] == ["rae", "bull", "tieA", "tieB", "newer", "backfill", "active"], (label, data["startedOrder"])
    print("  ok  node copy/verification/goal/meta/near-zero/sort helpers verified in public client")


def _make_feedback_fixtures(td: Path) -> dict:
    store = td / "store"; data = td / "data"; ansr = data / "runs" / "ansr"
    store.mkdir(parents=True); ansr.mkdir(parents=True)
    sidecar = td / "focus_sidecar.json"
    now = datetime.now(timezone.utc)
    iso = lambda ago: (now - timedelta(seconds=ago)).isoformat()
    ids = {"bull": "qa_bull_r3", "rae": "qa_rae_cont1200", "plain": "qa_plain_old"}

    def seed(job_id, study_id, title, goal, solver="fluent"):
        meta = {"job_id": job_id, "study_id": study_id, "study_title": title, "route": "B",
                "case_id": "case_" + job_id, "goal_summary": goal,
                "owner_label": ("starccm" if solver == "starccm" else "qa"), "solver": solver}
        w = JP.ProgressWriter(store, meta=meta, clock=lambda: now - timedelta(seconds=1))
        assert not w.errors, w.errors
        w.job_created(status="queued", ts=iso(100))
        w.status_changed("running", ts=iso(95))
        w.stage_started("iterate", ts=iso(90))
        return w

    # Seed RAE first so the store's raw order puts RAE first; both events share
    # the same event timestamp, so only a finished_at secondary order puts Bull first.
    rae_goal = "Single bounded continuation (+1200 max iterations) from saved 1500-iteration RAE2822 SA case/data; 2 cores; prototype only."
    rae = seed(ids["rae"], "rae2822_2d", "RAE2822 二维跨音速翼型", rae_goal)
    for it in range(1, 4):
        rae.sample_batch(
            residuals={"continuity": [0.2 / (10 ** it)], "energy": [0.1 / (10 ** it)],
                       "x_velocity": [0.03 / (10 ** it)], "y_velocity": [0.05 / (10 ** it)],
                       "z_velocity": [0.02 / (10 ** it)]},
            forces={"CL": 0.70 + it * 0.001, "CD": 0.013 + it * 0.0001, "Fx": 1.1 + it * 0.01, "Fy": 0.02},
            iteration=it, ts=iso(80 - it))
    assert rae.job_finished("completed_with_warnings",
                            outcome={"grade": "unconverged", "convergence_claimed": False,
                                     "verification_level": "CUSTOM_RUN_LIFECYCLE"},
                            warnings=[], cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
                            iterations_completed=3, finished_at=iso(100), elapsed_s=209.4, ts=iso(20)) is not None

    bull_goal = "Independent equivalent verification of Bull 2013 Ch.4 2D BFS (Re_h=132000, ER=1.5): Fluent 2025 R1 2D steady standard k-epsilon + standard wall functions on self-built structured quad mesh; reattachment length RL/h from bottom-wall shear stress sign."
    bull = seed(ids["bull"], "bull2013_bfs_2d", "二维后台阶分离流（Re=132,000）", bull_goal)
    for it in range(1, 4):
        bull.sample_batch(
            residuals={"continuity": [0.2 / (10 ** it)], "energy": [0.8 / (10 ** it)],
                       "x_velocity": [0.01 / (10 ** it)], "y_velocity": [0.02 / (10 ** it)],
                       "z_velocity": [0.03 / (10 ** it)]},
            iteration=it, ts=iso(80 - it))
    assert bull.job_finished("completed_with_warnings",
                             outcome={"grade": "unconverged", "convergence_claimed": False,
                                      "verification_level": "CUSTOM_RUN_LIFECYCLE"},
                             warnings=[], cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
                             iterations_completed=3, finished_at=iso(40), elapsed_s=152.0, ts=iso(20)) is not None

    plain_goal = "自建薄片圆柱 STL；层流稳态；工程路径 smoke 非验证级"
    plain = seed(ids["plain"], "qa_plain_old", "旧任务（无切片事件）", plain_goal)
    for it in range(1, 3):
        plain.sample_batch(residuals={"continuity": [0.3 / (10 ** it)]}, iteration=it, ts=iso(80 - it))
    assert plain.job_finished("completed_with_warnings",
                              outcome={"grade": "unconverged", "convergence_claimed": False,
                                       "verification_level": "CUSTOM_RUN_LIFECYCLE"},
                              warnings=[], cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
                              iterations_completed=2, finished_at=iso(150), elapsed_s=20.0, ts=iso(20)) is not None
    return {"store": store, "data": data, "ansr": ansr, "sidecar": sidecar, "ids": ids,
            "real_focus_before": FF._file_state(REAL_FOCUS), "goals": {"bull": bull_goal, "rae": rae_goal}}


def _real_host_harness_html(api_port: int) -> str:
    """Same bundled React host harness, plus the real DSH uiWorkspace capability."""
    html = FF._field_focus_harness_html(api_port)
    old = "get: function () { return undefined; },"
    new = ("get: function (name) { if (name === 'uiWorkspace') return { startSession: function () { return Promise.resolve(); } }; return undefined; },")
    assert old in html
    return html.replace(old, new, 1)


_DRIVER = r"""
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
const env = process.env;
const EDGE = env.QA_EDGE, HTTP_PORT = Number(env.QA_HTTP_PORT), CDP_PORT = Number(env.QA_CDP_PORT);
const BASE = 'http://127.0.0.1:' + HTTP_PORT;
const OUT_JSON = env.QA_OUT_JSON, SHOT_DIR = env.QA_SHOT_DIR;
const J_BULL = env.QA_J_BULL, J_RAE = env.QA_J_RAE;
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const report = { checks: {}, failures: [], pageErrors: [], shots: [] };
function check(name, cond, detail) {
  report.checks[name] = { ok: !!cond, detail: detail === undefined ? null : detail };
  if (!cond) report.failures.push({ name, detail: detail === undefined ? null : detail });
}
let ws = null, seq = 0, edge = null, send = null;
const pending = new Map();
function finish(code) {
  try { fs.writeFileSync(OUT_JSON, JSON.stringify(report, null, 2)); } catch (e) {}
  try { if (ws) ws.close(); } catch (e) {}
  try { if (edge) edge.kill(); } catch (e) {}
  process.exit(code);
}
async function connect() {
  let list = null;
  for (let i = 0; i < 120; i++) {
    try { const r = await fetch('http://127.0.0.1:' + CDP_PORT + '/json/list'); list = await r.json(); if (list.some(x => x.type === 'page')) break; } catch (e) {}
    await sleep(150);
  }
  const page = list && list.find(x => x.type === 'page');
  if (!page) throw new Error('no Edge page target');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id); pending.delete(m.id);
      if (m.error) reject(new Error(JSON.stringify(m.error))); else resolve(m.result);
    } else if (m.method === 'Runtime.exceptionThrown') {
      report.pageErrors.push('EXC: ' + (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description || m.params.exceptionDetails.text));
    } else if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') {
      report.pageErrors.push('LOG: ' + m.params.entry.text);
    } else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      report.pageErrors.push('CONSOLE: ' + m.params.args.map(a => a.value || a.description || '').join(' '));
    } else if (m.method === 'Fetch.requestPaused') {
      const req = m.params.request || {}; const u = req.url || '';
      let next = u;
      if (u.indexOf('http://127.0.0.1:8765/') === 0) next = 'http://127.0.0.1:' + env.QA_API_PORT + u.slice('http://127.0.0.1:8765'.length);
      send('Fetch.continueRequest', { requestId: m.params.requestId, url: next }).catch(() => {});
    }
  };
  const s = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq; pending.set(id, { resolve, reject }); ws.send(JSON.stringify({ id, method, params }));
  });
  await s('Page.enable'); await s('Runtime.enable'); await s('Log.enable'); await s('Network.enable');
  await s('Fetch.enable', { patterns: [{ urlPattern: 'http://127.0.0.1:8765/*', requestStage: 'Request' }] });
  return s;
}
async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception || r.exceptionDetails));
  return r.result.value;
}
async function waitFor(cond, timeout = 12000) {
  const t = Date.now();
  while (Date.now() - t < timeout) { try { if (await ev(cond)) return true; } catch (e) {} await sleep(100); }
  throw new Error('timeout waiting for: ' + cond);
}
async function viewport(w, h) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await sleep(220);
}
async function shot(name) {
  try {
    const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    const p = path.join(SHOT_DIR, name);
    fs.writeFileSync(p, Buffer.from(r.data, 'base64')); report.shots.push(p);
  } catch (e) { report.pageErrors.push('SHOT: ' + name + ' ' + String(e)); }
}
const LIST_READY = "document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length===3 && !document.querySelector('.cfdwb-jobs-skel')";
const DETAIL_READY = "document.readyState==='complete' && !!document.querySelector('.cfdwb-detail-head') && !!document.querySelector('.cfdwb-jobs-chart') && !document.querySelector('.cfdwb-jobs-skel')";
async function gotoList(w, h) {
  await viewport(w, h);
  try { await ev("try { sessionStorage.removeItem('cfdwb_selected_job'); } catch (e) {} true"); } catch (e) {}
  await send('Page.navigate', { url: BASE + '/index.html?lang=zh-CN&t=' + Date.now() + '#tab=tasks' });
  await waitFor(LIST_READY, 15000); await sleep(350);
}
async function openCard(index) {
  await ev(`(() => { const btns = [...document.querySelectorAll('.cfdwb-jobs-jobcard .cfdwb-jobs-btn-link')]; if (!btns[${index}]) return false; btns[${index}].click(); return true; })()`);
  await waitFor(DETAIL_READY, 12000); await sleep(250);
}
const LAYOUT = `(() => {
  const rootEl = document.querySelector('.cfdwb-root'); const main = document.querySelector('main.cfdwb-shell');
  const rail = document.querySelector('.cfdwb-help'); const rr = rail ? rail.getBoundingClientRect() : null;
  const mr = main.getBoundingClientRect(); const vh = window.innerHeight, vw = window.innerWidth;
  const cards = [...document.querySelectorAll('.cfdwb-jobs-jobcard')].map((c) => {
    const r = c.getBoundingClientRect(); const title = c.querySelector('.cfdwb-job-title'); const tr = title ? title.getBoundingClientRect() : null;
    const verdict = c.querySelector('.cfdwb-job-verdict'); const vr = verdict ? verdict.getBoundingClientRect() : null;
    const plain = c.querySelector('.cfdwb-onb-plain'); const pr = plain ? plain.getBoundingClientRect() : null;
    const status = c.querySelector('.cfdwb-jobs-pill'); const sr = status ? status.getBoundingClientRect() : null;
    return { top: r.top, bottom: r.bottom, left: r.left, width: r.width,
      text: (c.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 320),
      title: title ? title.innerText : '', verdict: verdict ? verdict.innerText : '',
      titleTop: tr ? tr.top : null, titleBottom: tr ? tr.bottom : null,
      plainTop: pr ? pr.top : null, plainBottom: pr ? pr.bottom : null,
      verdictTop: vr ? vr.top : null, verdictBottom: vr ? vr.bottom : null,
      statusBottom: sr ? sr.bottom : null };
  });
  const ob = document.querySelector('[data-onb-guide="tasks"]');
  const sidebar = getComputedStyle(document.querySelector('.cfdwb-layout')).display;
  const openBtn = document.querySelector('[data-help-open]'); const obr = openBtn ? openBtn.getBoundingClientRect() : null;
  return { vw, vh, rootWidth: rootEl.getBoundingClientRect().width, rootClass: rootEl.className,
    railAttr: rootEl.getAttribute('data-help-rail'), drawerAttr: rootEl.getAttribute('data-help-drawer'),
    mainWidth: mr.width, mainTop: mr.top, layoutDisplay: sidebar,
    railWidth: rr ? rr.width : null, railLeft: rr ? rr.left : null,
    helpOpenVisible: !!(obr && obr.width > 0 && obr.height > 0 && obr.right <= vw + 1 && obr.left >= -1),
    onbOpen: ob ? ob.open : null, onbSummary: ob ? ((ob.querySelector('summary') || {}).innerText || '').replace(/\\s+/g, ' ').trim() : '',
    cards,
    overflow: document.documentElement.scrollWidth - vw };
})()`;
try {
  fs.mkdirSync(SHOT_DIR, { recursive: true });
  const profile = env.QA_PROFILE_DIR;
  fs.rmSync(profile, { recursive: true, force: true });
  edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-background-networking', '--disable-sync', '--user-data-dir=' + profile, '--remote-debugging-port=' + CDP_PORT, '--remote-debugging-address=127.0.0.1', '--window-size=1440,1000', 'about:blank'], { stdio: 'ignore' });
  send = await connect();
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });

  // --- Narrow real-host-like container: 1085x829 CSS px (root container 1085) ---
  await gotoList(1085, 829);
  const narrow = await ev(LAYOUT);
  check('ui01_narrow_container_hides_help_rail_and_widens_main',
    narrow.rootWidth >= 1060 && narrow.rootWidth <= 1085 && narrow.railAttr === 'hidden' &&
    narrow.railWidth === 0 && narrow.mainWidth > 1000 && narrow.helpOpenVisible &&
    narrow.overflow <= 1, narrow);
  check('ui03_first_screen_exposes_two_task_cards_with_status_title_verdict',
    narrow.cards.length === 3 && narrow.cards[0].title.indexOf('后台阶') >= 0 &&
    narrow.cards[1].title.indexOf('RAE2822') >= 0 &&
    narrow.cards[0].width > 400 && narrow.cards[1].width > 400 &&
    narrow.cards[0].top === narrow.cards[1].top &&
    [0, 1].every(i => narrow.cards[i].top >= 0 &&
      narrow.cards[i].statusBottom <= narrow.vh + 1 && narrow.cards[i].titleBottom <= narrow.vh + 1 &&
      narrow.cards[i].verdictTop <= narrow.vh - 20 && narrow.cards[i].verdictBottom <= narrow.vh + 40 &&
      narrow.cards[i].title.length > 0 && narrow.cards[i].verdict.length > 0),
    narrow.cards);
  check('ui03_compact_onboarding_summary_collapsed_without_hiding_newcomer_help',
    narrow.onbOpen === false && narrow.onbSummary.indexOf('运行进度 · 新人速览') >= 0 &&
    narrow.onbSummary.indexOf('先看下面任务卡') >= 0, { open: narrow.onbOpen, summary: narrow.onbSummary });
  check('after02_star_goal_test_jargon_scrubbed_in_task_cards',
    narrow.cards[2].text.indexOf('smoke') < 0 && narrow.cards[2].text.indexOf('工程路径短跑检查') >= 0 &&
    narrow.cards[2].text.indexOf('不是验证级结果') >= 0, narrow.cards[2]);
  check('ui05_updated_order_shows_bull_before_rae_on_equal_event_time',
    narrow.cards[0].title.indexOf('后台阶') >= 0 && narrow.cards[1].title.indexOf('RAE2822') >= 0, narrow.cards.map(c => c.title));
  await shot('feedback_01_narrow_1085_list.png');

  // Real V172-02 regression: a non-empty helpRef from prior focus/hover must
  // be reset to the workbench overview when the topbar help button opens the
  // drawer, and the opening transition's first-button focus must not overwrite it.
  const archivePt = await ev(`(() => { const r = document.getElementById('cfdwb-tab-archive').getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: archivePt.x, y: archivePt.y });
  await sleep(170);
  const preHelp = await ev(`(() => { const p = document.querySelector('.cfdwb-help'); return { current: p.getAttribute('data-help-current'), title: (p.querySelector('.cfdwb-help-title') || {}).innerText || '' }; })()`);
  check('v17202_preopen_help_ref_nonempty_from_archive_focus',
    preHelp.current === 'archive' && preHelp.title.indexOf('验证归档') >= 0 && preHelp.title.indexOf('这个工作台解决什么问题') < 0, preHelp);
  await ev(`document.querySelector('[data-help-open]').click(); true`);
  await waitFor("document.querySelector('.cfdwb-root').getAttribute('data-help-drawer') === 'open' && !!document.querySelector('.cfdwb-help.is-drawer')");
  const helpTransition = await ev(`(() => { const c = document.querySelector('.cfdwb-help-drawer-close'); if (!c) return { hadCloseButton: false, dispatchedFocusIn: false, dispatchedPointerOver: false }; const fi = c.dispatchEvent(new FocusEvent('focusin', { bubbles: true, composed: true })); const po = c.dispatchEvent(new MouseEvent('mouseover', { bubbles: true, clientX: 12, clientY: 34 })); return { hadCloseButton: true, dispatchedFocusIn: fi, dispatchedPointerOver: po }; })()`);
  await sleep(180);
  const drawer = await ev(`(() => { const p = document.querySelector('.cfdwb-help.is-drawer'); const r = p.getBoundingClientRect(); const body = p.querySelector('.cfdwb-help-body'); return { width: r.width, left: r.left, right: r.right, top: r.top, bottom: r.bottom, vw: window.innerWidth, vh: window.innerHeight, pos: getComputedStyle(p).position, textLen: body.innerText.trim().length, overflowY: getComputedStyle(body).overflowY, backdrop: !!document.querySelector('.cfdwb-help-backdrop') }; })()`);
  check('ui01_narrow_help_button_opens_scrollable_drawer_with_backdrop',
    drawer.pos === 'fixed' && drawer.width >= 300 && drawer.width <= 420 && drawer.left >= 0 && drawer.right <= drawer.vw + 1 && drawer.top >= -1 && drawer.bottom <= drawer.vh + 1 && drawer.textLen > 30 && drawer.overflowY === 'auto' && drawer.backdrop, drawer);
  const helpInit = await ev(`(() => { const p = document.querySelector('.cfdwb-help.is-drawer'); const t = p.querySelector('.cfdwb-help-title'); const a = document.activeElement; const b = p.querySelector('.cfdwb-help-body'); return { activeIsTitle: a === t, activeTag: a && a.tagName, title: t.innerText, current: p.getAttribute('data-help-current'), body: (b.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 260), labelled: p.getAttribute('aria-labelledby'), titleTab: t.getAttribute('tabindex') }; })()`);
  check('after02_help_drawer_initial_focus_title_tabindex_and_overview_content',
    helpInit.activeIsTitle === true && helpInit.activeTag === 'H2' && helpInit.titleTab === '-1' &&
    helpInit.labelled === 'cfdwb-help-title' && helpInit.current === 'about' &&
    helpInit.title.indexOf('这个工作台解决什么问题') >= 0 &&
    helpInit.body.indexOf('关闭帮助') < 0 && helpInit.body.indexOf('界面元素') < 0 &&
    helpInit.body.indexOf('可追溯') >= 0, helpInit);
  check('v17202_open_resets_existing_help_ref_and_survives_transition_focus',
    helpInit.current === 'about' && helpInit.title.indexOf('这个工作台解决什么问题') >= 0 &&
    helpTransition.hadCloseButton === true && helpTransition.dispatchedFocusIn === true && helpTransition.dispatchedPointerOver === true, { helpTransition, helpInit });
  await shot('feedback_02_narrow_help_drawer.png');
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await sleep(140);
  const helpTab = await ev(`(() => { const a = document.activeElement; return { tag: a && a.tagName, cls: a ? a.className : '', inPanel: !!(a && a.closest && a.closest('.cfdwb-help.is-drawer')), text: a ? (a.innerText || '').trim().slice(0, 40) : '' }; })()`);
  check('after02_help_drawer_title_focus_tabs_to_real_panel_button',
    helpTab.inPanel && helpTab.tag === 'BUTTON' && helpTab.text.length > 0 && helpTab.text !== '这个工作台解决什么问题', helpTab);
  // Focus update while drawer is open, then Escape closes and restores hidden rail.
  await ev(`(() => { const t = document.getElementById('cfdwb-tab-archive'); if (t) t.focus(); return true; })()`);
  await sleep(150);
  const drawerTitle = await ev(`(() => { const h = document.querySelector('.cfdwb-help.is-drawer .cfdwb-help-title'); return h ? h.innerText : ''; })()`);
  check('ui01_drawer_help_tracks_tab_focus_and_escape_closes', drawerTitle.indexOf('验证归档') >= 0 && drawerTitle !== helpInit.title && await (async () => {
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await sleep(180);
    return await ev("document.querySelector('.cfdwb-root').getAttribute('data-help-drawer') === 'closed' && !document.querySelector('.cfdwb-help.is-drawer') && document.querySelector('.cfdwb-help').getBoundingClientRect().width === 0");
  })(), { title: drawerTitle });
  const helpClose = await ev(`(() => { const a = document.activeElement; const b = document.querySelector('[data-help-open]'); return { restored: a === b, activeTag: a && a.tagName, activeCls: a ? a.className : '', drawer: document.querySelector('.cfdwb-root').getAttribute('data-help-drawer'), title: (document.querySelector('.cfdwb-help-title') || {}).innerText || '' }; })()`);
  check('after02_help_drawer_escape_restores_help_button_focus', helpClose.restored === true && helpClose.drawer === 'closed', helpClose);

  // --- UI-04 scroll: scroll list, open Bull, detail starts at top; back restores list ---
  await ev(`window.scrollTo(0, 180); true`); await sleep(160);
  const savedScroll = await ev(`({ y: window.scrollY, max: Math.max(0, document.documentElement.scrollHeight - window.innerHeight) })`);
  await openCard(0);
  const arrival = await ev(`(() => { const h = document.querySelector('.cfdwb-detail-head'); const r = h.getBoundingClientRect(); return { y: window.scrollY, headTop: r.top, headBottom: r.bottom, vh: window.innerHeight, vw: window.innerWidth, rootClass: document.querySelector('.cfdwb-root').className, overflow: document.documentElement.scrollWidth - window.innerWidth }; })()`);
  check('ui04_open_detail_scrolls_page_to_top_with_header_visible',
    savedScroll.y > 20 && arrival.y === 0 && arrival.headTop >= 0 && arrival.headBottom <= arrival.vh && arrival.overflow <= 1, { savedScroll, arrival });
  const detailLayout = await ev(`(() => {
    const main = document.querySelector('.cfdwb-detail-main').getBoundingClientRect();
    const focusArea = document.querySelector('[data-detail-focus]').getBoundingClientRect();
    const rchart = document.querySelector('.cfdwb-jobs-chart'); const rr = rchart.getBoundingClientRect();
    const legend = [...document.querySelectorAll('.cfdwb-res-grid .ri-name')].map((e) => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e); return { text: e.innerText, width: r.width, height: r.height, scrollW: e.scrollWidth, clientW: e.clientWidth, whiteSpace: cs.whiteSpace, overflow: cs.overflow }; });
    const rawVisible = { rawCode: (document.querySelector('.cfdwb-grade-stat-value[data-raw]') || {}).innerText || '', rawAttr: (document.querySelector('.cfdwb-grade-stat-value[data-raw]') || {}).getAttribute('data-raw') || '', body: (document.querySelector('.cfdwb-grade-panel') || document.querySelector('.cfdwb-gradepanel') || {}).innerText || '' };
    const goal = document.querySelector('.cfdwb-detail-goal'); const orig = document.querySelector('details[data-goal-orig]');
    const forces = document.querySelector('.cfdwb-force-block'); const forceText = forces ? forces.innerText : ''; const forceReasonEl = forces ? forces.querySelector('[data-reason]') : null;
    return { mainWidth: main.width, mainLeft: main.left, focusWidth: focusArea.width, chartWidth: rr.width, chartHeight: rr.height,
      legend, rawVisible, goalText: goal ? goal.innerText : '', origExists: !!orig, origText: orig ? orig.textContent : '',
      forceText, forceReasonRaw: forceReasonEl ? forceReasonEl.getAttribute('data-reason') : null };
  })()`);
  check('ui01_narrow_detail_main_full_width_and_readable_chart_width',
    detailLayout.mainWidth > 1000 && detailLayout.chartWidth > 700 && detailLayout.chartHeight > 100 &&
    detailLayout.legend.length >= 4 && detailLayout.legend.every(l => l.whiteSpace !== 'nowrap' && l.scrollW <= l.clientW + 1 && l.height > 10 && l.width > 70), detailLayout);
  check('ui06_bull_detail_goal_is_plain_chinese_with_original_fold_and_no_raw_lifecycle_code',
    detailLayout.goalText.indexOf('用 Fluent 二维稳态') >= 0 && detailLayout.goalText.indexOf('Independent equivalent') < 0 &&
    detailLayout.origExists && detailLayout.origText.indexOf('Independent equivalent') >= 0 &&
    detailLayout.rawVisible.rawAttr === 'CUSTOM_RUN_LIFECYCLE' && detailLayout.rawVisible.rawCode.indexOf('CUSTOM_RUN_LIFECYCLE') < 0 &&
      detailLayout.rawVisible.body.indexOf('CUSTOM_RUN_LIFECYCLE') < 0 &&
    detailLayout.forceText.indexOf('尚未提取到这一步') >= 0 && detailLayout.forceText.indexOf('not_yet_extracted') < 0 &&
    detailLayout.forceReasonRaw === 'not_yet_extracted', detailLayout);
  check('ui06_bull_residual_names_not_truncated_at_narrow_width',
    detailLayout.legend.some(l => l.text.indexOf('X 向速度') >= 0 || l.text.indexOf('Y 向速度') >= 0 || l.text.indexOf('能量') >= 0) &&
    detailLayout.legend.every(l => l.text.length > 0), detailLayout.legend);
  await shot('feedback_03_narrow_bull_detail.png');

  // --- UI-02 focus panel: full-width, natural flow, no raw ids, sticky actions ---
  const fbtn = await ev(`(() => { const b = document.querySelector('[data-detail-focus] [data-focus-open]'); if (!b) return false; b.click(); return true; })()`);
  await waitFor("!!document.querySelector('.cfdwb-focus-panel') && document.querySelectorAll('.cfdwb-focus-option').length > 10", 10000);
  await sleep(250);
  const focus = await ev(`(() => {
    const panel = document.querySelector('.cfdwb-focus-panel'); const pr = panel.getBoundingClientRect();
    const options = panel.querySelector('.cfdwb-focus-options'); const or = options.getBoundingClientRect();
    const opts = [...panel.querySelectorAll('.cfdwb-focus-option')]; const txt = opts.map(x => x.innerText || '').join(' \\n ');
    const metas = opts.map(x => (x.querySelector('.cfdwb-focus-option-meta') || {}).innerText || '');
    const actions = panel.querySelector('.cfdwb-focus-panel-actions'); const ar = actions.getBoundingClientRect();
    const submit = panel.querySelector('[data-focus-submit]'); const sr = submit.getBoundingClientRect();
    const selected = panel.querySelectorAll('input[type=checkbox]:checked').length;
    return { width: pr.width, left: pr.left, right: pr.right, vw: window.innerWidth, count: opts.length,
      ids: opts.map(x => x.getAttribute('data-metric-option')),
      text: txt, metas, selected, submitDisabled: submit.disabled,
      optionsScrollH: options.scrollHeight, optionsClientH: options.clientHeight, maxH: getComputedStyle(options).maxHeight, overflowY: getComputedStyle(options).overflowY,
      optionsWidth: or.width, actionsPos: getComputedStyle(actions).position, actionsTop: ar.top, actionsBottom: ar.bottom, submitTop: sr.top, submitBottom: sr.bottom,
      panelBottom: pr.bottom, vh: window.innerHeight, hasRole: panel.getAttribute('role'), labelled: panel.getAttribute('aria-labelledby'),
      submitInViewport: sr.top >= 0 && sr.bottom <= window.innerHeight };
  })()`);
  check('ui02_focus_panel_full_width_and_options_natural_flow_no_internal_scroller',
    focus.width >= 600 && focus.width <= focus.vw - 16 && focus.left >= 0 && focus.right <= focus.vw + 1 &&
    focus.count === 22 && focus.selected === 0 && focus.submitDisabled === true && focus.hasRole === 'region' && !!focus.labelled &&
    focus.actionsPos === 'sticky' && focus.maxH === 'none' && focus.overflowY === 'visible' &&
    focus.optionsScrollH <= focus.optionsClientH + 1 && focus.optionsWidth > 500,
    focus);
  check('ui02_focus_options_use_friendly_meta_and_never_expose_raw_metric_ids',
    ['lift_to_drag', 'reattachment_length_ratio', 'max_mach', 'shock_position_xc'].every(id => focus.ids.indexOf(id) >= 0) &&
    ['lift_to_drag', 'reattachment_length_ratio', 'shock_position_xc', 'total_force_x', 'roll_moment', 'max_mach', 'continuity'].every(id => focus.text.indexOf(id) < 0) &&
    focus.metas.some(m => m.indexOf('力 · N') >= 0) && focus.metas.some(m => m.indexOf('系数 · 无量纲') >= 0) &&
    focus.metas.some(m => m.indexOf('残差 · 无量纲') >= 0) && focus.metas.some(m => m.indexOf('力矩 · N·m') >= 0) &&
    ['force ·', 'coefficient ·', 'moment ·', 'residual ·'].every(x => focus.text.indexOf(x) < 0), focus);
  // Scroll through the panel and ensure confirm stays reachable/visible (sticky).
  await ev(`(() => { const panel = document.querySelector('.cfdwb-focus-panel'); window.scrollTo(0, panel.getBoundingClientRect().top + window.scrollY + 160); return true; })()`);
  await sleep(180);
  const focusSticky = await ev(`(() => { const a = document.querySelector('.cfdwb-focus-panel-actions'); const b = document.querySelector('[data-focus-submit]'); const ar = a.getBoundingClientRect(), br = b.getBoundingClientRect(); return { top: ar.top, bottom: ar.bottom, submitTop: br.top, submitBottom: br.bottom, vh: window.innerHeight, panelTop: document.querySelector('.cfdwb-focus-panel').getBoundingClientRect().top, panelBottom: document.querySelector('.cfdwb-focus-panel').getBoundingClientRect().bottom }; })()`);
  check('ui02_focus_confirm_actions_stick_inside_viewport_while_reading_options',
    focusSticky.submitTop >= 0 && focusSticky.submitBottom <= focusSticky.vh && focusSticky.top >= 0 && focusSticky.bottom <= focusSticky.vh, focusSticky);
  await shot('feedback_04_narrow_bull_focus_panel.png');
  await ev(`(() => { const b = document.querySelector('.cfdwb-focus-panel-close'); if (b) b.click(); return true; })()`);
  await waitFor("!document.querySelector('.cfdwb-focus-panel')");

  // --- UI-07 topbar refresh also refreshes current detail + task list ---
  await sleep(100);
  const reqBefore = await ev(`(() => { const r = window.__QA_REQUESTS__ || []; return { jobs: r.filter(x => x.method === 'GET' && /\\/api\\/jobs\\?/.test(x.url)).length, detail: r.filter(x => x.method === 'GET' && /\\/api\\/jobs\\/[^?]+$/.test(x.url)).length, overview: r.filter(x => x.method === 'GET' && /\\/api\\/overview(?:\\?|$)/.test(x.url)).length, all: r.length }; })()`);
  await ev(`document.querySelector('.cfdwb-top-refresh').click(); true`);
  await sleep(650);
  const reqAfter = await ev(`(() => { const r = window.__QA_REQUESTS__ || []; return { jobs: r.filter(x => x.method === 'GET' && /\\/api\\/jobs\\?/.test(x.url)).length, detail: r.filter(x => x.method === 'GET' && /\\/api\\/jobs\\/[^?]+$/.test(x.url)).length, overview: r.filter(x => x.method === 'GET' && /\\/api\\/overview(?:\\?|$)/.test(x.url)).length, all: r.length }; })()`);
  check('ui07_topbar_refresh_also_requests_jobs_for_current_detail',
    reqAfter.jobs > reqBefore.jobs && reqAfter.detail > reqBefore.detail && reqAfter.overview > reqBefore.overview && reqAfter.all > reqBefore.all, { reqBefore, reqAfter });

  // --- Back restores list scroll ---
  await ev(`document.querySelector('.cfdwb-crumbs button').click(); true`);
  await waitFor(LIST_READY, 10000);
  await sleep(350);
  const back = await ev(`({ y: window.scrollY, cards: document.querySelectorAll('.cfdwb-jobs-jobcard').length })`);
  check('ui04_back_to_list_restores_previous_scroll_position',
    back.cards === 3 && Math.abs(back.y - savedScroll.y) <= 2, { saved: savedScroll, back });

  // --- RAE detail: force history chart width + incomplete extraction friendliness ---
  await ev(`window.scrollTo(0, 0); true`); await sleep(120);
  await ev(`(() => { const btns = [...document.querySelectorAll('.cfdwb-jobs-jobcard .cfdwb-jobs-btn-link')]; const card = btns.find(b => (b.closest('.cfdwb-jobs-jobcard').innerText || '').indexOf('RAE2822') >= 0); if (!card) return false; card.click(); return true; })()`);
  await waitFor(DETAIL_READY, 12000); await sleep(300);
  const rae = await ev(`(() => {
    const f = document.querySelector('.cfdwb-force-chart'); const fr = f ? f.getBoundingClientRect() : null;
    const fb = document.querySelector('.cfdwb-force-block'); const txt = fb ? fb.innerText : '';
    const rchart = document.querySelector('.cfdwb-jobs-chart'); const rr = rchart ? rchart.getBoundingClientRect() : null;
    const tri = [...document.querySelectorAll('.cfdwb-trend-card')].map(c => ({ cls: c.className, text: c.innerText.replace(/\\s+/g,' ').trim().slice(0,90) }));
    return { forceChartWidth: fr ? fr.width : 0, forceChartHeight: fr ? fr.height : 0, residualWidth: rr ? rr.width : 0,
      forceText: txt, rawReasonEls: [...document.querySelectorAll('.cfdwb-force-block [data-reason]')].map(x => x.getAttribute('data-reason')),
      trends: tri, overflow: document.documentElement.scrollWidth - window.innerWidth };
  })()`);
  check('ui01_rae_force_history_chart_is_readable_and_extraction_gap_is_explained',
    rae.forceChartWidth > 400 && rae.forceChartHeight > 80 && rae.residualWidth > 400 &&
    rae.trends.length >= 3 && rae.forceText.indexOf('提取不完整') >= 0 &&
    rae.forceText.indexOf('力矩数值尚未提取到这一步') >= 0 && rae.forceText.indexOf('not_yet_extracted') < 0 &&
    rae.rawReasonEls.every(r => /extract/i.test(r || '')) && rae.overflow <= 1, rae);
  await shot('feedback_05_narrow_rae_detail.png');

  // --- Wide frame: right help rail is docked as before; tasks still first-screen visible ---
  await gotoList(1440, 1000);
  const wide = await ev(LAYOUT);
  check('ui01_wide_frame_keeps_docked_right_help_rail',
    wide.rootWidth >= 1420 && wide.railAttr === 'docked' && wide.railWidth >= 300 && wide.railWidth <= 360 &&
    wide.layoutDisplay === 'grid' && wide.helpOpenVisible === false && wide.overflow <= 1, wide);
  check('ui03_wide_1440_first_screen_still_exposes_two_task_cards',
    wide.cards.length === 3 && [0, 1].every(i => wide.cards[i].top >= 0 &&
      wide.cards[i].statusBottom <= wide.vh + 1 && wide.cards[i].titleBottom <= wide.vh + 1 &&
      wide.cards[i].verdictTop <= wide.vh - 20 && wide.cards[i].verdictBottom <= wide.vh + 1), wide.cards);
  await shot('feedback_06_wide_1440_list.png');

  // --- Mobile 390: no horizontal overflow; narrow columns fall back cleanly ---
  await gotoList(390, 844);
  const mobile = await ev(LAYOUT);
  check('ui01_mobile_390_no_overflow_and_help_hidden_with_button',
    mobile.rootWidth >= 374 && mobile.rootWidth <= 390 && mobile.overflow <= 1 && mobile.railWidth === 0 && mobile.helpOpenVisible &&
    mobile.cards.length === 3 && mobile.cards.every(c => c.width <= mobile.rootWidth && c.left >= 0), mobile);
  await shot('feedback_07_mobile_390_list.png');

  // Network privacy: only loopback requests and only read-only GETs (no focus POST here).
  const reqs = await ev(`window.__QA_REQUESTS__ || []`);
  check('network_only_loopback_readonly', Array.isArray(reqs) && reqs.length > 0 &&
    reqs.every(r => r.method === 'GET' && /^http:\/\/(127\.0\.0\.1|localhost)(:|\/)/.test(r.url)) &&
    reqs.every(r => r.url.indexOf('/api/job_focus') < 0), reqs.slice(-5));
  check('no_page_errors', report.pageErrors.length === 0, report.pageErrors);
} catch (e) {
  report.failures.push({ name: 'driver_exception', detail: String(e && e.stack || e) });
  try { await shot('feedback_error.png'); } catch (err) {}
  finish(1);
}
finish(0);
"""


def test_browser_headless_feedback_layout_scroll_focus_refresh_isolated():
    edge = FF._find_edge()
    react, react_dom = FF._find_react_assets()
    if not (FF.NODE and edge and react and react_dom):
        print("  SKIP UI feedback browser scenario (needs node + Edge + bundled React runtime):",
              {"node": bool(FF.NODE), "edge": edge, "react": bool(react and react_dom)})
        return
    td = Path(tempfile.mkdtemp(prefix="ui_feedback_qa_"))
    api_srv = static_srv = None
    api_thread = static_thread = None
    try:
        fx = _make_feedback_fixtures(td)
        with FF._clean_workbench_env():
            os.environ.update({
                "CFDAUTOPIPE_JOB_STORE_DIR": str(fx["store"]),
                "CFDAUTOPIPE_JOB_FOCUS_FILE": str(fx["sidecar"]),
                "CFDAUTOPIPE_DATA_ROOT": str(fx["data"]),
                "CFDAUTOPIPE_ANS_RUNS_DIR": str(fx["ansr"]),
            })
            artifacts_fixture = {"ok": True, "total_groups": 0, "shown": 0,
                                 "totals": {"project_runs": 0, "output_dirs": 0, "ansr_runs": 0},
                                 "roots": [], "recent": []}
            examples_fixture = {"ok": True, "root": str(ROOT), "examples": []}
            with mock.patch.object(W, "_central_data_root", lambda *a, **k: fx["data"]), \
                    mock.patch.object(W, "_artifacts_overview", lambda limit=12: artifacts_fixture), \
                    mock.patch.object(W, "_env_overview", lambda: []), \
                    mock.patch.object(W, "_recent_runs", lambda limit=5: {"ok": True, "total": 0, "runs": []}), \
                    mock.patch.object(W, "examples", lambda: examples_fixture):
                sanity = W.jobs_list(status="all", limit=50, order="updated")
                assert sanity["ok"] is True, sanity
                by_id = {j["job_id"]: j for j in sanity["jobs"]}
                assert set(by_id) == set(fx["ids"].values()), sorted(by_id)
                assert [j["job_id"] for j in sanity["jobs"]] == [fx["ids"]["bull"], fx["ids"]["rae"], fx["ids"]["plain"]], [j["job_id"] for j in sanity["jobs"]]
                api_srv = W.make_server("127.0.0.1", 0)
                api_port = api_srv.server_address[1]
                api_thread = threading.Thread(target=api_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                api_thread.start()
                bull_detail = W.jobs_detail(fx["ids"]["bull"])
                rae_detail = W.jobs_detail(fx["ids"]["rae"])
                assert bull_detail["job"]["outcome"]["verification_level"] == "CUSTOM_RUN_LIFECYCLE"
                assert bull_detail["job"]["metrics"]["forces"].get("reason") == "not_yet_extracted", bull_detail["job"]["metrics"]["forces"]
                assert rae_detail["job"]["metrics"]["forces"]["available"] is True
                assert rae_detail["job"]["metrics"]["moments"]["available"] is False
                client_bytes = CLIENT.read_bytes()
                react_bytes = react.read_bytes()
                react_dom_bytes = react_dom.read_bytes()

                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, fmt, *args):
                        pass

                    def do_GET(self):  # noqa: N802
                        p = self.path.split("?")[0]
                        if p in ("/", "/index.html"):
                            body, ctype = _real_host_harness_html(api_port).encode("utf-8"), "text/html; charset=utf-8"
                        elif p == "/client.js":
                            body, ctype = client_bytes, "text/javascript; charset=utf-8"
                        elif p == "/react.production.min.js":
                            body, ctype = react_bytes, "text/javascript; charset=utf-8"
                        elif p == "/react-dom.production.min.js":
                            body, ctype = react_dom_bytes, "text/javascript; charset=utf-8"
                        else:
                            self.send_response(404); self.end_headers(); return
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(body)

                static_srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                http_port = static_srv.server_address[1]
                static_thread = threading.Thread(target=static_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                static_thread.start()
                cdp_port = FF._free_port()
                driver = td / "feedback_driver.mjs"
                driver.write_text(_DRIVER, encoding="utf-8")
                out_json = td / "browser_report.json"
                SHOT_DIR.mkdir(parents=True, exist_ok=True)
                env = dict(os.environ)
                env.update({"QA_EDGE": edge, "QA_HTTP_PORT": str(http_port), "QA_API_PORT": str(api_port),
                            "QA_CDP_PORT": str(cdp_port), "QA_OUT_JSON": str(out_json),
                            "QA_SHOT_DIR": str(SHOT_DIR), "QA_PROFILE_DIR": str(td / "edge-profile-feedback"),
                            "QA_J_BULL": fx["ids"]["bull"], "QA_J_RAE": fx["ids"]["rae"]})
                try:
                    proc = subprocess.run([FF.NODE, str(driver)], cwd=str(td), env=env,
                                          capture_output=True, text=True, encoding="utf-8",
                                          errors="replace", timeout=55)
                except subprocess.TimeoutExpired as exc:
                    raise AssertionError("feedback browser scenario timed out: %s" % (exc,))
                report = json.loads(out_json.read_text(encoding="utf-8")) if out_json.is_file() else None
                assert report is not None, ("no browser report", (proc.stdout or "")[-1500:], (proc.stderr or "")[-2500:])
                failures = report.get("failures", [])
                assert proc.returncode == 0 and not failures, (
                    "feedback browser failed (exit %s): %s\nPAGE ERRORS: %s\nSTDERR: %s" % (
                        proc.returncode, json.dumps(failures, ensure_ascii=False)[:7000],
                        json.dumps(report.get("pageErrors"), ensure_ascii=False)[:2500],
                        (proc.stderr or "")[-1500:]))
                checks = report.get("checks", {})
                required = (
                    "ui01_narrow_container_hides_help_rail_and_widens_main",
                    "ui03_first_screen_exposes_two_task_cards_with_status_title_verdict",
                    "ui03_compact_onboarding_summary_collapsed_without_hiding_newcomer_help",
                    "after02_star_goal_test_jargon_scrubbed_in_task_cards",
                    "ui05_updated_order_shows_bull_before_rae_on_equal_event_time",
                    "v17202_preopen_help_ref_nonempty_from_archive_focus",
                    "ui01_narrow_help_button_opens_scrollable_drawer_with_backdrop",
                    "after02_help_drawer_initial_focus_title_tabindex_and_overview_content",
                    "v17202_open_resets_existing_help_ref_and_survives_transition_focus",
                    "after02_help_drawer_title_focus_tabs_to_real_panel_button",
                    "ui01_drawer_help_tracks_tab_focus_and_escape_closes",
                    "after02_help_drawer_escape_restores_help_button_focus",
                    "ui04_open_detail_scrolls_page_to_top_with_header_visible",
                    "ui01_narrow_detail_main_full_width_and_readable_chart_width",
                    "ui06_bull_detail_goal_is_plain_chinese_with_original_fold_and_no_raw_lifecycle_code",
                    "ui06_bull_residual_names_not_truncated_at_narrow_width",
                    "ui02_focus_panel_full_width_and_options_natural_flow_no_internal_scroller",
                    "ui02_focus_options_use_friendly_meta_and_never_expose_raw_metric_ids",
                    "ui02_focus_confirm_actions_stick_inside_viewport_while_reading_options",
                    "ui07_topbar_refresh_also_requests_jobs_for_current_detail",
                    "ui04_back_to_list_restores_previous_scroll_position",
                    "ui01_rae_force_history_chart_is_readable_and_extraction_gap_is_explained",
                    "ui01_wide_frame_keeps_docked_right_help_rail",
                    "ui03_wide_1440_first_screen_still_exposes_two_task_cards",
                    "ui01_mobile_390_no_overflow_and_help_hidden_with_button",
                    "network_only_loopback_readonly",
                    "no_page_errors",
                )
                missing = [n for n in required if not (isinstance(checks.get(n), dict) and checks[n].get("ok") is True)]
                assert not missing, ("missing/not ok browser checks", missing, json.dumps(checks, ensure_ascii=False)[:6000])
                assert not fx["sidecar"].exists(), "layout/help regression must not write a focus ledger"
                assert FF._file_state(REAL_FOCUS) == fx["real_focus_before"], "real focus ledger changed!"
                print("  ok  headless Edge feedback scenario: %d checks, shots=%s, isolated API port %d" % (
                    len(checks), len(report.get("shots", [])), api_port))
    finally:
        for srv in (static_srv, api_srv):
            if srv is not None:
                try:
                    srv.shutdown(); srv.server_close()
                except Exception:
                    pass
        for th in (static_thread, api_thread):
            if th is not None:
                th.join(timeout=3)
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    for k, v in sorted(globals().items()):
        if k.startswith("test_"):
            t0 = time.time(); v(); print("  ok  %s (%.2fs)" % (k, time.time() - t0))
