# Guarded Discord Activity updates

This development candidate does not install or change the existing Windows task
or live Activity. Keep **HarpyEngine Activity - Stage Verified Main** staging-only
on its existing three-hour interval until the approved first cutover.

## Audit and source

- Main `c22847189e2ad3fb01f43a03bbd45542ce55596b` already produces an immutable
  Activity + engine package after its exact SHA passes full engine and Activity CI.
  Its campaign mailbox/roster presence is not suitable for restart decisions.
- Rehearsal `316117bba224678eaa79ac4e21550a6af6d2d207` supplied the SHA/CI and
  artifact verifier, SQLite maintenance reservation, Windows Task Scheduler
  bridge, backup/restore rehearsal, and a first view protocol. Its [Windows run
  46323705028](https://github.com/heyitskat777-netizen/HarpyEngine/actions/runs/46323705028)
  is historical, not evidence on current main. It did not provide independent
  wakeup after staging or exercise the current authenticated multi-server picker.
- The desktop handoff identifies the existing PowerShell task and private
  launcher. Its review copies are redacted. Do not execute them or install
  this source directly on the live runtime.

## Where the evidence comes from

The browser gives each Activity document a random view ID and retains it through
the controlled campaign switch. Normal sign-in records it before the selected
campaign is read, and the same server-wide identity is verified on subsequent
authenticated requests. Background heartbeat scheduling does not depend on
the mailbox or visibility. A suspended or disconnected browser becomes unknown
when the heartbeat ages out. Unknown never means empty. An old authenticated
client without the view header also blocks automatic apply.

**End Activity view** is explicit and acknowledged. Neither hiding a tab, browser
close, navigation, nor an unload event removes it from the ledger. Closing via
Discord without an acknowledged leave can defer an update until a reconnect
and confirmed exit or an independently confirmed host-empty window. Suppressing
a stale view without a confirmed external window is not a recovery step.

Discord participant queries use the installed application's bot credential and
known SDK instance identifiers. They retain only occupied/empty/unknown evidence,
not the participant list. An empty result for an individual instance cannot
retire a host view, clear a stale legacy client, or establish the host baseline.
A failed, missing, or stale result for a tracked instance defers. Confirmed
Discord occupancy can also veto the pre-stop recheck.

## Queue and stop behavior

The regular task stages only by default. The optional guarded startup mode
`Stage-HarpyEngine.ps1 -ApplyVerifiedMain` requires the private
`enable-auto-apply` flag before it can queue an update and start the singleton
local watcher. This mode is for a separate approved installation step.

The watcher checks the private reservation and queue about every two seconds
without fetching GitHub. It resumes an already staged build through
`Stage-HarpyEngine.ps1 -ResumeQueue`, with the same enable flag. The queue stays
durable across updater and Activity process restart. An ordinary Activity
restart does not establish confirmed emptiness. A new verified staging check
supersedes the previous queue ticket. Failed GitHub evidence can't authorize
an apply. Never copy a GitHub source ZIP into the release directory.

Inspect private `status.json` for staging and `queue-status.json` for apply/wait
status. Reasons distinguish occupied, unknown presence, unknown runtime,
unconfirmed baseline, in-flight work, quiet window, maintenance, disabled, and
apply failure requiring review. There are no player IDs in them. The maintenance
reservation excludes new admissions and writers. It is checked again before
shutdown with the exact process identity and a verified backup that has been
restored and opened separately. An unknown stop or rollback leaves the gate
closed for local recovery. A rolled-back or failed build is not automatically
retried repeatedly. Preserve attempt records and backups.

## First cutover checklist (separate approval)

1. Verify the exact release run and immutable artifact, the installed Windows
   task action, private launcher hash/interpreter, and app and engine identities.
   Verify the launcher preserves the app's settings, mounted assets, and current
   campaign runtime. Confirm no independent process writes to the same stores.
2. Outside the Activity, coordinate a confirmed-empty window across all
   supported servers and DMs. The old live build has no gate and cannot attest
   to being empty. Take a consistent backup of all affected stores and open
   the restore separately under the matching engine. Preserve the old build
   and rollback action. Do not enable auto-apply at this point.
3. On a separately approved installed build, check authenticated pilot,
   Handler, facilitator, server and DM launches, picker and switch, hidden
   windows, same-account views, and native close/reconnect on desktop and mobile.
   Confirm that Discord's participant lookup succeeds with the actual installed
   bot credential and trust only positive occupancy as a veto. If a close is
   ambiguous or the old inventory cannot be reconciled, leave apply disabled.
4. After the running build reports a healthy gate and you have independently
   confirmed the host is empty, the private updater's `confirm-empty` command
   can establish the initial baseline. This is a local operator attestation,
   not a public route and not authorization to assume staleness is departure.
5. Only after approval, configure the existing three-hour task to use guarded
   mode. To disable apply remove the private `enable-auto-apply` flag, then
   use the default staging-only mode. The watcher stops and an untouched
   attempt checks the flag again before stopping the service. If a stop is
   already authorized and underway, let it either finish or roll back before
   taking manual action.

The hosted Windows rehearsal uses disposable Task Scheduler, DPAPI fixture
settings, two synthetic stores, and offline substitutes for Discord and GitHub
verification responses. It does not test the installed private launcher on the
user's desktop or the behavior of a real Discord client.
## Intentional releases

Ordinary pushes and pull requests retain change-based verification. For a
deployable build, open **Actions → Verified Activity release → Run workflow**
and select `main`. Record the run URL and its exact SHA; the workflow rejects
other branches and packages the commit captured at dispatch, not a later tip.
The full Foundation inventory runs on eight runners, with each test file kept
intact. Packaging requires all eight shards and the coverage check, Foundation
static and contract checks, and both Activity suites. To retry a release, rerun
**all jobs** so its package and shard reports are bound to the same attempt.

Stage-only still follows current `main`. An eligible exact release is required;
the host does not reuse an older release if main has moved. Install the updated
trusted staging verifier separately before relying on dispatch-based releases
on a host still pinned to the old verifier. The updated verifier also accepts
complete historical push-based release evidence. No host migration or restart
is implied by dispatching or merging the workflow change.
