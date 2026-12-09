# Features picked from Sam's Ezra/Clicker comparison (Yoshi, 2026-12-09)

Source: the comparison of github.com/SamSto4/Clicker (Mac app "Ezra") and github.com/SamSto4/ezra (Python agent).
Item numbers below are the comparison's numbers. Yoshi's calls are quoted; everything marked *(default)* is mine and can
change. The whole job is general: nothing here may be overfit to one example (Yoshi: "do not overfit").

## Yoshi's calls

| # | Item | Call |
|---|------|------|
| 1 | Actions (open apps, links, files, timers, reminders; safe ones at once, risky ones ask) | take |
| 2 | Quick commands (no model call, no screenshot) | take |
| 3 | File editing (diff card, yes, backup, Recycle Bin, undo) | take |
| 4 | Dictation | asked "should this be implemented?" → answered in chat (recommend no) |
| 5 | Typed chat panel | no |
| 6 | Follow-up listening | no |
| 7 | Saved notes and profile facts | take, **super minimal** |
| 9 | Standing context box | asked "what is it useful for?" → answered in chat |
| 10 | Persona | take |
| 11 | Spotlight | take, **light**; **remove it if it adds more than 1 s** |
| 12 | Pointer snap | take |
| 13 | Code and table rows in cards | take |
| 15 | Worker limits | "as a daily cap this is fine" → daily cap only, no app token *(default)* |
| 16 | Keyword skills | take |
| 17 | Prompt caching | take |
| 18 | Test harness | "you decide" → decision below |
| 8, 14, 19–27 | not mentioned | not taken (27 and a light 20 are my suggestions, still open) |

## Decision on 18 (the test harness)
Take the small part, not the harness. The new features make prompt injection a real risk: text on the screen or inside a
file could say "open this link" or "edit that file". So every build phase that adds a side effect also adds a set of
injection cases to `tests/` (screen text and file text that tries to trigger an action must trigger nothing) and a few
questions in the live probe (`scripts/check_tasks.py` style). Skipped: hidden holdout scenarios, fixtures of screenshots,
a leaderboard. Reason: Clicky has no one else writing prompts against it; the offline tests and the probe already cover it.

## Constraints that shape every phase
- **The subscription CLI is started with a fixed system prompt** (`claude_cli_client.start_cli_process` writes it once).
  So "keyword skills" cannot change the system prompt per question. Skills go in the per-question note (the same place
  the task note goes), and the fixed prompt shrinks to the always-needed core plus a pointer line.
- **15 s answer rule** (`ANSWER_DEADLINE_SECONDS`): a smaller prompt helps; nothing added may slow the first sound.
- **Every side effect needs a click, except what Yoshi has just allowed**: item 1 deliberately changes that for a closed
  safe set *(default below)*; everything else still asks. Side effects happen only in `press_*`-style entry points.
- No API keys anywhere. No new heavy dependency: `comtypes` (small, MIT, lazy import like Kokoro) only for pointer snap
  *(default)*; Recycle Bin and app launching use `ctypes`/`os.startfile`, not new packages.
- The Worker is deployed by Yoshi's yes only (deploying is a check-in trigger).

## Phases (each ends with full tests, ruff, a live probe where the model is involved, and a review)

### Phase A: prompt foundation (items 16, 17). First, because every later feature adds prompt text.
- A1 skills: `prompts.py` keeps the core (voice, pointing, step/ring/link/card basics, the 15 s rules). Drawing/animation/
  3D scene, card details, task helpers and (later) actions/notes get their own sections, chosen per question by simple
  keyword rules on the transcript (`skills.py`, pure, tested), and sent in the user message note.
  A "when unsure, include" rule: a wrong skip costs a worse answer, a wrong include only costs tokens.
- A2 caching: on the Claude/Worker route add `cache_control` to the system block (and to the stable prefix of history);
  OpenAI route is automatic (check it is not defeated by a changing prefix); subscription route: the CLI caches itself,
  just keep the prefix stable. Measure the cached-token numbers before and after with the live probe.
