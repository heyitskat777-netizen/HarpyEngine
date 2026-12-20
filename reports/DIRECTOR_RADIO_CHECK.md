# One ordinary NPC response in an offline Activity scene

Implementation `1a71dabbebf2d7c1b92f406844634c277e19a640` builds on
`f6e2334b4ce6d335fcfd7946b2db0df439cffe2f`. The [Director
design](../docs/AI_DIRECTOR_ARCHITECTURE.md) permits ordinary NPC speech
when the speaker has a reason, control, presence and knowledge. Here the
speaker is checking reception with a specific Pilot. The Director may only
acknowledge hearing that Pilot. The NPC makes no promise and reports no fact
about anyone else or the condition of the equipment.

## Try the fixture

From the repository root with Python 3.12 and uv, run the focused tests.

```bash
bash tools/install.sh
export HARPY_ACTIVITY_ENGINE_ROOT="$PWD"
export HARPY_ACTIVITY_RUNTIME_ROOT="$PWD/.sites-runtime/offline-director"
export HARPY_ACTIVITY_LOOPBACK_ONLY=1
export PYTHONPATH="$PWD/src:$PWD/tests:$PWD/tests/rules:$PWD/harpy-activity-lab:$PWD/tools:$PWD/tools/offline_activity"
.venv/bin/python -m pytest -q --tb=short harpy-activity-lab/test_director_radio.py
```

1. The fixture configures a disposable synthetic scene. All participants
   consent. Its NPC controller delegates the cast role using
   `scene-alternate-control`. This by itself grants no automatic speech.
2. Only the controller can call the offline engine method
   `NpcRadioCheck(app.session.context).allow_once(owner, key, scene, npc, pilot)`.
   This is a trusted setup step. It has no browser endpoint. The latest grant
   in that scene replaces any earlier one and covers the very next input only.
3. The Pilot posts “Local contact, radio check?” to
   `/api/director/{scene}/input` as in-character comms. A local facilitator
   invokes the normal `activity-review-run` endpoint. The worker has no
   eligible review at 119 seconds. At 120 it commits “I hear you.” without
   another controller decision. Nothing schedules a new worker or calls a model.
4. The original Pilot and the speaker's controller can recover one entry
   from `timeline`. The private GM `npc-hearing` receipt identifies the Pilot
   as the only listener. The bystander gets neither a reply nor the underlying
   claim in their role context. The speaker's contribution is a reported claim.
   Dice, resources and canonical game state stay unchanged.

## Boundaries and rollback

The grant requires an idle scene and a current, revealed, speaking ordinary
NPC. The engine checks the approved cast, scene, authorization, consent,
source, native communication path and absence of competing floor claims
inside review. A manual reaction, private channel, different Pilot, edit,
additional input, role withdrawal or Stop cancels this opportunity. Restoring
control, consent or play after Stop cannot revive the old permission.
Disable delegation to revoke a pending grant. The existing GM reference
archive can later retire the claim from the current projection while preserving
history. It cannot undo what someone already saw.

The review cursor, hearing, episode and reference share a transaction. An
injected failure after the delivery write rolls all four back. Reopening and
letting the lease expire allows one clean retry. Ordinary retries reuse the
existing episode. The reviewed Activity trial cannot grant this capability.

This is a deterministic, preauthorized response. It does not test improvised
voice or unrestricted independent initiative. No consequential speech,
world shifts, coercive choices, punishments or live publication are added.
Existing facilitator and native owner routes retain those decisions.

## Local evidence

The combined command below passed 62 tests in 127.49 seconds. The final
retirement assertions were added during that run and passed separately
with `-k interrupted`. Ruff lint and format checks passed for all four
changed Python files. Strict mypy passed for both service files.

```bash
.venv/bin/python -m pytest -q --tb=short \
  harpy-activity-lab/test_director_radio.py \
  harpy-activity-lab/test_alternate_initiative.py \
  tests/test_activity_shadow_readiness.py \
  tests/test_director_reactions.py tests/test_director_initiative.py
```

The HTTP test uses two synthetic loopback sessions. The third participant's
exclusion is checked at the Activity adapter and knowledge projections.
No live Discord sign-in, deployment or full repository regression was run.
