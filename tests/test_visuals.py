import pytest

from clicky.visuals import (
    MAX_CARDS,
    MAX_LINKS,
    MAX_MARKS,
    MAX_MOTIONS,
    MAX_NOTES,
    MAX_RINGS,
    MAX_STEPS,
    heard_part,
    parse_visual_reply,
)


def test_plain_text_has_no_events():
    reply = parse_visual_reply("just an answer.")
    assert reply.spoken_text == "just an answer."
    assert reply.events == ()


def test_every_kind_is_parsed_with_its_payload():
    reply = parse_visual_reply(
        "see this word [UNDERLINE:100,200,300,220] and that button [CIRCLE:400,50,480,90:screen2] "
        "[NOTE: Step 1: open the menu] then [DIAGRAM:Input -> Process -> Output] "
        "over here [POINT:600,700:save button:screen2]"
    )
    kinds = [event.kind for event in reply.events]
    assert kinds == ["underline", "circle", "note", "diagram", "point"]
    underline, circle, note, diagram, point = reply.events
    assert underline.box == (100, 200, 300, 220) and underline.screen_number is None
    assert circle.box == (400, 50, 480, 90) and circle.screen_number == 2
    assert note.text == "Step 1: open the menu"
    assert diagram.text == "Input -> Process -> Output"
    assert point.point == (600, 700) and point.label == "save button" and point.screen_number == 2


def test_tags_are_removed_from_speech_and_spacing_cleaned():
    reply = parse_visual_reply("click [UNDERLINE:1,2,30,4] save , then [NOTE:save it] done [POINT:none]")
    assert reply.spoken_text == "click save, then done"


def test_fractions_follow_position_in_speech():
    reply = parse_visual_reply("[NOTE:a]first half of the sentence [NOTE:b]second half of it[NOTE:c]")
    fractions = [event.fraction for event in reply.events]
    assert fractions[0] == 0.0
    assert 0.4 < fractions[1] < 0.75
    assert fractions[2] == pytest.approx(1.0)
    assert fractions == sorted(fractions)


def test_tag_only_reply_gives_empty_speech_and_zero_fraction():
    reply = parse_visual_reply("[NOTE:just a note]")
    assert reply.spoken_text == ""
    assert reply.events[0].fraction == 0.0


def test_boxes_are_normalised_so_corners_are_ordered():
    reply = parse_visual_reply("x [UNDERLINE:300,220,100,200]")
    assert reply.events[0].box == (100, 200, 300, 220)


@pytest.mark.parametrize(
    "bad_tag",
    [
        "[UNDERLINE:1,2,3]",
        "[UNDERLINE:a,b,c,d]",
        "[CIRCLE:5,5,5,5]",
        "[NOTE:   ]",
        "[DIAGRAM:just words no arrows]",
        "[POINT:12]",
        "[SPARKLE:1,2]",
        "[UNDERLINE:1,2,3,4:screenX]",
    ],
)
def test_malformed_and_unknown_tags_are_dropped_from_speech_and_events(bad_tag):
    reply = parse_visual_reply(f"hello {bad_tag} world")
    assert reply.events == ()
    assert reply.spoken_text == "hello world"


def test_lowercase_brackets_in_speech_are_left_alone():
    assert parse_visual_reply("an [array] of things").spoken_text == "an [array] of things"


def test_limits_are_applied():
    marks = " ".join(f"w{index} [UNDERLINE:{index},0,{index + 10},5]" for index in range(10))
    notes = " ".join(f"[NOTE:note {index}]" for index in range(12))
    diagrams = "[DIAGRAM:A -> B] [DIAGRAM:C -> D]"
    reply = parse_visual_reply(f"{marks} {notes} {diagrams}")
    assert sum(event.kind == "underline" for event in reply.events) == MAX_MARKS
    assert sum(event.kind == "note" for event in reply.events) == MAX_NOTES
    assert [event.text for event in reply.events if event.kind == "diagram"] == ["A -> B"]


def test_long_notes_are_truncated():
    reply = parse_visual_reply("[NOTE:" + "x" * 200 + "]")
    assert len(reply.events[0].text) <= 80


