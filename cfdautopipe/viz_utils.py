'''Best-effort off-screen visualisation for completed CFD runs.

The helpers export EnSight bundles from a live Fluent session, convert them to
VTP files, render preview PNGs, and assemble a report figure with the residual
history.  Missing optional dependencies, headless sessions, and transient
rendering errors are logged and reported without failing the solved case.
'''
from __future__ import annotations  # keep annotations as postponed strings

import json as _json
import logging as _logging
import os as _os
from contextlib import closing as _closing
from pathlib import Path as _Path

_log = _logging.getLogger(__name__)

ENV_FLAG = 'CFDAUTOPIPE_VIZ'
_OFF_VALUES = frozenset(('0', 'false', 'no', 'off'))
_INTERNAL_ARRAYS = frozenset(('vtkOriginalPointIds', 'vtkOriginalCellIds'))
_RESULT_DEFAULTS = (
    ('ok', False),
    ('ensight_dir', ''),
    ('vtp', ''),
    ('reason', ''),
    ('points', 0),
    ('bytes', 0),
)
_CJK_FONT_CANDIDATES = (
    'Microsoft YaHei',
    'SimHei',
    'Noto Sans SC',
    'Noto Sans CJK SC',
    'WenQuanYi Micro Hei',
    'PingFang SC',
)
_VIEWS_3D = (
    ('Isometric', 'iso'),
    ('Top (+Z)', 'xy'),
    ('Side (+X)', 'yz'),
)
_VIEW_2D = (
    ('Top (+Z) · 2D 平面', 'xy'),
)


def viz_enabled(
) -> bool:
    """Return True unless 3D preview generation was disabled by the env flag."""
    value = _os.environ.get(ENV_FLAG, '1')
    return str(value).strip().lower() not in _OFF_VALUES


def _blank_result() -> dict:
    return dict(_RESULT_DEFAULTS)


def _reject(result: dict, message: str) -> dict:
    rejected = result
    rejected['reason'] = message
    _log.warning('[viz] %s', message)
    return rejected


