"""Offscreen smoke tests: the GUI pieces construct, animate and paint without errors."""

import time

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from clicky.config import AVAILABLE_MODELS
from clicky.hotkey import PushToTalkEvent


def pump(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def render(widget) -> QImage:
    return widget.grab().toImage()


def test_overlay_runs_through_every_state_and_paints(qt_app):
    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        for state in ("listening", "processing", "responding", "idle"):
            overlay.set_state(state)
            overlay.set_audio_level(0.8)
            overlay.show_transcript("where is the save button")
            overlay.show_notice("couldn't reach the worker")
            pump(0.05)
            assert not render(overlay).isNull()
        overlay.fly_to(300, 200, "save button")
        pump(0.1)
        assert overlay._mode in ("flying", "holding")
        rendered = render(overlay)
        assert any(rendered.pixel(x, y) != 0 for x in range(0, 120, 3) for y in range(0, 120, 3))
    finally:
        overlay.close()


def test_overlay_returns_to_cursor_when_user_talks_again(qt_app):
    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        overlay.set_state("responding")
        overlay.fly_to(500, 500, "x")
        pump(0.05)
        overlay.set_state("listening")
        assert overlay._mode == "returning"
    finally:
        overlay.close()


def test_tray_builds_menu_and_emits_model_choice(qt_app):
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="ctrl+alt", models=AVAILABLE_MODELS, selected_model="gpt-6.1-terra", always_visible=True
    )
    chosen = []
    tray.model_selected.connect(chosen.append)
    model_menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Model")
    sol_action = next(action for action in model_menu.actions() if "Sol" in action.text())
    sol_action.trigger()
    assert chosen == ["gpt-6.1-sol"]
    assert not any("Claude" in action.text() for action in model_menu.actions())
    assert tray.pretty_hotkey == "Ctrl + Alt"
    tray.set_state("listening")
    assert "listening" in tray._status_action.text()


def test_tray_backend_menu_emits_and_models_can_be_replaced(qt_app):
    from clicky.config import BACKEND_LABELS, SUBSCRIPTION_MODELS
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="ctrl+alt",
        models=AVAILABLE_MODELS,
        selected_model="gpt-6.1-terra",
        always_visible=True,
        backends=BACKEND_LABELS,
        selected_backend="api",
    )
    chosen = []
    tray.backend_selected.connect(chosen.append)
    pay_menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Pay with")
    next(action for action in pay_menu.actions() if "Subscription" in action.text()).trigger()
    assert chosen == ["subscription"]

    models_chosen = []
    tray.model_selected.connect(models_chosen.append)
    tray.set_models(SUBSCRIPTION_MODELS, "claude-opus-5-5")
    model_menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Model")
    texts = [action.text() for action in model_menu.actions()]
    assert texts == list(SUBSCRIPTION_MODELS.values())
    assert next(a for a in model_menu.actions() if a.isChecked()).text() == "Claude Opus 5.5"
    next(a for a in model_menu.actions() if "Haiku" in a.text()).trigger()
    assert models_chosen == ["claude-haiku-5-5"]


def test_speech_player_stop_without_play_is_safe(qt_app):
    from clicky.playback import SpeechPlayer

    player = SpeechPlayer()
    finished = []
    player.finished.connect(lambda: finished.append(True))
    player.stop()
    assert finished == []
    player.play(b"not really an mp3")
    player.stop()
    assert finished == [True]
    assert not player.is_playing


def test_hotkey_bridge_forwards_events(qt_app):
    from clicky.app import HotkeyBridge

    bridge = HotkeyBridge()
    received = []
    bridge.pressed.connect(lambda: received.append("pressed"))
    bridge.released.connect(lambda: received.append("released"))
    bridge.cancelled.connect(lambda: received.append("cancelled"))
    for event in (PushToTalkEvent.PRESSED, PushToTalkEvent.RELEASED, PushToTalkEvent.CANCELLED):
        bridge.forward(event)
    assert received == ["pressed", "released", "cancelled"]


def test_idle_overlay_stops_repainting_and_uses_a_coarse_timer(qt_app):
    from PySide6.QtCore import Qt

    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        assert overlay._frame_timer.timerType() != Qt.TimerType.PreciseTimer
        pump(0.8)  # fade in and settle next to the (unmoving) cursor
        update_calls = []
        original_update = overlay.update
        overlay.update = lambda *arguments: (update_calls.append(1), original_update(*arguments))
        pump(0.5)
        assert len(update_calls) <= 2, f"idle overlay repainted {len(update_calls)} times in 0.5 s"
        overlay.set_state("listening")  # animating states still repaint every frame
        pump(0.3)
        assert len(update_calls) >= 10
    finally:
        overlay.close()


