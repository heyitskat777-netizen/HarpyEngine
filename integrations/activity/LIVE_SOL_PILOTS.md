# Live Sol Pilots in The Cost of Victory

The ordinary verified Activity launcher can run the native Pilot worker for the
existing, channel-bound campaign. The worker uses the current native roster,
scene cast, and participant consent. Pilot comms have their own settings and Off
switch. Sol can reply, wait, or use the native Check Sensors workflow when the menu
permits it. Ordinary room transmissions still use the existing composer and storage
unless the sender explicitly selects AI Pilot comms.

## Enroll the production connection on MOTHDEN

1. Approve an OpenAI API project for The Cost of Victory and issue a restricted
   project service-account key for Responses. Confirm the approved project can
   return `gpt-6.2-sol` on the Standard tier (`service_tier=default`) with a
   synthetic prompt before sending any campaign content.
2. Use the Windows Activity service account's private launcher secret mechanism
   to inject `HARPY_ACTIVITY_LIVE_SOL_API_KEY` at process start. Keep the key
   out of chat, command lines, source control, and persisted plaintext settings.
3. Set `HARPY_ACTIVITY_LIVE_SOL_PROJECT` to the approved project ID and
   `HARPY_ACTIVITY_LIVE_SOL_CAMPAIGN` to the existing campaign registry ID.
   Set `HARPY_ACTIVITY_LIVE_SOL_PILOTS` to the native AI Pilot ID for the first
   check. Verify the approved project's spending and rate controls before enabling
   this launcher. It rejects the obsolete `HARPY_ACTIVITY_LIVE_SOL_DAILY_ATTEMPTS`
   setting. The separate Activity AI trial has its own durable attempt budget.
   The regular verified Discord Activity launcher takes `--pilot-worker`.

## Verify and roll out

Use the [guarded update procedure](../../docs/ACTIVITY_GUARDED_UPDATE.md) to
stage the exact verified release, confirm the current host can be drained,
verify a backup and restored copy, and check startup health. Keep the previous
verified release and rollback action available.

In a joined ordinary scene, the facilitator enables AI Pilot comms and prepares
the scene. Human participants opt in individually. The option to send
in-character AI Pilot comms appears when current consent and an eligible AI Pilot
are present. Use one existing AI Pilot for the first live check. Verify one
native result and one visible Activity transcript entry for an authorized
transmission and confirm that any human decisions remain with their owners.
After the check, set `HARPY_ACTIVITY_LIVE_SOL_PILOTS` to a comma-separated list
of the verified current AI Pilot IDs during the guarded restart. Future
enrollments require an explicit change to that list.

The facilitator can turn off AI Pilot comms. Campaign and scene Stop controls
also gate native writes. An uncertain provider result leaves the original
opportunity recorded without writing dialogue or retrying the cue.
