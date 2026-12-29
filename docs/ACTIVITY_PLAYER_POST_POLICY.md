# Guarded updates after two minutes without a player post

The intended three-hour updater policy allows a verified newer main release after 120 seconds since the last accepted human player post across all managed Activity campaigns it serves, subject to the host gates below. Exactly 120 seconds is eligible. An idle or read-only guild or DM view can remain open. AI, Handler and system events, rejected posts, retries of an accepted post, and heartbeats do not extend the quiet window. Players may need to reopen after a restart.

The journal follows the authenticated Pilot through the server-side post paths for room dialogue, Share Intel, private Communications, consented scene and reviewed Director
transmissions, Battlefield cues and private neural messages, and legacy introduction roleplay.
Filing a JANUS question or private answer counts because it sends text to the other player.
Drafts, confirmations, character sheets and other structured gameplay choices do not count as posts. A post that commits first advances the durable clock. A maintenance reservation that wins first blocks new writes. In-flight writes and outcomes the server cannot determine defer maintenance. After startup or a reboot, allow a fresh two-minute window. An ambiguous commit survives restart and requires reconciliation against the native store before a later maintenance attempt.

Verified release identity and launcher compatibility, the shared maintenance lock, drained writers, verified backup and restore, exact build health, and rollback still apply. The final stop check samples zero writers and process health after slow verification. A heartbeat gap breaks the continuous proof. With no newer main release, the scheduler leaves the service running.

Staging is the default. This runtime is the bootstrap for a separately installed and pinned host controller. The host must approve the exact launcher and protected runtime interfaces. A compatible later release can use the same protected configuration. Releases that change those interfaces defer for review. Bootstrap and qualify the approved artifact in the existing manual lane before arming the three-hour task.

The bootstrap retains the current Discord authentication and campaign authorization. The host launcher contract pins those interfaces and leaves the existing sign-in path in place.

## Review a staged transition

After staging and before arming or reserving an update, run the local controller with `--control <directory> transition-preflight --sha <candidate> --manifest-sha256 <verified manifest digest>`. The digest comes from independent verification of the staged release artifact. The command checks the staged files, the serving pointer against the current process heartbeat, and the serving release files that would be used for rollback. It reports one advisory result and does not queue, reserve, stop, or launch.

A matched pair reports `waiting-for-authorization` until a trusted host review is available through a supported verifier. The repository does not supply that verifier or issue host approval. A future host integration must validate the exact candidate and rollback release, manifest and launcher identity under the existing host trust mechanism. Only after that validation can a read-only preview report `waiting-for-vacancy` or `ready`. Repeated preflight calls do not attempt a restart.

Readiness is a snapshot. Immediately before a native cutover, the host must revalidate the serving process and both exact releases, the current authorization, the vacancy and writer drain, and the verified checkpoint. The existing reservation, backup, stop, admission, and rollback procedures remain the cutover path.

## Target-local controller preview

The existing scheduler and queue remain the only update path. The new behavior requires a protected host configuration with a unique `update_target` per private control directory. Unconfigured installations retain the legacy controller. No target has been enrolled by this change. MAIN is the default channel. A target with `allow_main` set to false cannot select MAIN. An empty or absent `beta_manifests` map permits no beta selections. Only the host owner can supply independently reviewed full commit to manifest SHA-256 pins for that target.

Use the existing `activity_updater.py --control <directory>` entry point with these operations.

* `status` reports the target, channel, fresh running build, staged build, blocker, next action and diagnostic. It does not start an attempt.
* `stage` verifies current MAIN, the workflow and attempt, the wrapper checksum, the exact package manifest and installed files. The private staging record binds that evidence to this target. The existing guarded queue also requires arming and a trusted decision before stop.
* `select-beta --sha <full commit>` checks the local immutable install against the target's approved digest. It only selects. Beta cutover remains unavailable.
* `cancel` clears pending intent and pauses selection. `select-main` resumes MAIN selection for the next normal staging cycle. Neither operation arms the controller or interrupts a reservation.

For a configured target the default vacancy window is at least 180 seconds. Only the explicit `accepted-human-player-post-v1` policy uses 120 seconds and requires the authoritative process-bound journal. A heartbeat gap over 25 seconds or a clock reversal resets the vacancy and journal clocks together. Missing evidence, pending post outcomes, active or unknown presence and in-flight work still defer. This source conservatively keeps the existing occupied-view veto, including idle open views. It does not grant the intended idle-view exception. The reservation binds the post revision and rechecks it before stop.

The repository helper in `integrations/activity/host/pilot_release_contract.py` expects `harpy-activity-lab/activity_launch_admission.py`. A missing module is reported separately for the serving and candidate builds. The helper pins protected files and also relies on host-only state and a claimed operation. Its presence cannot establish the installed verification mechanism. The source has no production approval implementation. A blocked watcher returns without attempting a restart. The host owner must reconcile the actual admission contract and supply a supported independent verifier for the exact transition and rollback before live use. A successful synthetic fixture, CI result, beta pin or local enable file cannot grant this authority.
