# Standalone Activity channels

This controller is a separate installation. It cannot authorize an existing native
transition. Do not point it at an existing service, control directory or live stores.

## Publisher

Use Python 3.12 and a separately maintained cryptography installation with Ed25519
support. Keep the updater directory and its four pinned helpers (activity_release,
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
   Never restore those from a campaign snapshot. For existing combined layouts follow the offline accounting handoff below. Deny BETA app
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
4. Configure the supplied Windows adapter as described below. Confirm the initial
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

## Publisher workflow outside the checkout

The existing Activity release job builds MAIN. The read-only activity-beta.yml job
does the same for protected beta/releases, with its own branch check. No build job gets
signing authority. Run the following once per successful release event or on a
15-minute schedule on the owner's independent publisher. Use the reviewed files
from this PR, never the branch being built.

    python -B publish_head.py D:/Publisher/beta-policy.json

Example publisher settings (replace placeholders with owner-verified values)

    {
      "channel":"BETA", "feed":"D:/PrivateFeed/BETA",
      "publisher":"<public Ed25519 verification key hex>",
      "signer":["D:/Publisher/ApprovedSigner.exe","BETA"],
      "workflow_id":123, "first_run_id":456, "first_sequence":1,
      "workflows":{
        ".github/workflows/activity-beta.yml":"<approved Git blob SHA>",
        ".github/workflows/ci.yml":"<approved Git blob SHA>"
      }
    }

MAIN uses activity-release.yml and its own identity, signer and feed. The publisher
needs existing read access through gh to this private repository, Actions jobs
and artifact downloads. Pin both workflow files, the numeric workflow ID and
earliest admitted run. The publisher checks the exact branch, SHA, job steps,
run attempt, artifact digest, ZIP contents, contract and package checksums. It
checks the latest evidence again before sending canonical JSON on stdin to the
fixed signer. The owner signer must independently restrict signing to the
enrolled channel, protected source and compatible qualified artifact. Return
only the raw 64-byte signature on stdout or fail. No key belongs in this tree.
On an empty feed set first_sequence above the previous high-water mark. Retain
and back up the signed head. No workflow, tool or package here creates a signer,
branch protection or publication permissions. Make only the signed head and
immutable ZIPs available on the private read-only mirror.

## Windows installation on a new root

Use Python 3.12.4 or later in the 3.12 family with cryptography and psutil in
the controller environment. Install the release's locked Activity dependencies
in a separate application environment. Use a dedicated owner-approved WinSW
service in bundled mode with a fixed absolute executable path. Set manual start,
no autonomous restarts, and let SCM stop its child tree. The service runs as the
restricted application account. Example adjacent wrapper XML for a disposable VM

    <service>
      <id>HarpyDisposableQualification</id>
      <name>Harpy disposable qualification</name>
      <executable>D:\AppEnv\Scripts\python.exe</executable>
      <arguments>-I -B D:\Trusted\integrations\activity\updater\launch.py D:\Lab</arguments>
      <workingdirectory>D:\Lab</workingdirectory>
      <startmode>Manual</startmode>
      <onfailure action="none"/>
    </service>

Use the owner's existing service-management process to register this as a NEW
unit under that account. Do not repoint an existing service. Keep private logs
outside campaign/. Never expose launch links. Configure the wrapper, identity,
service permissions and egress restrictions before first start. The updater
identity needs query/start/stop for only this service and process inspection.
No elevated app account is needed. Grant the app read-only access to the
policy, launch.json and releases, write access to campaign/ and gate/, and only
the necessary ledger access. Make accounting/ read-only to BETA. Keep the root,
controller.sqlite3, release staging and backups writable only by the updater
and owner. Create gate/, releases/, accounting/ and campaign/ first.

In policy.json set adapter and windows as follows, alongside the earlier
channel, feed, policy, publisher, initial and required fields.

    "adapter":["D:/ControllerEnv/Scripts/python.exe","-B",
               "D:/Trusted/integrations/activity/updater/windows_unit.py"],
    "windows":{"service":"HarpyDisposableQualification",
               "wrapper":"D:/Services/HarpyDisposableQualification.exe",
               "port":18799,"args":["--campaign","qualification"]},
    "required":["playtest-campaigns/qualification/missions.sqlite3"]

Use independent names, roots and ports elsewhere. MAIN requires --discord and
--bound-roster with the existing authorized runtime settings provided by its
service environment. Keep existing launch policy and authentication unchanged.
The launcher rejects unmarked releases. Both initial and candidate must have
the standalone contract. Hold all dispatch until reopening. No existing live
or staged build is automatically eligible. The service adapter checks the
SCM image, child PID, gate epoch, bound loopback socket and registered campaign
path. Only the controller initiates service starts. Run watch as an independent
boot-start process with restart on failure. Pausing selection still allows
recovery and starting the committed unit.

### Accounting and adoption

Use the existing operator's approved freeze, writer drain and verified offline
export. Retain original packages, state, serials and sealed recovery until the
replacement and return path have both been qualified. Preserve campaign policy
paths and database identities. A relocated campaign with embedded absolute
sandbox paths requires a supported import preserving those bindings. If the
operator cannot supply it, stop before handoff.

Copy the complete consistent activity-ai-usage.sqlite3 via SQLite backup into
accounting/ in the new root. Verify integrity, exact daily rows and totals
against the frozen source. Never start from an empty ledger on adoption.
Keep the original untouched. Exclude this ledger and sidecars from the new
campaign copy. The standalone AI budget uses existing tables and mode=rw, so
missing data cannot silently create a new budget. Retain any separate provider
attempt, serial and unknown-outcome journals under their authorized private
storage outside campaign/. Do not infer charges from totals or resubmit
unresolved work. Embedded gameplay receipts stay with the consistent campaign
snapshot. If unclassified accounting, unreconciled dispatch, or an unsupported
mapping remains, block adoption. No automatic legacy migration is included.

### One disposable Windows entry point

In a fresh isolated Windows VM with no live configuration or external access,
prepare the example service stopped and the empty folders above. Set feed to
D:/Lab/feed and supply a previously verified initial BETA install plus a
distinct qualified BETA signed head and digest ZIP in that directory. Use
the initial SHA and manifest digest from verified onboarding evidence. Run

    python -B qualify_windows.py D:/Lab

It refuses a non-fresh layout, starts the initial private campaign while paused,
executes one real update through the same CLI and verifies a new healthy epoch
and open gate. It pauses again and leaves the disposable unit for inspection.
Retire only the disposable VM through normal owner procedures. The separate
acceptance.py interruption case uses a disposable child process. It cannot
certify Windows SCM recovery or a real installation. Before adopting MAIN the
owner still needs approved independent handoff and rollback authority.
