# Ordinary scene and Director acceptance

Base `f6e2334b4ce6d335fcfd7946b2db0df439cffe2f` includes Foundation Daily #40.
Implementation and fixtures are in `99c51899964badb859a0fab30700a9afc4d98e40`.
All characters and choices are synthetic. The Long Winter comparison uses only
the quality criteria. No campaign material or paid provider was used.

## What changed

A scene pause followed by resume left a pre-pause initiative draft visible for
approval on the base revision. The failing test observed a proposal where a stale
status was expected. The Director now includes the latest safety event for that
campaign and scene in the request revision. Scenes without safety events retain
their previous digest. The role packet discloses no safety history. Old requests
fail before generation and old proposals fail at review. A fresh request can
be prepared after resume. No new scheduling, delivery, or world authority is added.

## Evidence and limits

- **Voice and goals.** Two controller-confirmed Pilot dossiers at the same opening
  supply different private voices and agendas. One scripted provider choice offers
  a watch handover, the other waits. Neither needs a dialogue cue. The Activity
  scene routes reuse both proposals after reopening, reject the wrong reviewer
  and leave the timeline, dice and game state unchanged on approval. A facilitator
  still initiates this workflow. It does not demonstrate spontaneous posting.
- **Ordinary turns.** Loopback HTTP tests post to the relay, read the transcript,
  reopen the server and database, and submit the player's own scene choices.
  The clock advances through 119 and 120 seconds. The first Pilot line cannot
  wake another turn. Replaying the post and answers yields one roll and one
  follow-through. The worker receives a voice and the current cue. The later
  post explicitly supplies the name again, so this is no test of inferred memory.
- **Visible consequence.** A native Flirt question survives restart. Its human
  target supplies the answer. A new room cue then makes the corresponding
  follow-through available. Confirmation fulfills the obligation and shows a
  Personal Bond on the Activity roster. Declining leaves it pending with no Bond.
  Both show a completed action. The target's scene mail did not expose a separate
  final response receipt in this fixture. The unrelated Pilot cannot read that
  response. No projection permissions changed.
- **Safety.** A campaign Stop and resume before dispatch suppress the old room
  turn. Withdrawal and reconsent during a blocked draft discard its output.
  A new cue can still be answered. Separately, scene Stop invalidates open and
  drafted initiative across reopen. Withdrawal blocks approval of a new draft.

The HTTP harness injects synthetic enrollment, tag passes, fixed dice and a fake
transport. Player setup reads use the harness's local identity because it has
no Discord owner registry. The independent initiative checks use Activity's
scene adapter directly. Browser rendering, Discord sign-in, live workers,
full Play coverage and human assessment of voice, pacing and subtext remain
unverified. See [the decision evidence review](DIRECTOR_DECISION_EVIDENCE.md)
for the separate blind narrative comparison.

## Reproduce

Run from the repository root with Python 3.12 and uv.

```bash
bash tools/install.sh
export HARPY_ACTIVITY_ENGINE_ROOT="$PWD"
export HARPY_ACTIVITY_RUNTIME_ROOT="$PWD/.sites-runtime/offline-director"
export HARPY_ACTIVITY_LOOPBACK_ONLY=1
export PYTHONPATH=src:tests:tests/rules:harpy-activity-lab:tools:tools/offline_activity
.venv/bin/python -m pytest -q --tb=short \
  tests/test_director_scene_acceptance.py tests/test_director_initiative.py \
  tests/test_director_reactions.py tests/test_native_ai_pilot_initiative.py \
  tests/test_activity_shadow_readiness.py tests/test_director_decision_evidence.py \
  harpy-activity-lab/test_ordinary_scene_acceptance.py harpy-activity-lab/test_background_pilots.py \
  harpy-activity-lab/test_alternate_initiative.py harpy-activity-lab/test_mixed_ai_encounter.py
.venv/bin/mypy src/girlframe/services/director_initiative.py
```

Local results were **62 passed in 153.48 seconds** in the focused run, including
the mixed Harpy and Gorgon encounter. Ruff lint and format checks passed on
all three changed Python files. Strict mypy passed on the changed service.
The full repository suite was not run locally.
