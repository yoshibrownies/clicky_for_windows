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
    wait_until(lambda: panel.button_enabled(("action", 0)))
    note.unlink()
    panel.press_action(0)
    wait_until(lambda: not panel.button_enabled(("action", 0)))  # the click's re-check found it gone
    pump(0.05)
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


# ----- the disk is touched only off the GUI thread -----


class HeldRunner:
    """A background runner that holds each check until the test releases it (on the GUI thread)."""

    def __init__(self) -> None:
        self.jobs: list = []

    def __call__(self, work, done) -> None:
        self.jobs.append((work, done))

    def release(self, count: int | None = None) -> None:
        jobs = self.jobs[:count] if count is not None else list(self.jobs)
        del self.jobs[: len(jobs)]
        for work, done in jobs:
            done(work())


def test_no_filesystem_call_on_the_gui_thread(tmp_path, monkeypatch):
    import os
    import pathlib
    import threading

    note = tmp_path / "n.txt"
    note.write_text("x")
    data = tmp_path / "d.json"
    data.write_text("{}")
    touches = []

    def guard(original):
        def checked(*args, **kwargs):
            if threading.current_thread() is threading.main_thread():
                touches.append(args)
                raise OSError(f"filesystem touched on the GUI thread: {args!r}")
            return original(*args, **kwargs)

        return checked

    reads, opened = [], []
    panel = TaskPanel(
        open_url=lambda url: opened.append(url.toLocalFile()) or True,
        choose_file=lambda: str(data),
        choose_folder=lambda: str(tmp_path),
    )
    panel.read_requested.connect(reads.append)
    actions = (
        Action("read", str(data), str(data)),
        Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"),
        Action("open", "n", str(note)),
        Action("open", "folder", str(tmp_path)),
    )
    with monkeypatch.context() as patch:
        for name in ("exists", "is_dir", "is_file", "stat", "lstat"):
            patch.setattr(pathlib.Path, name, guard(getattr(pathlib.Path, name)))
        for name in ("stat", "lstat", "listdir", "scandir"):
            patch.setattr(os, name, guard(getattr(os, name)))
        for name in ("exists", "isdir", "isfile"):
            patch.setattr(os.path, name, guard(getattr(os.path, name)))
        panel.set_actions(actions)
        for index in range(4):
            panel.press_action(index)
            panel.press_choose(index)
        wait_until(lambda: panel.button_enabled(("action", 2)) and panel.button_enabled(("action", 3)))
        wait_until(lambda: panel.button_rect(("choose", 1)) is not None)
        panel.grab()
        for index in range(4):
            panel.press_action(index)
        wait_until(lambda: len(opened) >= 4)
    assert touches == []
    assert panel.button_rect(("choose", 0)) is None  # found: Read only
    expected = [str(note), str(note), str(tmp_path), str(tmp_path)]
    assert sorted(path.lower().replace("\\", "/") for path in opened) == sorted(
        path.lower().replace("\\", "/") for path in expected
    )
    assert reads.count(str(data)) >= 2 and "c:\\nope\\x.json" in reads


