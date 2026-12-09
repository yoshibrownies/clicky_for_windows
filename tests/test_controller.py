import asyncio
import time

import pytest
from PySide6.QtCore import QCoreApplication

from clicky.actions import Action
from clicky.async_runner import AsyncRunner
from clicky.claude_client import ClaudeStreamError, StreamFinished, TextDelta
from clicky.controller import CompanionController, CompanionState, resolve_point_target, visible_reply_text
from clicky.prompts import COMPANION_SYSTEM_PROMPT, CUT_OFF_MARKER, REFUSAL_SPOKEN_REPLY
from clicky.screens import ScreenCapture, ScreenGeometry
from clicky.tasks import TaskState, task_context_text


@pytest.fixture
def runner():
    async_runner = AsyncRunner()
    yield async_runner
    async_runner.stop()


def wait_until(condition, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError("condition not met in time")


def make_capture(geometry: ScreenGeometry, is_cursor: bool) -> ScreenCapture:
    return ScreenCapture(b"\xff\xd8jpeg", "label", 1600, 900, geometry, is_cursor)


PRIMARY = make_capture(ScreenGeometry(0, 0, 2560, 1440), True)
SECONDARY = make_capture(ScreenGeometry(2560, 0, 1920, 1080), False)


class FakeSession:
    def __init__(self, transcript: str) -> None:
        self.transcript = transcript
        self.audio: list[bytes] = []
        self.cancelled = False

    async def send_audio(self, pcm16_audio: bytes) -> None:
        self.audio.append(pcm16_audio)

    async def finish(self) -> str:
        return self.transcript

    async def cancel(self) -> None:
        self.cancelled = True


class FakeServices:
    def __init__(
        self,
        transcript="where's the save button",
        reply_chunks=("click save. ", "[POINT:800,450:save]"),
        stop_reason="end_turn",
        chat_error=None,
        tts_error=None,
        start_delay=0.0,
    ) -> None:
        self.session = FakeSession(transcript)
        self.reply_chunks = reply_chunks
        self.stop_reason = stop_reason
        self.chat_error = chat_error
        self.tts_error = tts_error
        self.start_delay = start_delay
        self.request_bodies: list[dict] = []
        self.spoken: list[str] = []

    async def start_transcription(self, on_transcript_update):
        await asyncio.sleep(self.start_delay)
        on_transcript_update("where's")
        return self.session

    async def stream_reply(self, request_body):
        self.request_bodies.append(request_body)
        if self.chat_error:
            raise self.chat_error
        for chunk in self.reply_chunks:
            yield TextDelta(chunk)
        yield StreamFinished(self.stop_reason)

    async def fetch_speech(self, text):
        self.spoken.append(text)
        if self.tts_error:
            raise self.tts_error
        return b"mp3"


class FakeMicrophone:
    def __init__(self, on_audio) -> None:
        self.on_audio = on_audio
        self.running = False

    def start(self) -> None:
        self.running = True
        self.on_audio(b"\x10\x00" * 800)

    def stop(self) -> None:
        self.running = False


class FakePlayer:
    def __init__(self) -> None:
        self.played: list[bytes] = []
        self.stop_calls = 0

    def play(self, mp3_audio: bytes) -> None:
        self.played.append(mp3_audio)

    def stop(self) -> None:
        self.stop_calls += 1


def make_controller(runner, services, captures=(PRIMARY, SECONDARY)):
    microphones: list[FakeMicrophone] = []

    def microphone_factory(on_audio):
        microphones.append(FakeMicrophone(on_audio))
        return microphones[-1]

    player = FakePlayer()
    controller = CompanionController(
        runner=runner,
        services=services,
        microphone_factory=microphone_factory,
        capture_screens=lambda: list(captures),
        player=player,
        model="claude-opus-5-5",
        effort="low",
    )
    recorded = {"states": [], "points": [], "notices": [], "replies": [], "transcripts": []}
    controller.state_changed.connect(recorded["states"].append)
    controller.point_requested.connect(recorded["points"].append)
    controller.notice.connect(recorded["notices"].append)
    controller.reply_text_changed.connect(recorded["replies"].append)
    controller.transcript_changed.connect(recorded["transcripts"].append)
    return controller, player, microphones, recorded


def test_happy_path(qt_app, runner):
    services = FakeServices()
    controller, player, microphones, recorded = make_controller(runner, services)

    controller.handle_push_to_talk_pressed()
    assert controller.state is CompanionState.LISTENING
    assert microphones[0].running
    controller.handle_push_to_talk_released()
    assert not microphones[0].running

    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert player.played == [b"mp3"]
    assert services.spoken == ["click save."]
    assert services.session.audio == [b"\x10\x00" * 800]  # audio captured before the socket opened was kept
    point = recorded["points"][0]
    assert (point.global_x, point.global_y, point.label) == (1280, 720, "save")
    assert "click save." in recorded["replies"]
    assert "where's the save button" in recorded["transcripts"]

    body = services.request_bodies[0]
    assert body["model"] == "claude-opus-5-5"
    image_blocks = [block for block in body["messages"][-1]["content"] if block["type"] == "image"]
    assert len(image_blocks) == 2

    controller.handle_playback_finished()
    assert controller.state is CompanionState.IDLE
    assert recorded["states"] == ["listening", "processing", "responding", "idle"]
    assert len(controller.history) == 1


def test_second_turn_includes_history_and_model_switch(qt_app, runner):
    services = FakeServices()
    controller, player, _, _ = make_controller(runner, services)
    for _ in range(2):
        controller.handle_push_to_talk_pressed()
        controller.handle_push_to_talk_released()
        wait_until(lambda: controller.state is CompanionState.RESPONDING)
        controller.handle_playback_finished()
        controller.set_model("claude-sonnet-5-5")
    second_body = services.request_bodies[1]
    assert second_body["model"] == "claude-sonnet-5-5"
    assert second_body["messages"][0] == {"role": "user", "content": "where's the save button"}
    assert second_body["messages"][1]["role"] == "assistant"


def test_empty_transcript_goes_idle_with_notice(qt_app, runner):
    services = FakeServices(transcript="   ")
    controller, player, _, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: recorded["notices"])
    assert controller.state is CompanionState.IDLE
    assert services.request_bodies == []
    assert player.played == []


def test_claude_error_goes_idle_with_message(qt_app, runner):
    services = FakeServices(chat_error=ClaudeStreamError("Claude request failed (401): invalid x-api-key"))
    controller, player, _, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: recorded["notices"])
    assert controller.state is CompanionState.IDLE
    assert "401" in recorded["notices"][0]
    assert len(controller.history) == 0


def test_tts_failure_still_points_and_goes_idle(qt_app, runner):
    services = FakeServices(tts_error=RuntimeError("Text-to-speech failed (401)"))
    controller, player, _, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: recorded["notices"])
    assert controller.state is CompanionState.IDLE
    assert recorded["points"]
    assert player.played == []


def test_refusal_speaks_apology_and_skips_history(qt_app, runner):
    services = FakeServices(reply_chunks=(), stop_reason="refusal")
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert services.spoken == [REFUSAL_SPOKEN_REPLY]
    assert len(controller.history) == 0


def test_cancel_while_listening_stops_everything(qt_app, runner):
    services = FakeServices()
    controller, player, microphones, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    wait_until(lambda: services.session.audio)
    controller.handle_push_to_talk_cancelled()
    assert controller.state is CompanionState.IDLE
    assert not microphones[0].running
    wait_until(lambda: services.session.cancelled)
    controller.handle_push_to_talk_released()  # stray release after cancel is ignored
    assert controller.state is CompanionState.IDLE
    assert services.request_bodies == []


def test_pressing_while_responding_interrupts_playback(qt_app, runner):
    services = FakeServices()
    controller, player, microphones, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    stops_before = player.stop_calls
    controller.handle_push_to_talk_pressed()
    assert player.stop_calls == stops_before + 1
    assert controller.state is CompanionState.LISTENING
    assert len(microphones) == 2


def test_stale_results_are_ignored(qt_app, runner):
    services = FakeServices(start_delay=0.2)
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    controller.handle_push_to_talk_pressed()  # interrupts the first interaction
    controller.handle_push_to_talk_cancelled()
    time.sleep(0.5)
    QCoreApplication.processEvents()
    assert controller.state is CompanionState.IDLE
    assert player.played == []


def test_stale_nothing_heard_does_not_reset_a_newer_interaction(qt_app, runner):
    services = FakeServices(transcript="")
    controller, _, _, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    controller.handle_push_to_talk_pressed()  # new interaction starts before the old one reports back
    stale_generation = controller._generation - 2  # the first interaction (abort bumps once, press once)
    controller._nothing_heard.emit(stale_generation)
    QCoreApplication.processEvents()
    assert controller.state is CompanionState.LISTENING
    assert recorded["notices"] == []


def test_microphone_failure_reports_notice(qt_app, runner):
    services = FakeServices()

    def broken_microphone_factory(on_audio):
        raise RuntimeError("Couldn't open the microphone.")

    controller = CompanionController(
        runner=runner,
        services=services,
        microphone_factory=broken_microphone_factory,
        capture_screens=list,
        player=FakePlayer(),
        model="m",
        effort="low",
    )
    notices = []
    controller.notice.connect(notices.append)
    controller.handle_push_to_talk_pressed()
    assert controller.state is CompanionState.IDLE
    assert notices == ["Couldn't open the microphone."]


def test_resolve_point_target_uses_screen_number_and_falls_back():
    spoken, target = resolve_point_target("over there [POINT:0,0:terminal:screen2]", [PRIMARY, SECONDARY])
    assert spoken == "over there"
    assert (target.global_x, target.global_y) == (2560, 0)
    _, fallback_target = resolve_point_target("x [POINT:0,0:t:screen9]", [PRIMARY, SECONDARY])
    assert (fallback_target.global_x, fallback_target.global_y) == (0, 0)
    assert resolve_point_target("no point [POINT:none]", [PRIMARY]) == ("no point", None)
    assert resolve_point_target("x [POINT:5,5:y]", []) == ("x", None)


def test_visible_reply_text_hides_partial_tag():
    assert visible_reply_text("click save. [POI") == "click save."
    assert visible_reply_text("click save. [") == "click save."
    assert visible_reply_text("click save. [POINT:80") == "click save."
    assert visible_reply_text("an [array] of things") == "an [array] of things"


