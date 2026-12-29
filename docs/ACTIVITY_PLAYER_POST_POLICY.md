# Guarded updates after two minutes without a player post

The existing three-hour updater can stage and apply a verified newer main release once 120 seconds have elapsed since the last accepted human player post across all managed Activity campaigns it serves. Exactly 120 seconds is eligible. An idle or read-only guild or DM view can remain open. AI, Handler and system events, rejected posts, retries of an accepted post, and heartbeats do not extend the quiet window. Players may need to reopen after a restart.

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

The repository fallback controller still defaults to 180 seconds and its vacancy gate treats an active view as occupied. The two-minute player-post policy above permits idle or read-only views. Preflight does not reconcile those policies. Confirm the installed controller and its policy before qualifying any scheduler change.
