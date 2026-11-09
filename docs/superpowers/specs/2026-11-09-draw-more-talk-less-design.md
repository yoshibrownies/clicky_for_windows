# Draw more (same talk): short drawing tags, a large sketch library, and starting early

Date: 2026-11-09 · Status: awaiting Yoshi's approval (builder-checked) · Size: project · Approach picked by Yoshi: B (short tags + play early)

## Intent
After trying the step/ring/link/card release live, Yoshi wants explanations that are mostly drawn: "Something should
always be going on visually", "too much talking and not enough drawing", "I want drawn explanations for what is being
explained in text". Code explanations in particular should animate what the code does (e.g. how code talks to a
database, how `.join` joins a list into a string). More than one card should appear when it helps. Step sketches
should actually show up.

Hard limit (Yoshi): longer waits are fine, but an answer must **never** take more than **15 seconds** to start.

## Evidence (live model gpt-6.1-terra via the Worker, 2026-11-09, no screenshot)
| Question | Visuals produced | Reply complete |
|---|---|---|
| pour-over coffee, step by step | 6 steps, **0 sketches** | 5.5 s |
| what `', '.join(names)` does | 3 notes, no animation | 4.0 s |
| how a web app talks to a database | 3 notes + 1 flat diagram | 4.5 s |
| compound interest + worked example | 1–2 animations, 2–3 steps, **1 card** | 10.5 s |

Spoken text was 470–810 characters each time. Root causes:
- Sketches are optional and the figure library has only 8 figures (person, head, lightbulb, clock, gear, eye, die,
  heart); the model skips rather than draw its own path.
- The prompt treats animations and extra cards as "when helpful"; the model takes the cheapest tag (a note).
- A full `<scene>` costs a lot of writing: each adds roughly 3 s, and **nothing plays until the whole reply has
  arrived** (`controller._respond` emits the reply only after the stream ends and the whole speech WAV is made).
  So "just ask for more scenes" would push answers past 15 s.
- Kokoro makes the whole answer's audio before playback (about 0.9 s per sentence), which also counts toward the wait.

## Goals
1. **Something visual for every sentence or step**: every reply draws throughout, not only at the start.
2. **Code is animated**: explanations of what code does show it happening (data moving, values changing, calls and
   replies), not just notes.
3. **Step sketches appear** on every step.
4. **More cards when it helps**: a worked example, a comparison, or the code-in-action goes on its own card.
5. **Talk the same amount as today** (Yoshi, 2026-11-09: "draws more and talks the SAME amount"): spoken answers stay
   about as long as now (~470–810 characters in the evidence); the extra drawing is added on top, not traded for speech.
6. **Never more than 15 s** from the end of the question (key released, or follow-up chip tapped) to the first sound.

## Non-goals
- A second model request (approach C, rejected: doubles cost, drawings lag, two answers may disagree).
- Changing the model or the Worker.
- Photos fetched from the internet at answer time (still deferred). Pre-loaded pictures shipped with Clicky are in scope (section 2).
- Hand-made topic-specific drawings or worked examples in the prompt (AGENTS.md: "do not overfit"). A large general
  icon library that covers many topics is fine: Yoshi asked for "a large library of pre loaded sketches or images".

## Anti-goals
- Answers that start later than 15 s, ever.
- Drawings that don't match what is being said at that moment.
- Visual noise: things moving that teach nothing, or overlapping text.
- Broken replies when a drawing tag is malformed (bad tags are dropped, never raised).

## Approaches considered
- **A. Prompt push only.** Quick, but each extra scene adds ~3 s, so only 1–2 more fit under 15 s. Not enough drawing.
- **B. Short drawing tags + play early (picked).** Ready-made motions the model asks for in one line, expanded by
  Clicky into scenes; playback starts as soon as the spoken part is in; long scenes stream in during playback; a hard
  15 s cut-off. Many drawings fit in the time; costs about the same per answer.
- **C. Second "illustrator" request in parallel.** Lots of drawing without delaying speech, but roughly double the
  cost against the US$10/month cap, drawings lag, and the two requests can disagree.

## Design

### 1. Short drawing tags (motion templates)
New inline tags, each **expanded by Clicky into an ordinary `Scene`** (`scene.py` objects with keyframes and start
times), so painting, rings, highlights, stills, the card queue and the buddy pen all work unchanged. Each plays as an
animation block on the current card, like `[ANIMATE]`. All parsing is whitelisted; a tag that doesn't parse is
dropped.