def test_openai_model_gets_an_openai_shaped_request(qt_app, runner):
    services = FakeServices()
    controller, _, _, _ = make_controller(runner, services)
    controller.set_model("gpt-6.1-terra")
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    body = services.request_bodies[0]
    assert body["model"] == "gpt-6.1-terra"
    assert body["reasoning_effort"] == "low"
    assert body["messages"][0]["role"] == "developer"
    assert "output_config" not in body


def test_set_effort_changes_the_next_request(qt_app, runner):
    services = FakeServices()
    controller, _, _, _ = make_controller(runner, services)
    controller.set_effort("high")
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert services.request_bodies[0]["output_config"] == {"effort": "high"}


def run_reply(runner, reply_chunks, stop_reason="end_turn"):
    services = FakeServices(reply_chunks=reply_chunks, stop_reason=stop_reason)
    controller, player, _, recorded = make_controller(runner, services)
    plans = []
    controller.visuals_ready.connect(plans.append)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    return services, recorded, plans


def test_visual_tags_become_screen_events_and_never_reach_the_voice(qt_app, runner):
    services, recorded, plans = run_reply(
        runner,
        (
            "look at [UNDERLINE:0,0,1600,900] this line ",
            "[NOTE:a key idea] and here [POINT:800,450:mid] ",
            "is the end [POINT:0,0:corner:screen2]",
        ),
    )
    assert services.spoken == ["look at this line and here is the end"]
    plan = plans[0]
    assert plan.spoken_text == "look at this line and here is the end"
    assert plan.has_audio
    kinds = [event.kind for event in plan.events]
    assert kinds == ["underline", "note", "point"]
    underline, note, point = plan.events
    assert underline.box == (0, 0, 2559, 1439)  # PRIMARY: 2560x1440 logical, image 1600x900
    assert note.text == "a key idea"
    assert point.point == (1280, 720) and point.label == "mid"
    assert [event.fraction for event in plan.events] == sorted(event.fraction for event in plan.events)
    # The tag at the very end keeps the classic behaviour: the buddy flies there straight away.
    legacy = recorded["points"][0]
    assert (legacy.global_x, legacy.global_y, legacy.label) == (2560, 0, "corner")


def test_marks_on_the_second_screen_are_mapped_there(qt_app, runner):
    _, _, plans = run_reply(runner, ("over there [CIRCLE:0,0,800,450:screen2] ok",))
    assert plans[0].events[0].box == (2560, 0, 2560 + 960, 540)


def test_refusal_has_no_visuals(qt_app, runner):
    services, _, plans = run_reply(runner, ("[NOTE:secret]",), stop_reason="refusal")
    assert plans[0].events == ()
    assert services.spoken == [REFUSAL_SPOKEN_REPLY]


def test_streaming_bubble_hides_every_kind_of_tag():
    assert visible_reply_text("this line [UNDERLINE:1,2,3,4] repeats [NOTE:loop] it") == "this line repeats it"
    assert visible_reply_text("see [CIRCLE:10,20") == "see"
    assert visible_reply_text("steps: [DIAGRAM:a -> b") == "steps:"
    assert visible_reply_text("an [array] of things") == "an [array] of things"


# ---------- review fixes ----------


class StopEmittingPlayer(FakePlayer):
    """Like the real SpeechPlayer: stop() reports playback finished straight away."""

    def __init__(self) -> None:
        super().__init__()
        self.on_finished = None

    def stop(self) -> None:
        super().stop()
        if self.on_finished is not None:
            self.on_finished()


def test_interrupting_mid_speech_never_flashes_the_old_replys_remaining_visuals(qt_app, runner):
    from clicky.visual_director import VisualDirector

    services = FakeServices(reply_chunks=("first point. ", "second point [NOTE:later note] ", "end [NOTE:last note]"))
    player = StopEmittingPlayer()
    controller = CompanionController(
        runner=runner,
        services=services,
        microphone_factory=FakeMicrophone,
        capture_screens=lambda: [PRIMARY],
        player=player,
        model="m",
        effort="low",
    )
    player.on_finished = controller.handle_playback_finished
    drawn = []
    director = VisualDirector(
        annotate=lambda event: drawn.append("mark"),
        note=lambda text: drawn.append(f"note:{text}"),
        diagram=lambda spec: drawn.append("diagram"),
        point=lambda event: drawn.append("point"),
        clear=lambda: drawn.append("clear"),
        finish=lambda: drawn.append("finish"),
    )
    controller.visuals_ready.connect(director.start)
    controller.state_changed.connect(director.on_state)
    controller.interrupted.connect(director.cancel)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    director.on_progress(0.1)  # early in the speech: the notes are not due yet
    drawn.clear()
    controller.handle_push_to_talk_pressed()  # interrupt
    assert not any(item.startswith("note:") for item in drawn), drawn
    assert "finish" not in drawn


def test_offscreen_marks_are_dropped_not_squashed_into_a_corner():
    from clicky.controller import build_visual_plan

    _, legacy_point, events = build_visual_plan(
        "a [CIRCLE:5000,5000,6000,6000] b [UNDERLINE:10,10,200,30] c [POINT:9000,20:x] d", [PRIMARY]
    )
    assert [event.kind for event in events] == ["underline"]
    assert legacy_point is None


def test_animate_events_pass_through_with_their_scene_text():
    from clicky.controller import build_visual_plan

    scene = '{"objects": [{"type": "point", "x": 1, "y": 1}]}'
    _, _, events = build_visual_plan(f'see [ANIMATE:s] this <scene name="s">{scene}</scene>', [PRIMARY])
    assert [(event.kind, event.text) for event in events] == [("animate", scene)]


def test_card_events_pass_through():
    from clicky.controller import build_visual_plan

    _, _, events = build_visual_plan("[TITLE:t] [HEADING:h] x [FORMULA:f] [FOLLOWUP:q]", [PRIMARY])
    assert [(event.kind, event.text) for event in events] == [
        ("title", "t"),
        ("heading", "h"),
        ("formula", "f"),
        ("followup", "q"),
    ]


def test_motion_events_pass_through_with_their_tag_name():
    from clicky.controller import build_visual_plan

    _, _, events = build_visual_plan("see [COMPARE:a = 3, b = 7] this", [PRIMARY])
    assert [(event.kind, event.label, event.text) for event in events] == [("motion", "compare", "a = 3, b = 7")]


class CountingServices(FakeServices):
    def __init__(self, **options) -> None:
        super().__init__(**options)
        self.transcription_starts = 0

    async def start_transcription(self, on_transcript_update):
        self.transcription_starts += 1
        return await super().start_transcription(on_transcript_update)


def test_typed_question_runs_the_answer_without_listening(qt_app, runner):
    services = CountingServices()
    controller, player, microphones, recorded = make_controller(runner, services)
    controller.ask_typed("Explain terminal speed")
    assert controller.state is CompanionState.PROCESSING
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert services.transcription_starts == 0
    assert microphones == []
    body = services.request_bodies[0]
    assert body["messages"][-1]["content"][-1]["text"].startswith("Explain terminal speed")
    assert len([block for block in body["messages"][-1]["content"] if block["type"] == "image"]) == 2
    assert "Explain terminal speed" in recorded["transcripts"]
    assert player.played == [b"mp3"]


def test_typed_question_interrupts_a_reply_in_progress(qt_app, runner):
    services = CountingServices()
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    stops = player.stop_calls
    controller.ask_typed("Try a calculation")
    assert player.stop_calls == stops + 1
    wait_until(lambda: len(services.request_bodies) == 2 and controller.state is CompanionState.RESPONDING)
    assert services.request_bodies[1]["messages"][-1]["content"][-1]["text"].startswith("Try a calculation")


def test_blank_typed_question_is_ignored(qt_app, runner):
    services = CountingServices()
    controller, _, _, _ = make_controller(runner, services)
    controller.ask_typed("   ")
    assert controller.state is CompanionState.IDLE


def test_tts_failure_shows_the_answer_as_text(qt_app, runner):
    services = FakeServices(tts_error=RuntimeError("Text-to-speech failed (401)"))
    controller, player, _, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: recorded["notices"])
    notice = recorded["notices"][-1]
    assert "couldn't play the voice" in notice
    assert len(notice) > len("couldn't play the voice: Text-to-speech failed (401)") + 5  # the answer is in it


def test_streaming_does_not_reparse_the_whole_reply_on_every_chunk(qt_app, runner, monkeypatch):
    import clicky.controller as controller_module

    calls = []
    monkeypatch.setattr(controller_module, "visible_reply_text", lambda text: calls.append(text) or text)
    services = FakeServices(reply_chunks=tuple(f"word{n} " for n in range(50)))
    controller, player, _, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: player.played)
    assert len(calls) == 0  # nothing shows the partial reply any more


def test_history_keeps_the_words_not_the_scene_json(qt_app, runner):
    scene = '<scene name="drop">{"duration": 3, "world": {"x": [0, 1], "y": [0, 1]}, "objects": []}</scene>'
    services = FakeServices(reply_chunks=("watch it fall. [ANIMATE:drop] [NOTE:gravity] ", scene))
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: player.played)
    controller.handle_playback_finished()  # remembered once heard
    remembered = controller.history.as_messages()[-1]["content"]
    assert "watch it fall." in remembered
    assert "<scene" not in remembered and '"objects"' not in remembered
    assert "[ANIMATE:drop]" in remembered  # it still knows it showed an animation


def test_an_answer_interrupted_before_it_was_spoken_is_not_remembered(qt_app, runner):
    class SlowSpeech(FakeServices):
        async def fetch_speech(self, text):
            self.spoken.append(text)
            await asyncio.sleep(5)
            return b"mp3"

    services = SlowSpeech()
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: services.spoken)  # the reply text is in; the voice is still loading
    controller.handle_push_to_talk_pressed()  # talk over it
    controller.handle_push_to_talk_cancelled()
    wait_until(lambda: runner.in_flight_count == 0)
    assert len(controller.history) == 0


# ---------- Esc stops Clicky talking ----------


class SlowSpeechServices(FakeServices):
    async def fetch_speech(self, text):
        await asyncio.sleep(0.3)
        return await super().fetch_speech(text)


def test_stop_speaking_cuts_off_the_voice(qt_app, runner):
    services = FakeServices()
    controller, player, _, _ = make_controller(runner, services)
    interrupted = []
    controller.interrupted.connect(lambda: interrupted.append(True))
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    stops_before, interruptions_before = player.stop_calls, len(interrupted)
    assert controller.stop_speaking() is True
    assert player.stop_calls == stops_before + 1
    assert controller.state is CompanionState.IDLE
    assert len(interrupted) == interruptions_before + 1  # the lesson visuals stop with the voice


