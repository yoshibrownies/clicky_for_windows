# Reminders every 10 minutes

## Sub-features
- Spoken goal ("my goal is ...", `reminders.parse_goal_command`) or the focus file (`CLICKY_FOCUS_FILE`, default `~/Downloads/OS/context/current-focus.md`)
- Interval `CLICKY_REMINDER_MINUTES` (10), store `%LOCALAPPDATA%\Clicky\reminders.json`, tray Reminders submenu; no model call

## How to get to it (user POV)
Say a goal, or pick "focus file" in the tray's Reminders menu; a bubble appears every ~10 minutes.

## Driving it with pytest
`pytest tests/test_reminders.py tests/test_reminder_timer.py tests/test_gui_smoke.py -k remind`. Proof: `build_reminder`
text contains the goal, the store file round-trips, the timer fires through a fake clock. A real 10-minute wait is a user check.

## Gotchas
- The focus-file path is on the user's machine; tests use temp files. Never print the file's contents into a report beyond the reminder line.