def test_square_brackets_inside_notes_and_diagrams_are_kept_in_the_tag():
    reply = parse_visual_reply(
        "the first item [NOTE:list[0] is the first item] is at index zero [DIAGRAM:a[0] -> a[1]]"
    )
    assert reply.spoken_text == "the first item is at index zero"
    assert [event.text for event in reply.events] == ["list[0] is the first item", "a[0] -> a[1]"]


def test_an_unclosed_known_tag_is_never_spoken():
    reply = parse_visual_reply("see the loop [NOTE:arr[i] holds each value")
    assert reply.spoken_text == "see the loop"
    assert reply.events == ()


def test_visible_text_hides_bracketed_and_half_streamed_tags():
    from clicky.visuals import visible_text

    assert visible_text("see [NOTE:arr[i") == "see"
    assert visible_text("see [NOTE:arr[i] is fine] then") == "see then"
    assert visible_text("an [array] of things") == "an [array] of things"


SCENE_JSON = '{"duration": 4, "objects": [{"type": "circle", "x": "t", "y": 1}]}'


def test_animate_marker_picks_up_its_scene_block_and_the_block_is_never_spoken():
    reply = parse_visual_reply(
        f'watch the ball roll [ANIMATE:roll] faster and faster. <scene name="roll">{SCENE_JSON}</scene>'
    )
    assert reply.spoken_text == "watch the ball roll faster and faster."
    animate = [event for event in reply.events if event.kind == "animate"]
    assert len(animate) == 1
    assert animate[0].text == SCENE_JSON
    assert 0.3 < animate[0].fraction < 0.6


def test_scene_block_can_come_before_the_marker_and_json_brackets_are_fine():
    scene = '{"objects": [{"type": "rect", "x": 0, "y": 0, "w": 1, "h": [[0, 1], [1, 3]]}]}'
    reply = parse_visual_reply(f'<scene name="bars">{scene}</scene> the bars grow [ANIMATE:bars] here.')
    assert reply.spoken_text == "the bars grow here."
    assert reply.events[0].kind == "animate" and reply.events[0].text == scene


def test_marker_without_a_block_is_pending_and_several_animations_play_in_order():
    reply = parse_visual_reply(
        f'one [ANIMATE:a] two [ANIMATE:missing] three [ANIMATE:b] <scene name="a">{SCENE_JSON}</scene>'
        f'<scene name="b">{SCENE_JSON}</scene>'
    )
    assert [event.kind for event in reply.events] == ["animate", "animate", "animate"]
    assert [event.label for event in reply.events] == ["a", "missing", "b"]
    assert [bool(event.text) for event in reply.events] == [True, False, True]
    assert reply.events[0].fraction < reply.events[1].fraction
    assert reply.spoken_text == "one two three"


def test_marker_whose_scene_has_not_arrived_yet_is_a_pending_animation():
    reply = parse_visual_reply("see [ANIMATE:roll] go")
    assert [(e.kind, e.label, e.text) for e in reply.events] == [("animate", "roll", "")]


def test_animations_beyond_the_limit_are_dropped():
    from clicky.visuals import MAX_ANIMATIONS

    markers = " ".join(f"step {index} [ANIMATE:s{index}]" for index in range(MAX_ANIMATIONS + 2))
    blocks = "".join(f'<scene name="s{index}">{SCENE_JSON}</scene>' for index in range(MAX_ANIMATIONS + 2))
    reply = parse_visual_reply(markers + blocks)
    assert MAX_ANIMATIONS == 4
    assert len([event for event in reply.events if event.kind == "animate"]) == MAX_ANIMATIONS


def test_unfinished_scene_block_is_never_spoken():
    reply = parse_visual_reply('look [ANIMATE:a] here. <scene name="a">{"objects": [{"type": ')
    assert reply.spoken_text == "look here."
    assert [(e.kind, e.text) for e in reply.events] == [("animate", "")]  # still pending: the scene never finished


def test_visible_text_hides_scene_blocks_while_streaming():
    from clicky.visuals import visible_text

    assert visible_text('ok [ANIMATE:a] then <scene name="a">{"objects": [') == "ok then"
    assert visible_text("ok then <sce") == "ok then"
    assert visible_text(f'ok <scene name="a">{SCENE_JSON}</scene> done') == "ok done"


