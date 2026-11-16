import time

from PySide6.QtCore import QCoreApplication


def wait_until(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError("condition not met in time")


def record(source):
    events = {"started": 0, "progress": [], "finished": 0}
    source.started.connect(lambda: events.__setitem__("started", events["started"] + 1))
    source.progress.connect(events["progress"].append)
    source.finished.connect(lambda: events.__setitem__("finished", events["finished"] + 1))
    return events


def test_system_voice_speaks_and_reports_progress_to_the_end(qt_app):
    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock")
    events = record(voice)
    voice.speak("one two three")
    wait_until(lambda: events["finished"])
    QCoreApplication.processEvents()
    assert events["started"] == 1 and events["finished"] == 1
    assert events["progress"] == sorted(events["progress"]) and events["progress"][-1] == 1.0
    assert not voice.is_playing


def test_stopping_the_system_voice_finishes_once(qt_app):
    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock")
    events = record(voice)
    voice.speak("a fairly long sentence that takes a moment to say out loud")
    voice.stop()
    wait_until(lambda: True)
    time.sleep(0.2)
    QCoreApplication.processEvents()
    assert events["finished"] == 1 and not voice.is_playing


def test_stop_without_speaking_is_safe(qt_app):
    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock")
    events = record(voice)
    voice.stop()
    assert events["finished"] == 0


def test_voice_output_routes_text_to_the_system_voice_and_stops_it(qt_app):
    from clicky.playback import SpeechPlayer
    from clicky.system_voice import SystemVoice, VoiceOutput

    output = VoiceOutput(SpeechPlayer(), SystemVoice(engine="mock"))
    events = record(output)
    output.speak_text("hello there")
    assert output.is_playing
    output.stop()
    QCoreApplication.processEvents()
    assert events["finished"] == 1 and not output.is_playing


def record_failures(source):
    failures = []
    source.failed.connect(failures.append)
    return failures


def test_a_voice_already_in_an_error_state_fails_at_once(qt_app):
    from PySide6.QtTextToSpeech import QTextToSpeech

    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock")
    events, failures = record(voice), record_failures(voice)
    voice._speech.state = lambda: QTextToSpeech.State.Error  # say() would change nothing, so nothing would report
    voice.speak("hello")
    assert failures and not voice.is_playing and events["finished"] == 1


def test_a_voice_that_never_starts_gives_up_after_the_timeout(qt_app):
    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock", start_timeout_ms=100)
    events, failures = record(voice), record_failures(voice)
    voice._speech.say = lambda text: None  # the engine silently does nothing
    voice.speak("hello")
    wait_until(lambda: failures, timeout=2.0)
    assert events["finished"] == 1 and not voice.is_playing


def test_an_error_while_speaking_fails_then_finishes_once(qt_app):
    from PySide6.QtTextToSpeech import QTextToSpeech

    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock")
    order = []
    voice.failed.connect(lambda message: order.append("failed"))
    voice.finished.connect(lambda: order.append("finished"))
    voice.speak("a sentence long enough to still be speaking")
    voice._on_state_changed(QTextToSpeech.State.Error)
    voice.stop()
    assert order == ["failed", "finished"]


def test_voice_output_forwards_failures(qt_app):
    from clicky.playback import SpeechPlayer
    from clicky.system_voice import SystemVoice, VoiceOutput

    voice = SystemVoice(engine="mock")
    output = VoiceOutput(SpeechPlayer(), voice)
    failures = record_failures(output)
    output.speak_text("   ")  # nothing to say
    assert failures


def test_a_timeout_is_reported_as_a_failure_even_if_stopping_reports_ready(qt_app):
    from PySide6.QtTextToSpeech import QTextToSpeech

    from clicky.system_voice import SystemVoice

    voice = SystemVoice(engine="mock", start_timeout_ms=100)
    failures = record_failures(voice)
    events = record(voice)
    voice._speech.say = lambda text: None
    voice._speech.stop = lambda *args: voice._on_state_changed(QTextToSpeech.State.Ready)  # like winrt
    voice.speak("hello")
    wait_until(lambda: events["finished"], timeout=2.0)
    assert failures and events["finished"] == 1


# ---------- sentence by sentence: several clips, one answer ----------


class FakeClipPlayer:
    """Stands in for SpeechPlayer: records play(), emits its signals when the test says so."""

    def __init__(self) -> None:
        from PySide6.QtCore import QObject, Signal

        class Signals(QObject):
            started = Signal()
            progress = Signal(float)
            finished = Signal()

        self._signals = Signals()
        self.started = self._signals.started
        self.progress = self._signals.progress
        self.finished = self._signals.finished
        self.played: list[bytes] = []
        self.is_playing = False

    def play(self, audio: bytes) -> None:
        self.stop()
        self.played.append(audio)
        self.is_playing = True
        self.started.emit()

    def stop(self) -> None:
        if self.is_playing:
            self.is_playing = False
            self.finished.emit()

    def end_clip(self) -> None:
        self.progress.emit(1.0)
        self.stop()


def clip_output():
    from clicky.system_voice import SystemVoice, VoiceOutput

    player = FakeClipPlayer()
    output = VoiceOutput(player, SystemVoice(engine="mock"))
    return output, player, record(output)


def test_clips_play_in_order_as_one_answer(qt_app):
    output, player, events = clip_output()
    output.play_clips(b"one", [10, 30])
    assert player.played == [b"one"] and events["started"] == 1
    player.progress.emit(0.5)
    output.append_clip(b"two")
    player.end_clip()
    wait_until(lambda: player.played == [b"one", b"two"])
    assert events["started"] == 1 and events["finished"] == 0  # the second clip is not a new answer
    player.progress.emit(0.5)
    player.end_clip()
    QCoreApplication.processEvents()
    assert events["finished"] == 1 and not output.is_playing
    progress = events["progress"]
    assert progress == sorted(progress) and progress.count(1.0) == 1 and progress[-1] == 1.0
    assert progress[0] == 0.125 and 0.625 in progress  # weighted by each clip's share of the text


def test_a_clip_not_ready_yet_is_waited_for(qt_app):
    output, player, events = clip_output()
    output.play_clips(b"one", [10, 10])
    player.end_clip()
    QCoreApplication.processEvents()
    assert events["finished"] == 0 and output.is_playing  # still speaking: the next sentence is on its way
    assert events["progress"][-1] == 0.5  # progress holds
    output.append_clip(b"two")
    wait_until(lambda: player.played == [b"one", b"two"])
    player.end_clip()
    QCoreApplication.processEvents()
    assert events["finished"] == 1


def test_stopping_clips_finishes_once_and_drops_the_rest(qt_app):
    output, player, events = clip_output()
    output.play_clips(b"one", [10, 10, 10])
    output.append_clip(b"two")
    output.stop()
    QCoreApplication.processEvents()
    assert events["finished"] == 1 and not output.is_playing
    output.append_clip(b"three")  # a clip made after the interrupt
    wait_until(lambda: True)
    time.sleep(0.05)
    QCoreApplication.processEvents()
    assert player.played == [b"one"] and events["finished"] == 1


def test_stopping_while_waiting_between_clips_finishes_once(qt_app):
    output, player, events = clip_output()
    output.play_clips(b"one", [10, 10])
    player.end_clip()
    QCoreApplication.processEvents()
    output.stop()
    assert events["finished"] == 1 and not output.is_playing


def test_heard_part_at_a_mid_clip_interrupt_is_the_right_text(qt_app):
    from clicky.visuals import heard_part

    text = "the first sentence is here. the second sentence comes after it and is longer."
    first_length = len("the first sentence is here.")
    output, player, events = clip_output()
    output.play_clips(b"one", [first_length, len(text) - first_length])
    output.append_clip(b"two")
    player.end_clip()
    wait_until(lambda: len(player.played) == 2)
    player.progress.emit(0.3)
    output.stop()
    heard = heard_part(text, max(events["progress"]))
    assert heard.startswith("the first sentence is here.") and "longer" not in heard


def test_the_rest_can_be_spoken_by_the_windows_voice(qt_app):
    output, player, events = clip_output()
    output.play_clips(b"one", [10, 10, 10])
    player.end_clip()
    output.append_text("the rest of the answer")  # a later clip couldn't be made
    output.append_clip(b"late")  # ignored: the Windows voice already has the rest
    wait_until(lambda: events["finished"])
    QCoreApplication.processEvents()
    assert player.played == [b"one"] and events["finished"] == 1 and events["started"] == 1
    assert events["progress"] == sorted(events["progress"]) and events["progress"].count(1.0) == 1


def test_if_the_windows_voice_cannot_say_the_rest_the_answer_still_ends(qt_app):
    output, player, events = clip_output()
    failures = record_failures(output)
    output.play_clips(b"one", [10, 10])
    player.end_clip()
    output.append_text("   ")  # nothing the Windows voice can say: it reports only a failure
    wait_until(lambda: events["finished"])
    QCoreApplication.processEvents()
    assert failures and events["finished"] == 1 and not output.is_playing
