# Guided tasks and helper buttons

## Sub-features
- `[TASK:goal]`, `[PLAN]`, `[CHECK]`, step commands (done / back / skip), task panel with copy, open and read buttons
- `<copy label=...>` blocks, `[OPEN:...]`, `[READ:...]` (read a file and ask), paths checked off the GUI thread
- Task note carried in the user turn (`task in progress: ...`), never stored in history

## How to get to it (user POV)
Ask for a job on the computer ("help me set up git"); a panel with the current step and buttons appears.

## Driving it with pytest and the task probe
`pytest tests/test_task_panel.py tests/test_actions.py tests/test_file_reader.py tests/test_controller.py -k "task or action or read"`;
`scripts/check_tasks.py --self-test` (no cost) and `--replay <folder>` over saved replies (no cost). Live: `check_tasks.py --env ... --save <folder>` (costs).
Proof: tags parse into `TaskState`, the panel shows the step, the model never claims success without evidence.

## Gotchas
- The panel is hidden from screenshots; the model must be told (prompt does). Opening only things that already exist.
- Live probe has one flaky expectation ("exact-looking text in speech"); compare with a baseline run.
