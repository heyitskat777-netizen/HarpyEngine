# Guarded updates after two minutes without a player post

This policy describes the intended behavior of a separately qualified host controller. The [repository queue](ACTIVITY_GUARDED_UPDATE.md#which-policy-applies) still checks occupancy and defaults to a 180-second quiet window. Verify which controller and policy are installed before interpreting readiness.

Under the player-post policy, the three-hour updater can stage and apply a verified newer main release once 120 seconds have elapsed since the last accepted human player post across all managed Activity campaigns it serves. Exactly 120 seconds is eligible. An idle or read-only guild or DM view can remain open only if the installed controller explicitly supports that behavior. AI, Handler and system events, rejected posts, retries of an accepted post, and heartbeats do not extend the quiet window. Players may need to reopen after a restart.

The journal follows the authenticated Pilot through the server-side post paths for room dialogue, Share Intel, private Communications, consented scene and reviewed Director
transmissions, Battlefield cues and private neural messages, and legacy introduction roleplay.
Filing a JANUS question or private answer counts because it sends text to the other player.
Drafts, confirmations, character sheets and other structured gameplay choices do not count as posts. A post that commits first advances the durable clock. A maintenance reservation that wins first blocks new writes. In-flight writes and outcomes the server cannot determine defer maintenance. After startup or a reboot, allow a fresh two-minute window. An ambiguous commit survives restart and requires reconciliation against the native store before a later maintenance attempt.

Verified release identity and launcher compatibility, the shared maintenance lock, drained writers, verified backup and restore, exact build health, and rollback still apply. The final stop check samples zero writers and process health after slow verification. A heartbeat gap breaks the continuous proof. With no newer main release, the scheduler leaves the service running.

Staging is the default. This runtime is the bootstrap for a separately installed and pinned host controller. The host must approve the exact launcher and protected runtime interfaces. A compatible later release can use the same protected configuration. Releases that change those interfaces defer for review. Bootstrap and qualify the approved artifact in the existing manual lane before arming the three-hour task.

The bootstrap retains the current Discord authentication and campaign authorization. The host launcher contract pins those interfaces and leaves the existing sign-in path in place.