def test_stop_speaking_while_thinking_drops_the_coming_answer(qt_app, runner):
    services = SlowSpeechServices()
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.PROCESSING)
    assert controller.stop_speaking() is True
    assert controller.state is CompanionState.IDLE
    time.sleep(0.5)
    QCoreApplication.processEvents()
    assert player.played == []
    assert controller.state is CompanionState.IDLE


def test_stop_speaking_leaves_listening_and_idle_alone(qt_app, runner):
    services = FakeServices()
    controller, player, microphones, _ = make_controller(runner, services)
    assert controller.stop_speaking() is False
    controller.handle_push_to_talk_pressed()
    assert controller.stop_speaking() is False
    assert controller.state is CompanionState.LISTENING
    assert microphones[0].running


# ---------- remembering only what was heard ----------

LONG_REPLY = (
    "the hippocampus links a memory together. [NOTE:hippocampus = index] ",
    "later it moves into the cortex. [NOTE:cortex = long term] [FOLLOWUP:What is LTP?]",
)


def start_long_reply(runner):
    services = FakeServices(reply_chunks=LONG_REPLY)
    controller, player, microphones, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    return services, controller, player


def test_nothing_is_remembered_until_the_answer_has_been_heard(qt_app, runner):
    _, controller, _ = start_long_reply(runner)
    assert len(controller.history) == 0
    controller.handle_playback_progress(0.5)
    controller.handle_playback_finished()
    remembered = controller.history.as_messages()[-1]["content"]
    assert "cortex = long term" in remembered
    assert CUT_OFF_MARKER not in remembered


def test_cutting_in_remembers_only_what_was_heard(qt_app, runner):
    services, controller, _ = start_long_reply(runner)
    controller.handle_playback_progress(0.6)
    controller.handle_push_to_talk_pressed()  # "wait, what's an index?"
    messages = controller.history.as_messages()
    assert messages[0] == {"role": "user", "content": "where's the save button"}
    remembered = messages[1]["content"]
    assert remembered.startswith("the hippocampus links a memory together.")
    assert remembered.endswith(CUT_OFF_MARKER)
    assert "cortex" not in remembered and "FOLLOWUP" not in remembered
    controller.handle_push_to_talk_released()
    wait_until(lambda: len(services.request_bodies) == 2)
    assert services.request_bodies[1]["messages"][1]["content"] == remembered


def test_escape_remembers_only_what_was_heard(qt_app, runner):
    _, controller, _ = start_long_reply(runner)
    controller.handle_playback_progress(0.4)
    controller.stop_speaking()
    remembered = controller.history.as_messages()[-1]["content"]
    assert remembered.endswith(CUT_OFF_MARKER)
    assert "cortex" not in remembered
    assert len(controller.history) == 1


def test_cut_off_before_any_speech_was_heard_is_forgotten(qt_app, runner):
    _, controller, _ = start_long_reply(runner)
    controller.stop_speaking()
    assert len(controller.history) == 0


def test_a_cut_off_answer_is_not_saved_again_when_the_player_reports_finished(qt_app, runner):
    _, controller, player = start_long_reply(runner)
    controller.handle_playback_progress(0.4)
    controller.stop_speaking()
    controller.handle_playback_finished()  # the real player emits finished on stop()
    assert len(controller.history) == 1


def test_forget_during_speech_also_forgets_the_answer_being_spoken(qt_app, runner):
    _, controller, _ = start_long_reply(runner)
    controller.history.add("older question", "older answer")
    controller.handle_playback_progress(0.6)
    controller.forget()  # tray "Forget" while Clicky is mid-answer
    controller.handle_playback_finished()
    assert len(controller.history) == 0


# ---------- the voice starts while the drawings are still being written ----------


class SceneStreamingServices(FakeServices):
    """Speech comes first, then scene blocks; the stream waits (up to 2 s) for the voice to be requested."""

    def __init__(self, **kwargs) -> None:
        scene = (
            '{"duration": 3, "world": {"x": [0, 1], "y": [0, 1]}, "objects": [{"type": "circle", "x": 0.5, "y": 0.5}]}'
        )
        super().__init__(
            reply_chunks=("watch this. [ANIMATE:a] it grows. ", '<scene name="a">', scene, "</scene>"), **kwargs
        )
        self.order: list[str] = []

    async def stream_reply(self, request_body):
        self.request_bodies.append(request_body)
        for chunk in self.reply_chunks:
            yield TextDelta(chunk)
            if chunk.startswith("<scene"):
                for _ in range(200):
                    if self.spoken:
                        break
                    await asyncio.sleep(0.01)
        self.order.append("stream finished")
        yield StreamFinished(self.stop_reason)

    async def fetch_speech(self, text):
        self.order.append("speech requested")
        return await super().fetch_speech(text)


def test_the_voice_is_fetched_while_scene_blocks_are_still_streaming(qt_app, runner):
    services = SceneStreamingServices()
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    wait_until(lambda: "stream finished" in services.order)
    assert services.order == ["speech requested", "stream finished"]
    assert services.spoken == ["watch this. it grows."]  # fetched once, with the final words
    assert player.played == [b"mp3"]


# ---------- Windows voice fallback ----------


class SpeakingPlayer(FakePlayer):
    """A player that can also speak text with the Windows voice (like VoiceOutput)."""

    def __init__(self) -> None:
        super().__init__()
        self.spoken_texts: list[str] = []

    def speak_text(self, text: str) -> None:
        self.spoken_texts.append(text)


class CountingVoiceServices(FakeServices):
    def __init__(self, error_message: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self.error_message = error_message

    async def fetch_speech(self, text):
        self.spoken.append(text)
        raise RuntimeError(self.error_message)


QUOTA_ERROR = (
    'Text-to-speech failed (401): {"detail":{"code":"quota_exceeded","message":"This request exceeds your quota"}}'
)


def controller_with_speaking_player(runner, services):
    player = SpeakingPlayer()
    controller = CompanionController(
        runner=runner,
        services=services,
        microphone_factory=FakeMicrophone,
        capture_screens=lambda: [PRIMARY],
        player=player,
        model="m",
        effort="low",
    )
    notices: list[str] = []
    controller.notice.connect(notices.append)
    return controller, player, notices


def ask(controller):
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()


def test_a_failed_voice_falls_back_to_speaking_the_text(qt_app, runner):
    services = CountingVoiceServices(QUOTA_ERROR)
    controller, player, notices = controller_with_speaking_player(runner, services)
    ask(controller)
    wait_until(lambda: player.spoken_texts)
    assert player.spoken_texts == ["click save."]
    assert controller.state is CompanionState.RESPONDING and notices == []
    controller.handle_playback_finished()
    assert controller.history.as_messages()[-1]["content"].startswith("click save.")


def test_after_a_quota_error_elevenlabs_is_not_asked_again(qt_app, runner):
    services = CountingVoiceServices(QUOTA_ERROR)
    controller, player, _ = controller_with_speaking_player(runner, services)
    ask(controller)
    wait_until(lambda: len(player.spoken_texts) == 1)
    controller.handle_playback_finished()
    ask(controller)
    wait_until(lambda: len(player.spoken_texts) == 2)
    assert len(services.spoken) == 1  # the second answer went straight to the Windows voice


def test_other_voice_errors_still_retry_elevenlabs(qt_app, runner):
    services = CountingVoiceServices("Couldn't reach the Clicky Worker: timed out")
    controller, player, _ = controller_with_speaking_player(runner, services)
    for expected in (1, 2):
        ask(controller)
        wait_until(lambda expected=expected: len(player.spoken_texts) == expected)
        controller.handle_playback_finished()
    assert len(services.spoken) == 2


def test_if_the_windows_voice_fails_too_the_answer_is_shown(qt_app, runner):
    services = CountingVoiceServices(QUOTA_ERROR)
    controller, player, notices = controller_with_speaking_player(runner, services)
    ask(controller)
    wait_until(lambda: player.spoken_texts)
    controller.handle_voice_failed("no windows voice is available")
    assert controller.state is CompanionState.IDLE
    assert notices and "click save." in notices[-1]


def test_cutting_off_the_windows_voice_remembers_only_what_was_heard(qt_app, runner):
    services = CountingVoiceServices(QUOTA_ERROR, reply_chunks=LONG_REPLY)
    controller, player, _ = controller_with_speaking_player(runner, services)
    ask(controller)
    wait_until(lambda: player.spoken_texts)
    controller.handle_playback_progress(0.4)
    controller.stop_speaking()  # Esc
    remembered = controller.history.as_messages()[-1]["content"]
    assert remembered.endswith(CUT_OFF_MARKER) and "cortex" not in remembered


def test_a_quota_error_from_the_early_voice_request_also_stops_elevenlabs(qt_app, runner):
    scene = '<scene name="a">{"duration": 3, "objects": [{"type": "circle", "x": 1, "y": 1}]}</scene>'
    services = CountingVoiceServices(QUOTA_ERROR, reply_chunks=("first part. [ANIMATE:a] ", scene))
    controller, player, _ = controller_with_speaking_player(runner, services)
    ask(controller)
    wait_until(lambda: len(player.spoken_texts) == 1)
    controller.handle_playback_finished()
    ask(controller)
    wait_until(lambda: len(player.spoken_texts) == 2)
    assert len(services.spoken) == 1


def test_link_box_is_mapped_to_the_screen_and_keeps_its_item():
    from clicky.controller import build_visual_plan

    capture = ScreenCapture(b"jpeg", "label", 1000, 500, ScreenGeometry(0, 0, 2000, 1000), True)
    _, _, events = build_visual_plan("see [LINK:step 1:100,100,200,150] here", [capture])
    assert len(events) == 1
    assert (events[0].kind, events[0].text, events[0].box) == ("link", "step 1", (200, 200, 400, 300))


def test_step_ring_card_pass_through_with_label():
    from clicky.controller import build_visual_plan

    _, _, events = build_visual_plan("[STEP:a] [RING:a] [CARD:x|wide]", [PRIMARY])
    assert [(e.kind, e.text, e.label) for e in events] == [
        ("step", "a||", ""),
        ("ring", "a", ""),
        ("card", "x", "wide"),
    ]


# ---------- playback starts once the spoken part is ready ----------

LATE_SCENE_JSON = (
    '{"duration": 3, "world": {"x": [0, 1], "y": [0, 1]}, "objects": [{"type": "circle", "x": 0.5, "y": 0.5}]}'
)


class GatedStreamServices(FakeServices):
    """Yields `reply_chunks`, then waits for `release` (set from the test via the runner) before `late_chunks`."""

    def __init__(self, late_chunks=(), speech_gate=False, **kwargs) -> None:
        super().__init__(**kwargs)
        self.late_chunks = late_chunks
        self.release = asyncio.Event()
        self.speech_release = asyncio.Event() if speech_gate else None
        self.finished = False

    async def stream_reply(self, request_body):
        self.request_bodies.append(request_body)
        for chunk in self.reply_chunks:
            yield TextDelta(chunk)
        await self.release.wait()
        for chunk in self.late_chunks:
            yield TextDelta(chunk)
        self.finished = True
        yield StreamFinished(self.stop_reason)

    async def fetch_speech(self, text):
        self.spoken.append(text)
        if self.speech_release is not None:
            await self.speech_release.wait()
        return b"mp3"


def record_plans_and_scenes(controller):
    plans, scenes = [], []
    controller.visuals_ready.connect(plans.append)
    controller.scene_arrived.connect(lambda name, scene_json: scenes.append((name, scene_json)))
    return plans, scenes


def test_reply_is_emitted_before_scene_blocks_finish_streaming(qt_app, runner):
    services = GatedStreamServices(
        reply_chunks=('hi [ANIMATE:a] there <scene name="a">{',), late_chunks=(LATE_SCENE_JSON[1:], "</scene>")
    )
    controller, player, _, _ = make_controller(runner, services)
    plans, scenes = record_plans_and_scenes(controller)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: plans)
    assert not services.finished  # still streaming the scene
    assert player.played == [b"mp3"]
    assert services.spoken == ["hi there"]
    animate = [event for event in plans[0].events if event.kind == "animate"]
    assert [(event.label, event.text) for event in animate] == [("a", "")]
    assert scenes == []

    runner.call_soon(services.release.set)
    wait_until(lambda: scenes)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert scenes == [("a", LATE_SCENE_JSON)]


