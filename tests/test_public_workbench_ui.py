"""QA for the public-safe CFD workbench UI variant.

Covers:
  1. static hygiene: no legacy project terms/endpoints/local paths in the
     public UI variant files, generic read-only endpoint surface, generic
     feature markers, and node --check;
  2. Node semantics: sanitized bilingual dictionaries, help registry parity
     and formulas, generic field-watch rendering data helpers;
  3. isolated real headless-Edge scenario using synthetic loopback API
     fixtures only (no real solver, no real port 8765, no external network):
     run progress, verification archive tab, knowledge/preflight, knowledge
     maps, artifacts/environment, live flow-field probes, hover help,
     generic Alt (left/right/AltGraph) lock, formulas, themes, zh/en and 390px layout.

Run standalone:
    .venv\\Scripts\\python.exe tests\\test_public_workbench_ui.py
"""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "integrations" / "dsh" / "cfd-workbench-public"
CLIENT = PLUGIN / "client.js"
DRIVER = ROOT / "tests" / "public_workbench_ui_driver.mjs"
NODE = shutil.which("node")
QA_SCRATCH = Path(tempfile.gettempdir()) / "cfdautopipe_public_ui_qa"
QA_BROWSER = QA_SCRATCH / "browser_qa"
for _d in (QA_SCRATCH, QA_BROWSER):
    _d.mkdir(parents=True, exist_ok=True)

REQUIRED_GENERIC_HELP_IDS = (
    "routeB", "routeA", "status", "heartbeat", "progress", "residuals", "convergence",
    "coefficients", "reynolds", "forces", "fieldWatch", "strouhal", "mesh", "yplus",
    "addedMass", "caseLibrary", "csvOffline", "reportExport", "helpLock", "helpPanel",
    "evidence", "preflight", "knowledgeMap", "archive", "artifacts", "focus",
    "appearance", "tabs", "jobCard", "about", "dataProvenance", "usability",
    "batchProgress",
)
LEGACY_HELP_IDS = ("arlRef", "ansrA")

