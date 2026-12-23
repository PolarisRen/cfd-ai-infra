import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';

const env = process.env;
const EDGE = env.QA_EDGE;
const HTTP_PORT = Number(env.QA_HTTP_PORT);
const CDP_PORT = Number(env.QA_CDP_PORT);
const OUT_JSON = env.QA_OUT_JSON;
const SHOT_DIR = env.QA_SHOT_DIR;
const PROFILE = env.QA_PROFILE_DIR;
const BASE = 'http://127.0.0.1:' + HTTP_PORT;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const report = { checks: {}, failures: [], pageErrors: [], apiRequests: [], notes: [], screenshots: [] };
let edge = null;
let ws = null;
const pending = new Map();
let seq = 0;

function check(name, cond, detail) {
  report.checks[name] = { ok: !!cond, detail: detail === undefined ? null : detail };
  if (!cond) report.failures.push({ name, detail: detail === undefined ? null : detail });
}
function finish(code) {
  try { fs.writeFileSync(OUT_JSON, JSON.stringify(report, null, 2)); } catch (e) { /* ignore */ }
  try { if (ws) ws.close(); } catch (e) { /* ignore */ }
  try { if (edge) edge.kill(); } catch (e) { /* ignore */ }
  process.exit(code);
}
process.on('uncaughtException', (e) => { report.failures.push({ name: 'uncaught', detail: String(e && e.stack || e) }); finish(1); });
process.on('unhandledRejection', (e) => { report.failures.push({ name: 'unhandledRejection', detail: String(e && e.stack || e) }); finish(1); });

