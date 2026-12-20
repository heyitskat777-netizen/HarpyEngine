# Standalone Handler native dispatch

This follow-up is based on PR #45 at `cb475f0a0c0a11d4bf10a2ed227103f290310a90`. It adds a signed Activity reproduction and a focused Chromium entry point.

## Runtime contract blocker

`handler-play-start` creates a pending native grant for the original scene and target. It carries the selected Play and leaves the effect fields for the original Handler. The signed `handler-play-submit` action authorizes and applies those fields in one native transaction. Retrying the same signed action returns the existing receipt. The reviewed Director proposal has the same boundary: approval of the offer opens native work, and `GMOutcomeService.confirm` calls the native consumer immediately when the original owner signs the effect.

The managed Handler worker has a separate signed audience and control contract. Its current enrollment exposes `SAY` and `WAIT` on a consented source. A human operator can sign the native effect only while the Handler desk is assigned to that operator. Returning the desk to the bot fences the operator’s writes and invalidates the old dialogue scope. Fresh dialogue consent after handover resumes `SAY` and `WAIT`. It supplies neither native effect fields nor approval to apply them.

The signed reproduction uses Escalate the Situation. It files one real native effect as the assigned operator, verifies the same command receipt on retry, and prepares a second grant before returning control to the bot. The bot replies after all scene participants sign fresh dialogue consent. The unconfirmed grant remains pending and the existing effect stays private to its original recipient. An attempted submit from the former operator is rejected, including a replay of the already completed command.

A future standalone native consumer needs a durable approval that records the original Handler’s exact typed effect before application. Its scope must include the original scene, actor, audience and recipient authorization, current consent and safety, and an explicit handoff that preserves the original Handler’s choice across the control transition. A stable native command key must bind that approval to the eventual effect. Shared Brief still requires separate recipient proof.

## Reproduce

From this checkout, use the locked Python and Node environments and build the bundled offline SDK with `node harpy-activity-lab/build-discord-sdk.cjs`.

```sh
export PYTHONPATH=src:harpy-activity-lab:tests:tests/rules
python -m pytest -q harpy-activity-lab/test_managed_handler_native_dispatch.py
python -m pytest -q --runxfail \
  harpy-activity-lab/test_managed_handler_native_dispatch.py::test_signed_approval_can_leave_the_exact_effect_for_standalone_dispatch
node harpy-activity-lab/verify-mission.cjs /usr/bin/chromium --handler-play-filing-check
```

The second command fails with `EffectAppliedDuringApproval`, which is the targeted missing handoff. The normal suite records it as a strict expected failure. The Chromium entry point signs in synthetic accounts, completes enrollment, and opens the Handler Play form directly. It reaches the effect submit, rejects a Pilot’s attempt to file it, and verifies once-only application, recipient filtering, and rejoin. The broader Pilot Profile assertion remains in the full roster flow.
