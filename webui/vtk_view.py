"""LEGACY: 3D preview module; supported path is SpaceClaim/external viewer. EnSight export -> VTP for the 3D view.

Why this module exists (measured, not assumed)
    This Fluent build has NO VTK export: ``sess.tui.file.export`` has 27 entries and ``vtk`` is not one of
    them, and ``ti-menu-load-string "file/export/vtk ..."`` returns WITHOUT error while writing zero bytes -
    the most dangerous kind of success. EnSight, however, works: exporting ``.tmp/ens`` produced
    ``ens.encas`` (134 B), ``ens.geo`` (18.4 MB), ``ens.vel`` (3.7 MB).

    But VTK cannot read Fluent's case file as written: it contains ``model: "ens.geo"`` WITH quotes, and
    vtkGenericEnSightReader then looks for a file literally named ``"ens.geo"``. So the case file is
    sanitised (quotes stripped from file references) before reading. That is the one transform this module
    must get right, and it is pure text, so it is tested without Fluent or VTK.

The rest converts the reader's multiblock output into ONE point-data mesh and writes ``.vtp``, which is what
a vtk.js front end can fetch.
"""
from __future__ import annotations

import re
from pathlib import Path

#: Lines that reference a file by name in an EnSight case file.
_FILE_LINE = re.compile(r"^(\s*[A-Za-z][A-Za-z0-9 _-]*\s*:\s*)(?:\"([^\"]+)\"|(\S+))\s*$",
                        re.MULTILINE)


def sanitize_ensight_case(text: str) -> str:
    """Strip quotes around file references in a legacy EnSight case file.

    ``model: "ens.geo"`` -> ``model: ens.geo``. Quoted words that are NOT file references (``type: "ensight"``
    style) are left alone, because the reader accepts those and rewriting them could change semantics.
    """
    out_lines = []
    for line in str(text or "").splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if low.startswith(("model:", "data:", "variable:")) or low.startswith("vector per node"):
            # only the trailing quoted token is a filename
            out_lines.append(re.sub(r'"([^"]+)"', r"\1", line))
        else:
            out_lines.append(line)
    return "\n".join(out_lines) + ("\n" if text and text.endswith("\n") else "")


def prepare_case(encas_path, workdir=None) -> Path:
    """Write a sanitised copy of the case file next to the originals and return its path.

    Kept in the same directory because the file names inside are relative; the name is stable so repeated
    reads reuse it.
    """
    src = Path(str(encas_path)).resolve()
    target_dir = Path(str(workdir)).resolve() if workdir else src.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    text = src.read_text(encoding="utf-8", errors="replace")
    clean = sanitize_ensight_case(text)
    out = target_dir / (src.stem + "_vtkcase" + src.suffix)
    out.write_text(clean, encoding="utf-8")
    return out


def read_mesh(encas_path):
    """Read the EnSight data as ONE ``pyvista`` mesh (blocks merged), or raise with a reason."""
    import pyvista as pv
    import vtk

    case = prepare_case(encas_path)
    reader = vtk.vtkGenericEnSightReader()
    reader.SetCaseFileName(str(case))
    reader.Update()
    raw = reader.GetOutput()
    wrapped = pv.wrap(raw)
    blocks = list(wrapped) if hasattr(wrapped, "n_blocks") else [wrapped]
    blocks = [b for b in blocks if getattr(b, "n_points", 0)]
    if not blocks:
        raise RuntimeError("EnSight reader returned no points（导出可能只含网格或 case 清洗失败）")
    mesh = blocks[0] if len(blocks) == 1 else blocks[0].merge(blocks[1:])
    return mesh


def write_vtp(encas_path, out_path, *, arrays=None) -> dict:
    """Convert an EnSight export to ``.vtp``; returns ``{"path", "points", "arrays"}``."""
    mesh = read_mesh(encas_path)
    target = Path(str(out_path)).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    keep = [a for a in (arrays or []) if a in mesh.array_names]
    if keep and len(keep) != len(mesh.array_names):
        mesh = mesh.copy()
        for name in list(mesh.array_names):
            if name not in keep:
                mesh.remove_array(name)
    # .vtp is POLYDATA; a volume grid (487k cells here) cannot be stored in it - pyvista raises
    # "Invalid file extension '.vtp' for UnstructuredGrid". .vtu holds the volume; .vtp gets the surface.
    if target.suffix.lower() == ".vtp":
        mesh = mesh.extract_surface(algorithm="dataset_surface")  # 显式：默认值将来会变
    mesh.save(str(target))
    return {"path": str(target), "points": int(mesh.n_points),
            "arrays": list(mesh.array_names), "bytes": target.stat().st_size}
