"""System tray icon and menu: status, model picker, buddy visibility, forget conversation, quit."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from PySide6.QtCore import QObject, QPointF, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

STATE_DESCRIPTIONS = {
    "idle": "ready",
    "listening": "listening…",
    "processing": "thinking…",
    "responding": "talking…",
}
STATE_COLORS = {
    "idle": QColor(59, 130, 246),
    "listening": QColor(34, 197, 94),
    "processing": QColor(168, 85, 247),
    "responding": QColor(59, 130, 246),
}


def draw_tray_icon(fill_color: QColor) -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = size / 32
        triangle = QPolygonF(
            [QPointF(5 * scale, 3 * scale), QPointF(12 * scale, 29 * scale), QPointF(28 * scale, 15 * scale)]
        )
        painter.setPen(QPen(QColor(255, 255, 255), max(1.0, 2.0 * scale)))
        painter.setBrush(fill_color)
        painter.drawPolygon(triangle)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


class ClickyTray(QObject):
    model_selected = Signal(str)
    backend_selected = Signal(str)
    always_visible_toggled = Signal(bool)
    effort_selected = Signal(str)
    reminder_source_selected = Signal(str)
    style_selected = Signal(str)
    note_forget_requested = Signal(int)
    notepad_toggled = Signal(bool)
    forget_requested = Signal()
    clear_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self,
        *,
        hotkey_text: str,
        models: Mapping[str, str],
        selected_model: str,
        always_visible: bool,
        effort_levels: Mapping[str, str] | None = None,
        selected_effort: str = "medium",
        notepad_visible: bool = True,
        version_text: str = "",
        backends: Mapping[str, str] | None = None,
        selected_backend: str = "api",
        reminder_sources: Mapping[str, str] | None = None,
        selected_reminder_source: str = "goal",
        answer_styles: Mapping[str, str] | None = None,
        selected_style: str = "normal",
        notes_provider: Callable[[], list[str]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._hotkey_text = hotkey_text
        self._icons = {state: draw_tray_icon(color) for state, color in STATE_COLORS.items()}
        self._tray_icon = QSystemTrayIcon(self._icons["idle"], self)
        self._menu = QMenu()

        self._status_action = QAction("Clicky — ready", self._menu)
        self._status_action.setEnabled(False)
        self._menu.addAction(self._status_action)
        hint_action = QAction(f"Hold {self.pretty_hotkey} and talk", self._menu)
        hint_action.setEnabled(False)
        self._menu.addAction(hint_action)
        if version_text:  # which code is running (branch and commit), to check a restart picked up the latest
            version_action = QAction(f"Version {version_text}", self._menu)
            version_action.setEnabled(False)
            self._menu.addAction(version_action)
        self._menu.addSeparator()

        if backends:
            pay_menu = self._menu.addMenu("Pay with")
            backend_group = QActionGroup(pay_menu)
            backend_group.setExclusive(True)
            for backend_id, backend_name in backends.items():
                backend_action = QAction(backend_name, pay_menu, checkable=True)
                backend_action.setChecked(backend_id == selected_backend)
                backend_action.triggered.connect(self._make_backend_handler(backend_id))
                backend_group.addAction(backend_action)
                pay_menu.addAction(backend_action)

        self._model_menu = self._menu.addMenu("Model")
        self._model_group: QActionGroup | None = None
        self.set_models(models, selected_model)

        if effort_levels:
            thinking_menu = self._menu.addMenu("Thinking")
            effort_group = QActionGroup(thinking_menu)
            effort_group.setExclusive(True)
            effort_hints = {
                "low": "quickest replies",
                "medium": "smarter, a bit slower",
                "high": "most careful, slowest",
            }
            for effort_id, effort_name in effort_levels.items():
                hint = effort_hints.get(effort_id)
                effort_action = QAction(
                    f"{effort_name} ({hint})" if hint else effort_name, thinking_menu, checkable=True
                )
                effort_action.setChecked(effort_id == selected_effort)
                effort_action.triggered.connect(self._make_effort_handler(effort_id))
                effort_group.addAction(effort_action)
                thinking_menu.addAction(effort_action)

        if reminder_sources:
            reminders_menu = self._menu.addMenu("Reminders")
            reminder_group = QActionGroup(reminders_menu)
            reminder_group.setExclusive(True)
            for source_id, source_name in reminder_sources.items():
                source_action = QAction(source_name, reminders_menu, checkable=True)
                source_action.setChecked(source_id == selected_reminder_source)
                source_action.triggered.connect(self._make_reminder_source_handler(source_id))
                reminder_group.addAction(source_action)
                reminders_menu.addAction(source_action)

        if answer_styles:
            style_menu = self._menu.addMenu("Answer style")
            style_group = QActionGroup(style_menu)
            style_group.setExclusive(True)
            for style_id, style_name in answer_styles.items():
                style_action = QAction(style_name, style_menu, checkable=True)
                style_action.setChecked(style_id == selected_style)
                style_action.triggered.connect(self._make_style_handler(style_id))
                style_group.addAction(style_action)
                style_menu.addAction(style_action)

        if notes_provider is not None:
            self._notes_provider = notes_provider
            self._notes_menu = self._menu.addMenu("Notes")
            self._notes_menu.aboutToShow.connect(self._fill_notes_menu)
            self._fill_notes_menu()

        notepad_action = QAction("Show lesson card", self._menu, checkable=True)
        notepad_action.setChecked(notepad_visible)
        notepad_action.toggled.connect(self.notepad_toggled.emit)
        self._menu.addAction(notepad_action)

        always_visible_action = QAction("Always show buddy", self._menu, checkable=True)
        always_visible_action.setChecked(always_visible)
        always_visible_action.toggled.connect(self.always_visible_toggled.emit)
        self._menu.addAction(always_visible_action)

        clear_action = QAction("Clear screen (Esc)", self._menu)
        clear_action.triggered.connect(self.clear_requested.emit)
        self._menu.addAction(clear_action)

        forget_action = QAction("Forget conversation", self._menu)
        forget_action.triggered.connect(self.forget_requested.emit)
        self._menu.addAction(forget_action)
        self._menu.addSeparator()

        quit_action = QAction("Quit Clicky", self._menu)
        quit_action.triggered.connect(self.quit_requested.emit)
        self._menu.addAction(quit_action)

        self._tray_icon.setContextMenu(self._menu)
        self._tray_icon.setToolTip(f"Clicky — hold {self.pretty_hotkey} to talk")
        self._tray_icon.activated.connect(self._on_activated)

    def show_toast(self, title: str, text: str) -> None:
        """A Windows notification (timers and reminders going off)."""
        self._tray_icon.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 8000)

    @property
    def pretty_hotkey(self) -> str:
        return " + ".join(part.strip().replace("_", " ").title() for part in self._hotkey_text.split("+"))

    def set_models(self, models: Mapping[str, str], selected_model: str) -> None:
        """Fill the Model submenu (it changes with the "Pay with" choice)."""
        self._model_menu.clear()
        if self._model_group is not None:
            self._model_group.deleteLater()
        self._model_group = QActionGroup(self._model_menu)
        self._model_group.setExclusive(True)
        for model_id, model_name in models.items():
            model_action = QAction(model_name, self._model_menu, checkable=True)
            model_action.setChecked(model_id == selected_model)
            model_action.triggered.connect(self._make_model_handler(model_id))
            self._model_group.addAction(model_action)
            self._model_menu.addAction(model_action)

    def _fill_notes_menu(self) -> None:
        """The notes you asked Clicky to remember, one 'Forget: …' item each (rebuilt every time the menu opens)."""
        self._notes_menu.clear()
        notes = self._notes_provider()
        if not notes:
            empty_action = QAction("No notes (say: remember …)", self._notes_menu)
            empty_action.setEnabled(False)
            self._notes_menu.addAction(empty_action)
            return
        for index, note in enumerate(notes):
            note_action = QAction(f"Forget: {note}", self._notes_menu)
            note_action.triggered.connect(self._make_note_forget_handler(index))
            self._notes_menu.addAction(note_action)

    def _make_note_forget_handler(self, index: int) -> Callable[[bool], None]:
        def handle_forget_triggered(_checked: bool = False) -> None:
            self.note_forget_requested.emit(index)

        return handle_forget_triggered

    def _make_style_handler(self, style_id: str) -> Callable[[bool], None]:
        def handle_style_triggered(checked: bool) -> None:
            if checked:
                self.style_selected.emit(style_id)

        return handle_style_triggered

    def _make_reminder_source_handler(self, source_id: str) -> Callable[[bool], None]:
        def handle_source_triggered(checked: bool) -> None:
            if checked:
                self.reminder_source_selected.emit(source_id)

        return handle_source_triggered

    def _make_backend_handler(self, backend_id: str) -> Callable[[bool], None]:
        def handle_backend_triggered(checked: bool) -> None:
            if checked:
                self.backend_selected.emit(backend_id)

        return handle_backend_triggered

    def _make_model_handler(self, model_id: str) -> Callable[[bool], None]:
        def handle_model_triggered(checked: bool) -> None:
            if checked:
                self.model_selected.emit(model_id)

        return handle_model_triggered

    def _make_effort_handler(self, effort_id: str) -> Callable[[bool], None]:
        def handle_effort_triggered(checked: bool) -> None:
            if checked:
                self.effort_selected.emit(effort_id)

        return handle_effort_triggered

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._tray_icon.showMessage(
                "Clicky",
                f"Hold {self.pretty_hotkey} and talk. Right-click for options.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )

    def show(self) -> None:
        self._tray_icon.show()

    def hide(self) -> None:
        self._tray_icon.hide()

    def set_state(self, state: str) -> None:
        self._status_action.setText(f"Clicky — {STATE_DESCRIPTIONS.get(state, state)}")
        self._tray_icon.setIcon(self._icons.get(state, self._icons["idle"]))

    def show_message(self, title: str, message: str) -> None:
        self._tray_icon.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 4000)