- Gate: the existing drawing and task probes score the same as before (13/15 task probe, 5/5 drawing) with the skills moved.

### Phase B: small and local (items 10, 7, 13, 12, 11)
- B1 persona (10): name, style (short/casual/formal), "call me …". Settings file + tray submenu; only the per-question
  note changes, never the fixed system prompt.
- B2 notes (7, minimal): "remember X" / "forget X" caught locally like the goal command (no model call), one JSON list,
  at most 20 lines of 200 characters, secrets refused by `mask_secrets`, sent in the note, tray item "Notes…" lists and
  deletes. No profile extraction, no automatic memory, no compaction.
- B3 code and table rows in lesson cards (13): `[ROW:code:…]`, `[ROW:table:a|b;c|d]`, limits tested against the prompt.
- B4 pointer snap (12): after the model's point, ask Windows UI Automation for the element under it; snap to its centre
  only if it is small (under 200×80 px) and contains the point; never read its text. Falls back to the raw point.
- B5 spotlight (11): `[SPOTLIGHT:x,y,r]`, a dim layer with a circular hole, opacity 0.3 *(default, "lightly")*, click-
  through and capture-excluded like the other overlays, cleared with the marks. **Gate:** time from reply start to the
  first visual with and without it on the live probe; if it adds more than 1.0 s it is removed (code and prompt).

### Phase C: doing things (items 1, 2, 3)
- C1 action executor (1): one module with a closed set of tools and a fake for tests. Safe, run at once *(default)*:
  open an app by name from the Start Menu list, open a link to a well-known site or a web search, set a timer, add a
  Clicky reminder (kept in Clicky, shown as a bubble and a Windows toast; Windows has no system Reminders API).
  Needs a yes on the panel: any other link, opening a file, anything that runs a program that is not a Start Menu app.
  Honesty rule: Clicky only says "opened X" after the executor reports success.
- C2 quick commands (2): an exact grammar ("open <app>", "set a timer for N minutes [for X]", "stop the timer",
  "remind me in N minutes to X") handled in `controller` before any capture or model call, like the goal command.
- C3 file editing (3): only inside folders Yoshi lists in settings (none by default = feature off). The model proposes
  `edit`/`new`/`delete`; the panel shows a diff; written only after a click or a spoken "yes"; backup first, delete goes to
  the Recycle Bin (`SHFileOperation` via ctypes), one undo for the last change. `actions.safe_local_path`, the secret-file
  refusals and `file_reader` masking apply; editing a refused file type is refused.
- C4 injection cases (18-lite) for C1–C3 as above.

### Phase D: Worker (item 15) — BUILT, NOT DEPLOYED (checked locally with wrangler dev: 429 at request 601, tts at 60,001 chars)
- Daily cap on the Worker: 600 `/chat` + `/chat-openai` requests and 60,000 `/tts` characters per UTC day, answered
  with HTTP 429 and a short body the app turns into one spoken/bubble line; fails open if the counter is unreachable.
  Counter in a Durable Object (as Sam did; free-plan friendly). Offline checks like Sam's `dailyCap.check.ts`.
  `AGENTS.md` says the upstream routes stay unchanged: the cap is a wrapper in front of them, and AGENTS.md gets a line.
  **Deploying it needs Yoshi's yes.** Note: the subscription backend never touches `/chat`, so the cap only guards the
  API routes and `/tts`.

## Order and why
A → B (B1, B2, B3, then B4, B5) → C (C1, C2 share a module; C3 after) → D. Phase A first because it shrinks the prompt that
B and C then grow. D can be built any time but waits for a deploy yes.

## Open decisions (defaults used unless Yoshi says otherwise)
1. Dictation (4): not built.
2. Standing context (9): not built; persona + notes + the focus file cover most of it.
3. App token on the Worker: not built (only the daily cap).
4. `comtypes` as a dependency for pointer snap.
5. "Reminders" = Clicky's own, not Microsoft To Do or Outlook.
6. Which safe actions run at once (list in C1).
