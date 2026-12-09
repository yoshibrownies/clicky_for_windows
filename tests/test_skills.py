"""Keyword skills: which extra prompt sections a question gets, and the note that carries them."""

import pytest

from clicky.prompts import ALL_PROMPT_TEXT, COMPANION_SYSTEM_PROMPT, SKILL_SECTIONS
from clicky.skills import select_skills, skills_note, skills_text


@pytest.mark.parametrize(
    "spoken",
    [
        "Explain how bubble sort works.",
        "Why does the moon not fall into the earth?",
        "What is a for loop?",
        "How does the internet load a page?",
        "Show me a 3D model of a cube.",
        "Compare these two plans.",
        "Tell me about recursion",
    ],
)
def test_explanations_get_the_drawing_skill(spoken):
    assert "drawings" in select_skills(spoken, "")


@pytest.mark.parametrize(
    "spoken",
    [
        "Where is the save button?",
        "Where's the export option",
        "Which button closes this?",
        "What does this say?",
        "Click the blue one",
        "Scroll down",
    ],
)
def test_quick_practical_questions_skip_the_drawing_skill(spoken):
    assert "drawings" not in select_skills(spoken, "")


@pytest.mark.parametrize(
    "spoken",
    [
        "Help me set up git for a new project.",
        "How do I install node?",
        "I need to connect an MCP server to my AI",
        "Fix this error",
        "Walk me through configuring ssh",
        "What is in this folder?",
        "Read my settings file",
        "Which command stops the server?",
    ],
)
def test_job_like_questions_get_the_doing_skill(spoken):
    assert "doing" in select_skills(spoken, "")


@pytest.mark.parametrize("spoken", ["Why is the sky blue?", "Explain how bubble sort works.", "What is gravity?"])
def test_pure_explanations_do_not_pay_for_the_doing_skill(spoken):
    assert "doing" not in select_skills(spoken, "")


def test_a_running_task_always_gets_the_doing_skill_even_for_done():
    note = "(clicky's note, not said by the user) task in progress: set up git"
    selected = select_skills("done", note)
    assert "doing" in selected
    assert "drawings" not in selected  # a step turn marks the screen; it rarely needs a full animation


def test_step_button_texts_never_get_the_drawing_skill():
    for text in ("done", "say that step again", "go back a step"):
        assert "drawings" not in select_skills(text, "")


def test_a_file_report_turn_gets_the_doing_skill():
    assert "doing" in select_skills("(you asked to read C:\\x\\settings.json) report follows", "")


def test_a_mid_task_explanation_gets_both():
    note = "(clicky's note, not said by the user) task in progress: set up git"
    selected = select_skills("why does git need my email, can you explain it?", note)
    assert selected == ("drawings", "doing")


def test_unclear_questions_include_the_drawing_skill():
    # When unsure, include: a wrong skip costs a worse answer, a wrong include only costs tokens.
    assert "drawings" in select_skills("hmm interesting", "")
    assert "drawings" in select_skills("", "")


def test_skills_text_is_empty_without_skills_and_carries_the_section_with_them():
    assert skills_text("where's the save button", None) == ""
    text = skills_text("Explain how bubble sort works.", None)
    assert SKILL_SECTIONS["drawings"].strip() in text
    assert SKILL_SECTIONS["doing"].strip() not in text


def test_skills_text_order_is_stable():
    text = skills_text("explain how to install git and set up a repo step by step", "task in progress")
    if SKILL_SECTIONS["drawings"].strip() in text and SKILL_SECTIONS["doing"].strip() in text:
        assert text.index(SKILL_SECTIONS["drawings"][:40]) < text.index(SKILL_SECTIONS["doing"][:40])


def test_note_wraps_the_text_for_the_subscription_cli():
    assert skills_note("") == ""
    note = skills_note("abc")
    assert note.startswith("(clicky's note, not said by the user)") and note.endswith("abc")


def test_the_fixed_prompt_is_much_smaller_than_the_whole_text():
    assert len(COMPANION_SYSTEM_PROMPT) < 0.55 * len(ALL_PROMPT_TEXT)
    assert all(text.strip() in ALL_PROMPT_TEXT for text in SKILL_SECTIONS.values())
    assert COMPANION_SYSTEM_PROMPT.strip() in ALL_PROMPT_TEXT


def test_the_fixed_prompt_points_at_the_notes():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "clicky's note" in lowered
    assert "[animate:" not in lowered and "[task:" not in lowered  # taught only in their sections
