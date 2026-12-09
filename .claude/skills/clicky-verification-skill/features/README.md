# Clicky feature map

One file per user-facing feature: what it is, how the user reaches it, how an agent drives it, what proves it.

| Feature | File | Cheapest honest proof |
|---|---|---|
| Ask by voice, get a spoken answer | [ask-and-answer.md](ask-and-answer.md) | `tests/test_end_to_end.py` + `tests/test_controller.py` |
| Drawings: cards, steps, scenes, marks | [visual-explanations.md](visual-explanations.md) | `scripts/render_reply.py` + PNGs |
| Guided tasks and helper buttons | [guided-tasks.md](guided-tasks.md) | `scripts/check_tasks.py --self-test` / `--replay`, `tests/test_task_panel.py` |
| Reminders every 10 minutes | [reminders.md](reminders.md) | `tests/test_reminders.py`, `tests/test_reminder_timer.py`, `reminders.json` |
| Tray menu and clearing (Esc) | [tray-and-clear.md](tray-and-clear.md) | `tests/test_gui_smoke.py` |