def test_late_scenes_from_an_interrupted_answer_are_ignored(qt_app, runner):
    services = GatedStreamServices(
        reply_chunks=('hi [ANIMATE:a] there <scene name="a">',), late_chunks=(LATE_SCENE_JSON, "</scene>")
    )
    controller, player, _, _ = make_controller(runner, services)
    plans, scenes = record_plans_and_scenes(controller)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: plans)
    controller.handle_push_to_talk_pressed()  # talk over it
    runner.call_soon(services.release.set)
    controller.handle_push_to_talk_cancelled()
    wait_until(lambda: runner.in_flight_count == 0)
    for _ in range(20):
        QCoreApplication.processEvents()
        time.sleep(0.005)
    assert scenes == []


def test_scenes_complete_before_the_reply_stay_in_the_plan(qt_app, runner):
    services = GatedStreamServices(
        reply_chunks=("hi [ANIMATE:a] there ", f'<scene name="a">{LATE_SCENE_JSON}</scene>', ' <scene name="b">'),
        late_chunks=("{}</scene>",),
        speech_gate=True,
    )
    controller, player, _, _ = make_controller(runner, services)
    plans, scenes = record_plans_and_scenes(controller)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: services.spoken)
    runner.call_soon(services.speech_release.set)  # the voice is ready after scene "a" finished streaming
    wait_until(lambda: plans)
    animate = [event for event in plans[0].events if event.kind == "animate"]
    assert [(event.label, event.text) for event in animate] == [("a", LATE_SCENE_JSON)]
    runner.call_soon(services.release.set)
    wait_until(lambda: scenes)
    assert scenes == [("b", "{}")]  # "a" is not sent again


def test_words_after_the_first_scene_block_are_not_spoken(qt_app, runner):
    scene = '<scene name="a">{"duration": 3, "objects": [{"type": "circle", "x": 1, "y": 1}]}</scene>'
    services = FakeServices(reply_chunks=("first part. [ANIMATE:a] ", scene, " and a late sentence."))
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    wait_until(lambda: runner.in_flight_count == 0)
    assert services.spoken == ["first part."]
    assert player.played == [b"mp3"]
    controller.handle_playback_finished()
    assert "late sentence" not in controller.history.as_messages()[-1]["content"]


def test_answer_timing_is_logged(qt_app, runner, caplog):
    import re

    caplog.set_level("INFO", logger="clicky.controller")
    services = GatedStreamServices(
        reply_chunks=('hi [ANIMATE:a] there <scene name="a">',), late_chunks=(LATE_SCENE_JSON, "</scene>")
    )
    controller, player, _, _ = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: player.played)
    controller.handle_playback_started()  # VoiceOutput's `started`, wired in app.py
    runner.call_soon(services.release.set)
    pattern = re.compile(
        r"^answer timing: spoken part (\d+\.\d) s, audio (\d+\.\d) s, playback requested (\d+\.\d) s, "
        r"first sound (\d+\.\d) s, reply complete (\d+\.\d) s$"
    )

    def timing_lines():
        return [match for record in caplog.records if (match := pattern.match(record.getMessage()))]

    wait_until(timing_lines)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    lines = timing_lines()
    assert len(lines) == 1
    spoken_part, audio, requested, first_sound, complete = (float(value) for value in lines[0].groups())
    assert spoken_part <= audio <= requested <= first_sound <= complete


# ---------- never more than 15 seconds ----------


class FakeClock:
    """A monotonic clock the test moves by hand (read from both the GUI and the asyncio thread)."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class WaitingGatedServices(GatedStreamServices):
    """GatedStreamServices that says when the controller has read every early chunk and the stream is held."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.holding = False

    async def stream_reply(self, request_body):
        self.request_bodies.append(request_body)
        for chunk in self.reply_chunks:
            yield TextDelta(chunk)
        self.holding = True  # the generator only resumes here once the controller has taken the last chunk
        await self.release.wait()
        for chunk in self.late_chunks:
            yield TextDelta(chunk)
        self.finished = True
        yield StreamFinished(self.stop_reason)


def clocked_controller(runner, services, player=None):
    clock = FakeClock()
    player = player if player is not None else SpeakingPlayer()
    controller = CompanionController(
        runner=runner,
        services=services,
        microphone_factory=FakeMicrophone,
        capture_screens=lambda: [PRIMARY],
        player=player,
        model="m",
        effort="low",
        monotonic=clock,
    )
    notices: list[str] = []
    plans: list = []
    controller.notice.connect(notices.append)
    controller.visuals_ready.connect(plans.append)
    return controller, player, clock, notices, plans


def test_cut_off_speaks_up_to_the_last_full_sentence_at_15_s(qt_app, runner, caplog):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    caplog.set_level("INFO", logger="clicky.controller")
    services = WaitingGatedServices(reply_chunks=("One. Two three",), late_chunks=(" four.",))
    controller, player, clock, _, plans = clocked_controller(runner, services)
    ask(controller)
    wait_until(lambda: services.holding)
    assert plans == [] and player.spoken_texts == []  # nothing before the deadline
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: plans)
    assert plans[0].spoken_text == "One."
    assert player.spoken_texts == ["One."] and player.played == []
    assert services.spoken == []  # no voice was made for a cut answer
    assert controller.state is CompanionState.RESPONDING

    runner.call_soon(services.release.set)
    wait_until(lambda: services.finished)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert len(plans) == 1 and player.spoken_texts == ["One."]  # text after the cut is never spoken
    cut_logs = [record.getMessage() for record in caplog.records if "cut" in record.getMessage()]
    assert cut_logs and any("Two three four." in message for message in cut_logs)  # what was cut is logged
    controller.handle_playback_finished()
    assert len(controller.history) == 1
    remembered = controller.history.as_messages()[-1]["content"]
    assert remembered.startswith("One.") and "Two" not in remembered


def test_holding_line_when_no_sentence_is_ready_then_the_answer_follows_once(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS, HOLDING_LINE

    assert HOLDING_LINE == "still thinking, one moment."
    services = WaitingGatedServices(reply_chunks=("One two",), late_chunks=(" three.",))
    controller, player, clock, notices, plans = clocked_controller(runner, services)
    ask(controller)
    wait_until(lambda: services.holding)
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: player.spoken_texts)
    assert player.spoken_texts == [HOLDING_LINE]
    assert plans == [] and controller.state is CompanionState.PROCESSING
    controller.handle_playback_finished()  # the holding line ends before the answer is ready: nothing is saved
    assert len(controller.history) == 0 and controller.state is CompanionState.PROCESSING

    runner.call_soon(services.release.set)
    wait_until(lambda: plans)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert len(plans) == 1 and plans[0].spoken_text == "One two three."
    assert player.spoken_texts == [HOLDING_LINE] and player.played == [b"mp3"]  # the answer plays normally
    assert controller.state is CompanionState.RESPONDING and notices == []
    controller.handle_playback_finished()
    assert len(controller.history) == 1
    assert HOLDING_LINE not in controller.history.as_messages()[-1]["content"]


class VoiceOutputLikePlayer(SpeakingPlayer):
    """Like VoiceOutput: starting either voice, or stop(), reports "finished" for whatever was still playing."""

    def __init__(self) -> None:
        super().__init__()
        self.on_finished = None
        self.playing = False

    def _end_current(self) -> None:
        if self.playing:
            self.playing = False
            self.on_finished()

    def play(self, mp3_audio: bytes) -> None:
        self._end_current()
        super().play(mp3_audio)
        self.playing = True

    def speak_text(self, text: str) -> None:
        self._end_current()
        super().speak_text(text)
        self.playing = True

    def stop(self) -> None:
        self.stop_calls += 1
        self._end_current()


def test_the_holding_line_still_playing_never_ends_the_answer(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    services = WaitingGatedServices(reply_chunks=("One two",), late_chunks=(" three.",))
    player = VoiceOutputLikePlayer()
    controller, player, clock, _, plans = clocked_controller(runner, services, player=player)
    player.on_finished = controller.handle_playback_finished
    ask(controller)
    wait_until(lambda: services.holding)
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: player.spoken_texts)
    runner.call_soon(services.release.set)  # the answer is ready while the holding line is still being said
    wait_until(lambda: player.played)
    assert player.played == [b"mp3"] and player.playing
    assert len(controller.history) == 0 and controller.state is CompanionState.RESPONDING
    controller.handle_playback_finished()
    assert len(controller.history) == 1


