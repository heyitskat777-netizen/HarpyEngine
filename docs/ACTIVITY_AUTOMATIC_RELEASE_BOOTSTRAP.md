
# Bootstrap for guarded automatic Activity releases

The owner subsequently selected accepted human player posts as the maintenance quiet criterion. See the [two-minute policy](ACTIVITY_PLAYER_POST_POLICY.md). The notes below document the original proposal.

Production stays staging-only. This branch adds the runtime lease and a review copy of the separate host-side Pilot verifier. It creates no task, policy profile, scheduling change, or deployment.

## Owner review

Automatic promotion stays off. The existing three-hour task stages verified builds. The legacy apply task is disabled, the legacy queue is empty, and the host has no automatic-promotion profile.

An occupied known Discord launch, a valid signed-in HarpyEngine gameplay session, or any in-flight write must block cutover. If a known launch has unresolved occupancy, defer until it can be checked. An untracked Discord shell that never loads HarpyEngine leaves no server record and might need to reopen.

To qualify this later, use a separate private Discord test app, a test guild and a consenting test account's DM. Give the test app its own callback and isolated runtime. Use two synthetic campaign stores, keep delivery and Pilot workers off, and use a separate test task with the same least-privilege execution settings as the intended host. Sign in through both launch types. Verify that either blocks cutover on its own, exercise an in-flight write and an expired client, and close both sessions before rehearsing a stop and rollback. Confirm restored state and successful rejoin in both test campaigns. Keep the production app, URL mapping, tasks and campaigns outside the exercise.

## Player guarantee

An automatic release must never interrupt a valid signed-in HarpyEngine gameplay session or an in-flight write. An already-open Discord-only shell that never reaches HarpyEngine cannot be discovered and might need to reopen. The supported Discord API verifies participants for a known instance ID, including a DM. It supplies no application-wide listing of private instances unknown to the server. [Discord Activity Instance API](https://docs.discord.com/developers/resources/application#get-application-activity-instance)

With the reviewed host opt-in enabled, HarpyEngine now verifies the signed-in user's membership in the exact Discord instance before returning the OAuth session. The lease binds the browser's document ID, principal, instance, server-issued bearer and current process generation. Every application API request except public bootstrap and sign-in requires a current lease before executing any campaign handler. The existing heartbeat extends the native view while the authenticated lease is healthy. Expired or previous-generation clients must sign in again. Both fresh sign-in and renewal run inside the native work fence. An entry that arrives first prevents a quiet reservation, and an already-committed reservation rejects the request before authorization or a write.

A still-connected tracked Discord instance can independently veto maintenance. Lost heartbeats and provider ambiguity do not establish that a tracked instance left. Expired records cannot authorize requests, and documented absence of older known instances can be reconciled independently. The legacy gate does not auto-retire unknown historical records during bootstrap. An old release cannot attest that every signed-in view uses the new fence, so the first installation uses a coordinated, manually verified quiet window. The updated runtime does not promote an old view into a lease from its first gameplay request.

## Verify compatibility on the installed host

The artifact advertises an interface in harpy-activity-lab/pilot-launch-contract.json. The candidate's descriptor carries no authority by itself. The verifier and PowerShell helper are reviewed under integrations/activity/host, outside the Activity package's allowed roots. Install trusted, separately pinned copies next to the guarded controller. The private launcher invokes the pinned verifier using the host controller's interpreter, before passing the existing verified Pilot arguments to the release. The verifier never imports candidate code.

Keep the existing native channel's repository, main SHA, workflow run/attempt, job and artifact digest checks. In host settings, stable_pilot_launch holds exact contract, reviewed interface-file and enrollment fingerprints. A newly staged exact SHA can reuse these fingerprints if the trusted contract and protected files stay compatible. Updating this contract or changing protected runtime files requires independent approval. Ordinary launch must match the committed selector, and a held launch must match the native claimed grant and exact manifest in the sealed backup. Private Pilot enrollment stays in the host control root, with its reviewed campaign, project and the existing two identities. Keep working credentials in the existing host credential path and clear process activation values in the existing launcher cleanup.

Apply this source by rebasing the reviewed host helper onto the actual post-cutover controller and checking its dependency versions. The source expects the guarded host's activity_release.py, activity_maintenance.py and guarded_storage.py. Its PowerShell helper is a review copy suitable for a fresh native qualification. It should replace the prior SHA-specific Pilot branches only after the first contract-capable build is live and qualified. No candidate supplies its own host promotion pin.

## Before enabling unattended deployment

1. Complete the separate manual Pilot cutover. Verify the exact running and selected commits, original Pilot settings, existing rollback, and an unlocked, healthy application.
2. Verify the bootstrap artifact through the normal main release workflow. Run one coordinated guarded bootstrap with no active sessions or writers. Prove backup restoration and rollback, including the previous launcher and interpreter. Older browsers and pre-bootstrap state require a confirmed quiet window.
3. Qualify the host verifier and release-compatible launcher under the real Windows task identity. Exercise Discord desktop/mobile, a guild and DM launch, a second campaign, already-open previous-release clients, lease timeout, rejoin, and races during a real supported maintenance hold. Verify real tracked-discord participation can veto a stop and incomplete evidence defers. Measure the scheduler timeout and verify health, restored stores, and reopened admission.
4. Obtain acceptance of the stated gameplay scope. Keep the promotion policy disabled if complete Discord-wide occupancy is still required. Qualify a separate host policy that accepts only the reviewed gameplay coverage mode, with exact process-bound evidence, quiet and zero-write rechecks, staged provenance, backup and restoration, rollback, and bounded retries. Do not treat the candidate descriptor or the new lease alone as promotion authority. In particular, the existing strict all-Discord policy stays fenced until a separately approved proof source or scope change is installed.

This branch does not arm that policy or change the live controller, launcher, task or service.

## Local evidence

The focused Windows run passed all four selected tests across test_activity_launch_admission.py and test_discord_multi_server.py. It exercised the actual loopback Activity HTTP handler, browser shell and SDK routes, two managed synthetic campaigns, a tracked guild launch and DM, an in-flight write veto, an unseen DM admission, the closed interval across a fixture restart, and rejected stale bearer replays. The independent generation-fence test retains an otherwise resolvable bearer across process generations. The Windows launcher helper separately accepted a committed build and a different held build with one pinned enrollment, and rejected a wrong release root, reservation, manifest fingerprint, or verifier pin. Ruff and PowerShell parsing also passed.

A disposable, demand-only Windows task ran the final held-health-failure case at the current account's least-privilege level. Task Scheduler returned 0, the synthetic updater verified rollback, and the temporary task was removed.

The Discord transport and accounts were synthetic. The SDK asset was served through the actual HTTP entry. No Discord desktop or mobile client, live bot token, installed native service task, network observer, or production campaign was exercised. The tests establish the runtime and host-side boundaries in isolation and do not establish live readiness.
