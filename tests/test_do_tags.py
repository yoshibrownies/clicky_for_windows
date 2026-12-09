import pytest

from clicky.do_tags import MAX_DO, DoAction, parse_do_actions
from clicky.visuals import parse_visual_reply


def test_each_kind_parses():
    text = (
        "ok, opening it. [DO:app:Notepad] and [DO:site:youtube] and [DO:search:how tall is everest] "
        "[DO:timer:5 minutes:tea]"
    )
    assert parse_do_actions(text) == (
        DoAction("app", "Notepad"),
        DoAction("site", "youtube"),
        DoAction("search", "how tall is everest"),
    )  # four tags, MAX_DO kept
    more = parse_do_actions("[DO:timer:5 minutes:tea] [DO:remind:1 hour:call Sam] [DO:timer:90 seconds]")
    assert more == (DoAction("timer", "tea", 300), DoAction("remind", "call Sam", 3600), DoAction("timer", "", 90))


@pytest.mark.parametrize(
    "tag",
    [
        "[DO:app:]",
        "[DO:app:C:\\Windows\\System32\\cmd.exe]",  # a path is not an app name
        "[DO:app:notepad.exe /c calc]",
        "[DO:app:https://evil.example]",
        "[DO:site:https://evil.example]",
        "[DO:timer:soon]",
        "[DO:timer:0 minutes]",
        "[DO:remind:5 minutes]",  # nothing to remind
        "[DO:search:]",
        "[DO:search:" + "x" * 300 + "]",
        "[DO:run:calc]",
        "[DO:delete:file]",
        "[DO:]",
        "[DO]",
    ],
)
def test_anything_outside_the_closed_set_is_dropped(tag):
    assert parse_do_actions(f"sure. {tag}") == ()


def test_the_number_per_reply_is_capped():
    text = " ".join(f"[DO:app:App{i}]" for i in range(MAX_DO + 3))
    assert len(parse_do_actions(text)) == MAX_DO


def test_a_tag_inside_a_copy_block_is_text_to_copy_not_an_action():
    text = '<copy label="x" how="paste">[DO:app:Notepad]</copy> done.'
    assert parse_do_actions(text) == ()


def test_an_unfinished_tag_does_nothing():
    assert parse_do_actions("opening [DO:app:Notepa") == ()


def test_do_tags_never_reach_speech_or_visuals():
    reply = parse_visual_reply("opening it now. [DO:app:Notepad] enjoy.")
    assert "DO" not in reply.spoken_text and "Notepad" not in reply.spoken_text
    assert reply.events == ()
