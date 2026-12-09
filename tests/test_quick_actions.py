import time

from PySide6.QtWidgets import QApplication

from clicky.executor import Executor, Result
from clicky.quick_actions import MAX_TIMERS, QuickActions, describe_duration
from clicky.quick_commands import QuickCommand


def pump(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


class FakeExecutor:
    def __init__(self, apps=(), sites=()):
        self.apps, self.sites, self.calls = set(apps), set(sites), []

    def open_app(self, name, *, from_model=False):
        self.calls.append(("app", name))
        if name.lower() in self.apps:
            return Result(True, f"opened {name}.")
        return Result(False, f"i can't find an app called {name}.")

    def open_site(self, name):
        self.calls.append(("site", name))
        return Result(True, f"opened {name}.") if name.lower() in self.sites else None


def make(qt_app, executor=None):
    actions = QuickActions(executor or FakeExecutor())
    notices, toasts = [], []
    actions.notice.connect(notices.append)
    actions.toast.connect(lambda title, text: toasts.append((title, text)))
    return actions, notices, toasts


def test_durations_read_naturally():
    assert describe_duration(300) == "5 minutes"
    assert describe_duration(60) == "1 minute"
    assert describe_duration(5400) == "1 hour 30 minutes"
    assert describe_duration(45) == "45 seconds"


def test_opening_an_app_says_what_the_executor_said(qt_app):
    actions, notices, _ = make(qt_app, FakeExecutor(apps={"notepad"}))
    assert actions.handle(QuickCommand("open", "Notepad")) is True
    assert notices == ["opened Notepad."]


def test_an_unknown_name_is_left_to_the_model(qt_app):
    actions, notices, _ = make(qt_app, FakeExecutor())
    assert actions.handle(QuickCommand("open", "source licenses")) is False
    assert notices == []  # nothing claimed, nothing said: the model answers the question


def test_a_known_site_opens_when_no_app_has_that_name(qt_app):
    actions, notices, _ = make(qt_app, FakeExecutor(sites={"youtube"}))
    assert actions.handle(QuickCommand("open", "YouTube")) is True
    assert notices == ["opened YouTube."]


def test_an_ambiguous_app_is_explained_not_guessed(qt_app):
    class Ambiguous(FakeExecutor):
        def open_app(self, name, *, from_model=False):
            return Result(False, "more than one app matches: A, B.")

    actions, notices, _ = make(qt_app, Ambiguous())
    assert actions.handle(QuickCommand("open", "visual studio")) is True
    assert notices == ["more than one app matches: A, B."]


def test_a_timer_says_it_is_set_only_after_it_is_running_and_then_fires(qt_app):
    actions, notices, toasts = make(qt_app)
    assert actions.handle(QuickCommand("timer", "tea", 1)) is True
    pump(0.05)
    assert notices[0] == "timer set: 1 second (tea)."
    assert actions.running_count == 1
    pump(1.4)
    assert notices[-1] == "timer done: tea"
    assert toasts == [("Clicky timer", "timer done: tea")]
    assert actions.running_count == 0


def test_a_reminder_in_n_minutes_fires_with_its_text(qt_app):
    actions, notices, toasts = make(qt_app)
    actions.handle(QuickCommand("remind_in", "stretch", 1))
    pump(0.05)
    assert notices[0] == "okay, i'll remind you in 1 second to stretch."
    pump(1.4)
    assert notices[-1] == "reminder: stretch" and toasts[-1] == ("Clicky reminder", "reminder: stretch")


def test_stop_timer_cancels_everything_and_says_how_many(qt_app):
    actions, notices, toasts = make(qt_app)
    assert actions.handle(QuickCommand("stop_timer")) is True
    pump(0.05)
    assert notices[-1] == "no timers are running."
    actions.handle(QuickCommand("timer", "", 600))
    actions.handle(QuickCommand("remind_in", "x", 600))
    pump(0.05)
    actions.handle(QuickCommand("stop_timer"))
    pump(0.05)
    assert notices[-1] == "stopped 2 timers." and actions.running_count == 0
    pump(0.2)
    assert toasts == []


def test_the_number_of_timers_is_capped(qt_app):
    actions, notices, _ = make(qt_app)
    for _ in range(MAX_TIMERS + 2):
        actions.handle(QuickCommand("timer", "", 600))
    pump(0.1)
    assert actions.running_count == MAX_TIMERS
    assert notices[-1].startswith("i already have")
    actions.handle(QuickCommand("stop_timer"))
    pump(0.05)


def test_the_real_executor_class_fits_the_glue(qt_app, tmp_path):
    executor = Executor(start_menu_dirs=[tmp_path], launch=lambda p: None, open_url=lambda u: True)
    actions, notices, _ = make(qt_app, executor)
    assert actions.handle(QuickCommand("open", "github")) is True
    assert notices == ["opened Github."] or notices == ["opened github."]


def test_model_requests_run_from_the_model_with_honest_results(qt_app):
    from clicky.do_tags import DoAction

    class ModelExecutor(FakeExecutor):
        def open_app(self, name, *, from_model=False):
            self.calls.append(("app", name, from_model))
            return Result(False, "i won't open it") if name == "powershell" else Result(True, f"opened {name}.")

        def web_search(self, query):
            self.calls.append(("search", query))
            return Result(True, f"opened a search for {query}.")

    executor = ModelExecutor(sites={"youtube"})
    actions, notices, _ = make(qt_app, executor)
    actions._run_model_actions(
        (
            DoAction("app", "Notepad"),
            DoAction("app", "powershell"),
            DoAction("site", "youtube"),
            DoAction("search", "x"),
        )
    )
    assert ("app", "Notepad", True) in executor.calls and ("app", "powershell", True) in executor.calls  # from_model
    assert notices == ["opened Notepad. i won't open it opened youtube. opened a search for x."]


def test_model_timers_and_reminders_use_the_same_honest_path(qt_app):
    from clicky.do_tags import DoAction

    actions, notices, _ = make(qt_app)
    actions._run_model_actions((DoAction("timer", "tea", 600), DoAction("remind", "stretch", 600)))
    pump(0.05)
    assert notices == ["timer set: 10 minutes (tea).", "okay, i'll remind you in 10 minutes to stretch."]
    actions.handle(QuickCommand("stop_timer"))
    pump(0.05)


def test_an_unknown_site_from_the_model_is_not_claimed(qt_app):
    from clicky.do_tags import DoAction

    actions, notices, _ = make(qt_app, FakeExecutor())
    actions._run_model_actions((DoAction("site", "evil-site"),))
    assert notices == ["i don't know a site called evil-site."]


def edit_setup(qt_app, tmp_path):
    from clicky.file_edit import FileEditor

    folder = tmp_path / "work"
    folder.mkdir()
    editor = FileEditor(folders=[folder], backup_dir=tmp_path / "bk", recycle=lambda p: p.unlink())
    actions = QuickActions(FakeExecutor(), editor=editor)
    notices, diffs = [], []
    actions.notice.connect(notices.append)
    actions.diff_ready.connect(diffs.append)
    return actions, editor, folder, notices, diffs


def test_a_proposal_shows_the_diff_and_waits_for_a_spoken_yes(qt_app, tmp_path):
    from clicky.edit_tags import EditRequest

    actions, editor, folder, notices, diffs = edit_setup(qt_app, tmp_path)
    target = folder / "a.txt"
    target.write_text("old\n", encoding="utf-8")
    actions.propose(EditRequest("edit", str(target), "new\n"))
    pump(0.05)
    assert target.read_text(encoding="utf-8") == "old\n"
    assert "-old" in diffs[0] and "+new" in diffs[0]
    assert "apply it" in notices[-1]
    assert actions.handle(QuickCommand("apply_edit")) is True
    pump(0.05)
    assert target.read_text(encoding="utf-8") == "new\n" and notices[-1] == "changed a.txt."
    assert actions.handle(QuickCommand("undo_edit")) is True
    pump(0.05)
    assert target.read_text(encoding="utf-8") == "old\n"


def test_a_refused_proposal_says_why_and_changes_nothing(qt_app, tmp_path):
    from clicky.edit_tags import EditRequest

    actions, editor, folder, notices, diffs = edit_setup(qt_app, tmp_path)
    actions.propose(EditRequest("edit", str(tmp_path / "elsewhere.txt"), "x"))
    pump(0.05)
    assert diffs == [] and "outside" in notices[-1]
    assert editor.pending is None


def test_apply_with_nothing_pending_goes_to_the_model(qt_app, tmp_path):
    actions, *_ = edit_setup(qt_app, tmp_path)
    assert actions.handle(QuickCommand("apply_edit")) is False
    assert actions.handle(QuickCommand("cancel_edit")) is False


def test_cancel_drops_the_pending_change(qt_app, tmp_path):
    from clicky.edit_tags import EditRequest

    actions, editor, folder, notices, _ = edit_setup(qt_app, tmp_path)
    (folder / "a.txt").write_text("a", encoding="utf-8")
    actions.propose(EditRequest("edit", str(folder / "a.txt"), "b"))
    pump(0.05)
    assert actions.handle(QuickCommand("cancel_edit")) is True
    pump(0.05)
    assert editor.pending is None and (folder / "a.txt").read_text(encoding="utf-8") == "a"
    assert notices[-1] == "okay, i left it alone."


def test_without_editable_folders_a_proposal_says_it_is_off(qt_app):
    from clicky.edit_tags import EditRequest

    actions, notices, _ = make(qt_app)
    actions.propose(EditRequest("edit", r"C:x.txt", "x"))
    pump(0.05)
    assert "turned off" in notices[-1]
