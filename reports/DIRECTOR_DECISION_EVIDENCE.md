# Director decision evidence and later fallout

Base `43ed792d9e304626a284a4d56027e401b4e185bb`, current HarpyEngine main when
the work began. The rehearsal names and commit IDs in the work order are design
inputs supplied by the owner. The experiment commits and original comparison
transcripts were not in this checkout. The tests below are new synthetic
controls, not reruns of those transcripts or evidence of Long Winter parity.

## Runtime contract

- Decision evidence is a small reviewed index on the existing actor dossier.
  `portrayal-memory` can file a `decision_evidence` memory through the existing
  owner confirmation flow. The generic dossier proposal also accepts the
  optional typed state field. It is an index of sources, not a second
  relationship score, a rules outcome or a state command.
- Offers and proposed work remain claims. Accepted or renegotiated commitments
  have separate witnessed speakers. A kept or missed commitment requires an
  actual reviewed result and the earlier independently heard offer and reply.
  The source and its actor-scoped classification remain visible to the actor.
  An annotation about a commitment is not proof of a mechanical action.
- Where canon records a fictional route or custody arrangement as a reviewed
  keyed world detail, only the current revision for the exact key is actionable.
  An old version may remain history. A completed native Play or approved
  outcome can be indexed as work. A pending offer or a Pilot's statement
  cannot attest completion. This does not auto-discover every printed custody
  or work subsystem and does not implement transferring an object by dialogue.
- Existing private pressures supply stakes, next steps and fallback. Initiative
  keeps up to two competing known priorities and maps carried sources back to
  the current reference IDs. Choices, refusal, silence and lawful alternatives
  remain with the original actor. No scheduler, new posting permission or
  clock change was added.
- A refusal is scoped to its option and counterpart. Structured fiction use
  requires a matching current attested route and, for delivery, its shared
  citation. An unsupported tide-dial use cannot be registered. Asking about
  an unestablished option has no use or effect. A revoked proof is not renewed
  permission. Arbitrary free-text claims still require normal human judgment.
  The field has no native mechanics consumer.

## Deterministic and narrative lanes

`tests/test_director_decision_evidence.py` exercises independent acknowledgement,
source classification, current custody supersession, scoped refusal, invented
affordances, the five-view witness privacy control and restart. It also runs a
four-scene hearing in two conditions. The passed-over Pilot can approach an
alternative before the Handler offers repair. A separate actual NPC controller
reviews the clerk's response. That approval is private and does not commit
access. The authorized world review files and discloses either grant or denial.
The original result can be recovered after reopen and changes the available
route, without imposing a human decision, moving anyone, granting a Bond, or
authoring reconciliation. Choices in this fixture are authored controls.

The offline Activity batch test checks the same boundary through the real
adapter and review/delivery services, with model response transport stubbed.
Four cases passed. Invented use never drafts, a reference missing from one
listener's scope cannot be approved, and supersession between approval and
delivery prevents a stale action. Current shared use can be delivered and
replayed after reopen without a duplicate, native effect, or clock change.

`tools/director_rehearsal_trace.py` checks scope and keeps proposals, reviews,
committed actions and reopened receipts distinct. Score behavior on separate
axes. A change to coordination can coexist with keeping a personal boundary
and missing dispatch. A new callback and an unchanged decision is not a
behavioral win. The anonymizer supports a separate voice/subtext reading.

For independent narrative evidence, run the matched hearing with the exact
same cast, legal options, review permissions and model configuration. Change
only whether the alternative was actually granted before the reopened scene.
Give each portrayal only that actor's current packet. Save the actor-visible
reference IDs, proposal, review, actual receipt and reopened state. Compare
observed conduct and fallout before reading the dialogue. Separately send
anonymized excerpts without names, catchphrases, branch labels or a success
key to two readers. Score voice and subtext without using them as proof of the
underlying decision. Keep the unestablished dial and the failed freight-lift
scenario as rejection challenges, not favorable benchmark examples. Retain
convergent branches and justified silence. The earlier failed lift and a fresh
independent model comparison are not validated by this change.

    uv run --no-sync pytest -q tests/test_director_decision_evidence.py
    uv run --no-sync pytest -q tests/test_m5_activity_batch.py -k handler_action_use_rechecks
    uv run --no-sync pytest -q tests/test_director_dossiers.py tests/test_director_reactions.py \
      tests/test_director_conversation.py tests/test_activity_shadow_readiness.py \
      tests/test_m5_activity_batch.py tests/test_m5_activity_pilots.py \
      tests/rules/test_strain_doppelganger_reveal.py
