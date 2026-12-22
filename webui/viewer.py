"""3D viewer glue: map a run's ``.vtp`` to a URL and hand it to vtk.js.

Only three things live here, all testable without a browser:
  * ``to_runs_url``   - the URL a static mount at /runs (-> projects/) exposes for a file on disk;
  * ``latest_vtp``    - the newest ``*_view.vtp`` in a run tree (so "show 3D" needs no guessing);
  * ``VIEWER_HTML``   - importmap + a ``window.loadVTP(url)`` that renders polydata with scalar colouring.

Why a queue in the JS: the Python side may call ``loadVTP`` before the module script has finished loading;
the queue replays the call instead of losing it (a real failure mode on slow CDNs).
"""
from __future__ import annotations

from pathlib import Path

#: URL prefix mounted in app.py; /runs/<x> serves projects/<x>.
MOUNT = "/runs"

VIEWER_HTML = """
<script src="https://unpkg.com/@kitware/vtk.js@29.4.0/vtk.js"></script>
<script>
window.__vtkErr = "";
function vtkInfo(msg) {
  const tag = document.getElementById('vtk-info');
  if (tag) tag.textContent = msg;
}
window.loadVTP = function (url) {
  try {
    if (!window.vtk) { window.__vtkErr = "vtk.js 未加载"; vtkInfo("vtk.js 未加载（CDN 被拦？）"); return; }
    const container = document.getElementById('vtk-container');
    if (!container) {            // Python 可能在 DOM 就绪前调用：排队，稍后重试
      window.__vtkPending = url;
      window.__vtkErr = "容器尚未就绪（已排队）";
      setTimeout(function () { if (window.__vtkPending) window.loadVTP(window.__vtkPending); }, 1200);
      return;
    }
    window.__vtkPending = "";
    container.innerHTML = '';
    const rw = vtk.Rendering.Misc.FullScreenRenderWindow.newInstance({
      rootContainer: container, background: [0.08, 0.09, 0.1],
    });
    const renderer = rw.getRenderer();
    const reader = vtk.IO.XML.XMLPolyDataReader.newInstance();
    reader.setUrl(url, { binary: true }).then(function () {
      const data = reader.getOutputData(0);
      const mapper = vtk.Rendering.Core.Mapper.newInstance();
      mapper.setInputData(data);
      const pd = data.getPointData();
      const arr = pd.getScalars() || pd.getArray(0);
      let name = arr ? (arr.getName() || "") : "";
      if (arr) {
        mapper.setScalarVisibility(true);
        const range = arr.getRange();
        mapper.setScalarRange(range);
        const lut = vtk.Rendering.Core.ColorTransferFunction.newInstance();
        lut.addRGBPoint(range[0], 0.16, 0.35, 0.85);
        lut.addRGBPoint((range[0] + range[1]) / 2, 0.15, 0.75, 0.35);
        lut.addRGBPoint(range[1], 0.9, 0.2, 0.15);
        mapper.setLookupTable(lut);
      }
      const actor = vtk.Rendering.Core.Actor.newInstance();
      actor.setMapper(mapper);
      renderer.addActor(actor);
      renderer.resetCamera();
      rw.getRenderWindow().render();
      const n = data.getNumberOfPoints();
      window.__vtkLast = { url: url, points: n, scalar: name };
      vtkInfo("已加载 " + n + " 点 · 标量 " + (name || "(无)"));
      console.log("3D View Loaded:", url, n);
    }).catch(function (err) {
      window.__vtkErr = String(err);
      vtkInfo("加载失败: " + err.message);
      console.error("VTP load failed", err);
    });
  } catch (e) {
    window.__vtkErr = String(e);
    vtkInfo("渲染异常: " + e.message);
    console.error(e);
  }
};
</script>
"""


def to_runs_url(vtp_path, projects_root) -> str:
    """``projects/p/runs/t/x_view.vtp`` -> ``/runs/p/runs/t/x_view.vtp`` ('' when outside the mount)."""
    root = Path(str(projects_root)).resolve()
    target = Path(str(vtp_path)).resolve()
    try:
        rel = target.relative_to(root)
    except ValueError:
        return ""
    return f"{MOUNT}/{rel.as_posix()}"


def latest_vtp(run_dir) -> Path | None:
    """Newest ``*_view.vtp`` under a run directory (its own dir first, then one level down)."""
    base = Path(str(run_dir))
    if not base.is_dir():
        return None
    found = list(base.glob("*_view.vtp")) + list(base.glob("*/*_view.vtp"))
    found = [p for p in found if p.is_file() and p.stat().st_size > 0]
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)


def newest_under(root, suffix: str = "*_view.vtp") -> Path | None:
    """Newest non-empty ``*_view.vtp`` anywhere under a directory (demo auto-load, no project selected)."""
    base = Path(str(root))
    if not base.is_dir():
        return None
    found = [p for p in base.rglob(suffix) if p.is_file() and p.stat().st_size > 0]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def newest_in_project(project_path, suffix: str = "report_figure.png") -> Path | None:
    """Newest product INSIDE the given project (runs/ only), or None.

    Measured problem: the page auto-loaded the newest file across ALL projects, so a user who had not run
    anything saw another project's old figure and concluded "I never ran this - where is the data from?".
    """
    if not project_path:
        return None
    return newest_under(Path(str(project_path)) / "runs", suffix)
