"""Plays a reply's visual events in time with its speech (GUI thread).

The controller hands over a VisualPlan; playback progress (or a timer, when there is no audio) advances a
VisualTimeline, and each due event goes to the sink that draws it: the annotation layer, the lesson card or the buddy.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from clicky.scene import parse_scene
from clicky.timeline import VisualTimeline, estimated_duration_seconds

logger = logging.getLogger(__name__)

FALLBACK_TICK_MS = 40
PENDING_SCENE_GRACE_SECONDS = 2.0  # a scene still missing this long after speech ends is given up on


class VisualDirector(QObject):
    def __init__(
        self,
        *,
        annotate: Callable[[object], None],
        note: Callable[[str], None],
        diagram: Callable[[str], None],
        point: Callable[[object], None],
        clear: Callable[[], None],
        finish: Callable[[], None],
        animate: Callable[[str], None] | None = None,
        card_text: Callable[[str, str], None] | None = None,
        card_event: Callable[[object], None] | None = None,
        fill_scene: Callable[[str, object], bool] | None = None,
        drop_pending: Callable[[float], None] | None = None,
        followups: Callable[[list[str]], None] | None = None,
        estimate_duration: Callable[[str], float] = estimated_duration_seconds,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._sinks = {"underline": annotate, "circle": annotate, "spotlight": annotate, "point": point}
        self._animate = animate or (lambda scene_text: None)
        self._card_text = card_text or (lambda kind, text: None)
        self._card_event = card_event or (lambda event: None)
        self._fill_scene = fill_scene or (lambda name, scene: False)
        self._drop_pending = drop_pending or (lambda after: None)
        self._reserved: set[str] = set()  # scene names whose slot this reply has reserved
        self._expected: set[str] = set()  # scene names this reply's plan has a pending animate event for
        self._early_scenes: dict[str, str] = {}  # scenes that arrived before their tag's turn (json text)
        self._grace_timer = QTimer(self)
        self._grace_timer.setSingleShot(True)
        self._grace_timer.timeout.connect(self._on_grace_over)
        self._followups = followups or (lambda options: None)
        self._pending_followups: list[str] = []
        self._note = note
        self._diagram = diagram
        self._clear = clear
        self._finish = finish
        self._estimate_duration = estimate_duration
        self._timeline: VisualTimeline | None = None
        self._fallback_started_at = 0.0
        self._fallback_duration = 0.0
        self._fallback_timer = QTimer(self)
        self._fallback_timer.setInterval(FALLBACK_TICK_MS)
        self._fallback_timer.timeout.connect(self._on_fallback_tick)

    @property
    def is_active(self) -> bool:
        return self._timeline is not None

    def start(self, plan) -> None:
        """Begin a new reply's visuals. `plan` is a controller.VisualPlan."""
        self._stop_timer()
        self._drop_unfilled()
        self._reserved = set()
        self._early_scenes = {}
        self._expected = {event.label for event in plan.events if event.kind == "animate" and not event.text}
        self._clear()
        # Follow-up questions aren't timed: they're offered once the answer is over.
        self._pending_followups = [event.text for event in plan.events if event.kind == "followup"]
        timed_events = [event for event in plan.events if event.kind != "followup"]
        self._timeline = VisualTimeline(timed_events) if (timed_events or self._pending_followups) else None
        if self._timeline is None:
            return
        self.on_progress(0.0)
        if not plan.has_audio:
            self._fallback_duration = max(0.05, self._estimate_duration(plan.spoken_text))
            self._fallback_started_at = time.monotonic()
            self._fallback_timer.start()

    def on_progress(self, progress: float) -> None:
        if self._timeline is None:
            return
        for event in self._timeline.due(progress):
            self._dispatch(event)

    def _drop_unfilled(self) -> None:
        """Stop waiting for scenes: slots still unfilled go at once."""
        self._grace_timer.stop()
        try:
            self._drop_pending(time.monotonic())
        except Exception:
            logger.exception("Dropping unfilled animation slots failed")

    def cancel(self) -> None:
        """The reply was interrupted: forget its pending events without drawing them."""
        self._stop_timer()
        self._drop_unfilled()
        self._reserved = set()
        self._expected = set()
        self._early_scenes = {}
        self._timeline = None
        self._pending_followups = []

    def deliver_scene(self, name: str, scene_json: str) -> None:
        """A scene block finished streaming: fill the slot its [ANIMATE:name] reserved (others are ignored)."""
        if name not in self._reserved and name not in self._expected:
            return
        scene = parse_scene(scene_json)
        if scene is None:
            return
        if name not in self._reserved:
            self._early_scenes[name] = scene_json  # its tag hasn't come up yet: play it when it does
            return
        try:
            if self._fill_scene(name, scene):
                self._reserved.discard(name)
        except Exception:
            logger.exception("Filling the %s animation failed", name)

    def _on_grace_over(self) -> None:
        self._reserved = set()
        try:
            self._drop_pending(time.monotonic())
        except Exception:
            logger.exception("Dropping unfilled animation slots failed")

    def on_playback_finished(self) -> None:
        self._complete()

    def on_state(self, state: str) -> None:
        if state == "listening":
            self._stop_timer()
            self._drop_unfilled()
            self._reserved = set()
            self._expected = set()
            self._early_scenes = {}
            self._timeline = None
            self._pending_followups = []
            self._clear()
        elif state == "idle" and self._timeline is not None and not self._fallback_timer.isActive():
            self._complete()

    def _complete(self) -> None:
        self._stop_timer()
        if self._timeline is None:
            return
        for event in self._timeline.flush():
            self._dispatch(event)
        self._timeline = None
        if self._reserved:
            self._grace_timer.start(int(PENDING_SCENE_GRACE_SECONDS * 1000))
        followups, self._pending_followups = self._pending_followups, []
        if followups:
            try:
                self._followups(followups)
            except Exception:
                logger.exception("Showing follow-ups failed")
        self._finish()

    def _on_fallback_tick(self) -> None:
        progress = (time.monotonic() - self._fallback_started_at) / self._fallback_duration
        self.on_progress(min(progress, 1.0))
        if progress >= 1.0:
            self._complete()

    def _stop_timer(self) -> None:
        if self._fallback_timer.isActive():
            self._fallback_timer.stop()

    def _dispatch(self, event) -> None:
        try:
            if event.kind == "note":
                self._note(event.text)
            elif event.kind == "diagram":
                self._diagram(event.text)
            elif event.kind in ("title", "card", "step", "ring", "link", "motion"):
                self._card_event(event)
            elif event.kind in ("heading", "formula", "highlight", "code", "table"):
                self._card_text(event.kind, event.text)
            elif event.kind == "animate" and not event.text and event.label in self._early_scenes:
                self._animate(self._early_scenes.pop(event.label))
            elif event.kind == "animate" and not event.text:
                self._reserved.add(event.label)
                self._card_event(event)
            elif event.kind == "animate":
                self._animate(event.text)
            elif event.kind in self._sinks:
                self._sinks[event.kind](event)
        except Exception:
            # One bad mark must never stop the rest of the explanation.
            logger.exception("Drawing a %s failed", event.kind)
