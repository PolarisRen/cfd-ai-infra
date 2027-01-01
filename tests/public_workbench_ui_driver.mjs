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
function altKeyInfo(code) {
  if (code === 'AltLeft') return { key: 'Alt', native: 164 };
  if (code === 'AltRight') return { key: 'Alt', native: 165 };
  return { key: 'AltGraph', native: 165 };
}
async function altDown(code = 'AltRight') {
  const info = altKeyInfo(code);
  if (info.key === 'Alt') {
    await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: info.key, code, windowsVirtualKeyCode: 18, nativeVirtualKeyCode: info.native, modifiers: 1 });
    await sleep(120);
  }
  let st = await state();
  if (!st || !st.locked) {
    report.notes.push(code + ' lock via synthetic KeyboardEvent');
    await ev(`window.dispatchEvent(new KeyboardEvent('keydown', { code: ${JSON.stringify(code)}, key: ${JSON.stringify(info.key)}, altKey: true, cancelable: true, bubbles: true }))`);
    await sleep(120);
    st = await state();
  }
  return st;
}
async function altUp(code = 'AltRight') {
  const info = altKeyInfo(code);
  if (info.key === 'Alt') {
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: info.key, code, windowsVirtualKeyCode: 18, nativeVirtualKeyCode: info.native, modifiers: 0 });
    await sleep(120);
  }
  let st = await state();
  if (st && st.locked) {
    await ev(`window.dispatchEvent(new KeyboardEvent('keyup', { code: ${JSON.stringify(code)}, key: ${JSON.stringify(info.key)}, altKey: false, cancelable: true, bubbles: true }))`);
    await sleep(120);
    st = await state();
  }
  return st;
}


