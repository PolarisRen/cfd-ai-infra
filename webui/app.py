"""WebUI 工作台：项目/文件管理 → 配置编辑与校验 → 执行 → 产物与基础报告。

原则：
1. YAML 是唯一事实来源，UI 不持有计划状态（编辑框内容 = 文件内容）。
2. 唯一加载入口：cfdautopipe.config.load_and_validate。
3. 唯一执行前门：cfdautopipe.service.execute。
4. 后台任务一律 run.io_bound；后台线程不得碰 UI，事件走**每页私有**队列。
5. 保存 = 先备份、再验证、后原子替换；验证不过就拒绝写。
6. **物理模型上下文不是自动的**：提取要启动 Fluent（实测约 50 秒/次），必须显式点击 + 缓存；
   **提取失败/为空必须当失败**，不能在界面上显示"已加载"。
"""
import copy
import json
import os
import datetime
import queue
from pathlib import Path

from nicegui import ui, run
import yaml

from cfdautopipe import fluent_mesh
from cfdautopipe.config import (SimulationConfig, load_and_validate,
                                normalize_config)
from cfdautopipe.preflight import run_ready
from cfdautopipe.service import list_case_context, to_config_dict
from cfdautopipe.service.artifacts import yaml_with_header

from webui.projects import (
    PROJECTS_ROOT, ProjectError, create_project, delete_project,
    delete_project_file, import_file, list_projects, list_runs, new_run_dir,
    rename_project, rename_project_file, resolve_source, tree_nodes,
    update_run_json)
from webui.edit_history import EditHistory
from webui.run_progress import latest_progress, progress_label
from webui.run_view import report_url, summarize_run
from webui import zone_cache
from webui.runner import CANCELLED, DONE, RUNNING, start_yaml_run
from webui.report_ui import (LITERATURE_NOTICE, generate_base_report,
                             reports_dir)
from cfdautopipe.validation import validate_config
from cfdautopipe import mesh_expert, mesh_loop
from webui import fluent_reflect, params, viewer
from webui.summary import diff_rows as summary_diff_rows
from webui import picker
from webui.yaml_store import (create_yaml_text, save_yaml_text,  # noqa: F401
                              validate_text as _validate_text)

OUTPUT_ROOT = Path("output")
EXAMPLES_ROOT = Path("examples")
#: 没有项目归属的运行也各占一个目录（projects/ 已被 gitignore）
# /runs/<x> serves projects/<x>. A custom route instead of add_static_files: the static mount
# answered 404 for a file that exists (measured), while a route is explicit, supports HEAD and lets us
# refuse path traversal ourselves.
from nicegui import app  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402

_PROJECTS_DIR = Path("projects").resolve()


@app.api_route(viewer.MOUNT + "/{path:path}", methods=["GET", "HEAD"])
def serve_run_file(path: str):
    target = (_PROJECTS_DIR / path).resolve()
    if not target.is_relative_to(_PROJECTS_DIR):
        return JSONResponse({"error": "Access denied"}, status_code=403)
    if not target.is_file():
        return JSONResponse({"error": "File not found", "path": str(target)}, status_code=404)
    return FileResponse(target)
RUNS_ROOT = Path("projects") / "webui_runs"
#: 反射快照缓存（projects/ 已被 gitignore）
SNAPSHOT_CACHE = Path("projects") / ".cache"
BAK_DIRNAME = ".bak"
MAX_LEAVES_PER_DIR = 100

def default_baseline(name: str = "webui_config", dimension: str = "3d",
                     geometry_file=None) -> dict:
    """A COMPLETE config dict for a fresh WebUI draft.

    ``SimulationConfig.from_dict({"name": ...})`` fills every section, so the
    initial draft is a legal, editable config rather than a partial section.
    """
    try:
        data = to_config_dict(SimulationConfig.from_dict(
            {"name": str(name) or "webui_config"}))
    except Exception:  # noqa: BLE001 - never let a baseline failure block the page
        data = {"name": str(name) or "webui_config"}
    data["name"] = str(name) or "webui_config"
    if dimension:
        data["dimension"] = str(dimension)
    if geometry_file:
        geo = data.get("geometry")
        if not isinstance(geo, dict):
            geo = data["geometry"] = {}
        geo["file"] = str(geometry_file)
    return data


def zone_mismatches(data: dict, known_zones) -> list:
    """Boundary/force zone names in ``data`` that are absent from ``known_zones``."""
    if not known_zones:
        return []
    known = {str(z) for z in known_zones}
    used = []
    bnd = (data or {}).get("boundary") or {}
    if isinstance(bnd, dict):
        for k in (bnd.get("boundaries") or {}):
            used.append(str(k))
    res = (data or {}).get("results") or {}
    if isinstance(res, dict):
        for name in (res.get("forces") or []):
            used.append(str(name))
    return [u for u in used if u not in known]


def yaml_syntax_error(text: str) -> str:
    """``""`` when the buffer parses, else a one-line reason."""
    try:
        yaml.safe_load(text or "")
        return ""
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


def format_diff_markdown(rows, limit: int = 60) -> str:
    """Render ``summary.diff_rows`` output as a fenced diff block."""
    items = list(rows or [])
    if not items:
        return ""
    lines_ = []
    for row in items[:limit]:
        if isinstance(row, dict):
            path = str(row.get("path") or row.get("key") or "?")
            old = row.get("old", row.get("before", "（不存在）"))
            new = row.get("new", row.get("after", ""))
        else:
            path, old, new = str(row), "", ""
        lines_.append(f"- {path}: {old} ➔ {new}")
    body = "```diff\n" + "\n".join(lines_) + "\n```"
    if len(items) > limit:
        body += f"\n\n（还有 {len(items) - limit} 项未显示）"
    return body

_ID_DIR = "D::"
_ID_FILE = "F::"
_ID_MORE = "M::"

#: 进程内边界缓存：(路径, dimension) -> ctx。不含页面状态，因为 Fluent 启动是进程级开销。
#: 注意：这里缓存的是**成功**的上下文；失败不缓存，避免一次失败永久锁死。
_zone_cache: dict = {}


# ---------------------------------------------------------------------------
# 纯函数（可单测）
# ---------------------------------------------------------------------------

def _is_noise_part(part: str) -> bool:
    low = str(part).lower()
    noise = ("probe", "regress", "reverify", "bad_zone", "l2_", "b6_",
             "prime_e2e", "prime_v3b", "capping", "internal_duct", "platform_naca")
    return (low.startswith(".") or low.startswith("_")
            or low.startswith("probe_") or low.startswith("test_")
            or any(m in low for m in noise)
            or low == "__pycache__" or low in {".venv", ".git"})


def _list_output_tree(root: Path) -> list[Path]:
    if not root.exists():
        return []
    out = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        if any(_is_noise_part(part) for part in rel.parts):
            continue
        out.append(p)
    return sorted(out)


def _read_text_preview(path: Path, limit: int = 8000) -> str:
    suffix = path.suffix.lower()
    if suffix in {".json", ".yaml", ".yml", ".txt", ".csv", ".log", ".md"}:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[:limit]
        except OSError as exc:
            return f"读取失败：{exc}"
    return f"（{suffix} 文件，暂不支持预览）"


def _tree_signature(files: list[Path]) -> tuple:
    newest = 0.0
    for f in files[-500:]:
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            continue
    return (len(files), round(newest, 3))


def build_tree_nodes(root: Path, max_per_dir: int = MAX_LEAVES_PER_DIR):
    """Group files by directory for ui.tree. Returns ``(nodes, id_to_path)``.

    Directories carry their file count and their newest file first. A directory above the cap shows
    the newest ``max_per_dir`` plus a "… another N" row, so the widget count stays bounded without
    pretending the rest do not exist. Node ids are prefixed so a directory or the "more" row can
    never be mistaken for a file.
    """
    files = _list_output_tree(root)
    buckets: dict = {}
    for f in files:
        try:
            rel = f.relative_to(root)
        except ValueError:
            rel = Path(f.name)
        buckets.setdefault(rel.parent.as_posix(), []).append(f)

    nodes, id_to_path = [], {}
    for d in sorted(buckets, key=lambda k: (k != ".", k.lower())):
        def _mtime(p, _d=d):
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0

        items = sorted(buckets[d], key=_mtime, reverse=True)
        shown = items[:max_per_dir]
        children = []
        for f in shown:
            node_id = _ID_FILE + str(f)
            children.append({"id": node_id, "label": f.name})
            id_to_path[node_id] = f
        if len(items) > len(shown):
            more = _ID_MORE + d
            children.append({"id": more,
                             "label": f"… 另有 {len(items) - len(shown)} 个（只显示最新 "
                                      f"{len(shown)} 个）"})
            id_to_path[more] = None
        label = "（根目录）" if d == "." else f"{d}/"
        nodes.append({"id": _ID_DIR + d, "label": f"{label}  ({len(items)})",
                      "children": children})
        id_to_path[_ID_DIR + d] = None
    return nodes, id_to_path


def zones_from_ctx(ctx) -> tuple[list[str], dict]:
    """``(zones, zone_types)`` from a list_case_context / import_geometry result.

    ``list_case_context`` documents ``{"zones", "reports"}`` but also fills ``zone_types``; a geometry
    import returns ``face_zones``. An EMPTY result is not success - the caller must treat it as a
    failed extraction, because the launcher can fail and still return empty lists (measured: 51 s,
    zero zones, the real error swallowed into a log line).
    """
    if not isinstance(ctx, dict):
        return [], {}
    zt = dict(ctx.get("zone_types") or {})
    zones = list(ctx.get("zones") or [])
    if not zones and ctx.get("face_zones"):
        zones = list(ctx["face_zones"])
    if not zones and zt:
        zones = list(zt.keys())
    if not zt and zones:
        zt = {str(z): "" for z in zones}
    return [str(z) for z in zones], {str(k): str(v) for k, v in zt.items()}


def is_geometry_path(path) -> bool:
    """A CAD file goes through the meshing importer, not the case reader."""
    return Path(str(path)).suffix.lower() in {".scdoc", ".step", ".stp", ".x_t", ".xt", ".iges", ".igs"}


def parse_manual_zones(text: str) -> list:
    """Comma / semicolon / whitespace separated boundary names, trimmed, deduped, order kept."""
    out, seen = [], set()
    for chunk in str(text or "").replace("；", ",").replace(";", ",").replace("\n", ",").split(","):
        for token in chunk.split():
            n = token.strip().strip("'\"")
            if n and n not in seen:
                seen.add(n)
                out.append(n)
    return out


def resolve_zones(extracted, manual_text: str = ""):
    """``(zones, source)`` with source in ``{"fluent", "manual", "none"}``.

    Extracted names win when they exist: they came from the live model. Manual names are the documented
    fallback for the case where the extractor returns nothing (measured: the launcher can fail and return
    empty lists). "none" is a distinct state, not an empty success - the UI warns on it.
    """
    zones = [str(z) for z in (extracted or []) if str(z).strip()]
    if zones:
        return zones, "fluent"
    manual = parse_manual_zones(manual_text)
    if manual:
        return manual, "manual"
    return [], "none"