# Semantic legacy terms: boundaries avoid matching ordinary words such as
# "early"/"earlier"/"clearly", and hex colours such as "#3730A3".
LEGACY_RE = re.compile(
    r"ANSR|ansr|\bARL\b|ARL[‑-]|arl4929|arsn|"
    r"军软|软著|路线\s*A|\bA[0-3]\b|"
    r"/api/ansr|/api/arl|ansr_sb|arl_runs",
    re.I,
)
# The client/README/DETAIL/locale must not retain local environment paths or
# host-internal shorthand.  (package.json manifest keys and index.js relative
# interpreter discovery are checked separately below.)
LEGACY_STRICT_RE = re.compile(
    r"ANSR|ansr|\bARL\b|ARL[‑-]|arl4929|\bDSH\b|军软|软著|路线\s*A|\bA[0-3]\b|"
    r"\.venv|/api/ansr|/api/arl|ansr_sb|arl_runs|内部知识网|论文试点",
    re.I,
)
GENERIC_ENDPOINTS = [
    "/api/artifacts?limit=",
    "/api/batches?limit=10",
    "/api/examples",
    "/api/job_focus",
    "/api/job_focus/options",
    "/api/jobs/",
    "/api/jobs?status=all&limit=50&order=",
    "/api/knowledge/maps",
    "/api/knowledge/maps/",
    "/api/knowledge?limit=5&q=",
    "/api/overview",
    "/api/preflight",
    "/api/research",
]
REQUIRED_BROWSER_CHECKS = (
    "panel_exists_with_semantics",
    "panel_initial_placeholder_mentions_right_alt",
    "panel_overflow_y_auto",
    "hover_tab_tasks_updates_help",
    "hover_archive_changes_title_and_content",
    "plain_text_without_data_help_gets_fallback",
    "hover_task_card_uses_detailed_entry",
    "hover_status_pill_uses_status_entry",
    "focusin_updates_help",
    "field_watch_real_samples_rendered",
    "hover_coefficient_card_shows_cd_cl_formula",
    "formula_uses_no_raw_html_or_latex_commands",
    "hover_residual_chart_shows_residual_formula",
    "hover_inside_panel_body_keeps_current_entry",
    "explicit_panel_data_help_still_works",
    "added_mass_formula_has_sub_sup_and_dot_accent",
    "alt_right_keydown_is_prevented_normal_key_untouched",
    "right_alt_locks_current_entry",
    "locked_hover_other_elements_does_not_change_help",
    "locked_hover_plain_element_does_not_change_help",
    "locked_panel_body_is_scrollable_by_wheel",
    "scrolling_does_not_change_locked_help",
    "releasing_right_alt_unlocks",
    "help_copy_uses_generic_alt_not_right_only",
    "help_lock_entry_describes_left_and_right_alt",
    "generic_alt_keydown_is_prevented_normal_key_untouched",
    "left_alt_locks_current_entry",
    "left_alt_locks_and_holds_current_entry",
    "releasing_left_alt_unlocks",
    "generic_alt_lock_not_right_only",
    "altgraph_locks_current_entry",
    "altgraph_lock_holds_current_entry",
    "releasing_altgraph_unlocks",
    "hover_tracking_resumes_after_unlock",
    "window_blur_clears_lock",
    "hover_updates_after_blur_unlock",
    "panel_can_collapse_and_expand",
    "panel_expands_again",
    "dark_theme_recolors_help_panel",
    "mobile_390_no_horizontal_overflow",
    "mobile_390_help_rail_hidden_with_visible_help_button",
    "mobile_390_help_drawer_opens_in_viewport_scrollable_with_backdrop",
    "mobile_390_help_still_updates_on_focus",
    "mobile_390_help_drawer_close_restores_hidden_rail",
    "generic_tabs_present",
    "no_legacy_terms_in_rendered_dom",
    "knowledge_tab_renders_search_and_preflight",
    "knowledge_tab_marks_current_vs_history",
    "knowledge_map_tab_renders_without_error",
    "knowledge_map_public_allowlist_and_path_redaction",
    "no_non_public_map_requests",
    "artifacts_environment_tab_renders_catalog",
    "overview_artifacts_hide_private_records_and_local_paths",
    "batch_progress_panel_renders_readonly",
    "job_detail_hides_raw_logs_ops_and_paths",
    "no_legacy_api_requests",
    "english_locale_help_text",
    "english_fallback_copy",
    "language_control_present_and_follows_host_zh",
    "host_locale_change_followed_without_manual_choice",
    "url_lang_overrides_stored_and_host",
    "toggle_switches_ui_persists_and_syncs_explicit_url_lang",
    "localstorage_lang_overrides_host_without_url_param",
    "persisted_language_survives_page_reload",
    "empty_state_switches_language",
    "batch_progress_panel_switches_language",
    "help_switches_language_with_toggle",
    "formula_help_and_chart_axis_labels_switch_language",
    "language_toggle_keyboard_and_390_layout",
    "language_switch_exposes_no_internal_data",
    "api_requests_get_only_loopback",
    "no_page_errors",
    "onboarding_tasks_guide_compact_summary_visible_and_collapsed",
    "onboarding_assets_guide_and_default_folds",
    "english_onboarding_guide_renders",
    "onboarding_every_tab_has_guide_and_collapsed_faq",
    "research_archive_cards_show_non_green_grades_and_limits",
    "research_archive_does_not_fabricate_linked_jobs",
    "research_archive_job_link_opens_run_detail",
    "knowledge_map_marks_snapshot_not_current_counts",
    "research_assets_section_renders_public_safe_index",
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _find_edge():
    for c in (os.environ.get("CFDAUTOPIPE_TEST_EDGE"),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if c and Path(c).is_file():
            return c
    return None


def _find_react_assets():
    env_dir = os.environ.get("CFDAUTOPIPE_TEST_REACT_DIR")
    if env_dir:
        r = Path(env_dir) / "react.production.min.js"
        rd = Path(env_dir) / "react-dom.production.min.js"
        if r.is_file() and rd.is_file():
            return r, rd
    for react in sorted((ROOT / "docs").glob("**/react.production.min.js")):
        react_dom = react.with_name("react-dom.production.min.js")
        if react_dom.is_file():
            return react, react_dom
    return None, None


def _extract_js_function(src: str, name: str) -> str:
    start = src.index("function %s(" % name)
    m = re.search(r"\)\s*\{", src[start:])
    assert m, name
    brace = start + m.end() - 1
    depth = 0
    quote = None
    esc = False
    for i in range(brace, len(src)):
        ch = src[i]
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("unbalanced JS function: " + name)


# ---------------------------------------------------------------------------
# 1. Static public-safety contract
# ---------------------------------------------------------------------------
def test_public_files_and_no_legacy_terms():
    assert CLIENT.is_file(), CLIENT
    for rel in ("index.js", "package.json", "cordis.patch.yml", "README.md",
                "docs/DETAIL.md", "locale/zh.json", "locale/en.json"):
        assert (PLUGIN / rel).is_file(), rel
    assert not (PLUGIN / "icon.svg").exists(), "public variant omits the SVG icon asset"
    for rel in ("client.js", "README.md", "docs/DETAIL.md", "locale/zh.json", "locale/en.json"):
        text = (PLUGIN / rel).read_text(encoding="utf-8")
        m = LEGACY_STRICT_RE.search(text)
        assert not m, (rel, m.group(0), text[max(0, m.start() - 80):m.end() + 80])
    pkg_text = (PLUGIN / "package.json").read_text(encoding="utf-8")
    m = LEGACY_RE.search(pkg_text)
    assert not m, ("package.json", m.group(0))
    assert "安" not in pkg_text and "授权" not in pkg_text  # no legal/copyright text in public plugin manifest
    pkg = json.loads(pkg_text)
    assert pkg["name"] == "@local/cfd-workbench"
    assert not pkg.get("dependencies") and not pkg.get("devDependencies"), pkg
    assert "icon.svg" not in pkg.get("files", []) and "./icon" not in pkg.get("exports", {})
    assert "dsh" in pkg and pkg["dsh"]["client"]["platform"] == "web"
    # index.js keeps only workspace-relative interpreter discovery; no absolute local path.
    idx = (PLUGIN / "index.js").read_text(encoding="utf-8")
    idx_low = idx.lower()
    assert "aiagent" not in idx_low and "users" not in idx_low and "archive" not in idx_low
    # locale metadata contracts
    for lang, title in (("zh", "CFD 可复现验证工作台"),
                        ("en", "CFD Reproducible Verification Workbench")):
        meta = json.loads((PLUGIN / "locale" / (lang + ".json")).read_text(encoding="utf-8"))["meta"]
        assert meta["title"] == title and meta["detail"] == "docs/DETAIL.md", (lang, meta)
        assert meta["description"].strip()
    readme_first = (PLUGIN / "README.md").read_text(encoding="utf-8").splitlines()[0]
    detail_intro = "\n".join((PLUGIN / "docs" / "DETAIL.md").read_text(encoding="utf-8").splitlines()[:3])
    for text in (readme_first, detail_intro):
        assert "CFD 可复现验证工作台" in text and "CFD Reproducible Verification Workbench" in text


def test_public_client_static_contract():
    assert NODE, "node executable required"
    proc = subprocess.run([NODE, "--check", str(CLIENT)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stderr[-1500:]
    src = CLIENT.read_text(encoding="utf-8")
    # Generic read-only endpoint surface (no legacy endpoints).
    paths = sorted(set(re.findall(r"/api/[A-Za-z0-9_./?=&+%-]*", src)))
    assert paths == GENERIC_ENDPOINTS, paths
    for legacy in ("/api/ansr", "/api/arl_runs", "ArlRunsPanel", "arlText", "ansrProbe", "probeSection", "a23Section", "a1Section"):
        assert legacy not in src, legacy
    # Single network helper and one shared POST helper: read-only preflight plus
    # the explicit local user confirmation of focus metrics.
    assert src.count("fetch(") == 1 and src.count("method: 'POST'") == 1
    assert "postJson('/api/preflight'" in src
    assert "postJson('/api/job_focus'" in src
    for sink in ("innerHTML", "dangerouslySetInnerHTML", "document.write(", "eval(",
                 "new Function(", "WebSocket(", "XMLHttpRequest", "sendBeacon(", "iframe", "<script", "@import"):
        assert sink not in src, sink
    # Generic feature markers remain available.
    for token in (
        "function parseLatexMath(src)", "function renderHelpRich(",
        "e.code === 'AltLeft' || e.code === 'AltRight' || e.code === 'AltGraph'",
        "e.key === 'Alt'", "const isAltKey = (e) =>",
        "rootEl.addEventListener('pointerover', onPointer, true);", "rootEl.addEventListener('focusin', onFocusIn, true);",
        "window.addEventListener('keydown', onKeyDown, true);",
        "function FieldWatchPanel({ T, fields, running })", "function FieldHistoryChart(",
        "function fieldHistorySeries(fields)", "function KnowledgeMapPanel(", "function JobsPanel(",
        "function BatchProgressPanel(", "getJson('/api/batches?limit=10')",
        "data-help': 'batchProgress'", "T.batchEmpty",
        "function JobDetailViewV2(", "data-help': 'fieldWatch'", "data-cfd-theme",
        "const data = await getJson('/api/knowledge?limit=5&q=' + encodeURIComponent(q));",
        "getJson('/api/jobs?status=all&limit=50&order='", "getJson('/api/artifacts?limit=' + artifactsLimit)",
        "getJson('/api/research')", "function ResearchPanel(", "function ResearchAssetsPanel(",
        "function ResearchGradeBadge(", "function researchPick(",
        "'data-research-panel': 'true'", "'data-research-assets': 'true'",
        "'data-research-entry': entry.id", "'data-research-grade': grade",
        "'data-kb-historical': 'v0.1.3'", "'data-km-snapshot-note': 'true'",
        "T.researchEmpty", "T.researchAssetsEmpty", "T.researchLegacyTitle",
    ):
        assert token in src, token
    # Generic Alt lock copy: no right-only wording or legacy variable remains.
    for old in ("右 Alt", "右侧 Alt", "Right Alt", "Only Right Alt", "仅左侧 Alt", "isAltRight"):
        assert old not in src, old
    for token in ("按住 Alt（左右均可）", "Hold Alt (left or right", "release Alt"):
        assert token in src, token
    # Public docs and manifest use the same generic Alt wording.
    for rel in ("README.md", "docs/DETAIL.md", "package.json"):
        doc = (PLUGIN / rel).read_text(encoding="utf-8")
        for old in ("右 Alt", "右侧 Alt", "Right Alt", "right-Alt", "Only Right Alt", "仅左侧 Alt"):
            assert old not in doc, (rel, old)
    # Core read-only/theme/start-card contracts survive.
    assert "workspace.startSession(undefined, { prompt: startPrompt, whenDraftExists: 'keep' })" in src
    assert "const APPEARANCE_KEY = 'cfdwb.appearance';" in src
    assert src.count("localStorage.getItem") == 2 and src.count("localStorage.setItem") == 2
    for token in (
        "const LANG_KEY = 'cfdwb.lang';", "function normalizeLang(value)", "function readLangQuery()",
        "function readStoredLang()", "function storeLang(lang)", "function syncLangQuery(lang)",
        "function resolveUiLang(locale, hostLang, manualLang)", "function LanguageControl(",
        "id: 'cfdwb-lang-'", "'data-cfd-lang'", "T.langZh", "T.langEn",
    ):
        assert token in src, token
    # No leftover legacy class/id markers in rendered markup.
    for marker in ("data-arl-section", "cfdwb-arl", "cfdwb-a3-card", "data-help': 'ansrA'", "data-help': 'arlRef'"):
        assert marker not in src, marker
    # Generic archive entry exists with honest wording.
    assert "archivePanel" in src and "T.archiveEntryTitle" in src and "T.archiveEntryDesc" in src
    # Unconfigured focus metrics are unconfirmed system placeholders, not user/project choices;
    # configured focus keeps its configured-order title.
    for token in (
        '"focusTitleDefault": "系统占位指标（尚未由用户确认）"',
        '"focusDefaultNote": "尚未配置用户关注指标：以下仅是系统默认占位（连续性残差、净总力 X、横滚力矩 Mx），不代表项目目标或用户选择；可在下方点击“选择关注指标”亲自确认，或让助手协助，不会自动提交默认项。"',
        '"focusTitleDefault": "System placeholder metrics (not confirmed by user)"',
        'No user-selected focus metrics configured. The following are system placeholders only (continuity residual, net force X, rolling moment Mx), not the project goal or your choice; click “Choose focus metrics” below to confirm them yourself, or ask the assistant. Defaults are never submitted automatically.',
        '"focusTitleConfigured": "关注指标（按设定顺序）"',
        '"focusTitleConfigured": "Focus metrics (configured order)"',
        '"focusSummaryDefaultNote":',
        "hasDefault ? (T.focusSummaryDefaultNote || T.focusSummaryNote) : T.focusSummaryNote",
        '"focusChoose": "选择关注指标"',
        '"focusSaved": "已保存关注指标；正在刷新当前任务。"',
        "function FocusConfirmPanel(",
        "function FocusArea(",
        "getJson('/api/job_focus/options')",
        "postJson('/api/job_focus', payload)",
        "function FieldSlicesPanel(",
        "function fieldSliceSafePngUrl(",
        "h(FieldSlicesPanel, { fieldSlices, jobId: job.job_id || jobId, T, solver: jobSolverOf(job) })",
    ):
        assert token in src, token
    # Solver classification/filter, smoke-noise hiding and STAR-CCM+ metric labels.
    for token in (
        "/api/jobs?status=all&limit=50&order=",
        "function jobSolverOf(job)",
        "function SolverBadge({ job, T })",
        "function isTestNoiseJob(job)",
        "data-solver-filter",
        '"tasksSolverStarccm": "STAR-CCM+"',
        '"tasksSolverFluent": "Fluent"',
        '"resTke": "湍动能 Tke"',
        '"resSdr": "比耗散率 Sdr"',
        "h(SolverBadge, { job: d, T })",
        "h(SolverBadge, { job, T })",
        "hidden_test_count",
        "if (solverFilter !== 'all' && jobSolverOf(j) !== solverFilter) return false;",
        "owner.indexOf('test.') === 0 || study.indexOf('_smoke') >= 0",
    ):
        assert token in src, token
    # Three-part job titles: physical problem first, project id middle, run detail last.
    for token in (
        "function jobDisplayTitle(job, T)",
        "function jobTitleParts(job, T)",
        "h('h3', { className: 'cfdwb-run-title' }, publicText(jobDisplayTitle(d, T)))",
        "h('h3', { className: 'cfdwb-job-title' }, publicText(jobDisplayTitle(job, T)))",
        "h('h2', { className: 'cfdwb-detail-title' }, publicText(jobDisplayTitle(job, T)))",
        "const title = onbClip(publicText(jobDisplayTitle(job, T), T.onbUnknownWhat), 48);",
        "const title = publicScrubText(jobDisplayTitle(j, T));",
    ):
        assert token in src, token
    # Newcomer onboarding: per-tab plain-language guide, plain one-line result
    # summaries, and technical details folded by default (native <details>).
    assert "function OnbGuide({ T, tab })" in src
    assert "function jobPlainSummary(job, T)" in src
    assert "h(OnbGuide, { T, tab: activeTab })," in src
    for tab in ("Tasks", "Archive", "Knowledge", "Maps", "Assets"):
        for part in ("Title", "What", "Now", "First", "Detail", "Faq"):
            assert src.count('"onb' + tab + part + '":') == 2, (tab, part)
    for token in (
        "h('details', { className: 'cfdwb-onb-faq', 'data-onb-faq': 'page' },",
        "h('details', { className: 'cfdwb-onb-faq cfdwb-onb-faq-card', 'data-onb-faq': 'detail' },",
        "h('details', { className: 'cfdwb-onb-faq', 'data-onb-faq': 'map' },",
        "h('details', { className: 'cfdwb-onb-fold', 'data-onb-fold': 'env' },",
        "h('details', { className: 'cfdwb-onb-fold', 'data-onb-fold': 'kb' },",
        "h('details', { className: 'cfdwb-onb-fold', 'data-onb-fold': 'policy' },",
        "'data-onb-fold': 'plan'", "'data-onb-fold': 'artifacts'",
        "'data-onb-fold': 'cleanup'", "'data-onb-fold': 'report'", "'data-onb-fold': 'help'",
        "'aria-expanded': 'false'",
    ):
        assert token in src, token
    assert "open: true" not in src
    # Key notices stay outside folded blocks.
    assert "h('div', { className: 'cfdwb-live-notice', role: 'status' }" in src
    assert "const errorPanel = (failed || cancelled || err) ? h('section'" in src
    assert src.index("Array.isArray(data.warnings) && data.warnings.length ? h('div', { className: 'cfdwb-km-callout amber' }") < \
        src.index("h('details', { className: 'cfdwb-onb-faq', 'data-onb-faq': 'map' },")
    assert "h('p', { className: 'cfdwb-onb-plain', 'data-onb-plain': 'run' }, jobPlainSummary(d, T))" in src
    assert "h('p', { className: 'cfdwb-onb-plain', 'data-onb-plain': 'job' }, jobPlainSummary(job, T))" in src
    assert "h('p', { className: 'cfdwb-onb-plain', 'data-onb-plain': 'detail' }, jobPlainSummary(job, T))" in src
    assert "h('p', { className: 'cfdwb-onb-plain cfdwb-artifact-plain', 'data-onb-plain': 'artifact' }, artifactPlainSummary(g, T))" in src


def test_public_dictionary_and_help_registry_node_semantics():
    assert NODE
    program = r"""
const fs = require('fs');
const vm = require('vm');
const path = process.argv[2];
const src = fs.readFileSync(path, 'utf8').replace(/\r\n/g, '\n');
const marker = "    return {\n      inject: ['slots'],";
if (!src.includes(marker)) throw new Error('capture marker missing');
const injected = src.replace(marker, "    globalThis.__cap = { ZH: JSON.parse(JSON.stringify(ZH)), EN: JSON.parse(JSON.stringify(EN)), HELP_UI: JSON.parse(JSON.stringify(HELP_UI)), HELP_ENTRIES: JSON.parse(JSON.stringify(HELP_ENTRIES)), HELP_KEYWORDS };\n" + marker);
const React = { createElement: () => null, Fragment: 'Fragment', useState: x => [typeof x === 'function' ? x() : x, () => {}], useEffect: () => {}, useRef: x => ({ current: x }), useCallback: x => x };
const sandbox = { window: { __ModuleLoader__: { load: m => { sandbox.__mod = m; } } }, console, Date, Math, JSON, Object, Array, Number, String, Boolean, RegExp, Set, Map, Promise, setTimeout, clearTimeout, document: undefined, navigator: undefined };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(injected, sandbox);
sandbox.__mod.factory((name) => { if (name === 'react') return React; throw new Error('unexpected module ' + name); });
const cap = sandbox.__cap;
const legacy = /ANSR|ansr|\bARL\b|ARL[‑-]|arl4929|\bDSH\b|军软|软著|路线\s*A|\bA[0-3]\b|\.venv|ansr_sb/i;
const bad = [];
const scan = (val, where) => { if (legacy.test(String(val))) bad.push(where + ': ' + String(val).slice(0, 100)); };
for (const dictName of ['ZH', 'EN']) for (const [k, v] of Object.entries(cap[dictName])) { if (legacy.test(k)) bad.push(dictName + '.' + k); scan(v, dictName + '.' + k); }
for (const [id, e] of Object.entries(cap.HELP_ENTRIES)) {
  if (legacy.test(id)) bad.push('help id ' + id);
  for (const lang of ['zh', 'en']) {
    const o = e[lang] || {};
    for (const k of ['title', 'body', 'note', 'formula']) if (o[k] != null) scan(o[k], 'help.' + id + '.' + lang + '.' + k);
    const other = lang === 'zh' ? 'en' : 'zh';
    if (!!(o.formula) !== !!(e[other] && e[other].formula)) bad.push('formula parity ' + id + '.' + lang);
    if (!o.title || !o.body) bad.push('missing help text ' + id + '.' + lang);
  }
}
for (const lang of ['zh', 'en']) for (const [k, v] of Object.entries(cap.HELP_UI[lang])) scan(v, 'HELP_UI.' + lang + '.' + k);
const zhKeys = Object.keys(cap.ZH).sort().join('|');
const enKeys = Object.keys(cap.EN).sort().join('|');
const refs = [...new Set((src.match(/T\.[A-Za-z0-9_]+/g) || []).map(x => x.slice(2)))];
const undefinedRefs = refs.filter(k => !(k in cap.ZH) || !(k in cap.EN));
const onbRefs = [...new Set((src.match(/T\.onb[A-Za-z0-9_]+/g) || []).map(x => x.slice(2)))];
const onbZhKeys = Object.keys(cap.ZH).filter(k => k.startsWith('onb'));
const onbEnKeys = Object.keys(cap.EN).filter(k => k.startsWith('onb'));
const helpLockRe = cap.HELP_KEYWORDS.find(x => x.id === 'helpLock').re;
const altRe = { leftZh: helpLockRe.test('左 Alt'), rightZh: helpLockRe.test('右 Alt'), genericEn: helpLockRe.test('Alt (left or right)'), altGraph: helpLockRe.test('AltGraph'), helpLockZh: helpLockRe.test('帮助锁定'), lockHelpEn: helpLockRe.test('lock help'), lockedHelpEn: helpLockRe.test('Locked help'), ordinary: ['alternative','altitude','salt','halt','altogether','AltRight'].filter(w => helpLockRe.test(w)) };
const out = {
  altRe, bad, parity: zhKeys === enKeys, zhKeys: Object.keys(cap.ZH).length, enKeys: Object.keys(cap.EN).length,
  helpIds: Object.keys(cap.HELP_ENTRIES), helpCount: Object.keys(cap.HELP_ENTRIES).length,
  undefinedRefs,
  onbZhKeys, onbEnKeys,
  onbEmptyZh: onbZhKeys.filter(k => !String(cap.ZH[k] || '').trim()),
  onbEmptyEn: onbEnKeys.filter(k => !String(cap.EN[k] || '').trim()),
  onbRefsMissing: onbRefs.filter(k => !(k in cap.ZH) || !(k in cap.EN)),
  onbTabs: ['Tasks', 'Archive', 'Knowledge', 'Maps', 'Assets'].map(t => ['Title', 'What', 'Now', 'First', 'Detail', 'Faq'].every(p => String(cap.ZH['onb' + t + p] || '').trim() && String(cap.EN['onb' + t + p] || '').trim())),
  formulas: ['coefficients', 'reynolds', 'addedMass', 'residuals'].map(id => [id, cap.HELP_ENTRIES[id].zh.formula || '']),
  titleZh: cap.ZH.title, titleEn: cap.EN.title,
};
process.stdout.write(JSON.stringify(out));
"""
    with tempfile.TemporaryDirectory(dir=str(QA_SCRATCH)) as td:
        prog = Path(td) / "registry_check.cjs"
        prog.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(prog), str(CLIENT)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stderr[-1500:]
    out = json.loads(proc.stdout)
    assert out["bad"] == [], out["bad"][:10]
    assert out["parity"] is True and out["zhKeys"] == out["enKeys"] and out["zhKeys"] > 500
    assert out["undefinedRefs"] == [], out["undefinedRefs"]
    assert out["onbZhKeys"] == out["onbEnKeys"] and len(out["onbZhKeys"]) >= 40, out["onbZhKeys"]
    assert out["onbEmptyZh"] == [] and out["onbEmptyEn"] == [], (out["onbEmptyZh"], out["onbEmptyEn"])
    assert out["onbRefsMissing"] == [], out["onbRefsMissing"]
    assert all(out["onbTabs"]), out["onbTabs"]
    assert out["helpCount"] >= 30
    assert set(REQUIRED_GENERIC_HELP_IDS) <= set(out["helpIds"]), set(REQUIRED_GENERIC_HELP_IDS) - set(out["helpIds"])
    assert not (set(LEGACY_HELP_IDS) & set(out["helpIds"]))
    assert out["titleZh"] == "CFD 可复现验证工作台"
    assert out["titleEn"] == "CFD Reproducible Verification Workbench"
    formulas = dict(out["formulas"])
    assert "C_D" in formulas["coefficients"] and "C_L" in formulas["coefficients"]
    assert "Re=" in formulas["reynolds"] and "lambda" in formulas["addedMass"]
    alt_re = out["altRe"]
    assert alt_re["leftZh"] and alt_re["rightZh"] and alt_re["genericEn"] and alt_re["altGraph"], alt_re
    assert alt_re["helpLockZh"] and alt_re["lockHelpEn"] and alt_re["lockedHelpEn"], alt_re
    assert alt_re["ordinary"] == [], alt_re["ordinary"]



def test_public_generic_alt_predicate_node():
    assert NODE, "node required"
    src = CLIENT.read_text(encoding="utf-8")
    m = re.search(r"const isAltKey = .*?;", src)
    assert m, "isAltKey predicate missing"
    program = "\n".join([
        m.group(0),
        "const mk = (o) => Object.assign({ key: '', getModifierState: () => false }, o);",
        "const truthy = [",
        "  { code: 'AltLeft', key: 'Alt' },",
        "  { code: 'AltRight', key: 'Alt' },",
        "  { code: 'AltGraph', key: 'AltGraph' },",
        "  { code: null, key: 'AltGraph', getModifierState: (k) => k === 'AltGraph' },",
        "  { code: undefined, key: 'Alt', getModifierState: () => false },",
        "  { code: '', key: 'Alt' },",
        "];",
        "const falsy = [null, { code: 'KeyA', key: 'a' }, { code: 'KeyA', key: 'A', altKey: true }, { code: null, key: 'Control', getModifierState: () => false }];",
        "process.stdout.write(JSON.stringify({ truthy: truthy.map(e => isAltKey(mk(e))), falsy: falsy.map(e => isAltKey(e)) }));",
    ])
    with tempfile.TemporaryDirectory(dir=str(QA_SCRATCH)) as td:
        prog = Path(td) / "alt_predicate_check.cjs"
        prog.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(prog)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stderr[-1500:]
    out = json.loads(proc.stdout)
    assert out["truthy"] == [True, True, True, True, True, True], out
    assert out["falsy"] == [False, False, False, False], out


def test_public_field_watch_node_helpers():
    src = CLIENT.read_text(encoding="utf-8")
    fns = "\n".join(_extract_js_function(src, n) for n in
                    ("toSup", "fmtSci", "toNum", "fieldHistorySeries", "FieldHistoryChart", "FieldWatchPanel"))
    sup = re.search(r"const SUPERSCRIPT = \{.*?\};", src, re.S).group(0)
    T = {
        "detailFieldsTitle": "实时流场探针（关注量，仅真实采样）",
        "detailFieldsUnavailable": "未配置流场探针，或还没有探针数据",
        "detailFieldsWaiting": "等待按步采样的探针数据；不画占位曲线。",
        "detailFieldsWaitingMore": "等待更多探针采样点（已有 {n} 点；单点不画曲线）",
        "detailFieldsNote": "仅画真实采样", "detailFieldsXTime": "物理时间 t (s)",
        "detailFieldsXIter": "迭代步", "detailFieldsLatest": "最新", "detailFieldsSource": "来源",
        "detailFieldsSamples": "采样点", "detailFieldsErrors": "采样失败 {n} 次：失败或缺失值只记录错误，不用 0 补齐。",
        "detailFieldsProbe": "探针", "detailFieldsVariable": "变量", "detailFieldsAll": "全部",
    }
    fields = {
        "available": True, "source": "events",
        "probes": [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0}, {"name": "near", "x": 0.5, "y": 0.0, "z": 0.0}],
        "variables": ["pressure", "velocity-magnitude"],
        "units": {"pressure": "Pa", "velocity-magnitude": "m/s"},
        "latest": {"wake": {"pressure": {"value": 103.5, "step": 3, "time_s": 0.15, "unit": "Pa"}}},
        "series": {
            "wake": {"pressure": [{"i": 1, "t": 0.05, "v": 101.0}, {"i": 2, "t": 0.10, "v": 102.0}, {"i": 3, "t": 0.15, "v": 103.5}],
                     "velocity-magnitude": [{"i": 1, "t": 0.05, "v": 5.0}, {"i": 2, "t": 0.10, "v": 5.5}, {"i": 3, "t": 0.15, "v": 6.0}]},
            "near": {"pressure": [{"i": 1, "t": 0.05, "v": 100.0}, {"i": 2, "t": 0.10, "v": 100.5}, {"i": 3, "t": 0.15, "v": 101.0}],
                     "velocity-magnitude": [{"i": 1, "t": 0.05, "v": 1.0}, {"i": 2, "t": 0.10, "v": 1.25}, {"i": 3, "t": 0.15, "v": 1.5}]},
        },
        "errors": [{"error": "vorticity field unavailable", "step": 2}], "sample_count": 12,
    }
    program = "\n".join([
        "const h = (type, props, ...children) => { const p = props || {}; if (typeof type === 'function') return type(Object.assign({}, p, { children })); return { type, props: p, children }; };",
        "const React = { Fragment: 'Fragment', useState: (init) => [globalThis.__hookInit !== undefined ? globalThis.__hookInit.shift() : init, () => {}] };",
        "globalThis.__hookInit = undefined;",
        "const T = " + json.dumps(T, ensure_ascii=False) + ";",
        sup, fns,
        "const fields = " + json.dumps(fields, ensure_ascii=False) + ";",
        "const walk = (node, out = []) => { if (node == null) return out; if (Array.isArray(node)) { node.forEach(n => walk(n, out)); return out; } if (typeof node === 'object') { out.push(node); walk(node.children, out); } return out; };",
        "const norm = fieldHistorySeries(fields);",
        "const chart = FieldHistoryChart({ T, fields, running: false });",
        "const polys = walk(chart).filter(n => n.type === 'polyline');",
        "const empty = FieldHistoryChart({ T, fields: { available: false, series: {} }, running: false });",
        "const panel = FieldWatchPanel({ T, fields, running: true });",
        "const pnodes = walk(panel);",
        "process.stdout.write(JSON.stringify({ panels: norm.panels.length, probes: norm.probes, variables: norm.variables, errors: norm.errors.length, polys: polys.length, pts: polys.map(p => String(p.props.points).trim().split(/\\s+/).length), emptySvg: walk(empty).filter(n => n.type === 'svg').length, chips: pnodes.filter(n => n.props && n.props.className === 'cfdwb-field-chip').length, errorsText: pnodes.filter(n => n.props && n.props.className === 'cfdwb-field-errors').map(n => (n.children || []).join('')).join('|') }));",
    ])
    with tempfile.TemporaryDirectory(dir=str(QA_SCRATCH)) as td:
        prog = Path(td) / "field_watch_check.cjs"
        prog.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(prog)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stderr[-1500:]
    out = json.loads(proc.stdout)
    assert out["panels"] == 4 and out["probes"] == ["wake", "near"]
    assert out["variables"] == ["pressure", "velocity-magnitude"] and out["errors"] == 1
    assert out["polys"] == 4 and all(n == 3 for n in out["pts"])
    assert out["emptySvg"] == 0 and out["chips"] == 4
    assert "采样失败 1 次" in out["errorsText"]


# ---------------------------------------------------------------------------
# 2. Isolated headless-Edge scenario (synthetic loopback API only)
# ---------------------------------------------------------------------------
_HARNESS_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>public workbench QA</title><link rel="icon" href="data:,">
<style>html,body{margin:0;padding:0;width:100%;min-height:100%;background:#F3F5FB}#root{width:100%;min-height:100vh}#root>div{height:auto!important;overflow:visible!important;min-height:100vh}</style>
</head>
<body><div id="root"></div>
<script src="/react.production.min.js"></script>
<script src="/react-dom.production.min.js"></script>
<script>
(function () {
  var params = new URLSearchParams(location.search);
  var hostLang = params.get('host') || params.get('lang') || 'zh-CN';
  var QA_FLAGS = { emptyBatches: params.get('emptyBatches') === '1' };
  document.documentElement.lang = hostLang;
  var localeSubs = [];
  var localeState = { active: hostLang };
  window.__QA_SET_HOST_LANG__ = function (v) {
    if (v) localeState.active = String(v);
    document.documentElement.lang = localeState.active;
    localeSubs.slice().forEach(function (cb) { try { cb(); } catch (e) {} });
  };
  var NOW = new Date().toISOString();
  var samples = [
    { i: 1, values: { CD: 0.300, CL: 0.100, Fx: 1.10, Fy: 0.30, time_s: 0.1 } },
    { i: 2, values: { CD: 0.310, CL: 0.110, Fx: 1.20, Fy: 0.32, time_s: 0.2 } },
    { i: 3, values: { CD: 0.315, CL: 0.112, Fx: 1.22, Fy: 0.33, time_s: 0.3 } }
  ];
  var fieldSeries = {};
  [['wake', 100.0, 50.0], ['near', 101.0, 51.0]].forEach(function (pair) {
    fieldSeries[pair[0]] = {
      pressure: [1, 2, 3].map(function (k) { return { i: k, t: k * 0.05, v: pair[1] + k }; }),
      'velocity-magnitude': [1, 2, 3].map(function (k) { return { i: k, t: k * 0.05, v: pair[2] + k * 0.5 }; })
    };
  });
  var metrics = {
    residuals: { available: true, source: 'events', samples: { continuity: [{ i: 1, v: 0.1 }, { i: 2, v: 0.05 }, { i: 3, v: 0.02 }], x_velocity: [{ i: 1, v: 1e-3 }, { i: 2, v: 5e-4 }, { i: 3, v: 2e-4 }] } },
    forces: { available: true, source: 'events', samples: samples, net: { CD: 0.315, CL: 0.112, Fx: 1.22, Fy: 0.33, net_total: { x: 1.22, y: 0.33, z: 0 }, forces_complete: true } },
    moments: { available: true, source: 'events', samples: samples, net: { x: 0.01, y: 0.02, z: 0.03, moments_complete: true } },
    fields: {
      available: true, source: 'events',
      probes: [{ name: 'wake', x: 2.0, y: 0.0, z: 0.0 }, { name: 'near', x: 0.5, y: 0.0, z: 0.0 }],
      variables: ['pressure', 'velocity-magnitude'],
      units: { pressure: 'Pa', 'velocity-magnitude': 'm/s' },
      latest: { wake: { pressure: { value: 103.0, step: 3, time_s: 0.15, unit: 'Pa' } }, near: { pressure: { value: 104.0, step: 3, time_s: 0.15, unit: 'Pa' } } },
      series: fieldSeries, errors: [], sample_count: 12
    }
  };
  var focus = { configured: false, source: 'default', metrics: [
    { id: 'continuity', label: '连续性残差', unit: '1', category: 'residual', available: true, value: 0.02, stage_label: '第 3 步实时', source_stage: 'live_step' },
    { id: 'net_force_x', label: '净总力 X', unit: 'N', category: 'force', available: true, value: 1.22, stage_label: '第 3 步实时', source_stage: 'live_step' }
  ] };
  var job = {
    job_id: 'qa_run_1', study_title: '悬停帮助验证示例', case_label: '示例工况', case_id: 'qa_case',
    status: 'running', display_state: 'running', route: 'B', goal_summary: '只用于界面帮助验证的示例任务',
    created_at: NOW, updated_at: NOW, started_at: NOW, iterations_completed: 3, iterations_budget: 10,
    outcome: { grade: 'not_assessed', verification_level: 'LIVE', convergence_claimed: false },
    heartbeat: { state: 'fresh', age_s: 2, at: NOW }, stage: { id: 'iterate', status: 'running' },
    progress: { kind: 'determinate', current: 3, target: 10, case_progress: { total: 1, completed: 0, running: 1, pending: 0, failed: 0 } },
    metrics: metrics, focus: focus,
    mesh: { label: 'QA 示例网格' }, plan: { goal: '界面帮助验证', mesh: { label: 'QA 示例网格', cells: 1234 }, budget: { iterations_per_case: 10 }, cases: { count: 1 } },
    stages: [
      { id: 'plan', status: 'done', duration_s: 0.2 },
      { id: 'approval', status: 'done', duration_s: 0.1 },
      { id: 'launch', status: 'done', duration_s: 1.0 },
      { id: 'mesh_preflight', status: 'done', duration_s: 0.4 },
      { id: 'setup', status: 'done', duration_s: 0.3 },
      { id: 'initialize', status: 'done', duration_s: 0.2 },
      { id: 'iterate', status: 'running', started_at: NOW, progress: { kind: 'determinate', current: 3, target: 10 },
        message: 'PRIVATE_STAGE_MARKER', technical_ops: ['PRIVATE_OP_MARKER'] }
    ],
    artifacts: [{ id: 'result', label: '结果摘要', kind: 'result', status: 'pending' }],
    artifacts_summary: { ready: 0, pending: 1, failed: 0 },
    cleanup: { status: 'pending', cleanup_ok: null, residue_count: 0, note: 'see E:/qa_private/cleanup.log' },
    report: { status: 'not_requested' }, postprocess: { status: 'not_run' },
    log_tail: { lines: ['log at E:/qa_private/run.log PRIVATE_LOG_MARKER'], truncated: false },
    warnings_count: 0, warnings: []
  };
  function fixture(path) {
    if (path.indexOf('/api/batches') === 0) return { ok: true, read_only: true, schema_version: 'cfdautopipe.batch_progress.v1', total: QA_FLAGS.emptyBatches ? 0 : 2, batches: QA_FLAGS.emptyBatches ? [] : [
      { batch_id: 'batch-qa-1', status: 'running', total: 3, completed: 1, failed: 0, skipped: 0, pending_approval: 0, progress_pct: 33.3,
        current: { case_index: 2, case_id: 'case2', name: '示例工况 2', status: 'running' }, updated_at: NOW, degraded: false },
      { batch_id: 'batch-qa-2', status: 'planned', total: 2, completed: 0, failed: 0, skipped: 0, pending_approval: 2, progress_pct: 0,
        current: null, updated_at: NOW, degraded: false }] };
    if (path.indexOf('/api/jobs/') === 0) return { ok: true, job: job };
    if (path.indexOf('/api/jobs') === 0) return { ok: true, jobs: [job], reporting: { enabled: true, live_progress: true }, next_cursor: null };
    if (path.indexOf('/api/overview') === 0) return { ok: true, time: NOW,
      data_root: 'E:/qa_private/data', api_root: 'E:/qa_private/repo',
      environment: [{ version: '2025 R1', root: 'E:/qa_private/ansys', workbench: null, fluent: null }],
      knowledge: { verified_sources: 1, sources: 1, verified_evidence: 1, evidence: 1, topics: ['PRIVATE_TOPIC_MARKER'] },
      storage: [{ drive: 'C:', free_gb: 100, total_gb: 200 }],
      runs: { ok: true, total: 1, runs: [{ time: '2026-01-01 00:00', name: 'PRIVATE_RECORD_MARKER', message: 'private record message', success: true, CD: 0.315, CL: 0.112, iterations: 3 }] } };
    if (path.indexOf('/api/examples') === 0) return { ok: true, examples: [{ path: 'examples/workbench_preflight_demo.yaml', preflight_ok: true }] };
    if (path.indexOf('/api/artifacts') === 0) return { ok: true, total_groups: 2, shown: 2,
      totals: { project_runs: 1, output_dirs: 1 }, roots: [{ root: 'E:/qa_private' }],
      recent: [{ id: 'qa_artifact_1', path: 'qa/public_demo_result', modified: '2026-01-01 00:00', status: 'done',
        file_counts: { mesh_or_solution: 1, validation: 1 },
        files: [{ name: 'summary.json', kind: 'validation', size_bytes: 123 }],
        metrics: { CD: 0.315, CL: 0.112, iterations: 3, units: '1', private_flag: true, private_metric: 'private_value' } },
        { id: 'qa_artifact_2', path: 'E:/qa_private/runs/secret_run', modified: 'not-a-path', status: 'private_status',
          file_counts: { validation: 1 }, files: [{ name: 'E:/qa_private/secret_summary.json', kind: 'validation', size_bytes: 45 }],
          metrics: { CD: 0.5, private_ignored: 'private_value2' } }] };
    if (path.indexOf('/api/research') === 0) return { ok: true, schema_version: 'cfdautopipe.research_catalog.v1', read_only: true, catalog_source: 'builtin', overlay_present: false, count: 1, warnings: [],
      entries: [{ id: 'qa_public_study', title: { zh: '公开示例研究', en: 'Public example study' }, study_id: 'qa_public_study',
        category: 'example', category_label: { zh: '示例', en: 'Example' }, solver: 'fluent', status: 'diagnostic_fixture',
        status_label: { zh: '仅诊断示例', en: 'Diagnostic example' }, validation_grade: 'diagnostic_only',
        grade_label: { zh: '仅诊断', en: 'Diagnostic only' },
        summary: { zh: '仅用于隔离界面验证的公开安全研究条目，不代表真实算例。', en: 'Public-safe research entry for isolated UI QA only; it is not a real case.' },
        limitations: [{ zh: '仅用于界面帮助验证；非验证级，不能作签收依据。', en: 'UI help verification only; not validation-grade and not a sign-off basis.' }],
        linked_job_ids: ['qa_run_1', 'qa_public_missing'], linked_jobs: [{ job_id: 'qa_run_1', available: true }, { job_id: 'qa_public_missing', available: false }], evidence_dates: ['2027-01-01'],
        report_links: [{ name: 'docs/public_demo_note.md', label: { zh: '公开安全报告索引', en: 'Public-safe report index' }, kind: 'report', date: '2027-01-01', description: { zh: '只读相对路径元数据', en: 'Read-only relative-path metadata' }, available: true }],
        field_slice_coverage: { status: 'not_recorded', status_label: { zh: '未记录', en: 'Not recorded' }, sampled_job_ids: [], note: { zh: '公开目录不记录私有场切片。', en: 'Private field slices are not recorded in the public catalog.' } },
        artifacts: [] }],
      assets: [{ entry_id: 'qa_public_study', study_id: 'qa_public_study', name: 'docs/public_demo_note.md', kind: 'report', date: '2027-01-01', description: { zh: '公开安全报告索引', en: 'Public-safe report index' }, label: { zh: '公开安全报告索引', en: 'Public-safe report index' }, available: true }] };
    if (path === '/api/knowledge/maps') return { ok: true, maps: [
      { id: 'public_demo', short_title: '公开示例地图', node_count: 1, edge_count: 0, available: true },
      { id: 'private_demo', short_title: 'PRIVATE_MAP_MARKER', node_count: 5, edge_count: 5, available: true }] };
    if (path === '/api/knowledge/maps/public_demo') return { ok: true, title: '公开示例地图', nodes: [
      { id: 'n1', label: '公开节点', kind: 'concept', kind_label: '概念', status: 'documented', status_label: '已记录',
        summary: 'see E:/qa_private/doc.md', source_paths: ['E:/qa_private/doc.md', 'knowledge/problems/demo.md', 'docs/private/secret.md'] }], edges: [] };
    if (path.indexOf('/api/knowledge/maps/') === 0) return { ok: false, message: 'non-public map must not be requested' };
    if (path.indexOf('/api/knowledge') === 0) return { ok: true, results: [], aliases_applied: [] };
    if (path.indexOf('/api/preflight') === 0) return { ok: true, path: '', errors: [], warnings: [] };
    if (path.indexOf('/api/health') === 0) return { ok: true };
    return { ok: false, message: 'unexpected fixture endpoint: ' + path };
  }
  window.__QA_REQUESTS__ = [];
  window.fetch = function (url, options) {
    var u = String(url);
    var path = u.replace(/^https?:\/\/[^/]+/, '');
    window.__QA_REQUESTS__.push({ method: (options && options.method) || 'GET', path: path });
    return Promise.resolve(new Response(JSON.stringify(fixture(path)), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  };
  var registrations = {};
  var mainComponent = null;
  window.__ModuleLoader__ = {
    load: function (mod) {
      registrations[mod.id] = mod.factory(function (name) {
        if (name === 'react') return window.React;
        throw new Error('unsupported module ' + name);
      });
    }
  };
  var script = document.createElement('script');
  script.src = '/client.js?t=' + Date.now();
  script.onload = function () {
    var mod = registrations['@local/cfd-workbench'];
    var ctx = {
      get: function (name) {
        if (name === 'locale') return { getLocale: function () { return localeState; }, subscribe: function (cb) { localeSubs.push(cb); return function () { var i = localeSubs.indexOf(cb); if (i >= 0) localeSubs.splice(i, 1); }; } };
        return undefined;
      },
      slots: {
        inject: function (key, cb) { return cb(); },
        register: function (def, component) { if (def.name === 'main') mainComponent = component; return function () {}; }
      }
    };
    mod.apply(ctx);
    ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(mainComponent));
  };
  document.body.appendChild(script);
})();
</script></body></html>
"""


def test_public_starccm_metrics_and_solver_helpers_node():
    assert NODE, "node required"
    src = CLIENT.read_text(encoding="utf-8")
    names = ("toNum", "eqKeyFor", "eqLabel", "residualKeysOf", "residualInfoFor",
             "forceHistorySeries", "jobSolverOf", "solverDisplayName", "isTestNoiseJob")
    api_src = "\n".join(_extract_js_function(src, n) for n in names)
    T = {
        "resContinuity": "连续性", "resEnergy": "能量", "resXvel": "X 向速度",
        "resYvel": "Y 向速度", "resZvel": "Z 向速度", "resNut": "湍流黏性",
        "resTke": "湍动能 Tke", "resSdr": "比耗散率 Sdr",
        "resK": "k（湍流动能）", "resEpsilon": "epsilon（湍流耗散率）",
    }
    program = "\n".join([
        api_src,
        "const T = " + json.dumps(T, ensure_ascii=False) + ";",
        "const residuals = {available: true, samples: {",
        "  Continuity: [{i: 1, v: 0.1}, {i: 2, v: 0.05}],",
        "  'X-momentum': [{i: 1, v: 0.2}, {i: 2, v: 0.1}],",
        "  'Y-momentum': [{i: 1, v: 0.3}, {i: 2, v: 0.15}],",
        "  'Z-momentum': [{i: 1, v: 0.4}, {i: 2, v: 0.2}],",
        "  Tke: [{i: 1, v: 0.5}, {i: 2, v: 0.25}],",
        "  Sdr: [{i: 1, v: 0.6}, {i: 2, v: 0.3}],",
        "  k: [{i: 1, v: 0.031}, {i: 2, v: 0.016}],",
        "  epsilon: [{i: 1, v: 0.0071}, {i: 2, v: 0.0036}]",
        "}, latest: {Continuity: 0.05, 'X-momentum': 0.1, 'Y-momentum': 0.15, 'Z-momentum': 0.2, Tke: 0.25, Sdr: 0.3, k: 0.016, epsilon: 0.0036}};",
        "const keys = residualKeysOf(residuals);",
        "const infos = keys.map(k => residualInfoFor(residuals, k));",
        "const labels = infos.map(x => eqLabel(T, x.eq));",
        "const forces = {available: true, samples: [",
        "  {i: 25, values: {Fx: 0.0023, Fy: 0.000028, Fz: -0.00002, CD: 0.4997, CL: 0.0060}},",
        "  {i: 50, values: {Fx: 0.0024, Fy: 0.00013, Fz: -0.00004, CD: 0.5308, CL: 0.027}}",
        "], net: {Fx: 0.0024, Fy: 0.00013, CD: 0.5308, CL: 0.027}};",
        "const fh = forceHistorySeries(forces);",
        "const out = {keys, labels, values: infos.map(x => x.value),",
        "  panels: fh.panels.map(p => [p.key, p.pts.length, p.pts[0].v]),",
        "  forcePanels: fh.forcePanels.map(p => [p.key, p.pts.length, p.pts[0].v]),",
        "  coefPanels: fh.coefPanels.map(p => p.key), count: fh.count, hasTime: fh.hasTime,",
        "  solvers: [jobSolverOf({solver: 'STAR-CCM+'}), jobSolverOf({owner_label: 'starccm_sphere_e2e.py'}),",
        "    jobSolverOf({study_id: 'starccm_cylinder_3d'}), jobSolverOf({case_id: 'starccm_sphere_sst'}),",
        "    jobSolverOf({study_id: 'bull2013_bfs_2d', owner_label: 'run_bfs_fluent.py'}),",
        "    jobSolverOf({study_id: 'rae2822_2d', owner_label: 'run_rae2822_sa.py'}), jobSolverOf({}),",
        "    jobSolverOf({solver: 'fluent', owner_label: 'starccm_should_not_override_explicit_fluent'})],",
        "  noise: [isTestNoiseJob({owner_label: 'test.smoke'}), isTestNoiseJob({study_id: 'b1_trial1_smoke5_final2'}),",
        "    isTestNoiseJob({study_id: 'bull2013_bfs_2d'}), isTestNoiseJob({study_id: 'rae2822_2d'}),",
        "    isTestNoiseJob({study_id: 'naca0012_2d', case_id: 'naca0012_2d_sst_alpha10_live_ui_smoke'}),",
        "    isTestNoiseJob({owner_label: 'qa'})]};",
        "process.stdout.write(JSON.stringify(out));",
    ])
    with tempfile.TemporaryDirectory(dir=str(QA_SCRATCH)) as td:
        prog = Path(td) / "starccm_metrics_check.cjs"
        prog.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(prog)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stderr[-1500:]
    out = json.loads(proc.stdout)
    assert out["keys"] == ["continuity", "xvel", "yvel", "zvel", "tke", "sdr", "k", "epsilon"], out
    assert "other" not in out["keys"]
    assert len(set(out["labels"])) == 8, out["labels"]
    assert out["labels"][0] == "连续性"
    for label, raw in zip(out["labels"][1:4], ("X-momentum", "Y-momentum", "Z-momentum")):
        assert raw in label, (raw, label)
    assert "Tke" in out["labels"][4] and "Sdr" in out["labels"][5], out["labels"]
    assert out["labels"][6] == "k（湍流动能）" and out["labels"][7] == "epsilon（湍流耗散率）", out["labels"]
    assert all(abs(a - b) < 1e-12 for a, b in zip(out["values"], [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.016, 0.0036])), out["values"]
    assert out["panels"] == [["CD", 2, 0.4997], ["CL", 2, 0.006]], out["panels"]
    assert out["forcePanels"] == [["Fx", 2, 0.0023], ["Fy", 2, 0.000028]], out["forcePanels"]
    assert out["coefPanels"] == ["CD", "CL"] and out["count"] == 2 and out["hasTime"] is False, out
    assert out["solvers"] == ["starccm", "starccm", "starccm", "starccm", "fluent", "fluent", "fluent", "fluent"], out["solvers"]
    assert out["noise"] == [True, True, False, False, False, False], out["noise"]


def test_public_job_titles_three_part_known_english_and_unknown_fallback_node():
    assert NODE, "node required"
    src = CLIENT.read_text(encoding="utf-8")
    names = ("toNum", "isZhDict", "titleClean", "titleDedupe", "titleProblemFor",
             "titleIterText", "titleDetailFor", "jobTitleParts", "jobDisplayTitle")
    api_src = "\n".join(_extract_js_function(src, n) for n in names)
    jobs = [
        {"study_id": "bull2013_bfs_2d",
         "study_title": "Bull 2013 Ch.4 2D BFS Re=132000 - standard k-epsilon + SWF (medium_r3)",
         "case_label": "bull2013_bfs_2d_medium_r3_kepsilon_swf",
         "case_id": "bull2013_bfs_2d_medium_r3_kepsilon_swf", "iterations_completed": 1600},
        {"study_id": "rae2822_2d",
         "study_title": "RAE2822 2D SA continuation — Case10 M=0.729 α=2.31° — sa_case10_floor30_cont1200",
         "case_label": "rae2822_2d_sa_sa_case10_floor30_cont1200", "iterations_completed": 2700},
        {"study_id": "custom_study", "study_title": "My Study — My Study",
         "case_label": "case_a", "iterations_completed": 12},
        {"study_id": "naca0012_2d", "study_title": "二维 NACA 0012 SST k-ω α=10° · live_ui_smoke",
         "case_label": "naca0012_2d_sst_alpha10_live_ui_smoke", "iterations_completed": 500},
        {"study_id": "cylinder2d_re100", "study_title": "cylinder2d_re100_short30",
         "case_label": "cylinder2d_re100_short30", "iterations_completed": 30},
        {"study_id": "starccm_sphere_3d", "study_title": "STAR-CCM+ 2306 外流球体 RANS SST 端到端路径",
         "case_label": "starccm_sphere_sst", "iterations_completed": 1000},
        {"study_id": "starccm_cylinder_3d", "study_title": "STAR-CCM+ 2306 圆柱外流（3D 薄展层流，Re≈100）",
         "case_label": "starccm_cylinder_laminar", "iterations_completed": 200},
        {"title_parts": {"problem": {"zh": "后端问题", "en": "Backend problem"},
                         "project": "proj", "detail": "detail"}},
    ]
    program = "\n".join([
        api_src,
        "const jobs = " + json.dumps(jobs, ensure_ascii=False) + ";",
        "const zh = {tabTasks: '任务与进度'}, en = {tabTasks: 'Tasks'};",
        "const out = {zh: jobs.map(j => jobDisplayTitle(j, zh)), en: jobs.map(j => jobDisplayTitle(j, en))};",
        "process.stdout.write(JSON.stringify(out));",
    ])
    with tempfile.TemporaryDirectory(dir=str(QA_SCRATCH)) as td:
        prog = Path(td) / "job_title_check.cjs"
        prog.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(prog)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, proc.stderr[-1500:]
    out = json.loads(proc.stdout)
    assert out["zh"][0] == "二维后台阶分离流（Re=132,000） · bull2013_bfs_2d · medium_r3 · standard k-epsilon + SWF · 1600 iter", out["zh"][0]
    assert out["en"][0] == "2D backward-facing step separation flow (Re=132,000) · bull2013_bfs_2d · medium_r3 · standard k-epsilon + SWF · 1600 iter", out["en"][0]
    assert out["zh"][1] == "RAE2822 二维跨音速翼型 · rae2822_2d · Case 10 · M=0.729 · α=2.31° · 2700 iter", out["zh"][1]
    assert out["en"][1] == "RAE2822 2D transonic airfoil · rae2822_2d · Case 10 · M=0.729 · α=2.31° · 2700 iter", out["en"][1]
    assert out["zh"][2] == "My Study · custom_study · case_a · 12 iter", out["zh"][2]
    assert out["en"][2] == "My Study · custom_study · case_a · 12 iter", out["en"][2]
    assert out["zh"][3].startswith("NACA 0012 二维翼型 SST · naca0012_2d · "), out["zh"][3]
    assert out["en"][3].startswith("NACA 0012 2D airfoil SST · naca0012_2d · "), out["en"][3]
    assert out["zh"][4].startswith("二维圆柱绕流 Re=100 · cylinder2d_re100 · "), out["zh"][4]
    assert out["en"][4].startswith("2D cylinder flow Re=100 · cylinder2d_re100 · "), out["en"][4]
    assert out["zh"][5].startswith("三维球体外流 · starccm_sphere_3d · "), out["zh"][5]
    assert out["en"][5].startswith("3D sphere external flow · starccm_sphere_3d · "), out["en"][5]
    assert out["zh"][6].startswith("三维圆柱外流 · starccm_cylinder_3d · "), out["zh"][6]
    assert out["en"][6].startswith("3D cylinder external flow · starccm_cylinder_3d · "), out["en"][6]
    assert out["zh"][7] == "后端问题 · proj · detail" and out["en"][7] == "Backend problem · proj · detail", out
    bull = out["zh"][0]
    assert bull.index("二维后台阶分离流") < bull.index("bull2013_bfs_2d") < bull.index("medium_r3"), bull
    assert "Bull 2013 Ch.4" not in bull and "RAE2822 2D SA continuation" not in out["zh"][1]


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_browser_edge_public_workbench_ui():
    assert NODE, "Node.js is required for the isolated browser QA"
    edge = _find_edge()
    react, react_dom = _find_react_assets()
    if not (edge and react and react_dom):
        # The browser harness needs a local Edge binary and a React runtime; a
        # slim source export may omit docs/assets.  Static and Node tests above
        # still run; provide CFDAUTOPIPE_TEST_REACT_DIR to enable it there.
        print("  SKIP headless Edge public workbench test (needs Edge + React runtime):",
              {"edge": edge, "react": bool(react and react_dom)})
        return
    assert DRIVER.is_file(), DRIVER
    before = _sha(CLIENT)

    table = {
        "/": (_HARNESS_HTML.encode("utf-8"), "text/html; charset=utf-8"),
        "/index.html": (_HARNESS_HTML.encode("utf-8"), "text/html; charset=utf-8"),
        "/client.js": (CLIENT.read_bytes(), "text/javascript; charset=utf-8"),
        "/react.production.min.js": (react.read_bytes(), "text/javascript; charset=utf-8"),
        "/react-dom.production.min.js": (react_dom.read_bytes(), "text/javascript; charset=utf-8"),
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A003
            pass

        def do_GET(self):  # noqa: N802
            item = table.get(self.path.split("?")[0])
            if not item:
                self.send_response(404)
                self.end_headers()
                return
            body, ctype = item
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http_port = int(srv.server_address[1])
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    out_json = QA_BROWSER / "public_browser_report.json"
    shots = QA_BROWSER / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    profile = QA_BROWSER / ("edge_profile_%d_%d" % (os.getpid(), int(time.time() * 1000)))
    try:
        try:
            out_json.unlink()
        except FileNotFoundError:
            pass
        env = dict(os.environ)
        env.update({
            "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
            "TEMP": str(QA_BROWSER), "TMP": str(QA_BROWSER), "TMPDIR": str(QA_BROWSER),
            "QA_EDGE": edge, "QA_HTTP_PORT": str(http_port), "QA_CDP_PORT": str(_free_port()),
            "QA_OUT_JSON": str(out_json), "QA_PROFILE_DIR": str(profile), "QA_SHOT_DIR": str(shots),
        })
        t0 = time.time()
        try:
            proc = subprocess.run([NODE, str(DRIVER)], cwd=str(QA_BROWSER), env=env,
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise AssertionError("public workbench browser scenario timed out: %s" % (exc,))
        elapsed = time.time() - t0
        log_path = QA_BROWSER / "public_browser_driver.log"
        log_path.write_text(
            "elapsed=%.2fs returncode=%s\n--- STDOUT ---\n%s\n--- STDERR ---\n%s\n"
            % (elapsed, proc.returncode, proc.stdout or "", proc.stderr or ""), encoding="utf-8")
        assert out_json.is_file(), (
            "public browser driver produced no report; see %s\nSTDERR:%s" % (log_path, (proc.stderr or "")[-2000:]))
        report = json.loads(out_json.read_text(encoding="utf-8"))
        checks = report.get("checks", {})
        failures = report.get("failures", [])
        missing = [n for n in REQUIRED_BROWSER_CHECKS
                   if not (isinstance(checks.get(n), dict) and checks[n].get("ok") is True)]
        page_errors = report.get("pageErrors", [])
        assert proc.returncode == 0 and not failures and not missing and not page_errors, (
            "public workbench browser scenario failed (exit %s, %.2fs, checks_ok=%d/%d): failures=%s missing=%s "
            "pageErrors=%s notes=%s\nlog: %s"
            % (proc.returncode, elapsed,
               sum(1 for c in checks.values() if c.get("ok") is True), len(checks),
               json.dumps(failures, ensure_ascii=False)[:5000], missing,
               json.dumps(page_errors, ensure_ascii=False)[:1200],
               json.dumps(report.get("notes", []), ensure_ascii=False)[:1200], log_path))
        report["elapsed_seconds"] = round(elapsed, 2)
        report["client_sha256_before"] = before
        out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("  ok  headless Edge public workbench: %d checks passed, %d screenshots, %.2fs"
              % (len(checks), len(report.get("screenshots", [])), elapsed))
        assert _sha(CLIENT) == before, "browser test modified the public client"
    finally:
        try:
            srv.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass
        for _ in range(5):
            try:
                shutil.rmtree(profile, ignore_errors=True)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.2)


def _all_tests():
    return [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]


def main():
    started = time.time()
    failures = []
    for fn in _all_tests():
        t0 = time.time()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            failures.append((fn.__name__, exc, traceback.format_exc()))
            print("FAIL %s (%.2fs): %s: %s" % (fn.__name__, time.time() - t0, type(exc).__name__, exc))
        else:
            print("ok   %s (%.2fs)" % (fn.__name__, time.time() - t0))
    elapsed = time.time() - started
    print("\n%d/%d public workbench UI tests passed, %d failed, %.2fs"
          % (len(_all_tests()) - len(failures), len(_all_tests()), len(failures), elapsed))
    for name, _exc, tb in failures:
        print("\n--- %s ---\n%s" % (name, tb))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
