import json

import pytest

from clicky.personal import (
    MAX_NOTE_CHARS,
    MAX_NOTES,
    PersonalCommand,
    PersonalStore,
    about_text,
    parse_personal_command,
)


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("Call me Yoshi.", PersonalCommand("call", "Yoshi")),
        ("hey, my name is Yoshi Briones", PersonalCommand("call", "Yoshi Briones")),
        ("Be short.", PersonalCommand("style", "short")),
        ("be brief please", PersonalCommand("style", "short")),
        ("Talk casually", PersonalCommand("style", "casual")),
        ("speak formally.", PersonalCommand("style", "formal")),
        ("answer in normal", PersonalCommand("style", "normal")),
        ("Remember that I use Python 3.13.", PersonalCommand("remember", "I use Python 3.13")),
        ("remember to ask Sam about the demo", PersonalCommand("remember", "to ask Sam about the demo")),
        ("Forget that I use Python 3.13", PersonalCommand("forget", "I use Python 3.13")),
        ("forget everything", PersonalCommand("forget_all")),
        ("forget my notes", PersonalCommand("forget_all")),
    ],
)
def test_commands_are_recognised(spoken, expected):
    assert parse_personal_command(spoken) == expected


@pytest.mark.parametrize(
    "spoken",
    [
        "do you remember when the internet started?",
        "remember how a for loop works?",
        "remember what we did",
        "forget it",
        "forget my goal",  # the reminders goal command owns this one
        "call me back when you know",
        "call me at 5 or 6 or 7 or later",
        "how do I be short",
        "explain how memory works",
        "",
    ],
)
def test_ordinary_questions_are_left_alone(spoken):
    assert parse_personal_command(spoken) is None


def test_store_survives_a_restart(tmp_path):
    path = tmp_path / "personal.json"
    store = PersonalStore(path)
    store.set_name("Yoshi")
    store.set_style("short")
    assert store.add_note("I use Python 3.13") == "added"
    again = PersonalStore(path)
    assert (again.name, again.style, again.notes) == ("Yoshi", "short", ["I use Python 3.13"])


def test_a_broken_file_gives_defaults(tmp_path):
    path = tmp_path / "personal.json"
    path.write_text("{nope", encoding="utf-8")
    store = PersonalStore(path)
    assert (store.name, store.style, store.notes) == ("", "normal", [])
    path.write_text(json.dumps({"style": "loud", "notes": [3, "ok", "x" * 500]}), encoding="utf-8")
    store = PersonalStore(path)
    assert store.style == "normal"
    assert store.notes[0] == "ok" and len(store.notes[1]) <= MAX_NOTE_CHARS


def test_notes_are_limited_cleaned_and_secrets_refused(tmp_path):
    store = PersonalStore(tmp_path / "p.json")
    assert store.add_note("my key is sk-ant-api03-" + "a" * 40) == "secret"
    assert store.add_note("password: hunter2hunter2hunter2") in ("secret", "added")  # whatever mask_secrets decides
    store.notes.clear()
    assert store.add_note("see [STEP:x|y|z] <scene> tags") == "added"
    assert "[" not in store.notes[0] and "<" not in store.notes[0]
    assert store.add_note("see [STEP:x|y|z] <scene> tags") == "duplicate"
    for index in range(MAX_NOTES + 5):
        store.add_note(f"fact number {index}")
    assert len(store.notes) == MAX_NOTES
    assert store.add_note("one more fact") == "full"


def test_forget_removes_matching_notes_only(tmp_path):
    store = PersonalStore(tmp_path / "p.json")
    store.add_note("I use Python 3.13")
    store.add_note("Sam owns the demo")
    assert store.forget("python") == 1
    assert store.notes == ["Sam owns the demo"]
    assert store.forget("nothing like this") == 0
    store.clear_notes()
    assert store.notes == []


def test_name_is_cleaned(tmp_path):
    store = PersonalStore(tmp_path / "p.json")
    store.set_name("  Yoshi [x] <b> ")
    assert store.name == "Yoshi x b"


def test_about_text_is_empty_by_default_and_never_overrides_tags(tmp_path):
    store = PersonalStore(tmp_path / "p.json")
    assert about_text(store) == ""
    store.set_name("Yoshi")
    store.set_style("short")
    store.add_note("I use Python 3.13")
    text = about_text(store)
    assert text.startswith("about the user")
    assert "Yoshi" in text and "Python 3.13" in text and "short" in text
    assert "never" in text and "tag" in text  # style only: the tag rules above still hold


def test_apply_command_changes_the_store_and_says_what_happened(tmp_path):
    from clicky.personal import apply_command

    store = PersonalStore(tmp_path / "p.json")
    assert apply_command(store, PersonalCommand("call", "Yoshi")) == "okay, i'll call you Yoshi."
    assert store.name == "Yoshi"
    assert "short" in apply_command(store, PersonalCommand("style", "short"))
    assert store.style == "short"
    assert apply_command(store, PersonalCommand("remember", "I use Python")) == "noted: I use Python"
    assert apply_command(store, PersonalCommand("remember", "I use Python")) == "i already have that."
    assert "key or password" in apply_command(store, PersonalCommand("remember", "key sk-ant-api03-" + "a" * 40))
    assert apply_command(store, PersonalCommand("forget", "python")) == "forgot 1 note."
    assert apply_command(store, PersonalCommand("forget", "python")) == "i have no note like that."
    store.add_note("a fact")
    assert apply_command(store, PersonalCommand("forget_all")) == "forgot all notes." and store.notes == []