| Tag | Shows | General uses |
|---|---|---|
| `[MERGE:a\|b\|c => result \| with: ", "]` | the parts slide together, the glue appears between them, and they become the result | `.join`, string concatenation, summing, combining |
| `[SPLIT:whole => a\|b\|c \| at: ","]` | the whole breaks apart at the marker into the parts | `.split`, parsing, breaking a problem down |
| `[EXCHANGE:app -> database: SELECT items \| database -> app: 3 rows \| app -> browser: page]` | labelled boxes; each message travels along its arrow in order, as a small labelled packet | client/server/DB, function call and return, APIs, networks |
| `[CHANGE:total = 1000 \| total = 1050 \| total = 1102.50]` | one labelled box whose value updates step by step (the old value fades, the new one pops in) | variables in a loop, state changes, compound interest |
| `[COMPARE:label a = 3, label b = 7, label c = 5]` | bars grow to their values, labelled | comparisons, growth, results |

Rules (my calls, see "Calls"):
- Up to 6 short drawing tags per reply (`MAX_MOTIONS = 6`), separate from `MAX_ANIMATIONS` (4 full scenes).
- Labels ≤ 24 chars, ≤ 6 parts/boxes/steps per tag; numbers in `COMPARE` must parse as floats.
- Each expands to a scene of about 3–6 s (length scales with the number of parts), with object labels set so
  `[RING:label]` and `[HIGHLIGHT:label]` can point at its parts (e.g. `[RING:database]`).
- Full `<scene>` blocks stay for anything the templates can't show.

### 2. A large pre-loaded sketch library, and step sketches that actually appear
- Ship a **large open-licence line-icon set** with Clicky (Yoshi: "Feel free to add a large library of pre loaded
  sketches or images"). Pick: **Lucide** (ISC licence, ~1,500 consistent outline icons, each with search tags, e.g.
  `coffee`, `database`, `server`, `flame`, `timer`, `scale`, `filter`). Its single-stroke outline style matches the
  card's hand-drawn look. (My call; Tabler, MIT, ~5,000 icons, is the fallback if Lucide's licence or format blocks.)
- A one-off script (`scripts/build_icon_library.py`) converts the icon SVGs into Clicky's own path data (lines,
  curves; arcs/circles/rects approximated into curves) and writes one data file in the repo
  (`clicky/icon_library.json`, plus the licence text). Nothing is downloaded at run time. The download of the icon
  package during the build needs Yoshi's go-ahead (part of approving this design).
- **Lookup by meaning, not exact name**: a sketch or figure name is matched against icon names and tags
  (`coffee cup` → `coffee`, `heat water` → `flame`/`kettle`), with a plain best-match score and the existing 8 hand-made
  figures kept. So the prompt does not list 1,500 names: it says "name the thing in 1–2 words" and Clicky finds the
  closest picture. Unknown words fall back to the generic marker below.
- Icons can be used everywhere a figure can: step sketches, scene `icon` objects, and the short drawing tags (e.g.
  `EXCHANGE` boxes show a matching icon above their label: app → laptop, database → database).
- The prompt requires a sketch on **every** step (1–2 words naming the thing), or a tiny `path:` drawing.
- If a step still arrives without a sketch, the card draws a small generic marker (numbered dot trail) instead of
  nothing, so steps never look bare. (My call.)

### 3. Prompt: draw throughout, same amount of talk
- Every sentence or step gets a visual (a note, step, ring, link, short drawing tag or scene) placed right after it.
- Code questions: show the code doing its job with a short drawing tag (`MERGE`/`SPLIT`/`CHANGE`/`EXCHANGE`) or a
  scene, and use `[LINK]` to tie it to the code on screen when the code is visible.
- Use a second card for a worked example, a comparison, or code in action.
- Keep the spoken answer as long as today (no new length limit); add the drawings alongside it.
- Prefer short drawing tags over full scenes; full scenes only when no template fits.
- Examples updated: one code example (`.join` with MERGE + LINK), one systems example (EXCHANGE), one procedure
  (STEP with sketches on every step), one worked-example-on-a-second-card. All parse (tested).

### 4. Start playing early
Today the controller waits for the whole reply and the whole speech audio before anything plays. New behaviour:
- **Spoken part complete** = the first `<scene` block starts, or the stream ends. At that point the controller
  builds the visual plan from the text so far, and as soon as the speech audio is ready, emits the reply and starts
  playback (speech + visuals), even while scene blocks are still streaming.
