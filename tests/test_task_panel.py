import time

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from clicky.actions import Action, parse_actions
from clicky.task_panel import TaskPanel
from clicky.tasks import TaskState


def wait_until(condition, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError("condition not met in time")


def pump(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture(autouse=True)
def _app_and_cleanup(qt_app):
    yield
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, TaskPanel):
            widget.close()
            widget.deleteLater()
    QCoreApplication.processEvents()


def test_window_never_takes_focus():
    panel = TaskPanel()
    assert panel.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_tags_alone_cause_no_side_effects():
    copied, opened, reads = [], [], []
    panel = TaskPanel(copy_text=copied.append, open_url=lambda url: opened.append(url) or True)
    panel.read_requested.connect(reads.append)
    panel.set_actions(parse_actions('[OPEN:x|https://example.com] [READ:c:\\x.json] <copy label="a">b</copy>'))
    panel.set_task(TaskState("g", ("a", "b"), 0))
    assert panel.isVisible() and copied == [] and opened == [] and reads == []


def test_copy_open_read_only_on_press(tmp_path):
    copied, opened, reads = [], [], []
    panel = TaskPanel(copy_text=copied.append, open_url=lambda url: opened.append(url.toString()) or True)
    panel.read_requested.connect(reads.append)
    panel.set_actions(
        (
            Action("copy", "a", "git status", "run"),
            Action("open", "x", "https://example.com"),
            Action("read", str(tmp_path), str(tmp_path)),
        )
    )
    for index in range(3):
        panel.press_action(index)
    assert copied == ["git status"] and opened == ["https://example.com"] and reads == [str(tmp_path)]


def test_open_revalidates_at_click_time(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    opened = []
    panel = TaskPanel(open_url=lambda url: opened.append(url) or True)
    panel.set_actions((Action("open", "n", str(note)),))
    note.unlink()
    panel.press_action(0)
    assert opened == []


def test_missing_read_target_offers_read_and_choose(tmp_path):
    reads = []
    panel = TaskPanel(choose_file=lambda: str(tmp_path / "picked.json"), choose_folder=lambda: str(tmp_path))
    panel.read_requested.connect(reads.append)
    panel.set_actions((Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"), Action("read", "?", "?")))
    panel.press_action(0)
    panel.press_choose(0)
    panel.press_choose(1)
    assert reads == ["c:\\nope\\x.json", str(tmp_path / "picked.json"), str(tmp_path)]


def test_step_buttons_and_close():
    commands, closed = [], []
    panel = TaskPanel()
    panel.step_command.connect(commands.append)
    panel.task_closed.connect(lambda: closed.append(1))
    panel.set_task(TaskState("g", ("a", "b"), 0))
    for kind in ("done", "repeat", "back"):
        panel.press_step(kind)
    panel.press_close()
    assert commands == ["done", "repeat", "back"] and closed == [1] and not panel.isVisible()


def test_lifecycle():
    panel = TaskPanel(loose_hide_seconds=0.05)
    panel.set_task(TaskState("g", ("a", "b"), 0))
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    panel.set_actions(())  # a reply with no actions keeps the old ones
    assert panel.actions() == (Action("copy", "a", "x", "paste"),)
    panel.clear_loose()
    assert panel.isVisible()  # clearing never ends a task
    panel.set_task(None)
    wait_until(lambda: not panel.isVisible())  # loose actions hide on their own


def test_area_changed_follows_visibility():
    areas = []
    panel = TaskPanel()
    panel.area_changed.connect(areas.append)
    panel.set_task(TaskState("g", ("a", "b"), 0))
    panel.press_close()
    assert isinstance(areas[0], QRect) and areas[-1] is None


# ----- beyond the brief: click-time refusals, timers, docking, mouse, painting -----


def test_open_refuses_dangerous_targets_when_clicked():
    opened = []
    panel = TaskPanel(open_url=lambda url: opened.append(url) or True)
    panel.set_actions(
        (
            Action("open", "share", "\\\\server\\share"),
            Action("open", "script", "javascript:alert(1)"),
            Action("open", "file link", "file:///c:/x.txt"),
        )
    )
    for index in range(3):
        panel.press_action(index)
    assert opened == []
    assert panel.button_rect(("action", 0)) is not None and not panel.button_enabled(("action", 0))


def test_network_read_path_offers_only_choose(tmp_path):
    reads = []
    panel = TaskPanel(choose_folder=lambda: str(tmp_path))
    panel.read_requested.connect(reads.append)
    panel.set_actions((Action("read", "\\\\server\\share\\x", "\\\\server\\share\\x"),))
    assert panel.button_rect(("action", 0)) is None and panel.button_rect(("choose", 0)) is not None
    panel.press_action(0)
    panel.press_choose(0)
    assert reads == [str(tmp_path)]


def test_cancelled_picker_reads_nothing():
    reads = []
    panel = TaskPanel(choose_folder=lambda: None)
    panel.read_requested.connect(reads.append)
    panel.set_actions((Action("read", "?", "?"),))
    panel.press_action(0)  # "?" has no Read button
    panel.press_choose(0)
    assert reads == []


def test_clear_loose_hides_actions_without_a_task():
    panel = TaskPanel()
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    assert panel.isVisible()
    panel.clear_loose()
    assert not panel.isVisible() and panel.actions() == ()


def test_finished_task_lingers_then_hides():
    panel = TaskPanel(finished_linger_seconds=0.05)
    panel.set_task(TaskState("g", ("a", "b"), 2, finished=True, finished_text="all set"))
    assert panel.isVisible() and not panel.has_task()
    wait_until(lambda: not panel.isVisible())


def test_hover_holds_the_hide_until_the_pointer_leaves():
    panel = TaskPanel(loose_hide_seconds=0.03)
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    panel.enterEvent(None)
    pump(0.15)
    assert panel.isVisible()
    panel.leaveEvent(None)
    wait_until(lambda: not panel.isVisible(), timeout=6.0)


def test_copied_flash_is_one_shot_and_timers_stop_when_hidden():
    copied = []
    panel = TaskPanel(copy_text=copied.append)
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    panel.press_action(0)
    assert panel.button_label(("action", 0)) == "Copied"
    panel.press_close()
    assert not panel.isVisible()
    assert all(not timer.isActive() for timer in panel.timers())


def test_active_task_runs_no_timer():
    panel = TaskPanel()
    panel.set_task(TaskState("g", ("a", "b"), 0))
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    assert all(not timer.isActive() for timer in panel.timers())


def test_docks_bottom_right_and_grows_upward():
    panel = TaskPanel()
    panel.set_task(TaskState("g", ("a", "b"), 0))
    available = panel.screen().availableGeometry()
    first = panel.geometry()
    assert first.right() <= available.right() and available.right() - first.right() < 40
    assert first.bottom() <= available.bottom() and available.bottom() - first.bottom() < 40
    panel.set_actions((Action("copy", "a", "line one\nline two\nline three", "run"),))
    second = panel.geometry()
    assert second.height() > first.height() and second.bottom() == first.bottom()
    assert second.right() == first.right()


def test_height_is_capped_and_actions_scroll():
    panel = TaskPanel()
    long_text = "\n".join(f"line {n}" for n in range(8))
    panel.set_task(TaskState("g", tuple(f"step {n}" for n in range(8)), 3, check="a window says ok"))
    panel.set_actions(tuple(Action("copy", f"c{n}", long_text, "paste") for n in range(3)))
    available = panel.screen().availableGeometry()
    assert panel.height() <= int(available.height() * 0.7) + 1
    assert panel.max_scroll() > 0


def test_clicks_reach_the_buttons_and_the_close_x():
    commands, copied, closed = [], [], []
    panel = TaskPanel(copy_text=copied.append)
    panel.step_command.connect(commands.append)
    panel.task_closed.connect(lambda: closed.append(1))
    panel.set_task(TaskState("g", ("a", "b"), 1))
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    for key in (("step", "done"), ("action", 0)):
        rect = panel.button_rect(key)
        QTest.mouseClick(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center().toPoint())
    close = panel.close_button_rect().center().toPoint()
    QTest.mouseClick(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, close)
    assert commands == ["done"] and copied == ["x"] and closed == [1] and not panel.isVisible()


def test_dragging_the_title_bar_moves_the_panel():
    panel = TaskPanel()
    panel.set_task(TaskState("g", ("a", "b"), 0))
    start = panel.pos()
    grab = QPoint(60, 20)
    QTest.mousePress(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, grab)
    QTest.mouseMove(panel, grab + QPoint(-30, -40))
    QTest.mouseRelease(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, grab + QPoint(-30, -40))
    assert panel.pos() != start


def test_nt_namespace_targets_are_never_touched_by_a_tag(monkeypatch):
    import pathlib

    touches = []

    def touched(*args, **kwargs):
        touches.append(args)
        raise OSError(f"filesystem touched: {args!r}")

    reads, opened = [], []
    panel = TaskPanel(open_url=lambda url: opened.append(url) or True)
    panel.read_requested.connect(reads.append)
    actions = parse_actions(r"[READ:\??\UNC\h\s\x] [READ:notes\x.json] [OPEN:x|\??\UNC\h\s]")
    with monkeypatch.context() as patch:  # scoped, so pytest can still report a failure
        for name in ("exists", "is_dir", "is_file", "stat", "lstat"):
            patch.setattr(pathlib.Path, name, touched)
        panel.set_actions(actions)
        for index in range(3):
            panel.press_action(index)
    assert touches == []
    assert [action.kind for action in panel.actions()] == ["read", "read", "open"]
    for index in (0, 1):  # network / not a full path: only Choose..., no Read
        assert panel.button_rect(("action", index)) is None and panel.button_rect(("choose", index)) is not None
    assert not panel.button_enabled(("action", 2))
    assert reads == [] and opened == []


def test_a_new_reply_between_press_and_release_fires_nothing():
    copied = []
    panel = TaskPanel(copy_text=copied.append)
    panel.set_actions((Action("copy", "a", "first", "paste"),))
    point = panel.button_rect(("action", 0)).center().toPoint()
    QTest.mousePress(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    panel.set_actions((Action("copy", "b", "never pressed for", "paste"),))
    QTest.mouseRelease(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    QTest.mousePress(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    panel.set_task(TaskState("g", ("a", "b"), 0))
    QTest.mouseRelease(panel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    assert copied == []


def test_capture_exclusion_on_first_show(monkeypatch):
    from clicky import task_panel

    calls = []
    monkeypatch.setattr(task_panel, "exclude_window_from_capture", lambda win_id: calls.append(win_id) or True)
    panel = TaskPanel()
    panel.set_task(TaskState("g", ("a", "b"), 0))
    assert calls == [int(panel.winId())]
    panel.press_close()
    panel.set_task(TaskState("g", ("a", "b"), 0))
    assert len(calls) == 1  # applied once


def test_every_row_kind_paints(tmp_path, caplog):
    panel = TaskPanel()
    panel.set_task(TaskState("set up the thing", ("open settings", "find it", "turn it on", "restart"), 1, "a tick"))
    panel.set_actions(
        (
            Action("copy", "config", '{\n  "a": 1\n}', "replace"),
            Action("open", "docs", "https://example.com/docs"),
            Action("open", "bad", "c:\\nope\\x.exe"),
            Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"),
            Action("read", str(tmp_path), str(tmp_path)),
            Action("read", "?", "?"),
        )
    )
    with caplog.at_level("ERROR", logger="clicky.task_panel"):
        image = panel.grab().toImage()
    assert not image.isNull() and image.width() > 300
    assert "Painting the task panel failed" not in caplog.text
