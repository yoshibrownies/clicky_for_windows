"""Runs a quick command (quick_commands.py) and tells the user what really happened.

`handle` is called from a worker thread (a Start Menu scan touches the disk) and returns True when Clicky dealt with
the command, False to let the model answer instead (an "open X" that isn't an app or a known site). Timers and
reminders are Clicky's own (Windows has no reminders API to call): they are started on the GUI thread, and the bubble
only says "timer set" once the QTimer is running. Every notice repeats what the executor reported, never a guess.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from clicky.do_tags import DoAction
from clicky.executor import Executor
from clicky.quick_commands import QuickCommand

MAX_TIMERS = 5


def describe_duration(seconds: int) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    for amount, unit in ((hours, "hour"), (minutes, "minute"), (secs, "second")):
        if amount:
            parts.append(f"{amount} {unit}{'' if amount == 1 else 's'}")
    return " ".join(parts) or "0 seconds"


class QuickActions(QObject):
    notice = Signal(str)  # a line for the speech bubble
    toast = Signal(str, str)  # (title, text): a Windows notification, for timers and reminders going off
    _start_requested = Signal(str, str, int)  # kind ("timer" | "remind_in"), text, seconds
    _stop_requested = Signal()

    def __init__(self, executor: Executor, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._executor = executor
        self._timers: list[QTimer] = []
        self._start_requested.connect(self._on_start)
        self._stop_requested.connect(self._on_stop)

    @property
    def running_count(self) -> int:
        return len(self._timers)

    def handle(self, command: QuickCommand) -> bool:
        if command.kind == "open":
            return self._open(command.text)
        if command.kind in ("timer", "remind_in"):
            self._start_requested.emit(command.kind, command.text, command.seconds)
            return True
        if command.kind == "stop_timer":
            self._stop_requested.emit()
            return True
        return False

    def run_model_actions(self, actions: tuple[DoAction, ...]) -> None:
        """Do what a finished reply's [DO:...] tags asked, off the GUI thread (a Start Menu scan touches the disk).
        The executor is asked again with from_model=True, so shells stay refused; every result is reported as it is."""
        if actions:
            threading.Thread(target=self._run_model_actions, args=(actions,), daemon=True, name="clicky-do").start()

    def _run_model_actions(self, actions: tuple[DoAction, ...]) -> None:
        messages: list[str] = []
        for action in actions:
            if action.kind == "app":
                messages.append(self._executor.open_app(action.text, from_model=True).message)
            elif action.kind == "site":
                site = self._executor.open_site(action.text)
                messages.append(site.message if site is not None else f"i don't know a site called {action.text}.")
            elif action.kind == "search":
                messages.append(self._executor.web_search(action.text).message)
            elif action.kind == "timer":
                self._start_requested.emit("timer", action.text, action.seconds)
            elif action.kind == "remind":
                self._start_requested.emit("remind_in", action.text, action.seconds)
        if messages:
            self.notice.emit(" ".join(messages))

    def _open(self, name: str) -> bool:
        result = self._executor.open_app(name)
        if result.ok or "more than one" in result.message:
            self.notice.emit(result.message)
            return True
        site = self._executor.open_site(name)
        if site is not None:
            self.notice.emit(site.message)
            return True
        return False  # not an app or a site Clicky knows: let the model answer

    @Slot(str, str, int)
    def _on_start(self, kind: str, text: str, seconds: int) -> None:
        if len(self._timers) >= MAX_TIMERS:
            self.notice.emit(f"i already have {MAX_TIMERS} timers running: stop them first.")
            return
        timer = QTimer(self)
        timer.setSingleShot(True)
        what = f"reminder: {text}" if kind == "remind_in" else f"timer done: {text}" if text else "timer done"
        title = "Clicky reminder" if kind == "remind_in" else "Clicky timer"
        timer.timeout.connect(lambda: self._fired(timer, title, what))
        timer.start(seconds * 1000)
        self._timers.append(timer)
        length = describe_duration(seconds)
        if kind == "remind_in":
            self.notice.emit(f"okay, i'll remind you in {length} to {text}.")
        else:
            self.notice.emit(f"timer set: {length}" + (f" ({text})." if text else "."))

    def _fired(self, timer: QTimer, title: str, what: str) -> None:
        if timer in self._timers:
            self._timers.remove(timer)
        timer.deleteLater()
        self.notice.emit(what)
        self.toast.emit(title, what)

    @Slot()
    def _on_stop(self) -> None:
        count = len(self._timers)
        for timer in self._timers:
            timer.stop()
            timer.deleteLater()
        self._timers.clear()
        if count == 0:
            self.notice.emit("no timers are running.")
        else:
            self.notice.emit(f"stopped {count} timer{'' if count == 1 else 's'}.")