- An `[ANIMATE:name]` whose scene hasn't arrived yet becomes a **pending** animation: the card reserves its slot (a
  faint placeholder panel) but **does not hold the write queue** — later notes, steps, rings and short drawings keep
  going in time with the speech. When the scene arrives (new controller signal carrying name + JSON, on the GUI
  thread), it plays in its reserved slot straight away. If it hasn't arrived by speech end + 2 s, the placeholder is
  removed (the card closes the gap). A ring/highlight aimed at a pending scene's label waits for it the same way, or
  is dropped with it.
- Short drawing tags never wait: they are inline and expand instantly.
- History still records only what was heard (`heard_part`), with scene JSON left out, as today.

### 5. The 15-second cut-off
- Clock starts when the question ends (push-to-talk released, or a typed/chip question sent).
- At 15 s, if playback hasn't started, Clicky starts with what it has: the spoken text up to the last complete
  sentence and the visuals placed in it; the rest of the reply is ignored (logged). If there is no complete sentence
  yet, it says a short holding line ("still thinking, one moment") in the Windows voice and keeps going when ready —
  this counts as starting. (My call.)
- The cut-off lives in the controller's reply path, so it applies to every voice (Kokoro, ElevenLabs, the Windows
  voice) and to the no-voice path (the answer is shown by 15 s).
- After a cut-off the model stream is **not** cancelled: it keeps going so scenes for `[ANIMATE]` tags already in the
  spoken part can still arrive; text after the cut point is not spoken. A holding line and the late answer belong to
  the same reply and the same history entry.
- **Speech audio**: if Kokoro would push the first sound past the limit, speak sentence by sentence (make the first
  sentence's audio first, start it, make the rest while it plays). The build includes this when the live timing
  check shows the whole-answer audio is the bottleneck (expected with Kokoro at ~0.9 s/sentence); otherwise it's
  recorded as not needed. With several clips, playback progress is one combined 0–1 value across all of them
  (weighted by each clip's text length until its duration is known), so `heard_part`, history cut-offs and visual
  timing keep their current contract.
- Log the timings of every answer (question end → spoken part complete → audio ready → first sound → reply
  complete) so the limit can be checked from the log.

## Checks
- Unit tests: each short tag parses and expands to a valid scene (labels present, durations in range, bad bodies
  dropped); limits match the prompt; prompt examples parse and use real figure names; pending animation plays when
  its scene arrives and is dropped after the deadline; early playback starts before the stream ends; the 15 s
  cut-off fires with a fake clock; heard_part unchanged.
- Live check (scripted against the Worker, same four questions plus "how does a for loop add up a list?"):
  - visuals per sentence ≥ 1 on average; every step has a sketch; code questions contain a short drawing tag;
  - the worked-example question opens a second card;
  - spoken text about as long as today's (≈ 470–810 chars), not shorter;
  - time to first sound (including Kokoro) < 15 s on every question, from the timing log.
- Rendered screenshots of each short tag mid-animation and at the end.
- If the live check misses on model behaviour (talk much shorter or longer than today, missing sketches, no second card), tune the prompt up
  to three rounds; then ship with the measured numbers reported, and list what still misses. The 15 s limit is the
  exception: it must pass on every question before shipping.

## Calls I made (Yoshi didn't decide these; check them)
- The five templates (MERGE, SPLIT, EXCHANGE, CHANGE, COMPARE) and their syntax; up to 6 per reply.
- Lucide as the pre-loaded icon library (Tabler fallback), matched by name/tags; a generic marker when nothing matches.
- Spoken length unchanged from today (Yoshi's direction).
- A pending animation waits until speech end + 2 s, then is dropped.
- At 15 s with no complete sentence: a short holding line in the Windows voice.
- Sentence-by-sentence speech only if the live timing shows it's needed; progress then combines across clips.
- A pending animation reserves its slot but never holds up later drawings (reviewer: holding would put drawings
  behind the words).
- After the 15 s cut-off the stream keeps running for scenes; the cut-off covers every voice and the no-voice path.
- Model-behaviour misses get up to three prompt-tuning rounds, then ship with numbers; the 15 s limit never ships failing.

## Left to the builder
Exact motion curves and timings within the ranges above, figure outlines, colours from the existing palette, how the
pending placeholder looks, and where the timing log lines go.
