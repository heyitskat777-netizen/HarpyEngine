# Background AI Pilots

The server can make this mode available to the reviewed campaign through
`HARPY_ACTIVITY_LIVE_SOL_BACKGROUND=1` alongside the existing exact campaign,
Pilot roster, and Sol project configuration. The server flag defaults to off.
The campaign facilitator must separately enable the mode and prepare an ordinary
scene. Every current human participant has to consent in that scene. Anonymous,
private, intro, unbound, and historical room traffic is outside the capture path.
A scene uses either explicit Pilot comms or background consent.

A successful ordinary room post can offer the engine one cue. The model receives
only that consented post, up to 1,000 characters, and the existing Pilot voice and
legal menu. A quiet period of at least 120 seconds gives humans the first chance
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
AI replies never enter the ordinary room-post capture path. A human post stays in the room if recording its Pilot opportunity fails. The native worker
applies the existing offered Plays and retains their existing owners, rolls,
and follow-through. Background cues expire after ten minutes.

Synthetic qualification runs the ordinary Activity HTTP route and its real
scheduler against a fake Sol transport. It does not test Discord sign-in,
production configuration, real model decisions, or a live rollout.