@pytest.mark.parametrize(
    "opening",
    ["<scene name='drop'>", '<scene name="drop" duration="7">', '<SCENE NAME="drop">', '<scene  name = "drop" >'],
)
def test_slightly_different_scene_blocks_still_work_and_never_swallow_speech(opening):
    reply = parse_visual_reply(
        f"balls fall. [ANIMATE:drop] {opening}{SCENE_JSON}</scene> then it lands. [NOTE:gravity] the end."
    )
    assert reply.spoken_text == "balls fall. then it lands. the end."
    assert [event.kind for event in reply.events] == ["animate", "note"]


def test_unusable_complete_scene_block_is_removed_without_eating_the_rest():
    reply = parse_visual_reply(f"balls fall. <scene>{SCENE_JSON}</scene> then it lands. [NOTE:gravity] the end.")
    assert reply.spoken_text == "balls fall. then it lands. the end."
    assert [event.kind for event in reply.events] == ["note"]


def test_card_tags_title_heading_formula_and_followups():
    reply = parse_visual_reply(
        "[TITLE:drag forces] [HEADING:What slows you down?] drag pushes against motion. "
        "[FORMULA:F = ½ρCAv²] it grows with speed squared. [FOLLOWUP:Explain terminal speed] "
        "[FOLLOWUP:Try a calculation]"
    )
    assert reply.spoken_text == "drag pushes against motion. it grows with speed squared."
    kinds = [(event.kind, event.text) for event in reply.events]
    assert kinds == [
        ("title", "drag forces"),
        ("heading", "What slows you down?"),
        ("formula", "F = ½ρCAv²"),
        ("followup", "Explain terminal speed"),
        ("followup", "Try a calculation"),
    ]
    assert all(event.fraction == 1.0 for event in reply.events if event.kind == "followup")


def test_followups_fire_at_the_end_even_when_written_early():
    reply = parse_visual_reply("[FOLLOWUP:Go deeper] then a long explanation follows here.")
    assert reply.events[0].fraction == 1.0


def test_card_tag_limits_and_lengths():
    reply = parse_visual_reply(
        "x [TITLE:a] [TITLE:b] [HEADING:h1] [HEADING:h2] "
        + " ".join(f"[FORMULA:f{index}]" for index in range(5))
        + " "
        + " ".join(f"[FOLLOWUP:q{index}]" for index in range(5))
        + " [TITLE:"
        + "t" * 100
        + "]"
    )
    counts = {
        kind: sum(event.kind == kind for event in reply.events) for kind in ("title", "heading", "formula", "followup")
    }
    assert counts == {"title": 1, "heading": 1, "formula": 3, "followup": 3}
    long_reply = parse_visual_reply("[HEADING:" + "h" * 200 + "] [FOLLOWUP:" + "q" * 200 + "]")
    assert len(long_reply.events[0].text) <= 60 and len(long_reply.events[1].text) <= 40


# ---------- heard_part: what you heard before cutting Clicky off ----------

HEARD_REPLY = (
    "[TITLE:memory] the hippocampus links a memory together. [NOTE:hippocampus = index] "
    "later the memory moves into the cortex. [ANIMATE:synapse] [NOTE:cortex = long term] [FOLLOWUP:What is LTP?]"
)


def test_heard_part_is_everything_once_speech_finished():
    from clicky.visuals import heard_part

    assert heard_part(HEARD_REPLY, 1.0) == HEARD_REPLY


def test_heard_part_is_empty_before_any_speech():
    from clicky.visuals import heard_part

    assert heard_part(HEARD_REPLY, 0.0) == ""
    assert heard_part("[TITLE:memory] hello there", 0.0) == ""


def test_heard_part_keeps_marks_already_shown_and_drops_later_ones():
    from clicky.visuals import heard_part

    heard = heard_part(HEARD_REPLY, 0.6)
    assert heard.startswith("[TITLE:memory] the hippocampus links a memory together. [NOTE:hippocampus = index]")
    assert "[ANIMATE:synapse]" not in heard
    assert "cortex = long term" not in heard
    assert "FOLLOWUP" not in heard


def test_heard_part_finishes_the_word_being_spoken():
    from clicky.visuals import heard_part

    text = "alpha bravo charlie delta"
    # 25 characters; 0.3 lands inside "bravo" (characters 6-10).
    assert heard_part(text, 0.3) == "alpha bravo"


