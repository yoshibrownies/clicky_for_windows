# Ask by voice, get a spoken answer

## Sub-features
- Push-to-talk (hold Win+Alt) with live transcript (AssemblyAI), screenshot of every monitor, streamed answer
- Backends: `subscription` (local `claude` CLI, default) and `api` (Worker `/chat` for Claude, `/chat-openai` for `gpt-*`)
- Speech: Kokoro sentence clips (default), ElevenLabs via Worker, Windows voice fallback; 15 s answer rule
- History keeps only the heard part of a reply (`CUT_OFF_MARKER` when interrupted)
- Typed questions (`CompanionController.ask_typed`, used by follow-up chips)

## How to get to it (user POV)
Hold Win+Alt, speak, release. The buddy triangle flies to what it mentions and the answer is spoken.

## Driving it with offscreen pytest
`pytest tests/test_end_to_end.py tests/test_controller.py tests/test_services_backend.py tests/test_openai_client.py tests/test_claude_client.py`.
Proof: the fake Worker recorded the `/chat` body (system prompt, screenshots, transcript), the fake player got clips,
the controller ended `IDLE`, and `history.as_messages()` holds the transcript only. For the live path ask the user to do it.

## Gotchas
- The subscription CLI's system prompt is fixed at process start: per-question prompt text rides in the turn (`claude_cli_client.build_cli_input`).
- The mic, hotkey and speaker are never exercised offscreen; say so.