async function clickSel(selector) {
  const c = await centerOf(selector);
  const x = Math.round(c.x), y = Math.round(c.y);
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', pointerType: 'mouse' });
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
  await sleep(220);
}
async function snapUi() {
  return await ev(`(() => {
    const txt = (el) => ((el && el.textContent) || '').replace(/\\s+/g, ' ').trim();
    const ctl = document.querySelector('.cfdwb-lang');
    const zhBtn = document.getElementById('cfdwb-lang-zh');
    const enBtn = document.getElementById('cfdwb-lang-en');
    const batch = document.querySelector('.cfdwb-batch-panel');
    let stored = null;
    try { stored = localStorage.getItem('cfdwb.lang'); } catch (e) { stored = 'ERR'; }
    let keys = [];
    try { keys = Object.keys(localStorage); } catch (e) { keys = ['ERR']; }
    return {
      control: !!ctl, label: ctl ? ctl.getAttribute('aria-label') : '',
      current: ctl ? ctl.getAttribute('data-cfd-lang') : '',
      zhText: txt(zhBtn), enText: txt(enBtn),
      zhPressed: zhBtn ? zhBtn.getAttribute('aria-pressed') : '',
      enPressed: enBtn ? enBtn.getAttribute('aria-pressed') : '',
      tabs: Array.from(document.querySelectorAll('.cfdwb-tab')).map(txt),
      status: txt(document.querySelector('.cfdwb-status')),
      h1: txt(document.querySelector('.cfdwb-h1')),
      placeholder: (() => { const i = document.querySelector('.cfdwb-jobs-input'); return i ? i.getAttribute('placeholder') : ''; })(),
      batchTitle: batch ? txt(batch.querySelector('.cfdwb-batch-title')) : '',
      batchSub: batch ? txt(batch.querySelector('.cfdwb-batch-sub')) : '',
      batchText: txt(batch),
      batchAria: batch ? Array.from(batch.querySelectorAll('.cfdwb-batch-bar')).map(b => b.getAttribute('aria-label') || '') : [],
      batchValues: batch ? Array.from(batch.querySelectorAll('.cfdwb-batch-bar')).map(b => b.getAttribute('aria-valuenow') || '') : [],
      batchRows: batch ? batch.querySelectorAll('.cfdwb-batch-row').length : 0,
      storedLang: stored, storageKeys: keys, search: location.search, hash: location.hash,
      bodyText: txt(document.querySelector('.cfdwb-root'))
    };
  })()`);
}
async function navFresh(query, hash) {
  await ev(`(() => { try { sessionStorage.removeItem('cfdwb_selected_job'); } catch (e) {} window.__QA_NAV_GUARD__ = true; return true; })()`);
  await send('Page.navigate', { url: BASE + '/index.html?' + query + '&r=' + Date.now() + '#tab=' + (hash || 'tasks') });
  await waitFor("!window.__QA_NAV_GUARD__ && document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && !!document.querySelector('.cfdwb-help') && !!document.querySelector('.cfdwb-lang')");
  await sleep(280);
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
  const copyProbe = await ev(`(() => { const root = document.querySelector('.cfdwb-root'); const t = ((root && root.textContent) || '').replace(/\\s+/g, ' '); return { hasGeneric: /左右均可|left or right/i.test(t), hasOldZh: /右\\s*Alt|右侧\\s*Alt|仅左侧\\s*Alt/.test(t), hasOldEn: /(Right Alt|right Alt|Only right Alt)/i.test(t) }; })()`);
  check('help_copy_uses_generic_alt_not_right_only', !!copyProbe && copyProbe.hasGeneric === true && copyProbe.hasOldZh === false && copyProbe.hasOldEn === false, copyProbe);
  check('panel_overflow_y_auto', !!init && init.overflowY === 'auto', init && init.overflowY);
  const onbInit = await ev(`(() => { const g = document.querySelector('[data-onb-guide="tasks"]'); const f = g ? g.querySelector('details[data-onb-faq="page"]') : null; const sum = g ? g.querySelector('summary') : null; return { exists: !!g, open: g ? g.open : null, summary: sum ? sum.innerText : '', fullText: g ? g.textContent : '', faqOpen: f ? f.open : null }; })()`);
  check('onboarding_tasks_guide_compact_summary_visible_and_collapsed',
    onbInit.exists && onbInit.open === false && onbInit.summary.indexOf('运行进度 · 新人速览') >= 0 &&
    onbInit.summary.indexOf('先看下面任务卡') >= 0 && onbInit.fullText.indexOf('这页是做什么的') >= 0 &&
    onbInit.fullText.indexOf('我现在能做什么') >= 0 && onbInit.fullText.indexOf('哪些结果还不能直接用') >= 0 &&
    onbInit.faqOpen === false, onbInit);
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
  await ev(`(() => { const b = document.querySelector('.cfdwb-run-card button.cfdwb-jobs-btn-link'); if (b) b.click(); return !!b; })()`);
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
  check('help_lock_entry_describes_left_and_right_alt', f4.current === 'helpLock' && f4.title.indexOf('左右均可') >= 0 && f4.body.indexOf('左右均可') >= 0 && f4.body.indexOf('仅左侧') < 0 && f4.body.indexOf('松开右 Alt') < 0, { title: f4.title, body: f4.body.slice(0, 180) });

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
  const genericKeyProbe = await ev(`(() => { const out = {}; for (const pair of [['AltLeft', 'Alt'], ['AltGraph', 'AltGraph']]) { const code = pair[0], key = pair[1]; const d = new KeyboardEvent('keydown', { code, key, altKey: true, cancelable: true, bubbles: true }); window.dispatchEvent(d); const u = new KeyboardEvent('keyup', { code, key, altKey: false, cancelable: true, bubbles: true }); window.dispatchEvent(u); out[code] = { down: d.defaultPrevented, up: u.defaultPrevented }; } const a = new KeyboardEvent('keydown', { key: 'a', code: 'KeyA', cancelable: true, bubbles: true }); window.dispatchEvent(a); out.a = a.defaultPrevented; return out; })()`);
  check('generic_alt_keydown_is_prevented_normal_key_untouched', genericKeyProbe.AltLeft.down === true && genericKeyProbe.AltLeft.up === true && genericKeyProbe.AltGraph.down === true && genericKeyProbe.AltGraph.up === true && genericKeyProbe.a === false, genericKeyProbe);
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

  // Generic Alt: left Alt and AltGraph also lock and keyup unlocks (not right-only).
  await hover('#cfdwb-tab-knowledge');
  const preLeft = await state();
  const lockedLeft = await altDown('AltLeft');
  check('left_alt_locks_current_entry', lockedLeft.locked === true && lockedLeft.current === 'evidence' && lockedLeft.title === preLeft.title && /Alt/.test(lockedLeft.stateText) && lockedLeft.cls.indexOf('is-locked') >= 0, { locked: lockedLeft.locked, current: lockedLeft.current, stateText: lockedLeft.stateText, cls: lockedLeft.cls });
  await hover('#cfdwb-tab-archive');
  const heldLeft = await state();
  check('left_alt_locks_and_holds_current_entry', heldLeft.locked === true && heldLeft.current === 'evidence' && heldLeft.title === preLeft.title && heldLeft.body === preLeft.body, { locked: heldLeft.locked, current: heldLeft.current, title: heldLeft.title });
  const releasedLeft = await altUp('AltLeft');
  check('releasing_left_alt_unlocks', releasedLeft.locked === false && releasedLeft.current === 'evidence' && releasedLeft.cls.indexOf('is-locked') < 0, { locked: releasedLeft.locked, current: releasedLeft.current, stateText: releasedLeft.stateText });
  check('generic_alt_lock_not_right_only', lockedLeft.locked === true && heldLeft.current === 'evidence' && releasedLeft.locked === false, { leftLocked: lockedLeft.locked, heldCurrent: heldLeft.current, leftUnlocked: releasedLeft.locked === false });

  await hover('#cfdwb-tab-archive');
  const preAg = await state();
  const lockedAg = await altDown('AltGraph');
  check('altgraph_locks_current_entry', lockedAg.locked === true && lockedAg.current === preAg.current && lockedAg.title === preAg.title && /Alt/.test(lockedAg.stateText) && lockedAg.cls.indexOf('is-locked') >= 0, { locked: lockedAg.locked, current: lockedAg.current, stateText: lockedAg.stateText, cls: lockedAg.cls });
  await hover('#cfdwb-tab-tasks');
  const heldAg = await state();
  check('altgraph_lock_holds_current_entry', heldAg.locked === true && heldAg.current === preAg.current && heldAg.title === preAg.title && heldAg.body === preAg.body, { locked: heldAg.locked, current: heldAg.current, title: heldAg.title });
  const releasedAg = await altUp('AltGraph');
  check('releasing_altgraph_unlocks', releasedAg.locked === false && releasedAg.cls.indexOf('is-locked') < 0, { locked: releasedAg.locked, current: releasedAg.current, stateText: releasedAg.stateText });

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

  // Mobile 390 layout: no horizontal overflow; container-aware help rail is hidden and opens as a drawer.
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
      rail: root.getAttribute('data-help-rail'), drawer: root.getAttribute('data-help-drawer'),
      hasOpenBtn: !!document.querySelector('[data-help-open]'),
      overflowY: getComputedStyle(p.querySelector('.cfdwb-help-body')).overflowY, bad };
  })()`);
  check('mobile_390_no_horizontal_overflow', m.docOverflow <= 1 && m.bad.length === 0, m);
  check('mobile_390_help_rail_hidden_with_visible_help_button', m.rail === 'hidden' && m.drawer === 'closed' && m.hasOpenBtn && m.helpWidth === 0 && m.layoutDisplay === 'block' && m.mainBottom < 9000, m);
  await ev(`document.querySelector('[data-help-open]').click(); true`);
  await waitFor("document.querySelector('.cfdwb-root').getAttribute('data-help-drawer') === 'open' && !!document.querySelector('.cfdwb-help.is-drawer') && !!document.querySelector('.cfdwb-help-backdrop')");
  await sleep(160);
  const mDrawer = await ev(`(() => { const p = document.querySelector('.cfdwb-help.is-drawer'); const r = p.getBoundingClientRect(); const body = p.querySelector('.cfdwb-help-body'); return { width: r.width, left: r.left, right: r.right, top: r.top, bottom: r.bottom, vw: window.innerWidth, vh: window.innerHeight, pos: getComputedStyle(p).position, overflowY: getComputedStyle(body).overflowY, textLen: body.innerText.trim().length, backdrop: !!document.querySelector('.cfdwb-help-backdrop') }; })()`);
  check('mobile_390_help_drawer_opens_in_viewport_scrollable_with_backdrop', mDrawer.pos === 'fixed' && mDrawer.width >= 250 && mDrawer.width <= mDrawer.vw - 10 && mDrawer.left >= -1 && mDrawer.right <= mDrawer.vw + 1 && mDrawer.top >= -1 && mDrawer.bottom <= mDrawer.vh + 1 && mDrawer.overflowY === 'auto' && mDrawer.textLen > 20 && mDrawer.backdrop, mDrawer);
  await shot('05_mobile_390_help_drawer.png');
  // Hover/focus still updates on mobile width.
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 2, y: 2, button: 'none', pointerType: 'mouse' });
  await sleep(150);
  await ev(`(() => { document.getElementById('cfdwb-tab-tasks').focus(); return true; })()`);
  await sleep(220);
  const mHelp = await state();
  check('mobile_390_help_still_updates_on_focus', mHelp.current === 'progress' && mHelp.title.length > 2, { current: mHelp.current, title: mHelp.title });
  await ev(`document.querySelector('.cfdwb-help-drawer-close').click(); true`);
  await waitFor("document.querySelector('.cfdwb-root').getAttribute('data-help-drawer') === 'closed' && !document.querySelector('.cfdwb-help.is-drawer') && !document.querySelector('.cfdwb-help-backdrop')");
  await sleep(120);
  const mClosed = await ev(`(() => { const p = document.querySelector('.cfdwb-help'); return { drawer: document.querySelector('.cfdwb-root').getAttribute('data-help-drawer'), width: p.getBoundingClientRect().width }; })()`);
  check('mobile_390_help_drawer_close_restores_hidden_rail', mClosed.drawer === 'closed' && mClosed.width === 0, mClosed);

  // Public generic UI: five tabs, knowledge/preflight, maps, artifacts, no legacy DOM or calls.
  await viewport(1360, 900);
  const tabLabels = await ev(`[...document.querySelectorAll('.cfdwb-tab')].map(x => x.textContent.trim())`);
  check('generic_tabs_present', Array.isArray(tabLabels) && tabLabels.length === 5 && tabLabels.join('|').indexOf('运行进度') >= 0 && tabLabels.join('|').indexOf('验证归档') >= 0 && tabLabels.join('|').indexOf('知识与预检') >= 0 && tabLabels.join('|').indexOf('知识地图') >= 0 && tabLabels.join('|').indexOf('产物与环境') >= 0, tabLabels);
  await ev(`(() => { document.getElementById('cfdwb-tab-archive').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-archive').hidden && !!document.querySelector('#cfdwb-panel-archive [data-research-entry]')", 8000);
  const researchInfo = await ev(`(() => {
    const p = document.getElementById('cfdwb-panel-archive');
    const cards = [...p.querySelectorAll('[data-research-entry]')];
    const grades = [...p.querySelectorAll('.cfdwb-research-grade')];
    const txt = (p.textContent || '').replace(/\\s+/g, ' ');
    const green = grades.filter(g => {
      const cls = String(g.className || '');
      const bg = String(getComputedStyle(g).backgroundColor || '');
      const color = String(getComputedStyle(g).color || '');
      return /pass|ok|green/i.test(cls) || /rgb\\(\\s*0,\\s*1[0-9]{2},\\s*0/.test(bg) || /rgb\\(\\s*0,\\s*1[0-9]{2},\\s*0/.test(color);
    }).length;
    return {
      cards: cards.length,
      gradeAttrs: grades.map(g => g.getAttribute('data-research-grade')),
      gradeText: grades.map(g => (g.textContent || '').trim()).join('|'),
      green,
      hasTitle: txt.indexOf('公开示例研究') >= 0,
      hasLimits: txt.indexOf('非验证级，不能作签收依据') >= 0,
      hasMissing: txt.indexOf('当前目录没有关联运行记录') >= 0,
      legacySeparated: !!p.querySelector('[data-research-legacy]'),
      hasJobButton: !!p.querySelector('button[data-research-job="qa_run_1"]'),
      missingJobShown: txt.indexOf('qa_public_missing') >= 0 && txt.indexOf('此数据目录中未找到该运行记录') >= 0,
    };
  })()`);
  check('research_archive_cards_show_non_green_grades_and_limits', researchInfo.cards >= 1 && researchInfo.gradeAttrs.indexOf('diagnostic_only') >= 0 && researchInfo.gradeText.indexOf('仅诊断') >= 0 && researchInfo.green === 0 && researchInfo.hasTitle && researchInfo.hasLimits, researchInfo);
  check('research_archive_does_not_fabricate_linked_jobs', researchInfo.missingJobShown && researchInfo.legacySeparated, researchInfo);
  check('research_archive_has_clickable_available_job', researchInfo.hasJobButton, researchInfo);
  await clickSel('#cfdwb-panel-archive button[data-research-job="qa_run_1"]');
  await waitFor("document.getElementById('cfdwb-tab-tasks').getAttribute('aria-selected') === 'true' && !document.getElementById('cfdwb-panel-tasks').hidden && !!document.querySelector('#cfdwb-panel-tasks .cfdwb-detail-title')", 8000);
  const linkedJob = await ev(`(() => ({ tab: document.getElementById('cfdwb-tab-tasks').getAttribute('aria-selected'), detailTitle: (document.querySelector('#cfdwb-panel-tasks .cfdwb-detail-title') || {}).innerText || '', jobRequests: (window.__QA_REQUESTS__ || []).filter(r => r.path.indexOf('/api/jobs/qa_run_1') === 0).length }))()`);
  check('research_archive_job_link_opens_run_detail', linkedJob.tab === 'true' && linkedJob.detailTitle.length > 0 && linkedJob.jobRequests >= 1, linkedJob);
  await ev(`(() => { document.getElementById('cfdwb-tab-archive').click(); return true; })()`);
  await sleep(150);
  const legacyDom = await ev(`(() => { const rootEl = document.querySelector('.cfdwb-root'); const txt = ((rootEl && rootEl.textContent) || '').replace(/\\s+/g, ' '); const m = txt.match(/(^|[^A-Za-z0-9])(ANSR|ansr|ARL|arl4929|arl_runs|ansr_sb)([^A-Za-z0-9]|$)/) || txt.match(/(^|[^A-Za-z0-9])A[0-3]([^A-Za-z0-9]|$)/); const i = (m && m.index) || 0; const hasCn = txt.indexOf('军软') >= 0 || txt.indexOf('软著') >= 0 || txt.indexOf('路线 A') >= 0 || txt.indexOf('路线A') >= 0; return { hit: !!m || hasCn, match: m ? m[0] : '', snippet: m ? txt.slice(Math.max(0, i - 40), i + 60) : '', arlNodes: document.querySelectorAll('[data-arl-section]').length, arlClass: document.querySelectorAll('[class*="cfdwb-arl"]').length }; })()`);
  check('no_legacy_terms_in_rendered_dom', legacyDom && legacyDom.hit === false && legacyDom.arlNodes === 0 && legacyDom.arlClass === 0, legacyDom);
  await ev(`(() => { document.getElementById('cfdwb-tab-knowledge').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-knowledge').hidden && !!document.querySelector('#cfdwb-panel-knowledge input[type=search]')");
  const knowledgeInfo = await ev(`(() => { const p = document.getElementById('cfdwb-panel-knowledge'); const txt = p.textContent || ''; return { visible: !p.hidden, hasSearch: !!p.querySelector('input[type=search]'), hasPreflight: txt.indexOf('YAML') >= 0 || txt.toLowerCase().indexOf('preflight') >= 0, hasEvidence: txt.indexOf('证据') >= 0 || txt.toLowerCase().indexOf('evidence') >= 0 }; })()`);
  check('knowledge_tab_renders_search_and_preflight', knowledgeInfo.visible && knowledgeInfo.hasSearch && knowledgeInfo.hasPreflight && knowledgeInfo.hasEvidence, knowledgeInfo);
  const kbHistory = await ev(`(() => { const p = document.getElementById('cfdwb-panel-knowledge'); const el = p ? p.querySelector('[data-kb-historical]') : null; const txt = el ? (el.textContent || '') : ''; return { present: !!el, hasVersion: txt.indexOf('v0.1.3') >= 0, hasHistoricalCounts: txt.indexOf('14 来源') >= 0 && txt.indexOf('104 EV') >= 0, hasCurrentCounts: txt.indexOf('当前知识库') >= 0 || txt.toLowerCase().indexOf('current knowledge base') >= 0 }; })()`);
  check('knowledge_tab_marks_current_vs_history', kbHistory.present && kbHistory.hasVersion && kbHistory.hasHistoricalCounts && kbHistory.hasCurrentCounts, kbHistory);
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
  const mapsSnapshot = await ev(`(() => { const p = document.getElementById('cfdwb-panel-maps'); const el = p ? p.querySelector('[data-km-snapshot-note]') : null; const txt = el ? (el.textContent || '') : ''; return { present: !!el, marksSnapshot: txt.indexOf('离线快照') >= 0 && txt.indexOf('当前知识库') >= 0 }; })()`);
  check('knowledge_map_marks_snapshot_not_current_counts', mapsSnapshot.present && mapsSnapshot.marksSnapshot, mapsSnapshot);
  const badMapReq = report.apiRequests.filter((r) => /\/api\/knowledge\/maps\/[^?]+/.test(r.url) && !/\/api\/knowledge\/maps\/public_/.test(r.url));
  check('no_non_public_map_requests', badMapReq.length === 0, badMapReq);
  await ev(`(() => { document.getElementById('cfdwb-tab-assets').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-assets').hidden && (document.getElementById('cfdwb-panel-assets').textContent || '').indexOf('qa/public_demo_result') >= 0");
  const assetsInfo = await ev(`(() => { const p = document.getElementById('cfdwb-panel-assets'); const txt = p.textContent || ''; return { visible: !p.hidden, hasArtifact: txt.indexOf('qa/public_demo_result') >= 0, hasMetrics: txt.indexOf('CD=0.315') >= 0, hasEnv: txt.indexOf('ANSYS') >= 0 || txt.indexOf('环境') >= 0 }; })()`);
  check('artifacts_environment_tab_renders_catalog', assetsInfo.visible && assetsInfo.hasArtifact && assetsInfo.hasMetrics && assetsInfo.hasEnv, assetsInfo);
  const researchAssetsInfo = await ev(`(() => { const p = document.getElementById('cfdwb-panel-assets'); const el = p ? p.querySelector('[data-research-assets]') : null; const items = el ? [...el.querySelectorAll('[data-research-asset]')] : []; const txt = el ? (el.textContent || '') : ''; return { present: !!el, rows: items.length, names: items.map(x => x.getAttribute('data-research-asset')), hasDesc: txt.indexOf('公开安全报告索引') >= 0, hasNoPrivate: ['qa_private', 'PRIVATE_'].filter(x => txt.indexOf(x) >= 0).length === 0 }; })()`);
  check('research_assets_section_renders_public_safe_index', researchAssetsInfo.present && researchAssetsInfo.rows >= 1 && researchAssetsInfo.names.indexOf('docs/public_demo_note.md') >= 0 && researchAssetsInfo.hasDesc && researchAssetsInfo.hasNoPrivate, researchAssetsInfo);
  const assetsPrivate = await ev(`(() => { const p = document.getElementById('cfdwb-panel-assets'); const txt = p ? (p.textContent || '') : ''; const badMarkers = ['qa_private', 'PRIVATE_RECORD_MARKER', 'PRIVATE_TOPIC_MARKER', 'private_value', 'private_value2', 'private_flag', 'private_status']; return { bad: badMarkers.filter(x => txt.indexOf(x) >= 0), hasHiddenPath: txt.indexOf('本地路径已隐藏') >= 0, hasRecorded: txt.indexOf('已记录') >= 0 }; })()`);
  check('overview_artifacts_hide_private_records_and_local_paths', assetsPrivate && assetsPrivate.bad.length === 0 && assetsPrivate.hasHiddenPath && assetsPrivate.hasRecorded, assetsPrivate);
  const onbAssets = await ev(`(() => { const p = document.getElementById('cfdwb-panel-assets'); const g = document.querySelector('[data-onb-guide="assets"]'); const folds = [...p.querySelectorAll('details')]; const plains = [...p.querySelectorAll('.cfdwb-artifact .cfdwb-onb-plain')].map(x => x.textContent.trim()); const envFold = p.querySelector('details[data-onb-fold="env"]'); return { guide: !!g, text: g ? g.textContent : '', allClosed: folds.length > 0 && folds.every(x => !x.open), envClosed: !envFold || !envFold.open, plainsLen: plains.length, plainsOk: plains.length > 0 && plains.every(x => x.length > 8) }; })()`);
  check('onboarding_assets_guide_and_default_folds', onbAssets.guide && onbAssets.text.indexOf('这页是做什么的') >= 0 && onbAssets.allClosed && onbAssets.envClosed && onbAssets.plainsOk, onbAssets);
  await ev(`(() => { document.getElementById('cfdwb-tab-tasks').click(); return true; })()`);
  await waitFor("!document.getElementById('cfdwb-panel-tasks').hidden");
  await sleep(150);
  await waitFor("!!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row')");
  const batchInfo = await ev(`(() => { const p = document.querySelector('.cfdwb-batch-panel'); const txt = p ? (p.textContent || '') : ''; const bars = p ? [...p.querySelectorAll('.cfdwb-batch-bar')] : []; return { rows: p ? p.querySelectorAll('.cfdwb-batch-row').length : 0, bars: bars.length, nows: bars.map(b => b.getAttribute('aria-valuenow')), hasId: txt.indexOf('batch-qa-1') >= 0, hasStatus: txt.indexOf('运行中') >= 0, hasPending: txt.indexOf('待批准') >= 0, buttons: p ? p.querySelectorAll('button').length : -1, bad: ['E:/qa_private', 'PRIVATE_'].filter(x => txt.indexOf(x) >= 0) }; })()`);
  check('batch_progress_panel_renders_readonly', batchInfo.rows === 2 && batchInfo.bars === 2 && batchInfo.nows.indexOf('33') >= 0 && batchInfo.hasId && batchInfo.hasStatus && batchInfo.hasPending && batchInfo.buttons === 0 && batchInfo.bad.length === 0, batchInfo);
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
  const enOnb = await ev(`(() => { const g = document.querySelector('[data-onb-guide="tasks"]'); const f = g ? g.querySelector('details[data-onb-faq="page"]') : null; return { text: g ? g.textContent : '', faqOpen: f ? f.open : null }; })()`);
  check('english_onboarding_guide_renders', enOnb.text.indexOf('What is this page for?') >= 0 && enOnb.text.indexOf('What can I do now') >= 0 && enOnb.text.indexOf('Which results') >= 0 && enOnb.faqOpen === false, enOnb);


  // ===== Independent Chinese / English toggle acceptance =====
  await ev(`(() => { try { localStorage.removeItem('cfdwb.lang'); } catch (e) {} return true; })()`);
  await navFresh('host=zh-CN');
  await waitFor("!!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row') && document.querySelectorAll('.cfdwb-batch-row').length === 2");
  await sleep(220);
  const zhHome = await snapUi();
  check('language_control_present_and_follows_host_zh',
    zhHome.control && zhHome.zhText === '中文' && zhHome.enText === 'English' &&
    zhHome.zhPressed === 'true' && zhHome.enPressed === 'false' && zhHome.current === 'zh' &&
    zhHome.label === '界面语言' && zhHome.storedLang === null &&
    zhHome.tabs.join('|').indexOf('运行进度') >= 0 && zhHome.status.indexOf('服务在线') >= 0 &&
    zhHome.batchTitle === '批量运行进度' && zhHome.batchRows === 2 && zhHome.batchSub.indexOf('只读查看') >= 0,
    { control: zhHome.control, label: zhHome.label, pressed: [zhHome.zhPressed, zhHome.enPressed], tabs: zhHome.tabs, status: zhHome.status, batchTitle: zhHome.batchTitle, stored: zhHome.storedLang });

  await ev(`window.__QA_SET_HOST_LANG__('en-US')`);
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en' && document.querySelector('.cfdwb-tab').textContent.indexOf('Run progress') >= 0");
  await sleep(180);
  const hostEn = await snapUi();
  check('host_locale_change_followed_without_manual_choice',
    hostEn.current === 'en' && hostEn.enPressed === 'true' && hostEn.zhPressed === 'false' &&
    hostEn.storedLang === null && hostEn.label === 'Language' &&
    hostEn.tabs.join('|').indexOf('Run progress') >= 0 && hostEn.status.indexOf('Service online') >= 0 &&
    hostEn.placeholder.indexOf('Search study') >= 0 && hostEn.batchTitle === 'Batch run progress',
    { current: hostEn.current, pressed: [hostEn.zhPressed, hostEn.enPressed], stored: hostEn.storedLang, tabs: hostEn.tabs, status: hostEn.status, placeholder: hostEn.placeholder, batchTitle: hostEn.batchTitle });

  await ev(`(() => { try { localStorage.setItem('cfdwb.lang', 'zh'); } catch (e) {} return true; })()`);
  await navFresh('lang=en&host=zh-CN');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en' && !!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row')");
  await sleep(220);
  const urlEn = await snapUi();
  check('url_lang_overrides_stored_and_host',
    urlEn.current === 'en' && urlEn.enPressed === 'true' && urlEn.zhPressed === 'false' &&
    urlEn.storedLang === 'zh' && /[?&]lang=en(&|$)/.test(urlEn.search) && /host=zh-CN/.test(urlEn.search) &&
    urlEn.tabs.join('|').indexOf('Run progress') >= 0 && urlEn.status.indexOf('Service online') >= 0 &&
    urlEn.batchTitle === 'Batch run progress',
    { current: urlEn.current, stored: urlEn.storedLang, search: urlEn.search, tabs: urlEn.tabs, batchTitle: urlEn.batchTitle });

  await clickSel('#cfdwb-lang-zh');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'zh' && document.querySelector('.cfdwb-tab').textContent.indexOf('运行进度') >= 0");
  await sleep(200);
  const toggledZh = await snapUi();
  check('toggle_switches_ui_persists_and_syncs_explicit_url_lang',
    toggledZh.current === 'zh' && toggledZh.zhPressed === 'true' && toggledZh.enPressed === 'false' &&
    toggledZh.storedLang === 'zh' && /[?&]lang=zh(&|$)/.test(toggledZh.search) && /host=zh-CN/.test(toggledZh.search) &&
    toggledZh.tabs.join('|').indexOf('运行进度') >= 0 && toggledZh.status.indexOf('服务在线') >= 0 &&
    toggledZh.placeholder.indexOf('搜索研究') >= 0 && toggledZh.batchTitle === '批量运行进度',
    { current: toggledZh.current, stored: toggledZh.storedLang, search: toggledZh.search, status: toggledZh.status, placeholder: toggledZh.placeholder, batchTitle: toggledZh.batchTitle });

  await ev(`(() => { try { localStorage.setItem('cfdwb.lang', 'en'); } catch (e) {} return true; })()`);
  await navFresh('host=zh-CN');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en' && !!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row')");
  await sleep(220);
  const storedEn = await snapUi();
  check('localstorage_lang_overrides_host_without_url_param',
    storedEn.current === 'en' && storedEn.enPressed === 'true' && storedEn.storedLang === 'en' &&
    storedEn.search.indexOf('lang=') < 0 && storedEn.tabs.join('|').indexOf('Run progress') >= 0 &&
    storedEn.status.indexOf('Service online') >= 0 && storedEn.batchTitle === 'Batch run progress',
    { current: storedEn.current, stored: storedEn.storedLang, search: storedEn.search, tabs: storedEn.tabs, status: storedEn.status });

  await ev(`(window.__QA_RELOAD_GUARD__ = true, true)`);
  await send('Page.reload', { ignoreCache: true });
  await waitFor("!window.__QA_RELOAD_GUARD__ && document.readyState === 'complete' && !!document.querySelector('.cfdwb-root') && !!document.querySelector('.cfdwb-help') && !!document.querySelector('.cfdwb-lang')");
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en' && !!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row')");
  await sleep(220);
  const reloadEn = await snapUi();
  check('persisted_language_survives_page_reload',
    reloadEn.current === 'en' && reloadEn.enPressed === 'true' && reloadEn.storedLang === 'en' &&
    reloadEn.tabs.join('|').indexOf('Run progress') >= 0 && reloadEn.batchTitle === 'Batch run progress' &&
    reloadEn.status.indexOf('Service online') >= 0 && reloadEn.placeholder.indexOf('Search study') >= 0,
    { current: reloadEn.current, stored: reloadEn.storedLang, tabs: reloadEn.tabs, batchTitle: reloadEn.batchTitle, placeholder: reloadEn.placeholder });

  await ev(`(() => { try { localStorage.removeItem('cfdwb.lang'); } catch (e) {} return true; })()`);
  await navFresh('host=zh-CN&emptyBatches=1');
  await waitFor("!!document.querySelector('.cfdwb-batch-panel') && document.querySelector('.cfdwb-batch-panel').textContent.indexOf('还没有批量运行记录') >= 0");
  await sleep(200);
  const zhEmpty = await snapUi();
  await clickSel('#cfdwb-lang-en');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en' && document.querySelector('.cfdwb-batch-panel').textContent.indexOf('No batch runs recorded yet') >= 0");
  await sleep(200);
  const enEmpty = await snapUi();
  check('empty_state_switches_language',
    zhEmpty.batchRows === 0 && zhEmpty.batchTitle === '批量运行进度' &&
    zhEmpty.batchText.indexOf('还没有批量运行记录') >= 0 && zhEmpty.batchText.indexOf('批量计划或运行状态出现后会在这里只读显示') >= 0 &&
    enEmpty.current === 'en' && enEmpty.storedLang === 'en' && enEmpty.batchRows === 0 &&
    enEmpty.batchTitle === 'Batch run progress' &&
    enEmpty.batchText.indexOf('No batch runs recorded yet') >= 0 &&
    enEmpty.batchText.indexOf('Batch plans or run progress will appear here read-only once present') >= 0 &&
    enEmpty.batchText.indexOf('还没有批量运行记录') < 0 && enEmpty.batchText.indexOf('批量计划或运行状态出现后会在这里只读显示') < 0 &&
    enEmpty.batchSub.indexOf('Read-only view of existing batch plans') >= 0 && enEmpty.status.indexOf('Service online') >= 0,
    { zh: zhEmpty.batchText.slice(0, 220), en: enEmpty.batchText.slice(0, 260) });

  await ev(`(() => { try { localStorage.removeItem('cfdwb.lang'); } catch (e) {} return true; })()`);
  await navFresh('host=zh-CN');
  await waitFor("!!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row') && document.querySelectorAll('.cfdwb-batch-row').length === 2");
  await sleep(220);
  const zhPanel = await snapUi();
  await hover('#cfdwb-tab-archive');
  const zhHelp = await state();
  await clickSel('#cfdwb-lang-en');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en' && document.querySelector('.cfdwb-batch-title').textContent === 'Batch run progress'");
  await sleep(220);
  const enPanel = await snapUi();
  check('batch_progress_panel_switches_language',
    zhPanel.batchTitle === '批量运行进度' && zhPanel.batchRows === 2 && zhPanel.batchValues.join(',') === '33,0' &&
    zhPanel.batchText.indexOf('运行中') >= 0 && zhPanel.batchText.indexOf('待批准（未执行）') >= 0 &&
    zhPanel.batchText.indexOf('当前项') >= 0 && zhPanel.batchAria.join('|') === '批次进度 batch-qa-1|批次进度 batch-qa-2' &&
    enPanel.current === 'en' && enPanel.storedLang === 'en' && enPanel.batchRows === 2 && enPanel.batchValues.join(',') === '33,0' &&
    enPanel.batchTitle === 'Batch run progress' && enPanel.batchSub.indexOf('Read-only view of existing batch plans') >= 0 &&
    enPanel.batchText.indexOf('Running') >= 0 && enPanel.batchText.indexOf('Awaiting approval (not run)') >= 0 &&
    enPanel.batchText.indexOf('Completed 1 / 3 (33%)') >= 0 && enPanel.batchText.indexOf('Failed 0') >= 0 &&
    enPanel.batchText.indexOf('Skipped 0') >= 0 && enPanel.batchText.indexOf('Awaiting approval 2') >= 0 &&
    enPanel.batchText.indexOf('Current item:') >= 0 && enPanel.batchText.indexOf('Last update:') >= 0 &&
    enPanel.batchAria.join('|') === 'Batch progress batch-qa-1|Batch progress batch-qa-2' &&
    ['批量运行进度', '运行中', '待批准（未执行）', '当前项', '最后更新', '完成 1 / 3'].every(x => enPanel.batchText.indexOf(x) < 0) &&
    enPanel.status.indexOf('Service online') >= 0 && enPanel.tabs.join('|').indexOf('Verification archive') >= 0 &&
    enPanel.placeholder.indexOf('Search study, case, mesh or job id') >= 0,
    { zhTitle: zhPanel.batchTitle, zhText: zhPanel.batchText.slice(0, 260), enTitle: enPanel.batchTitle, enText: enPanel.batchText.slice(0, 340), aria: enPanel.batchAria });

  await hover('#cfdwb-tab-archive');
  const enHelp = await state();
  check('help_switches_language_with_toggle',
    zhHelp.current === 'archive' && zhHelp.title.indexOf('验证归档') >= 0 && zhHelp.stateText === '自动跟随' &&
    enHelp.current === 'archive' && enHelp.title === 'Verification archive and limitations' &&
    enHelp.body.indexOf('read-only entry') >= 0 && enHelp.stateText === 'Follows pointer' &&
    enHelp.title.indexOf('验证归档') < 0 && enHelp.body.indexOf('验证归档') < 0,
    { zhTitle: zhHelp.title, zhState: zhHelp.stateText, enTitle: enHelp.title, enState: enHelp.stateText, enBody: enHelp.body.slice(0, 180) });

  // Open detail in English and verify formula help + chart axis labels, then switch back to Chinese.
  await ev(`(() => { const b = document.querySelector('.cfdwb-run-card button.cfdwb-jobs-btn-link'); if (b) b.click(); return !!b; })()`);
  await waitFor("!!document.querySelector('.cfdwb-detail-grid') && !!document.querySelector('.cfdwb-trend-card.t-coef') && !!document.querySelector('.cfdwb-field-chart-box svg text')", 12000);
  await sleep(280);
  const axisEn = await ev(`(() => { const box = document.querySelector('.cfdwb-field-chart-box'); if (!box) return null; const texts = Array.from(box.querySelectorAll('svg text')).map(t => (t.textContent || '').trim()); return { present: true, texts, hasTime: texts.indexOf('Physical time t (s)') >= 0, hasZhTime: texts.indexOf('物理时间 t (s)') >= 0, hasLatest: texts.some(t => t.indexOf('Latest:') === 0), polys: box.querySelectorAll('svg polyline').length }; })()`);
  await hover('.cfdwb-trend-card.t-coef');
  const enCoef = await state();
  const detailEnBody = await ev(`((document.querySelector('.cfdwb-root') || {}).textContent || '').replace(/\\s+/g, ' ')`);
  await clickSel('#cfdwb-lang-zh');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'zh' && Array.from(document.querySelectorAll('.cfdwb-field-chart-box svg text')).some(t => ((t.textContent || '').trim()) === '物理时间 t (s)')", 6000);
  await sleep(220);
  const axisZh = await ev(`(() => { const box = document.querySelector('.cfdwb-field-chart-box'); if (!box) return null; const texts = Array.from(box.querySelectorAll('svg text')).map(t => (t.textContent || '').trim()); return { present: true, texts, hasTime: texts.indexOf('Physical time t (s)') >= 0, hasZhTime: texts.indexOf('物理时间 t (s)') >= 0, hasLatest: texts.some(t => t.indexOf('最新:') === 0) }; })()`);
  await hover('.cfdwb-trend-card.t-coef');
  const zhCoef = await state();
  check('formula_help_and_chart_axis_labels_switch_language',
    !!axisEn && !!axisZh && axisEn.hasTime && !axisEn.hasZhTime && axisEn.hasLatest && axisEn.polys >= 4 &&
    axisZh.hasZhTime && !axisZh.hasTime && axisZh.hasLatest &&
    enCoef.current === 'coefficients' && enCoef.title === 'CD / CL and reference values' &&
    enCoef.body.indexOf('Drag and lift coefficients') >= 0 && enCoef.frac >= 2 && /CD/.test(enCoef.formulaText) &&
    enCoef.formulaHtml.indexOf('\\frac') < 0 &&
    zhCoef.current === 'coefficients' && zhCoef.title === 'CD / CL 与参考值' && zhCoef.frac >= 2 &&
    zhCoef.body.indexOf('阻力系数与升力系数') >= 0 && /CD/.test(zhCoef.formulaText),
    { axisEn: axisEn && axisEn.texts.slice(0, 7), axisZh: axisZh && axisZh.texts.slice(0, 7), enTitle: enCoef.title, zhTitle: zhCoef.title, enFrac: enCoef.frac, zhFrac: zhCoef.frac });

  // Keyboard toggle and 390-wide layout.
  await ev(`(() => { try { localStorage.removeItem('cfdwb.lang'); } catch (e) {} return true; })()`);
  await navFresh('host=zh-CN');
  await waitFor("!!document.querySelector('.cfdwb-batch-panel .cfdwb-batch-row')");
  await sleep(220);
  await ev(`(() => { const b = document.getElementById('cfdwb-lang-zh'); if (b) b.focus(); return true; })()`);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39, nativeVirtualKeyCode: 39 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39, nativeVirtualKeyCode: 39 });
  let keySwitched = false;
  for (let i = 0; i < 20; i++) {
    keySwitched = await ev(`document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en'`);
    if (keySwitched) break;
    await sleep(60);
  }
  if (!keySwitched) {
    report.notes.push('language ArrowRight CDP key event not handled; using synthetic KeyboardEvent');
    await ev(`(() => { const b = document.getElementById('cfdwb-lang-zh'); if (b) b.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', code: 'ArrowRight', bubbles: true, cancelable: true })); return true; })()`);
  }
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'en'");
  await sleep(240);
  const keyEn = await snapUi();
  const keyFocus = await ev(`document.activeElement ? document.activeElement.id : ''`);
  await viewport(390, 844);
  await ev(`window.scrollTo(0, 0)`);
  await sleep(260);
  const mob = await ev(`(() => { const ctl = document.querySelector('.cfdwb-lang'); const bs = ctl ? Array.from(ctl.querySelectorAll('.cfdwb-lang-btn')) : []; const rects = bs.map(b => { const r = b.getBoundingClientRect(); return { id: b.id, left: r.left, right: r.right, w: r.width, h: r.height }; }); const bad = Array.from(document.querySelectorAll('#root *')).filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1); }).map(el => el.className || el.tagName).slice(0, 5); return { vw: window.innerWidth, overflow: document.documentElement.scrollWidth - window.innerWidth, rects, bad }; })()`);
  await clickSel('#cfdwb-lang-zh');
  await waitFor("document.querySelector('.cfdwb-lang').getAttribute('data-cfd-lang') === 'zh'");
  await sleep(240);
  await ev(`window.scrollTo(0, 0)`);
  await sleep(180);
  const mobZh = await snapUi();
  const mobAfter = await ev(`(() => { const bad = Array.from(document.querySelectorAll('#root *')).filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1); }).map(el => el.className || el.tagName).slice(0, 5); return { vw: window.innerWidth, overflow: document.documentElement.scrollWidth - window.innerWidth, bad }; })()`);
  check('language_toggle_keyboard_and_390_layout',
    keyEn.current === 'en' && keyEn.storedLang === 'en' && keyFocus === 'cfdwb-lang-en' &&
    mob.overflow <= 1 && mob.bad.length === 0 && mob.rects.length === 2 &&
    mob.rects.every(r => r.left >= -1 && r.right <= mob.vw + 1 && r.w >= 24 && r.h >= 32) &&
    mobZh.current === 'zh' && mobZh.storedLang === 'zh' && mobZh.tabs.join('|').indexOf('运行进度') >= 0 &&
    mobAfter.overflow <= 1 && mobAfter.bad.length === 0,
    { keyCurrent: keyEn.current, keyStored: keyEn.storedLang, keyFocus, mob, mobZh: mobZh.current, mobAfter });
  await viewport(1360, 900);

  const storage = await ev(`(() => { const out = {}; try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); out[k] = localStorage.getItem(k); } } catch (e) { out.__err = String(e); } return out; })()`);
  const leaks = [];
  const forbid = ['qa_private', 'PRIVATE_', 'E:/', 'E:\\\\', 'aiagent', 'ansr_sb', '/api/ansr', '/api/arl'];
  [zhHome, hostEn, urlEn, toggledZh, storedEn, reloadEn, zhEmpty, enEmpty, zhPanel, enPanel, mobZh].forEach((s, i) => {
    const hay = String(s.bodyText || '');
    forbid.forEach(m => { if (hay.indexOf(m) >= 0) leaks.push([i, m]); });
  });
  const storageJson = JSON.stringify(storage);
  const storageKeys = Object.keys(storage).sort();
  const storageSafe = !leaks.length && storage['cfdwb.lang'] === 'zh' &&
    storageKeys.every(k => k === 'cfdwb.lang' || k === 'cfdwb.appearance') &&
    forbid.every(m => storageJson.indexOf(m) < 0) && storageJson.indexOf(':/') < 0 &&
    String(detailEnBody).indexOf('qa_private') < 0 && String(detailEnBody).indexOf('PRIVATE_') < 0;
  check('language_switch_exposes_no_internal_data', storageSafe, { keys: storageKeys, storage, leaks });

  // Each first-level tab shows its own plain-language guide; disclosure FAQs stay collapsed.
  const onbTabs = [];
  for (const id of ['tasks', 'archive', 'knowledge', 'maps', 'assets']) {
    await ev(`(() => { const b = document.getElementById('cfdwb-tab-' + ${JSON.stringify(id)}); if (b) b.click(); return true; })()`); await sleep(90);
    onbTabs.push(await ev(`(() => { const g = document.querySelector('[data-onb-guide]'); const faq = g ? g.querySelector('details[data-onb-faq="page"]') : null; return { tab: g ? g.getAttribute('data-onb-guide') : '', text: g ? g.textContent : '', faqOpen: faq ? faq.open : null }; })()`));
  }
  await ev(`(() => { const b = document.getElementById('cfdwb-tab-tasks'); if (b) b.click(); return true; })()`); await sleep(90);
  check('onboarding_every_tab_has_guide_and_collapsed_faq', onbTabs.map(x => x.tab).join(',') === 'tasks,archive,knowledge,maps,assets' && onbTabs.every(x => x.text.indexOf('这页是做什么的') >= 0 && x.text.indexOf('我现在能做什么') >= 0 && x.text.indexOf('先看哪几处') >= 0 && x.text.indexOf('什么时候再展开细节') >= 0 && x.text.indexOf('哪些结果还不能直接用') >= 0 && x.faqOpen === false), onbTabs);

  // Every API request from the page must be a local GET.
  const badReq = report.apiRequests.filter((r) => r.method !== 'GET' || r.url.indexOf('127.0.0.1:8765/api/') !== 0);
  check('api_requests_get_only_loopback', badReq.length === 0, badReq);
  check('no_page_errors', report.pageErrors.length === 0, report.pageErrors);
  finish(report.failures.length ? 1 : 0);
}

run().catch((e) => { report.failures.push({ name: 'driver', detail: String(e && e.stack || e) }); finish(1); });
