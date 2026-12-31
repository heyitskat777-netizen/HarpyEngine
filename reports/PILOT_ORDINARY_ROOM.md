# Ordinary Activity room Pilot bridge

Local source candidate, based on `840793a9f8593a4383eefb37018505b3f2b7fd33`.
The launcher must enable the existing worker and supply a trusted, local, side-effect-free
`pilot_worker_resolver(runtime)`. It runs at post admission and worker polling. Return a
`PilotBinding` for the actual scene, store and enrolled actor. No startup, provider, grant,
or session behavior changed here.

## Data flow and boundaries

- The ordinary `foundation-ui.js` composer sends `{target,text}` with an idempotency key to
  `POST /api/player-setup/room-post`. The managed campaign handler checks the role and
  session. `PlayerSetup.perform` checks the active sheet and enters the native scene.
  `ActivityRecords.post_dialogue` appends the human line. Only a new ordinary post gets
  the callback that can add a cue in the same Activity SQLite transaction. No history
  scan, Director input copy, DM, impersonation or introduction capture.
- Relay uses its native channel. Named rooms use their own room-channel mapping and
  participant list. A named room's engine Handler can be absent from its transcript.
  Require current Activity observation policy and consent via `PilotQueue.scope`,
  active participants, current cast, communication, scene and campaign safety,
  and a single unambiguous Pilot binding. Missing prerequisites leave the post alone.
  This bridge never joins a Pilot, accepts invitations or grants consent.
- FIFO within ordinary room dialogue. The latest post starts the quiet window
  (at least 120 seconds). WAIT leaves the next entry eligible. SAY covers the burst.
  Claims are durable before choosing. An uncertain claim is never retried and holds
  that burst. New input invalidates late delivery and permits progress. A changed
  source, scene revision, audience, actor, lock, consent or safety epoch fences the
  reply. No model work runs inside the database transactions.
- Only WAIT and SAY are offered. SAY uses the same native `_append_dialogue` writer
  and scene notification hook. The reply and outcome commit together in
  `activity-records.sqlite3`. The ordinary `GET /api/rooms/{room}/transcript` renders it.
  This is Activity transcript persistence only. No Discord channel send or real
  notification delivery was attempted or proven.
- Chooser handoff for ordinary and reviewed initial cues: `Menu.observed_speech`
  carries the other character's opaque `speaker_id`, visible `display` callsign and
  `text`. Treat all three as observed data. First-person speech belongs to that
  speaker. `heard` retains the same text for compatibility. Do not duplicate it as
  instructions. The ordinary composer has no formal decision fields. Reviewed
  take-point composer metadata is human-only. The Pilot receives only audible
  speech, with no private choice, consent or account records. Provider serialization
  and model behavior require separate verification.

## Offline checks

Used existing Python 3.12 packages with this worktree first on PYTHONPATH
(`src`, `tests`, `tests/rules`, `tools`, `harpy-activity-lab`). The offline uv cache
lacked Pillow, so no package download was attempted. Browser check used the installed
Chrome and Playwright Core via HARPY_ACTIVITY_TEST_CHROME and HARPY_ACTIVITY_TEST_PLAYWRIGHT.
The browser harness mounts the stock Foundation composer and transcript in the app shell
and routes requests to the real managed HTTP handler in memory. Synthetic VerifiedSession
objects start after sign-in. OAuth, SDK and real guild role refresh were outside this check.

- `python -B -m pytest -p no:cacheprovider -q --tb=short harpy-activity-lab/verify_pilot_room.py harpy-activity-lab/test_activity_pilot_room.py harpy-activity-lab/test_activity_pilot_worker.py` passed 28 checks in 89.08s.
- Added pending-burst cold reopen coverage. `python -B -m pytest -p no:cacheprovider -q --tb=short harpy-activity-lab/test_activity_pilot_room.py -k pending_burst` passed 1 check in 9.53s, 11 deselected.
- Ruff check and format check passed on eight changed Python files. Node syntax check
  passed on `verify-pilot-room.cjs`. Focused local evidence only.

The browser saw one human line and one TALLY reply after reload. Additional checks
covered wrong-role rejection, private and unrelated rooms, a separately invited named
room, replays, withdrawal, edit, Stop, Off, interruption, receipt rollback, newer input,
cold reopen, FIFO, and attributed first-person refusal. The edit test changed a synthetic
stored row because the ordinary composer has no edit endpoint. No real model case was run.

## OPEN remains separate

The pre-existing room creation path still has a split between creation in Activity
storage and the engine's OPEN outcome. It needs independent reconciliation after an
interruption. Atomic dialogue delivery does not prove room creation recovery.
