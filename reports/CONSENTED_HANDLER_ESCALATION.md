# Consented Handler escalation

This follow-up uses the managed Activity’s signed **Ask Handler** entry point. Its first proof uses a human Pilot’s own latest transmission in an ordinary room with the enrolled Handler as the only counterpart. The original Handler prepares a native scene-bound Escalate grant for that Pilot through the normal Handler desk. With the enrolled Handler on duty, the Pilot selects the transmission under **Report** and authorizes one response through that grant.

The request records the original Activity transmission and work receipt, conversation floor, current Pilot and Handler incarnations, scene binding, activation, Handler controller revision, consent policy revision, Stop revision and native grant. A private engine audit record ties that exact scope to the signed Pilot. The worker receives a choice between waiting and escalating. The original grant supplies the only Play and target. The provider can propose the Handler’s account, the change and its stakes. Native Handler Play authorization and submission still validate and commit the effect.

The same room keeps its existing single opportunity. Withdrawing the filing, changing the current speaker’s transmission, transferring Handler control, changing the scope or pressing Stop invalidates pending execution. Pause and resume advance the Stop receipt, so an old result cannot become current again. The native command key derives from the signed work ID. If the engine commits before the Activity acknowledgement is saved, the next worker instance recovers that receipt without generating or applying again. An interrupted claim without a native receipt stays claimed, following the existing one-opportunity policy. A file receipt is shown to the original actor, and the effect uses the existing Handler Play notice projection. Shared Brief has no route through this handoff.

`PilotQueue.head` requires the original cue author to be a human Pilot. `NpcDeliveryService.deliver_pilot` requires that original cue author as the delivered reply’s recipient. An AI-to-AI continuation from the integration rehearsal needs an explicit Handler-addressed native delivery and a consent receipt for that audience. The signed Pilot-initiated path proves native dispatch and recovery while preserving the existing delivery audience.

## Reproduce

Use the locked Python dependencies and built offline Discord SDK from the checkout. Run the following with the synthetic loopback fixtures.

```sh
export PYTHONPATH="$PWD/src:$PWD/harpy-activity-lab:$PWD/tests:$PWD/tests/rules:$PWD/tools/offline_activity"
export HARPY_ACTIVITY_LOOPBACK_ONLY=1
python -m pytest -q harpy-activity-lab/test_handler_escalation_handoff.py
```

The tests cover duplicate requests, original and wrong grants, an attempted substitute transmission, recipient filtering, withdrawal, Stop followed by resume, process reopen and lost acknowledgement after native commit.

With the lab’s locked npm dependencies and Chromium installed, run the signed browser check in isolation.

```sh
HARPY_ACTIVITY_HANDLER_BROWSER=1 HARPY_ACTIVITY_TEST_CHROME=/usr/bin/chromium \
  python -m pytest -q harpy-activity-lab/test_handler_escalation_handoff.py -k browser
```
