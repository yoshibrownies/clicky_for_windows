"""Reminders: spoken goal commands, reading the focus file's priorities, the reminder text and its store."""

from datetime import date

import pytest

from clicky.reminders import (
    MAX_GOAL_CHARS,
    GoalCommand,
    ReminderStore,
    build_reminder,
    parse_goal_command,
    read_focus_file,
)


@pytest.mark.parametrize(
    "spoken, expected",
    [
        ("My goal is to finish the PR review.", "finish the PR review"),
        ("my goal is finish the PR review", "finish the PR review"),
        ("Okay, my focus is the maths homework.", "the maths homework"),
        ("My goal today is to ship the reminders.", "ship the reminders"),
        ("Set my goal to write the essay.", "write the essay"),
        ("Remind me to work on the Hebrew flashcards.", "the Hebrew flashcards"),
        ("Remind me about the dentist call", "the dentist call"),
    ],
)
def test_goal_commands_set_the_goal(spoken, expected):
    assert parse_goal_command(spoken) == GoalCommand("set", expected)


@pytest.mark.parametrize(
    "spoken",
    ["Clear my goal.", "forget my goal", "Stop the reminders", "no more reminders.", "Reset my focus"],
)
def test_goal_commands_clear_the_goal(spoken):
    assert parse_goal_command(spoken) == GoalCommand("clear")


@pytest.mark.parametrize(
    "spoken",
    [
        "What is my goal?",
        "My goal is to understand how transformers work, can you explain them?",
        "How do I set a goal in a spreadsheet",
        "where is the save button",
        "",
        "my goal is",
    ],
)
def test_ordinary_speech_is_not_a_goal_command(spoken):
    assert parse_goal_command(spoken) is None


def test_a_long_goal_is_cut_at_a_word():
    command = parse_goal_command("My goal is to " + "finish the very long task " * 20)
    assert command is not None and command.kind == "set"
    assert len(command.text) <= MAX_GOAL_CHARS
    assert not command.text.endswith(" ")


FOCUS_FILE = """# Current focus
Last reviewed: 2026-11-02 · Read when: prioritising work.

## Priorities (ranked)
1. University Applications
2. **PolyMarket Bot**
3. `Tech Course`

## University applications
1. not a priority
"""


def test_the_focus_file_priorities_and_review_date_are_read(tmp_path):
    path = tmp_path / "current-focus.md"
    path.write_text(FOCUS_FILE, encoding="utf-8")
    reading = read_focus_file(path)
    assert reading is not None
    assert reading.priorities == ("University Applications", "PolyMarket Bot", "Tech Course")
    assert reading.reviewed == date(2026, 11, 2)


def test_a_missing_or_empty_focus_file_reads_as_nothing(tmp_path):
    assert read_focus_file(tmp_path / "nope.md") is None
    (tmp_path / "empty.md").write_text("# nothing here\n", encoding="utf-8")
    assert read_focus_file(tmp_path / "empty.md") is None


def test_the_focus_file_is_read_as_bytes_with_a_bom(tmp_path):
    path = tmp_path / "current-focus.md"
    path.write_bytes(b"\xef\xbb\xbf## Priorities\n1. One\n")
    assert read_focus_file(path).priorities == ("One",)


def focus(priorities=("A", "B", "C"), reviewed=date(2026, 12, 8)):
    from clicky.reminders import FocusReading

    return FocusReading(tuple(priorities), reviewed)


TODAY = date(2026, 12, 9)


def test_goal_source_reminds_the_goal():
    assert build_reminder("goal", "finish the PR review", None, None, TODAY) == "reminder: finish the PR review"


def test_goal_source_adds_the_current_task_step():
    text = build_reminder("goal", "finish the PR review", ("set up ssh", "copy the key"), None, TODAY)
    assert text == "reminder: finish the PR review (now: copy the key)"


def test_goal_source_falls_back_to_a_running_task():
    assert build_reminder("goal", "", ("set up ssh", "copy the key"), None, TODAY) == (
        "reminder: set up ssh (now: copy the key)"
    )


def test_goal_source_with_nothing_to_say_is_silent():
    assert build_reminder("goal", "", None, None, TODAY) is None


def test_focus_file_source_names_the_top_two_priorities():
    assert build_reminder("focus_file", "", None, focus(), TODAY) == "reminder: focus on A, then B"


def test_focus_file_source_flags_an_old_file():
    text = build_reminder("focus_file", "", None, focus(reviewed=date(2026, 11, 2)), TODAY)
    assert text == "reminder: focus on A, then B (focus file is 37 days old)"


def test_focus_file_source_without_a_file_is_silent():
    assert build_reminder("focus_file", "my goal", None, None, TODAY) is None


def test_off_is_silent():
    assert build_reminder("off", "my goal", ("a", "b"), focus(), TODAY) is None


def test_store_round_trips_and_survives_garbage(tmp_path):
    store = ReminderStore(tmp_path / "reminders.json")
    assert (store.source, store.goal) == ("goal", "")
    store.save("focus_file", "finish the PR review")
    again = ReminderStore(tmp_path / "reminders.json")
    assert (again.source, again.goal) == ("focus_file", "finish the PR review")

    (tmp_path / "reminders.json").write_text("{not json", encoding="utf-8")
    broken = ReminderStore(tmp_path / "reminders.json")
    assert (broken.source, broken.goal) == ("goal", "")

    (tmp_path / "reminders.json").write_text('{"source": "bogus", "goal": 5}', encoding="utf-8")
    odd = ReminderStore(tmp_path / "reminders.json")
    assert (odd.source, odd.goal) == ("goal", "")


def test_store_that_cannot_write_does_not_raise(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    ReminderStore(blocked / "reminders.json").save("goal", "x")  # parent is a file: write fails quietly


def test_interval_comes_from_the_environment_with_a_safe_default():
    from clicky.reminders import interval_minutes

    assert interval_minutes({}) == 10
    assert interval_minutes({"CLICKY_REMINDER_MINUTES": "25"}) == 25
    for bad in ("0", "-5", "soon", "999", ""):
        assert interval_minutes({"CLICKY_REMINDER_MINUTES": bad}) == 10


def test_focus_file_path_default_and_override(tmp_path):
    from clicky.reminders import focus_file_path

    assert focus_file_path({}).name == "current-focus.md"
    assert focus_file_path({"CLICKY_FOCUS_FILE": str(tmp_path / "x.md")}) == tmp_path / "x.md"


def test_running_task_note_only_for_a_task_in_progress():
    from clicky.reminders import running_task_note
    from clicky.tasks import TaskState

    assert running_task_note(None) is None
    assert running_task_note(TaskState("set up ssh", ("make key", "copy key"), 1)) == ("set up ssh", "copy key")
    assert running_task_note(TaskState("set up ssh", ("make key", "copy key"), 2, finished=True)) is None