def test_slow_speech_audio_falls_back_to_the_windows_voice_at_15_s(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    services = WaitingGatedServices(
        reply_chunks=("Click save. ", '<scene name="a">'), late_chunks=("{}</scene>",), speech_gate=True
    )
    controller, player, clock, _, plans = clocked_controller(runner, services)
    ask(controller)
    clock.now = 2.0
    wait_until(lambda: services.spoken)  # spoken part done, the voice is being made
    assert plans == []
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: plans)
    assert plans[0].spoken_text == "Click save." and plans[0].has_audio
    assert player.spoken_texts == ["Click save."] and player.played == []

    runner.call_soon(services.speech_release.set)  # the voice arrives late: it is not played
    runner.call_soon(services.release.set)
    wait_until(lambda: services.finished)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert player.played == [] and len(plans) == 1


def test_fast_answers_are_unaffected(qt_app, runner):
    services = FakeServices()
    controller, player, clock, notices, plans = clocked_controller(runner, services)
    ask(controller)
    clock.now = 3.0
    wait_until(lambda: player.played)
    assert player.played == [b"mp3"] and player.spoken_texts == []  # no holding line, normal audio
    assert notices == [] and len(plans) == 1


def test_with_no_voice_at_all_the_cut_answer_is_shown_by_the_deadline(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    services = WaitingGatedServices(reply_chunks=("One! Two three",), late_chunks=(" four.",))
    controller, player, clock, notices, plans = clocked_controller(runner, services, player=FakePlayer())
    ask(controller)
    wait_until(lambda: services.holding)
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: notices)
    assert notices == ["One!"] and controller.state is CompanionState.IDLE
    runner.call_soon(services.release.set)
    wait_until(lambda: runner.in_flight_count == 0)


def test_a_typed_question_has_the_same_deadline(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    services = WaitingGatedServices(reply_chunks=("Yes. And",), late_chunks=(" more.",))
    controller, player, clock, _, plans = clocked_controller(runner, services)
    controller.ask_typed("why?")
    wait_until(lambda: services.holding)
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: plans)
    assert player.spoken_texts == ["Yes."]
    runner.call_soon(services.release.set)
    wait_until(lambda: runner.in_flight_count == 0)


def test_every_deadline_decision_is_made_a_second_early(qt_app, runner):
    from clicky.controller import ACT_BY_SECONDS, ANSWER_DEADLINE_SECONDS

    assert ACT_BY_SECONDS == ANSWER_DEADLINE_SECONDS - 1.0
    services = WaitingGatedServices(reply_chunks=("One. Two three",), late_chunks=(" four.",))
    controller, player, clock, _, plans = clocked_controller(runner, services)
    ask(controller)
    wait_until(lambda: services.holding)
    clock.now = ACT_BY_SECONDS - 0.1
    time.sleep(0.3)
    QCoreApplication.processEvents()
    assert plans == []
    clock.now = ACT_BY_SECONDS + 0.05  # 14.05 s: before the 15 s limit, Clicky has already acted
    wait_until(lambda: plans)
    assert player.spoken_texts == ["One."]
    runner.call_soon(services.release.set)
    wait_until(lambda: runner.in_flight_count == 0)


def test_slow_voice_falls_back_a_second_early_too(qt_app, runner):
    from clicky.controller import ACT_BY_SECONDS

    services = WaitingGatedServices(
        reply_chunks=("Click save. ", '<scene name="a">'), late_chunks=("{}</scene>",), speech_gate=True
    )
    controller, player, clock, _, plans = clocked_controller(runner, services)
    ask(controller)
    wait_until(lambda: services.spoken)
    clock.now = ACT_BY_SECONDS + 0.05
    wait_until(lambda: plans)
    assert player.spoken_texts == ["Click save."]
    runner.call_soon(services.speech_release.set)
    runner.call_soon(services.release.set)
    wait_until(lambda: runner.in_flight_count == 0)


class StagedStreamServices(FakeServices):
    """Streams `stages` (tuples of chunks); before each stage after the first it waits for its gate (set from the
    test via the runner). `held_at` is the last stage the controller has read in full. With `speech_gate`, the voice
    waits for `speech_release`."""

    def __init__(self, stages, speech_gate=False, **kwargs) -> None:
        super().__init__(**kwargs)
        self.stages = stages
        self.gates = [asyncio.Event() for _ in stages[1:]]
        self.speech_release = asyncio.Event() if speech_gate else None
        self.held_at = -1
        self.finished = False

    async def stream_reply(self, request_body):
        self.request_bodies.append(request_body)
        for index, chunks in enumerate(self.stages):
            if index:
                await self.gates[index - 1].wait()
            for chunk in chunks:
                yield TextDelta(chunk)
            self.held_at = index  # resumed only once the controller asked for more: this stage was read
        self.finished = True
        yield StreamFinished(self.stop_reason)

    async def fetch_speech(self, text):
        self.spoken.append(text)
        if self.speech_release is not None:
            await self.speech_release.wait()
        return b"mp3"


def say_holding_line(runner, services, player=None):
    from clicky.controller import ACT_BY_SECONDS

    controller, player, clock, notices, plans = clocked_controller(runner, services, player=player)
    ask(controller)
    wait_until(lambda: services.held_at == 0)
    clock.now = ACT_BY_SECONDS + 0.1
    return controller, player, clock, notices, plans


def test_after_the_holding_line_the_first_full_sentence_is_spoken_at_once(qt_app, runner):
    from clicky.controller import HOLDING_LINE

    services = StagedStreamServices([("One two",), (" three. four",), (" five.",)])
    controller, player, clock, notices, plans = say_holding_line(runner, services)
    wait_until(lambda: player.spoken_texts)
    assert player.spoken_texts == [HOLDING_LINE] and plans == []
    runner.call_soon(services.gates[0].set)  # one full sentence now, the rest still streaming
    wait_until(lambda: plans)
    assert plans[0].spoken_text == "One two three."
    assert player.spoken_texts == [HOLDING_LINE, "One two three."] and services.spoken == []
    assert controller.state is CompanionState.RESPONDING
    runner.call_soon(services.gates[1].set)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert len(plans) == 1 and notices == []
    controller.handle_playback_finished()
    remembered = controller.history.as_messages()[-1]["content"]
    assert remembered.startswith("One two three.") and "four" not in remembered


def test_no_sentence_10_s_after_the_holding_line_gives_up_cleanly(qt_app, runner):
    from clicky.controller import ACT_BY_SECONDS, HOLDING_ANSWER_SECONDS, HOLDING_LINE, TOO_SLOW_LINE

    assert HOLDING_ANSWER_SECONDS == 10.0
    services = StagedStreamServices([("One two",), (" three.",)])
    controller, player, clock, notices, plans = say_holding_line(runner, services)
    wait_until(lambda: player.spoken_texts)
    clock.now = ACT_BY_SECONDS + 0.1 + HOLDING_ANSWER_SECONDS - 0.5
    time.sleep(0.3)
    QCoreApplication.processEvents()
    assert player.spoken_texts == [HOLDING_LINE]  # not yet
    clock.now = ACT_BY_SECONDS + 0.2 + HOLDING_ANSWER_SECONDS
    wait_until(lambda: len(player.spoken_texts) == 2)
    assert player.spoken_texts == [HOLDING_LINE, TOO_SLOW_LINE] and plans == []
    wait_until(lambda: runner.in_flight_count == 0)  # the answer is dropped: the stream is not waited for
    assert not services.finished
    controller.handle_playback_finished()
    assert controller.state is CompanionState.IDLE and len(controller.history) == 0 and notices == []


def test_giving_up_with_no_voice_at_all_shows_the_notice(qt_app, runner):
    from clicky.controller import ACT_BY_SECONDS, HOLDING_ANSWER_SECONDS, HOLDING_LINE, TOO_SLOW_LINE

    services = StagedStreamServices([("One two",), (" three.",)])
    controller, player, clock, notices, plans = say_holding_line(runner, services, player=FakePlayer())
    wait_until(lambda: notices)
    assert notices == [HOLDING_LINE] and controller.state is CompanionState.PROCESSING
    clock.now = ACT_BY_SECONDS + 0.2 + HOLDING_ANSWER_SECONDS
    wait_until(lambda: len(notices) == 2)
    assert notices == [HOLDING_LINE, TOO_SLOW_LINE] and controller.state is CompanionState.IDLE
    assert len(controller.history) == 0 and plans == []
    wait_until(lambda: runner.in_flight_count == 0)


class FailingWindowsVoicePlayer(SpeakingPlayer):
    """Like VoiceOutput with no Windows voice installed: speak_text reports `failed` at once, never "finished"."""

    def __init__(self) -> None:
        super().__init__()
        self.on_failed = None

    def speak_text(self, text: str) -> None:
        super().speak_text(text)
        self.on_failed("no windows voice is available")


def test_holding_line_is_shown_when_the_windows_voice_fails(qt_app, runner):
    from clicky.controller import HOLDING_LINE

    services = StagedStreamServices([("One two",), (" three.",)])
    player = FailingWindowsVoicePlayer()
    controller, player, clock, notices, plans = clocked_controller(runner, services, player=player)
    player.on_failed = controller.handle_voice_failed
    from clicky.controller import ACT_BY_SECONDS

    ask(controller)
    wait_until(lambda: services.held_at == 0)
    clock.now = ACT_BY_SECONDS + 0.1
    wait_until(lambda: notices)
    assert notices == [HOLDING_LINE] and controller.state is CompanionState.PROCESSING
    runner.call_soon(services.gates[0].set)
    wait_until(lambda: player.played)
    assert plans[0].spoken_text == "One two three." and controller.state is CompanionState.RESPONDING


def test_giving_up_when_the_windows_voice_fails_shows_the_notice(qt_app, runner):
    from clicky.controller import ACT_BY_SECONDS, HOLDING_ANSWER_SECONDS, TOO_SLOW_LINE

    services = StagedStreamServices([("One two",), (" three.",)])
    player = FailingWindowsVoicePlayer()
    controller, player, clock, notices, plans = clocked_controller(runner, services, player=player)
    player.on_failed = controller.handle_voice_failed
    ask(controller)
    wait_until(lambda: services.held_at == 0)
    clock.now = ACT_BY_SECONDS + 0.1
    wait_until(lambda: notices)
    clock.now = ACT_BY_SECONDS + 0.2 + HOLDING_ANSWER_SECONDS
    wait_until(lambda: len(notices) == 2)
    assert notices[-1] == TOO_SLOW_LINE and controller.state is CompanionState.IDLE
    assert len(controller.history) == 0