def test_heard_part_drops_follow_ups_unless_the_end_was_heard():
    from clicky.visuals import heard_part

    assert heard_part("one two three [FOLLOWUP:more?]", 0.99).endswith("three")


def test_heard_part_does_not_add_the_next_word_when_cut_between_words():
    from clicky.visuals import heard_part

    assert heard_part("alpha bravo charlie delta", 5.2 / 25) == "alpha"


def test_step_tag_normalises_to_three_parts():
    reply = parse_visual_reply(
        "first [STEP:Mix dough|Knead until smooth|rectangle] then [STEP:Cut + roll||triangle] [STEP:Bake]"
    )
    steps = [e.text for e in reply.events if e.kind == "step"]
    assert steps == ["Mix dough|Knead until smooth|rectangle", "Cut + roll||triangle", "Bake||"]


def test_step_sketch_path_kept_and_long_path_dropped():
    ok = parse_visual_reply("[STEP:Fold|in thirds|path:M 0 0 L 1 0 L 1 1 Z]").events[0].text
    assert ok.endswith("|path:M 0 0 L 1 0 L 1 1 Z")
    long_path = "path:M 0 0 " + "L 1 1 " * 80
    assert parse_visual_reply(f"[STEP:Fold||{long_path}]").events[0].text == "Fold||"


def test_link_tag_has_item_and_box():
    event = parse_visual_reply("this [LINK:step 2:100,200,300,260] here").events[0]
    assert (event.kind, event.text, event.box, event.screen_number) == ("link", "step 2", (100, 200, 300, 260), None)
    assert parse_visual_reply("[LINK:Chill overnight:10,20,90,60:screen2]").events[0].screen_number == 2


def test_bad_link_and_empty_ring_dropped():
    assert parse_visual_reply("[LINK:step 2:1,2,3] [LINK::1,2,30,40] [RING:  ]").events == ()


def test_card_and_wide_title():
    events = parse_visual_reply("[TITLE:croissants|wide] a [CARD:worked example] b [CARD:more|wide]").events
    assert [(e.kind, e.text, e.label) for e in events] == [
        ("title", "croissants", "wide"),
        ("card", "worked example", ""),
        ("card", "more", "wide"),
    ]


def test_new_tag_limits():
    text = " ".join(f"s [STEP:step {i}] [RING:step {i}] [LINK:step {i}:1,1,50,50] [CARD:c{i}]" for i in range(10))
    kinds = [e.kind for e in parse_visual_reply(text).events]
    assert kinds.count("step") == MAX_STEPS == 8
    assert kinds.count("ring") == MAX_RINGS == 6
    assert kinds.count("link") == MAX_LINKS == 4
    assert kinds.count("card") == MAX_CARDS == 3


def test_links_do_not_use_up_marks():
    marks = " ".join(f"[CIRCLE:{i},1,{i + 40},40]" for i in range(MAX_MARKS))
    reply = parse_visual_reply(marks + " [LINK:step 1:1,1,50,50]")
    assert sum(e.kind == "link" for e in reply.events) == 1


def test_heard_part_keeps_reached_new_tags():
    text = "one [STEP:a] two [RING:a] three [LINK:a:1,1,40,40] four [CARD:b] five six seven eight"
    assert "[CARD:b]" in heard_part(text, 0.75) and "[STEP:a]" in heard_part(text, 0.75)


def test_step_sketch_accepts_words():
    assert parse_visual_reply("[STEP:Grind beans||coffee beans]").events[0].text == "Grind beans||coffee beans"
    assert parse_visual_reply("[STEP:Grind||Coffee Beans]").events[0].text == "Grind||"
    assert (
        parse_visual_reply("[STEP:Grind||a b c d e f g h i j k l m n o p q r s t u v w x y z]")
        .events[0]
        .text.endswith("||")
    )


@pytest.mark.parametrize(
    "tag, body",
    [
        ("MERGE", '"ada"|"ben" => "ada, ben" | with: ", "'),
        ("SPLIT", '"a,b" => "a"|"b" | at: ","'),
        ("EXCHANGE", "app -> database: SELECT items | database -> app: 3 rows"),
        ("CHANGE", "total = 1000 | total = 1050"),
        ("COMPARE", "a = 3, b = 7"),
    ],
)
def test_short_drawing_tags_become_motion_events(tag, body):
    reply = parse_visual_reply(f"look [{tag}:  {body}  ] here")
    assert reply.spoken_text == "look here"
    (event,) = reply.events
    assert (event.kind, event.label, event.text) == ("motion", tag.lower(), body)


