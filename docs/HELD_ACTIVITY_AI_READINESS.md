# Private readiness for a held AI credential reload

This is a narrowly scoped handoff for the approved same-build credential
transaction. It does not add a route, credential installer, launch command,
or model test. The release stores a receipt in the existing private host gate,
not in a campaign database, public status, or launch logs. The host controller
must prove the gate directory and SQLite sidecars remain restricted to the
existing launch/operator identity and its authorized Windows administrators.

## Operator integration

The current host's sealed same-build transaction and ownership lock live in
the separately installed Windows controller, not the stock release updater.
Keep its ordinary update and reopen paths unchanged. For the optional
credential reload only:

1. Establish the normal verified seal, independent restore, absence of active
   participants, and its one-shot stop. Confirm the protected slot and bind
   the exact application and canonical campaign from the reviewed operation.
   While still holding the shared ownership lock and before launch, call
   **arm** with the existing gate, reservation key, SHA, seal digest,
   application, campaign and expected configured state. Keep the returned
   request in the protected recovery journal. Never print it.
2. Let the exact app launch normally while the gate is held. On its first
   heartbeat it checks its in-process provider binding, sole scope, and the
   canonical campaign policy through read-only SQLite. It does not contact a
   model service. A missing receipt fails closed, including when a prior
   build has no publisher.
3. At the optional final held check, pass that request and the existing
   independently observed process epoch/PID to **verify_held_ai_readiness**
   in the same native gate transaction that authorizes reopening. Do not
   substitute it for the original backup, process, environment, public held
   response, or admission checks. Qualification is specific to that hold,
   generation and nonce. Configured does not mean the provider accepted a key.
4. If the candidate fails, retain the hold. After restoring the verified
   previous slot and stopping any candidate, explicitly re-arm with the
   previous verified expected configuration and **replaces** set to the
   original request. Keep the rotated request in the protected recovery
   journal. A new generation must prove the rollback before admission can
   resume. Preserve existing rollback rules and never revert post-open data.

Ship as a reviewed code-only release first with the credential still staged
and assistance unchanged. A separate authorized controller integration on the
same verified host is required before the protected slot can be installed.
The stock deploy/scheduler path does not opt in to this receipt.

Focused checks use a real held loopback Activity and synthetic registered
campaigns, a dummy key and no outbound provider path. The simulated controller
seal in the tests is not a substitute for a Windows operator cutover rehearsal.
