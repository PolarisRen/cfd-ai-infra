/** Host half of the CFD workbench bundle: ensure the read-only local JSON bridge is running. */
import { spawn } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..', '..', '..');
const PY = join(ROOT, '.venv', 'Scripts', 'python.exe');

export function apply(ctx) {
  const g = globalThis;
  if (g.__cfdWorkbenchApiChild) return;
  // Workspace-relative storage: moving or packaging the project keeps the
  // plugin, its data directory and the bridge together.
  const storageRoot = ROOT;
  const dataRoot = join(ROOT, 'data');

  let child;
  try {
    child = spawn(PY, ['-m', 'cfdautopipe.workbench_api'], {
      cwd: ROOT,
      windowsHide: true,
      stdio: 'ignore',
      env: {
        ...process.env,
        PYTHONIOENCODING: 'utf-8',
        PYTHONUTF8: '1',
        // The Client panel polls the fixed local panel endpoint; do not let an
        // unrelated shell override silently move the Host-spawned bridge.
        CFDAUTOPIPE_WORKBENCH_HOST: '127.0.0.1',
        CFDAUTOPIPE_WORKBENCH_PORT: '8765',
        CFDAUTOPIPE_STORAGE_ROOT: storageRoot,
        CFDAUTOPIPE_DATA_ROOT: dataRoot,
        CFD_CACHE_DIR: join(dataRoot, 'cache', 'cfdautopipe'),
      },
    });
    g.__cfdWorkbenchApiChild = child;
    child.on('error', (err) => {
      console.warn('[cfd-workbench] could not start workbench API:', err?.message || String(err));
      if (g.__cfdWorkbenchApiChild === child) g.__cfdWorkbenchApiChild = null;
    });
    child.on('exit', (code) => {
      if (g.__cfdWorkbenchApiChild === child) g.__cfdWorkbenchApiChild = null;
      if (code && code !== 0) console.warn('[cfd-workbench] workbench API exited with', code);
    });
  } catch (err) {
    console.warn('[cfd-workbench] spawn failed:', err?.message || String(err));
    return;
  }

  const cleanup = () => {
    if (g.__cfdWorkbenchApiChild === child) g.__cfdWorkbenchApiChild = null;
    try { child.kill(); } catch { /* already gone */ }
  };
  try {
    if (ctx && typeof ctx.effect === 'function') {
      ctx.effect(() => cleanup, 'cfd-workbench API process');
      return;
    }
  } catch { /* fall through */ }
  process.once('exit', cleanup);
}
