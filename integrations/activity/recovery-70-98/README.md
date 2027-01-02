# Attended recovery of one abandoned MAIN operation

**Offline candidate for separate owner authorization.** Keep this kit outside all installed trees. Never put it in a scheduled task. No campaign mutation, replay, stop, restart, grant, release selection or promotion is implemented here. This kit does not authorize any of those actions.

Only for installed `735228ac6b9fe0b9e63e688ac0c90faac1dc4897` and staged `12df2831fe26f2fc30544102d8dc25b71f366127`. Both manifest hashes are pinned in recover.py. The Gate implementation is identical. It saves a random UUID4 hex value alone. Neither a stale heartbeat nor a new epoch tells you which request ran or whether it committed.

## Before the window

1. Verify the Git commit against the independent delivery receipt and check SHA256SUMS. This Git copy retains the reviewed recovery script byte for byte. The synthetic tests now allocate fresh identifiers at runtime. Qualify the exact script on a disconnected Windows replica first, including the disabled task, active task, listener, PID and denied-probe cases. For the bundled synthetic test use the controller Python with the old engine's installed dependencies and a directory containing both unmodified SHA-named package folders. Run `python -I -B test_recovery.py <release-parent>`. This uses disposable synthetic stores, substitutes task and listener checks and never contacts a provider.
2. Independently establish the exact UUID and interruption from retained evidence. Check the controller journal, interrupted commands, campaign events, post intents, deferred work, reset and background workers, Discord effects, provider attempts and delivery receipts. Include every possible writer across the full unaccounted interval and every managed campaign. Evidence must identify the exact abandoned slot and account for all possible effects. The same UUID surviving two epochs alone is insufficient. A missing source link, uncertain dispatch, pending claim, unexplained charge, missing outcome or conflicting evidence means **hold**. Preserve everything. Do not submit another request to find out.
3. Obtain explicit authority for an attended maintenance window and private backups before touching the host. Keep the native controller's external exclusion in force throughout. Verify its own preimages, script and launch paths, inactive grants, campaign storage and lack of competing launchers or writers. Use only an approved cooperative shutdown or an already verified offline host. Never force a stop to make this check pass. If normal shutdown cannot establish absence, stop here. Leave the service task disabled and all startup paths inhibited under that authorization until the final checks. The kit never changes a task.

## During the window

Use the pinned controller Python in host.json, version 3.12.4 or later. Use absolute local paths without links. The new case directory must be under an existing access-restricted private parent on fixed storage outside runtime, control and release trees. Keep the case and backups local. They may contain sensitive data.

```text
<python> -I -B <kit>/recover.py prepare <control> <case> <exact-32-lowercase-hex-UUID>
```

The command creates a private plan, a gate backup and independent restore, and a native runtime backup verified by the #70 engine against an isolated restore. It prints the plan digest. It refuses a different pointer, active reservation, fresh heartbeat, nonempty player-post pending journal, mismatched post generation, extra UUID, prior recovery, or inconsistent stores. Each command takes watch.lock, queue.lock, an exclusive non-listening port reservation and Gate.transaction. The operator must separately hold any additional private controller lock. A disabled service task with zero instances, absent PID, no matching Activity or updater process and no 8799 listener are checked again before commit. Do not run between automatic restarts.

In the case, preserve four distinct reviewed local evidence extracts named operation.proof, commands.proof, provider.proof and maintenance.proof. Keep credentials and private text out. The operation evidence must contain the literal UUID. Each extract needs a matching UTF-8 JSON review named <category>.json with exactly the following fields.

```json
{"operation":"<exact UUID>","category":"<category>","plan":"<prepare digest>","finding":"<review outcome>","source_sha256":"<SHA-256 of matching .proof bytes>"}
```

| Category | Acceptable verified finding |
|---|---|
| operation | abandoned-exact-operation |
| commands | no-dispatch or all-reconciled |
| provider | no-dispatch or all-reconciled |
| maintenance | exclusive-window |

The attended reviewer authenticates these records and determines their meaning. File hashes only bind the reviewed bytes. No-dispatch requires positive evidence of no dispatch. All-reconciled requires confirmed terminal outcomes and no replay, retry or unresolved delivery. The older aggregate attempt count cannot establish this. Do not create a positive finding merely to satisfy the parser.

```text
<python> -I -B <kit>/recover.py review <control> <case> <UUID>
```

Return the exact decision digest, UUID, kit identity, reviewed findings and backup verification to the owner for specific retirement approval. Retain the authenticated approval as owner-authorization.txt and the following index as owner.json. The index cannot substitute for actual authorization. An earlier approval to deploy #98 is insufficient.

```json
{"decision":"<review digest>","operation":"<UUID>","action":"approve-retirement-only","source_sha256":"<SHA-256 of owner-authorization.txt>"}
```

Only after this authorization and with uninterrupted exclusion, run once.

```text
<python> -I -B <kit>/recover.py apply <control> <case> <UUID> --approved-digest <review digest>
```

The tool obtains immediate writer locks on every runtime SQLite database during the change. It records the exact preimage and backup pins, UUID, review findings, evidence and authority digests in the single-use append-only maintenance table `attended_recovery_70_98`. Only the corresponding inflight row is retired in the same transaction. No quiet, reservation, command, queue, campaign or grant record is altered. Trigger protection is application-level. Retain the case independently.

## Failure and handback

Before commit, a failed check rolls back ledger creation and retirement together. An interruption or missing success output is an unknown outcome. Keep exclusion, inspect the gate read-only and compare to the saved plan. Original UUID and no receipt means no committed retirement. Zero inflight and the exact committed receipt means the change already occurred. Any other state requires attended incident review. Never automatically retry, edit rows manually or overwrite the gate from a backup. A damaged store requires separately authorized recovery with the full matched backup and preserved postimage.

After success independently verify the receipt, unchanged campaign checksums and controller state. Return to the native operator for the approved #70 startup and a fresh guarded #98 preflight, full quiet period, drain, fresh backup and restore, exact health and rollback checks. The recovery receipt is never a release grant. If interrupted, preserve the window and ask the owner how to proceed.
