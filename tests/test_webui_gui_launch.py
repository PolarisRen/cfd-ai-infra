"""The native-GUI launch: the parameter name and the non-blocking handler must not silently regress.

Measured facts this pins (pyfluent 0.42.1):
  * ``launch_fluent`` has NO ``show_gui``; the GUI switch is ``ui_mode`` and ``UIMode.GUI.value == "gui"``;
  * a real launch with ``ui_mode="hidden_gui"`` returned a ``Solver`` in 21 s and answered
    ``scheme.eval("(+ 1 2)")`` -> 3, then exited cleanly. That is why the code passes ``ui_mode``.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_gui_launch.py
"""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _harness import skip as _skip  # noqa: E402
from webui import picker

REPO = Path(__file__).resolve().parent.parent
APP = REPO / "webui" / "app.py"


def test_ui_mode_exists_and_gui_spelling_is_valid():
    try:
        from ansys.fluent.core.launcher.launch_options import UIMode
        import ansys.fluent.core as fl
    except ImportError as exc:
        _skip(f"requires ansys-fluent-core (real solver package): {exc}")

    assert UIMode.GUI.value == "gui", UIMode.GUI.value
    values = {m.value for m in UIMode}
    assert {"gui", "hidden_gui", "no_gui"} <= values, values
    # the parameter that does NOT exist must not creep back in
    assert "show_gui" not in inspect.signature(fl.launch_fluent).parameters


def test_the_button_passes_ui_mode_and_does_not_block_the_event_loop():
    src = APP.read_text(encoding="utf-8")
    assert 'ui_mode="gui"' in src, "GUI 按钮必须传 ui_mode"
    assert "show_gui=" not in src, "show_gui 在 0.42.1 不存在（注释提到它没关系，调用不行）"
    assert "async def on_open_gui" in src, "启动耗时数十秒，必须 async + io_bound，否则页面卡死"
    assert 'state["gui_session"]' in src, '会话对象必须被持有，否则可能被回收关窗'


def test_the_single_flight_guard_exists():
    src = APP.read_text(encoding="utf-8")
    assert "gui_session" in src and "已在本会话打开过一次" in src, "重复点击不应重复拉起 Fluent"


def test_model_gate_accepts_cad_and_case_but_not_logs():
    assert ".scdoc" in picker.MODEL_EXTS and ".msh" in picker.MODEL_EXTS
    assert ".cas" in picker.MODEL_EXTS
    assert ".log" not in picker.MODEL_EXTS and ".txt" not in picker.MODEL_EXTS


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all GUI-launch checks passed ({len(fns)})")
