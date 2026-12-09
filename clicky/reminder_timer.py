"""The reminder clock: every few minutes, asks `compose` for a reminder and emits it. GUI thread only.

It never interrupts: while Clicky is listening, thinking or talking it waits and tries again shortly after.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

BUSY_RETRY_SECONDS = 30


class ReminderTimer(QObject):
    reminder = Signal(str)

    def __init__(
        self,
        compose: Callable[[], str | None],
        interval_ms: int,
        *,
        busy_retry_ms: int = BUSY_RETRY_SECONDS * 1000,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._compose = compose
        self._interval_ms = interval_ms
        self._busy_retry_ms = busy_retry_ms
        self._busy = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)

    def start(self) -> None:
        """(Re)start the countdown from now: the next reminder comes a full interval later."""
        self._timer.start(self._interval_ms)

    def stop(self) -> None:
        self._timer.stop()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy

    def _on_timeout(self) -> None:
        if self._busy:
            self._timer.start(self._busy_retry_ms)
            return
        try:
            text = self._compose()
        except Exception:  # a broken source must never stop the clock
            text = None
        if text:
            self.reminder.emit(text)
        self._timer.start(self._interval_ms)
