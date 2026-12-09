# Tray menu and clearing

## Sub-features
- Tray: Pay with, model, thinking, voice, Reminders, Clear screen, Version line
- Esc clears visuals and stops speech (`KeyTapWatcher`, `build_clear_controls` in `app.py`); tray "Clear screen" leaves speech playing

## How to get to it (user POV)
Right-click the blue triangle in the tray; press Esc while Clicky is showing marks or talking.

## Driving it with pytest
`pytest tests/test_gui_smoke.py tests/test_app_helpers.py`. Proof: menu actions emit their signals, `clear_all` reaches every visual, the Version line shows the commit.
Live tray: `doctor.py` shows the running commit; clicking the tray is the user's.

## Gotchas
- Every overlay window must stay click-through; the card and chips take the mouse but never keyboard focus (covered by tests, not by a real screen).
