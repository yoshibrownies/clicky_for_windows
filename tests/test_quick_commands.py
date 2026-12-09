import pytest

from clicky.quick_commands import QuickCommand, parse_duration, parse_quick_command


@pytest.mark.parametrize(
    ("spoken", "seconds"),
    [
        ("5 minutes", 300),
        ("1 minute", 60),
        ("90 seconds", 90),
        ("2 hours", 7200),
        ("an hour", 3600),
        ("a minute", 60),
        ("half an hour", 1800),
        ("ten minutes", 600),
        ("twenty minutes", 1200),
        ("1 hour 30 minutes", 5400),
        ("1.5 hours", 5400),
    ],
)
def test_durations(spoken, seconds):
    assert parse_duration(spoken) == seconds


@pytest.mark.parametrize("spoken", ["", "soon", "0 minutes", "-5 minutes", "100 hours", "5 parsecs", "minutes"])
def test_bad_durations_are_refused(spoken):
    assert parse_duration(spoken) is None


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("Open Notepad.", QuickCommand("open", "Notepad")),
        ("open the calculator", QuickCommand("open", "calculator")),
        ("launch Spotify", QuickCommand("open", "Spotify")),
        ("hey, open YouTube", QuickCommand("open", "YouTube")),
        ("Set a timer for 5 minutes.", QuickCommand("timer", "", 300)),
        ("set a timer for 10 minutes for the pasta", QuickCommand("timer", "the pasta", 600)),
        ("start a timer for half an hour", QuickCommand("timer", "", 1800)),
        ("timer for 20 minutes", QuickCommand("timer", "", 1200)),
        ("set a 25 minute timer", QuickCommand("timer", "", 1500)),
        ("Stop the timer", QuickCommand("stop_timer")),
        ("cancel my timers", QuickCommand("stop_timer")),
        ("Remind me in 10 minutes to stretch", QuickCommand("remind_in", "stretch", 600)),
        ("remind me in an hour to call Sam.", QuickCommand("remind_in", "call Sam", 3600)),
    ],
)
def test_quick_commands_are_recognised(spoken, expected):
    assert parse_quick_command(spoken) == expected


@pytest.mark.parametrize(
    "spoken",
    [
        "open source licenses explained and compared",  # too long and not a command
        "how do I open a file in python?",
        "open the file and then delete it",
        "what is a timer",
        "set a timer",  # no duration
        "set a timer for soon",
        "remind me in 10 minutes",  # nothing to remind
        "remind me to work on the PR review",  # the goal command's grammar, not ours
        "open",
        "can you open notepad?",
        "stop",
        "",
    ],
)
def test_everything_else_goes_on_to_the_model(spoken):
    assert parse_quick_command(spoken) is None


def test_open_target_is_cleaned_and_bounded():
    assert parse_quick_command("open " + "a" * 80) is None
    assert parse_quick_command('open "C:\\Windows\\System32\\cmd.exe"') is None  # paths aren't app names
    assert parse_quick_command("open https://evil.example") is None  # links go through the panel's rules


@pytest.mark.parametrize(
    "spoken, kind",
    [
        ("Yes, apply it.", "apply_edit"),
        ("apply it", "apply_edit"),
        ("Apply the change", "apply_edit"),
        ("yes apply that change", "apply_edit"),
        ("cancel the change", "cancel_edit"),
        ("don't apply it", "cancel_edit"),
        ("undo that edit", "undo_edit"),
        ("undo the last change", "undo_edit"),
    ],
)
def test_spoken_replies_to_a_file_change(spoken, kind):
    assert parse_quick_command(spoken) == QuickCommand(kind)


@pytest.mark.parametrize(
    "spoken", ["yes", "okay", "do it", "apply for the job", "undo", "apply it to the roof please now"]
)
def test_a_bare_yes_or_other_talk_is_not_an_apply(spoken):
    assert parse_quick_command(spoken) is None