def test_the_voice_after_the_holding_line_gets_only_3_s(qt_app, runner):
    from clicky.controller import ACT_BY_SECONDS, HOLDING_LINE, HOLDING_VOICE_SECONDS

    assert HOLDING_VOICE_SECONDS == 3.0
    services = StagedStreamServices([("One two",), (" three. ", '<scene name="a">'), ("{}</scene>",)], speech_gate=True)
    controller, player, clock, notices, plans = say_holding_line(runner, services)
    wait_until(lambda: player.spoken_texts)
    runner.call_soon(services.gates[0].set)  # the whole spoken part arrives: its voice is asked for
    wait_until(lambda: services.spoken)
    clock.now = ACT_BY_SECONDS + 0.1 + HOLDING_VOICE_SECONDS - 0.5
    time.sleep(0.3)
    QCoreApplication.processEvents()
    assert plans == []
    clock.now = ACT_BY_SECONDS + 0.2 + HOLDING_VOICE_SECONDS
    wait_until(lambda: plans)
    assert plans[0].spoken_text == "One two three." and player.played == []
    assert player.spoken_texts == [HOLDING_LINE, "One two three."]
    runner.call_soon(services.speech_release.set)
    runner.call_soon(services.gates[1].set)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert player.played == []


def test_first_sound_is_logged_when_the_player_really_starts(qt_app, runner, caplog):
    import re

    caplog.set_level("INFO", logger="clicky.controller")
    services = StagedStreamServices([('hi [ANIMATE:a] there <scene name="a">',), (LATE_SCENE_JSON, "</scene>")])
    controller, player, clock, _, plans = clocked_controller(runner, services)
    ask(controller)
    clock.now = 2.0
    wait_until(lambda: player.played)
    clock.now = 2.4
    controller.handle_playback_started()
    clock.now = 5.0
    runner.call_soon(services.gates[0].set)
    pattern = re.compile(
        r"^answer timing: spoken part (\d+\.\d) s, audio (\d+\.\d) s, playback requested (\d+\.\d) s, "
        r"first sound (\d+\.\d) s, reply complete (\d+\.\d) s$"
    )

    def timing_lines():
        return [match for record in caplog.records if (match := pattern.match(record.getMessage()))]

    wait_until(timing_lines)
    assert [float(value) for value in timing_lines()[0].groups()[2:]] == [2.0, 2.4, 5.0]


def test_first_sound_after_the_reply_completed_is_still_logged(qt_app, runner, caplog):
    caplog.set_level("INFO", logger="clicky.controller")
    services = FakeServices()
    controller, player, clock, _, plans = clocked_controller(runner, services)
    ask(controller)
    clock.now = 1.0
    wait_until(lambda: player.played)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert not [r for r in caplog.records if r.getMessage().startswith("answer timing")]  # waits for the sound
    clock.now = 1.5
    controller.handle_playback_started()
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("answer timing")]
    assert len(lines) == 1 and "first sound 1.5 s" in lines[0]


def test_the_holding_line_starting_is_not_the_first_sound(qt_app, runner, caplog):
    caplog.set_level("INFO", logger="clicky.controller")
    services = StagedStreamServices([("One two",), (" three.",)])
    controller, player, clock, _, plans = say_holding_line(runner, services)
    wait_until(lambda: player.spoken_texts)
    controller.handle_playback_started()  # the holding line started
    runner.call_soon(services.gates[0].set)
    wait_until(lambda: player.played)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    assert not [r for r in caplog.records if r.getMessage().startswith("answer timing")]


def test_last_sentence_end_ignores_full_stops_inside_tags():
    from clicky.controller import last_sentence_end

    assert last_sentence_end("One. Two three") == 4
    assert last_sentence_end("One two") == 0
    assert last_sentence_end("Is it? Yes!") == 11
    assert last_sentence_end("costs 1.5 dollars") == 0
    assert last_sentence_end("see [CARD:step one. then two") == 0
    assert last_sentence_end("see [CARD:a. b] now. and") == 20


def ends_as_text(text):
    from clicky.controller import sentence_ends

    return [text[:end] for end in sentence_ends(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("pick one, e.g. this one. done.", ["pick one, e.g. this one.", "pick one, e.g. this one. done."]),
        ("the root, i.e. the top. ok", ["the root, i.e. the top."]),
        ("ask Mr. Smith or Dr. Jones now. ok", ["ask Mr. Smith or Dr. Jones now."]),
        ("cats vs. dogs. ok", ["cats vs. dogs."]),
        ("apples, pears etc. are fruit. ok", ["apples, pears etc. are fruit."]),
        ("apples, pears etc.", ["apples, pears etc."]),  # at the very end it does end the sentence
        ("steps: 1. open it. 2. close it.", ["steps: 1. open it.", "steps: 1. open it. 2. close it."]),
        ("1. first thing. ok", ["1. first thing."]),
        ("the answer is 42. then more", ["the answer is 42."]),  # a number ending a sentence still ends it
        ("costs 1.5 dollars. ok", ["costs 1.5 dollars."]),
    ],
)
def test_sentence_ends_skip_abbreviations_and_list_numbers(text, expected):
    assert ends_as_text(text) == expected


def test_a_cut_keeps_the_visual_tags_right_after_the_last_sentence():
    from clicky.controller import cut_point

    text = "One. [NOTE:a] [RING:b]\nTwo three"
    assert text[: cut_point(text)] == "One. [NOTE:a] [RING:b]"
    assert "One. [NOTE:a] [RI"[: cut_point("One. [NOTE:a] [RI")] == "One. [NOTE:a]"  # an unfinished tag is left out
    assert cut_point("One. Two [NOTE:x]") == 4  # tags after the next spoken word belong to the cut part
    assert cut_point("no sentence [NOTE:x]") == 0


def test_cut_answer_shows_the_visuals_placed_after_its_last_sentence(qt_app, runner):
    services = WaitingGatedServices(reply_chunks=("One. [NOTE:remember this] Two three",), late_chunks=(" four.",))
    controller, player, clock, _, plans = clocked_controller(runner, services)
    from clicky.controller import ACT_BY_SECONDS

    ask(controller)
    wait_until(lambda: services.holding)
    clock.now = ACT_BY_SECONDS + 0.1
    wait_until(lambda: plans)
    assert plans[0].spoken_text == "One."
    assert [event.kind for event in plans[0].events] == ["note"]
    runner.call_soon(services.release.set)
    wait_until(lambda: runner.in_flight_count == 0)
    QCoreApplication.processEvents()
    controller.handle_playback_finished()
    assert "[NOTE:remember this]" in controller.history.as_messages()[-1]["content"]


# ---------- Kokoro speaks sentence by sentence ----------

THREE_SENTENCES = (
    "the first sentence is long enough to stand alone. ",
    "the second sentence is quite a bit longer than that one. ",
    "the third sentence also has plenty of words in it.",
)


class SentenceServices(FakeServices):
    """A local voice (like Kokoro): the controller asks for one sentence at a time. Clips listed in `gated` wait for
    `gate`; clips listed in `failing` raise."""

    speaks_in_sentences = True

    def __init__(self, gated=(), failing=(), **kwargs) -> None:
        kwargs.setdefault("reply_chunks", THREE_SENTENCES)
        super().__init__(**kwargs)
        self.gated = gated
        self.failing = failing
        self.gate = asyncio.Event()

    async def fetch_speech(self, text):
        self.spoken.append(text)
        if len(self.spoken) - 1 in self.gated:
            await self.gate.wait()
        if len(self.spoken) - 1 in self.failing:
            raise RuntimeError("kokoro failed")
        return f"wav:{text}".encode()


class ClipPlayer(SpeakingPlayer):
    """Like VoiceOutput's sentence-by-sentence interface."""

    def __init__(self) -> None:
        super().__init__()
        self.clip_lengths: list[int] = []
        self.appended: list[bytes] = []
        self.appended_texts: list[str] = []

    def play_clips(self, first: bytes, clip_text_lengths: list[int]) -> None:
        self.played.append(first)
        self.clip_lengths = list(clip_text_lengths)

    def append_clip(self, audio: bytes) -> None:
        self.appended.append(audio)

    def append_text(self, text: str) -> None:
        self.appended_texts.append(text)


def test_speech_clips_split_at_sentences_and_merge_short_ones():
    from clicky.controller import speech_clips

    text = "Hi. costs 1.5 dollars here, which is quite a lot really. Ok. then a last long sentence to finish this."
    clips = speech_clips(text)
    assert "".join(clips) == text  # every character is in exactly one clip, so the lengths add up
    assert [clip.strip() for clip in clips] == [
        "Hi. costs 1.5 dollars here, which is quite a lot really.",  # a very short first sentence takes the next
        "Ok.",  # clip 2 is the next single sentence, never merged: it is made while clip 1 plays
        "then a last long sentence to finish this.",
    ]
    assert speech_clips("no full stop") == ["no full stop"]


LONG_FIRST = "A long enough first sentence to stand on its own. "


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A first sentence of 40+ characters is clip 1 alone; clip 2 is one sentence even when short.
        (
            LONG_FIRST + "Ok. Yes. and a final long sentence that ends it all.",
            [LONG_FIRST.strip(), "Ok.", "Yes. and a final long sentence that ends it all."],
        ),
        # A short first sentence stays alone when taking the next would pass 160 characters.
        ("Hi. " + "x" * 170 + ".", ["Hi.", "x" * 170 + "."]),
        # From clip 3 on, a short last sentence joins the clip before it ...
        (
            LONG_FIRST + "second one. a third sentence that is long enough here. ok.",
            [LONG_FIRST.strip(), "second one.", "a third sentence that is long enough here. ok."],
        ),
        # ... but never joins clip 2.
        (LONG_FIRST + "second one. ok.", [LONG_FIRST.strip(), "second one.", "ok."]),
        ("Short. Two.", ["Short. Two."]),
    ],
)
def test_speech_clip_lengths_follow_the_rule(text, expected):
    from clicky.controller import MAX_FIRST_CLIP_CHARS, MIN_CLIP_CHARS, speech_clips

    assert (MIN_CLIP_CHARS, MAX_FIRST_CLIP_CHARS) == (40, 160)
    clips = speech_clips(text)
    assert "".join(clips) == text
    assert [clip.strip() for clip in clips] == expected


def test_kokoro_answers_are_spoken_sentence_by_sentence(qt_app, runner):
    services = SentenceServices()
    player = ClipPlayer()
    controller, player, clock, _, plans = clocked_controller(runner, services, player=player)
    ask(controller)
    wait_until(lambda: len(player.appended) == 2)
    spoken_text = plans[0].spoken_text
    assert services.spoken == [sentence.strip() for sentence in THREE_SENTENCES]
    assert player.played == [b"wav:the first sentence is long enough to stand alone."]
    assert sum(player.clip_lengths) == len(spoken_text) and len(player.clip_lengths) == 3
    assert player.appended == [f"wav:{sentence.strip()}".encode() for sentence in THREE_SENTENCES[1:]]
    assert controller.state is CompanionState.RESPONDING
    controller.handle_playback_finished()
    assert len(controller.history) == 1


