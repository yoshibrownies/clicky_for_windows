from clicky.prompts import COMPANION_SYSTEM_PROMPT


def test_prompt_teaches_every_visual_tag_with_examples():
    for tag in ("[UNDERLINE:", "[CIRCLE:", "[NOTE:", "[DIAGRAM:", "[POINT:"):
        assert COMPANION_SYSTEM_PROMPT.count(tag) >= 2, f"{tag} needs a rule and an example"


def test_prompt_asks_for_simple_explanations():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "plain" in lowered and "analogy" in lowered
    assert "card" in lowered


def test_examples_write_notes_while_talking_not_only_at_the_end():
    import re

    from clicky.visuals import parse_visual_reply

    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "right after the sentence" in lowered
    assert "never put square brackets inside a tag" in lowered
    examples = re.findall(r'^- user asks[^"]*"(.*)"\s*$', COMPANION_SYSTEM_PROMPT, flags=re.MULTILINE)
    noted = [parse_visual_reply(example) for example in examples if "[NOTE:" in example]
    assert noted, "examples should include notes"
    for reply in noted:
        assert min(event.fraction for event in reply.events if event.kind == "note") < 0.8


def test_every_example_animation_in_the_prompt_parses_and_fires():
    import re

    from clicky.scene import parse_scene
    from clicky.visuals import parse_visual_reply

    assert "[ANIMATE:" in COMPANION_SYSTEM_PROMPT and "<scene name=" in COMPANION_SYSTEM_PROMPT
    examples = re.findall(r'^- user asks[^"]*"(.*)"\s*$', COMPANION_SYSTEM_PROMPT, flags=re.MULTILINE)
    animated = [example for example in examples if "<scene" in example]
    assert len(animated) >= 2
    for example in animated:
        reply = parse_visual_reply(example)
        scenes = [event for event in reply.events if event.kind == "animate"]
        assert scenes, example[:60]
        for event in scenes:
            scene = parse_scene(event.text)
            assert scene is not None, example[:60]
            assert scene.frame(scene.duration / 2), "the example should draw something mid-way"
        assert "<scene" not in reply.spoken_text and "{" not in reply.spoken_text


def test_prompt_asks_for_the_animation_to_start_early():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "start the animation early" in lowered


def test_prompt_teaches_the_lesson_card_and_longer_answers():
    for tag in ("[TITLE:", "[HEADING:", "[FORMULA:", "[FOLLOWUP:"):
        assert COMPANION_SYSTEM_PROMPT.count(tag) >= 2, f"{tag} needs a rule and an example"
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "4 to 8 sentences" in lowered


def test_prompt_examples_with_a_card_have_followups_at_the_end():
    import re

    from clicky.visuals import parse_visual_reply

    examples = re.findall(r'^- user asks[^"]*"(.*)"\s*$', COMPANION_SYSTEM_PROMPT, flags=re.MULTILINE)
    carded = [parse_visual_reply(example) for example in examples if "[HEADING:" in example]
    assert len(carded) >= 2
    for reply in carded:
        kinds = [event.kind for event in reply.events]
        assert "title" in kinds and "heading" in kinds and kinds.count("followup") >= 2


def test_prompt_teaches_live_highlights_and_that_the_card_is_invisible():
    from clicky.prompts import COMPANION_SYSTEM_PROMPT
    from clicky.visuals import extract_scene_blocks, parse_visual_reply

    assert "[HIGHLIGHT:label]" in COMPANION_SYSTEM_PROMPT
    assert "hidden from your screenshots" in COMPANION_SYSTEM_PROMPT
    orbit_example = next(line for line in COMPANION_SYSTEM_PROMPT.splitlines() if "moon doesn't fall" in line)
    reply = orbit_example.split(': "', 1)[1].rstrip('"')
    parsed = parse_visual_reply(reply)
    highlighted = [event.text for event in parsed.events if event.kind == "highlight"]
    assert highlighted == ["moon", "gravity"]
    scenes = extract_scene_blocks(reply)[1]
    assert "orbit" in scenes and all(f'"label": "{name}"' in scenes["orbit"] for name in highlighted)


def test_prompt_explains_the_cut_off_marker():
    from clicky.prompts import COMPANION_SYSTEM_PROMPT, CUT_OFF_MARKER

    assert CUT_OFF_MARKER in COMPANION_SYSTEM_PROMPT


def test_prompt_teaches_drawn_illustrations_generally():
    import re

    from clicky.icons import ICON_NAMES
    from clicky.visuals import MAX_ANIMATIONS

    lowered = COMPANION_SYSTEM_PROMPT.lower()
    listed = re.search(r"icons: ([a-z, ]+)\.", lowered).group(1).split(", ")
    assert set(listed) == set(ICON_NAMES)  # the prompt offers exactly the figures that exist
    for key in ("path {d:", "icon {name", "rotate", "opacity", "draw", "fill", "train of thought"):
        assert key in lowered, key
    assert f"{MAX_ANIMATIONS} animations" in lowered
    assert "you draw yourself with path" in lowered  # anything else gets sketched for the question at hand
    assert "design a fresh one every time" in lowered