def test_hidden_idle_overlay_slows_its_timer(qt_app):
    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        overlay.set_always_visible(False)
        pump(1.6)  # past the idle fade delay
        assert not overlay.isVisible()
        assert overlay._frame_timer.interval() >= 100
        overlay.set_state("listening")
        assert overlay._frame_timer.interval() <= 20
    finally:
        overlay.close()


def test_tray_thinking_menu_and_notepad_toggle(qt_app):
    from clicky.config import EFFORT_LEVELS
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="ctrl+alt",
        models=AVAILABLE_MODELS,
        selected_model="gpt-6.1-terra",
        always_visible=True,
        effort_levels=EFFORT_LEVELS,
        selected_effort="medium",
        notepad_visible=True,
    )
    efforts, notepad_states = [], []
    tray.effort_selected.connect(efforts.append)
    tray.notepad_toggled.connect(notepad_states.append)
    thinking_menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Thinking")
    deep_action = next(action for action in thinking_menu.actions() if action.text().startswith("Deep"))
    deep_action.trigger()
    notepad_action = next(action for action in tray._menu.actions() if action.text() == "Show lesson card")
    assert notepad_action.isChecked()
    notepad_action.trigger()
    assert efforts == ["high"]
    assert notepad_states == [False]


def test_tray_clear_screen_item_emits(qt_app):
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="ctrl+alt", models=AVAILABLE_MODELS, selected_model="gpt-6.1-terra", always_visible=True
    )
    requests = []
    tray.clear_requested.connect(lambda: requests.append(True))
    clear_action = next(action for action in tray._menu.actions() if action.text().startswith("Clear screen"))
    clear_action.trigger()
    assert requests == [True]


def test_overlay_dismiss_bubble_hides_it_and_brings_the_buddy_back(qt_app):
    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        overlay.show_notice("something")
        overlay.fly_to(400, 300, "x")
        assert overlay.has_bubble
        overlay.dismiss_bubble()
        assert not overlay.has_bubble
        assert overlay._mode == "returning"
    finally:
        overlay.close()


def test_clear_all_reaches_every_visual_and_reports_visibility(qt_app):
    from clicky.app import build_clear_controls

    calls = []

    class Fake:
        def __init__(self, name, visible=False):
            self.name, self.visible = name, visible

        def clear(self):
            calls.append(self.name)

        cancel = dismiss_bubble = hide_options = release_guide = forget_marks = clear

        def is_visible(self):
            return self.visible

        def isVisible(self):  # noqa: N802 (mirrors Qt)
            return self.visible

        def visible_windows(self):
            return [1] if self.visible else []

        @property
        def has_bubble(self):
            return self.visible

    director, layer, cards, chips, overlay = (
        Fake("director"),
        Fake("layer"),
        Fake("cards", visible=True),
        Fake("chips"),
        Fake("overlay"),
    )
    clear_all, something_visible = build_clear_controls(director, layer, cards, chips, overlay)
    assert something_visible()
    clear_all()
    # the card forgets its marks then clears; the overlay drops the bubble, then frees the buddy
    assert calls == ["director", "layer", "cards", "cards", "chips", "overlay", "overlay"]
    cards.visible = False
    assert not something_visible()


def test_panel_area_reaches_the_card_stack_keep_out(qt_app):
    from PySide6.QtCore import QRect

    from clicky.card_stack import CardStack
    from clicky.task_panel import TaskPanel

    panel, cards = TaskPanel(), CardStack()
    received = []
    cards.set_keep_out = received.append  # what app.main connects the panel's area to
    try:
        panel.area_changed.connect(cards.set_keep_out)
        panel.area_changed.emit(QRect(1, 2, 3, 4))
        panel.area_changed.emit(None)
        assert received == [QRect(1, 2, 3, 4), None]
    finally:
        panel.close()
        cards.close()


def test_app_main_wires_the_task_panel():
    import inspect

    import clicky.app as app

    source = inspect.getsource(app.main)
    for line in (
        "panel.step_command.connect(controller.handle_step_command)",
        "controller.task_changed.connect(panel.set_task)",
        "controller.actions_ready.connect(panel.set_actions)",
        "panel.read_requested.connect(controller.read_and_ask)",
        "panel.task_closed.connect(controller.end_task)",
        "panel.area_changed.connect(cards.set_keep_out)",
        "panel.appeared.connect(overlay.raise_)",
        "panel=panel",
    ):
        assert line in source


