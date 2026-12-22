'''Prepare Fluent results and render coloured slices with PyVista.

The heavy VTK work is kept outside the WebUI process by the companion workers.
Fluent case files are not directly readable by PyVista, so an EnSight bundle
is the interchange format: ``.encas`` masters are copied to sibling ``.case``
files and any quoted file references are stripped before reading.
'''
from __future__ import annotations  # keep annotations as postponed strings

import pathlib as _pathlib
import shutil as _shutil
from typing import (
    Optional,
    Tuple,
)

Path = _pathlib.Path

_ENSIGHT_MASTERS = frozenset(('.encas', '.case', '.ensight'))
_NATIVE = frozenset(('.vtu', '.vti', '.vtk', '.ply', '.stl'))
_CASE_SUFFIXES = frozenset(('.cas', '.cas.h5', '.msh', '.msh.h5'))
_QUOTED_MASTER_SUFFIXES = frozenset(('.encas', '.case'))

DEFAULT_EXPORT_VARIABLES = (
    'pressure',
    'velocity-magnitude',
)


class _CaseLocator:
    """Resolve one result path to the form the VTK reader accepts."""

    __slots__ = ('source', 'suffix', 'folded_name')

    def __init__(self, raw_path):
        self.source = Path(str(raw_path))
        self.suffix = self.source.suffix.lower()
        self.folded_name = self.source.name.lower()

    def locate(self) -> Tuple[
        Optional[Path],
        str,
    ]:
        if not self.source.is_file():
            return None, f'未找到结果文件：{self.source}'
        native_markers = ('.cas.h5', '.msh.h5', '.cas', '.msh')
        if self.folded_name.endswith(native_markers) or self.suffix in _CASE_SUFFIXES:
            notice = (
                'Fluent 原生 case 不能被 PyVista 直接读取；请先在 Fluent 里导出 EnSight：'
                'file/export/ensight <name>.encas（会生成 .geo/.vel）'
            )
            return None, notice
        if self.suffix == '.encas':
            alias = self.source.with_suffix('.case')
            if not alias.is_file():
                _shutil.copyfile(self.source, alias)
            return alias, ''
        if self.suffix in _ENSIGHT_MASTERS or self.suffix in _NATIVE:
            return self.source, ''
        return None, f'不支持的结果格式：{self.source.suffix}（需要 .encas/.case/.vtu）'


def export_ensight(
    sess,
    out_path: str,
    variables=DEFAULT_EXPORT_VARIABLES,
) -> Path:
    """Ask Fluent for an EnSight bundle with explicit scalar variables."""
    destination = Path(str(out_path))
    destination.parent.mkdir(parents=True, exist_ok=True)
    selected = [str(item) for item in (variables or ())]
    sess.tui.file.export.ensight(str(destination), *selected)
    return destination


def prepare_case(case_path: str) -> Tuple[
    Optional[Path],
    str,
]:
    '''Return a PyVista-readable path and an empty problem note on success.'''
    return _CaseLocator(case_path).locate()


def _discard_quoted_refs(raw_path):
    '''Return a readable master whose file references contain no quotes.'''
    origin = Path(str(raw_path))
    if origin.suffix.lower() not in _QUOTED_MASTER_SUFFIXES:
        return origin
    body = origin.read_text(encoding='utf-8', errors='ignore')
    if '"' not in body:
        return origin
    sibling = origin.with_name(f'{origin.stem}_clean.case')
    sibling.write_text(body.replace('"', ''), encoding='utf-8')
    return sibling


_clean_ensight_paths = _discard_quoted_refs


def read_mesh(
    case_path: str,
):
    '''Read a prepared result into a PyVista object, or return why not.'''
    located, problem = prepare_case(case_path)
    if located is None:
        return None, problem
    try:  # pyvista is an optional extra
        import pyvista as _pv
    except ImportError as exc:
        return None, f'读取失败：{type(exc).__name__}: {exc}'
    readable = _discard_quoted_refs(located)
    try:  # reader failures become data, not exceptions
        dataset = _pv.read(str(readable))
    except Exception as exc:
        return None, f'读取失败：{type(exc).__name__}: {exc}'
    return dataset, ''


