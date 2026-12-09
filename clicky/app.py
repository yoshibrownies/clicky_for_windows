"""Entry point: wires settings, hotkey, controller, overlay, tray and playback together."""

from __future__ import annotations

import logging
import os
import sys
import threading
from datetime import date
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from PySide6.QtCore import QLockFile, QObject, QPoint, QRect, QStandardPaths, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from clicky.annotations import AnnotationLayer, mark_extent
from clicky.async_runner import AsyncRunner
from clicky.audio_capture import MicrophoneStreamer
from clicky.card_stack import CardStack
from clicky.config import BACKEND_LABELS, EFFORT_LEVELS, ConfigError, load_settings, models_for_backend
from clicky.controller import CompanionController, PointTarget
from clicky.dns_fallback import install_dns_fallback
from clicky.executor import Executor
from clicky.file_edit import FileEditor
from clicky.followup_chips import FollowUpChips
from clicky.fonts import load_fonts
from clicky.hotkey import VK_ESCAPE, HotkeyParseError, HotkeyPoller, KeyTapWatcher, PushToTalkEvent, parse_hotkey
from clicky.kokoro_voice import KokoroSpeech, default_model_dir, private_model_dirs
from clicky.lesson_card import CARD_WIDTH, DEFAULT_LINGER_SECONDS
from clicky.motions import expand_motion
from clicky.overlay import BuddyOverlay
from clicky.personal import STYLES, PersonalCommand, PersonalStore, about_text, apply_command
from clicky.playback import SpeechPlayer
from clicky.pointer_snap import PointerSnapper, windows_element_rect_backend
from clicky.quick_actions import QuickActions
from clicky.reminder_timer import ReminderTimer
from clicky.reminders import (
    SOURCES,
    ReminderStore,
    build_reminder,
    focus_file_path,
    interval_minutes,
    read_focus_file,
    running_task_note,
)
from clicky.scene import parse_scene
from clicky.screens import capture_all_screens
from clicky.services import WorkerServices
from clicky.status_pill import StatusPill
from clicky.system_voice import SystemVoice, VoiceOutput
from clicky.task_panel import TaskPanel
from clicky.tray import ClickyTray
from clicky.version import read_build_info
from clicky.visual_director import VisualDirector

logger = logging.getLogger("clicky")
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class HotkeyBridge(QObject):
    """Carries hotkey events from the polling thread to the GUI thread (Qt queues cross-thread signals)."""

    pressed = Signal()
    released = Signal()
    cancelled = Signal()

    def forward(self, event: PushToTalkEvent) -> None:
        if event is PushToTalkEvent.PRESSED:
            self.pressed.emit()
        elif event is PushToTalkEvent.RELEASED:
            self.released.emit()
        else:
            self.cancelled.emit()


def configure_logging() -> Path:
    log_directory = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Clicky"
    log_directory.mkdir(parents=True, exist_ok=True)
    log_path = log_directory / "clicky.log"
    file_handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handlers: list[logging.Handler] = [file_handler]
    if sys.stderr is not None:  # None under pythonw.exe
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    # httpx logs every request URL at INFO; keep the log about Clicky.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return log_path


def install_exception_logging() -> None:
    """Send uncaught exceptions (Qt slots, paint events, plain threads) to the log.

    PySide prints slot exceptions to sys.stderr, which is None under pythonw.exe, so without this a bug in,
    say, the overlay's paintEvent would vanish without a trace."""

    def log_uncaught_exception(exception_type, exception, traceback) -> None:
        if issubclass(exception_type, KeyboardInterrupt):
            sys.__excepthook__(exception_type, exception, traceback)
            return
        logger.critical("Uncaught exception", exc_info=(exception_type, exception, traceback))

    def log_uncaught_thread_exception(arguments: threading.ExceptHookArgs) -> None:
        thread_name = arguments.thread.name if arguments.thread is not None else "unknown"
        logger.critical(
            "Uncaught exception in thread %s",
            thread_name,
            exc_info=(arguments.exc_type, arguments.exc_value, arguments.exc_traceback),
        )

    sys.excepthook = log_uncaught_exception
    threading.excepthook = log_uncaught_thread_exception


