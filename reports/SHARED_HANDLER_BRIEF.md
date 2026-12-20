# Shared Handler Brief recipient proof

This Activity route uses an ordinary scene’s filed Facilitator opening. The opening’s original host and accepted, addressed human Pilot invitations must match the room roster, the native scene cast, and every target of one prepared native Brief. The native grant must name the current Handler and each original Pilot incarnation and controller. Each addressed Pilot signs their own **Allow this shared Brief** consent for that exact source and grant. Ordinary shared reply consent grants no Brief access.

The Handler can file the exact approved opening or wait. The chooser gets only those choices and the filed opening. Native authority commits the effect under a stable key derived from the original grant. The Activity reads the canonical receipt directly, so a reload or process restart can recover the same receipt without another filing. The original scene is the only recipient-facing Brief projection. It rechecks the addressed cast, roles, consent and Stop state, and the generic Handler notices omit this managed Brief. The scene still displays its ordinary opening through the existing transcript controls.

Role, audience, source and Stop changes invalidate queued or claimed Briefs. Withdrawal closes the one opportunity and hides any filed Brief receipt in that scene. An interrupted claim with no native receipt remains consumed, following the existing room worker policy.

## Remaining Handler review and native ownership

| Route | Current scope |
| --- | --- |
| Brief outside the verified shared opening | The original owner and the established review or native form retain authority. Private autonomous Briefs, incomplete audiences and other shared sources stay gated. |
| Escalate | The separately scoped signed Pilot report flow in PR #49 is eligible for its one original grant. Other escalation routes require their established review or original owner. |
| Support, Expectation, Punish, Mess with Status/Tags/Assets, Go Off-Duty | Reviewed or original-owner native forms. Required participants, execution choices, approved effects and periods remain separately owned. |
| Catch More Flies, Dress Them Down, Head to the Lab, Break Down, Rebel Sympathizers, Conditioning Phrases, Get Them Alone | Existing signature routes require their specific source, owners, witnesses, consent and subsequent choices. |
| Private Handler book Plays | The Mistress, Dogrunner, Scientist, Frantic, Insurgent, Trainer and Advocate routes retain their original private scopes and separate review. |
| Tracker Intercept, Tracker Voyeur, Contaminant Warp, Successor Advice, Casualty Parts | Existing specialist forms use the exact earned source and its authorized owner. |
| Required battlefield and Flirt counters | Their original native chooser and typed grant resolve them. |

The detailed UI and native inventory remains in [Handler Play routing](HANDLER_PLAY_ROUTING.md).

## Offline verification

Use the locked Python dependencies and built offline Discord SDK from the checkout.

```sh
export HARPY_ACTIVITY_LOOPBACK_ONLY=1
export PYTHONPATH="$PWD/src:$PWD/harpy-activity-lab:$PWD/tests:$PWD/tests/rules:$PWD/tools/offline_activity"
python -m pytest -q harpy-activity-lab/test_managed_shared_brief.py \
  harpy-activity-lab/test_managed_handler_scene.py::test_managed_handler_uses_one_filed_opening_without_director
```

The signed fixture covers both original recipients, an outsider and a neighboring campaign, one recipient withholding consent, a mismatched native target list, audience drift, Handler control drift, withdrawal, Stop/resume, retry and process reopen. It checks the native applied event count and verifies that the ordinary shared reply still works.

A separate loopback Chromium check used this same fixture. Both signed Pilot views showed **Allow this shared Brief**, both read the filed opening after consent, and one withdrawal removed the Brief receipt from the other Pilot’s readback.
