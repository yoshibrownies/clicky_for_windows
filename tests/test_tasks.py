from clicky.tasks import (
    MAX_PLAN_STEPS,
    MAX_TASK_GOAL,
    TaskState,
    TaskUpdate,
    apply_task_update,
    parse_task_reply,
    step_back,
    task_context_text,
)


def test_parses_a_task_start():
    update = parse_task_reply(
        "[TASK:set up git] [PLAN:check git; set your name; set your email] first [CURRENT:1] "
        "[CHECK:the terminal prints git version]"
    )
    assert update == TaskUpdate(
        "set up git", ("check git", "set your name", "set your email"), 1, "the terminal prints git version", None
    )


def test_first_of_each_tag_wins_and_limits_apply():
    steps = "; ".join(f"s{i}" for i in range(12))
    update = parse_task_reply("[TASK:" + "g" * 80 + "] [TASK:other] [PLAN:" + steps + "]")
    assert len(update.goal) <= MAX_TASK_GOAL and update.goal.startswith("g")
    assert len(update.plan) == MAX_PLAN_STEPS


def test_bad_items_are_dropped_not_raised():
    update = parse_task_reply("[PLAN:only one] [CURRENT:two] [CHECK:] [TASKDONE:]")
    assert update.plan is None and update.current is None and update.check is None and update.done == ""


def test_new_task_starts_at_step_one():
    assert apply_task_update(None, TaskUpdate(goal="g", plan=("a", "b", "c"))) == TaskState("g", ("a", "b", "c"), 0)


def test_tags_without_a_task_are_ignored():
    assert apply_task_update(None, TaskUpdate(plan=("a", "b"), current=2)) is None


def test_current_advances_and_clears_the_old_check():
    state = TaskState("g", ("a", "b", "c"), 0, check="a done")
    assert apply_task_update(state, TaskUpdate(current=2, check="b done")) == TaskState(
        "g", ("a", "b", "c"), 1, "b done"
    )
    assert apply_task_update(state, TaskUpdate(current=2)).check == ""


def test_replan_inserts_fix_steps():
    new = apply_task_update(TaskState("g", ("a", "b", "c"), 1), TaskUpdate(plan=("a", "fix it", "b", "c"), current=2))
    assert new.steps == ("a", "fix it", "b", "c") and new.current == 1


def test_current_is_clamped_to_the_plan():
    state = TaskState("g", ("a", "b"), 0)
    assert apply_task_update(state, TaskUpdate(current=9)).current == 1
    assert apply_task_update(state, TaskUpdate(current=0)).current == 0


def test_shorter_replan_clamps_the_current_step():
    state = TaskState("g", ("a", "b", "c", "d"), 3)
    new = apply_task_update(state, TaskUpdate(plan=("a", "b")))
    assert new.current == 1 and not new.finished
    assert "2. b (current)" in task_context_text(new)


def test_taskdone_finishes_with_every_step_done():
    new = apply_task_update(TaskState("g", ("a", "b"), 1), TaskUpdate(done="all set"))
    assert new.finished and new.current == 2 and new.finished_text == "all set"


def test_step_back_stops_at_the_first_step():
    assert step_back(TaskState("g", ("a", "b"), 1)).current == 0
    assert step_back(TaskState("g", ("a", "b"), 0)).current == 0


def test_context_text_names_done_current_and_check():
    text = task_context_text(TaskState("set up git", ("check git", "set name", "set email"), 1, check="no error"))
    assert text.startswith("(clicky's note, not said by the user) task in progress: set up git")
    assert "1. check git (done)" in text
    assert "2. set name (current; when it's done the screen shows: no error)" in text
    assert "3. set email" in text


def test_no_context_without_an_active_task():
    assert task_context_text(None) == ""
    assert task_context_text(TaskState("g", ("a", "b"), 2, finished=True)) == ""


def test_task_tags_never_reach_speech():
    from clicky.visuals import parse_visual_reply

    reply = parse_visual_reply("click here. [TASK:g] [PLAN:a; b] [CURRENT:1] [CHECK:x] [TASKDONE:y]")
    assert reply.spoken_text == "click here." and reply.events == ()


def test_tags_after_taskdone_leave_the_finished_task_alone():
    done = apply_task_update(TaskState("g", ("a", "b"), 1), TaskUpdate(done="all set"))
    for update in (
        TaskUpdate(current=1),
        TaskUpdate(check="the window is open"),
        TaskUpdate(plan=("a", "b", "c")),
        TaskUpdate(plan=("a", "b"), current=1, check="x"),
        TaskUpdate(done="again"),
    ):
        assert apply_task_update(done, update) is done, update
    assert apply_task_update(done, TaskUpdate(goal="new", plan=("x", "y"))) == TaskState("new", ("x", "y"), 0)