def choose_model_for_backend(backend: str, current_model: str) -> str:
    """Keep the current model if the backend offers it, else that backend's first (subscription: Claude only)."""
    models = models_for_backend(backend)
    return current_model if current_model in models else next(iter(models))


def mark_avoid_rect(event) -> QRect | None:
    """Where a screen mark or link box is actually drawn (global), for the card to keep off: the stroke reaches past
    the marked box (an underline sits under the text, a circle and a link box surround it)."""
    if event.box is None:
        return None
    left, top, right, bottom = mark_extent(event.kind, event.box)
    return QRect(QPoint(int(left), int(top)), QPoint(int(right + 0.999), int(bottom + 0.999))).normalized()


def mask_worker_url(worker_url: str) -> str:
    """The Worker has no auth, so its URL can spend the owner's API credit: never write it to logs in full."""
    parsed_url = urlparse(worker_url)
    host = parsed_url.hostname or ""
    if host in ("localhost", "127.0.0.1", "::1"):
        return worker_url
    first_label = host.split(".", 1)[0]
    return f"{parsed_url.scheme}://{first_label[:4]}…(hidden)"


def build_clear_controls(director, annotation_layer, cards, chips, overlay, panel=None):
    """(clear_all, something_visible) for the Esc key and the tray's Clear screen item.

    Clearing removes every mark, every lesson card, the follow-up chips and the speech bubble at once. The tray's
    Clear screen leaves speech playing; Esc also stops it (see build_escape_handler). The task panel's checklist is
    never cleared (only its loose copy/open buttons are): Esc and Clear screen never end a task.
    """

    def clear_all() -> None:
        director.cancel()
        annotation_layer.clear()
        cards.forget_marks()
        cards.clear()
        chips.hide_options()
        overlay.dismiss_bubble()
        overlay.release_guide()  # the pen is gone, so the buddy goes back to the mouse
        if panel is not None:
            panel.clear_loose()

    def something_visible() -> bool:
        panel_loose_showing = panel is not None and panel.isVisible() and not panel.has_task()
        return bool(
            annotation_layer.visible_windows()
            or cards.is_visible()
            or chips.isVisible()
            or overlay.has_bubble
            or panel_loose_showing
        )

    return clear_all, something_visible


def build_escape_handler(controller, clear_all, something_visible):
    """Esc stops Clicky talking (or an answer on its way) and clears whatever it has drawn."""

    def handle_escape() -> None:
        controller.stop_speaking()
        if something_visible():
            clear_all()

    return handle_escape


def route_card_event(cards, event) -> None:
    """Send a card tag (TITLE, CARD, STEP, RING, LINK) to the card stack; a link's target box is kept clear. A short
    drawing tag (MERGE, SPLIT, EXCHANGE, CHANGE, COMPARE) plays as an animation; one that doesn't parse is dropped."""
    wide = event.label == "wide"
    if event.kind == "title":
        cards.set_title(event.text, wide)
    elif event.kind == "card":
        cards.open_card(event.text, wide)
    elif event.kind == "step":
        cards.add_step(event.text)
    elif event.kind == "ring":
        cards.ring(event.text)
    elif event.kind == "motion":
        scene = expand_motion(event.label, event.text)
        if scene is None:
            logger.info("Ignored a %s drawing tag that didn't parse", event.label)
        else:
            cards.play_animation(scene)
    elif event.kind == "animate":
        cards.reserve_animation(event.label)
    elif event.kind == "link":
        cards.link(event.text, event.box)
        avoid_rect = mark_avoid_rect(event)
        if avoid_rect is not None:
            cards.avoid(avoid_rect)