def test_the_figure_library_stays_general_purpose():
    from clicky.icons import ICON_NAMES

    # Subject-specific figures belong in the model's own path drawings, not the library (no overfitting to a topic).
    assert len(ICON_NAMES) <= 10
    assert not {"brain", "neuron", "synapse", "domino"} & set(ICON_NAMES)


def test_prompt_warns_that_paths_are_y_up():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "y points up, unlike svg" in lowered  # otherwise remembered svg shapes draw upside down
    assert "no a, s or t" in lowered  # unsupported commands would silently drop the drawing


def test_prompt_asks_for_a_sequence_of_pictures_that_follows_the_steps():
    # Live probes (4 questions, gpt-6.1-terra): "only as many as the ideas need, since every scene makes the answer
    # slower" plus "use a diagram for processes" gave 0-1 animations per answer; asking for one picture per step gave 2.
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "not one picture for everything" in lowered
    assert "2 to 4 in all" in lowered
    assert "slower to arrive" not in lowered
    assert "doesn't replace the step-by-step animations" in lowered
    assert "keep each scene small" in lowered  # small scenes still keep answers quick


def test_prompt_asks_for_motion_and_build_up():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    start = lowered.index("- make it move:")
    bullet = lowered[start : lowered.index("\n", start)]
    for phrase in ("show the key idea", "by motion", "start times", "stock icon", "won't sit on other text"):
        assert phrase in bullet, phrase
    assert len(bullet) < 700  # every request pays for the prompt: keep the addition small
    for topic_word in ("gear", "season", "lens", "interest"):  # stay general (no test-question topics)
        assert topic_word not in bullet, topic_word


def test_prompt_says_a_rect_needs_a_centre_pivot_to_spin():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    start = lowered.index("- make it move:")
    bullet = lowered[start : lowered.index("\n", start)]
    assert 'pivot "center"' in bullet


def test_prompt_teaches_steps_links_rings_cards_with_examples():
    for tag in ("[STEP:", "[LINK:", "[RING:", "[CARD:"):
        assert COMPANION_SYSTEM_PROMPT.count(tag) >= 2, f"{tag} needs a rule and an example"
    assert "|wide" in COMPANION_SYSTEM_PROMPT


def test_prompt_limits_match_the_parser():
    from clicky.visuals import MAX_CARDS, MAX_LINKS, MAX_RINGS, MAX_STEPS

    lowered = COMPANION_SYSTEM_PROMPT.lower()
    for phrase in (
        f"up to {MAX_STEPS} steps",
        f"up to {MAX_LINKS} links",
        f"up to {MAX_RINGS} rings",
        f"at most {MAX_CARDS} cards",
    ):
        assert phrase in lowered


def test_example_steps_rings_links_parse_and_use_real_icons():
    import re

    from clicky.icons import ICON_NAMES
    from clicky.visuals import parse_visual_reply

    examples = re.findall(r'^- user asks[^"]*"(.*)"\s*$', COMPANION_SYSTEM_PROMPT, flags=re.MULTILINE)
    events = [e for ex in examples for e in parse_visual_reply(ex).events]
    kinds = {e.kind for e in events}
    assert {"step", "ring", "link"} <= kinds
    for e in events:
        if e.kind == "step" and e.text.split("|")[2] and not e.text.split("|")[2].startswith("path:"):
            assert e.text.split("|")[2] in ICON_NAMES


def test_an_example_uses_a_still_scene_as_a_node_map():
    assert "node map" in COMPANION_SYSTEM_PROMPT.lower()


def test_node_map_example_scene_parses_and_its_ring_names_a_label():
    import re

    from clicky.scene import parse_scene
    from clicky.visuals import parse_visual_reply

    examples = re.findall(r'^- user asks[^"]*"(.*)"\s*$', COMPANION_SYSTEM_PROMPT, flags=re.MULTILINE)
    mapped = [ex for ex in examples if "|wide]" in ex and "<scene" in ex]
    assert mapped
    for ex in mapped:
        reply = parse_visual_reply(ex)
        scene = parse_scene(next(e.text for e in reply.events if e.kind == "animate"))
        assert scene is not None and scene.frame(scene.duration / 2)
        rings = [e.text for e in reply.events if e.kind == "ring"]
        assert rings and all(f'"label": "{name}"' in ex for name in rings)


def test_note_bullet_leaves_steps_to_step_and_link_bullet_gives_pixel_coordinates():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    note = lowered[lowered.index("- [note:") : lowered.index("\n", lowered.index("- [note:"))]
    link = lowered[lowered.index("- [link:") : lowered.index("\n", lowered.index("- [link:"))]
    step = lowered[lowered.index("- [step:") : lowered.index("\n", lowered.index("- [step:"))]
    assert "steps" not in note
    assert "screenshot pixels" in link and ":screenn" in link
    assert "right after the sentence" in step


def test_card_items_are_marked_with_highlight_or_ring_never_screen_marks():
    rule = next(line for line in COMPANION_SYSTEM_PROMPT.splitlines() if "never use UNDERLINE, CIRCLE or POINT" in line)
    assert "HIGHLIGHT" in rule and "[RING" in rule