def test_the_deadline_waits_only_for_the_first_clip(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    services = SentenceServices(gated=(1,))
    player = ClipPlayer()
    controller, player, clock, _, plans = clocked_controller(runner, services, player=player)
    ask(controller)
    wait_until(lambda: player.played)
    clock.now = ANSWER_DEADLINE_SECONDS + 5  # the second clip is still being made: that's fine, speech has started
    time.sleep(0.3)
    QCoreApplication.processEvents()
    assert player.spoken_texts == [] and player.appended == []
    runner.call_soon(services.gate.set)
    wait_until(lambda: len(player.appended) == 2)
    assert player.spoken_texts == []


def test_interrupting_stops_making_more_clips(qt_app, runner):
    services = SentenceServices(gated=(1,))
    player = ClipPlayer()
    controller, player, clock, _, _ = clocked_controller(runner, services, player=player)
    ask(controller)
    wait_until(lambda: len(services.spoken) == 2)  # the second clip is being made
    assert controller.stop_speaking() is True  # Esc
    runner.call_soon(services.gate.set)
    wait_until(lambda: runner.in_flight_count == 0)
    time.sleep(0.05)
    QCoreApplication.processEvents()
    assert len(services.spoken) == 2  # the third sentence was never made
    assert player.appended == []  # and nothing made after the interrupt is played


def test_a_later_clip_that_fails_hands_the_rest_to_the_windows_voice(qt_app, runner):
    services = SentenceServices(failing=(1,))
    player = ClipPlayer()
    controller, player, clock, _, _ = clocked_controller(runner, services, player=player)
    ask(controller)
    wait_until(lambda: player.appended_texts)
    assert player.appended == []
    assert player.appended_texts == [" ".join(sentence.strip() for sentence in THREE_SENTENCES[1:])]
    assert len(services.spoken) == 2  # no more clips are made once the Windows voice has the rest


def test_without_a_clip_player_the_whole_answer_is_one_clip(qt_app, runner):
    services = SentenceServices()
    controller, player, clock, _, _ = clocked_controller(runner, services)  # SpeakingPlayer: no play_clips
    ask(controller)
    wait_until(lambda: player.played)
    assert len(services.spoken) == 1 and len(player.played) == 1


def test_spoken_part_ends_at_the_first_copy_block(qt_app, runner):
    services = FakeServices(reply_chunks=("click save. ", '<copy label="x" how="run">git status</copy>'))
    controller, player, _, recorded = make_controller(runner, services)
    controller.ask_typed("hi")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert services.spoken == ["click save."]
    assert not any("<copy" in text for text in recorded["replies"])


# ---------- guided tasks: task state, turn context, step commands, actions, read and ask ----------


def user_text(services, index=0):
    return services.request_bodies[index]["messages"][-1]["content"][-1]["text"]


def settle(runner):
    """Let the interaction coroutine finish and deliver every queued signal."""
    wait_until(lambda: runner.in_flight_count == 0)
    for _ in range(20):
        QCoreApplication.processEvents()
        time.sleep(0.005)


def test_task_context_goes_in_the_user_message_not_history(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    controller.task = TaskState("set up git", ("check git", "set name"), 1, check="no error")
    controller.ask_typed("done")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert user_text(services).startswith("done\n\n(clicky's note, not said by the user) task in progress: set up git")
    assert services.request_bodies[0]["system"].startswith(COMPANION_SYSTEM_PROMPT)
    controller.handle_playback_finished()
    assert controller.history.as_messages()[0]["content"] == "done"


def test_without_a_task_the_user_message_has_no_task_note(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    controller.ask_typed("hello")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    text = user_text(services)
    assert text.startswith("hello")
    assert "task in progress" not in text  # (an unclear question still gets the drawing skill, see skills.py)


def test_openai_requests_carry_the_task_context_too(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    controller.set_model("gpt-6.1-terra")
    controller.task = TaskState("g", ("a", "b"), 0)
    controller.ask_typed("done")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert user_text(services) == "done\n\n" + task_context_text(controller.task)


def test_spoken_question_carries_the_task_context(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    controller.task = TaskState("set up git", ("check git", "set name"), 0, check="a version number")
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    text = user_text(services)
    assert text.startswith("where's the save button\n\n")
    assert text.endswith(task_context_text(controller.task))
    controller.handle_playback_finished()
    assert controller.history.as_messages()[0]["content"] == "where's the save button"


def test_reply_task_tags_update_the_task(qt_app, runner):
    services = FakeServices(reply_chunks=("open settings. [TASK:g] [PLAN:a; b] [CURRENT:1] [CHECK:c]",))
    controller, *_ = make_controller(runner, services)
    changes = []
    controller.task_changed.connect(changes.append)
    controller.ask_typed("help me")
    wait_until(lambda: changes)
    assert changes[-1] == TaskState("g", ("a", "b"), 0, "c") == controller.task


def test_a_reply_without_task_tags_leaves_the_task_alone(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    task = TaskState("g", ("a", "b"), 1)
    controller.task = task
    changes = []
    controller.task_changed.connect(changes.append)
    controller.ask_typed("hi")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    settle(runner)
    assert changes == [] and controller.task == task


def test_back_is_applied_before_the_turn(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    controller.task = TaskState("g", ("a", "b", "c"), 2)
    changes = []
    controller.task_changed.connect(changes.append)
    controller.handle_step_command("back")
    assert changes == [TaskState("g", ("a", "b", "c"), 1)]  # emitted before the turn starts
    wait_until(lambda: services.request_bodies)
    assert controller.task.current == 1
    assert "go back a step" in user_text(services) and "2. b (current" in user_text(services)


def test_done_and_repeat_change_nothing_locally(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    task = TaskState("g", ("a", "b"), 0, check="c")
    controller.task = task
    changes = []
    controller.task_changed.connect(changes.append)
    controller.handle_step_command("done")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    controller.handle_playback_finished()
    controller.handle_step_command("repeat")
    wait_until(lambda: len(services.request_bodies) == 2)
    assert user_text(services, 0).startswith("done\n\n")
    assert user_text(services, 1).startswith("say that step again\n\n")
    assert changes == [] and controller.task == task


def test_step_commands_need_a_task(qt_app, runner):
    services = FakeServices()
    controller, *_ = make_controller(runner, services)
    controller.handle_step_command("done")
    QCoreApplication.processEvents()
    assert controller.state is CompanionState.IDLE
    assert services.request_bodies == []


def test_step_commands_are_ignored_once_the_task_is_finished_or_unknown(qt_app, runner):
    services = FakeServices()
    controller, *_ = make_controller(runner, services)
    controller.task = TaskState("g", ("a", "b"), 2, finished=True, finished_text="all set")
    for kind in ("done", "repeat", "back"):
        controller.handle_step_command(kind)
    controller.task = TaskState("g", ("a", "b"), 0)
    controller.handle_step_command("skip")
    QCoreApplication.processEvents()
    assert controller.state is CompanionState.IDLE
    assert services.request_bodies == []


def test_actions_arrive_after_the_reply(qt_app, runner):
    services = FakeServices(reply_chunks=("run it. ", '<copy label="status" how="run">git status</copy>'))
    controller, *_ = make_controller(runner, services)
    batches = []
    controller.actions_ready.connect(batches.append)
    controller.ask_typed("how")
    wait_until(lambda: batches)
    assert batches[0] == (Action("copy", "status", "git status", "run"),)


def test_a_reply_without_actions_sends_none(qt_app, runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    batches = []
    controller.actions_ready.connect(batches.append)
    controller.ask_typed("hi")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    settle(runner)
    assert batches == []


def test_interrupted_reply_shows_no_actions_and_keeps_the_task(qt_app, runner):
    services = GatedStreamServices(
        reply_chunks=("open the display settings. ",),
        late_chunks=("then check it. [CURRENT:2] [OPEN:display|ms-settings:display]",),
    )
    controller, *_ = make_controller(runner, services)
    task = TaskState("g", ("a", "b"), 0)
    controller.task = task
    batches, changes = [], []
    controller.actions_ready.connect(batches.append)
    controller.task_changed.connect(changes.append)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: services.request_bodies and controller.state is CompanionState.PROCESSING)
    assert controller.stop_speaking() is True  # Esc before the reply finished streaming
    runner.call_soon(services.release.set)
    settle(runner)
    assert batches == [] and changes == []
    assert controller.task == task


def test_actions_still_streaming_when_the_voice_is_cut_off_never_appear(qt_app, runner):
    services = GatedStreamServices(
        reply_chunks=("run it. ", '<copy label="status" how="run">git'), late_chunks=(" status</copy>",)
    )
    controller, *_ = make_controller(runner, services)
    batches = []
    controller.actions_ready.connect(batches.append)
    controller.ask_typed("how")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)  # speaking while the copy block streams
    controller.stop_speaking()
    runner.call_soon(services.release.set)
    settle(runner)
    assert batches == []


def test_actions_queued_by_a_replaced_turn_are_dropped(qt_app, runner):
    # The stream can finish and queue its text just before Esc cancels it: the generation check drops it.
    controller, *_ = make_controller(runner, FakeServices())
    batches = []
    controller.actions_ready.connect(batches.append)
    stale_generation = controller._generation
    controller.ask_typed("newer question")
    controller._reply_text_complete.emit(stale_generation, '<copy label="s" how="run">git status</copy>')
    QCoreApplication.processEvents()
    assert batches == []


def test_task_tags_after_a_deadline_cut_are_lost_with_the_cut(qt_app, runner):
    from clicky.controller import ANSWER_DEADLINE_SECONDS

    services = WaitingGatedServices(reply_chunks=("One. Two [CURRENT:2] three",), late_chunks=(" four.",))
    controller, player, clock, _, plans = clocked_controller(runner, services)
    task = TaskState("g", ("a", "b"), 0)
    controller.task = task
    changes = []
    controller.task_changed.connect(changes.append)
    ask(controller)
    wait_until(lambda: services.holding)
    clock.now = ANSWER_DEADLINE_SECONDS + 0.1
    wait_until(lambda: plans)
    assert plans[0].spoken_text == "One."
    runner.call_soon(services.release.set)
    wait_until(lambda: services.finished)
    settle(runner)
    assert changes == [] and controller.task == task


def test_read_and_ask_sends_the_report_and_remembers_a_summary(qt_app, runner, tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"a": 1,}')
    services = FakeServices(reply_chunks=("line one has a trailing comma.",))
    controller, _, _, recorded = make_controller(runner, services)
    controller.read_and_ask(str(path))
    assert controller.state is CompanionState.PROCESSING
    assert f"reading {path}…" in recorded["transcripts"]
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    text = user_text(services)
    assert text.startswith(f"(you asked to read {path})") and "JSON error at line 1" in text
    body = services.request_bodies[0]
    assert body["system"].startswith(COMPANION_SYSTEM_PROMPT)
    assert len([block for block in body["messages"][-1]["content"] if block["type"] == "image"]) == 2
    controller.handle_playback_finished()
    remembered = controller.history.as_messages()[0]["content"]
    assert remembered.startswith(f"(read {path}:") and "trailing" not in remembered


def test_read_and_ask_puts_the_task_note_after_the_report(qt_app, runner, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello there\n")
    services = FakeServices(reply_chunks=("ok.",))
    controller, *_ = make_controller(runner, services)
    controller.task = TaskState("g", ("a", "b"), 0)
    controller.read_and_ask(str(path))
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    text = user_text(services)
    assert text.index("hello there") < text.index("(clicky's note, not said by the user)")
    assert task_context_text(controller.task) in text


def test_read_and_ask_failure_goes_idle_with_a_notice(qt_app, runner, monkeypatch):
    def broken_read(path_text):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("clicky.controller.read_for_model", broken_read)
    services = FakeServices()
    controller, _, _, recorded = make_controller(runner, services)
    controller.read_and_ask("C:/x.txt")
    wait_until(lambda: recorded["notices"])
    assert controller.state is CompanionState.IDLE
    assert "disk on fire" in recorded["notices"][-1]
    assert services.request_bodies == []


def test_forget_ends_the_task(qt_app, runner):
    controller, *_ = make_controller(runner, FakeServices())
    controller.task = TaskState("g", ("a", "b"), 0)
    changes = []
    controller.task_changed.connect(changes.append)
    controller.forget()
    assert controller.task is None and changes == [None]
    controller.end_task()  # nothing left to end: no second signal
    assert changes == [None]


def test_a_spoken_goal_is_handled_locally_without_asking_the_model(qt_app, runner):
    services = FakeServices(transcript="My goal is to finish the PR review.")
    controller, player, microphones, recorded = make_controller(runner, services)
    goals = []
    controller.goal_command.connect(goals.append)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()

    wait_until(lambda: goals)
    assert (goals[0].kind, goals[0].text) == ("set", "finish the PR review")
    wait_until(lambda: controller.state is CompanionState.IDLE)
    assert services.request_bodies == []  # no model call, no screenshots sent
    assert player.played == []
    assert len(controller.history) == 0


def test_ordinary_speech_still_goes_to_the_model(qt_app, runner):
    services = FakeServices(transcript="what is my goal in life?")
    controller, player, microphones, recorded = make_controller(runner, services)
    goals = []
    controller.goal_command.connect(goals.append)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()

    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert goals == []
    assert len(services.request_bodies) == 1


def _last_text(body):
    return body["messages"][-1]["content"][-1]["text"]


def test_an_explanation_question_carries_the_drawing_skill_but_history_stays_clean(qt_app, runner):
    services = FakeServices(transcript="Explain how bubble sort works.")
    controller, player, microphones, recorded = make_controller(runner, services)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    controller.handle_playback_finished()

    body = services.request_bodies[0]
    assert body["system"].startswith(COMPANION_SYSTEM_PROMPT)  # fixed prefix first, so the API can cache it
    assert "[ANIMATE:name]" in body["system"]
    assert _last_text(body) == "Explain how bubble sort works."
    assert "[ANIMATE:name]" not in str(controller.history.as_messages())  # never stored


def test_a_quick_question_carries_no_skills(qt_app, runner):
    services = FakeServices(transcript="where's the save button")
    controller, player, microphones, recorded = make_controller(runner, services)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)

    assert _last_text(services.request_bodies[0]) == "where's the save button"


def test_a_job_question_carries_the_doing_skill(qt_app, runner):
    services = FakeServices(transcript="Help me set up git for a new project.")
    controller, player, microphones, recorded = make_controller(runner, services)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)

    system = services.request_bodies[0]["system"]
    assert "[TASK:short goal]" in system and "<copy label=" in system


def test_a_spoken_personal_command_is_handled_locally_without_asking_the_model(qt_app, runner):
    services = FakeServices(transcript="Remember that I use Python 3.13.")
    controller, player, microphones, recorded = make_controller(runner, services)
    commands = []
    controller.personal_command.connect(commands.append)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()

    wait_until(lambda: commands)
    assert (commands[0].kind, commands[0].text) == ("remember", "I use Python 3.13")
    wait_until(lambda: controller.state is CompanionState.IDLE)
    assert services.request_bodies == [] and len(controller.history) == 0


def test_about_text_goes_in_the_system_area_between_the_prompt_and_the_skills(qt_app, runner):
    services = FakeServices(transcript="Explain how bubble sort works.")
    controller, player, microphones, recorded = make_controller(runner, services)
    controller.about_text = "about the user (test): call them Yoshi."

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)

    system = services.request_bodies[0]["system"]
    assert system.startswith(COMPANION_SYSTEM_PROMPT)
    assert system.index("call them Yoshi") < system.index("[ANIMATE:name]")  # persona first, then the drawing skill
    assert "call them Yoshi" not in _last_text(services.request_bodies[0])
    assert "call them Yoshi" not in str(controller.history.as_messages())


def test_no_about_text_leaves_the_system_prompt_alone(qt_app, runner):
    services = FakeServices(transcript="where's the save button")
    controller, player, microphones, recorded = make_controller(runner, services)

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)

    assert services.request_bodies[0]["system"] == COMPANION_SYSTEM_PROMPT


def test_build_visual_plan_snaps_points_but_not_boxes():
    from clicky.controller import build_visual_plan

    calls = []

    def snap(geometry, x, y):
        calls.append((geometry, x, y))
        return x + 7, y + 3

    reply = "press it [POINT:640,360:save button] then [UNDERLINE:0,0,100,50] and finish [POINT:1280,720:done button]"
    _, legacy, events = build_visual_plan(reply, [PRIMARY], snap=snap)
    points = [event for event in events if event.kind == "point"]
    assert len(calls) == 2 and all(call[0] == PRIMARY.geometry for call in calls)
    assert points[0].point == (1024 + 7, 576 + 3)  # 640,360 in a 1600x900 image on a 2560x1440 screen
    assert (legacy.global_x, legacy.global_y) == (2048 + 7, 1152 + 3)  # the last tag is the legacy point
    underline = next(event for event in events if event.kind == "underline")
    assert underline.box == (0, 0, 160, 80)  # boxes are never snapped


def test_build_visual_plan_without_snap_is_unchanged():
    from clicky.controller import build_visual_plan

    _, _, events = build_visual_plan("press it [POINT:640,360:save button] ok", [PRIMARY])
    assert [event.point for event in events if event.kind == "point"] == [(1024, 576)]


def test_a_quick_command_is_done_locally_without_a_screenshot_or_the_model(qt_app, runner):
    services = FakeServices(transcript="Set a timer for 5 minutes.")
    controller, player, microphones, recorded = make_controller(runner, services)
    seen = []
    controller.quick_handler = lambda command: seen.append(command) or True

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()

    wait_until(lambda: seen)
    wait_until(lambda: controller.state is CompanionState.IDLE)
    assert (seen[0].kind, seen[0].seconds) == ("timer", 300)
    assert services.request_bodies == [] and len(controller.history) == 0


def test_an_unhandled_quick_command_goes_on_to_the_model(qt_app, runner):
    services = FakeServices(transcript="Open source licenses")
    controller, player, microphones, recorded = make_controller(runner, services)
    controller.quick_handler = lambda command: False  # not an app or a site Clicky knows

    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()

    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert len(services.request_bodies) == 1


def test_a_failing_quick_handler_falls_back_to_the_model(qt_app, runner):
    services = FakeServices(transcript="Open notepad")
    controller, player, microphones, recorded = make_controller(runner, services)

    def broken(command):
        raise RuntimeError("scan failed")

    controller.quick_handler = broken
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert len(services.request_bodies) == 1


def test_without_a_quick_handler_commands_still_reach_the_model(qt_app, runner):
    services = FakeServices(transcript="Set a timer for 5 minutes.")
    controller, player, microphones, recorded = make_controller(runner, services)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert len(services.request_bodies) == 1


def test_do_tags_arrive_after_a_finished_reply(qt_app, runner):
    from clicky.do_tags import DoAction

    services = FakeServices(reply_chunks=("opening it. ", "[DO:app:Notepad]"))
    controller, *_ = make_controller(runner, services)
    batches = []
    controller.do_requested.connect(batches.append)
    controller.ask_typed("open notepad and help me write")
    wait_until(lambda: batches)
    assert batches[0] == (DoAction("app", "Notepad"),)


def test_an_interrupted_reply_never_runs_its_do_tags(qt_app, runner):
    services = GatedStreamServices(reply_chunks=("opening it. ",), late_chunks=("[DO:app:Notepad]",))
    controller, *_ = make_controller(runner, services)
    batches = []
    controller.do_requested.connect(batches.append)
    controller.handle_push_to_talk_pressed()
    controller.handle_push_to_talk_released()
    wait_until(lambda: services.request_bodies and controller.state is CompanionState.PROCESSING)
    assert controller.stop_speaking() is True
    runner.call_soon(services.release.set)
    settle(runner)
    assert batches == []


def test_an_edit_block_arrives_as_a_request_and_is_not_spoken(qt_app, runner):
    from clicky.edit_tags import EditRequest

    services = FakeServices(reply_chunks=("here is the fix. ", '<edit path="C:\\work\\a.txt">new\n</edit>'))
    controller, player, *_ = make_controller(runner, services)
    requests = []
    controller.edit_requested.connect(requests.append)
    controller.ask_typed("fix a.txt")
    wait_until(lambda: requests)
    assert requests[0] == EditRequest("edit", "C:\\work\\a.txt", "new\n")
    assert all("new" not in str(spoken) for spoken in getattr(player, "spoken", []))


def test_a_daily_voice_limit_stops_asking_elevenlabs_for_the_rest_of_the_run():
    from clicky.controller import DAILY_LIMIT_CODE, QUOTA_EXCEEDED_CODE

    assert DAILY_LIMIT_CODE == "daily_limit" and QUOTA_EXCEEDED_CODE == "quota_exceeded"