def test_overlay_guide_mode_follows_the_pen_then_returns(qt_app):
    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        overlay.guide_to(700, 420)
        pump(0.5)
        x, y = overlay._buddy_position
        assert abs(x - 700) < 25 and abs(y - 420) < 25
        assert overlay.is_guided
        overlay.release_guide()
        assert not overlay.is_guided
        assert overlay._mode == "returning"
    finally:
        overlay.close()


def test_explicit_point_wins_over_guiding(qt_app):
    from clicky.overlay import BuddyOverlay

    overlay = BuddyOverlay()
    try:
        overlay.guide_to(100, 100)
        overlay.fly_to(900, 500, "button")
        overlay.guide_to(120, 110)  # the pen keeps moving, but the point flight continues
        assert overlay._mode in ("flying", "holding")
    finally:
        overlay.close()


def test_speech_player_uses_the_current_default_output_each_time(qt_app, monkeypatch):
    from clicky import playback
    from clicky.playback import SpeechPlayer

    player = SpeechPlayer()
    chosen_devices = []

    class RecordingOutput:
        def setDevice(self, device) -> None:
            chosen_devices.append(device)

    player._audio_output = RecordingOutput()
    current_default = {"device": "speakers"}
    monkeypatch.setattr(playback, "default_audio_output", lambda: current_default["device"])
    player.play(b"not really an mp3")
    current_default["device"] = "headphones"  # you plugged headphones in between answers
    player.play(b"not really an mp3")
    player.stop()
    assert chosen_devices == ["speakers", "headphones"]


def test_tray_shows_the_running_version(qt_app):
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="win+alt",
        models=AVAILABLE_MODELS,
        selected_model="gpt-6.1-terra",
        always_visible=True,
        version_text="b9602de (feat/initial-app)",
    )
    texts = [action.text() for action in tray._menu.actions()]
    assert "Version b9602de (feat/initial-app)" in texts


def test_tray_reminders_menu_picks_a_source(qt_app):
    from clicky.reminders import SOURCES
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="ctrl+alt",
        models=AVAILABLE_MODELS,
        selected_model="gpt-6.1-terra",
        always_visible=True,
        reminder_sources=SOURCES,
        selected_reminder_source="goal",
    )
    chosen = []
    tray.reminder_source_selected.connect(chosen.append)
    menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Reminders")
    assert [action.text() for action in menu.actions()] == list(SOURCES.values())
    assert [action.isChecked() for action in menu.actions()] == [True, False, False]
    next(action for action in menu.actions() if action.text() == "My focus file").trigger()
    next(action for action in menu.actions() if action.text() == "Off").trigger()
    assert chosen == ["focus_file", "off"]


def test_tray_style_menu_picks_a_style_and_notes_menu_lists_and_forgets(qt_app):
    from clicky.personal import STYLES
    from clicky.tray import ClickyTray

    notes = ["I use Python 3.13", "Sam owns the demo"]
    tray = ClickyTray(
        hotkey_text="ctrl+alt",
        models=AVAILABLE_MODELS,
        selected_model="gpt-6.1-terra",
        always_visible=True,
        answer_styles=STYLES,
        selected_style="short",
        notes_provider=lambda: list(notes),
    )
    styles, forgotten = [], []
    tray.style_selected.connect(styles.append)
    tray.note_forget_requested.connect(forgotten.append)
    style_menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Answer style")
    assert [action.text() for action in style_menu.actions()] == list(STYLES.values())
    assert [action.isChecked() for action in style_menu.actions()] == [False, True, False, False]
    next(action for action in style_menu.actions() if action.text() == "Formal").trigger()
    assert styles == ["formal"]

    notes_menu = next(action.menu() for action in tray._menu.actions() if action.text() == "Notes")
    notes_menu.aboutToShow.emit()  # the list is rebuilt each time the menu opens
    assert [action.text() for action in notes_menu.actions()] == [f"Forget: {note}" for note in notes]
    notes_menu.actions()[1].trigger()
    assert forgotten == [1]
    notes.clear()
    notes_menu.aboutToShow.emit()
    assert [(a.text(), a.isEnabled()) for a in notes_menu.actions()] == [("No notes (say: remember …)", False)]


def test_tray_can_show_a_toast_without_failing(qt_app):
    from clicky.tray import ClickyTray

    tray = ClickyTray(
        hotkey_text="ctrl+alt", models=AVAILABLE_MODELS, selected_model="gpt-6.1-terra", always_visible=True
    )
    tray.show_toast("Clicky timer", "timer done: tea")  # a headless tray has nowhere to show it; it must not raise