@ui.page("/")
def index() -> None:
    ui.add_css("""
    .panel { border: 1px solid #e2e8f0; border-radius: 12px; background: #ffffff;
             box-shadow: 0 1px 3px rgba(15, 23, 42, .07); }
    .q-page { background: #eef2f7; }
    .status-dot { font-size: 8px; margin-right: 2px; }
    """)
    ui.label("CFDAutoPipe WebUI · 工作台").classes("text-xl font-bold p-2")

    # ---- 配置 / 执行 双模式 ----
    # 配置：物理模型上下文 + 参数表/YAML 编辑 + 保存（没有运行入口）
    # 执行：运行/终止 + 步骤 + 终端 + 报告（没有编辑器入口）
    # 通过"按组显示/隐藏"实现：元素仍存在，只是不在该模式出现——比把整页拆成两份风险低得多。
    mode = {"name": "plan"}
    plan_only = []
    exec_only = []
    with ui.row().classes("items-center gap-2 px-2 pb-2"):
        mode_toggle = ui.toggle({"plan": "配置", "exec": "执行"}, value="plan")
        mode_hint = ui.label("配置模式：编辑与校验配置（运行入口在执行模式）").classes(
            "text-xs text-gray-500")

    state = {"yaml_path": None, "saved_content": "", "is_running": False,
             "mtime": None, "zones": [], "zone_types": {}, "zones_source": "none",
             "dimension": "3d", "last_output_dir": None, "project": None,
             "project_path": None, "draft": {}, "draft_text": "", "dirty": False,
             "widgets": {}, "open_groups": {},
             "snapshot": {}, "dyn_query": "", "dyn_rendered": "",
             "review_sig": (), "geometry_bbox": None, "geometry_bbox_source": None,
             "bnd_pattern": "*", "bnd_selected": [], "bnd_batch_open": False,
             "geometry_bbox_unit": None, "geometry_bbox_kind": None,
             "bbox_reading": False, "selected_run_dir": None,
             "view_run_dir": None, "run_tail": "", "last_run_events": [],
             "edit_history": EditHistory()}


    ui_queue: queue.Queue = queue.Queue()

    # ---- 共用的文件选择器（浏览服务器/本机目录，点文件即选中） ----
    # 浏览器拿不到本机路径，所以"打开 Windows 文件对话框"不可行；这里浏览的是本机文件系统。
    picker_state = {"dir": str(Path.cwd()), "target": None}

    with ui.dialog() as picker_dialog, ui.card().classes("w-[720px] max-w-full"):
        ui.label("选择文件").classes("text-sm font-semibold")
        picker_path = ui.label("").classes("text-xs text-gray-600 break-all")
        with ui.row().classes("items-center gap-1 w-full"):
            picker_up = ui.button("↑ 上一级").props("flat dense")
            picker_explorer = ui.button("在资源管理器打开").props("flat dense")
            picker_use_dir = ui.button("用这个目录里的…").props("flat dense")
        picker_list = ui.column().classes("w-full h-72 overflow-auto")
        with ui.row().classes("w-full justify-end"):
            picker_cancel = ui.button("取消").props("flat dense")

    def _picker_refresh() -> None:
        res = picker.list_dir(picker_state["dir"])
        picker_path.set_text(res["path"] + (f"    {res['error']}" if res["error"] else ""))
        picker_list.clear()
        with picker_list:
            with ui.row().classes("flex-wrap gap-1"):
                for d in picker.list_drives():
                    ui.button(f"{d}", on_click=lambda dd=d: _picker_go(dd)) \
                        .props("flat dense").classes("text-xs")
            for name in res["dirs"]:
                ui.button("📁 " + name,
                          on_click=lambda n=name: _picker_go(
                              picker.resolve_selection(picker_state["dir"], n))) \
                    .props("flat dense align=left").classes("w-full justify-start text-xs")
            for name in res["files"]:
                marked = " *" if picker.is_probably_data_file(name) else ""
                ui.button("📄 " + name + marked,
                          on_click=lambda n=name: _picker_pick(n)) \
                    .props("flat dense align=left").classes("w-full justify-start text-xs")

    def _picker_go(path: str) -> None:
        picker_state["dir"] = str(path)
        _picker_refresh()

    def _picker_pick(name: str) -> None:
        target = picker_state.get("target")
        chosen = picker.resolve_selection(picker_state["dir"], name)
        if target is not None:
            target.set_value(chosen)
        picker_dialog.close()

    def _open_picker(target_input, start_dir=None) -> None:
        picker_state["target"] = target_input
        if start_dir:
            picker_state["dir"] = str(start_dir)
        _picker_refresh()
        picker_dialog.open()

    picker_up.on("click", lambda: _picker_go(picker.parent_of(picker_state["dir"])))
    picker_explorer.on("click", lambda: ui.notify(
        picker.open_in_explorer(picker_state["dir"])["message"]))
    picker_use_dir.on("click", lambda: ui.notify("请直接点列表里的文件"))
    picker_cancel.on("click", picker_dialog.close)

    def _set_model(path) -> None:
        """The ONE place the current physical model is set; every view reads it back from here.

        Validation happens here, not at run time: the local GUI checked its inputs before starting and
        the WebUI used to let Fluent discover the problem ("geometry not found") after a launch.
        """
        case_input.set_value(str(path) if path else "")
        # Bind the file to its owning project. Before this, selecting airfoil's
        # input while "manta" was current left a relative airfoil.scdoc in the
        # draft and meshing failed with geometry not found.
        try:
            _p = Path(str(path)).resolve() if path else None
            _root = Path("projects").resolve()
            if _p and _p.is_file() and _p.is_relative_to(_root):
                _rel = _p.relative_to(_root)
                if len(_rel.parts) >= 2:
                    _proj = _root / _rel.parts[0]
                    if (_proj / "project.json").is_file():
                        changed = state.get("project_path") != str(_proj)
                        state["project_path"] = str(_proj)
                        state["project"] = _proj.name
                        _key = ("case_file" if _p.suffix.lower() in (".msh", ".h5", ".cas")
                                else "geometry.file")
                        state["draft"] = params.set_path(
                            state.get("draft") or {}, _key, str(_p))
                        state["dirty"] = True
                        if changed:
                            try:
                                _log_note(f"已切换到文件所属项目：{_proj.name}")
                            except Exception:  # noqa: BLE001
                                pass
        except Exception as _exc:  # noqa: BLE001 - binding must not break file selection
            try:
                _log_note(f"文件项目绑定失败：{type(_exc).__name__}: {_exc}")
            except Exception:  # noqa: BLE001
                pass
        try:
            info = picker.validate_model(path)
            state["model_ok"] = bool(info["ok"])
            state["model_message"] = info["message"]
            model_status.set_text(("✅ " if info["ok"] else "❌ ") + info["message"])
            model_status.classes(
                remove="text-green-600 text-orange-600",
                add="text-green-600" if info["ok"] else "text-orange-600")
        except Exception:  # noqa: BLE001
            state["model_ok"] = False
        try:
            rebuild_project_files()
        except Exception:  # noqa: BLE001 - the list may not exist yet during first render
            pass

    with ui.row().classes("w-full h-[calc(100vh-8rem)] no-wrap bg-slate-100 p-2 gap-2") as main_row:
        # ================= 左栏：项目 / 产物 =================
        with ui.column().classes("w-1/4 h-full overflow-auto p-2 panel") as left_col:
            with ui.tabs().classes("w-full") as left_tabs:
                tab_projects = ui.tab("项目")
                tab_artifacts = ui.tab("产物")

            with ui.tab_panels(left_tabs, value=tab_projects).classes("w-full"):
                # ---- 项目：WebUI 自管的 projects/<name>/{inputs,yaml,runs,reports} ----
                with ui.tab_panel(tab_projects):
                    with ui.row().classes("w-full items-center gap-1 mb-1"):
                        proj_input = ui.input(placeholder="新项目名").classes(
                            "flex-grow text-xs")
                        proj_new_btn = ui.button("新建").props("flat dense")
                    project_box = ui.column().classes("w-full")

                    # 只有一处路径状态（上下文卡片）。这里只做两件事：
                    # 把"当前模型"导入本项目，以及把本项目已有的文件列为可点的一行。
                    with ui.row().classes("w-full items-center gap-1 mb-1"):
                        import_btn = ui.button("把当前模型导入本项目").props("flat dense")
                    import_label = ui.label("").classes(
                        "text-xs text-gray-600 whitespace-pre-wrap")
                    files_box = ui.column().classes("w-full")

                    def _current_model() -> str:
                        """The context box may not exist yet when the tree is first built (left panel precedes it)."""
                        try:
                            return case_input.value or ""
                        except NameError:
                            return ""
                    
                    
                    def _og(key: str, default: bool = False) -> bool:
                        return bool((state.get("open_groups") or {}).get(key, default))
                    def _og_bind(exp, key: str) -> None:
                        state.setdefault("open_groups", {})
                        exp.on_value_change(
                            lambda e, k=key: state["open_groups"].__setitem__(k, bool(e.value)))
                    
                    
                    def _rename_project_dialog(path: str) -> None:
                        with ui.dialog() as dlg, ui.card().classes("w-[26rem]"):
                            ui.label("重命名项目").classes("text-sm font-semibold")
                            inp = ui.input(value=Path(path).name).classes("w-full")
                            err = ui.label("").classes("text-xs text-red-600")

                            def _go() -> None:
                                try:
                                    newp = rename_project(Path(path), inp.value)
                                except ProjectError as exc:
                                    err.set_text(str(exc))
                                    return
                                if state.get("project_path") == path:
                                    state["project_path"] = str(newp)
                                    state["project"] = newp.name
                                dlg.close()
                                rebuild_projects(force=True)
                                ui.notify("项目已重命名", type="positive")
                            with ui.row().classes("justify-end gap-2 w-full"):
                                ui.button("取消", on_click=dlg.close).props("flat")
                                ui.button("重命名", on_click=_go, color="primary").props("dense")
                        dlg.open()

                    def _delete_project_dialog(path: str) -> None:
                        if state.get("mesh_busy") or state.get("run_handle"):
                            ui.notify("当前有运行/网格任务，先停止再删除项目", type="warning")
                            return
                        with ui.dialog() as dlg, ui.card().classes("w-[26rem]"):
                            ui.label(f"删除项目 {Path(path).name}？").classes(
                                "text-sm font-semibold text-red-700")
                            ui.label("这会递归删除 inputs/yaml/runs 全部内容，不可撤销。").classes(
                                "text-xs text-gray-600")
                            err = ui.label("").classes("text-xs text-red-600")

                            def _go() -> None:
                                try:
                                    delete_project(Path(path))
                                except (ProjectError, OSError) as exc:
                                    err.set_text(str(exc))
                                    return
                                if state.get("project_path") == path:
                                    state["project_path"] = None
                                    state["project"] = None
                                dlg.close()
                                rebuild_projects(force=True)
                                ui.notify("项目已删除", type="positive")
                            with ui.row().classes("justify-end gap-2 w-full"):
                                ui.button("取消", on_click=dlg.close).props("flat")
                                ui.button("删除", on_click=_go, color="negative").props("dense")
                        dlg.open()

                    def _file_dialog(project: str, fp: str, delete: bool = False) -> None:
                        with ui.dialog() as dlg, ui.card().classes("w-[26rem]"):
                            ui.label(("删除 " if delete else "重命名 ") + Path(fp).name).classes(
                                "text-sm font-semibold")
                            inp = ui.input(value=Path(fp).name).classes("w-full")
                            inp.set_visibility(not delete)
                            err = ui.label("").classes("text-xs text-red-600")

                            def _go() -> None:
                                try:
                                    if delete:
                                        delete_project_file(Path(project), Path(fp))
                                    else:
                                        renamed = rename_project_file(
                                            Path(project), Path(fp), inp.value)
                                        if _current_model() == fp:
                                            _set_model(str(renamed))
                                except (ProjectError, OSError) as exc:
                                    err.set_text(str(exc))
                                    return
                                dlg.close()
                                rebuild_projects(force=True)
                                ui.notify("文件已更新", type="positive")
                            with ui.row().classes("justify-end gap-2 w-full"):
                                ui.button("取消", on_click=dlg.close).props("flat")
                                ui.button("删除" if delete else "重命名", on_click=_go,
                                          color="negative" if delete else "primary").props("dense")
                        dlg.open()

                    def rebuild_projects(force: bool = False) -> None:
                        """Nested tree: project -> inputs / yaml / runs (open state kept in open_groups)."""
                        recs = list_projects(PROJECTS_ROOT)
                        runs_map = {}
                        for r in recs:
                            try:
                                runs_map[str(r["path"])] = list_runs(r["path"])
                            except Exception:  # noqa: BLE001
                                runs_map[str(r["path"])] = []
                        project_box.clear()
                        with project_box:
                            ui.label(f"{len(recs)} 个 WebUI 项目").classes("text-xs text-gray-500 mb-1")
                            if not recs:
                                ui.label("（还没有项目：上面新建一个）").classes("text-gray-500 text-xs")
                                return
                            for node in tree_nodes(recs, selected=state.get("project_path"),
                                                   runs_by_path=runs_map):
                                path = node["path"]
                                sel = node["selected"]
                                k_proj = f"proj:{path}"
                                title = ((("● " if sel else "○ ") + node["name"])
                                         + f"  (inputs {len(node['inputs'])} · yaml "
                                         f"{len(node['yamls'])} · runs {len(node['runs'])})")
                                with ui.expansion(title, value=_og(k_proj, sel)) as pe:
                                    _og_bind(pe, k_proj)
                                    with ui.row().classes("items-center gap-1 w-full"):
                                        if not sel:
                                            ui.button("选为当前项目",
                                                      on_click=lambda rr=r: select_project(rr),
                                                      ).props("flat dense").classes("text-xs")
                                        ui.button("刷新", on_click=rebuild_projects).props(
                                            "flat dense").classes("text-xs")
                                        ui.button("⋯", on_click=lambda pp=path: _rename_project_dialog(pp)) \
                                            .props("flat dense").classes("text-xs").tooltip("重命名项目")
                                        ui.button("🗑", on_click=lambda pp=path: _delete_project_dialog(pp)) \
                                            .props("flat dense color=red").classes("text-xs").tooltip("删除项目")
                                    k_in = f"in:{path}"
                                    with ui.expansion(f"inputs（{len(node['inputs'])}）",
                                                      value=_og(k_in)) as ie:
                                        _og_bind(ie, k_in)
                                        if not node["inputs"]:
                                            ui.label("（空：用上下文卡片的「导入到本项目」）").classes(
                                                "text-xs text-gray-500")
                                        for f in node["inputs"]:
                                            cur = _current_model() == f
                                            with ui.row().classes("w-full items-center gap-0"):
                                                ui.button(("● " if cur else "○ ") + Path(f).name,
                                                          on_click=lambda ff=f: _set_model(ff),
                                                          ).props("flat dense align=left").classes(
                                                    "flex-grow justify-start text-xs")
                                                ui.button("✎", on_click=lambda ff=f, pp=path:
                                                          _file_dialog(pp, ff)).props(
                                                    "flat dense").classes("text-xs").tooltip("重命名")
                                                ui.button("🗑", on_click=lambda ff=f, pp=path:
                                                          _file_dialog(pp, ff, delete=True)).props(
                                                    "flat dense color=red").classes("text-xs").tooltip("删除")
                                    k_y = f"yaml:{path}"
                                    with ui.expansion(f"yaml（{len(node['yamls'])}）",
                                                      value=_og(k_y)) as ye:
                                        _og_bind(ye, k_y)
                                        for y in node["yamls"]:
                                            ui.button(Path(y).name,
                                                      on_click=lambda pp=y: select_yaml(Path(pp)),
                                                      ).props("flat dense align=left").classes(
                                                "w-full justify-start text-xs")
                                    k_m = f"mesh:{path}"
                                    with ui.expansion(f"mesh（{len(node['meshes'])}）",
                                                      value=_og(k_m)) as me:
                                        _og_bind(me, k_m)
                                        if not node["meshes"]:
                                            ui.label("（还没有网格：用「生成并评估网格」）").classes(
                                                "text-xs text-gray-500")
                                        for m in node["meshes"]:
                                            ui.button(
                                                Path(m).name,
                                                on_click=lambda pp=m: _set_case_file(pp),
                                            ).props("flat dense align=left").classes(
                                                "w-full justify-start text-xs")
                                    k_r = f"runs:{path}"
                                    with ui.expansion(f"runs（{len(node['runs'])}）",
                                                      value=_og(k_r)) as re_:
                                        _og_bind(re_, k_r)
                                        if not node["runs"]:
                                            ui.label("（还没有运行）").classes("text-xs text-gray-500")
                                        for run in node["runs"]:
                                            status = str(run.get("status") or "?")
                                            mark = {"done": "✅", "failed": "❌",
                                                    "cancelled": "⏹"}.get(status, "…")
                                            _rd = run.get("run_dir") or ""
                                            _rs = summarize_run(_rd, project_path=path)
                                            _coef = ""
                                            if _rs.get("CL") is not None and _rs.get("CD") is not None:
                                                _coef = (f"  CL={float(_rs['CL']):.4f}"
                                                         f" CD={float(_rs['CD']):.4f}")
                                            label = (f"{mark} {run.get('name', '')}{_coef}"
                                                     f"  exit={run.get('exit_code', '-')}")
                                            with ui.row().classes(
                                                    "items-center gap-1 w-full no-wrap"):
                                                ui.button(
                                                    label,
                                                    on_click=lambda d=_rd: _select_run(
                                                        d),
                                                ).props("flat dense align=left").classes(
                                                    "flex-1 justify-start text-xs")
                                                ui.button(
                                                    "目录",
                                                    on_click=lambda d=_rd: ui.notify(
                                                        picker.open_in_explorer(str(d))["message"]),
                                                ).props("flat dense").classes("text-xs")
                    
                    
                    def rebuild_project_files() -> None:
                        """The tree carries files now; keep the old entry point as an alias."""
                        rebuild_projects(force=True)

                    def select_project(rec) -> None:
                        """Adopt a project: set the session context, refresh the tree, load its newest YAML."""
                        path = str(rec.get("path") if isinstance(rec, dict) else rec)
                        if not Path(path).is_dir():
                            ui.notify(f"项目不存在：{path}", type="negative")
                            return
                        state["project_path"] = path
                        state["project"] = Path(path).name
                        rebuild_projects(force=True)
                        try:
                            _yamls = sorted((Path(path) / "yaml").glob("*.yaml"))
                            if _yamls and not state.get("yaml_path"):
                                _load_now(_yamls[-1])
                        except Exception:  # noqa: BLE001
                            pass
                        ui.notify(f"已选择项目：{state['project']}", type="positive")

                    async def on_new_project() -> None:
                        name = str(proj_input.value or "").strip()
                        if not name:
                            ui.notify("请先把项目名填在左侧输入框", type="warning")
                            return
                        try:
                            p = await run.io_bound(create_project, name)
                            select_project({"path": str(p)})
                            proj_input.set_value("")
                            left_tabs.value = tab_projects
                            ui.notify(f"已新建项目：{name}", type="positive")
                        except Exception as exc:  # noqa: BLE001
                            ui.notify(f"新建失败：{type(exc).__name__}: {exc}", type="negative")

                    proj_new_btn.on("click", on_new_project)

                    async def on_import() -> None:
                        if not state["project_path"]:
                            ui.notify("请先选择或新建一个项目", type="warning")
                            return
                        src = (case_input.value or "").strip()
                        verdict = picker.validate_model(src)
                        if not verdict.get("ok"):
                            msg = f"不是可用的模型文件：{verdict.get('message')}"
                            import_label.set_text(msg)
                            ui.notify(msg, type="negative")
                            return
                        import_label.set_text(f"正在拷贝：{src} …")
                        import_btn.props(add="loading")
                        import_btn.disable()
                        try:
                            info = await run.io_bound(import_file,
                                                      Path(state["project_path"]), src)
                        except Exception as exc:  # noqa: BLE001 - ProjectError or OSError
                            import_label.set_text(f"导入失败：{exc}")
                            ui.notify(f"导入失败：{exc}", type="negative")
                            import_btn.props(remove="loading")
                            import_btn.enable()
                            return
                        import_btn.props(remove="loading")
                        import_btn.enable()
                        # 导入后当前模型就是 inputs/ 里这份（同一个状态，不是"同步两份"）。
                        _set_model(info["dest"])
                        import_label.set_text(
                            f"已导入 {info['name']}（{info['bytes'] / 1e6:.1f} MB）→ inputs/")
                        rebuild_projects()
                        ui.notify(f"已导入 {info['name']}", type="positive")

                    import_btn.on("click", lambda: _do_import_from_context())
                    rebuild_projects()

                # ---- 产物：output/ 的分组树（原样保留） ----
                with ui.tab_panel(tab_artifacts):
                    ui.label("产物文件").classes("font-semibold mb-2")
                    tree_box = ui.column().classes("w-full")
                    preview_area = ui.column().classes("mt-4 w-full")

                    def show_preview(p: Path) -> None:
                        preview_area.clear()
                        with preview_area:
                            ui.label(str(p)).classes("text-xs text-gray-600 break-all")
                            ui.code(_read_text_preview(p)).classes("w-full text-xs")

                    fp = {"sig": None}

                    def rebuild_tree(force: bool = False) -> None:
                        files = _list_output_tree(OUTPUT_ROOT)
                        sig = _tree_signature(files)
                        if not force and sig == fp["sig"]:
                            return
                        fp["sig"] = sig
                        nodes, id_to_path = build_tree_nodes(OUTPUT_ROOT)
                        tree_box.clear()
                        with tree_box:
                            ui.label(f"共 {len(files)} 个文件，{len(nodes)} 个目录") \
                                .classes("text-xs text-gray-500 mb-1")
                            if not files:
                                ui.label("（output/ 为空或不存在）").classes("text-gray-500")
                                return

                            def _picked(e) -> None:
                                target = id_to_path.get(e.value) if e.value else None
                                if target is not None:
                                    show_preview(target)

                            # 3.18 has no set_nodes and `nodes` is not a property: rebuilding the
                            # element is the only supported way to change the tree.
                            ui.tree(nodes, on_select=_picked) \
                                .classes("w-full text-xs").props("dense no-selection-unset")

                    rebuild_tree(force=True)
                    ui.timer(2.0, rebuild_tree)

        # ================= 中栏（构建顺序：先做上下文，最后与右栏互换位置） =================
        with ui.column().classes("w-1/2 h-full overflow-auto p-2 panel") as context_col:
            # 1. 物理模型上下文
            with ui.card().classes("w-full bg-gray-50 mb-2 shadow-none border") as ctx_card:
                ui.label("1. 物理模型上下文（需显式提取）").classes(
                    "text-xs font-semibold text-gray-500")
                with ui.row().classes("w-full items-center gap-2"):
                    case_input = ui.input(
                        placeholder="输入 .cas / .msh / .scdoc / .step 路径").classes(
                        "flex-grow text-sm")
                    case_input.on("blur", lambda e: _set_model(str(e.value or "")))
                    case_browse = ui.button("浏览…").props("outline size=sm")
                    case_import = ui.button("导入到本项目").props("outline size=sm")
                    case_reveal = ui.button("打开所在位置").props("outline size=sm")
                    read_btn = ui.button("提取边界", color="primary")
                    read_btn.props("outline size=sm")
                model_status = ui.label("物理模型：未选择").classes(
                    "text-xs text-orange-600 mt-1")
                ctx_label = ui.label("未加载物理模型。可提取边界或手工输入边界名。").classes(
                    "text-xs text-orange-600 mt-1")
                physics_label = ui.label("").classes("text-xs text-blue-700 mt-1")
                physics_label.set_visibility(False)
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label("模型 bbox（每框 min,max，单位同几何）").classes(
                        "text-xs text-gray-600")
                    bbox_x = ui.input(placeholder="-0.2, 2.0").props("dense").classes(
                        "w-24 text-xs")
                    bbox_y = ui.input(placeholder="-1.0, 1.0").props("dense").classes(
                        "w-24 text-xs")
                    bbox_z = ui.input(placeholder="0, 0.1").props("dense").classes(
                        "w-24 text-xs")

                    def _use_bbox() -> None:
                        from webui.bbox_input import parse_bbox_inputs

                        bbox, errs = parse_bbox_inputs(bbox_x.value, bbox_y.value,
                                                       bbox_z.value)
                        if errs:
                            ui.notify("；".join(errs), type="negative")
                            ctx_label.set_text("尺寸未采用：" + "；".join(errs))
                            return
                        _new_unit = str(params.get_path(state.get("draft") or {},
                                                        "geometry.units") or "mm")
                        _old_unit = state.get("geometry_bbox_unit")
                        state["geometry_bbox"] = bbox
                        state["geometry_bbox_source"] = "manual"
                        state["geometry_bbox_unit"] = _new_unit
                        if _old_unit and _old_unit != _new_unit:
                            ui.notify(f"尺寸单位已从 {_old_unit} 切换为 {_new_unit}", type="info")
                        state["geometry_bbox_kind"] = "domain"
                        _sync_bbox_note()
                        ui.notify("已采用手工尺寸（来源：manual）", type="positive")
                        ctx_label.set_text(f"尺寸已采用：{bbox}（来源 manual）")

                    ui.button("采用尺寸", on_click=_use_bbox).props("flat dense")
                    bbox_note = ui.label("").classes("text-xs text-gray-500 w-full")

                    def _sync_bbox_note() -> None:
                        six = state.get("geometry_bbox") or []
                        if len(six) != 6:
                            bbox_note.set_text("")
                            return
                        unit = str(state.get("geometry_bbox_unit")
                                   or params.get_path(state.get("draft") or {},
                                                      "geometry.units") or "mm")
                        ext = [six[1] - six[0], six[3] - six[2], six[5] - six[4]]
                        if unit == "mm":
                            m = [v / 1000.0 for v in ext]
                            bbox_note.set_text(
                                f"单位：mm（≈ {m[0]:.4g} × {m[1]:.4g} × {m[2]:.4g} m）")
                        else:
                            bbox_note.set_text(f"单位：{unit}"
                                               f"（{ext[0]:.4g} × {ext[1]:.4g} × {ext[2]:.4g}）")
                    _geom_unit0 = str(params.get_path(state.get("draft") or {},
                                                      "geometry.units") or "mm")
                    with ui.row().classes("items-center gap-2 w-full"):
                        ui.label("参考尺寸").classes("text-xs text-gray-600")
                        ref_len_in = ui.number(
                            value=(params.get_path(state.get("draft") or {},
                                                   "geometry.reference_length")),
                            format="%.6g").props("dense").classes("w-28 text-xs")
                        unit_sel = ui.select(["mm", "m", "cm", "in"], value=_geom_unit0,
                                             label="单位").props("dense").classes(
                            "w-24 text-xs")
                        dom_sel = ui.select(
                            {"with_farfield": "已有流场（CAD 含远场）",
                             "solid_only": "仅固体（需生成外流场）"},
                            value=(params.get_path(state.get("draft") or {},
                                                   "geometry.domain_type") or "with_farfield"),
                            label="流场类型").props("dense").classes("w-52 text-xs")

                        def _save_geom_features() -> None:
                            try:
                                _v = float(ref_len_in.value) if ref_len_in.value not in (None, "") else None
                            except (TypeError, ValueError):
                                _v = None
                            _unit = str(unit_sel.value or _geom_unit0)
                            _d = params.set_path(state.get("draft") or {},
                                                 "geometry.reference_length", _v)
                            _d = params.set_path(_d, "geometry.units", _unit)
                            _d = params.set_path(_d, "geometry.domain_type", str(dom_sel.value))
                            state["draft"] = _d
                            state["dirty"] = True

                        def _on_unit_change(e) -> None:
                            _old = str(state.get("geom_unit_shown") or _geom_unit0)
                            _new = str(unit_sel.value or _geom_unit0)
                            if _old == _new:
                                return
                            try:
                                _v = float(ref_len_in.value)
                                ref_len_in.set_value(
                                    round(params.convert_length(_v, _old, _new), 6))
                            except (TypeError, ValueError):
                                pass
                            state["geom_unit_shown"] = _new
                            _save_geom_features()

                        state["geom_unit_shown"] = _geom_unit0
                        ref_len_in.on_value_change(lambda e: _save_geom_features())
                        unit_sel.on_value_change(_on_unit_change)
                        dom_sel.on_value_change(lambda e: _save_geom_features())
                        ui.label("单位必须与几何一致：1 m 弦长在 mm 下填 1000；全局 30%、局部 3%").classes(
                            "text-xs text-gray-400")

                    prime_btn = ui.button("用 Prime 精确读取（约 32s）").props(
                        "flat dense color=secondary")
                    ui.label("Fluent 几何导入随「提取边界」自动完成，零额外等待；"
                             "Prime 显式给出 mm，适合未提取或核对尺寸").classes(
                        "text-xs text-gray-400 w-full")

                    async def _use_prime() -> None:
                        raw = (case_input.value or "").strip()
                        if not raw:
                            ui.notify("先在上下文里选一个几何文件", type="warning")
                            return
                        if state.get("bbox_reading"):
                            return
                        state["bbox_reading"] = True
                        prime_btn.props(add="loading")
                        prime_btn.disable()
                        ctx_label.set_text("Prime 读取中（约 32 秒）…")
                        try:
                            from cfdautopipe import geometry_sensor

                            res = await run.io_bound(geometry_sensor.default_reader, raw)
                        except Exception as exc:  # noqa: BLE001
                            res = {"source": "none", "reason": f"{type(exc).__name__}: {exc}"}
                        finally:
                            state["bbox_reading"] = False
                            prime_btn.props(remove="loading")
                            prime_btn.enable()
                        from webui.bbox_input import prime_result_to_state

                        updates, errs = prime_result_to_state(res)
                        if errs:
                            ctx_label.set_text("Prime 未读到尺寸：" + "；".join(errs))
                            ui.notify("；".join(errs), type="negative")
                            return
                        _old_unit = state.get("geometry_bbox_unit")
                        for key, value in updates.items():
                            if key != "prefill":
                                state[key] = value
                        if _old_unit and _old_unit != updates["geometry_bbox_unit"]:
                            ui.notify(f"尺寸单位已从 {_old_unit} 切换为 "
                                      f"{updates['geometry_bbox_unit']}", type="info")
                        for widget, text in zip((bbox_x, bbox_y, bbox_z), updates["prefill"]):
                            widget.set_value(text)
                        _sync_bbox_note()
                        ctx_label.set_text(
                            f"尺寸已读取：{updates['geometry_bbox']} "
                            f"{updates['geometry_bbox_unit']}（来源 Prime 精确读取）")
                        ui.notify("Prime 已读几何尺寸并预填 bbox", type="positive")

                    prime_btn.on("click", _use_prime)
                with ui.row().classes("w-full items-center gap-2"):
                    manual_input = ui.input(
                        placeholder="提取不到边界时：手工输入边界名，逗号分隔").classes(
                        "flex-grow text-sm")
                    manual_btn = ui.button("采用手工边界", color="primary")
                    manual_btn.props("outline size=sm")

                def _do_import_from_context() -> None:
                    """Import the file named in the context box into the selected project."""
                    src = (case_input.value or "").strip()
                    if not src:
                        ui.notify("先在上下文里选一个文件", type="warning")
                        return
                    if not state["project_path"]:
                        ui.notify("先选一个项目", type="warning")
                        return
                    try:
                        info = import_file(Path(state["project_path"]), src)
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"导入失败：{exc}", type="negative")
                        return
                    _set_model(info["dest"])
                    ui.notify(f"已导入 {info['name']}", type="positive")

                def read_ctx_task(path: str, dim: str):
                    if is_geometry_path(path):
                        res = fluent_mesh.import_geometry(path)
                        # The import already runs /mesh/check and parses a bbox (probe: x[-19998,24998] mm),
                        # so CAD sizes cost NO second Fluent session.
                        return {"face_zones": list(res.get("face_zones") or []),
                                "bbox": res.get("bbox") or {}, "dims": res.get("dims") or [],
                                "source": "fluent-geometry"}
                    return list_case_context(path, dimension=dim)

                async def on_read_ctx():
                    raw = (case_input.value or "").strip()
                    if not raw:
                        ui.notify("请先输入文件路径", type="warning")
                        return
                    # 相对路径：先按项目目录、再按仓库根解析（与导入一致）；解析后回显绝对路径。
                    try:
                        path = str(resolve_source(state["project_path"] or PROJECTS_ROOT, raw))
                    except Exception as exc:  # noqa: BLE001
                        ctx_label.set_text(f"路径无法解析：{exc}")
                        ui.notify("路径无法解析", type="negative")
                        return
                    if path != raw:
                        case_input.set_value(path)
                    # One file -> one project binding, even when the user typed a
                    # path instead of clicking the left tree.
                    _set_model(path)
                    key = (path, state["dimension"])
                    _cproj = state.get("project_path") or Path(path).parent
                    ctx, _cinfo = zone_cache.load(path, state["dimension"], _cproj)
                    cached = ctx is not None
                    if ctx is None:
                        ctx = _zone_cache.get(key)
                        cached = ctx is not None
                    if ctx is None:
                        read_btn.props(add="loading")
                        read_btn.disable()
                        ctx_label.set_text("正在启动 Fluent 提取边界（实测约 50 秒）…")
                        try:
                            ctx = await run.io_bound(read_ctx_task, path, state["dimension"])
                        except Exception as e:  # noqa: BLE001
                            ctx_label.set_text(
                                f"读取失败：{type(e).__name__}: {e}")
                            ui.notify("读取失败", type="negative")
                            read_btn.props(remove="loading")
                            read_btn.enable()
                            return
                        read_btn.props(remove="loading")
                        read_btn.enable()

                    zones, ztypes = zones_from_ctx(ctx)
                    try:
                        state["model_ok"] = True
                        state["model_file"] = str(path)
                        model_status.set_text(f"物理模型：{Path(path).name}")
                    except Exception:  # noqa: BLE001 - label may not exist yet
                        pass
                    # Manual names are the documented fallback; extracted ones win.
                    zones, source = resolve_zones(zones, manual_input.value or "")
                    state["zones"] = zones
                    state["zones_source"] = source
                    state["zone_types"] = ztypes if source == "fluent" else {
                        z: "" for z in zones}
                    if isinstance(ctx, dict) and ctx.get("bbox"):
                        try:
                            from webui.bbox_input import bbox_from_domain

                            _six, _errs = bbox_from_domain(ctx["bbox"])
                            if _six and not _errs:
                                state["geometry_bbox"] = _six
                                state["geometry_bbox_source"] = "fluent-check"
                                state["geometry_bbox_unit"] = str(
                    ctx.get("bbox_unit")
                    or params.get_path(state.get("draft") or {}, "geometry.units")
                    or "mm")
                                state["geometry_bbox_kind"] = "domain"
                                for _w, _i in ((bbox_x, 0), (bbox_y, 2), (bbox_z, 4)):
                                    _w.set_value(f"{_six[_i]:.6g}, {_six[_i + 1]:.6g}")
                                ctx_label.set_text(
                                    "尺寸已读取：" + ", ".join(f"{v:.6g}" for v in _six)
                                    + f" {state['geometry_bbox_unit']}（来源 fluent-check）")
                        except Exception:  # noqa: BLE001
                            pass
                    if zones:
                        # 提取成功即注入草稿：几何 + 边界，并刷新问题列表（否则黄警告是陈旧的）
                        try:
                            state["draft"] = _seed_context(state.get("draft") or {},
                                                            force_boundaries=True)
                            load_draft(state["draft"],
                                       source=f"已注入 {len(zones)} 条边界到配置",
                                       keep_baseline=True)
                        except Exception:  # noqa: BLE001
                            pass
                    tag = "（缓存）" if cached else ""
                    if not zones:
                        # An empty result is a FAILED extraction, not an empty model. solve.py now
                        # carries the reason in ctx["error"], so say it instead of "no result".
                        why = str(ctx.get("error") or "").strip() if isinstance(ctx, dict) else ""
                        ctx_label.set_text(
                            f"⚠️ 未能提取到任何边界名{tag}。"
                            + (f"原因：{why[:200]}" if why else "读取已完成但没有结果。")
                            + " 可在下方手工输入边界名后点「采用手工边界」。")
                        ctx_label.classes(remove="text-green-600", add="text-orange-600")
                        ui.notify("提取到 0 个边界名", type="warning")
                    else:
                        _zone_cache[key] = ctx
                        if not cached:
                            try:
                                zone_cache.save(path, ctx, state["dimension"], _cproj)
                            except Exception as _exc:  # noqa: BLE001
                                _log_note(f"边界缓存写入失败：{_exc}")
                        _cache_at = (_cinfo or {}).get("cached_at") or ""
                        ctx_label.set_text(
                            f"✅ 已提取 {len(zones)} 个边界名{tag}"
                            + (f"（缓存时间 {_cache_at}）" if _cache_at else "")
                            + "（来源 fluent）："
                            + ", ".join(zones[:8]) + ("…" if len(zones) > 8 else ""))
                        ctx_label.classes(remove="text-orange-600", add="text-green-600")
                        ui.notify(f"提取到 {len(zones)} 个边界名", type="positive")
                    try:
                        await _read_bbox()
                    except Exception:  # noqa: BLE001 - 尺寸失败不影响 zones
                        pass

                # ---- 尺寸（A）：只对网格后缀生效；CAD/未知后缀明确"不承诺"，绝不发起 25s 会话 ----
                MESH_SUFFIX = (".cas", ".cas.h5", ".msh", ".msh.h5")

                async def _read_bbox() -> None:
                    low = path.lower()
                    _cad_bbox = (ctx.get("bbox") if isinstance(ctx, dict) else None) or None
                    if _cad_bbox:
                        from webui.bbox_input import bbox_from_domain

                        bbox6, errs = bbox_from_domain(_cad_bbox)
                        if errs:
                            ctx_label.set_text(ctx_label.text + "；尺寸：CAD bbox 无效（" +
                                               "；".join(errs) + "）")
                            return
                        state["geometry_bbox"] = bbox6
                        state["geometry_bbox_source"] = "fluent-geometry"
                        state["geometry_bbox_unit"] = str(
                            params.get_path(state.get("draft") or {}, "geometry.units") or "mm")
                        state["geometry_bbox_kind"] = "geometry"   # 可能是纯几何，不含远场
                        for widget, idx in ((bbox_x, 0), (bbox_y, 2), (bbox_z, 4)):
                            widget.set_value(f"{bbox6[idx]:.6g}, {bbox6[idx + 1]:.6g}")
                        ctx_label.set_text(ctx_label.text + f"；尺寸：{bbox6}（来源 fluent-geometry）")
                        ui.notify("已从 CAD 导入读取尺寸并预填 bbox", type="positive")
                        return
                    if (state.get("geometry_bbox")
                            and state.get("geometry_bbox_source") == "fluent-check"):
                        return                    # already captured in the extraction session
                    if not low.endswith(MESH_SUFFIX):
                        ctx_label.set_text(
                            ctx_label.text + "；尺寸：该格式不支持直接读取域范围"
                            "（CAD 请走几何读取或手工填 bbox）")
                        return
                    if state.get("is_running"):
                        ctx_label.set_text(ctx_label.text + "；尺寸：运行中，稍后再读")
                        return
                    if state.get("bbox_reading"):
                        return
                    state["bbox_reading"] = True
                    read_btn.props(add="loading")
                    read_btn.disable()
                    try:
                        from cfdautopipe.service import read_case_bounds

                        b = await run.io_bound(read_case_bounds, path, state["dimension"])
                    except Exception as exc:  # noqa: BLE001
                        b = {"success": False, "message": f"{type(exc).__name__}: {exc}"}
                    finally:
                        state["bbox_reading"] = False
                        read_btn.props(remove="loading")
                        read_btn.enable()
                    if not (isinstance(b, dict) and b.get("success")
                            and all(ax in b for ax in "xyz")):
                        ctx_label.set_text(
                            ctx_label.text + f"；尺寸：未读取（{str(b.get('message') or '')[:80]}）"
                            "，可手工填 bbox")
                        return
                    (x0, x1), (y0, y1), (z0, z1) = b["x"], b["y"], b["z"]
                    state["geometry_bbox"] = [float(x0), float(x1), float(y0),
                                              float(y1), float(z0), float(z1)]
                    state["geometry_bbox_source"] = "fluent-check"
                    for widget, (lo, hi) in ((bbox_x, (x0, x1)), (bbox_y, (y0, y1)),
                                             (bbox_z, (z0, z1))):
                        widget.set_value(f"{float(lo):.6g}, {float(hi):.6g}")
                    ctx_label.set_text(
                        ctx_label.text + f"；尺寸：x({x0:.6g},{x1:.6g}) "
                        f"y({y0:.6g},{y1:.6g}) z({z0:.6g},{z1:.6g})（来源 fluent-check）")
                    ui.notify("已从网格读取域范围并预填 bbox", type="positive")

                read_btn.on("click", on_read_ctx)
                case_browse.on("click", lambda: _open_picker(case_input, Path.cwd()))
                case_import.on("click", _do_import_from_context)
                case_reveal.on("click", lambda: ui.notify(
                    picker.open_in_explorer((case_input.value or "").strip() or Path.cwd())["message"]))

                def on_adopt_manual() -> None:
                    zones, source = resolve_zones([], manual_input.value or "")
                    if not zones:
                        ui.notify("请先输入边界名", type="warning")
                        return
                    state["zones"] = zones
                    try:
                        state["draft"] = _seed_context(state.get("draft") or {})
                        load_draft(state["draft"], source="已提取边界（自动补入配置）", keep_baseline=True)
                    except Exception:  # noqa: BLE001
                        pass
                    state["zones_source"] = source
                    state["zone_types"] = {z: "" for z in zones}
                    ctx_label.set_text(
                        f"✓ 已采用手工边界 {len(zones)} 个（来源 manual，未经 Fluent 校验）："
                        + ", ".join(zones[:8]) + ("…" if len(zones) > 8 else ""))
                    ctx_label.classes(remove="text-green-600", add="text-orange-600")

                manual_btn.on("click", on_adopt_manual)


            # ===== 参数表：draft 是唯一编辑态；YAML 只是它的只读序列化 =====
            params_wrap = ui.column().classes("w-full panel p-2")
            issues_wrap = ui.column().classes("w-full")
            boundary_box = ui.column().classes("w-full panel p-2")

            # ===== 高级原生设置：只有在拿到反射快照后才出现内容 =====
            with ui.expansion("高级原生设置（来自 Fluent 反射）", value=False) as dyn_box:
                with ui.row().classes("items-center gap-2 w-full"):
                    dyn_btn = ui.button("读取并缓存反射快照", color="secondary")
                    dyn_btn.props("outline dense")
                    dyn_label = ui.label(
                        "需要读 case（约 50 秒）。没有快照时这里保持空白，绝不擅自启动 Fluent。"
                    ).classes("text-xs text-gray-600")
                dyn_search = ui.input(placeholder="搜索路径（回车或停 0.5 秒后过滤）").classes(
                    "w-full text-xs")
                dyn_area = ui.column().classes("w-full")

            def _grab_snapshot(case_path: str, dim: str) -> dict:
                """Launch once, read the case, snapshot the settings tree, exit.

                This is the ONLY place the WebUI may start Fluent from the advanced panel, and it is
                explicit (a button), because a launch costs about 50 s.
                """
                from cfdautopipe import solver_backend as _sb
                from cfdautopipe.pyfluent_compat import launch_fluent

                sess = _sb.launch_session(
                    None, launch_fn=launch_fluent, mode="solver",
                    dimension=2 if str(dim).startswith("2") else 3,
                    precision="double", processor_count=2,
                    start_timeout=600, cleanup_on_exit=True)
                try:
                    sess.tui.file.read_case(r'"%s"' % case_path)
                    return fluent_reflect.snapshot(sess)
                finally:
                    try:
                        sess.exit()
                    except Exception:  # noqa: BLE001
                        pass

            async def on_snapshot() -> None:
                case_path = (case_input.value or "").strip()
                if not case_path or not Path(case_path).is_file():
                    ui.notify("先在上面的上下文里选一个 case/网格文件", type="warning")
                    return
                dyn_btn.props(add="loading")
                dyn_btn.disable()
                dyn_label.set_text("正在启动 Fluent 并读取设置树（约 50 秒）…")
                try:
                    snap = await run.io_bound(_grab_snapshot, case_path,
                                              state.get("dimension", "3d"))
                except Exception as exc:  # noqa: BLE001
                    dyn_label.set_text(f"反射失败：{type(exc).__name__}: {exc}")
                    dyn_btn.props(remove="loading")
                    dyn_btn.enable()
                    return
                key = fluent_reflect.cache_key(case_path, state.get("dimension", "3d"))
                try:
                    await run.io_bound(fluent_reflect.save_snapshot, snap, SNAPSHOT_CACHE, key)
                except Exception as exc:  # noqa: BLE001
                    dyn_label.set_text(f"快照保存失败：{type(exc).__name__}: {exc}")
                state["snapshot"] = snap
                state["dyn_rendered"] = ""
                dyn_btn.props(remove="loading")
                dyn_btn.enable()
                errors = [v for v in snap.values() if (v or {}).get("kind") == "error"]
                inactive = sum(1 for v in errors
                               if "no readable" in str((v or {}).get("current", "")))
                dyn_label.set_text(
                    f"快照：{len(snap)} 个节点已缓存（不可读 {len(errors)}："
                    f"未激活 {inactive} / 其他 {len(errors) - inactive}）")
                render_dynamic(force=True)

            dyn_btn.on("click", on_snapshot)

            def _apply_dynamic(path: str, value) -> None:
                """Write a reflected edit: trunk first, override channel only when nothing maps."""
                editable = {row[2] for row in params.SPECS}
                repo = fluent_reflect.precedence_target(path, editable)
                if repo:
                    value = fluent_reflect.canonical_value(path, value)
                    state["draft"] = params.set_path(state["draft"], repo, value)
                    error_label.set_text(f"已写入主干字段 {repo}（主干优先于 overrides）")
                else:
                    ov = dict(((state["draft"].get("solve") or {}).get("pyfluent_overrides")) or {})
                    ov[path] = value
                    state["draft"] = params.set_path(state["draft"], "solve.pyfluent_overrides", ov)
                    error_label.set_text("")
                _after_edit()

            def render_dynamic(force: bool = False) -> None:
                snap = state.get("snapshot") or {}
                if not snap:
                    dyn_area.clear()
                    return
                q = (dyn_search.value or "")
                if not force and q == state.get("dyn_rendered"):
                    return
                state["dyn_rendered"] = q
                hits = fluent_reflect.filter_paths(list(snap), q, limit=50)
                dyn_area.clear()
                with dyn_area:
                    if not hits:
                        ui.label("没有匹配的路径").classes("text-xs text-gray-500")
                        return
                    for path in hits:
                        meta = snap.get(path) or {}
                        kind = meta.get("kind")
                        cur = meta.get("current")
                        with ui.row().classes("items-center gap-2 w-full"):
                            ui.label(path).classes("text-xs w-2/3 break-all")
                            if kind == "error":
                                ui.label("不可读").classes("text-xs text-red-600")
                                continue
                            if kind == "enum":
                                w = ui.select(list(meta.get("allowed") or []),
                                              value=cur).props("dense").classes(
                                    "text-xs flex-grow")
                            elif kind == "bool":
                                w = ui.switch(value=bool(cur))
                            elif kind in ("number", "quantity"):
                                raw = cur.get("__quantity__") if isinstance(cur, dict) else cur
                                w = ui.number(value=raw).props("dense").classes(
                                    "text-xs flex-grow")
                            else:
                                w = ui.input(value="" if cur is None else str(cur)).props(
                                    "dense").classes("text-xs flex-grow")

                            def _chg(e, path=path, kind=kind) -> None:
                                v = e.value
                                if kind in ("number", "quantity"):
                                    v = params.coerce("number", v)
                                _apply_dynamic(path, v)

                            (w.on_value_change if hasattr(w, "on_value_change")
                             else w.on)(_chg)

            def _poll_dyn_search() -> None:
                if (dyn_search.value or "") != state.get("dyn_rendered"):
                    render_dynamic()

            ui.timer(0.6, _poll_dyn_search)

            with ui.card().classes("w-full panel p-2 mt-2"):
                review_box = ui.column().classes("w-full gap-1")
                ui.label("YAML 是唯一配置来源：可在下面预览、直接编辑，或从 YAML 载入参数表。").classes(
                    "text-xs text-gray-500")
                with ui.tabs().classes("w-full") as yaml_tabs:
                    yt_preview = ui.tab("预览（只读）", icon="visibility")
                    yt_edit = ui.tab("直接编辑", icon="edit")
                with ui.tab_panels(yaml_tabs, value=yt_preview).classes("w-full"):
                    with ui.tab_panel(yt_preview):
                        yaml_preview = ui.code("").classes("w-full text-xs")
                    with ui.tab_panel(yt_edit) as yt_edit_panel:
                        pass

            def _bbox_mm() -> tuple:
                """``(Lx, Ly, Lz)`` in mm from state bbox (handles m vs mm), or () when absent."""
                six = state.get("geometry_bbox") or []
                if len(six) != 6:
                    return ()
                ext = [six[1] - six[0], six[3] - six[2], six[5] - six[4]]
                if state.get("geometry_bbox_unit") == "m":
                    ext = [v * 1000.0 for v in ext]
                return tuple(round(v, 6) for v in ext)

            def _mesh_walls() -> list:
                return [z for z in (state.get("zones") or []) if "airfoil" in str(z).lower()]

            def _resolved_draft() -> tuple:
                """Resolve relative geometry/case paths against the project inputs/root and the YAML dir."""
                _bases = []
                if state.get("project_path"):
                    _bases += [Path(state["project_path"]) / "inputs",
                               Path(state["project_path"])]
                if state.get("yaml_path"):
                    _bases += [Path(state["yaml_path"]).parent.absolute()]
                try:
                    _model = Path(str(case_input.value or ""))
                    if _model.is_absolute() and _model.parent.is_dir():
                        _bases.append(_model.parent)
                except Exception:  # noqa: BLE001 - context widget may not exist yet
                    pass
                _bases.append(Path.cwd())
                _d, _notes = params.resolve_draft_paths(state.get("draft") or {}, _bases)
                # Belt-and-braces: mesh_loop/CLI can receive a relative geometry.file
                # even when the UI form looks resolved. Make the render path absolute.
                for _key in ("geometry.file", "case_file"):
                    _v = str(params.get_path(_d, _key) or "")
                    if _v and not Path(_v).is_absolute():
                        for _b in _bases:
                            _cand = Path(_b) / _v
                            if _cand.is_file():
                                _d = params.set_path(_d, _key, str(_cand.resolve()))
                                _notes.append(f"{_key} -> {_cand.resolve()}")
                                break
                for _n in _notes:
                    _log_note("[路径] " + _n)
                return _d, _notes

            def _recommend_mesh() -> None:
                """Expert sizing -> a PROPOSAL (diff + approve), never a silent overwrite."""
                draft, _ = _resolved_draft()
                try:
                    cfg = SimulationConfig.from_dict(normalize_config(dict(draft)))
                except Exception as exc:  # noqa: BLE001
                    error_label.set_text(f"配置无法解析，先修问题：{type(exc).__name__}: {exc}")
                    return
                _ext = _bbox_mm()
                rec = mesh_expert.recommend_for(
                    cfg, list(state["zones"]),
                    length=(max(_ext) if _ext else 0.0),
                    domain_length=(max(_ext) if _ext else 0.0),
                    bl_walls=_mesh_walls())
                if not rec.get("ok"):
                    why = "缺少数值参数，无法推荐网格：" + ", ".join(rec.get("missing") or [])
                    why += ("。给 pressure-far-field 边界填「马赫数」（或给入口边界填流速）即可；"
                            "physics.* 是 reserved 字段，表单里不显示也不生效")
                    state.get("mesh_msg").set_text(why) if state.get("mesh_msg") else None
                    error_label.set_text(why)
                    ui.notify(why, type="negative")
                    return
                if state.get("mesh_msg"):
                    warn = "；".join((rec.get("warnings") or [])[:2])
                    state["mesh_msg"].set_text(warn)
                for line in (rec.get("rationale") or [])[:6]:
                    _log_note(f"[网格依据] {line}")
                after = params.set_path(draft, "mesh", rec["params"])
                _propose(draft, params.serialize(after), why="网格推荐")

            async def _generate_mesh() -> None:
                """Generate + check + refine in the background (io_bound); never blocks the page."""
                if state.get("mesh_busy"):
                    ui.notify("网格任务已在运行，请等待完成", type="warning")
                    return
                draft, _pnotes = _resolved_draft()
                _geo = str(params.get_path(draft, "geometry.file") or "")
                _case = str(params.get_path(draft, "case_file") or "")
                if not ((_geo and Path(_geo).is_file()) or (_case and Path(_case).is_file())):
                    _why = ("几何文件找不到：" + (_geo or "(空)")
                            + "；请在 YAML 里用绝对路径，或把文件放进项目的 inputs/")
                    state.get("mesh_msg") and state["mesh_msg"].set_text(_why)
                    error_label.set_text(_why)
                    _log_note(_why)
                    ui.notify(_why, type="negative")
                    return
                try:
                    cfg = SimulationConfig.from_dict(normalize_config(dict(draft)))
                except Exception as exc:  # noqa: BLE001
                    error_label.set_text(f"配置无法解析：{type(exc).__name__}: {exc}")
                    return
                state["mesh_busy"] = True
                mesh_btn.props(add="loading")
                mesh_btn.disable()
                status_label.set_text("正在生成网格（可能数分钟）…")
                log_view.push("[网格] 开始生成（Fluent Meshing，通常 1–5 分钟）…")
                term_exp.value = True
                state.get("mesh_msg") and state["mesh_msg"].set_text(
                    "正在生成网格…（完成/失败都会写入终端日志）")
                _log_note("正在生成网格（通常 1–5 分钟）…")
                # Generate with EXPERT sizing derived from the geometry, not with whatever the plan carried
                # over from an old draft (measured: target_size=600 mm survived, giving 25k cells for a 45 m
                # domain while the expert recommended a much finer size).
                _ext = _bbox_mm()
                _rec = mesh_expert.recommend_for(
                    cfg, list(state["zones"]),
                    length=(max(_ext) if _ext else 0.0),
                    domain_length=(max(_ext) if _ext else 0.0),
                    bl_walls=_mesh_walls())
                _gen_params = None
                if _rec.get("ok"):
                    _gen_params = dict(_rec["params"])
                    _old_ts = getattr(getattr(cfg, "mesh", None), "target_size", None)
                    _new_ts = _gen_params.get("target_size")
                    if _old_ts != _new_ts:
                        _line = (f"[网格] 按几何自动定尺寸：target_size {_old_ts} → {_new_ts}"
                                 "（专家推荐值优先于草稿里的旧值）")
                        log_view.push(_line)
                        _log_note(_line)
                else:
                    _log_note("[网格] 无法自动定尺寸：" + ", ".join(
                        _rec.get("missing") or []) + "；沿用草稿参数")
                try:
                    res = await run.io_bound(mesh_loop.run_mesh_loop, cfg,
                                             list(state["zones"]), max_rounds=2,
                                             params=_gen_params)
                except Exception as exc:  # noqa: BLE001
                    error_label.set_text(f"网格回路异常：{type(exc).__name__}: {exc}")
                    term_exp.value = True
                    return
                finally:
                    state["mesh_busy"] = False
                    mesh_btn.props(remove="loading")
                    mesh_btn.enable()
                if res.get("status") == "busy":
                    _msg = str(res.get("message") or "已有 ANSYS/Fluent 任务在运行")
                    state.get("mesh_msg") and state["mesh_msg"].set_text(_msg)
                    error_label.set_text(_msg)
                    ui.notify(_msg, type="warning")
                    log_view.push("[网格] " + _msg)
                    return
                for r in (res.get("rounds") or []):
                    _line = (f"[网格轮次 {r.get('round')}] {r.get('status')} "
                             f"{r.get('reason') or r.get('error') or ''}".strip())
                    _log_note(_line)
                    log_view.push(_line)
                if res.get("status") == "accepted" and res.get("mesh_file"):
                    rel = res["mesh_file"]
                    try:
                        rel = os.path.relpath(str(rel))
                    except Exception:  # noqa: BLE001
                        pass
                    after = params.set_path(draft, "case_file", rel)
                    _propose(draft, params.serialize(after), why="自动网格")
                    ui.notify("网格已生成：请在确认弹窗中应用到表单，再保存", type="positive")
                elif res.get("status") == "unverified" and res.get("mesh_file"):
                    _rel = str(res["mesh_file"])
                    try:
                        _rel = os.path.relpath(_rel)
                    except Exception:  # noqa: BLE001
                        pass
                    log_view.push("[网格未验证] " + str(res.get("message") or ""))
                    term_exp.value = True
                    with ui.dialog() as dlg, ui.card().classes("w-[32rem]"):
                        ui.label("网格已生成，但质量评估不可用/未通过").classes(
                            "font-semibold text-orange-700")
                        ui.label(str(res.get("message") or "")[:600]).classes(
                            "text-xs text-orange-700")
                        ui.label("可以仍然把它写进 case_file，但要明确：这份配置的网格质量"
                                 "没有经过验证，运行前请人工复核。").classes("text-xs")
                        with ui.row().classes("gap-2"):
                            okb = ui.button("仍然接受（写入 case_file）",
                                            color="primary").props("dense")
                            ui.button("放弃", on_click=dlg.close).props("flat dense")

                            def _accept_unverified() -> None:
                                after = params.set_path(
                                    state.get("draft") or {}, "case_file", _rel)
                                dlg.close()
                                _propose(state.get("draft") or {},
                                         params.serialize(after),
                                         why="未验证网格（需人工复核）")
                                ui.notify("未验证网格提案已生成，请在确认弹窗中应用到表单", type="warning")

                            okb.on("click", _accept_unverified)
                    dlg.open()
                else:
                    _msg = str(res.get("message") or res.get("status"))
                    error_label.set_text(_msg)
                    log_view.push("[网格失败] " + _msg)
                    term_exp.value = True
                    ui.notify("网格未通过，详见终端日志", type="negative")

            def _mesh_toolbar() -> None:
                with ui.row().classes("items-center gap-2 w-full pb-1"):
                    ui.button("✨ 推荐网格参数", on_click=_recommend_mesh).props("dense color=primary")
                    global mesh_btn
                    mesh_btn = ui.button("🛠 生成并评估网格", on_click=_generate_mesh).props("dense outline")
                    ui.label("推荐只改参数（先看 Diff，不生成网格）；真正生成请点「生成并评估网格」。"
                             "规则：y+ 按湍流模型；失败自动精化 ≤2 轮").classes(
                        "text-xs text-gray-500")
                with ui.expansion("局部细化（表格）", value=False).classes("w-full"):
                    _unit = params.get_path(state.get("draft") or {},
                                            "geometry.units") or "mm"
                    ui.label(f"只列已提取的 face zone；尺寸单位 {_unit}。"
                             "区域名不能手填，避免大小写/前缀错位导致细化静默失效。").classes(
                        "text-xs text-gray-500 whitespace-pre-wrap")
                    ref_box = ui.column().classes("w-full gap-1")

                    def _write_refs(refs: list) -> None:
                        state["draft"] = params.set_path(
                            state.get("draft") or {}, "mesh.refinements", refs)
                        _after_edit()

                    def _render_refs() -> None:
                        ref_box.clear()
                        refs = list(params.get_path(state.get("draft") or {},
                                                    "mesh.refinements") or [])
                        with ref_box:
                            if refs:
                                with ui.row().classes("w-full text-xs text-gray-500"):
                                    ui.label("区域").classes("w-1/2")
                                    ui.label(f"目标尺寸 ({_unit})").classes("w-1/4")
                                    ui.label("增长率").classes("w-1/5")
                                    ui.label("").classes("w-1/6")
                            for _i, _ref in enumerate(refs):
                                with ui.row().classes("w-full items-center gap-1"):
                                    ui.label(str(_ref.get("region") or "?")).classes(
                                        "w-1/2 text-xs")
                                    ui.label(str(_ref.get("target_size") or "?"))
                                    ui.label(str(_ref.get("growth_rate") or "全局"))
                                    def _remove(_idx=_i) -> None:
                                        _now = list(params.get_path(
                                            state.get("draft") or {},
                                            "mesh.refinements") or [])
                                        _now.pop(_idx)
                                        _write_refs(_now)
                                        _render_refs()
                                    ui.button("🗑", on_click=_remove).props(
                                        "flat dense color=red")
                            with ui.row().classes("w-full items-center gap-1 mt-1"):
                                _zones = list(state.get("zones") or [])
                                zone_sel = ui.select(_zones, label="区域").props(
                                    "dense").classes("w-1/2")
                                size_in = ui.number(label="目标尺寸").props(
                                    "dense").classes("w-1/4")
                                growth_in = ui.number(label="增长率", value=1.2).props(
                                    "dense").classes("w-1/5")
                                def _add() -> None:
                                    _zon = str(zone_sel.value or "").strip()
                                    try:
                                        _size = float(size_in.value)
                                    except (TypeError, ValueError):
                                        _size = 0.0
                                    if not _zon or _size <= 0:
                                        ui.notify("先选区域并填正的目标尺寸",
                                                  type="warning")
                                        return
                                    _now = list(params.get_path(
                                        state.get("draft") or {},
                                        "mesh.refinements") or [])
                                    _now.append({"region": _zon,
                                                 "target_size": _size,
                                                 "growth_rate": float(
                                                     growth_in.value or 1.2)})
                                    _write_refs(_now)
                                    _render_refs()
                                    ui.notify(f"已添加局部细化：{_zon} → {_size} {_unit}",
                                              type="positive")
                                ui.button("➕ 添加", on_click=_add).props("flat dense")

                    _render_refs()
                # 原因就地显示：以前只写到页面别处的 error_label，用户根本找不到（实测反馈）
                mesh_msg = ui.label("").classes("text-xs text-red-700 w-full")
                state["mesh_msg"] = mesh_msg

            def render_params() -> None:
                """Rebuild the form from state["draft"]. Widgets write back into the same draft."""
                draft = state.get("draft") or {}
                zones = list(state["zones"])
                ztypes = dict(state.get("zone_types") or {})
                params_wrap.clear()
                issues_wrap.clear()
                state["widgets"] = {}
                if params.MAP_ERROR:
                    with params_wrap:
                        ui.label("字段分类表读不到，参数表已停用（只读 YAML 仍可用）："
                                 + params.MAP_ERROR).classes(
                            "text-xs text-red-700 whitespace-pre-wrap")
                    _render_issues()
                    return
                with params_wrap:
                    # 来源与网格：与"是否改动"无关，始终显示（用户明确要求过）。
                    labels = [f"{z}" for z in zones]
                    for group in params.GROUPS:
                        if group == "边界":      # 边界配置只留在底部那个主面板里
                            continue
                        specs = [s for s in params.SPECS if s[0] == group]
                        # geometry.units has ONE editable home: the context card.
                        # Showing it again here was a second write path for the same field.
                        specs = [s for s in specs if s[2] != "geometry.units"]
                        if not specs:
                            continue
                        opened = state["open_groups"].get(
                            group, group in ("物理", "网格"))
                        exp = ui.expansion(f"{group}（{len(specs)}）", value=opened)
                        exp.on_value_change(
                            lambda e, g=group: state["open_groups"].__setitem__(g, bool(e.value)))
                        with exp:
                            if group == "网格":
                                _mesh_toolbar()
                            if group == "几何":
                                ui.label("几何单位在「物理模型上下文」卡片中修改（此处不重复）。") \
                                    .classes("text-xs text-gray-400 mb-1")
                            for _g, label, path, kind, options in specs:
                                _row(label, path, kind, options, labels, zones, ztypes)
                    if params.RESERVED:
                        with ui.expansion(f"预留（未接线）{len(params.RESERVED)} 项", value=False):
                            ui.label("这些字段仓库标记为 reserved：有接口但当前没有施加点，"
                                     "改了不会写进 Fluent。") .classes(
                                "text-xs text-orange-700 mb-1")
                            for group, label, path in params.RESERVED:
                                cur = params.get_path(draft, path, "（未设）")
                                ui.label(f"{label}：{cur}").classes(
                                    "text-xs text-gray-500")
                    if params.REFERENCE:
                        with ui.expansion(f"仅参考 {len(params.REFERENCE)} 项", value=False):
                            for group, label, path, status in params.REFERENCE:
                                cur = params.get_path(draft, path, "（未设）")
                                ui.label(f"{label}（{status}）：{cur}").classes(
                                    "text-xs text-gray-500")
                    for group, label, path in params.READONLY:
                        ui.label(f"{label}：{params.get_path(draft, path, '（空）')}") \
                            .classes("text-xs text-gray-600")
                render_boundaries()
                _render_issues()

            def render_boundaries() -> None:
                """Boundary table with the parameters the SELECTED type actually reads.

                Only this box is rebuilt when a boundary changes: rebuilding the whole parameter form is
                what used to collapse groups and lose focus.
                """
                draft = state.get("draft") or {}
                zones = list(state["zones"])
                ztypes = dict(state.get("zone_types") or {})
                boundary_box.clear()
                with boundary_box:
                    n = len(params.boundary_names(draft))
                    with ui.row().classes("items-center gap-2 w-full"):
                        _ucb = bool(params.get_path(draft, "boundary.use_case_bcs", False))
                        sw = ui.switch("沿用 case 自带边界（use_case_bcs）", value=_ucb)

                        def _toggle_ucb(e) -> None:
                            state["draft"] = params.set_field(
                                state["draft"], "boundary.use_case_bcs", "bool", e.value)[0]
                            _after_edit()

                        sw.on_value_change(_toggle_ucb)
                    with ui.row().classes("items-center gap-2 w-full"):
                        ui.label(f"边界（{n}）").classes(
                            "text-xs font-semibold text-gray-600")
                        checks = params.agent_review(draft, zones, ztypes)
                        if checks:
                            ui.badge(f"{len(checks)} 个问题").props("color=negative")
                        gen_b = ui.button("从提取结果生成/补全").props("flat dense")
                        add_b = ui.button("新增边界").props("flat dense")

                    def _gen() -> None:
                        if not state["zones"]:
                            ui.notify("先提取边界（或手工输入）", type="warning")
                            return
                        state["draft"], added = params.ensure_boundaries(
                            state["draft"], list(state["zones"]),
                            dict(state.get("zone_types") or {}))
                        ui.notify(f"补全 {len(added)} 条边界" if added else "没有需要补全的边界")
                        _after_edit(rebuild=True)

                    gen_b.on("click", _gen)

                    def _add() -> None:
                        name = f"zone_{len(params.boundary_names(state['draft'])) + 1}"
                        state["draft"] = params.apply_boundary(state["draft"], name, "wall")
                        _after_edit(rebuild=True)

                    add_b.on("click", _add)

                    # ---- 批量编辑：正则/通配符匹配 + 二次确认（绝不一点就改） ----
                    with ui.expansion("批量编辑（正则/通配符匹配）", icon="table_view",
                                      value=bool(state.get("bnd_batch_open"))).classes(
                                          "w-full") as bexp:
                        bexp.on_value_change(
                            lambda e: state.__setitem__("bnd_batch_open", bool(e.value)))
                        with ui.row().classes("items-center gap-2 w-full"):
                            pat_in = ui.input(
                                label="匹配（origin-sym* / *farfield* / ^wing）",
                                value=str(state.get("bnd_pattern") or "*")).props(
                                    "dense").classes("flex-grow text-xs")
                            match_label = ui.label("").classes("text-xs text-gray-600")
                        _sync = {"busy": False}

                        def _on_bnd_select(e) -> None:
                            if _sync["busy"]:
                                return
                            state["bnd_selected"] = [str(r.get("name"))
                                                     for r in (e.selection or [])]
                            match_label.set_text(
                                f"匹配 {len(_batch_rows())} 条 · "
                                f"已选 {len(state['bnd_selected'])} 条")

                        bnd_tbl = ui.table(
                            columns=[{"name": "name", "label": "边界", "field": "name"},
                                     {"name": "type", "label": "当前类型", "field": "type"}],
                            rows=[], row_key="name", selection="multiple",
                            on_select=None,
                        ).classes("w-full text-xs").props("dense flat")
                        bnd_tbl.on("selection", _on_bnd_select)
                        with ui.row().classes("items-center gap-2 w-full"):
                            new_type = ui.select(list(params.BC_TYPES), value="wall",
                                                 label="新类型").props("dense").classes(
                                "text-xs w-40")
                            apply_batch = ui.button("应用（需确认）", color="primary").props(
                                "dense")
                            rematch_b = ui.button("重新匹配").props("flat dense").classes(
                                "text-xs")
                            sel_all_b = ui.button("全选匹配").props("flat dense").classes(
                                "text-xs")
                            clear_b = ui.button("清空选择").props("flat dense").classes(
                                "text-xs")

                        def _bnd_dict() -> dict:
                            return ((state.get("draft") or {}).get("boundary") or {}).get(
                                "boundaries") or {}

                        def _batch_rows() -> list:
                            names = params.match_names(
                                params.boundary_names(state.get("draft") or {}), pat_in.value)
                            bnd = _bnd_dict()
                            return [{"name": n,
                                     "type": str((bnd.get(n) or {}).get("type") or "")}
                                    for n in names]

                        def _batch_refresh(keep: bool = True) -> None:
                            rows = _batch_rows()
                            keys = {r["name"] for r in rows}
                            sel = ([n for n in (state.get("bnd_selected") or []) if n in keys]
                                   if keep else [])
                            state["bnd_selected"] = sel
                            bnd_tbl.rows = rows
                            bnd_tbl.update()
                            _sel = [r for r in rows if r["name"] in sel]
                            _sync["busy"] = True
                            bnd_tbl.selected = _sel
                            ui.timer(0.35, lambda: _sync.__setitem__("busy", False),
                                     once=True)
                            match_label.set_text(f"匹配 {len(rows)} 条 · 已选 {len(sel)} 条")

                        def _batch_select_all() -> None:
                            state["bnd_selected"] = [r["name"] for r in _batch_rows()]
                            _batch_refresh()

                        def _batch_clear() -> None:
                            state["bnd_selected"] = []
                            _batch_refresh()

                        def _batch_apply() -> None:
                            names = [str(r.get("name")) for r in (bnd_tbl.selected or [])]
                            if not names:
                                names = list(state.get("bnd_selected") or [])
                            if not names:
                                ui.notify("先勾选要修改的边界", type="warning")
                                return
                            target = str(new_type.value or "")
                            bnd = _bnd_dict()
                            _preview, log = params.batch_update_types(bnd, names, target)
                            if not any("→" in line for line in log):
                                ui.notify("所选边界都已经是该类型，无需修改", type="info")
                                return
                            with ui.dialog() as dlg, ui.card().classes("w-[34rem]"):
                                ui.label(f"即将修改 {len(names)} 个边界 → {target}").classes(
                                    "font-semibold text-orange-700")
                                ui.markdown("\n".join("- " + ln for ln in log[:12])
                                            + (f"\n- …另有 {len(log) - 12} 条"
                                               if len(log) > 12 else "")).classes("text-xs")
                                with ui.row().classes("gap-2"):
                                    okb = ui.button("确认应用", color="primary").props("dense")
                                    ui.button("取消", on_click=dlg.close).props("flat dense")

                                    def _do() -> None:
                                        _new_bnd, applied = params.batch_update_types(
                                            _bnd_dict(), names, target)
                                        # writing the boundaries dict back as the WHOLE draft wiped the
                                        # config (measured: the boundary panel went empty after apply).
                                        state["draft"] = params.set_path(
                                            state.get("draft") or {},
                                            "boundary.boundaries", _new_bnd)
                                        dlg.close()
                                        _log_note("[批量] " + "；".join(applied[:10]))
                                        _after_edit(rebuild=True)
                                        state["bnd_selected"] = []
                                        ui.notify(
                                            f"已修改 {sum('→' in x for x in applied)} 个边界",
                                            type="positive")

                                    okb.on("click", _do)
                            dlg.open()

                        def _pat_changed(e) -> None:
                            state["bnd_pattern"] = str(e.value or "*")
                            _batch_refresh(keep=True)

                        pat_in.on_value_change(_pat_changed)
                        rematch_b.on("click", lambda: _batch_refresh(keep=True))
                        sel_all_b.on("click", _batch_select_all)
                        clear_b.on("click", _batch_clear)
                        apply_batch.on("click", _batch_apply)
                        state["bnd_pattern"] = str(pat_in.value or "*")
                        _batch_refresh(keep=True)
                        _pf = state.pop("batch_prefill", None)
                        if _pf:
                            pat_in.set_value(str(_pf.get("pattern") or "*"))
                            new_type.set_value(str(_pf.get("type") or "wall"))
                            bexp.value = True
                            state["bnd_selected"] = [r["name"] for r in _batch_rows()]
                            _batch_refresh()

                    for row in params.boundary_rows(draft, zones, ztypes):
                        with ui.column().classes("w-full gap-0 border-t pt-1"):
                            with ui.row().classes("items-center gap-1 w-full"):
                                mark = {"fluent": "", "assumed": " (assumed)",
                                        "not-in-model": " ⚠不在模型里"}.get(row["source"], "")
                                ui.label(f"{row['name']}{mark}").classes(
                                    "text-xs w-1/3 break-all")
                                rn = ui.button("改名").props("flat dense").classes(
                                    "text-xs text-gray-500")

                                def _rename(name=row["name"]) -> None:
                                    with ui.dialog() as dlg, ui.card().classes("w-96"):
                                        ui.label(f"重命名边界：{name}").classes("text-sm")
                                        inp = ui.input(value=name).props("dense").classes(
                                            "w-full")
                                        with ui.row().classes("gap-2"):
                                            okb = ui.button("确认", color="primary").props(
                                                "dense")
                                            ui.button("取消", on_click=dlg.close).props(
                                                "flat dense")

                                            def _do_rename() -> None:
                                                new_draft, err = params.rename_boundary(
                                                    state.get("draft") or {}, name,
                                                    inp.value)
                                                if err:
                                                    ui.notify(err, type="negative")
                                                    return
                                                state["draft"] = new_draft
                                                dlg.close()
                                                _after_edit(rebuild=True)
                                                ui.notify(f"已重命名为 {inp.value}",
                                                          type="positive")

                                            okb.on("click", _do_rename)
                                    dlg.open()

                                rn.on("click", _rename)
                                sel = ui.select(list(params.BC_TYPES),
                                                value=row["type"] or "wall") \
                                    .props("dense").classes("text-xs flex-grow")

                                def _btype(e, name=row["name"]) -> None:
                                    state["draft"], removed = params.cleanup_boundary_params(
                                        state["draft"], name, e.value)
                                    if removed:
                                        ui.notify(
                                            f"已删除不适用的旧参数：{', '.join(removed)}",
                                            type="info")
                                    _after_edit(rebuild=True)

                                sel.on_value_change(_btype)
                                rm = ui.button("✕").props("flat dense")

                                def _rm(name=row["name"]) -> None:
                                    state["draft"] = params.remove_boundary(state["draft"], name)
                                    _after_edit(rebuild=True)

                                rm.on("click", _rm)
                            for spec in params.boundary_fields(row["type"]):
                                cur = params.get_path(
                                    draft, f"boundary.boundaries.{row['name']}.{spec['key']}")
                                with ui.row().classes("items-center gap-2 w-full pl-4"):
                                    ui.label(spec["label"]).classes(
                                        "text-xs w-1/3 break-all")
                                    if spec["kind"] == "bool":
                                        w = ui.switch(value=bool(cur))
                                    elif spec["kind"] == "number":
                                        w = ui.number(value=cur).props("dense").classes(
                                            "text-xs flex-grow")
                                    else:
                                        w = ui.input(
                                            value="" if cur is None else str(cur)).props(
                                            "dense").classes("text-xs flex-grow")

                                    def _chg(e, name=row["name"], key=spec["key"],
                                             kind=spec["kind"]) -> None:
                                        path = f"boundary.boundaries.{name}.{key}"
                                        new_draft, action = params.set_field(
                                            state["draft"], path, kind, e.value)
                                        if action == "invalid":
                                            error_label.set_text(f"{key} 需要数字")
                                            return
                                        state["draft"] = new_draft
                                        _after_edit()

                                    (w.on_value_change if hasattr(w, "on_value_change")
                                     else w.on)(_chg)

            def _system_message(text: str, fix=None, *, force: bool = False) -> None:
                """A local-review message in the editor card, with a one-click fix when one exists."""
                with review_box:
                    with ui.card().classes(
                            "w-full bg-amber-50 border border-amber-300 shadow-none"):
                        ui.label("系统检查（本地规则，未调用模型）").classes(
                            "text-xs font-semibold text-amber-800")
                        ui.label(text).classes("text-xs whitespace-pre-wrap")
                        if fix:
                            btn = ui.button("帮我修正").props("flat dense color=amber")

                            def _do(fix=fix) -> None:
                                state["draft"], msg = params.apply_review_fix(
                                    state["draft"], fix)
                                ui.notify(msg, type="positive")
                                _after_edit(rebuild=True)
                                load_draft(state["draft"], source=msg)

                            btn.on("click", _do)

            def maybe_review() -> None:
                """Append a system message only when the problem set CHANGED (no duplicate warnings)."""
                issues = params.agent_review(state.get("draft") or {}, state["zones"],
                                             state.get("zone_types") or {})
                sig = tuple((i["code"], i["message"]) for i in issues)
                if sig == state.get("review_sig"):
                    return
                state["review_sig"] = sig
                review_box.clear()          # 旧警告必须消失，而不是越叠越多
                for issue in issues[:3]:
                    _system_message(issue["message"], issue.get("fix"))

            def _row(label, path, kind, options, labels, zones, ztypes) -> None:
                draft = state.get("draft") or {}
                value = params.get_path(draft, path)
                _base = state.get("baseline") or {}
                _changed = bool(_base) and params.get_path(_base, path) != value
                _row_cls = ("items-center gap-2 w-full bg-amber-50 border-l-4 "
                            "border-amber-400 pl-1") if _changed else "items-center gap-2 w-full"
                with ui.row().classes(_row_cls):
                    _st = params.STATUSES.get(path, "")
                    _dot = {"applied": "text-green-600", "gate": "text-blue-600",
                            "reserved": "text-gray-400"}.get(_st, "")
                    if _dot:
                        _bg = {"text-green-600": "bg-emerald-500 ring-emerald-200",
                               "text-blue-600": "bg-blue-500 ring-blue-200",
                               "text-gray-400": "bg-gray-400 ring-gray-200"}.get(_dot, "")
                        ui.html(f'<div class="w-2 h-2 rounded-full ring-2 {_bg}"></div>')
                    ui.label(label).classes("text-gray-700 text-xs w-1/3 break-all")
                    _help = params.field_help(path)
                    if _help:
                        ui.icon("help_outline").classes(
                            "text-gray-400 text-xs cursor-help").tooltip(_help)
                    if kind == "select":
                        w = ui.select(list(options), value=value).props("dense").classes(
                            "text-xs flex-grow")
                    elif kind == "multiselect":
                        w = ui.select(list(options), multiple=True,
                                      value=list(value or [])).props("dense").classes(
                            "text-xs flex-grow")
                    elif kind in ("zones", "boundaries"):
                        opts, _unknown = params.widget_options(
                            kind, draft, labels, list(value or []))
                        w = ui.select(list(opts), multiple=True,
                                      value=[v for v in (value or []) if v in opts]).props(
                            "dense").classes("text-xs flex-grow")
                        hint = ui.label("（先提取边界）" if kind == "zones"
                                        else "（先新增边界）").classes(
                            "text-xs text-orange-600")
                        unknown_label = ui.label("").classes("text-xs text-amber-600 w-full")
                        if opts:
                            hint.set_visibility(False)
                        else:
                            w.disable()
                        if _unknown:
                            unknown_label.set_text(
                                f"配置中有 {len(_unknown)} 个名称不在模型里："
                                + ", ".join(_unknown[:6]))
                        else:
                            unknown_label.set_visibility(False)
                    elif kind == "bool":
                        w = ui.switch(value=bool(value))
                    elif kind == "number":
                        w = ui.number(value=value).props("dense").classes(
                            "text-xs flex-grow")
                    elif kind == "quality":
                        qd = value if isinstance(value, dict) else {}
                        with ui.row().classes("items-center gap-1 flex-grow"):
                            q_min = ui.number(value=qd.get("min_orthogonality", 0.1),
                                              min=0, max=1, step=0.01,
                                              label="最小正交").props("dense").classes(
                                "text-xs w-28")
                            q_max = ui.number(value=qd.get("max_skewness", 0.85),
                                              min=0, max=1, step=0.01,
                                              label="最大偏斜").props("dense").classes(
                                "text-xs w-28")

                            def _q_changed(_e=None, path=path, q_min=q_min,
                                           q_max=q_max) -> None:
                                # merge into the existing dict: never replace the whole structure
                                cur = params.get_path(state["draft"], path)
                                new = dict(cur) if isinstance(cur, dict) else {}
                                new["min_orthogonality"] = q_min.value
                                new["max_skewness"] = q_max.value
                                new_draft, action = params.set_field(
                                    state["draft"], path, "quality", new)
                                if action == "invalid":
                                    error_label.set_text(
                                        "质量目标必须在 0–1 之间（正交性/偏斜度）")
                                    return
                                error_label.set_text("")
                                state["draft"] = new_draft
                                _after_edit()

                            q_min.on_value_change(_q_changed)
                            q_max.on_value_change(_q_changed)
                            _quality_inputs = [q_min, q_max]
                        w = None
                    else:
                        if isinstance(value, (dict, list)):
                            import json as _json

                            ui.input(value=_json.dumps(value, ensure_ascii=False)) \
                                .props("dense readonly").classes("text-xs flex-grow")
                            ui.label("复杂结构，暂不支持直接编辑：请到 YAML「直接编辑」").classes(
                                "text-xs text-gray-500")
                            w = None
                        else:
                            w = ui.input(value="" if value is None else str(value)).props(
                                "dense").classes("text-xs flex-grow")

                    def _changed(e, path=path, kind=kind) -> None:
                        new_draft, action = params.set_field(state["draft"], path, kind, e.value)
                        if action == "invalid":
                            error_label.set_text(
                                f"{path} 需要数字（留空＝用默认值），收到 {e.value!r}")
                            return
                        error_label.set_text("")
                        state["draft"] = new_draft
                        _after_edit()

                    if w is not None:
                        (w.on_value_change if hasattr(w, "on_value_change")
                         else w.on)(_changed)
                    state["widgets"][path] = {
                        "w": w, "kind": kind,
                        "inputs": locals().get("_quality_inputs"),
                        "hint": locals().get("hint"), "unknown": locals().get("unknown_label")}

            def _after_edit(rebuild: bool = False) -> None:
                """One place that refreshes after the draft changed.

                ``rebuild`` is False for value edits: rebuilding the whole form on every keystroke
                destroys focus and is slow. Only structural changes (add/remove a boundary) rebuild.
                """
                _new_text = params.serialize(state["draft"])
                _old_text = state.get("draft_text")
                if _old_text and _new_text != _old_text:
                    state["edit_history"].push(_old_text)
                state["draft_text"] = _new_text
                yaml_preview.set_content(state["draft_text"])
                yaml_editor.set_value(state["draft_text"])
                state["dirty"] = True
                status_label.set_text("已修改（未保存）")
                if rebuild:
                    render_boundaries()
                    refresh_option_widgets()
                else:
                    issues_wrap.clear()
                    _render_issues()
                maybe_review()

            def _render_issues() -> None:
                draft = state.get("draft") or {}
                issues = _issues_for(draft)
                with issues_wrap:
                    if not issues:
                        ui.label("待处理问题：无").classes("text-xs text-green-700")
                        return
                    ui.label(f"待处理问题（{len(issues)}）").classes(
                        "text-xs font-semibold text-red-700")
                    for level, text, fix in issues:
                        with ui.row().classes("items-center gap-1 w-full"):
                            ui.label(("⛔ " if level == "ERROR" else "⚠️ ") + text) \
                                .classes("text-xs flex-grow " +
                                         ("text-red-700" if level == "ERROR"
                                          else "text-orange-700"))
                            if fix:
                                good, bad, new_name = fix
                                btn = ui.button(f"改为 {new_name}").props("flat dense")

                                def _apply(good=good, bad=bad, new_name=new_name) -> None:
                                    state["draft"] = params.rename_boundary_refs(
                                        state["draft"], bad, new_name)
                                    _after_edit(rebuild=True)

                                btn.on("click", _apply)

            def sync_widgets() -> None:
                """Push draft values into the existing widgets - no rebuild, so focus and dropdowns keep.

                Rebuilding on every load is what made the operator re-open groups and click twice: a
                rebuilt select loses its popup, and a rebuilt expansion forgets it was open.
                """
                for path, entry in list(state["widgets"].items()):
                    w, kind = entry.get("w"), entry.get("kind")
                    if entry.get("inputs"):
                        qd = params.get_path(state["draft"], path)
                        qd = qd if isinstance(qd, dict) else {}
                        try:
                            entry["inputs"][0].set_value(qd.get("min_orthogonality", 0.1))
                            entry["inputs"][1].set_value(qd.get("max_skewness", 0.85))
                        except Exception:  # noqa: BLE001
                            pass
                        continue
                    if w is None:
                        continue
                    value = params.get_path(state["draft"], path)
                    try:
                        if kind in ("multiselect", "zones", "boundaries"):
                            w.set_value(list(value or []))
                        elif kind == "bool":
                            w.set_value(bool(value))
                        elif kind == "number":
                            w.set_value(value)
                        else:
                            w.set_value("" if value is None else str(value))
                    except Exception:  # noqa: BLE001
                        continue

            def _sync_ready() -> None:
                """🟢/🔴 bar: a draft may be saved freely, but it may NOT be launched when not ready."""
                try:
                    state["draft"] = _ensure_geometry_file(state.get("draft") or {})
                    res = run_ready(state["draft"])
                except Exception as exc:  # noqa: BLE001
                    ready_label.set_text(f"🔴 预检失败：{type(exc).__name__}")
                    return
                if res["ok"]:
                    extra = f"（{len(res['warnings'])} 条提醒）" if res["warnings"] else ""
                    ready_label.set_text("🟢 配置就绪" + extra)
                    ready_label.classes(remove="text-red-600", add="text-green-700")
                else:
                    ready_label.set_text(f"🔴 缺失 {len(res['errors'])} 项必要条件："
                                         + res["errors"][0])
                    ready_label.classes(remove="text-green-700", add="text-red-600")

            def _sync_physics_banner() -> None:
                """The physics values belong to the parameter table / YAML, not this extraction card."""
                physics_label.set_visibility(False)

            def refresh_option_widgets() -> None:
                """Re-populate zones/boundaries dropdowns and toggle their hint/enabled state.

                Measured: the select was built once with the zones present at first paint (none), so a
                successful extraction left an EMPTY dropdown - the value was wired, the options were not.
                """
                for path, entry in list(state["widgets"].items()):
                    kind, w = entry.get("kind"), entry.get("w")
                    if kind not in ("zones", "boundaries") or w is None:
                        continue
                    current = params.get_path(state.get("draft") or {}, path) or []
                    opts, unknown = params.widget_options(
                        kind, state.get("draft") or {}, list(state["zones"]), current)
                    try:
                        w.set_options(list(opts))
                        w.set_value([v for v in current if v in opts])
                    except Exception:  # noqa: BLE001 - option API drift: rebuild the form instead
                        render_params()
                        return
                    hint = entry.get("hint")
                    if hint is not None:
                        hint.set_visibility(not opts)
                    try:
                        w.enable() if opts else w.disable()
                    except Exception:  # noqa: BLE001
                        pass
                    label = entry.get("unknown")
                    if label is not None:
                        if unknown:
                            label.set_text(f"配置中有 {len(unknown)} 个名称不在模型里："
                                           + ", ".join(unknown[:6]))
                            label.set_visibility(True)
                        else:
                            label.set_visibility(False)

            def load_draft(data: dict, *, source: str = "",
                           keep_baseline: bool = False,
                           record_history: bool = True,
                           mark_dirty: bool = False) -> None:
                draft = dict(data or {})
                if (record_history and state.get("draft_text")
                        and state.get("draft_text") != params.serialize(draft)):
                    state["edit_history"].push(state["draft_text"])
                note = ""
                # 配置可能连 name 都没有，直接拿去校验只会得到一句看不懂的 ConfigError。
                # 补一个名字并说明，比让用户猜要好。
                if not str(draft.get("name") or "").strip():
                    draft["name"] = state.get("project") or "webui_config"
                    note = f"（缺 name，已补为 {draft['name']}）"
                if not str(draft.get("dimension") or "").strip():
                    draft["dimension"] = state.get("dimension") or "3d"
                state["draft"] = draft
                state["dirty"] = bool(mark_dirty)
                try:
                    cmds = [ln.strip() for ln in (tui_editor.value or "").splitlines()
                            if ln.strip()]
                except Exception:  # noqa: BLE001 - widget not built yet
                    cmds = list(((draft.get("solve") or {}).get("custom_tui") or []))
                if cmds:
                    draft = params.set_path(draft, "solve.custom_tui", cmds)
                else:
                    draft = params.delete_path(draft, "solve.custom_tui")
                state["draft"] = draft
                if not keep_baseline:
                    state["baseline"] = copy.deepcopy(draft)
                state["draft_text"] = params.serialize(draft)
                yaml_preview.set_content(state["draft_text"])
                yaml_editor.set_value(state["draft_text"])
                if not state.get("zones"):
                    _named = params.boundary_names(state.get("draft") or {})
                    if _named:
                        # 刷新页面会清空 state["zones"]，但配置里的边界名是真实存在的：据此恢复，
                        # 否则"应用网格翼面"会被误判为无边界而阻断。
                        state["zones"] = list(_named)
                        state["zones_source"] = "yaml"
                if state["widgets"]:
                    sync_widgets()
                    refresh_option_widgets()
                    render_boundaries()
                    issues_wrap.clear()
                    _render_issues()
                else:
                    render_params()
                _sync_physics_banner()
                try:
                    _sync_bbox_note()
                except Exception:  # noqa: BLE001 - bbox widgets may not exist yet
                    pass
                _sync_ready()
                if source:
                    status_label.set_text(source + note)

            def _issues_for(draft: dict) -> list:
                """``[(level, text, fix)]`` - validation problems plus zone-name fixes."""
                out = []
                try:
                    cfg = SimulationConfig.from_dict(normalize_config(dict(draft)))
                    res = validate_config(cfg, known_zones=list(state["zones"]) or None)
                    for i in (res.issues or []):
                        sev = str(getattr(i, "severity", ""))
                        if sev.endswith("ERROR") or sev.endswith("WARNING"):
                            out.append(("ERROR" if sev.endswith("ERROR") else "WARNING",
                                        str(getattr(i, "message", i)), None))
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc)
                    if "name" in msg and "required" in msg:
                        out.append(("ERROR", "配置缺少 name（参数表最下方「名称」组可填）", None))
                    else:
                        out.append(("WARNING",
                                    f"校验无法运行：{type(exc).__name__}: {msg}", None))
                for name in zone_mismatches(draft, state["zones"]):
                    fix = params.suggest_zone_fix(name, state["zones"])
                    out.append(("ERROR",
                                f"名字 {name} 不在提取到的边界列表里"
                                + (f"；建议改为 {fix}" if fix else ""),
                                ("fix", name, fix) if fix else None))
                return out

            # rows=18: `autogrow` sizes the text to the content while the layout height stays as the
            # class says, which draws the controls underneath INSIDE the editor (seen on screen).
            with yt_edit_panel:
                yaml_editor = ui.textarea() \
                    .props("outlined rows=18") \
                    .classes("w-full font-mono text-xs") \
                    .style("font-family: Consolas, monospace")
                yaml_err_label = ui.label("").classes("text-xs text-red-600")
                ui.label("逃生舱：原始 TUI 命令（每行一条，跑在 iterate 之后）").classes(
                    "text-xs font-semibold text-gray-600 mt-2")
                tui_editor = ui.textarea(placeholder="/solve/initialize/initialize-flow").props(
                    "outlined rows=4").classes("w-full font-mono text-xs")
                load_back = ui.button("从 YAML 载入到参数表", color="secondary")

                def _load_back() -> None:
                    data, err = params.parse(yaml_editor.value or "")
                    if err:
                        error_label.set_text(f"YAML 解析失败：{err}")
                        ui.notify("YAML 解析失败", type="negative")
                        return
                    load_draft(data, source="已从 YAML 载入参数表")
                    error_label.set_text("")
                    ui.notify("已载入", type="positive")

                load_back.on("click", _load_back)

            def _on_editor_change(e) -> None:
                """Syntax check the buffer: a broken YAML must not reach save/run."""
                err = yaml_syntax_error(e.value or "")
                yaml_err_label.set_text(f"YAML 语法错误：{err}" if err else "")
                save_btn.disable() if err else save_btn.enable()

            yaml_editor.on_value_change(_on_editor_change)

            with ui.row().classes("items-center gap-3 w-full mt-2"):
                # 不再禁用：禁用状态下点击没有任何反馈，用户只会看到"无法保存"。
                # 校验放进处理器里（空内容 / 没有目标文件都就地说明）。
                save_btn = ui.button("保存（覆盖当前）", color="secondary")
                save_as_btn = ui.button("另存为", color="secondary")
                undo_btn = ui.button("↶ 撤销", color="secondary").props("flat dense")
                redo_btn = ui.button("↷ 重做", color="secondary").props("flat dense")
                status_label = ui.label("就绪").classes("text-gray-600")
                ready_label = ui.label("").classes("text-xs text-gray-500")
            with ui.row().classes("items-center gap-3 w-full mt-2") as exec_row:
                run_btn = ui.button("运行此配置", color="primary")
                skip_missing_sw = ui.checkbox("允许缺失边界（跳过并警告）", value=False).classes("text-xs")
                # disable()/enable() act on the Quasar "disable" prop; props("disabled") sets a
                # DIFFERENT key that enable() cannot clear (verified) and the button stays dead.
                run_btn.disable()
                stop_btn = ui.button("⏹ 强制终止", color="negative")
                gui_btn = ui.button("打开 Fluent 原生界面", color="secondary")

                def _launch_gui(case_path: str, dim: str):
                    """Launch the native GUI and keep the session object alive.

                    ``ui_mode="gui"`` is the parameter pyfluent 0.42.1 actually has (``UIMode.GUI``);
                    ``show_gui`` does not exist in this version. The returned session must be kept - if it
                    is garbage-collected the window can close underneath the user.
                    """
                    from cfdautopipe import solver_backend as _sb
                    from cfdautopipe.pyfluent_compat import launch_fluent

                    sess = _sb.launch_session(
                        None, launch_fn=launch_fluent, mode="solver", ui_mode="gui",
                        dimension=2 if str(dim).startswith("2") else 3,
                        processor_count=2, start_timeout=600)
                    if case_path:
                        try:
                            sess.tui.file.read_case(r'"%s"' % case_path)
                        except Exception:  # noqa: BLE001 - the window is already useful without it
                            pass
                    return sess

                async def on_open_gui() -> None:
                    """Non-blocking: the launch takes tens of seconds, so it runs off the event loop."""
                    if state.get("gui_session") is not None:
                        ui.notify("Fluent 界面已在本会话打开过一次（避免重复启动）", type="info")
                        return
                    case_path = (case_input.value or "").strip()
                    gui_btn.props(add="loading")
                    gui_btn.disable()
                    status_label.set_text("正在启动 Fluent 原生界面（约 30-60 秒）…")
                    try:
                        sess = await run.io_bound(_launch_gui, case_path,
                                                  state.get("dimension", "3d"))
                    except Exception as exc:  # noqa: BLE001 - headless / no licence / no case
                        msg = (f"无法打开 GUI（可能无图形界面）：{type(exc).__name__}: {exc}。"
                               "已在资源管理器打开算例目录。")
                        error_label.set_text(msg)
                        ui.notify(msg, type="warning")
                        status_label.set_text("GUI 未启动（已降级为打开目录）")
                        gui_btn.props(remove="loading")
                        gui_btn.enable()
                        try:
                            target = Path(case_path).parent if case_path else Path(".")
                            picker.open_in_explorer(str(target))
                        except Exception:  # noqa: BLE001
                            pass
                        return
                    state["gui_session"] = sess
                    gui_btn.props(remove="loading")
                    gui_btn.enable()
                    status_label.set_text("已启动 Fluent 原生界面")
                    ui.notify("已启动 Fluent 原生界面", type="positive")

                gui_btn.on("click", on_open_gui)
                stop_btn.disable()
                stop_btn.set_visibility(False)
                report_btn = ui.button("生成报告", color="secondary")
                report_btn.props("outline")
                report_btn.disable()

            error_label = ui.label("").classes("text-red-600 text-xs whitespace-pre-wrap")

            # Live run state: phase + iteration progress, visible without opening the terminal.
            with ui.row().classes(
                    "w-full items-center gap-2 px-2 py-1 rounded bg-slate-50 border") as live_run_bar:
                run_phase = ui.label("就绪").classes("text-xs font-semibold text-slate-700")
                run_iter = ui.label("").classes("text-xs text-slate-500")
                run_progress = ui.linear_progress(value=0.0, show_value=False) \
                    .classes("flex-1 min-w-24").props("rounded")
            try:
                from cfdautopipe import solver_backend as _sb

                _sim_sel = _sb.select_backend(None, None)
                if _sim_sel.simulated:
                    ui.label(
                        "🧪 模拟运行模式（fake backend · scenario="
                        f"{_sim_sel.scenario or 'steady_converge'}）"
                        "：结果仅用于开发/测试，不是真实 Fluent 求解"
                    ).classes("text-xs text-orange-700 font-semibold w-full")
            except Exception:  # noqa: BLE001
                pass

            # Failure card: deterministic output only; no model diagnosis is built in.
            with ui.card().classes("w-full p-2 border-l-4 border-red-500") as diagnosis_card:
                diagnosis_title = ui.label("运行失败").classes(
                    "text-sm font-semibold text-red-700")
                diagnosis_body = ui.label("").classes(
                    "text-xs text-gray-700 whitespace-pre-wrap")
                diagnosis_card.set_visibility(False)

            # 步骤条：事件驱动的动态列表。ui.stepper 要求步骤在构建时确定，而我们的步骤来自运行中的
            # 事件流，所以用同样的信息做成实时行，而不是预先伪造步骤名。
            with ui.column().classes("w-full") as steps_wrap:
                ui.label("步骤").classes("text-xs font-semibold text-gray-500 mt-3")
                steps_box = ui.column().classes("w-full")

            with ui.column().classes("w-full") as term_wrap:
                with ui.expansion("终端日志 (stdout/stderr) — 运行后才有输出，失败会自动展开",
                                  icon="terminal", value=False).classes("w-full") as term_exp:
                    log_view = ui.log().classes(
                        "w-full h-48 border rounded p-2 text-xs bg-black text-green-200")
                    log_view.push("（等待运行：这里显示求解器的 stdout / stderr）")

            def _log_note(text: str) -> None:
                """Write a non-chat system note to the terminal log."""
                line = str(text or "").strip()
                if not line:
                    return
                try:
                    log_view.push("[日志] " + line)
                except Exception:  # noqa: BLE001
                    pass

            def _propose(before: dict, after_text: str, *, why: str) -> None:
                """Show a diff dialog; apply to the form only after explicit confirmation.

                Nothing is written to disk here - the normal 保存 button stays the only write path.
                """
                try:
                    after, _err = params.parse(after_text or "")
                except Exception:  # noqa: BLE001
                    after = {}
                rows = summary_diff_rows(after, before)
                if not rows:
                    error_label.set_text("没有产生任何改动")
                    ui.notify("没有可应用的改动", type="warning")
                    return
                md = format_diff_markdown(rows)
                with ui.dialog() as dlg, ui.card().classes("w-[40rem] max-w-full"):
                    ui.label(f"{why}：改动 {len(rows)} 项 · 确认后应用到表单（尚未写入文件）").classes(
                        "text-xs font-semibold text-orange-700")
                    with ui.element("div").classes("w-full max-h-96 overflow-auto"):
                        ui.markdown(md).classes("text-xs")
                    with ui.row().classes("gap-2 justify-end w-full mt-2"):
                        ok_btn = ui.button("应用到表单", color="primary").props("dense")
                        ui.button("取消", on_click=dlg.close).props("flat dense")

                        def _apply() -> None:
                            load_draft(after, source=f"{why}（未保存）", keep_baseline=True)
                            state["dirty"] = True
                            dlg.close()
                            status_label.set_text("已应用提案（未保存）")
                            render_params()
                            render_boundaries()
                            ui.notify("已应用到表单；请点击「保存」写入 YAML", type="positive")

                        ok_btn.on("click", _apply)
                dlg.open()

            def _baseline_info():
                """(base_name, geometry_file) for a suggestion started from an empty editor.

                The geometry comes from the project's inputs/, so a generated config points at a file
                that exists on disk instead of leaving geometry.file empty.
                """
                name = state.get("project") or "webui_config"
                geo = None
                try:
                    _cand = str(case_input.value or "").strip()
                except Exception:  # noqa: BLE001
                    _cand = ""
                if _cand and Path(_cand).is_file() and Path(_cand).suffix.lower() in {
                        ".scd", ".scdoc", ".scdocx", ".step", ".stp", ".x_t", ".xt",
                        ".iges", ".igs", ".msh", ".msh.h5", ".cas", ".cas.h5"}:
                    geo = str(Path(_cand).resolve())
                if geo is None and state["project_path"]:
                    inputs = sorted((Path(state["project_path"]) / "inputs").glob("*"))
                    for cand in inputs:
                        if cand.suffix.lower() in {".scdoc", ".step", ".stp", ".x_t", ".xt",
                                                   ".iges", ".igs"}:
                            geo = str(cand.resolve())
                            break
                    if geo is None and inputs:
                        geo = str(inputs[0].resolve())
                if not geo:
                    # inputs/ 里没有时，用上下文框里选中的那份（模型可能在 upload/ 或任意路径）
                    try:
                        cand = str(case_input.value or "").strip()
                    except Exception:  # noqa: BLE001 - 控件尚未建立
                        cand = ""
                    if cand and Path(cand).suffix.lower() in {
                            ".scd", ".scdoc", ".scdocx", ".step", ".stp", ".x_t", ".xt",
                            ".iges", ".igs", ".msh", ".msh.h5", ".cas", ".cas.h5"}:
                        geo = str(Path(cand).resolve())
                return name, geo

            def _set_case_file(mesh_path: str) -> None:
                """Use a generated mesh/case as the case_file (a click in the tree)."""
                state["draft"] = params.set_path(state.get("draft") or {},
                                                 "case_file", str(mesh_path))
                _after_edit(rebuild=True)
                ui.notify(f"case_file = {Path(mesh_path).name}", type="positive")

            def _ensure_geometry_file(draft: dict) -> dict:
                """If the draft has no geometry/case but the context box points at a real file, use it."""
                out = draft or {}
                if params.get_path(out, "geometry.file") or params.get_path(out, "case_file"):
                    return out
                _n, _g = _baseline_info()
                if _g and Path(_g).is_file():
                    out = params.set_path(out, "geometry.file", _g)
                    state["model_ok"] = True
                    try:
                        model_status.set_text(f"物理模型：{Path(_g).name}")
                    except Exception:  # noqa: BLE001 - the label may not exist yet
                        pass
                return out

            def _seed_context(draft: dict, force_boundaries: bool = False) -> dict:
                """Fill geometry.file and the boundary table from what the page already knows.

                The config must stay legal and runnable even when the model returns no patch. Measured gaps
                this closes: the file lived in upload/ while _baseline_info only scanned inputs/ (so
                geometry.file stayed null), and a fresh draft never received the extracted zones.
                """
                out = _ensure_geometry_file(dict(draft or {}))
                if not params.get_path(out, "geometry.file"):
                    try:
                        _n, _g = _baseline_info()
                    except Exception:  # noqa: BLE001
                        _g = None
                    if _g:
                        out = params.set_path(out, "geometry.file", _g)
                if not ((out.get("mesh") or {}).get("engine")):
                    _ext = _bbox_mm()
                    out["mesh"] = params.default_mesh(
                        target_size=(round(max(_ext) / 50.0, 6) if _ext else None),
                        bl_walls=[z for z in (state.get("zones") or [])
                                  if "airfoil" in str(z).lower()])
                    state["mesh_defaulted"] = True
                if state.get("zones") and (force_boundaries or not params.boundary_names(out)):
                    out, _added = params.ensure_boundaries(
                        out, list(state["zones"]), dict(state.get("zone_types") or {}))
                return out

            def _current_file():
                return Path(state["yaml_path"]) if state["yaml_path"] else None

            def is_dirty() -> bool:
                # The draft is the truth; the YAML text is only its serialisation, so "dirty" means
                # "the draft has changed since it was loaded or saved".
                return bool(state.get("dirty"))

            def check_dirty_or_warn() -> bool:
                if is_dirty():
                    msg = "编辑器里有未保存的修改：请先保存，否则用的是磁盘上的旧内容。"
                    error_label.set_text(msg)
                    ui.notify(msg, type="warning")
                    return True
                return False


            # ---------- 保存 ----------
            def _override_conflicts() -> list:
                """Trunk-vs-override disagreements. Two books must not reach a run."""
                overrides = ((state.get("draft") or {}).get("solve") or {}).get(
                    "pyfluent_overrides") or {}
                return fluent_reflect.conflicts(state.get("draft") or {}, overrides)

            def save_yaml(force_new: bool = False) -> tuple:
                """The ONE write path. Returns ``(ok, message)`` so callers can act, not guess."""
                if (yaml_editor.value or "") != state.get("draft_text"):
                    parsed, err = params.parse(yaml_editor.value or "")
                    if err:
                        msg = f"YAML 语法错误：{err}"
                        error_label.set_text(msg)
                        ui.notify("YAML 语法错误，未保存", type="negative")
                        return False, msg
                    state["draft"] = parsed
                    state["dirty"] = True
                found = _override_conflicts()
                if found:
                    c = found[0]
                    msg = (f"主干与 overrides 冲突：{c['main']}={c['main_value']!r} "
                           f"vs override {c['path']}={c['override_value']!r}。"
                           "删掉该 override 或改成一致后再保存。")
                    error_label.set_text(msg)
                    ui.notify("主干与 overrides 冲突，已拒绝保存", type="negative")
                    return False, msg
                if True:
                    cmds = [ln.strip() for ln in (tui_editor.value or "").splitlines()
                            if ln.strip()]
                    if cmds:
                        state["draft"] = params.set_path(state["draft"],
                                                         "solve.custom_tui", cmds)
                    else:
                        state["draft"] = params.delete_path(state["draft"],
                                                            "solve.custom_tui")
                content = params.serialize(state.get("draft") or {})
                if not content.strip():
                    msg = "编辑器是空的：请从项目 yaml/ 载入一份配置，或新建项目配置。"
                    error_label.set_text(msg)
                    ui.notify(msg, type="warning")
                    return False, msg
                if not state.get("project_path"):
                    _from_draft = params.project_from_draft(state.get("draft") or {})
                    if _from_draft and Path(_from_draft).is_dir():
                        state["project_path"] = _from_draft
                        state["project"] = Path(_from_draft).name
                if not state.get("project_path"):
                    _inferred = params.project_from_yaml_path(state.get("yaml_path"))
                    if _inferred and Path(_inferred).is_dir():
                        state["project_path"] = _inferred
                        state["project"] = Path(_inferred).name
                if not state.get("project_path"):
                    msg = "YAML 属于项目：请先在左侧选择或新建项目，再保存。"
                    error_label.set_text(msg)
                    ui.notify(msg, type="negative")
                    return False, msg
                yaml_dir = Path(state["project_path"]) / "yaml"
                p = None if force_new else _current_file()
                if p is not None and Path(p).resolve().parent != yaml_dir.resolve():
                    p = None
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                creating = p is None
                if creating:
                    p = yaml_dir / f"webui_{ts}.yaml"
                    ok, msg = create_yaml_text(p, content)
                else:
                    ok, msg = save_yaml_text(p, content, expect_mtime=state["mtime"])
                if not ok:
                    error_label.set_text(msg)
                    ui.notify(msg, type="negative")
                    return False, msg
                state["yaml_path"] = str(p)
                state["saved_content"] = content
                state["draft_text"] = content
                state["dirty"] = False
                state["mtime"] = p.stat().st_mtime
                run_btn.enable()
                error_label.set_text("")
                status_label.set_text(f"已新建 {p.name}" if creating else "已保存")
                ui.notify(msg, type="positive")
                try:
                    rebuild_project_files()
                except Exception:  # noqa: BLE001
                    pass
                return True, (f"已新建 {p.name}" if creating else f"已保存 {p.name}")

            def _on_save_click(force_new: bool = False) -> None:
                ok, msg = save_yaml(force_new=force_new)
                if not ok:
                    error_label.set_text(msg)
                else:
                    ui.notify(msg, type="positive")

            save_btn.on("click", _on_save_click)
            save_as_btn.on("click", lambda: _on_save_click(force_new=True))

            def _undo_draft() -> None:
                text = state["edit_history"].undo(state.get("draft_text") or "")
                if not text:
                    ui.notify("没有可撤销的修改", type="warning")
                    return
                data, err = params.parse(text)
                if err:
                    ui.notify("撤销快照无法解析", type="negative")
                    return
                load_draft(data, source="撤销", keep_baseline=True,
                           record_history=False, mark_dirty=True)
                status_label.set_text("已撤销（未保存）")

            def _redo_draft() -> None:
                text = state["edit_history"].redo(state.get("draft_text") or "")
                if not text:
                    ui.notify("没有可重做的修改", type="warning")
                    return
                data, err = params.parse(text)
                if err:
                    ui.notify("重做快照无法解析", type="negative")
                    return
                load_draft(data, source="重做", keep_baseline=True,
                           record_history=False, mark_dirty=True)
                status_label.set_text("已重做（未保存）")

            undo_btn.on("click", _undo_draft)
            redo_btn.on("click", _redo_draft)

            def _undo_redo_key(e) -> None:
                try:
                    if not (e.action.keydown and e.modifiers.ctrl):
                        return
                    name = str(getattr(getattr(e, "key", None), "name", "")).lower()
                    if name == "z" and not e.modifiers.shift:
                        _undo_draft()
                    elif name == "y" or (name == "z" and e.modifiers.shift):
                        _redo_draft()
                except Exception:  # noqa: BLE001
                    pass

            ui.keyboard(on_key=_undo_redo_key, ignore=["input", "select", "button"])

            # ---------- 运行（子进程：真终端 + 可精确终止） ----------
            def _prepare_run_dir() -> Path:
                """One directory per run; a project run lives under the project, otherwise webui_runs."""
                if state["project_path"]:
                    return new_run_dir(Path(state["project_path"]))
                return new_run_dir(RUNS_ROOT, subdir="_unmanaged")

            def _write_run_config(run_dir: Path, content: str) -> tuple[Path, str]:
                """Write this run's own config copy; return (path, note).

                A project run owns its artifacts, so ``output_dir`` is pointed at the run directory -
                otherwise two runs would overwrite each other's products. Without a project the file's
                own output_dir is respected (the examples/ workflow stays exactly as before).

                Paths are ABSOLUTIZED, and that is not cosmetic: ``geometry.file`` / ``case_file`` are
                resolved relative to the YAML's own directory, so a copy written into
                ``runs/<ts>/`` with a relative ``../tests/...`` path points at
                ``runs/<ts>/../tests/...`` instead. Measured on a real probe: the run died in 2 s with
                "geometry not found: ...\\projects\\webui_runs\\_probe\\tests\\test_case\\airfoil.scdoc".
                Building the copy from the loaded cfg keeps the paths the loader already resolved.
                """
                note = ""
                text = content
                try:
                    base = load_and_validate(str(Path(state["yaml_path"])))
                    data = to_config_dict(base)
                    notes = []

                    def _repair_path(raw):
                        """Undo a path that was resolved relative to the YAML dir twice."""
                        import re as _re

                        s_ = str(raw or "")
                        if not s_ or Path(s_).is_file():
                            return s_
                        m_ = _re.search(r"[\\/]yaml[\\/]projects[\\/][^\\/]+[\\/]", s_)
                        if m_:
                            cand = Path(s_[:m_.start()]) / s_[m_.end():]
                            if cand.exists() or True:
                                return str(cand)
                        return s_

                    for _k in ("geometry", "case_file"):
                        if _k == "case_file" and data.get("case_file"):
                            data["case_file"] = _repair_path(data["case_file"])
                    if state["project_path"]:
                        notes.append(f"output_dir: {data.get('output_dir')} → {run_dir}")
                        abs_run = str(Path(run_dir).resolve())
                        data["output_dir"] = abs_run
                    text = yaml_with_header(normalize_config(data))
                    note = "；".join(notes)
                except Exception as exc:  # noqa: BLE001
                    # Fall back to the editor text: a copy that does not load is refused below by
                    # create_yaml_text, so a bad fallback cannot produce a bad run.
                    note = f"未改写配置（{type(exc).__name__}: {exc}），使用编辑器原文"
                target = run_dir / "config.yaml"
                ok, msg = create_yaml_text(target, text)
                if not ok:
                    raise RuntimeError(msg)
                return target, note

            def _load_run_summary(out_dir) -> dict:
                """Newest *.result.json written by the CLI (CL/CD/converged), or {}."""
                try:
                    import json as _json

                    files = sorted(Path(str(out_dir)).glob("*.result.json"),
                                   key=lambda q: q.stat().st_mtime)
                    if files:
                        return _json.loads(files[-1].read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    pass
                return {}

            def _result_payload(summary: dict) -> dict:
                """Only persist real coefficient data; never invent zeros."""
                if not summary:
                    return {}
                cl, cd = summary.get("CL"), summary.get("CD")
                if cl is None or cd is None or summary.get("forces_complete") is False:
                    return {}
                try:
                    cl_f, cd_f = float(cl), float(cd)
                except (TypeError, ValueError):
                    return {}
                return {
                    "CL": cl_f, "CD": cd_f,
                    "LD": (cl_f / cd_f) if cd_f else None,
                    "converged": summary.get("converged"),
                    "iterations": summary.get("iterations"),
                    "max_iterations": summary.get("max_iterations"),
                    "forces_complete": summary.get("forces_complete"),
                    "simulated": bool(summary.get("simulated")),
                    "backend": summary.get("backend"),
                    "scenario": summary.get("scenario"),
                }

            def _show_run_summary(summary: dict) -> None:
                if not summary:
                    return
                converged = summary.get("converged")
                iters = summary.get("iterations")
                max_iters = summary.get("max_iterations")
                simulated = bool(summary.get("simulated")
                                 or str(summary.get("backend") or "") == "fake")
                if simulated:
                    head = "🧪 模拟运行完成（非真实求解）"
                elif converged:
                    head = "✅ 求解完成（已收敛）"
                else:
                    head = (f"⚠️ 求解完成但**未收敛**"
                            f"（{iters if iters not in (None, '') else '?'}"
                            f"/{max_iters or '?'} 步）")
                lines = [head]
                if simulated:
                    scen = summary.get("scenario") or ""
                    lines.append("模拟后端：fake" + (f" · 场景：{scen}" if scen else "")
                                 + "（结果仅用于开发/测试，不可作为验证结果）")
                if summary.get("CL") is not None:
                    lines.append(f"CL = {float(summary['CL']):.6g}    "
                                 f"CD = {float(summary['CD']):.6g}")
                if summary.get("forces_complete") is False:
                    lines.append("（力/系数未取到，见终端日志）")
                try:
                    log_view.push("\n".join(lines))
                except Exception:  # noqa: BLE001
                    pass
                _warn = [str(w) for w in (summary.get("mesh_warnings") or [])]
                _badges = []
                if simulated:
                    _badges.append("🧪 模拟运行（non-real, fake backend）— 结果不可用于验证")
                if converged is False:
                    _badges.append(f"⚠️ 未收敛（{iters or '?'}/{max_iters or '?'} 步）"
                                   "：CL/CD 不可用于结论")
                for _w in _warn[:3]:
                    _badges.append("⚠️ 网格： " + _w[:160])
                run_banner.set_text("\n".join(_badges))
                run_banner.set_visibility(bool(_badges))
                status_label.set_text(
                    ("🧪 模拟运行完成" if simulated else
                     ("⚠️ 未收敛" if converged is False else "✅ 执行成功"))
                    + f"（{iters or '-'} 步）")

            def _apply_run_progress(events) -> None:
                st = latest_progress(events)
                label = progress_label(st)
                run_phase.set_text(label)
                msg = str(st.get("message") or "")
                run_iter.set_text(msg[:120])
                pct = st.get("percent")
                run_progress.props(remove="indeterminate")
                run_progress.set_value((pct or 0.0) / 100.0)
                try:
                    result_run_status.set_text(label)
                except Exception:  # noqa: BLE001 - result pane may not exist yet
                    pass

            def poll_run() -> None:
                h = state.get("run")
                if h is None:
                    return
                for line in h.take_lines():
                    log_view.push(line)
                    state["run_tail"] = (state.get("run_tail", "") + "\n" + line)[-6000:]
                new_events = h.take_events()
                if new_events:
                    _apply_run_progress(new_events)
                    rebuild_steps(h.step_names())
                st = h.refresh()
                if st == RUNNING:
                    return
                # transitions only once
                state["last_run_events"] = list(h.events)[-80:]
                state["run"] = None
                state["is_running"] = False
                run_btn.props(remove="loading")
                run_btn.enable()
                run_btn.set_visibility(True)
                stop_btn.disable()
                stop_btn.set_visibility(False)
                save_btn.enable()
                rebuild_tree(force=True)
                if h.out_dir:
                    state["last_output_dir"] = str(h.out_dir)
                    log_view.push(f"[产物目录] {h.out_dir}")
                if st == DONE:
                    _summary = _load_run_summary(
                        h.out_dir or state.get("last_output_dir"))
                    _show_run_summary(_summary)
                    # Persist the engineering result next to the lifecycle fields.
                    # A write failure must not turn a completed run into a failure.
                    try:
                        _payload = _result_payload(_summary)
                        if _payload and state.get("last_run_dir"):
                            update_run_json(state["last_run_dir"],
                                            result=_payload,
                                            out_dir=str(h.out_dir or ""))
                    except Exception as exc:  # noqa: BLE001
                        log_view.push(f"[结果] run.json 写入失败：{type(exc).__name__}: {exc}")
                    state["pending_flow"] = True
                    run_phase.set_text("完成")
                    run_iter.set_text("已结束")
                    run_progress.set_value(1.0)
                    diagnosis_card.set_visibility(False)
                    try:
                        result_run_status.set_text("完成")
                    except Exception:  # noqa: BLE001
                        pass
                    status_label.set_text("✅ 执行成功")
                    ui.notify("执行成功", type="positive")
                    try:
                        _select_run(state.get("last_run_dir"))
                        show_3d()
                    except Exception:  # noqa: BLE001 - a missing figure must not break the finish path
                        pass
                elif st == CANCELLED:
                    run_phase.set_text("已取消")
                    run_iter.set_text("")
                    diagnosis_card.set_visibility(False)
                    status_label.set_text("⏹ 已终止（未计入历史）")
                    log_view.push("[已终止] 由用户强制终止；本次运行没有完成记录。")
                    ui.notify("已终止", type="warning")
                else:
                    run_phase.set_text("失败")
                    run_iter.set_text(f"exit={h.exit_code}")
                    diagnosis_card.set_visibility(True)
                    diagnosis_title.set_text("运行失败")
                    diagnosis_body.set_text(
                        "最后一次输出：\n" + (state.get("run_tail") or "（无 stdout）")[-1200:])
                    status_label.set_text(f"❌ 执行失败（exit={h.exit_code}）")
                    ui.notify("执行失败，请查看终端输出", type="negative")
                    term_exp.value = True          # 失败时把终端摊开，别让人去找

            def rebuild_steps(names) -> None:
                """Live step list. ui.stepper needs its steps declared at build time; ours are
                discovered from the event stream, so rows are rebuilt as they arrive."""
                steps_box.clear()
                with steps_box:
                    if not names:
                        ui.label("（等待步骤事件…）").classes("text-xs text-gray-500")
                        return
                    for i, n in enumerate(names, 1):
                        ui.label(f"{i}. {n}").classes("text-xs")

            async def on_run():
                if state["is_running"] or not state["yaml_path"]:
                    return
                draft = state.get("draft") if isinstance(state.get("draft"), dict) else {}
                solve_d = draft.get("solve") if isinstance(draft.get("solve"), dict) else {}
                geom_d = draft.get("geometry") if isinstance(draft.get("geometry"), dict) else {}
                input_summary = draft.get("case_file") or geom_d.get("file") or "-"
                summary = (
                    f"工况：{draft.get('name') or '-'}\n"
                    f"求解器：{draft.get('solver') or 'fluent'}\n"
                    f"最大迭代：{solve_d.get('max_iterations', '-')}\n"
                    f"停时/停滞超时：{solve_d.get('stall_timeout_sec', '-')} s\n"
                    f"输入：{input_summary}")
                with ui.dialog() as confirm_dlg, ui.card().classes("w-[32rem]"):
                    ui.label("确认真实求解（需要明确同意）").classes("font-semibold")
                    ui.label(summary).classes("text-xs whitespace-pre-line")
                    ui.label(
                        "确认后会记录本次批准并启动真实求解进程；只读 dry-run 不需要确认。"
                    ).classes("text-xs text-gray-600")

                    async def _confirm_run():
                        confirm_dlg.close()
                        await _launch_approved_run()

                    ui.button("确认并开始", on_click=_confirm_run).props("color=primary")
                    ui.button("取消", on_click=confirm_dlg.close).props("flat")
                confirm_dlg.open()

            async def _launch_approved_run():
                if state["is_running"] or not state["yaml_path"]:
                    return
                try:
                    state["draft"] = params.set_path(
                        state.get("draft") or {}, "boundary.missing_boundary_policy",
                        "skip" if skip_missing_sw.value else "fail")
                except Exception:  # noqa: BLE001
                    pass
                state["draft"] = _ensure_geometry_file(state.get("draft") or {})
                pre = run_ready(state["draft"])
                if not pre["ok"]:
                    for _e in pre["errors"]:
                        log_view.push("[预检] " + _e)
                    with ui.dialog() as dlg, ui.card().classes("w-[32rem]"):
                        ui.label("无法运行：配置缺少必要条件").classes(
                            "font-semibold text-red-700")
                        for _e in pre["errors"]:
                            ui.label("• " + _e).classes("text-xs")
                        with ui.row().classes("gap-2"):
                            if pre.get("fix_suggestions"):
                                def _apply_fixes() -> None:
                                    from cfdautopipe.physics_rules import apply_suggestions

                                    load_draft(apply_suggestions(
                                        state.get("draft") or {},
                                        pre["fix_suggestions"]),
                                        source="物理规则一键修复")
                                    dlg.close()
                                    ui.notify("已应用修复，请再次运行", type="positive")

                                ui.button("一键修复", on_click=_apply_fixes).props(
                                    "dense color=primary")
                            ui.button("知道了", on_click=dlg.close).props("flat dense")
                    dlg.open()
                    status_label.set_text("🔴 未运行：配置不完整")
                    _sync_ready()
                    return
                conflict = _override_conflicts()
                if conflict:
                    c = conflict[0]
                    error_label.set_text(
                        f"主干与 overrides 冲突：{c['main']} vs {c['path']}，拒绝运行。")
                    ui.notify("主干与 overrides 冲突，已拒绝运行", type="negative")
                    return
                # 运行前自动保存（仍走三道护栏）。以前是拒绝运行，用户只会觉得"跑不了"；
                # 现在把"屏幕上的内容"落盘后再跑，两者一致，且失败会中止并显示原因。
                if is_dirty():
                    log_view.push("[自动保存] 运行前把编辑器内容写入文件…")
                    _ok_save, _msg_save = save_yaml()
                    if not _ok_save:
                        error_label.set_text(_msg_save)
                        status_label.set_text("保存失败，已中止运行")
                        log_view.push(f"[自动保存] 失败：{_msg_save}")
                        return
                    if is_dirty():
                        ui.notify("保存失败，未开始运行（见红字）", type="negative")
                        return
                state["is_running"] = True
                run_btn.props(add="loading")
                run_btn.disable()
                run_btn.set_visibility(False)
                stop_btn.set_visibility(True)
                stop_btn.enable()
                save_btn.disable()
                run_phase.set_text("准备")
                run_iter.set_text("")
                run_progress.set_value(0.0)
                state["run_tail"] = ""
                state["last_run_events"] = []
                diagnosis_card.set_visibility(False)
                try:
                    result_run_status.set_text("准备")
                except Exception:  # noqa: BLE001
                    pass
                status_label.set_text("执行中…")
                error_label.set_text("")
                log_view.clear()
                steps_box.clear()

                try:
                    run_dir = await run.io_bound(_prepare_run_dir)
                    cfg_path, note = await run.io_bound(
                        _write_run_config, run_dir,
                        params.serialize(state.get("draft") or {}))
                    cfg = await run.io_bound(load_and_validate, str(cfg_path))
                    from cfdautopipe import run_approval as _run_approval

                    approval_record = _run_approval.create_approval(
                        cfg, approved_by="webui-user-confirmed",
                        source="user_conversation",
                        approval_ref="webui-confirm-dialog")
                    approval_path = Path(run_dir) / "run_approval.json"
                    _run_approval.write_approval_file(approval_record, approval_path)
                    approval_file = str(approval_path.resolve())
                    out_dir = str(cfg.output_dir)
                    name = cfg.name
                    events = Path(out_dir) / f"{name}.events.jsonl"
                except Exception as exc:  # noqa: BLE001
                    state["is_running"] = False
                    run_btn.props(remove="loading")
                    run_btn.enable()
                    run_btn.set_visibility(True)
                    stop_btn.disable()
                    stop_btn.set_visibility(False)
                    save_btn.enable()
                    run_phase.set_text("准备失败")
                    status_label.set_text("❌ 无法准备运行")
                    error_label.set_text(f"准备运行失败：{type(exc).__name__}: {exc}")
                    ui.notify("准备运行失败", type="negative")
                    return

                state["last_run_dir"] = str(run_dir)
                log_view.push(f"--- 运行 {cfg_path} ---")
                log_view.push(f"run dir  : {run_dir}")
                log_view.push(f"output   : {out_dir}")
                if note:
                    log_view.push(f"[配置副本] {note}")
                log_view.push(f"events   : {events}")

                try:
                    from cfdautopipe import solver_backend as _sb

                    _backend = _sb.select_backend(None, None).name
                    state["run"] = start_yaml_run(
                        cfg_path, run_dir=run_dir, out_dir=out_dir,
                        events_path=events, cwd=Path.cwd(), auto_mesh=True,
                        backend=_backend, approval_file=approval_file)
                except Exception as exc:  # noqa: BLE001
                    state["is_running"] = False
                    state["run"] = None
                    run_btn.props(remove="loading")
                    run_btn.enable()
                    run_btn.set_visibility(True)
                    stop_btn.disable()
                    stop_btn.set_visibility(False)
                    run_phase.set_text("启动失败")
                    status_label.set_text("❌ 启动失败")
                    error_label.set_text(f"启动失败：{type(exc).__name__}: {exc}")
                    ui.notify("启动失败", type="negative")
                    return
                log_view.push(f"pid      : {state['run'].pid}")

            run_btn.on("click", on_run)

            def on_stop():
                h = state.get("run")
                if h is None:
                    ui.notify("当前没有在跑的任务", type="warning")
                    return
                status_label.set_text("正在终止…")
                log_view.push(f"[终止] 请求终止 pid={h.pid}（含其子进程）")
                action = h.stop(grace=5.0)
                log_view.push(f"[终止] procguard 结果：{action}")
                ui.notify("已请求终止", type="warning")

            stop_btn.on("click", on_stop)
            ui.timer(0.4, poll_run)

        # ================= 结果栏：结果卡片 / 报告 / 3D 快照 / 流场云图 =================
        with ui.column().classes(
                "w-1/4 h-full overflow-auto p-2 panel gap-2") as result_col:
            result_view = ui.column().classes("w-full gap-2")

        def _load_now(p: Path) -> None:
            """Actually replace the draft with the file (no questions asked)."""
            try:
                content = p.read_text(encoding="utf-8")
            except OSError as exc:
                ui.notify(f"读取失败：{exc}", type="negative")
                return
            state["yaml_path"] = str(p)
            # A YAML that lives in projects/<name>/yaml belongs to that project: adopt it, otherwise
            # saving after an import fails with "YAML 属于项目" even though the file is right there.
            _proj = params.project_from_yaml_path(str(p))
            if _proj and Path(_proj).is_dir():
                changed = state.get("project_path") != _proj
                state["project_path"] = _proj
                state["project"] = Path(_proj).name
                if changed:
                    try:
                        rebuild_projects()
                    except Exception:  # noqa: BLE001
                        pass
            state["saved_content"] = content
            state["mtime"] = p.stat().st_mtime
            yaml_editor.set_value(content)
            # dimension comes from the file: a 2D case read as 3D fails at the extractor.
            try:
                _norm = normalize_config(yaml.safe_load(content) or {})
                state["dimension"] = _norm.get("dimension", "3d")
                # 不再清空上下文框：YAML 自己声明的几何/case 就是它的上下文，直接填上。
                _geo = ((_norm.get("geometry") or {}).get("file")
                        or _norm.get("case_file") or "")
                if _geo:
                    case_input.set_value(str(_geo))
            except Exception:  # noqa: BLE001
                state["dimension"] = "3d"
            _d, _e = params.parse(content)
            load_draft(_d or {}, source=f"已载入 {p.name}")
            save_btn.enable()
            run_btn.enable()
            report_btn.enable()
            error_label.set_text("")
            status_label.set_text(f"已载入 {p.name}（{state['dimension']}）")

        def select_yaml(p: Path) -> None:
            if state["is_running"]:
                ui.notify("执行中，请稍候", type="warning")
                return
            if not state.get("dirty"):
                _load_now(p)
                return
            # Dirty: ask BEFORE touching any state; "cancel" returns with nothing changed.
            with ui.dialog() as dlg, ui.card().classes("w-[26rem]"):
                ui.label(f"当前配置有未保存修改。载入 {p.name} 会丢弃这些修改。").classes(
                    "text-sm")
                with ui.row().classes("gap-2 mt-2"):
                    b_save = ui.button("保存并载入", color="primary").props("dense")
                    b_drop = ui.button("放弃修改并载入", color="secondary").props(
                        "dense outline")
                    b_cancel = ui.button("取消").props("flat dense")

                def _go(choice: str) -> None:
                    dlg.close()
                    if choice == "cancel":
                        return
                    if choice == "save":
                        ok, msg = save_yaml()
                        if not ok:
                            ui.notify("未保存，因此没有载入", type="negative")
                            return
                    _load_now(p)

                b_save.on("click", lambda: _go("save"))
                b_drop.on("click", lambda: _go("discard"))
                b_cancel.on("click", lambda: _go("cancel"))
            dlg.open()


        # ================= 报告 =================
        async def on_report() -> None:
            if not state["yaml_path"]:
                ui.notify("请先载入一个 YAML", type="warning")
                return
            report_btn.props(add="loading")
            report_btn.disable()
            status_label.set_text("正在生成报告…")
            log_view.push(f"--- 生成报告：{state['yaml_path']} ---")
            log_view.push(f"[边界] {LITERATURE_NOTICE}")
            try:
                cfg = await run.io_bound(load_and_validate, state["yaml_path"])
                target = reports_dir(state["project_path"], state.get("last_run_dir"))
                res = await run.io_bound(generate_base_report, cfg, fmt="docx")
            except Exception as exc:  # noqa: BLE001
                report_btn.props(remove="loading")
                report_btn.enable()
                status_label.set_text("❌ 报告失败")
                log_view.push(f"[错误] {type(exc).__name__}: {exc}")
                ui.notify("报告生成失败", type="negative")
                return
            report_btn.props(remove="loading")
            report_btn.enable()
            if res.get("ok"):
                log_view.push(f"[报告] {res['path']}")
                log_view.push(f"[报告目录] {target}")
                try:
                    if state.get("last_run_dir"):
                        update_run_json(state["last_run_dir"], report={
                            "path": res["path"],
                            "has_notice": bool(res.get("has_notice")),
                        })
                        if state.get("selected_run_dir") == state.get("last_run_dir"):
                            _select_run(state.get("last_run_dir"))
                except Exception as exc:  # noqa: BLE001
                    log_view.push(f"[报告] run.json 写入失败：{type(exc).__name__}: {exc}")
                if not res.get("has_notice"):
                    log_view.push("[警告] 生成的报告里没找到「判断边界」声明，请人工确认。")
                    status_label.set_text("报告已生成（缺边界声明）")
                    ui.notify("报告已生成，但缺少边界声明", type="warning")
                else:
                    status_label.set_text("✅ 报告已生成")
                    ui.notify("报告已生成", type="positive")
            else:
                log_view.push(f"[报告失败] {res.get('message', '')}")
                status_label.set_text("❌ 报告失败")
                ui.notify("报告生成失败，详见日志", type="negative")

        report_btn.on("click", on_report)

    # ---- 终端与步骤：整宽放在底部，两个模式都可见 ----
    with ui.column().classes("w-full border-t") as bottom_box:
        pass


        def _newest_png() -> str:
            try:
                _proj = state.get("project_path")
                png = None
                if _proj:
                    png = (viewer.newest_in_project(_proj, "report_figure.png")
                           or viewer.newest_in_project(_proj, "*_view.png"))
                return viewer.to_runs_url(png, "projects") if png else ""
            except Exception:  # noqa: BLE001
                return ""

        def show_3d() -> None:
            """Show the rendered PNG. No WebGL, no CDN: the browser only loads an image."""
            url = _newest_png()
            if not url:
                info3d.set_text("还没有 3D 快照：点「生成 3D 快照」或跑一次算例")
                return
            v3d.set_source(url)
            info3d.set_text(f"已显示 {Path(url).name}")

        def make_3d() -> None:
            """Render on the server (pyvista off-screen) from the newest EnSight volume."""
            base = Path(state["project_path"] or "projects")
            case = None
            for cand in sorted(base.rglob("*.encas"), key=lambda q: q.stat().st_mtime, reverse=True):
                case = cand
                break
            if case is None:
                info3d.set_text("未找到 EnSight 导出（先跑一次算例）")
                return
            info3d.set_text(f"正在渲染 {case.parent.parent.name} …")
            try:
                from cfdautopipe import viz_utils

                res = next(iter(sorted(case.parent.parent.glob("*_residuals.json"))), None)
                png = viz_utils.generate_report_figure(
                    case, case.parent.parent / "report_figure.png", residuals_json=res,
                    dimension=state.get("dimension", "3d"))
            except Exception as exc:  # noqa: BLE001
                info3d.set_text(f"渲染失败：{type(exc).__name__}: {exc}")
                return
            if png:
                v3d.set_source(viewer.to_runs_url(png, "projects"))
                info3d.set_text(f"已生成 {Path(png).name}")
            else:
                info3d.set_text("渲染失败（详见服务端日志）")

        with result_view:
            # Delivery console: the first thing a user sees after a run — no log hunting.
            result_run_status = ui.label("就绪").classes(
                "text-xs font-semibold text-slate-600 px-1")
            result_empty = ui.label("尚无结果：运行一次或从左侧运行历史选择。").classes(
                "text-sm text-gray-600 p-2")
            with ui.card().classes("w-full p-2 border") as result_card:
                with ui.row().classes("w-full items-start gap-3 no-wrap"):
                    with ui.column().classes("flex-1"):
                        ui.label("CL").classes("text-xs text-gray-500")
                        cl_value = ui.label("—").classes("text-2xl font-bold text-gray-900")
                    with ui.column().classes("flex-1"):
                        ui.label("CD").classes("text-xs text-gray-500")
                        cd_value = ui.label("—").classes("text-2xl font-bold text-gray-900")
                    with ui.column().classes("flex-1"):
                        ui.label("L / D").classes("text-xs text-gray-500")
                        ld_value = ui.label("—").classes("text-2xl font-bold text-gray-900")
                    with ui.column().classes("flex-1"):
                        ui.label("状态").classes("text-xs text-gray-500")
                        result_status = ui.label("—").classes("text-sm font-semibold text-gray-700")
                result_meta = ui.label("").classes("text-xs text-gray-500 break-all")
                with ui.row().classes("items-center gap-2 w-full mt-1"):
                    report_slot = ui.column().classes("")
                    open_dir_btn = ui.button("打开运行目录", color="secondary").props("flat dense")
                    result_report_btn = ui.button(
                        "生成 / 更新报告", color="secondary",
                        on_click=lambda: ui.timer(0.01, on_report, once=True)).props("outline dense")
            result_card.set_visibility(False)

            def _render_report_slot(report_path: str, report_scope: str = "") -> None:
                report_slot.clear()
                with report_slot:
                    url = report_url(report_path, Path("projects").resolve())
                    if url:
                        ui.link("⬇ 下载最终报告 (.docx)", target=url).props(
                            "download").classes("text-sm font-semibold text-primary")
                        if report_scope == "project":
                            ui.label("项目最新报告（可能不是本 Run 产出）").classes(
                                "text-xs text-amber-700")
                    elif report_path:
                        ui.label("报告文件不存在，请重新生成").classes("text-xs text-red-600")
                    else:
                        ui.label("尚无报告").classes("text-xs text-gray-500")

            def _render_result(summary: dict) -> None:
                if not summary:
                    result_card.set_visibility(False)
                    result_empty.set_text("尚无结果：运行一次或从左侧运行历史选择。")
                    result_empty.set_visibility(True)
                    return
                cl, cd, ld = summary.get("CL"), summary.get("CD"), summary.get("LD")
                if cl is None or cd is None:
                    result_card.set_visibility(False)
                    result_empty.set_text(
                        "该 Run 没有系数结果（可能失败/取消，或旧结果文件缺失）。"
                        + (f"\n报告：{summary.get('report_path')}" if summary.get("report_path") else ""))
                    result_empty.set_visibility(True)
                    _render_report_slot(summary.get("report_path") or "", summary.get("report_scope") or "")
                    return
                result_empty.set_visibility(False)
                result_card.set_visibility(True)
                cl_value.set_text(f"{float(cl):.4f}")
                cd_value.set_text(f"{float(cd):.4f}")
                ld_value.set_text(f"{float(ld):.2f}" if ld is not None else "—")
                status = str(summary.get("status") or "?")
                conv = summary.get("converged")
                it = summary.get("iterations")
                mx = summary.get("max_iterations")
                if status == "failed":
                    status_text = "❌ 失败"
                elif status == "cancelled":
                    status_text = "⏹ 已取消"
                elif conv is True:
                    status_text = "✅ 已收敛"
                elif conv is False:
                    status_text = f"⚠️ 未收敛（{it if it is not None else '?'}/{mx or '?'}）"
                else:
                    status_text = "状态未知"
                result_status.set_text(status_text)
                result_status.classes(
                    replace="text-sm font-semibold " +
                    ("text-green-700" if conv is True else
                     "text-amber-700" if conv is False else "text-gray-700"))
                result_meta.set_text(
                    f"Run: {summary.get('name')}  ·  {summary.get('run_dir')}"
                    + (f"\n输出: {summary.get('output_dir')}" if summary.get("output_dir") else ""))
                state["view_run_dir"] = str(summary.get("run_dir") or "")
                _render_report_slot(summary.get("report_path") or "", summary.get("report_scope") or "")

            def _open_selected_run() -> None:
                d = state.get("view_run_dir") or ""
                if not d:
                    ui.notify("没有可打开的运行目录", type="warning")
                    return
                try:
                    ui.notify(picker.open_in_explorer(str(d))["message"])
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"打开失败：{exc}", type="negative")

            open_dir_btn.on("click", _open_selected_run)

            def _select_run(run_dir) -> None:
                if not run_dir:
                    return
                state["selected_run_dir"] = str(run_dir)
                state["last_run_dir"] = str(run_dir)
                summary = summarize_run(run_dir, project_path=state.get("project_path"))
                _render_result(summary)

            run_banner = ui.label("").classes("text-xs text-red-700 w-full whitespace-pre-wrap")
            run_banner.set_visibility(False)
            with ui.row().classes("items-center gap-2 w-full"):
                b3d = ui.button("生成 3D 快照", on_click=make_3d).props("dense")
                b3d2 = ui.button("显示最新快照", on_click=show_3d).props("flat dense")
                info3d = ui.label("PNG 由服务端 pyvista 离屏渲染（无需 WebGL/CDN）").classes(
                    "text-xs text-gray-600")
            v3d = ui.image("").props("fit=contain").classes(
                "w-full rounded border border-gray-200").style(
                "width: 100%; height: auto; object-fit: contain")

            # ---- 流场云图：Fluent -> EnSight(pressure) -> PyVista, all in a subprocess ----
            async def _make_flow() -> None:
                if state.get("flow_busy"):
                    return
                _base = Path(state["project_path"]) / "reports" if state.get("project_path") \
                    else Path(str(state.get("last_run_dir") or ".")) / "reports"
                _base.mkdir(parents=True, exist_ok=True)
                _var = str(flow_var.value or "pressure")
                _root = Path(str(state.get("last_run_dir") or state.get("project_path") or "."))
                _cands = sorted(_root.rglob("ensight/*.encas"),
                                key=lambda q: q.stat().st_mtime) if _root.exists() else []
                # If a run just finished, NEVER fall back to an older project-wide EnSight: its fields may
                # differ (measured: an old velocity-only run served the pressure button).
                if not _cands and not state.get("last_run_dir") and state.get("project_path"):
                    _cands = sorted(Path(state["project_path"]).rglob("ensight/*.encas"),
                                    key=lambda q: q.stat().st_mtime)
                if not _cands:
                    flow_status.classes(replace="text-xs text-red-600")
                    flow_status.set_text("本次运行没有 EnSight 产物：先运行一次求解")
                    return
                _with_field = []
                for _c in _cands:
                    try:
                        _txt = _c.read_text(encoding="utf-8", errors="ignore").lower()
                    except OSError:
                        continue
                    if _var.lower() in _txt:
                        _with_field.append(_c)
                if _var.lower() == "pressure" and not _with_field:
                    flow_status.classes(replace="text-xs text-red-600")
                    flow_status.set_text("本次运行的 EnSight 只有 velocity，没有 pressure；"
                                         "请重新运行以导出压力")
                    log_view.push(f"[云图] 候选 EnSight：{[str(x) for x in _cands[-3:]]}")
                    return
                _encas = (_with_field or _cands)[-1]
                _png = _base / f"flow_{_var}_{datetime.datetime.now().strftime('%H%M%S')}.png"
                import subprocess
                import sys as _sys
                import time as _time

                state["flow_busy"] = True
                state["pending_flow"] = False
                flow_btn.props(add="loading")
                flow_btn.disable()
                flow_status.classes(replace="text-xs text-gray-600")
                flow_status.set_text(f"正在渲染 {_var}（约 10–30 秒）…")
                log_view.push(f"[云图] 渲染 {_var}：{_encas}")
                cmd = [_sys.executable, "-m", "cfdautopipe.post.render_worker",
                       "--case", str(_encas), "--out", str(_png), "--var", _var]
                try:
                    proc = await run.io_bound(subprocess.run, cmd, capture_output=True,
                                              text=True, timeout=600)
                    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
                    data = {}
                    if lines:
                        try:
                            import json as _json

                            data = _json.loads(lines[-1])
                        except Exception:  # noqa: BLE001
                            data = {}
                    if not data.get("ok"):
                        _why = data.get("reason") or (proc.stderr or "")[-300:] or "未知错误"
                        flow_status.classes(replace="text-xs text-red-600")
                        flow_status.set_text("云图生成失败：" + str(_why)[:200])
                        log_view.push("[云图] 失败：" + str(_why))
                        return
                    _url = viewer.to_runs_url(data["path"], "projects")
                    if not _url:
                        flow_status.classes(replace="text-xs text-red-600")
                        flow_status.set_text("图片不在 projects/ 下，无法显示")
                        return
                    flow_img.set_source(f"{_url}?t={int(_time.time())}")
                    summary = _load_run_summary(state.get("last_run_dir") or _base)
                    _conv = summary.get("converged")
                    _it = summary.get("iterations")
                    _mx = summary.get("max_iterations")
                    _tag = ("已收敛" if _conv else f"未收敛 {_it if _it is not None else '?'}/"
                            f"{_mx or '?'} 步") if summary else "收敛状态未知"
                    flow_status.classes(replace="text-xs text-green-700")
                    _rng = ""
                    if data.get("vmin") is not None and data.get("vmax") is not None:
                        _rng = f" · {float(data['vmin']):.3g}~{float(data['vmax']):.3g} Pa"
                    flow_status.set_text(f"{_var} 云图已生成{_rng} · {_tag}")
                    log_view.push(f"[云图] 完成：{data['path']}（{_tag}）")
                except Exception as exc:  # noqa: BLE001
                    flow_status.classes(replace="text-xs text-red-600")
                    flow_status.set_text(f"云图异常：{type(exc).__name__}: {exc}")
                    log_view.push(f"[云图] 异常：{type(exc).__name__}: {exc}")
                finally:
                    state["flow_busy"] = False
                    flow_btn.props(remove="loading")
                    flow_btn.enable()

            def _flow_tick() -> None:
                if state.get("pending_flow") and not state.get("flow_busy"):
                    state["pending_flow"] = False
                    ui.timer(0.05, _make_flow, once=True)

            with ui.row().classes("items-center gap-2 w-full"):
                ui.label("流场云图").classes("text-sm font-semibold")
                flow_var = ui.select(["pressure", "velocity"], value="pressure") \
                    .props("dense").classes("w-28 text-xs")
                flow_btn = ui.button("生成流场云图", on_click=_make_flow).props("dense")
                flow_status = ui.label("运行结束后自动出压力图；也可手动切换变量").classes(
                    "text-xs text-gray-600")
            flow_img = ui.image("").classes("w-full rounded border border-gray-200")
            ui.timer(0.8, _flow_tick)


        # ---- 模式切换：只切可见性 ----
        plan_only.extend([ctx_card, yaml_editor, params_wrap, issues_wrap,
                          yaml_preview])
        # steps_wrap / term_wrap are deliberately NOT here: the log must be readable from the plan
        # mode too. Switching modes only to read a log was a real complaint.
        exec_only.extend([exec_row])

        def set_mode(value) -> None:
            mode["name"] = value
            is_plan = (value == "plan")
            for el in plan_only:
                try:
                    el.set_visibility(is_plan)
                except Exception:  # noqa: BLE001 - a missing element must not break the switch
                    pass
            for el in exec_only:
                try:
                    el.set_visibility(not is_plan)
                except Exception:  # noqa: BLE001
                    pass
            if is_plan:
                mode_hint.set_text("配置模式：编辑与校验配置（运行入口在执行模式）")
            else:
                mode_hint.set_text("执行模式：运行 / 终止 / 终端 / 报告")

        ui.add_body_html(viewer.VIEWER_HTML)   # vtk.js 渲染器（含早调排队）

        def _auto_load_3d() -> None:
            """Load the newest run's 3D view on page open, so a demo needs no clicking."""
            if not state.get("project_path"):
                info3d.set_text("先选一个项目：3D 快照只显示当前项目的运行产物")
                return
            url = _newest_png()
            if not url:
                info3d.set_text("本项目还没有 3D 快照：跑一次算例后自动生成")
                return
            v3d.set_source(url)
            info3d.set_text("已自动显示最新 3D 快照")

        def _auto_load_result() -> None:
            """Restore the newest persisted result after a refresh."""
            if not state.get("project_path"):
                return
            runs = list_runs(state["project_path"])
            if runs:
                _select_run(runs[0].get("run_dir"))

        ui.timer(1.2, _auto_load_3d, once=True)
        ui.timer(1.4, _auto_load_result, once=True)
   # vtk.js 渲染器（含早调排队）
        mode_toggle.on_value_change(lambda e: set_mode(e.value))

        # 首屏就给出一个可编辑的完整默认基线：空白表格会让"参数表"看起来不存在。
        try:
            _bn, _geo = _baseline_info()
            load_draft(_seed_context(default_baseline(_bn, state["dimension"], _geo)),
                       source="默认基线（未保存）")
        except Exception:  # noqa: BLE001
            load_draft({}, source="空配置")
        try:
            _projects = list_projects()
            if _projects and not state.get("project_path"):
                select_project(_projects[0])
        except Exception:  # noqa: BLE001 - an empty projects/ is not an error
            pass
        set_mode("plan")

        # 终端与步骤是整宽底部区域（不属于某一模式专属的编辑面板）。
        try:
            steps_wrap.move(bottom_box)
            term_wrap.move(bottom_box)
        except Exception:  # noqa: BLE001
            pass



if __name__ in {"__main__", "__mp_main__"}:
    ui.run(title="CFDAutoPipe WebUI", port=8080, reload=False)