def _flatten(dataset):
    '''Merge EnSight's MultiBlock container into one dataset when possible.'''
    import pyvista as _pv

    if not isinstance(dataset, _pv.MultiBlock):
        return dataset
    usable = []
    for block in dataset:
        if block is not None and getattr(block, 'n_cells', 0):
            usable.append(block)
    if not usable:
        return
    if len(usable) == 1:
        return usable[0]
    try:  # some blocks cannot be merged cleanly
        merged = usable[0].merge(usable[1:])
    except Exception:
        return usable[0]
    return merged


def _pick_array(
    mesh,
    variable: str,
) -> Optional[str]:
    """Find the requested field using a forgiving case-insensitive match."""
    needle = str(variable or '').lower()
    if not needle:
        return
    for raw_name in mesh.array_names:
        candidate = str(raw_name)
        folded = candidate.lower()
        if needle in folded or folded in needle:
            return candidate
    return


def _vector_to_magnitude(mesh, field_name: str) -> str:
    '''Derive a scalar magnitude when the selected field is a 3-vector.'''
    try:  # vector fields are common in EnSight exports
        import numpy as _numpy

        samples = _numpy.asarray(mesh[field_name])
        if samples.ndim != 2 or samples.shape[1] != 3:
            return field_name
        derived = f'{field_name}_magnitude'
        magnitude = _numpy.linalg.norm(samples, axis=1)
        mesh.point_data[derived] = magnitude
        return derived
    except Exception:
        return field_name


def _append_scalar_range(mesh, field_name: str, info: Optional[dict]) -> None:
    if info is None:
        return
    try:  # metadata is best effort
        import numpy as _numpy

        samples = _numpy.asarray(mesh[field_name], dtype=float)
        low = float(_numpy.nanmin(samples))
        high = float(_numpy.nanmax(samples))
        info.update({'array': field_name, 'vmin': low, 'vmax': high})
    except Exception:
        return


def _center_slice(mesh):
    '''Take a centred Z slice when the dataset spans a volume.'''
    box = mesh.bounds
    thickness = box[5] - box[4]
    if thickness <= 1e-9:
        return mesh
    middle = 0.5 * (box[4] + box[5])
    try:  # keep the unsliced mesh if the slice fails
        plane = mesh.slice(normal='z', origin=(0.0, 0.0, middle))
    except Exception:
        return mesh
    return plane


def render_contour(
    case_path: str,
    out_path: str,
    variable: str = 'pressure',
    *,
    cmap: str = 'coolwarm',
    info: Optional[dict] = None,
) -> Tuple[
    Optional[Path],
    str,
]:
    '''Colour a result slice by ``variable`` and write a PNG preview.'''
    import pyvista as _pv

    loaded, problem = read_mesh(case_path)
    if loaded is None:
        return (None, problem)
    mesh = _flatten(loaded)
    if mesh is None or getattr(mesh, 'n_cells', 0) < 1:
        return None, '结果文件里没有网格单元'
    chosen = _pick_array(mesh, variable)
    if chosen is None:
        visible = list(mesh.array_names)[:10]
        return None, f'结果里没有 {variable!r} 字段；可用字段：{visible}'
    chosen = _vector_to_magnitude(mesh, chosen)
    _append_scalar_range(mesh, chosen, info)
    view = _center_slice(mesh)
    output = Path(str(out_path))
    output.parent.mkdir(parents=True, exist_ok=True)
    _pv.OFF_SCREEN = True
    canvas = _pv.Plotter(off_screen=True, window_size=(1200, 800))
    try:  # always release the VTK plotter
        canvas.add_mesh(
            view,
            scalars=chosen,
            cmap=cmap,
            show_scalar_bar=True,
            scalar_bar_args={
                'title': str(chosen),
                'vertical': True,
                'title_font_size': 12,
            },
        )
        canvas.add_text(str(chosen), position='upper_left', font_size=10)
        canvas.camera_position = 'xy'
        canvas.screenshot(str(output))
    except Exception:
        canvas.close()
        raise
    canvas.close()
    if not output.is_file() or output.stat().st_size < 1000:
        return None, f'渲染完成但没有写出图片：{output}'
    return output, ''


def default_out_dir(
    project_path: str,
) -> Path:
    '''Directory under a project where rendered artifacts are collected.'''
    directory = Path(str(project_path)) / 'reports'
    directory.mkdir(parents=True, exist_ok=True)
    return directory
