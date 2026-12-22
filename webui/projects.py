"""Project layout for the WebUI: pure functions, no NiceGUI, no UI state.

Why this module exists
    The workspace needs a project tree (``projects/<name>/{inputs,yaml,runs,reports}``) that is
    *decidable in tests*. Everything that can be wrong here - a name that escapes the root, an import
    that lands outside ``inputs/``, a half-copied file that looks complete, a run directory that
    collides within the same second - is a plain function, so it is locked in
    ``tests/test_webui_projects.py`` rather than discovered by clicking.

Hard constraints from the repository (verified, see the plan):
    * ``paths.guard_output_dir`` refuses any output directory inside the work tree that is NOT
      gitignored, so everything here lives under ``projects/``, which is ignored (``.gitignore:41``).
    * Existing ``projects/<name>`` folders belong to the Tk GUI, where the project folder IS the
      output dir. They have no ``project.json``, so ``list_projects`` skips them: this module never
      adopts, rewrites or migrates them.

Nothing in this file writes outside the project directory it was given.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
from pathlib import Path

#: Where projects live, relative to the repository root the server runs in.
PROJECTS_ROOT = Path("projects")

#: The four subdirectories every WebUI-owned project has.
SUBDIRS = ("inputs", "yaml", "runs", "reports")

#: Marker file: its presence is what makes a directory a *WebUI-owned* project.
MARKER = "project.json"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: A copy is refused when it would leave less than this multiple of the file size free.
FREE_SPACE_RATIO = 1.1


class ProjectError(Exception):
    """Raised for anything the caller did wrong (bad name, missing source, no space)."""


def project_root(root: Path | str | None = None) -> Path:
    return Path(str(root)) if root is not None else PROJECTS_ROOT


def check_name(name: str) -> str:
    """Return a validated project name or raise. Path separators and dot-names are refused."""
    n = (name or "").strip()
    if not n:
        raise ProjectError("项目名不能为空")
    if "/" in n or "\\" in n or n in (".", "..") or n.startswith("."):
        raise ProjectError(f"项目名不能包含路径分隔符或以点开头：{name!r}")
    if not _NAME_RE.match(n):
        raise ProjectError("项目名只能是字母、数字、点、下划线、连字符（1-64 个字符）")
    return n


def project_dir(name: str, root: Path | str | None = None) -> Path:
    return project_root(root) / check_name(name)


def create_project(name: str, root: Path | str | None = None) -> Path:
    """Create the four subdirectories plus the marker. Idempotent: an existing marker is kept."""
    p = project_dir(name, root)
    (p / "inputs").mkdir(parents=True, exist_ok=True)
    (p / "yaml").mkdir(exist_ok=True)
    (p / "runs").mkdir(exist_ok=True)
    (p / "reports").mkdir(exist_ok=True)
    marker = p / MARKER
    if not marker.is_file():
        marker.write_text(json.dumps({
            "name": name,
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
            "schema": 1,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def is_project(p: Path) -> bool:
    return (Path(p) / MARKER).is_file()


def list_projects(root: Path | str | None = None) -> list:
    """WebUI-owned projects only, newest marker first. Tk folders are skipped, not adopted."""
    base = project_root(root)
    if not base.is_dir():
        return []
    out = []
    for d in base.iterdir():
        if not d.is_dir() or not is_project(d):
            continue
        try:
            meta = json.loads((d / MARKER).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a corrupt marker must not hide the folder silently
            meta = {"name": d.name, "error": "marker unreadable"}
        out.append({"name": meta.get("name") or d.name, "path": d,
                    "created": meta.get("created", ""),
                    "error": meta.get("error", "")})
    out.sort(key=lambda r: (r["created"], r["name"]), reverse=True)
    return out


def safe_join(root: Path | str, rel: str) -> Path:
    """Join ``rel`` under ``root`` and prove the result stays inside it."""
    base = Path(str(root)).resolve()
    if not rel or str(rel).strip() in ("", ".", ".."):
        raise ProjectError(f"非法相对路径：{rel!r}")
    candidate = Path(str(rel))
    if candidate.is_absolute():
        raise ProjectError(f"只接受相对路径：{rel!r}")
    target = (base / candidate).resolve()
    if target != base and base not in target.parents:
        raise ProjectError(f"路径越界：{rel!r} 不在 {base} 内")
    return target


def resolve_source(project: Path | str, src: str) -> Path:
    """Resolve ``src`` to an existing file. Relative paths try the PROJECT first, then the repo root.

    Both bases are needed because people type "tests/test_case/airfoil.scdoc" (relative to the repo, the
    way the CLI sees it) and "inputs/airfoil.scdoc" (relative to the project, the way the UI sees it). One
    rule that accepts both - and always reports which file it picked - is friendlier than guessing wrong.
    """
    raw = Path(str(src).strip()).expanduser()
    if not str(src).strip():
        raise ProjectError("路径为空")
    if raw.is_absolute():
        if not raw.is_file():
            raise ProjectError(f"源文件不存在或不是文件：{raw}")
        return raw
    candidates = [Path(str(project)) / raw, Path.cwd() / raw]
    for cand in candidates:
        try:
            if cand.is_file():
                return cand.resolve()
        except OSError:
            continue
    tried = "；".join(str(c) for c in candidates)
    raise ProjectError(f"相对路径找不到文件：{src}（已尝试：{tried}）")


def import_file(project: Path | str, src: str, *,
                free_ratio: float = FREE_SPACE_RATIO,
                copy_fn=None) -> dict:
    """Copy a local file into ``<project>/inputs/``. Returns a summary dict.

    The copy goes to a ``.part`` sibling and is renamed only after it finished, so an interrupted
    copy can never masquerade as a complete input. A name collision gets a numeric suffix instead of
    overwriting - the older input may be what an existing YAML points at.
    """
    p = Path(str(project))
    if not is_project(p):
        raise ProjectError(f"不是 WebUI 项目（缺 {MARKER}）：{p}")
    source = resolve_source(p, src)
    size = source.stat().st_size
    if size <= 0:
        raise ProjectError(f"源文件为空：{source}")

    dest_dir = p / "inputs"
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        free = shutil.disk_usage(str(dest_dir)).free
    except OSError:
        free = None
    if free is not None and free < size * free_ratio:
        raise ProjectError(
            f"磁盘余量不足：需要约 {size / 1e6:.1f} MB（含 {free_ratio:g} 倍余量），"
            f"当前仅剩 {free / 1e6:.1f} MB")

    dest = dest_dir / source.name
    n = 1
    while dest.exists():
        dest = dest_dir / f"{source.stem}_{n}{source.suffix}"
        n += 1

    part = dest.with_name(dest.name + ".part")
    copier = copy_fn or shutil.copy2
    try:
        copier(str(source), str(part))
        os.replace(part, dest)
    except Exception:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    return {"dest": dest, "name": dest.name, "bytes": size}


def new_run_dir(project: Path | str, *, now: datetime.datetime | None = None,
                subdir: str = "runs") -> Path:
    """``<subdir>/<YYYYmmdd-HHMMSS>_<pid>`` - sortable, unique across concurrent servers.

    ``subdir`` exists so runs that belong to no project still land in their own ignored folder
    instead of inventing a second naming scheme.
    """
    p = Path(str(project))
    runs = p / str(subdir)
    runs.mkdir(parents=True, exist_ok=True)
    ts = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    base = f"{ts}_{os.getpid()}"
    dest = runs / base
    n = 1
    while dest.exists():
        dest = runs / f"{base}_{n}"
        n += 1
    dest.mkdir(parents=True)
    # ABSOLUTE on purpose: this path ends up inside YAML (output_dir) and is later resolved against the
    # YAML's own directory. Handing back a relative one produced
    #   runs/<ts>/projects/<p>/runs/<ts>   (a doubled path, seen in a real run).
    return dest.resolve()


def write_run_json(run_dir: Path | str, **fields) -> Path:
    p = Path(str(run_dir))
    p.mkdir(parents=True, exist_ok=True)
    data = dict(fields)
    data.setdefault("updated", datetime.datetime.now().isoformat(timespec="seconds"))
    target = p / "run.json"
    tmp = target.with_name("run.json.part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


def update_run_json(run_dir: Path | str, **fields) -> Path:
    """Merge fields into ``run.json`` atomically, preserving existing status/pid/etc.

    ``write_run_json`` is deliberately a full replacement (the runner owns the lifecycle
    fields).  Result/report metadata arrives after that and must not erase them.
    """
    p = Path(str(run_dir))
    p.mkdir(parents=True, exist_ok=True)
    data = read_run_json(p)
    data.update(fields)
    data["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    target = p / "run.json"
    tmp = target.with_name("run.json.part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


def read_run_json(run_dir: Path | str) -> dict:
    target = Path(str(run_dir)) / "run.json"
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def list_runs(project: Path | str) -> list:
    """Run directories, newest name first, each with its ``run.json`` merged in."""
    runs = Path(str(project)) / "runs"
    if not runs.is_dir():
        return []
    out = []
    for d in sorted([x for x in runs.iterdir() if x.is_dir()], reverse=True):
        rec = read_run_json(d)
        rec.setdefault("run_dir", str(d))
        rec.setdefault("name", d.name)
        out.append(rec)
    return out


def _contained(root: Path | str, path: Path | str) -> Path:
    """Resolve ``path`` and prove it is strictly inside ``root``."""
    base = Path(str(root)).resolve()
    target = Path(str(path)).resolve()
    if target == base or base not in target.parents:
        raise ProjectError(f"路径越界：{target} 不在 {base} 内")
    return target


def _owned_project(path: Path | str, root: Path | str | None = None) -> Path:
    p = _contained(project_root(root), path)
    if not is_project(p):
        raise ProjectError(f"不是 WebUI 项目（缺 {MARKER}）：{p}")
    return p


def rename_project(path: Path | str, new_name: str,
                   root: Path | str | None = None) -> Path:
    """Rename a WebUI project; refuse a collision and keep the marker name in sync."""
    p = _owned_project(path, root)
    target = project_root(root) / check_name(new_name)
    target = target.resolve()
    if target.exists():
        raise ProjectError(f"目标项目已存在：{target.name}")
    os.replace(str(p), str(target))
    marker = target / MARKER
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    data["name"] = target.name
    marker.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return target


def delete_project(path: Path | str, root: Path | str | None = None) -> None:
    """Delete a WebUI project tree. Refuses the root and non-owned folders."""
    p = _owned_project(path, root)
    shutil.rmtree(p)


def project_file(project: Path | str, path: Path | str,
                 root: Path | str | None = None) -> Path:
    """A regular file strictly inside ``project`` (for rename/delete)."""
    p = _owned_project(project, root)
    target = _contained(p, path)
    if not target.is_file():
        raise ProjectError(f"文件不存在：{target}")
    return target


def rename_project_file(project: Path | str, path: Path | str,
                        new_name: str, root: Path | str | None = None) -> Path:
    target = project_file(project, path, root)
    name = str(new_name or "").strip()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ProjectError(f"非法文件名：{new_name!r}")
    dest = target.with_name(name)
    if dest.exists():
        raise ProjectError(f"目标文件已存在：{name}")
    os.replace(str(target), str(dest))
    return dest


def delete_project_file(project: Path | str, path: Path | str,
                        root: Path | str | None = None) -> None:
    project_file(project, path, root).unlink()


def tree_nodes(recs, selected=None, runs_by_path=None) -> list:
    """One node per project with its inputs / yaml / runs, newest first.

    Pure over the filesystem + an injected ``runs_by_path`` so the hierarchy is testable without NiceGUI.
    """
    out = []
    for rec in recs or []:
        path = Path(str(rec.get("path")))
        inputs = sorted(p for p in (path / "inputs").glob("*") if p.is_file()) \
            if (path / "inputs").is_dir() else []
        yamls = sorted((path / "yaml").glob("*.yaml")) if (path / "yaml").is_dir() else []
        plans = sorted((path / "plans").glob("*.md")) if (path / "plans").is_dir() else []
        meshes = sorted(list((path / "mesh").rglob("*.msh.h5"))
                        + list((path / "mesh").rglob("*.cas.h5"))) \
            if (path / "mesh").is_dir() else []
        runs = list((runs_by_path or {}).get(str(path)) or [])
        out.append({
            "name": rec.get("name") or path.name,
            "path": str(path),
            "selected": str(path) == str(selected or ""),
            "inputs": [str(p) for p in inputs],
            "yamls": [str(p) for p in yamls],
            "meshes": [str(p) for p in meshes],
            "plans": [str(p) for p in plans],
            "runs": runs,
        })
    return out