def test_motion_body_whitespace_is_normalised_and_empty_bodies_dropped():
    reply = parse_visual_reply("a [CHANGE:n = 1 |\n   n = 2] b [MERGE:   ] c")
    assert [(e.kind, e.text) for e in reply.events] == [("motion", "n = 1 | n = 2")]


def test_motions_have_their_own_limit():
    text = " ".join(f"s [COMPARE:a = {i}, b = 2]" for i in range(MAX_MOTIONS + 1))
    text += " " + " ".join(f"[ANIMATE:x{i}]" for i in range(2))
    kinds = [e.kind for e in parse_visual_reply(text).events]
    assert kinds.count("motion") == MAX_MOTIONS == 6


def test_motion_with_separators_inside_quotes_still_parses():
    from clicky.motions import expand_motion

    (event,) = parse_visual_reply('joins [MERGE:"a:b"|"c" => "a:bc"] them').events
    assert (event.kind, event.label, event.text) == ("motion", "merge", '"a:b"|"c" => "a:bc"')
    assert expand_motion(event.label, event.text).has_label('"a:b"')


def test_row_tags_become_code_and_table_events():
    from clicky.visuals import parse_visual_reply

    reply = parse_visual_reply(
        "here. [ROW:code:for x in items:\n    print(x)] and [ROW:table:name|age;Sam|31;Yoshi|19] done."
    )
    code, table = reply.events
    assert (code.kind, code.text) == ("code", "for x in items:\n    print(x)")
    assert (table.kind, table.text) == ("table", "name|age\nSam|31\nYoshi|19")
    assert "ROW" not in reply.spoken_text and "print" not in reply.spoken_text


def test_row_limits_and_bad_rows():
    from clicky.visuals import MAX_ROW_COLUMNS, MAX_ROW_LINES, MAX_ROWS, parse_visual_reply

    many = " ".join(f"[ROW:code:line {i}]" for i in range(MAX_ROWS + 2))
    assert len(parse_visual_reply(many).events) == MAX_ROWS
    long_code = "\n".join(f"line {i}" for i in range(MAX_ROW_LINES + 4))
    event = parse_visual_reply(f"[ROW:code:{long_code}]").events[0]
    assert len(event.text.splitlines()) == MAX_ROW_LINES
    wide = "|".join(f"c{i}" for i in range(MAX_ROW_COLUMNS + 3))
    table = parse_visual_reply(f"[ROW:table:{wide};{wide}]").events[0]
    assert all(len(row.split("|")) == MAX_ROW_COLUMNS for row in table.text.splitlines())
    assert parse_visual_reply("[ROW:other:x]").events == ()
    assert parse_visual_reply("[ROW:code:]").events == ()
    assert parse_visual_reply("[ROW:table:justone]").events[0].text == "justone"


def test_spotlight_tag_becomes_a_box_around_the_point():
    from clicky.visuals import parse_visual_reply

    reply = parse_visual_reply("look here [SPOTLIGHT:400,300,80] ok")
    event = reply.events[0]
    assert (event.kind, event.box, event.screen_number) == ("spotlight", (320, 220, 480, 380), None)
    assert "SPOTLIGHT" not in reply.spoken_text
    on_second = parse_visual_reply("here [SPOTLIGHT:400,300,80:screen2]").events[0]
    assert on_second.screen_number == 2


def test_spotlight_rejects_bad_numbers_and_allows_one_per_reply():
    from clicky.visuals import MAX_SPOTLIGHTS, parse_visual_reply

    for bad in ("0,0,0", "100,100,5", "100,100,-30", "100,100", "a,b,c", "100,100,80,60"):
        assert parse_visual_reply(f"x [SPOTLIGHT:{bad}] y").events == (), bad
    two = parse_visual_reply("a [SPOTLIGHT:400,300,80] b [SPOTLIGHT:800,300,80] c")
    assert len(two.events) == MAX_SPOTLIGHTS == 1