def _has_content(path: _Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _request_ensight_export(sess, target_dir: _Path, name: str) -> None:
    destination = str(target_dir / name)
    _log.info('[viz] exporting EnSight to %s', target_dir)
    try:  # newer TUI wrappers accept positional variables
        sess.tui.file.export.ensight(destination, 'pressure', 'velocity-magnitude')
    except TypeError:
        sess.tui.file.export.ensight(destination)


def export_ensight_and_convert_vtp(
    sess,
    out_dir,
    *,
    name: str = 'run',
    dimension: str = '3d',
) -> dict:
    '''Export a live session to EnSight and convert it to VTP plus previews.

    The returned mapping always contains ``ok``, ``ensight_dir``, ``vtp``,
    ``reason``, ``points`` and ``bytes``.  Conversion errors never propagate.
    '''
    outcome = _blank_result()
    enabled = viz_enabled()
    if not enabled:
        outcome['reason'] = f'{ENV_FLAG}=0，跳过 3D 后处理'
        return outcome
    workspace = _Path(str(out_dir)).resolve()
    bundle_dir = workspace / 'ensight'
    try:  # export and conversion are best effort
        bundle_dir.mkdir(parents=True, exist_ok=True)
        _request_ensight_export(sess, bundle_dir, name)
    except Exception as exc:
        return _reject(
            outcome,
            f'EnSight 导出失败：{type(exc).__name__}: {exc}',
        )
    outcome['ensight_dir'] = str(bundle_dir)
    master = bundle_dir / f'{name}.encas'
    if not _has_content(master):
        return _reject(
            outcome,
            f'EnSight 未生成 case 文件（{master.name} 缺失或为空）',
        )
    try:  # optional WebUI converter module
        from webui import vtk_view as _vtk_view
    except Exception as exc:
        return _reject(
            outcome,
            f'转换模块不可用：{type(exc).__name__}: {exc}',
        )
    target_vtp = workspace / f'{name}_view.vtp'
    try:  # write the portable VTP file
        conversion = _vtk_view.write_vtp(master, target_vtp)
    except ImportError as _missing_pyvista:
        return _reject(outcome, 'pyvista 未安装（可选依赖 viz），已保留 EnSight 文件')
    except Exception as exc:
        return _reject(
            outcome,
            f'转换失败：{type(exc).__name__}: {exc}',
        )
    byte_count = int((conversion or {}).get('bytes') or 0)
    if byte_count <= 0:
        return _reject(outcome, '转换产物为空（不报成功）')
    try:  # previews must not affect conversion success
        outcome['png'] = render_vtp_to_png(
            master,
            workspace / f'{name}_view.png',
        )
        residual_files = sorted(workspace.glob('*_residuals.json'))
        residual_path = residual_files[0] if residual_files else None
        outcome['report'] = generate_report_figure(
            master,
            workspace / 'report_figure.png',
            residuals_json=residual_path,
            dimension=dimension,
        )
    except Exception as exc:
        _log.warning('[viz] PNG 未生成：%s', exc)
    outcome.update({
        'ok': True,
        'vtp': conversion.get('path', ''),
        'points': conversion.get('points', 0),
        'bytes': byte_count,
    })
    _log.info(
        '[viz] view written: %s (%d points, %.1f MB)',
        outcome['vtp'],
        outcome['points'],
        byte_count / 1e6,
    )
    return outcome


def _open_dataset(pv, source: _Path):
    if _Path(str(source)).suffix.lower() in ('.encas', '.case'):
        from webui import vtk_view as _vtk_view

        return _vtk_view.read_mesh(source)
    return pv.read(str(source))


def _center_plane(pv, dataset):
    """Slice a volumetric dataset through its centre; keep surfaces intact."""
    if not getattr(dataset, 'n_cells', 0) or isinstance(dataset, pv.PolyData):
        return dataset
    try:  # fall back to the whole dataset on planar input
        cut = dataset.slice(normal='z', origin=dataset.center)
    except Exception:
        return dataset
    if cut.n_points > 100:
        return cut
    return dataset


def _default_scalar(mesh, requested: str) -> str:
    if requested:
        return str(requested)
    for label in mesh.array_names:
        if label not in _INTERNAL_ARRAYS:
            return str(label)
    return ''


def _sliced_mesh(
    pv,
    src,
):
    """Open a source and return the mesh prepared for rendering."""
    return _center_plane(pv, _open_dataset(pv, _Path(str(src))))


def render_vtp_to_png(
    vtp_path,
    out_png=None,
    *,
    scalars: str = '',
    size=(1000, 700),
) -> str:
    """Render a result file to PNG off-screen; return '' and log on failure."""
    source = _Path(str(vtp_path))
    if not _has_content(source):
        _log.warning('[viz] no vtp to render: %s', source)
        return ''
    try:  # pyvista is optional
        import pyvista as _pv
    except ImportError as _missing_dependency:
        _log.warning('[viz] pyvista 未安装，跳过 PNG 渲染')
        return ''
    target = _Path(str(out_png)) if out_png else source.with_suffix('.png')
    try:  # rendering failures are reported, never raised
        mesh = _center_plane(_pv, _open_dataset(_pv, source))
        field_name = _default_scalar(mesh, scalars)
        with _closing(
            _pv.Plotter(off_screen=True, window_size=list(size))
        ) as canvas:
            style = (
                {'scalars': field_name, 'cmap': 'turbo', 'show_edges': False}
                if field_name
                else {}
            )
            canvas.add_mesh(mesh, lighting=True, **style)
            canvas.camera_position = 'iso'
            canvas.camera.azimuth = 35
            canvas.camera.elevation = 20
            try:  # scalar bars are cosmetic
                canvas.add_scalar_bar(title=field_name, n_labels=5)
            except Exception as bar_error:
                _log.debug('[viz] scalar bar skipped: %s', bar_error)
            target.parent.mkdir(
                parents=True,
                exist_ok=True,
            )
            canvas.screenshot(str(target))
    except Exception as exc:
        _log.warning('[viz] PNG 渲染失败：%s: %s', type(exc).__name__, exc)
        return ''
    if not _has_content(target):
        _log.warning('[viz] PNG 为空：%s', target)
        return ''
    _log.info('[viz] PNG 写出：%s (%.2f MB)', target, target.stat().st_size / 1e6)
    rendered_path = str(target)
    return rendered_path


def _pick_cjk_font(available_names):
    for family in _CJK_FONT_CANDIDATES:
        if family in available_names:
            return family
    return


def _configure_plot_fonts(matplotlib) -> bool:
    '''Install a CJK-capable sans-serif stack; report whether one exists.'''
    from matplotlib import font_manager as _font_manager

    installed = {entry.name for entry in _font_manager.fontManager.ttflist}
    chosen = _pick_cjk_font(installed)
    stack = ([chosen] if chosen else []) + ['DejaVu Sans', 'sans-serif']
    matplotlib.rcParams['font.family'] = 'sans-serif'
    matplotlib.rcParams['font.sans-serif'] = list(dict.fromkeys(stack))
    matplotlib.rcParams['axes.unicode_minus'] = False
    return bool(chosen)


def _report_labels(cjk_ready: bool) -> dict:
    if cjk_ready:
        return {
            'no_residuals': '无残差记录',
            'render_failed': '{title} 渲染失败',
            'plane_2d': '2D 平面',
        }
    return {
        'no_residuals': 'No residual history',
        'render_failed': '{title} render failed',
        'plane_2d': '2D plane',
    }


def _localized_caption(title: str, labels: dict) -> str:
    return str(title).replace('2D 平面', labels['plane_2d'])


def _is_xy_planar(mesh) -> bool:
    try:  # bounds are unavailable on some exotic datasets
        box = mesh.bounds
        z_span = float(box[5]) - float(box[4])
        xy_span = max(float(box[1]) - float(box[0]), float(box[3]) - float(box[2]))
    except Exception:
        return False
    if z_span <= 0.0:
        return True
    tolerance = max(1e-12, 1e-6 * max(xy_span, z_span))
    return z_span <= tolerance


def _report_views(mesh, dimension: str) -> tuple:
    mode = '2d' if _is_xy_planar(mesh) else dimension
    return views_for(mode)


def _load_residual_series(residuals_json) -> dict:
    if not residuals_json:
        return {}
    path = _Path(str(residuals_json))
    if not path.is_file():
        return {}
    try:  # malformed histories become an empty panel
        payload = _json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    series = {}
    for key, values in payload.items():
        if not isinstance(values, list) or len(values) == 0:
            continue
        numeric = True
        for item in values:
            if not isinstance(item, (int, float)):
                numeric = False
                break
        if numeric:
            series[key] = values
    return series


def _orient_camera(scene, orientation: str) -> None:
    if orientation == 'xy':
        scene.view_xy()
    elif orientation == 'yz':
        scene.view_yz()
    elif orientation == 'xz':
        scene.view_xz()
    else:  # isometric view
        scene.view_isometric()


def generate_report_figure(
    source,
    out_png,
    *,
    residuals_json=None,
    scalars: str = '',
    dpi: int = 200,
    dimension: str = '3d',
) -> str:
    '''Build a report figure from field views and a residual-history panel.

    Planar meshes (negligible Z span) are detected automatically and rendered
    as a single top view even when ``dimension`` was left at its 3D default.
    '''
    src = _Path(str(source))
    if not _has_content(src):
        _log.warning('[viz] no source for the report figure: %s', src)
        return ''
    try:  # plotting dependencies are optional
        import matplotlib as _mpl

        _mpl.use('Agg')
        import matplotlib.pyplot as _plt
        import pyvista as _pv
    except ImportError as _missing_plot:
        _log.warning('[viz] 报表图需要 pyvista+matplotlib：%s', _missing_plot)
        return ''
    target = _Path(str(out_png))
    figure = None
    try:  # every panel degrades independently
        raw_mesh = _open_dataset(_pv, src)
        views = _report_views(raw_mesh, dimension)
        mesh = _center_plane(_pv, raw_mesh)
        field_name = _default_scalar(mesh, scalars)
        cjk_ready = _configure_plot_fonts(_mpl)
        labels = _report_labels(cjk_ready)
        columns = 2
        rows = 1 if len(views) == 1 else 2
        figure = _plt.figure(
            figsize=(12, 6 if rows == 1 else 9),
            facecolor='white',
        )
        for slot, (title, orientation) in enumerate(views, start=1):
            axis = figure.add_subplot(rows, columns, slot)
            caption = _localized_caption(title, labels)
            try:  # a broken view becomes a placeholder
                with _closing(
                    _pv.Plotter(off_screen=True, window_size=[700, 620])
                ) as scene:
                    scene.set_background('white')
                    style = (
                        {'scalars': field_name, 'cmap': 'turbo',
                         'show_edges': False}
                        if field_name
                        else {}
                    )
                    scene.add_mesh(mesh, **style)
                    _orient_camera(scene, orientation)
                    scene.reset_camera()
                    scene.camera.zoom(1.2)
                    scene.camera.zoom(1.15)
                    axis.imshow(scene.screenshot(return_img=True))
                axis.set_title(caption, fontweight='bold', fontsize=10)
            except Exception as exc:
                failure = labels['render_failed'].format(title=caption)
                axis.text(0.5, 0.5, failure, ha='center', va='center')
                _log.warning('[viz] view %s failed: %s', caption, exc)
            axis.axis('off')
        residual_axis = figure.add_subplot(
            rows,
            columns,
            len(views) + 1,
        )
        history = _load_residual_series(residuals_json)
        if history:
            for key, values in history.items():
                residual_axis.semilogy(
                    range(1, len(values) + 1),
                    values,
                    marker='.',
                    label=key,
                )
            residual_axis.set_title('Residuals', fontweight='bold', fontsize=10)
            residual_axis.set_xlabel('Iteration')
            residual_axis.set_ylabel('Residual')
            residual_axis.grid(True, which='both', ls='--', alpha=0.4)
            residual_axis.legend(fontsize='x-small', ncol=2)
        else:  # no numeric residual history
            residual_axis.text(
                0.5,
                0.5,
                labels['no_residuals'],
                ha='center',
                va='center',
            )
            residual_axis.axis('off')
        figure.suptitle(
            f"{field_name or 'field'} · {src.name}",
            fontsize=12,
            fontweight='bold',
        )
        figure.tight_layout(rect=(0, 0, 1, 0.96))
        target.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        figure.savefig(str(target), dpi=int(dpi))
    except Exception as exc:
        _log.warning('[viz] 报表图失败：%s: %s', type(exc).__name__, exc)
        if figure is not None:
            _plt.close(figure)
        return ''
    _plt.close(figure)
    if not _has_content(target):
        return ''
    _log.info(
        '[viz] report figure: %s (%.2f MB)',
        target,
        target.stat().st_size / 1e6,
    )
    rendered_path = str(target)
    return rendered_path


def views_for(
    dimension: str,
) -> tuple:
    """Return the camera panels appropriate for the requested dimension."""
    token = str(dimension or '').strip().lower()
    return _VIEW_2D if token.startswith('2') else _VIEWS_3D
