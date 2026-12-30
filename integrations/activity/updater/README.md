# Standalone Activity channels

This controller is a separate installation. It cannot authorize an existing native
transition. Do not point it at an existing service, control directory or live stores.

## Publisher

Use Python 3.12 and a separately maintained cryptography installation with Ed25519
support. Keep channel.py and its four pinned MAIN helpers (activity_release,
activity_maintenance, activity_player_posts, activity_updater) together in the
repository layout, outside downloaded releases. The protected publisher imports
channel.publish(folder, package, evidence, sign) with Path arguments and an
Ed25519 signing callback returning bytes. Never expose the signer to build jobs.
Serialize publishing per track. Only the protected qualification job may supply
the evidence file. The function validates the package against that decision,
it does not decide whether a CI run passed.

    {"channel":"MAIN","policy":"accepted-human-player-post-v1","sequence":1,
     "run":"verified-workflow/run/attempt","result":"qualified",
     "sha":"<40 hex>","package":"<sha256 of inner activity zip>"}

Require the exact protected main workflow and its successful applicable checks,
including superseding major qualification. Require a separate protected private
BETA job and signer for offline-drain-v1. Qualify each release against the
installed launcher, storage and reversible migration contract. A promotion
requires new MAIN qualification. Publish immutable digest ZIPs before the signed
MAIN.json or BETA.json. Keep sequences strictly increasing and never reuse a SHA
for changed content. Serve via protected HTTPS or a read-only local mirror.
Do not put credentials in URLs. Each host has only its own feed access.

## Owner enrollment and handoff

1. First qualify Desktop in isolation. Obtain a supported retirement, export and
   rollback path for the existing installation from its authorized operator.
   On MOTHDEN require the existing independent transition and recovery authority,
   verified full backup, separate restore and approved empty handoff window.
   If unavailable, leave the existing updater, staged files and service untouched.
   Never run both controllers against one runtime.
2. Provision a new private fixed local root per installation. Protect policy,
   controller DB, lock, backups, executable adapter and releases from app writes.
   Separate OS accounts, ports, feed readers, campaign roots and accounting stores.
   Give the app only needed writable storage and gate access. Keep ALL attempts,
   dispatch receipts and unknown charges in independent durable accounting storage.
   Never restore those from a campaign snapshot. Existing combined layouts need
   a separately qualified accounting adapter before enrollment. Deny BETA app
   egress, real Discord/provider credentials and all replay. Retain frozen recovery.
3. Place the approved initial package in releases/<sha> via activity_release.stage.
   Populate campaign/ with campaign-only stores. Inventory every required database
   relative to that root. Provide policy.json once under owner control, for example

       {"channel":"BETA","policy":"offline-drain-v1","feed":"D:/BetaFeed",
        "publisher":"<raw Ed25519 public key hex>","adapter":["D:/Service/unit.exe"],
        "initial":{"sha":"<40 hex>","manifest":"<sha256 of activity-release.json>"},
        "required":["missions.sqlite3"]}

   MAIN uses MAIN and accepted-human-player-post-v1. Never switch identities in
   place. Preserve controller.sqlite3 across restarts. Its active row is the
   atomic version pointer. Back up control state separately under owner control.
4. Supply the owner-installed OS adapter described below. Confirm the initial
   process reports exact build, storage, heartbeat and journal. Verify recovery
   before enabling. Run python channel.py HOME status, then resume and supervise
   watch at boot with Windows service management (later Linux systemd). Startup
   polls immediately, then every 900 seconds. Interrupted operations recover first.
   Use pause to block future installs, pin FULL_SHA to accept only that qualified
   channel head, resume for automatic, once for one cycle. Pin never downgrades.
   Wait for a busy operation to complete before changing selection. Review failed
   builds and retained private backups locally. Rotate service logs and retain
   the last working package and backup. Never delete a pending transaction.

## OS adapter contract

The protected command receives ACTION SHA TOKEN in HOME. Return JSON with
action, sha, token and ok true only on verified success. Serialize calls across
controller death, reject stale tokens and foreign units, and fail within 60s.
Bind the unit to its fixed account, port and campaign root. On boot reconcile
the journal before ordinary startup. Without a transaction the OS manager
supervises the committed version. During a reservation suppress ordinary restart.

* stop verifies the current generation and final writer fence, then stops it.
  stop-unit proves the entire enrolled unit is down, including a partially started
  candidate. Its SHA denotes the recovery target. Never kill an arbitrary PID.
* ensure idempotently starts the exact immutable release held behind the supplied
  maintenance.sqlite3 reservation. All mutation paths and dispatch must honor
  Gate.work, including background jobs. MAIN must arm and record all accepted
  human player posts. Lost coverage resets eligibility. Stale views never gate
  this separately qualified policy. In-flight writes defer and drain naturally.
* health checks the held app, dependencies, listener and databases without external
  delivery and returns pid and epoch too. The controller rechecks the gate before
  reopening. On uncertain stop or restore leave it closed for recovery.

No production adapter, signer integration or authority is installed by this source.
Run python acceptance.py from this directory for the three offline CLI scenarios.
The disposable unit exercises real child processes and SQLite, not Discord or a
production Windows service. Its synthetic packages do not launch the full game.