def test_rows_show_checking_until_the_background_result_arrives(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    reads = []
    panel = TaskPanel(run_in_background=runner)
    panel.read_requested.connect(reads.append)
    panel.set_actions(
        (
            Action("open", "n", str(note)),
            Action("read", str(note), str(note)),
            Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"),
        )
    )
    assert len(runner.jobs) == 3
    assert not panel.button_enabled(("action", 0))  # Open waits for the check
    assert panel.button_enabled(("action", 1)) and panel.button_enabled(("action", 2))  # Read straight away
    assert panel.button_rect(("choose", 1)) is None and panel.button_rect(("choose", 2)) is None
    assert panel.shown_texts().count("checking…") == 3
    panel.press_action(2)  # reading a path still being checked is fine: read_for_model checks it itself
    assert reads == ["c:\\nope\\x.json"]
    runner.release()
    assert panel.button_enabled(("action", 0))
    assert panel.button_rect(("choose", 1)) is None
    assert panel.button_rect(("choose", 2)) is not None and "not found" in panel.shown_texts()
    assert "checking…" not in panel.shown_texts()


def test_a_result_for_older_actions_is_ignored(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    panel = TaskPanel(run_in_background=runner)
    panel.set_actions((Action("open", "n", str(note)), Action("read", str(note), str(note))))
    panel.set_actions((Action("open", "gone", "c:\\nope\\x.txt"), Action("read", "c:\\nope\\y.txt", "c:\\nope\\y.txt")))
    runner.release(2)  # the first reply's checks: both "found", but those rows are gone
    assert not panel.button_enabled(("action", 0)) and panel.button_rect(("choose", 1)) is None
    assert panel.shown_texts().count("checking…") == 2
    runner.release()
    assert not panel.button_enabled(("action", 0)) and panel.button_rect(("choose", 1)) is not None
    assert "can't open: not found" in panel.shown_texts()


def test_open_on_a_local_target_waits_for_the_background_recheck(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    opened = []
    panel = TaskPanel(run_in_background=runner, open_url=lambda url: opened.append(url.toString()) or True)
    panel.set_actions((Action("open", "n", str(note)), Action("open", "web", "https://example.com")))
    runner.release()
    panel.press_action(1)  # a link opens at once, no disk involved
    assert opened == ["https://example.com"] and runner.jobs == []
    panel.press_action(0)
    panel.press_action(0)  # a second click while the first is being checked adds nothing
    assert len(opened) == 1 and len(runner.jobs) == 1
    runner.release()
    assert len(opened) == 2 and opened[-1].lower().endswith("n.txt")
    panel.press_action(0)
    note.unlink()  # deleted after the click, before the check ran
    runner.release()
    assert len(opened) == 2 and not panel.button_enabled(("action", 0))
    assert "can't open: not found" in panel.shown_texts()


def test_an_open_check_landing_after_new_actions_opens_nothing(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    opened = []
    panel = TaskPanel(run_in_background=runner, open_url=lambda url: opened.append(url) or True)
    panel.set_actions((Action("open", "n", str(note)),))
    runner.release()
    panel.press_action(0)
    panel.set_actions((Action("open", "n", str(note)),))  # a new reply while the click is being checked
    runner.release()
    assert opened == []
    panel.press_action(0)
    panel.clear_loose()  # hidden: a late result opens nothing either
    runner.release()
    assert opened == []


def test_a_slow_drive_never_blocks_the_gui_thread(monkeypatch):
    from clicky import task_panel

    def slow_read_check(path):
        time.sleep(1.0)
        return "found"

    def slow_open_check(path):
        time.sleep(1.0)
        return task_panel.OpenTarget(True, str(path), str(path), is_local=True)

    monkeypatch.setattr(task_panel, "check_read_target", slow_read_check)
    monkeypatch.setattr(task_panel, "check_local_open_target", slow_open_check)
    opened = []
    panel = TaskPanel(open_url=lambda url: opened.append(url) or True)
    started = time.monotonic()
    panel.set_actions((Action("read", "z:\\share\\x.json", "z:\\share\\x.json"), Action("open", "z", "z:\\share")))
    panel.press_action(1)
    assert time.monotonic() - started < 0.2
    assert panel.shown_texts().count("checking…") == 2
    wait_until(lambda: "checking…" not in panel.shown_texts(), timeout=5.0)
    assert panel.button_enabled(("action", 1)) and panel.button_rect(("choose", 0)) is None
    wait_until(lambda: len(opened) == 1, timeout=5.0)


def test_closing_drops_pending_checks_without_waiting(monkeypatch):
    import threading

    from clicky import task_panel

    release = threading.Event()

    def stuck_check(path):
        release.wait(5.0)
        return "found"

    monkeypatch.setattr(task_panel, "check_read_target", stuck_check)
    panel = TaskPanel()
    panel.set_actions(tuple(Action("read", f"z:\\{n}.json", f"z:\\{n}.json") for n in range(6)))
    started = time.monotonic()
    panel.close()
    assert time.monotonic() - started < 0.2
    release.set()
    pump(0.1)  # late results land nowhere and raise nothing


# ----- review fixes: cancelling stale checks, failures, click feedback, references, layout, short names -----


def test_a_new_reply_cancels_checks_still_queued_for_the_old_one(monkeypatch):
    import threading

    from clicky import task_panel

    release = threading.Event()
    dead_drive_calls = []

    def check(path):
        if str(path).lower().startswith("z:"):
            dead_drive_calls.append(path)
            release.wait(5.0)
            return "found"
        return "missing"

    monkeypatch.setattr(task_panel, "check_read_target", check)
    panel = TaskPanel()
    try:
        panel.set_actions(tuple(Action("read", f"z:\\{n}.json", f"z:\\{n}.json") for n in range(6)))
        wait_until(lambda: len(dead_drive_calls) == task_panel.MAX_CHECK_THREADS)  # the rest are queued
        panel.clear_loose()
        panel.set_actions((Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"),))
        pump(0.1)
        assert panel.shown_texts().count("checking…") == 1
        release.set()
        wait_until(lambda: panel.button_rect(("choose", 0)) is not None)  # ran as soon as a worker freed
        pump(0.1)
        assert len(dead_drive_calls) == task_panel.MAX_CHECK_THREADS  # the queued old checks never ran
    finally:
        release.set()


def test_a_check_that_raises_still_resolves_its_row(monkeypatch, tmp_path):
    from clicky import task_panel

    def broken(path):
        raise RuntimeError("checker bug")

    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    panel = TaskPanel(run_in_background=runner, open_url=lambda url: True)
    panel.set_actions((Action("read", str(note), str(note)), Action("open", "n", str(note))))
    runner.release()
    monkeypatch.setattr(task_panel, "check_read_target", broken)
    monkeypatch.setattr(task_panel, "check_local_open_target", broken)
    panel.set_actions((Action("read", str(note), str(note)), Action("open", "n", str(note))))
    runner.release()
    assert "not found" in panel.shown_texts() and panel.button_rect(("choose", 0)) is not None
    assert "can't open: couldn't check" in panel.shown_texts()
    monkeypatch.setattr(task_panel, "check_local_open_target", task_panel.check_local_open_target)
    panel.press_action(1)
    runner.release()
    panel.press_action(1)  # the failed click doesn't block the next one
    assert len(runner.jobs) == 1


def test_a_slow_open_click_shows_checking_after_a_moment(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    opened = []
    panel = TaskPanel(run_in_background=runner, open_url=lambda url: opened.append(url) or True)
    panel.set_actions((Action("open", "n", str(note)),))
    runner.release()
    panel.press_action(0)
    runner.release()  # a fast disk: no "checking…" flicker
    pump(0.3)
    assert "checking…" not in panel.shown_texts() and len(opened) == 1
    panel.press_action(0)
    assert "checking…" not in panel.shown_texts()
    pump(0.3)  # still waiting after ~200 ms: say so
    assert "checking…" in panel.shown_texts() and not panel.button_enabled(("action", 0))
    runner.release()
    assert "checking…" not in panel.shown_texts() and panel.button_enabled(("action", 0)) and len(opened) == 2
    panel.press_close()
    assert all(not timer.isActive() for timer in panel.timers())


def test_an_open_click_answered_too_late_opens_nothing(monkeypatch, tmp_path):
    from clicky import task_panel

    monkeypatch.setattr(task_panel, "OPEN_CLICK_TIMEOUT_SECONDS", 0.1)
    note = tmp_path / "n.txt"
    note.write_text("x")
    runner = HeldRunner()
    opened = []
    panel = TaskPanel(run_in_background=runner, open_url=lambda url: opened.append(url) or True)
    panel.set_actions((Action("open", "n", str(note)),))
    runner.release()
    panel.press_action(0)
    pump(0.2)
    runner.release()
    assert opened == [] and task_panel.TOO_SLOW_TEXT in panel.shown_texts()
    assert panel.button_enabled(("action", 0))  # try again
    panel.press_action(0)
    runner.release()
    assert len(opened) == 1 and task_panel.TOO_SLOW_TEXT not in panel.shown_texts()


def test_the_worker_keeps_no_reference_to_the_panel():
    import gc
    import weakref

    def checked_and_closed_panel() -> weakref.ref:
        panel = TaskPanel()
        panel.set_actions((Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"),))
        wait_until(lambda: panel.button_rect(("choose", 0)) is not None)
        panel.close()
        return weakref.ref(panel)

    reference = checked_and_closed_panel()
    gc.collect()
    QCoreApplication.processEvents()
    assert reference() is None  # no idle worker thread (they wait up to 30 s) keeps it alive


def test_a_result_for_a_deleted_panel_is_dropped_quietly(monkeypatch, caplog):
    import threading

    import shiboken6

    from clicky import task_panel

    release = threading.Event()
    monkeypatch.setattr(task_panel, "check_read_target", lambda path: release.wait(5.0) and "found")
    panel = TaskPanel()
    panel.set_actions((Action("read", "z:\\x.json", "z:\\x.json"),))
    holder = [panel]  # keep the Python wrapper while the C++ object goes
    shiboken6.delete(panel)
    with caplog.at_level("DEBUG", logger="clicky.task_panel"):
        release.set()
        pump(0.2)
    assert "the panel is gone" in caplog.text and "ERROR" not in caplog.text
    assert holder


def test_read_rows_keep_their_height_when_the_check_lands(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    for target in (str(note), "c:\\nope\\x.json"):
        runner = HeldRunner()
        panel = TaskPanel(run_in_background=runner)
        panel.set_actions((Action("read", target, target),))
        before = panel.height()
        runner.release()
        assert panel.height() == before, target
        panel.press_close()


def test_short_name_read_targets_are_refused_on_the_text():
    runner = HeldRunner()
    reads = []
    panel = TaskPanel(run_in_background=runner, choose_file=lambda: "c:\\picked.json")
    panel.read_requested.connect(reads.append)
    panel.set_actions((Action("read", "C:\\PROGRA~1\\app\\x.json", "C:\\PROGRA~1\\app\\x.json"),))
    assert runner.jobs == []  # never statted
    assert panel.button_rect(("action", 0)) is None and panel.button_rect(("choose", 0)) is not None
    assert any("8.3" in text for text in panel.shown_texts())
    panel.press_action(0)
    panel.press_choose(0)
    assert reads == ["c:\\picked.json"]
