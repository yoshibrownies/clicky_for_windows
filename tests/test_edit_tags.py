from clicky.edit_tags import EditRequest, parse_edit_request
from clicky.visuals import parse_visual_reply, visible_text


def test_an_edit_block_is_parsed_with_its_path_and_exact_text():
    reply = 'sure, here is the change. <edit path="C:\\work\\a.txt">\nline one\nline two\n</edit> say yes to apply it.'
    assert parse_edit_request(reply) == EditRequest("edit", "C:\\work\\a.txt", "line one\nline two\n")


def test_a_delete_tag_is_parsed():
    assert parse_edit_request("delete it? [DELETE:C:\\work\\old.txt]") == EditRequest("delete", "C:\\work\\old.txt")


def test_only_the_first_request_counts_and_edit_wins_by_position():
    reply = '<edit path="C:\\a.txt">x</edit> and [DELETE:C:\\b.txt] and <edit path="C:\\c.txt">y</edit>'
    assert parse_edit_request(reply) == EditRequest("edit", "C:\\a.txt", "x")


def test_nothing_unfinished_or_malformed_is_a_request():
    assert parse_edit_request('<edit path="C:\\a.txt">half a bl') is None
    assert parse_edit_request("<edit>no path</edit>") is None
    assert parse_edit_request('<edit path="">x</edit>') is None
    assert parse_edit_request("[DELETE:]") is None
    assert parse_edit_request("[DELETE:" + "x" * 500 + "]") is None
    assert parse_edit_request("no tags at all") is None


def test_a_tag_inside_a_copy_block_is_not_a_request():
    assert parse_edit_request('<copy label="x" how="paste">[DELETE:C:\\a.txt]</copy>') is None
    assert parse_edit_request('<copy label="x" how="paste"><edit path="C:\\a.txt">x</edit></copy>') is None


def test_edit_blocks_never_reach_speech():
    reply = parse_visual_reply('okay. <edit path="C:\\a.txt">secret body</edit> done. [DELETE:C:\\b.txt]')
    assert "secret body" not in reply.spoken_text and "DELETE" not in reply.spoken_text
    assert "okay." in reply.spoken_text
    assert "<edit" not in visible_text('okay <edit path="C:\\a.txt">partly')
    assert visible_text("hello <ed") == "hello"


def test_do_and_action_parsers_ignore_what_is_inside_an_edit_block():
    from clicky.actions import parse_actions
    from clicky.do_tags import parse_do_actions

    reply = '<edit path="C:\\a.txt">[DO:app:Notepad] [OPEN:x|https://example.com]</edit>'
    assert parse_do_actions(reply) == () and parse_actions(reply) == ()