async function connect() {
  let list = null;
  for (let i = 0; i < 150; i++) {
    try {
      const r = await fetch('http://127.0.0.1:' + CDP_PORT + '/json/list');
      list = await r.json();
      if (Array.isArray(list) && list.some((x) => x.type === 'page')) break;
    } catch (e) { /* waiting */ }
    await sleep(100);
  }
  const page = Array.isArray(list) && list.find((x) => x.type === 'page');
  if (!page) throw new Error('no Edge page target on CDP port ' + CDP_PORT);
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id);
      pending.delete(m.id);
      if (m.error) reject(new Error(JSON.stringify(m.error))); else resolve(m.result);
    } else if (m.method === 'Runtime.exceptionThrown') {
      report.pageErrors.push('EXC: ' + ((m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description) || m.params.exceptionDetails.text));
    } else if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') {
      report.pageErrors.push('LOG: ' + m.params.entry.text + ' ' + (m.params.entry.url || ''));
    } else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      report.pageErrors.push('CONSOLE: ' + m.params.args.map((a) => a.value || a.description || '').join(' '));
    } else if (m.method === 'Network.requestWillBeSent') {
      const u = m.params.request.url;
      if (u.indexOf('/api/') >= 0) report.apiRequests.push({ method: m.params.request.method, url: u });
    }
  };
  const sender = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  await sender('Page.enable'); await sender('Runtime.enable'); await sender('Log.enable'); await sender('Network.enable');
  return sender;
}
let send = null;
async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception || r.exceptionDetails));
  return r.result.value;
}
async function waitFor(expr, timeout = 15000) {
  const t = Date.now();
  while (Date.now() - t < timeout) {
    try { const v = await ev(expr); if (v) return v; } catch (e) { /* retry */ }
    await sleep(80);
  }
  throw new Error('timeout waiting for: ' + expr);
}
async function viewport(w, h) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await sleep(120);
}
async function shot(name) {
  try {
    const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    fs.mkdirSync(SHOT_DIR, { recursive: true });
    fs.writeFileSync(path.join(SHOT_DIR, name), Buffer.from(r.data, 'base64'));
    report.screenshots.push(name);
  } catch (e) { report.notes.push('screenshot failed ' + name + ': ' + String(e)); }
}
async function centerOf(selector, noScroll) {
  const r = await ev(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return null; ${noScroll ? '' : "el.scrollIntoView({ block: 'center', inline: 'nearest' });"} const b = el.getBoundingClientRect(); return { x: b.left + b.width / 2, y: b.top + b.height / 2, w: b.width, h: b.height }; })()`);
  if (!r || !(r.w > 0) || !(r.h > 0)) throw new Error('element not visible: ' + selector + ' -> ' + JSON.stringify(r));
  await sleep(60);
  return r;
}
async function hover(selector) {
  const c = await centerOf(selector);
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: Math.round(c.x), y: Math.round(c.y), button: 'none', pointerType: 'mouse' });
  await sleep(140);
  return c;
}
async function moveTo(x, y) {
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: Math.round(x), y: Math.round(y), button: 'none', pointerType: 'mouse' });
  await sleep(120);
}
async function state() {
  return await ev(`(() => {
    const p = document.querySelector('.cfdwb-help');
    if (!p) return null;
    const t = p.querySelector('.cfdwb-help-title');
    const b = p.querySelector('.cfdwb-help-body');
    const s = p.querySelector('.cfdwb-help-state');
    const f = p.querySelector('.cfdwb-help-formula');
    return {
      title: t ? t.innerText : '', body: b ? b.innerText : '', stateText: s ? s.innerText : '',
      current: p.getAttribute('data-help-current'), locked: p.getAttribute('data-help-locked') === 'true',
      cls: p.className, role: p.getAttribute('role'), aria: p.getAttribute('aria-label'),
      overflowY: b ? getComputedStyle(b).overflowY : '', scrollTop: b ? b.scrollTop : 0,
      scrollHeight: b ? b.scrollHeight : 0, clientHeight: b ? b.clientHeight : 0,
      frac: f ? f.querySelectorAll('.cfdwb-math-frac').length : 0,
      sub: f ? f.querySelectorAll('sub').length : 0,
      sup: f ? f.querySelectorAll('sup').length : 0,
      acc: f ? f.querySelectorAll('.cfdwb-math-acc').length : 0,
      formulaText: f ? f.innerText : '', formulaHtml: f ? f.innerHTML : '',
      live: b ? b.getAttribute('aria-live') : null,
      bodyRole: b ? b.getAttribute('role') : null,
    };
  })()`);
}
async function altDown() {
  await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'Alt', code: 'AltRight', windowsVirtualKeyCode: 18, nativeVirtualKeyCode: 165, modifiers: 1 });
  await sleep(120);
  let st = await state();
  if (!st || !st.locked) {
    report.notes.push('CDP AltRight rawKeyDown did not lock; using synthetic KeyboardEvent');
    await ev(`window.dispatchEvent(new KeyboardEvent('keydown', { code: 'AltRight', key: 'Alt', altKey: true, cancelable: true, bubbles: true }))`);
    await sleep(120);
    st = await state();
  }
  return st;
}
async function altUp() {
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Alt', code: 'AltRight', windowsVirtualKeyCode: 18, nativeVirtualKeyCode: 165, modifiers: 0 });
  await sleep(120);
  let st = await state();
  if (st && st.locked) {
    await ev(`window.dispatchEvent(new KeyboardEvent('keyup', { code: 'AltRight', key: 'Alt', altKey: false, cancelable: true, bubbles: true }))`);
    await sleep(120);
    st = await state();
  }
  return st;
}

async function run() {
  fs.rmSync(PROFILE, { recursive: true, force: true });
  edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--disable-background-networking', '--disable-component-update', '--disable-sync',
    '--user-data-dir=' + PROFILE, '--remote-debugging-port=' + CDP_PORT, '--remote-debugging-address=127.0.0.1',
    '--window-size=1440,1000', 'about:blank',
  ], { stdio: 'ignore' });
  send = await connect();
  await viewport(1360, 900);
  await send('Page.navigate', { url: BASE + '/index.html?lang=zh-CN#tab=tasks' });
  await waitFor("document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && !!document.querySelector('.cfdwb-help')");
  await waitFor("!!document.querySelector('.cfdwb-run-card') && !!document.querySelector('.cfdwb-focus-box')");
  await sleep(300);

  const init = await state();
  check('panel_exists_with_semantics', !!init && init.role === 'complementary' && !!init.aria && init.live === 'polite' && init.bodyRole === 'region', init);
  check('panel_initial_placeholder_mentions_right_alt', !!init && init.current === '' && /Alt/.test(init.body), init);
  check('panel_overflow_y_auto', !!init && init.overflowY === 'auto', init && init.overflowY);
  await shot('01_initial.png');

  const hTab = await hover('#cfdwb-tab-tasks');
  const s1 = await state();
  check('hover_tab_tasks_updates_help', s1.current === 'progress' && s1.title !== init.title && s1.body.length > 20, { title: s1.title, current: s1.current });
  const hArch = await hover('#cfdwb-tab-archive');
  const s2 = await state();
  check('hover_archive_changes_title_and_content', s2.current === 'archive' && s2.title !== s1.title && s2.body !== s1.body, { title: s2.title, current: s2.current });

  await hover('.cfdwb-brand-name');
  const s3 = await state();
  check('plain_text_without_data_help_gets_fallback', s3.current === 'fallback:text' && s3.title.length >= 2 && s3.title !== s2.title && s3.body.indexOf('CFDAutoPipe') >= 0 && s3.body.length > 20, { title: s3.title, current: s3.current, body: s3.body.slice(0, 220) });

  await hover('.cfdwb-run-card');
  const s4 = await state();
  check('hover_task_card_uses_detailed_entry', s4.current === 'jobCard' && s4.title !== s3.title, { title: s4.title, current: s4.current });
  await hover('.cfdwb-run-card .cfdwb-jobs-pill');
  const s5 = await state();
  check('hover_status_pill_uses_status_entry', s5.current === 'status' && s5.title !== s4.title, { title: s5.title, current: s5.current });

  // Keyboard focus also updates the panel.
  await ev(`(() => { document.getElementById('cfdwb-tab-knowledge').focus(); return true; })()`);
  await sleep(160);
  const sFocus = await state();
  check('focusin_updates_help', sFocus.current === 'evidence', { current: sFocus.current, title: sFocus.title });

  // Open the detail view (real button click) and check formula-bearing entries.
  await ev(`(() => { const b = document.querySelector('.cfdwb-run-card button'); if (b) b.click(); return !!b; })()`);
  await waitFor("!!document.querySelector('.cfdwb-detail-grid') && !!document.querySelector('.cfdwb-trend-card.t-coef')", 12000);
  await sleep(250);
  await waitFor("!!document.querySelector('.cfdwb-field-watch-block')", 8000);
  const fieldsInfo = await ev(`(() => { const blk = document.querySelector('.cfdwb-field-watch-block'); if (!blk) return null; const polys = [...blk.querySelectorAll('.cfdwb-field-chart-box svg polyline')]; return { present: true, polys: polys.length, help: !!blk.querySelector('[data-help="fieldWatch"]'), text: blk.textContent.replace(/\\s+/g, ' ').trim().slice(0, 500) }; })()`);
  check('field_watch_real_samples_rendered', !!fieldsInfo && fieldsInfo.present && fieldsInfo.polys >= 4 && fieldsInfo.help && /wake/.test(fieldsInfo.text) && /pressure/.test(fieldsInfo.text), fieldsInfo);
  const detailPrivacy = await ev(`(() => { const root = document.querySelector('.cfdwb-jobs-shell'); const txt = root ? (root.textContent || '') : ''; const badMarkers = ['PRIVATE_LOG_MARKER', 'PRIVATE_OP_MARKER', 'PRIVATE_STAGE_MARKER', 'qa_private']; return { bad: badMarkers.filter(x => txt.indexOf(x) >= 0), hasLog: !!document.querySelector('.cfdwb-jobs-log') }; })()`);
  check('job_detail_hides_raw_logs_ops_and_paths', detailPrivacy && detailPrivacy.bad.length === 0 && detailPrivacy.hasLog === false, detailPrivacy);
  await hover('.cfdwb-trend-card.t-coef');
  const f1 = await state();
  check('hover_coefficient_card_shows_cd_cl_formula', f1.current === 'coefficients' && f1.frac >= 2 && f1.sub >= 2 && /CD/.test(f1.formulaText) && /ρ/.test(f1.formulaText) && /μ/.test(f1.body), { title: f1.title, current: f1.current, frac: f1.frac, sub: f1.sub, formula: f1.formulaText.slice(0, 160) });
  check('formula_uses_no_raw_html_or_latex_commands', f1.formulaHtml.indexOf('\\frac') < 0 && f1.formulaHtml.indexOf('<img') < 0 && f1.formulaHtml.indexOf('&lt;') < 0, f1.formulaHtml.slice(0, 200));
  await shot('02_formula_coefficients.png');

  await hover('.cfdwb-res-chart-box[data-help="residuals"]');
  const f2 = await state();
  check('hover_residual_chart_shows_residual_formula', f2.current === 'residuals' && f2.sub >= 2 && /‖/.test(f2.formulaText) && /R/.test(f2.formulaText), { title: f2.title, current: f2.current, sub: f2.sub, formula: f2.formulaText });

  // Unlocked hovering over the panel body must not replace the current entry.
  const bodyC = await centerOf('.cfdwb-help-body', true);
  await moveTo(bodyC.x, bodyC.y);
  const f3 = await state();
  check('hover_inside_panel_body_keeps_current_entry', f3.current === 'residuals' && f3.title === f2.title, { current: f3.current, title: f3.title });
  await hover('.cfdwb-help-state');
  const f4 = await state();
  check('explicit_panel_data_help_still_works', f4.current === 'helpLock' && f4.title !== f3.title, { current: f4.current, title: f4.title });

  // Added-mass formula with dot accent (inject a probe element using the real registry key).
  await ev(`(() => { const d = document.createElement('span'); d.id = 'qa-help-probe'; d.setAttribute('data-help', 'addedMass'); d.textContent = 'probe'; d.style.cssText = 'display:inline-block;padding:4px'; const host = document.querySelector('.cfdwb-detail-grid'); if (host) host.appendChild(d); return !!host; })()`);
  await hover('#qa-help-probe');
  const f5 = await state();
  check('added_mass_formula_has_sub_sup_and_dot_accent', f5.current === 'addedMass' && /λ/.test(f5.formulaText) && f5.sub >= 2 && f5.sup >= 2 && f5.acc >= 1 && /L3/.test(f5.formulaText.replace(/\s+/g, '')), { title: f5.title, current: f5.current, sub: f5.sub, sup: f5.sup, acc: f5.acc, formula: f5.formulaText });
  await ev(`(() => { const p = document.getElementById('qa-help-probe'); if (p) p.remove(); return true; })()`);

  // Keyboard preventDefault check (synthetic, cancelable) and normal keys untouched.
  const keyProbe = await ev(`(() => { const e = new KeyboardEvent('keydown', { code: 'AltRight', key: 'Alt', altKey: true, cancelable: true, bubbles: true }); window.dispatchEvent(e); const prevented = e.defaultPrevented; window.dispatchEvent(new KeyboardEvent('keyup', { code: 'AltRight', key: 'Alt', cancelable: true, bubbles: true })); const a = new KeyboardEvent('keydown', { key: 'a', code: 'KeyA', cancelable: true, bubbles: true }); window.dispatchEvent(a); return { prevented, aPrevented: a.defaultPrevented }; })()`);
  check('alt_right_keydown_is_prevented_normal_key_untouched', keyProbe.prevented === true && keyProbe.aPrevented === false, keyProbe);
  await sleep(120);

  // Lock workflow with a tall formula entry at a shorter viewport so the body scrolls.
  await viewport(1360, 560);
  await hover('.cfdwb-trend-card.t-coef');
  const preLock = await state();
  const locked1 = await altDown();
  check('right_alt_locks_current_entry', locked1.locked === true && locked1.current === 'coefficients' && locked1.title === preLock.title && /Alt/.test(locked1.stateText) && locked1.cls.indexOf('is-locked') >= 0, { locked: locked1.locked, current: locked1.current, stateText: locked1.stateText, cls: locked1.cls });
  const scrollable = locked1.scrollHeight > locked1.clientHeight + 4;
  await hover('#cfdwb-tab-tasks');
  const locked2 = await state();
  check('locked_hover_other_elements_does_not_change_help', locked2.locked === true && locked2.current === 'coefficients' && locked2.title === preLock.title && locked2.body === preLock.body, { current: locked2.current, title: locked2.title });
  await hover('.cfdwb-brand-name');
  const locked3 = await state();
  check('locked_hover_plain_element_does_not_change_help', locked3.current === 'coefficients' && locked3.title === preLock.title, { current: locked3.current });

  // Wheel-scroll inside the help body while locked.
  const bodyC2 = await centerOf('.cfdwb-help-body', true);
  await moveTo(bodyC2.x, bodyC2.y);
  for (let i = 0; i < 4; i++) {
    await send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: Math.round(bodyC2.x), y: Math.round(bodyC2.y), deltaX: 0, deltaY: 180 });
    await sleep(90);
  }
  const scrolled = await state();
  check('locked_panel_body_is_scrollable_by_wheel', scrollable && scrolled.scrollTop > 0 && scrolled.scrollTop <= scrolled.scrollHeight, { scrollable, scrollTop: scrolled.scrollTop, scrollHeight: scrolled.scrollHeight, clientHeight: scrolled.clientHeight, overflowY: scrolled.overflowY });
  check('scrolling_does_not_change_locked_help', scrolled.current === 'coefficients' && scrolled.title === preLock.title && scrolled.locked === true, { current: scrolled.current, title: scrolled.title });
  await shot('03_locked_scrolled.png');

  const unlocked = await altUp();
  check('releasing_right_alt_unlocks', unlocked.locked === false && unlocked.current === 'coefficients' && unlocked.cls.indexOf('is-locked') < 0, { locked: unlocked.locked, current: unlocked.current, stateText: unlocked.stateText });
  await hover('.cfdwb-brand-name');
  const afterUnlock = await state();
  check('hover_tracking_resumes_after_unlock', afterUnlock.current === 'fallback:text' && afterUnlock.title !== preLock.title, { current: afterUnlock.current, title: afterUnlock.title });

  // Window blur clears the lock.
  await hover('.cfdwb-verdict');
  const preBlur = await state();
  const lockedB = await altDown();
  await ev(`window.dispatchEvent(new Event('blur'))`);
  await sleep(140);
  const blurred = await state();
  check('window_blur_clears_lock', lockedB.locked === true && blurred.locked === false && blurred.current === preBlur.current && blurred.cls.indexOf('is-locked') < 0, { before: lockedB.locked, after: blurred.locked, current: blurred.current });
  await hover('#cfdwb-tab-archive');
  const postBlur = await state();
  check('hover_updates_after_blur_unlock', postBlur.current === 'archive', { current: postBlur.current });
  await viewport(1360, 900);

  // Collapse toggle.
  await ev(`(() => { const b = document.querySelector('.cfdwb-help-toggle'); if (b) b.click(); return !!b; })()`);
  await sleep(140);
  const collapsed = await ev(`(() => { const p = document.querySelector('.cfdwb-help'); const b = p.querySelector('.cfdwb-help-body'); const t = p.querySelector('.cfdwb-help-toggle'); return { cls: p.className, display: getComputedStyle(b).display, expanded: t.getAttribute('aria-expanded'), controls: t.getAttribute('aria-controls') }; })()`);
  check('panel_can_collapse_and_expand', collapsed.cls.indexOf('is-collapsed') >= 0 && collapsed.display === 'none' && collapsed.expanded === 'false' && collapsed.controls === 'cfdwb-help-body', collapsed);
  await ev(`(() => { document.querySelector('.cfdwb-help-toggle').click(); return true; })()`);
  await sleep(120);
  const expanded = await ev(`(() => { const p = document.querySelector('.cfdwb-help'); return { cls: p.className, display: getComputedStyle(p.querySelector('.cfdwb-help-body')).display, expanded: p.querySelector('.cfdwb-help-toggle').getAttribute('aria-expanded') }; })()`);
  check('panel_expands_again', expanded.cls.indexOf('is-collapsed') < 0 && expanded.display !== 'none' && expanded.expanded === 'true', expanded);

  // Dark theme switches help panel colours with tokens.
  const lightBg = await ev(`getComputedStyle(document.querySelector('.cfdwb-help')).backgroundColor`);
  await ev(`(() => { document.getElementById('cfdwb-appearance-dark').click(); return true; })()`);
  await sleep(160);
  const dark = await ev(`(() => ({ theme: document.querySelector('.cfdwb-root').getAttribute('data-cfd-theme'), bg: getComputedStyle(document.querySelector('.cfdwb-help')).backgroundColor, ink: getComputedStyle(document.querySelector('.cfdwb-help-title')).color }))()`);
  check('dark_theme_recolors_help_panel', dark.theme === 'dark' && dark.bg !== lightBg, { lightBg, dark });
  await shot('04_dark_help.png');
  await ev(`(() => { document.getElementById('cfdwb-appearance-light').click(); return true; })()`);
  await sleep(120);

  // Mobile 390 layout: no horizontal overflow, panel below content, collapsible, scrollable.
  await viewport(390, 844);
  await ev(`window.scrollTo(0, 0)`);
  await sleep(220);
  const m = await ev(`(() => {
    const root = document.querySelector('.cfdwb-root'); const p = document.querySelector('.cfdwb-help'); const main = document.querySelector('main.cfdwb-shell'); const layout = document.querySelector('.cfdwb-layout');
    const pr = p.getBoundingClientRect(); const mr = main.getBoundingClientRect();
    const bad = [...document.querySelectorAll('#root *')].filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1); }).map(el => el.className || el.tagName).slice(0, 5);
    return { vw: window.innerWidth, docScroll: document.documentElement.scrollWidth, rootScroll: root.scrollWidth, docOverflow: document.documentElement.scrollWidth - window.innerWidth,
      layoutDisplay: getComputedStyle(layout).display, layoutDir: getComputedStyle(layout).flexDirection, helpPos: getComputedStyle(p).position,
      helpWidth: pr.width, helpLeft: pr.left, helpRight: pr.right, helpTop: pr.top, mainBottom: mr.bottom, mainTop: mr.top,
      overflowY: getComputedStyle(p.querySelector('.cfdwb-help-body')).overflowY, bad };
  })()`);
  check('mobile_390_no_horizontal_overflow', m.docOverflow <= 1 && m.bad.length === 0, m);
  check('mobile_390_help_below_content_not_overlay', m.layoutDisplay === 'flex' && m.layoutDir === 'column' && m.helpPos === 'static' && m.helpTop >= m.mainBottom - 2 && m.helpLeft >= -1 && m.helpRight <= m.vw + 1 && m.overflowY === 'auto', m);
  await ev(`document.querySelector('.cfdwb-help').scrollIntoView({ block: 'start' })`);
  await sleep(160);
  await shot('05_mobile_390_help.png');
  // Hover/focus still updates on mobile width.
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 2, y: 2, button: 'none', pointerType: 'mouse' });
  await sleep(150);
  await ev(`(() => { document.getElementById('cfdwb-tab-tasks').focus(); return true; })()`);
  await sleep(220);
  const mHelp = await state();
  check('mobile_390_help_still_updates_on_focus', mHelp.current === 'progress' && mHelp.title.length > 2, { current: mHelp.current, title: mHelp.title });

  // Public generic UI: five tabs, knowledge/preflight, maps, artifacts, no legacy DOM or calls.
  await viewport(1360, 900);
  const tabLabels = await ev(`[...document.querySelectorAll('.cfdwb-tab')].map(x => x.textContent.trim())`);
  check('generic_tabs_present', Array.isArray(tabLabels) && tabLabels.length === 5 && tabLabels.join('|').indexOf('运行进度') >= 0 && tabLabels.join('|').indexOf('验证归档') >= 0 && tabLabels.join('|').indexOf('知识与预检') >= 0 && tabLabels.join('|').indexOf('知识地图') >= 0 && tabLabels.join('|').indexOf('产物与环境') >= 0, tabLabels);
  const legacyDom = await ev(`(() => { const rootEl = document.querySelector('.cfdwb-root'); const txt = ((rootEl && rootEl.textContent) || '').replace(/\\s+/g, ' '); const m = txt.match(/(^|[^A-Za-z0-9])(ANSR|ansr|ARL|arl4929|arl_runs|ansr_sb)([^A-Za-z0-9]|$)/) || txt.match(/(^|[^A-Za-z0-9])A[0-3]([^A-Za-z0-9]|$)/); const i = (m && m.index) || 0; const hasCn = txt.indexOf('军软') >= 0 || txt.indexOf('软著') >= 0 || txt.indexOf('路线 A') >= 0 || txt.indexOf('路线A') >= 0; return { hit: !!m || hasCn, match: m ? m[0] : '', snippet: m ? txt.slice(Math.max(0, i - 40), i + 60) : '', arlNodes: document.querySelectorAll('[data-arl-section]').length, arlClass: document.querySelectorAll('[class*="cfdwb-arl"]').length }; })()`);
  check('no_legacy_terms_in_rendered_dom', legacyDom && legacyDom.hit === false && legacyDom.arlNodes === 0 && legacyDom.arlClass === 0, legacyDom);
  await ev(`(() => { document.getElementById('cfdwb-tab-knowledge').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-knowledge').hidden && !!document.querySelector('#cfdwb-panel-knowledge input[type=search]')");
  const knowledgeInfo = await ev(`(() => { const p = document.getElementById('cfdwb-panel-knowledge'); const txt = p.textContent || ''; return { visible: !p.hidden, hasSearch: !!p.querySelector('input[type=search]'), hasPreflight: txt.indexOf('YAML') >= 0 || txt.toLowerCase().indexOf('preflight') >= 0, hasEvidence: txt.indexOf('证据') >= 0 || txt.toLowerCase().indexOf('evidence') >= 0 }; })()`);
  check('knowledge_tab_renders_search_and_preflight', knowledgeInfo.visible && knowledgeInfo.hasSearch && knowledgeInfo.hasPreflight && knowledgeInfo.hasEvidence, knowledgeInfo);
  await ev(`(() => { document.getElementById('cfdwb-tab-maps').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-maps').hidden");
  await sleep(300);
  const mapsInfo = await ev(`(() => { const p = document.getElementById('cfdwb-panel-maps'); return { visible: !p.hidden, textLen: (p.textContent || '').trim().length, hasSwitch: !!p.querySelector('.cfdwb-km-switch') || (p.textContent || '').indexOf('知识地图') >= 0 }; })()`);
  check('knowledge_map_tab_renders_without_error', mapsInfo.visible && mapsInfo.textLen > 10, mapsInfo);
  await waitFor("(document.getElementById('cfdwb-panel-maps').textContent || '').indexOf('公开节点') >= 0", 8000);
  await ev(`(() => { const n = document.querySelector('[data-km-map="public_demo"] .cfdwb-km-node[data-node-id="n1"]'); if (!n) return false; n.click(); return true; })()`);
  await waitFor("!!document.querySelector('#cfdwb-panel-maps section[aria-label=\\\"节点详情\\\"]')", 5000);
  const mapSurface = await ev(`(() => { const p = document.getElementById('cfdwb-panel-maps'); const txt = p ? (p.textContent || '') : ''; const badMarkers = ['qa_private', 'PRIVATE_MAP_MARKER', 'docs/private/secret.md']; return { hasPublicNode: txt.indexOf('公开节点') >= 0, hasSafeSource: txt.indexOf('knowledge/problems/demo.md') >= 0, hasRedactedPath: txt.indexOf('[hidden]') >= 0, bad: badMarkers.filter(x => txt.indexOf(x) >= 0) }; })()`);
  check('knowledge_map_public_allowlist_and_path_redaction', mapSurface && mapSurface.hasPublicNode && mapSurface.hasSafeSource && mapSurface.hasRedactedPath && mapSurface.bad.length === 0, mapSurface);
  const badMapReq = report.apiRequests.filter((r) => /\/api\/knowledge\/maps\/[^?]+/.test(r.url) && !/\/api\/knowledge\/maps\/public_/.test(r.url));
  check('no_non_public_map_requests', badMapReq.length === 0, badMapReq);
  await ev(`(() => { document.getElementById('cfdwb-tab-assets').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-assets').hidden && (document.getElementById('cfdwb-panel-assets').textContent || '').indexOf('qa/public_demo_result') >= 0");
  const assetsInfo = await ev(`(() => { const p = document.getElementById('cfdwb-panel-assets'); const txt = p.textContent || ''; return { visible: !p.hidden, hasArtifact: txt.indexOf('qa/public_demo_result') >= 0, hasMetrics: txt.indexOf('CD=0.315') >= 0, hasEnv: txt.indexOf('ANSYS') >= 0 || txt.indexOf('环境') >= 0 }; })()`);
  check('artifacts_environment_tab_renders_catalog', assetsInfo.visible && assetsInfo.hasArtifact && assetsInfo.hasMetrics && assetsInfo.hasEnv, assetsInfo);
  const assetsPrivate = await ev(`(() => { const p = document.getElementById('cfdwb-panel-assets'); const txt = p ? (p.textContent || '') : ''; const badMarkers = ['qa_private', 'PRIVATE_RECORD_MARKER', 'PRIVATE_TOPIC_MARKER', 'private_value', 'private_value2', 'private_flag', 'private_status']; return { bad: badMarkers.filter(x => txt.indexOf(x) >= 0), hasHiddenPath: txt.indexOf('本地路径已隐藏') >= 0, hasRecorded: txt.indexOf('已记录') >= 0 }; })()`);
  check('overview_artifacts_hide_private_records_and_local_paths', assetsPrivate && assetsPrivate.bad.length === 0 && assetsPrivate.hasHiddenPath && assetsPrivate.hasRecorded, assetsPrivate);
  await ev(`(() => { document.getElementById('cfdwb-tab-tasks').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-tasks').hidden");
  await sleep(150);
  const legacyApi = report.apiRequests.filter((r) => /\/api\/(ansr|arl)/i.test(r.url));
  check('no_legacy_api_requests', legacyApi.length === 0, legacyApi);

  // English locale smoke check via a fresh navigation.
  await viewport(1360, 900);
  await ev(`(() => { try { sessionStorage.removeItem('cfdwb_selected_job'); } catch (e) {} return true; })()`);
  await send('Page.navigate', { url: BASE + '/index.html?lang=en-US&r=' + Date.now() + '#tab=tasks' });
  await waitFor("document.readyState==='complete' && !!document.querySelector('.cfdwb-run-card') && !!document.querySelector('.cfdwb-help')");
  await sleep(250);
  await hover('#cfdwb-tab-archive');
  const en = await state();
  check('english_locale_help_text', en.current === 'archive' && en.title.length > 2 && /[A-Za-z]{4,}/.test(en.body) && /[A-Za-z]{4,}/.test(en.stateText), { title: en.title, current: en.current, stateText: en.stateText });
  await hover('.cfdwb-brand-name');
  const enFb = await state();
  check('english_fallback_copy', enFb.current === 'fallback:text' && enFb.title.length >= 2 && /CFDAutoPipe/.test(enFb.body), { title: enFb.title, current: enFb.current });

  // Every API request from the page must be a local GET.
  const badReq = report.apiRequests.filter((r) => r.method !== 'GET' || r.url.indexOf('127.0.0.1:8765/api/') !== 0);
  check('api_requests_get_only_loopback', badReq.length === 0, badReq);
  check('no_page_errors', report.pageErrors.length === 0, report.pageErrors);
  finish(report.failures.length ? 1 : 0);
}

run().catch((e) => { report.failures.push({ name: 'driver', detail: String(e && e.stack || e) }); finish(1); });