def chips_anchor(cards) -> QRect:
    """Where follow-up chips go: under the last lesson card, or where a card would sit when there isn't one."""
    geometry = cards.last_geometry()
    if geometry is not None:
        return geometry
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    available = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
    return QRect(available.right() - CARD_WIDTH - 16, available.top() + 56, CARD_WIDTH, 0)


class KeyTapBridge(QObject):
    """Carries Esc presses from the polling thread to the GUI thread."""

    tapped = Signal()


def show_fatal_error(message: str) -> None:
    logger.error(message)
    QMessageBox.critical(None, "Clicky", message)


def main() -> int:
    try:
        log_path = configure_logging()
    except OSError as logging_error:
        # Still tell the user something under pythonw, where there is no console.
        application = QApplication(sys.argv)
        QMessageBox.critical(None, "Clicky", f"Couldn't create the log file: {logging_error}")
        del application
        return 1
    install_exception_logging()
    load_dotenv(PROJECT_ROOT / ".env")
    load_dotenv()  # also a .env in the current folder, if any

    application = QApplication(sys.argv)
    application.setApplicationName("Clicky")
    application.setQuitOnLastWindowClosed(False)
    load_fonts()  # Inter + Geist Mono, bundled in clicky/fonts

    lock_file = QLockFile(
        str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.TempLocation)) / "clicky.lock")
    )
    if not lock_file.tryLock(100):
        show_fatal_error("Clicky is already running. Look for the blue triangle in the system tray.")
        return 1

    try:
        settings = load_settings(os.environ)
        # Some networks (mobile carriers) refuse *.workers.dev in DNS: look the Worker up over HTTPS then.
        install_dns_fallback([urlparse(settings.worker_base_url).hostname or ""])
        parsed_hotkey = parse_hotkey(settings.hotkey)
    except (ConfigError, HotkeyParseError) as settings_error:
        show_fatal_error(str(settings_error))
        return 1
    starting_model = choose_model_for_backend(settings.backend, settings.model)
    if starting_model != settings.model:
        logger.warning(
            "CLICKY_MODEL %s doesn't work with %s; using %s", settings.model, settings.backend, starting_model
        )

    runner = AsyncRunner()
    # Kokoro (local, free) or ElevenLabs per CLICKY_VOICE; Windows' own voice speaks when that voice can't.
    # The model may sit in a packaged app's private copy of AppData when it was downloaded from inside that app.
    kokoro_speech = KokoroSpeech(default_model_dir(), settings.kokoro_voice, fallback_model_dirs=private_model_dirs)
    services = WorkerServices(settings, kokoro_speech=kokoro_speech)
    runner.submit(services.warm_up_voice())
    player = VoiceOutput(SpeechPlayer(), SystemVoice())
    overlay = BuddyOverlay()
    controller = CompanionController(
        runner=runner,
        services=services,
        microphone_factory=MicrophoneStreamer,
        capture_screens=capture_all_screens,
        player=player,
        model=starting_model,
        effort=settings.effort,
    )
    runner.submit(services.prepare_cli(starting_model, settings.effort))
    reminder_store = ReminderStore(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Clicky" / "reminders.json")
    personal_store = PersonalStore(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Clicky" / "personal.json")
    build_info = read_build_info(PROJECT_ROOT)
    version_text = build_info.describe() if build_info else "unknown"
    tray = ClickyTray(
        hotkey_text=settings.hotkey,
        models=models_for_backend(settings.backend),
        selected_model=starting_model,
        always_visible=overlay.always_visible,
        effort_levels=EFFORT_LEVELS,
        selected_effort=settings.effort,
        notepad_visible=True,
        version_text=version_text,
        backends=BACKEND_LABELS,
        selected_backend=settings.backend,
        reminder_sources=SOURCES,
        selected_reminder_source=reminder_store.source,
        answer_styles=STYLES,
        selected_style=personal_store.style,
        notes_provider=lambda: list(personal_store.notes),
    )
    annotation_layer = AnnotationLayer()
    cards = CardStack()
    chips = FollowUpChips()
    pill = StatusPill()
    panel = TaskPanel()

    def play_animation(scene_text: str) -> None:
        scene = parse_scene(scene_text)
        if scene is None:
            logger.info("Ignored an animation scene that didn't parse")
            return
        cards.play_animation(scene)

    def add_card_text(kind: str, text: str) -> None:
        {
            "heading": cards.add_heading,
            "formula": cards.add_formula,
            "code": cards.add_code,
            "table": cards.add_table,
            "highlight": cards.highlight,
        }[kind](text)

    def card_event(event) -> None:
        route_card_event(cards, event)
        if event.kind == "link":
            cards.raise_cards()  # the link's box never covers card writing
            overlay.raise_()

    def add_mark(event) -> None:
        annotation_layer.add_mark(event)
        avoid_rect = mark_avoid_rect(event)
        if avoid_rect is not None:
            # Clicky can't see its card, so it may mark something underneath: the card moves out of the way, and if
            # it can't, it stays above the mark so its writing is never covered.
            cards.avoid(avoid_rect)
        cards.raise_cards()
        overlay.raise_()

    def point_at_event(event) -> None:
        overlay.fly_to(event.point[0], event.point[1], event.label)

    def clear_visuals() -> None:
        annotation_layer.clear()
        cards.forget_marks()
        cards.clear()
        cards.start_reply()
        chips.hide_options()

    def finish_visuals() -> None:
        annotation_layer.finish()
        cards.finish()

    def show_followups(options: list[str]) -> None:
        # With a card, the chips go when it fades. Without one they get the same linger on their own.
        hide_after = None if cards.is_visible() else DEFAULT_LINGER_SECONDS
        chips.show_options(options, below=chips_anchor(cards), hide_after=hide_after)

    visual_director = VisualDirector(
        annotate=add_mark,
        note=cards.add_note,
        diagram=cards.set_diagram,
        point=point_at_event,
        clear=clear_visuals,
        finish=finish_visuals,
        animate=play_animation,
        card_text=add_card_text,
        card_event=card_event,
        fill_scene=cards.fill_animation,
        drop_pending=cards.drop_pending,
        followups=show_followups,
    )

    controller.state_changed.connect(overlay.set_state)
    controller.state_changed.connect(tray.set_state)
    controller.state_changed.connect(pill.set_state)
    controller.audio_level_changed.connect(overlay.set_audio_level)
    controller.audio_level_changed.connect(pill.set_audio_level)
    controller.transcript_changed.connect(overlay.show_transcript)
    controller.notice.connect(overlay.show_notice)

    def point_at(target: PointTarget) -> None:
        overlay.fly_to(target.global_x, target.global_y, target.label)

    controller.point_requested.connect(point_at)
    player.started.connect(controller.handle_playback_started)  # the real first sound, for the timing log
    player.finished.connect(controller.handle_playback_finished)
    player.failed.connect(controller.handle_voice_failed)
    player.progress.connect(controller.handle_playback_progress)  # where you'd got to, if you cut it off

    # Underlines, circles and the lesson card, timed to the speech.
    controller.visuals_ready.connect(visual_director.start)
    controller.scene_arrived.connect(visual_director.deliver_scene)  # scene blocks that finish after speech starts
    controller.interrupted.connect(visual_director.cancel)
    controller.state_changed.connect(visual_director.on_state)
    player.progress.connect(visual_director.on_progress)
    player.finished.connect(visual_director.on_playback_finished)

    # The buddy follows the card's pen while Clicky answers, then goes back to the mouse.
    def follow_pen(point) -> None:
        if controller.state.value == "responding":
            overlay.guide_to(point.x(), point.y())

    def on_state_for_pen_and_chips(state: str) -> None:
        if state in ("idle", "listening"):
            overlay.release_guide()
        if state == "listening":
            chips.hide_options()

    cards.writing_point.connect(follow_pen)
    cards.faded.connect(chips.hide_options)

    def chips_follow_card() -> None:
        geometry = cards.last_geometry()
        if chips.isVisible() and geometry is not None:
            chips.show_options(chips.options(), below=geometry)

    def start_link(request) -> None:
        annotation_layer.add_link(request, lambda r=request: cards.anchor_for(r.card, r.item, r.box))
        overlay.raise_()

    cards.link_started.connect(start_link)
    cards.moved.connect(annotation_layer.refresh_links)
    cards.scrolled.connect(annotation_layer.refresh_links)  # a link's start follows its item as the card scrolls
    cards.moved.connect(chips_follow_card)
    cards.card_faded.connect(annotation_layer.remove_links_of)
    cards.closed.connect(overlay.release_guide)  # no card, no pen to follow
    annotation_layer.emptied.connect(cards.forget_marks)  # marks gone: the card may use its usual spot again
    # Every Clicky window is always-on-top, and Windows stacks the newest one highest: lift the buddy back above
    # the card, the chips and fresh marks so it is never drawn behind them.
    cards.appeared.connect(overlay.raise_)
    chips.appeared.connect(overlay.raise_)
    pill.appeared.connect(overlay.raise_)
    controller.state_changed.connect(on_state_for_pen_and_chips)
    chips.chosen.connect(controller.ask_typed)

    # The task panel: checklist and copy/open/read buttons. Lesson cards keep out of its area.
    controller.task_changed.connect(panel.set_task)
    controller.actions_ready.connect(panel.set_actions)
    panel.step_command.connect(controller.handle_step_command)
    panel.read_requested.connect(controller.read_and_ask)
    panel.task_closed.connect(controller.end_task)
    panel.area_changed.connect(cards.set_keep_out)
    panel.appeared.connect(overlay.raise_)

    def prepare_cli_for_current_settings(*_: object) -> None:
        runner.submit(services.prepare_cli(controller.model, controller.effort))

    def switch_backend(backend: str) -> None:
        model = choose_model_for_backend(backend, controller.model)
        controller.set_model(model)
        tray.set_models(models_for_backend(backend), model)
        runner.submit(services.set_backend(backend))
        prepare_cli_for_current_settings()
        logger.info("Pay with: %s (model %s)", backend, model)

    tray.model_selected.connect(controller.set_model)
    tray.effort_selected.connect(controller.set_effort)
    tray.model_selected.connect(prepare_cli_for_current_settings)
    tray.effort_selected.connect(prepare_cli_for_current_settings)
    tray.backend_selected.connect(switch_backend)
    tray.notepad_toggled.connect(cards.set_enabled)
    tray.notepad_toggled.connect(lambda enabled: None if enabled else overlay.release_guide())
    tray.always_visible_toggled.connect(overlay.set_always_visible)
    clear_all, something_visible = build_clear_controls(
        visual_director, annotation_layer, cards, chips, overlay, panel=panel
    )
    tray.clear_requested.connect(clear_all)
    escape_bridge = KeyTapBridge()

    escape_bridge.tapped.connect(build_escape_handler(controller, clear_all, something_visible))
    escape_watcher = KeyTapWatcher(VK_ESCAPE, escape_bridge.tapped.emit)
    tray.forget_requested.connect(controller.forget)

    focus_path = focus_file_path(os.environ)

    def compose_reminder() -> str | None:
        focus = read_focus_file(focus_path) if reminder_store.source == "focus_file" else None
        return build_reminder(
            reminder_store.source, reminder_store.goal, running_task_note(controller.task), focus, date.today()
        )

    reminder_timer = ReminderTimer(compose_reminder, interval_minutes(os.environ) * 60_000)
    reminder_timer.reminder.connect(overlay.show_notice)
    controller.state_changed.connect(lambda state: reminder_timer.set_busy(state != "idle"))

    def handle_goal_command(command) -> None:
        if command.kind == "set":
            reminder_store.save("goal", command.text)
            overlay.show_notice(f"got it. goal: {command.text}")
        else:
            reminder_store.save(reminder_store.source, "")
            overlay.show_notice("okay, goal cleared.")
        reminder_timer.start()

    def choose_reminder_source(source: str) -> None:
        reminder_store.save(source, reminder_store.goal)
        reminder_timer.start()
        overlay.show_notice("reminders off." if source == "off" else f"reminders: {SOURCES[source].lower()}.")

    controller.goal_command.connect(handle_goal_command)
    controller.about_text = about_text(personal_store)
    edit_folders = [Path(folder) for folder in settings.edit_folders]
    file_editor = FileEditor(
        folders=edit_folders, backup_dir=Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Clicky" / "backups"
    )
    quick_actions = QuickActions(Executor(), editor=file_editor)
    controller.edit_requested.connect(quick_actions.propose)
    quick_actions.diff_ready.connect(lambda diff: add_card_text("code", diff))
    controller.quick_handler = quick_actions.handle
    quick_actions.notice.connect(overlay.show_notice)
    quick_actions.toast.connect(tray.show_toast)
    controller.do_requested.connect(quick_actions.run_model_actions)
    pointer_snapper = PointerSnapper(windows_element_rect_backend())  # a no-op when comtypes is missing or disabled
    controller.pointer_snapper = pointer_snapper
    pointer_snapper.warm_up()  # the slow first-time setup happens now, not during an answer

    def handle_personal_command(command) -> None:
        notice = apply_command(personal_store, command)
        controller.about_text = about_text(personal_store)
        if notice:
            overlay.show_notice(notice)

    def choose_style(style: str) -> None:
        handle_personal_command(PersonalCommand("style", style))

    def forget_note(index: int) -> None:
        personal_store.remove_note(index)
        controller.about_text = about_text(personal_store)
        overlay.show_notice("forgot that note.")

    controller.personal_command.connect(handle_personal_command)
    tray.style_selected.connect(choose_style)
    tray.note_forget_requested.connect(forget_note)
    tray.reminder_source_selected.connect(choose_reminder_source)
    tray.forget_requested.connect(lambda: overlay.show_notice("okay, fresh start."))

    hotkey_bridge = HotkeyBridge()
    hotkey_bridge.pressed.connect(controller.handle_push_to_talk_pressed)
    hotkey_bridge.released.connect(controller.handle_push_to_talk_released)
    hotkey_bridge.cancelled.connect(controller.handle_push_to_talk_cancelled)
    hotkey_poller = HotkeyPoller(parsed_hotkey, hotkey_bridge.forward)

    def shut_down() -> None:
        logger.info("Shutting down")
        hotkey_poller.stop()
        escape_watcher.stop()
        reminder_timer.stop()
        pointer_snapper.close()
        controller.shutdown()
        try:
            runner.run(services.aclose(), timeout=3)
        except Exception:
            logger.debug("Error closing HTTP client", exc_info=True)
        runner.stop()
        annotation_layer.close_all()
        cards.close()
        chips.close()
        panel.close()
        pill.close()
        tray.hide()
        lock_file.unlock()

    tray.quit_requested.connect(application.quit)
    application.aboutToQuit.connect(shut_down)

    tray.show()
    hotkey_poller.start()
    escape_watcher.start()
    reminder_timer.start()
    overlay.show_notice(f"hi! hold {tray.pretty_hotkey} and talk to me.")
    tray.show_message("Clicky is running", f"Hold {tray.pretty_hotkey} and talk. Logs: {log_path}")
    logger.info(
        "Clicky started (version %s, worker %s, pay with %s, model %s, hotkey %s)",
        version_text,
        mask_worker_url(settings.worker_base_url),
        settings.backend,
        starting_model,
        settings.hotkey,
    )
    return application.exec()
