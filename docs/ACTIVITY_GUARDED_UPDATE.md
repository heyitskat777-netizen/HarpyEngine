# Guarded Discord Activity updates

## Which policy applies

The repository queue in `harpy-activity-lab/activity_updater.py` defaults to
180 seconds and uses the occupancy and writer checks in `activity_maintenance.py`.
The [player-post policy](ACTIVITY_PLAYER_POST_POLICY.md) describes a separate
120-second condition for compatible controllers. Never infer the installed
controller or its authority from either document. Use the private release record
and independently verified host evidence. Silence or a stale receipt cannot
establish vacancy. If proof expires,
keep the qualified package and obtain fresh evidence through the approved path.

## Historical development and first-cutover context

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

Players exit through Discord's **Leave** control. After a view stops checking in,
the updater marks its presence unknown. Hiding a tab, closing the frame, and
navigating supply no independent confirmation that the host is empty. An unknown
view defers apply until an operator confirms an empty window. The authenticated
departure endpoint still acknowledges leave requests from older Activity builds.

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

### Release selection and Windows download

A push to main runs the focused Foundation checks and affected Activity checks before packaging the
exact commit. To verify a major release, run **Verified Activity release** manually on main with
`major_release` checked. The resulting major run takes precedence over a minor run for the same
commit; a failed major run cannot silently fall back to a previously successful minor run.

The Windows stage-only entry point can use the existing Git Credential Manager sign-in under the
scheduled task's Windows user to fetch the exact verified Actions archive. It does not request a
new sign-in, persist a token, forward the Authorization header to the archive redirect, or open
the maintenance gate. A missing credential or ongoing CI is reported without updating the service.
The download is checked against the Actions digest and the package manifest before staging.

### Guarded auto-apply on the Windows host

The same trusted verifier can enqueue with `--enqueue --control <service-control>` if the host's
`enable-auto-apply` file exists. A separate, single-instance task runs `--watch` under the same
Windows user at sign-in. The watcher checks local presence first and rechecks GitHub main only
when it would otherwise cut over. A newer main or failed lookup cannot trigger a stale restart.
The existing service task remains responsible for the reserved stop and launch.

An occupied, unknown, or unhealthy Activity stays queued. A lost browser or Discord connection
is not evidence of departure. Only an acknowledged End Activity or a separately confirmed empty
window can resolve an unknown view. The controller reserves a quiet window, verifies a fresh
backup by restoring it offline, and checks the exact replacement process before reopening.
Remove the enable flag to keep staging but stop new automatic cutovers.
