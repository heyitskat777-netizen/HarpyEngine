# Background AI Pilots

Selecting an AI Pilot enables replies by default on an enrolled host. The worker
still requires its exact campaign, roster, credential and project. An omitted
`HARPY_ACTIVITY_LIVE_SOL_BACKGROUND` enables the reply capability for a valid
enrollment. Set it to `0` to disable background replies or `1` to select them
explicitly. Starting without an enrollment cannot enable a worker. Reconnected
workers accept only newly captured posts, even when an old cue is still pending.
A saved campaign Stop remains in force across restarts.

The campaign facilitator must separately enable the mode and prepare an ordinary
scene. Every current human participant has to consent in that scene. Anonymous,
private, intro, unbound, and historical room traffic is outside the capture path.
A scene uses either explicit Pilot comms or background consent.

A successful ordinary room post can offer the engine one cue. The model receives
only consented posts of up to 1,000 characters, along with the existing Pilot
voice and legal menu. A longer post stays intact in the room and moves the floor
without offering a Pilot cue. A quiet period of at least 120 seconds gives humans the first chance
to act. A new room post moves the floor and the most recent eligible post wins.
Address a current character by starting the line with their callsign followed
by a comma or colon. An address to a human actor reserves the floor for that
person. With no direct address, the least recently offered eligible AI Pilot
gets the opportunity. A silent participant's consent is required, but their
participation in that exchange is their choice.

The native queue makes one scene-wide claim for that source. WAIT and uncertain
provider outcomes consume the opportunity quietly. Rejoin and restart never
replay a claim. A new human post, Stop, loss of consent, a changed cast or actor
incarnation, or a changed native menu prevents a stale draft from committing.
AI replies never enter the ordinary room-post capture path. A human post stays
in the room if recording its Pilot opportunity fails. Background cues expire
after ten minutes.

## Standard Pilot Plays

- Check Sensors, Keep Your Head, Engage and Flirt come from the native scene
  menu. Receive Orders and Disobey Orders require the exact filed native order
  and the recipient's original decision.
- Put Someone Beneath You and Dive Deep use the ordinary scene start and native
  forms. A confrontation is bound to the speaking human Pilot. The affected
  participant still owns any response or private detail assigned to them.
- Defeat and Reject Tag require one unambiguous native assignment. Flirt
  follow-through requires one current obligation tied to the speaking Pilot.
  Go Off-Duty and Void Observation require the applicable native period.
- Battlefield Pilot comms use the separate Battlefield consent controls and a
  signed-in Pilot's explicit cue for the active enrolled AI actor. The native
  menu supplies the All-Out Assault and Go for the Core targets and Assets. The
  Handler confirms reach, opening, and Core capability when required. The worker
  rolls from the saved declaration after confirmation. The GM files the Assault
  outcome and each affected human keeps their own counter and consequence.
  A later cue can offer End Turn. WAIT stays quiet and leaves the turn in place.
- For an AI Pilot's original Off-Duty roll, the worker can propose an eligible
  scene, decline the optional scene or an unproved JANUS reward, acknowledge its
  own attendance after the other participants confirm, and submit its recovery.
  It can file its own Void Observation selections and eligible Void Asset
  removals. Positive JANUS reward claims, specialist work, the consent and
  attendance of other participants, NPC or Handler assignments, and the period
  close stay in their native workflows.

Synthetic qualification runs the ordinary Activity HTTP route and its real
scheduler against a fake Sol transport. It does not test Discord sign-in,
production configuration, real model decisions, or a live rollout.


## Isolated signed-in acceptance

Use a disposable verified release and a separate, fresh Activity runtime with
synthetic characters, rooms, and role bindings. Keep both feature policies Off
at first. Do not copy campaign databases or use production keys in the fixture.
Use the normal Discord Activity entry point in an isolated test guild. A real
Sol run requires separate approval for this synthetic acceptance.

1. Sign in as the test facilitator. Confirm Background AI Pilots starts Off on
   the eligible Pilot campaign. Enable it, prepare one ordinary scene, and have
   each test human account consent. Leave a second room unprepared.
2. With the exact test Pilot roster, post one synthetic cue and allow the quiet
   window to elapse. Verify one claim and one native SAY, WAIT, or permitted Play
   outcome. Verify the human or Handler keeps any separately owned decision.
   Replay the same request to check the native receipt. Verify an unprepared room,
   a post exceeding the cue limit, and an in-flight Stop cannot produce a reply.
3. For the separate Handler test campaign use the existing native enrollment
   controls, and the normal guarded entry point with the private binding settings
   below. Confirm the signed-in facilitator sees Handler activity Off and a
   neighboring campaign cannot use this enrollment. Enable only the synthetic
   campaign. Request a private response from a synthetic Pilot, then read it as
   the intended account and verify that another signed-in account cannot read it.
   In a different shared room, consent to a permitted shared opening as each
   participant and check one audience-scoped SAY or a quiet WAIT. Confirm Stop or
   consent withdrawal prevents an in-flight reply. Use the offline suite for
   deterministic WAIT and delayed-response branches.
4. Turn the test controls Off. Retain only synthetic receipt identifiers and the
   outcome of each check. Preserve campaign, application, role, channel, actor,
   and facilitator separation in any subsequent launch review.

## Handler startup on Windows

The private Handler launch file accepts the optional boolean field
`responses`. Leave it unset for the default, or set it to `false` to keep the
Handler worker disconnected. A human controller keeps their turn. A matching
AI seat still requires the exact activated sheet, facilitator approval and
the original request or audience permissions. Changing the controller or
restarting the worker does not grant them. A new connection will not send an old
unclaimed question or shared opening. Filed replies remain in their original
audience. Use **Stop AI Handler** to revoke campaign approval.

The guarded native launcher loads Handler dialogue only when
`HARPY_ACTIVITY_HANDLER_SOL_CONFIG` points to an absolute, private enrollment
JSON outside the installed release and the launcher process receives the
dedicated `HARPY_ACTIVITY_HANDLER_SOL_API_KEY`. Use the host's staged masked
owner enrollment under the Activity service account, and bind that protected
credential and the reviewed private JSON in an isolated guarded launcher copy
for startup verification. The JSON contains the exact registered campaign,
application, guild, role, channel, activated Handler incarnation, facilitator,
and approved project. The Pilot credential remains a separate reference.
Service-account injection and the binding file need to be verified in the
isolated launch before reviewing any production startup change. No credential,
campaign identifier, or live configuration belongs in this repository.


For a single real-Sol check per role, use one synthetic cue in the signed-in
Pilot scene above and one synthetic private Handler request in the separate test
campaign. Keep one fictional test actor available for each role, cap the run at
the first eligible model attempt per role, and record only the model/tier
readback, legal choice, native receipt count, and audience assertions. An
authorized pair of rehearsal credentials is a prerequisite for this real
provider check.

The Windows candidate includes the process-scoped helper at
harpy-activity-lab/windows/ActivityHandlerCredential.ps1. Source it from the
isolated private copy of the ordinary verified launcher. Wrap the existing
child launch in Invoke-ActivityWithHandlerCredential, with its private binding
file passed as Enrollment and the existing DPAPI directory as ProtectedDirectory.
The helper expects the normal verified root, build and gate variables before it
runs. Use the staged owner masking helper to enroll the protected file under
the same Windows identity. The separate Cost of Victory Pilot key remains in
its existing slot.
