"""The reminder clock: emits on schedule, waits while Clicky is busy, survives a broken source."""

import time

from PySide6.QtWidgets import QApplication

from clicky.reminder_timer import ReminderTimer


def pump(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def make_timer(compose, interval_ms=20, busy_retry_ms=20):
    timer = ReminderTimer(compose, interval_ms, busy_retry_ms=busy_retry_ms)
    seen: list[str] = []
    timer.reminder.connect(seen.append)
    return timer, seen


def test_emits_a_reminder_each_interval(qt_app):
    timer, seen = make_timer(lambda: "reminder: x")
    timer.start()
    pump(0.15)
    timer.stop()
    assert len(seen) >= 2 and set(seen) == {"reminder: x"}


def test_waits_while_busy_then_speaks_up(qt_app):
    timer, seen = make_timer(lambda: "reminder: x")
    timer.set_busy(True)
    timer.start()
    pump(0.1)
    assert seen == []
    timer.set_busy(False)
    pump(0.1)
    timer.stop()
    assert seen


def test_nothing_to_say_emits_nothing(qt_app):
    timer, seen = make_timer(lambda: None)
    timer.start()
    pump(0.1)
    timer.stop()
    assert seen == []


def test_a_broken_source_does_not_stop_the_clock(qt_app):
    calls = []

    def compose():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return "reminder: ok"

    timer, seen = make_timer(compose)
    timer.start()
    pump(0.15)
    timer.stop()
    assert seen and seen[0] == "reminder: ok"
