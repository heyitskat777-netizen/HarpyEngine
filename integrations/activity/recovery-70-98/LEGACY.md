# Attended quarantine of one unidentified #70 admission

For the six-notice hold requiring separate controller qualification see [INBOX-HOLD.md](INBOX-HOLD.md). The default path below still rejects retryable cleanup.

Use only with installed `735228ac6b9fe0b9e63e688ac0c90faac1dc4897` and staged `12df2831fe26f2fc30544102d8dc25b71f366127`. Keep the kit outside both releases, control and runtime. Verify the delivered Git commit, LEGACY-SHA256SUMS and every listed file first. The separate exact-origin procedure in README.md remains unchanged.

**Owner decision.** Authorize a private offline maintenance and backup window separately. After review, decide whether to preserve one named UUID permanently as unknown and non-replayable while moving it out of the active writer count. The prior deployment authorization cannot authorize this migration. No one can infer dispatch, billing or completion from this UUID.

## Stop conditions before touching the host

1. Qualify this extension on an isolated Windows replica with both pinned packages and synthetic stores. Run both suites from LEGACY-TESTS.txt. Test actual Windows exclusions separately, including busy and disabled tasks, competing launchers, occupied port, live or inaccessible PID, denied enumeration, failed rollback rehearsal and controller refusal. The portable tests substitute Windows probes.
2. Hold the private controller's supported exclusive maintenance window continuously through verification and handback. Inhibit every launch and retry path including watchdogs, operator launches, gateway jobs and external workers. Preserve the approved controller configuration, grants and launch preimages privately. Verify no active grants, writer, worker or other mutable store outside the verified backup scope. Keep the Activity task disabled with zero instances. The tool never stops anything or changes a task.
3. Require established offline absence or an authorized cooperative shutdown followed by verified process, task, listener and writer absence. The #70 updater refuses a stop with inflight work (`activity_updater.py` authorize_stop and `windows/WindowsActivityTask.ps1` Stop-ExpectedActivity). The optional `mission_lab.py` input-close path is available only to an existing authorized supervisor that launched with that option and controls the input stream. Never retrofit it, force a stop, manually edit a row or use a heartbeat timeout as proof. **If only the refusing task bridge is available while serving, stop here.**

## Private case and evidence

Use the isolated controller Python from host.json (3.12.4 or newer), absolute local paths without links and a new case under an existing restricted private parent outside the kit and managed trees. Use the same exact lowercase 32-hex UUID throughout. Keep backups and evidence off Git.

```text
<python> -I -B <kit>/legacy_quarantine.py prepare <control> <case> <UUID>
```

Preserve both printed SHA-256 values in order, plan then inventory. Verify the gate snapshot and matching restore, native full runtime backup, isolated restore and old-engine open, SQLite integrity, foreign keys and store checksums. Check all campaigns and the original controller preimages. Preserve a rollback copy independently. Any changed, missing or unexpected store, concurrent activity or unverified recovery step ends this window.

Review inventory.json against all originals for the entire uncertain interval. The inventory contains counts and hashed references. It cannot determine origin or prevent replay by itself. Preserve three distinct authenticated local evidence extracts without credentials or private narrative.

* `isolation.proof` identifies this operation, exact plan, approved window, startup inhibition, exclusive ownership, absence probes and verified backup and rollback.
* `effects.proof` reconciles command receipts, events, notices and cleanup, gateway, provider and delivery records, all claims and accounting across every managed campaign. Include any external queues, unlinked attempts and unknowns. Preserve originals and counters even when no request can be matched. Never send a probe request to settle history.
* `nonreplay.proof` enumerates every uncertainty, including the unknown admission, its existing durable hold or upstream exclusion, responsible custodian and evidence that neither release nor any other consumer can reissue it. Verify exclusions survive restart, rollback, rebinding and any later role activation. Keep ambiguous manual work out of dispatch. Where linkage is missing, hold the entire affected scope. Require independent verification. If any hold is advisory only, a consumer can retry, or coverage is incomplete, **stop before review**.

For example, a consumed Pilot cue must remain consumed under the same binding. A finished notice can still have pending cleanup. An untouched scene request stays pending for owner review with no automatic handling or manual resubmission. Null generation fields do not prove no provider call. The scanner refuses retryable Bond attempts, outstanding automated Handler dispatches, pending posts, additional unresolved scenes and any outbox, external-effect or Director run rows. Resolve refusals separately without deleting evidence. The ledger is an audit record. Existing consumers do not consult it.

After authenticating evidence, create UTF-8 review.json only if all findings are true. Use lowercase SHA-256 over exact proof bytes.

```json
{"operation":"<UUID>","plan":"<plan>","inventory":"<inventory>","origin":"unknown","outcome":"unknown","writers":"absent-and-startup-inhibited","replayable_uncertainties":0,"residual_effects":"held-no-replay","proofs":{"isolation":"<sha>","effects":"<sha>","nonreplay":"<sha>"}}
```

```text
<python> -I -B <kit>/legacy_quarantine.py review <control> <case> <UUID>
```

Present the resulting decision digest, UUID, exact kit, backup verification, exclusions and remaining uncertainties to the owner. Require the owner's explicit authorization for that exact quarantine only. Authenticate independently and retain the original as owner-authorization.txt and its UTF-8 index as owner.json. File hashes bind bytes. The attended operator authenticates authority and evidence.

```json
{"operation":"<UUID>","decision":"<review digest>","action":"quarantine-one-unknown-legacy-admission-never-replay","source_sha256":"<owner-authorization.txt sha>"}
```

Only after that decision and with continuous exclusion, run once.

```text
<python> -I -B <kit>/legacy_quarantine.py apply <control> <case> <UUID> --approved-digest <review digest>
```

## Verify and hand back

Each command uses native watch and queue locks, exclusive non-listening loopback port 8799 and Gate.transaction. Review and apply also take immediate SQLite writer locks on every runtime database through the gate commit. The sole migration atomically transfers the one exact inflight ID into the single-use, trigger-protected maintenance ledger `attended_recovery_70_98` with status quarantined, unknown origin and outcome, retry false, holds and evidence pins. It leaves campaign history, accounting and queues intact.

On error or interruption retain exclusion. Inspect the gate read-only against the saved preimage. The original UUID and no ledger means no commit. Zero inflight and the exact ledger receipt means committed. Any other result requires incident review. Never rerun on uncertainty. Precommit failures roll back together. Physical restoration requires separate incident authority, preserved postimage and a verified matched backup including gate, controller and runtime. Never restore a single file into service or lose an existing quarantine.

Verify the receipt, original campaign and accounting checksums, task and controller state, unchanged release pair and effective no-replay holds again. Only then return control for authorized ordinary #70 startup with fresh presence and quiet checks. Require full native #98 preflight, current authorization, reservation, drain, new verified backup and restore, health and rollback checks. Stop on any refusal or lost hold. This procedure grants no launch, promotion or role activation.
