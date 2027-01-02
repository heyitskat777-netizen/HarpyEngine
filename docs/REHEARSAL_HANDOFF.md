# Offline handoff for consequential turns

Use an isolated, consenting synthetic Activity shadow ledger. These are internal Python
services for the existing operator. Nothing installs a scheduler, calls a provider,
migrates data, publishes dialogue or applies a Play. Keep the default lane for other
games. The local MOTHDEN extension is outside this repository.

## Sprite rescue in 0.1.52

Use a new synthetic successor. Keep Cold Watch sealed. The Void rule
`strain.void.low.5.1` establishes captivity. The release is an explicit
Handler adjudication of a reviewed outcome. It grants no movement, consent,
arrival, reward or automatic success.

1. In the local successor to `Harpy-Sol-51-Triage/steps.py::effects` and
   `arc.py::apply_duty`, keep the resolved `EffectService.apply` receipt's
   `capture_event`, choice.victim and choice.gorgon.id private to the Handler.
   The assigned Handler can recover the reference via `EffectService.get`.
2. When release is required for success, pass that event as `rescue_capture`
   to `arc.reviewed_offer(brief, rescue_capture=event)` or the existing
   `mission-briefing-offer` payload. Hold the offer if the reference is missing.
   Use normal invitations and `start_followup` with the accepting crew.
   Ordinary offers stay unbound. The engine never interprets objective prose.
3. In `arc.py::close/settle`, before closing the field scene, route pending
   work and disputed outcomes to their owners. After the controlling Handler
   confirms actual release, use fresh revisions and a stable private key.

   ```python
   world = WorldService(arc.missions)  # girlframe.services.m3_world
   receipt = world.release_sprite_captive(
       handler, key, game_revision, mission_id=mission["id"],
       mission_revision=mission["revision"], channel=arc.scene_channel,
       scene=arc.scene, scene_revision=room["revision"], capture_event=event,
       victim=choice.victim, captor=choice.gorgon.id, account=reviewed_ruling,
   )
   after = world.get(handler, private=True)
   ```

4. Check `release_event`, matching game revision and the same living NPC with
   cleared `captive_of` in `after["world"]["npcs"]`. Keep private IDs out of
   model packets. Pass the returned mission `revision` to `missions.end` when
   all completion terms hold. Keep `consequence` and completion unchanged.
   A different NPC controller requires owner review and blocks this command.
   For refusal, withdrawal or partial progress, record `success=False` and
   the actual debrief. Never use a narrative development to change custody.

Run `pytest -q tests/test_rehearsal_turn.py -k sprite_rescue` offline. At the
field floor check each relevant owner's actual legal offers before resolving
contested action. Allow cooperation, speech and WAIT. One resolved Play and
five narrow menus do not establish a dispatch failure or justify a roll quota.

## Field decisions for the next local successor

In the successor to `arc.py::floor`, consult `arc.app.rehearsal_step` with
the real queue before an optional opening. Finish pending native choices,
replies and reviews first. Use the returned actor, including a quiet Pilot
whose own pressure now matters. Do not use the scripted `scene_turns` loop.
The campaign helper now connects the Activity Pilot and Handler projections.

* Before adjudicating disputed cooperation or risk, identify what the actor
  can observe, what is at stake and a viable alternative. Use a small
  `triggers` mapping of exact native IDs to short, owner-visible reasons each
  could apply. Use `arc.field_options(name, triggers)` for a fresh intersection
  with legal controls. Check Anwen separately. Keep the full control records
  with the operator. No trigger means ordinary play. A legal button alone
  gives no reason to roll.
* With the source file exchange, call
  `arc.pilot_turn(name, frame, triggers=triggers, review_offer=review)`.
  Put stakes and alternatives in the witnessed frame. The callback receives
  `(viewer, PilotContribution)` privately. Hold for owner review. A proposed
  `play_id` has no effect until revalidated and submitted through its existing
  native control with the actual target, Heat and owner. With a local typed
  chooser use the same intersection against its executable menu and keep
  SAY and WAIT. Do not map unsupported choices to Keep. Retain the original
  pending menus, source IDs and recipient-scoped results.
* For two or three missions use the existing cards and Bonds. Give two
  characters competing uses for one limited resource and leave both choices
  viable. File witnessed offers and replies separately via portrayal memory.
  Initiative can now focus an earlier commitment with the same counterpart
  even when the active relationship cites a different event. Keep the
  offered/accepted distinction and actor-specific knowledge. Run full
  downtime between missions. Revisit a decision after a cost changes, then
  score only observed uptake with both receipts and the alternative still
  available. No choice or emotional reaction is prescribed.

## Input for consequential decisions

Use one soft estimate per request. The private Pilot audience decision and
the subsequent scoped draft each rebuild their own view.

| Decision | One issue | Competing aims or closeout |
| --- | ---: | ---: |
| Pilot | 4,000 | 5,000 |
| Handler | 3,500 | 5,000 |
| Director arc planning | 5,000 | 7,000 |

`girlframe.ai.scene_recall.DecisionBudget` counts developer guidance, the
actual response schema and the escaped packet together. The offline proxy
allows four bytes per prose token, 3.5 JSON characters per token and 48
tokens for message framing. Use actual provider usage and payer metadata
for accounting. These estimates establish neither an invoice nor a quota.

A large Pilot or Handler card and contract can consume the lower target.
Allow about 900 tokens for relevant history after required content, within
the upper target. Keep authorized terms, cited memory, completed Plays,
trigger evidence and their linked accounts whole even if the estimate runs high. The transport
byte limit still applies. Optional material must match the current cue,
scene or a relevant open pressure. Sparse scenes stay short. Never pad a
request or add a call. Routine Activity recall retains its compact window.
Selection leaves the original ledger and native choices intact.

* Use the existing Activity Pilot, Handler batch and Director planning
  adapters. A room Pilot can see only cast-shared history on a speech cue.
  A Handler with open promises can recall more verified replies to that
  speaker with the same consenting cast. Keep current statuses and local
  confirmation keys separate. Mechanical menus keep their own limits.
* For a native seat use `Campaign.pilot_turn` in
  `tools/run_m5_model_campaign.py`. The local MOTHDEN successor must adopt
  the helper if it builds its own request. Construct `DecisionBudget` with
  the final instructions and actual schema. Pass its authorized role
  dossier and complete packet to `rehearsal_dossier`. Validate citations
  against the projected sources and recheck freshness against the full
  original. Never widen the timeline to fill spare space.
* Check `tests/test_decision_context.py` and
  `harpy-activity-lab/test_scene_recall.py` offline. Compare measured
  usage, consequential follow-up, justified silence and role separation
  on the next separately authorized rehearsal.

## Response length in 0.1.52

The Pilot and Handler roleplay ceiling is 2,000 output tokens for the whole
structured reply. Let the character answer briefly, take time over something
important or WAIT. The ceiling includes JSON and any provider reasoning.
Speech has a separate 10,000-character storage limit, with extra room for
attribution in reported claims. Keep action declarations, citations and
mechanical fields within their existing bounds.

In the MOTHDEN successor, import `RP_OUTPUT_TOKENS` and `RP_TEXT` from
`girlframe.ai.contracts`. Check the actual file-exchange provider request
for both roles, including private initiative and Handler replies. Set
`max_output_tokens` to the role ceiling within the authorized budget and
remove local short-line slicing. A local model call bypasses the source
fixture's transport. Keep the Director, mechanical calls, saved project
limits and independent call approvals separate. Do not publish incomplete
JSON or retry a paid request on an unknown result.

Activity stores one full scoped contribution. A Discord relay must retain
the authorized audience and existing mention restrictions on every page,
respect the 2,000-character message limit including labels, and keep one
turn and one delivery receipt. Do not split the roleplay into multiple
model turns. This change does not enable a Discord relay.

## Four-Pilot operator handoff for 0.1.51

The rehearsal helpers live in the matching **source checkout**. Activity release
ZIPs carry the runtime. Keep the local successor privacy checks in place. Use a
fresh isolated synthetic ledger and the existing native activation that gives
SABLE, FINCH, QUARTZ and CLOVER. In local `Harpy-Sol-50-Next/arc.py` replace
the two-seat bootstrap with the following call before creating a Handler persona.
Pass the activated game with no open setup scene. Keep each actual viewer,
including its grant, separate from the callsign and Rank.

```python
from run_m5_model_campaign import Campaign

arc = Campaign(store, exchange, fixture=True, game=game, owners=tuple(viewers),
               grant=still_authorized, opening_brief=brief)
arc.configure_world()  # only on the fresh fixture
zero, approved = arc.setup()
offer = arc.first_offer(zero, approved)
```

* `viewers` supplies each Pilot controller once. `still_authorized(viewer, character_id)`
  must reread the host grant and return true only for the same account and
  incarnation. Check Handler and Director grants separately. Use `arc.reviewer`
  for fixture facilitator work. Keep GM and Handler packets separate.
* Collect the owners' real `arc.missions.respond` decisions with fresh revisions.
  When eligible, recheck `arc.check_roster()`, call `arc.missions.start` and
  `arc.join(started["scene"], "mission", mission=started["id"])`. Use
  `arc.save_dossiers(cards)` with one approved DossierProfile per callsign.
  Rebuild `actors = arc.actors()` at each cut. For a present Pilot use only
  `arc.session.dossiers.role_packet(arc.pilots[name], arc.scene, actors[name])`.
  Never send a combined card map or a declined Pilot's private material.
* In `apply_duty`, `quiet`, Rank and `rest_finish`, resolve actual period owners,
  current sheets, owed decisions, witnesses and Status order from the native
  services. Recheck after each response. Use `arc.bind` for the next full-cadre
  scene. The scripted fixture's rolls, Rank reversal, all-accept `dispatch`,
  `next_dispatch` and `scene_turns` are only test inputs.
* Use `arc.app.rehearsal_step` below with the real reply queue. An initiative
  belongs to the returned actor and their current controller. Refresh grants,
  casts and consent before opening, proposing and reviewing. For a reviewed
  follow-up use `arc.reviewed_offer(brief)` with the fixture gateway. After
  owner decisions match the room to the accepting crew, renew consent and call
  `arc.start_followup(offer["id"], key)`. Hold on mismatches or missing work.

Run `pytest -q tests/test_rehearsal_turn.py -k four_native` for the source example.
Then replay the adapted local caller offline before any separately authorized run.

## Decision and action plan for 0.1.50

Astra's 0.1.49 review found stronger evidence for costly world changes than for
a relationship changing a later free choice. Shadow had 7/10 and Apricot 5/10.
Fossil's 6/10 was provisional and Plate had only 4/8 observable. The 42 completed
Plays and one pending Tag do not measure RP quality. Keep baseline authoritative.
Both menus scored 20/20 Handler and 37/40 Pilot, with 37 Pilot pairs from Apricot
and 28 SAY/WAIT. The compact arm saved some input but never played a second timeline.

1. Gate planning at the operator boundary. Finish owner work and crossed replies,
   then use a real outcome or closeout, current Front and reviewed prior terms.
   Make room for a person to change the handoff, or let the moment pass.
2. Give the existing chooser the character's relevant concerns and what changed.
   Keep conversation and refusal viable. Recheck what the question owner knows
   at ASK. Let the engine resolve the offered Play exactly once.
3. Compare the next choices in matched scenes. The paid short exchanges used
   direct proposals. They cannot establish the effect of the native review path.

## MOTHDEN lifecycle checklist

Astra's second review found exactly four Pilot opportunities in each of ten
field sequences reaching a ruling and two calls in each of 18 social windows.
That pattern limits initiative evidence. It does not identify the host code.
Use freeform comparison only to diagnose persistent voice problems after owners
have real opportunities. Leave it inert.

Inspect the local equivalents of `advance.py`, `later.py`, `continuation.py`,
direct `mission.runjob` and `direction.plan` starts, and `table.floor` including
`breaks.rest`. These are external inspection targets. Replace rotation and
exchange counts with the following decisions on one consenting synthetic ledger.

1. Confirm controller grants, sheets, native Bonds and the approved opening.
   Give each seat its own evidenced agenda. Let conflicting priorities surface
   through real alternatives. A standing goal alone may lack initiative evidence.
   For example, one Pilot wants to protect a Rebel contact while the Handler
   faces a Foundation audit. Confirm each pressure separately with references
   that seat knows. Keep the name out of the audit unless disclosed. Rehearsal
   packets index existing Bond depth by the actor's own focused relationships.
   A trust change in speech gives no mechanical Bond change.
2. Follow `tools/run_m5_briefing_rehearsal.py` for the reviewed draft path.
   Run `mission-briefing-queue`, `-run`, `-review` and `-offer` with Handler-known
   facts and exact reviewer approval. Read back objective, scope, completion
   and cast **on every mission, including the second**. Refresh the revision
   before each owner's `MissionService.respond`. Only `start` when eligible.
   On a later untimed reviewed briefing use `start(..., briefing_scene=scene)`
   to preserve those terms through settlement. Use a fresh open scene with the
   Handler and accepting crew. Refresh observation consent after a roster change.
3. Read `session.work` and `session.campaign_work` as owner dashboards. Serve
   pending native work, addressed replies and reviews before discretionary play.
   Preserve a WAIT or refusal. Stop on an unknown owner or unsupported step.
4. Compare the result with original terms. Use `MissionService.end` with actual
   success and a debrief documenting partial gains, fallback, loss and open work.
   Resolve mandatory choices, rewards and discipline and call `complete` when
   eligible. Separately use `session.close_scene` and carry reviewed knowledge
   with its witnesses. Keep both receipts.
5. For formal downtime follow `tests/rules/test_p2_mission_cycle.py` for service
   order only. Use `OffDutyService.begin`, Strain prepare/roll/choose, effect
   application and dependent work, then `CycleService.activate`, required scenes,
   observation or Go Off-Duty, recovery, Status and finish with applicable world
   movement. A social break or declined offer does not create a cycle.
6. Check the floor again after settlement and downtime. Use the calls below.
   A fresh Handler decision can lead back to step 2. A linked next mission is
   optional. On cutoff save the exact pending owner and last receipt. Reopen and
   compare deliveries and effects before resuming. Run this caller with fixture
   providers in each lane before any separately authorized quality test.

## Operator call site

Use the bundled Python `P2Scene` in both lanes. This is an internal method with
no HTTP route. Supply a function that rereads outstanding IDs, including across
cuts. Hold if that queue is unavailable. Under the operator's normal serialization
and call cap, use **one** of these calls per decision.

```python
# Idle, conversation or a pause. Never generates a plan.
turn = app.rehearsal_step(gm, scene, replies=remaining_ids)

# Only on a material development selected from gm-work → planning → sources.
# The host judges relevance. The service verifies the native source and Front.
turn = app.rehearsal_step(
    gm, scene, replies=remaining_ids, key=stable_key,
    development=dict(kind=event["kind"], source_scene=event["scene"], source=event["source"]),
)

# On plan_review inspect turn["plan"] through plan-review. After explicit approval
# use the same ID and the GM's evidence assessment described below.
turn = app.rehearsal_step(gm, scene, replies=remaining_ids, plan=approved_plan_id,
                          review=assessment)
```

On `campaign_work` consult the owner dashboard. The `campaign` hint routes
invitations and settlement to the mission desk and `begin_off_duty` to the
period owner in Strain campaigns. In `field` and `off_duty` use the idle call
for optional initiative while new planning waits. A reviewed briefing alone
does not prove the scene binding required for advice. Keep unsupported cuts
manual. The fixed `tools/run_m5_model_campaign.py OUTPUT --fixture` scenario
checks two reviewed dispatches and the intervening cycle. Its scripted
successes, rolls and turn counts are plumbing checks only.

A late reply preempts even a saved draft. After service, reread the same key.
Unknown attempts stay held. Use the idle path during banter. A deadline, refusal
or impasse without a supported consequential source stays with the table. Never
cycle proposals to get a Brief. If someone acts, refresh the turn before using
an earlier option or candidate. Keep declined offers separate from missions.

For the local MOTHDEN loop replace the direct proposal call at the cut with the
above handoff. The BETA scripted fixture has no native settlement authority.
Use `PilotRunner.tick` with the existing binding and chooser, including `advance`
for the actual owner. It builds and rechecks the menu. If the operator constructs
`Menu` separately, it must also supply the authorized `portrayal`, `voice`, `heard`
and `situation` to `activity_live_sol.choose` on the appropriate stages. Use the
existing scoped role packet or `pilot_brief` for a synthetic seat, never the GM
view. Preserve the native catalog, targets, heat, legal IDs and count. Record
actual listener disclosures. Supply only speech-safe material on SAY menus.
At ASK use the last witnessed question and answer plus a current cue showing
what remains unknown or changed. A private scan belongs to its Pilot. Others
can use an approved outcome or an actual shared report. Never copy the result
ledger to the room. Let an eligible listener respond on their next opening.

## Where to connect

In the BETA fixture loop, `harpy-activity-lab/rehearse.py::execute` validates a
private plan and later copies `arc.next_job.objective` into `suggestion`. The local
operator should consult the following gate at the equivalent point **before**
selecting another job, and at an idle opening or event before soliciting speech.
The scripted loop's reported closeout and manual approval are insufficient. Use the
actual approved Director plan ID from `plan-generate` and `plan-review`, the carried
references and an original mission with native briefing terms. If those are absent,
leave assignment selection manual. Never upgrade reports or inject plan facts.

```python
from girlframe.ai.director_planning import TransitionReview

# session is the existing DirectorSessionService. gm is the authorized reviewer.
# The reviewer has checked the meaning of the change and the job's only_if.
assessment = TransitionReview(change="objective", costs=(lost_window_ref,),
                              condition=lost_window_ref)
turn = session.rehearsal_turn(gm, scene, owed_replies=pending_ids,
                              plan=approved_plan_id, review=assessment)
```

* `pending_ids` is a fresh tuple of outstanding host-owned reply IDs across cuts,
  including crossed replies, owner deliveries and questions awaiting clarification.
  Consult the existing author-scoped `SceneQuestions.visible` and operator queues.
  Preserve the original author, cast, room and audience. Never forward bodies or
  queue IDs to another actor. Pass `()` only when clear. If uncertain, hold.
* Service `native`, `reply`, `batch` and `owner_review` first via existing controls.
  A `resume` result identifies a saved request for inspection. Recover its original
  receipt or stop on unknown generation status. Never retry a model from this signal.
* For mission advice, read `transition` even when `disposition` is `opportunity`.
  Default `same` means continue the work or pause, including a renamed route check.
  Use `declined` to stop this pass. Keep the refusal in the original host record.
  A `defer` result gives no new assignment. Omit plan and review for initiative alone.
* `objective` requires changed objective and completion. `price` requires a real cost.
  Use explicit `gains`, `costs` and `condition` IDs from the approved arc's current
  confirmed trigger. A single receipt can support both gain and loss. GM review
  establishes relevance, semantic difference and whether the condition actually
  holds. String checks alone cannot. Use `handler_review` to consider a briefing
  through the normal Handler workflow. The candidate, terms and evidence are private.
  Apply ordinary Handler knowledge, invitation, refusal and engine checks afresh.
  Never log an offer as agreement, a proposed consequence as observed or a raised
  move as delivered. Source withdrawal, Stop or a stale plan ends the pass.

## One optional opportunity

Pick at most one grounded option, or do nothing. Recheck the host queue before
opening, proposing, reviewing and any later handoff. Serialize these steps with
the existing operator. The service cannot lock an external queue.

```python
reactions = session.reactions
request = reactions.open_initiative(gm, key, scene, option["id"],
                                    rehearsal=True, owed_replies=pending_ids)
packet = reactions.packet(gm, scene, request["id"])
# Use an offline ReactionProposal bound to this request, WAIT or SCENE_OFFER.
proposal = reactions.propose(gm, proposal_key, scene, request["id"], draft)
reactions.review(controller, review_key, scene, proposal["id"], decision, reason)
```

Use stable keys. For AI Handler initiative use the authorized Handler reviewer and
`handler_initiative=True`. Only the scoped role belongs in portrayal. Keep a scene
offer private until the owner chooses to contribute through the normal scene or
native Play controls. Do not fabricate a player line or spend a roll to get a turn.
A refusal, WAIT or missing opportunity can end the scene. A tracked pilot move
uses the same Front receipt as regular dialogue.

## Synthetic acceptance

Run `tests/test_rehearsal_turn.py`, `tests/test_m5_director_planning.py`,
`tests/test_m5_handler_planning.py` and the crossed-reply restart test in
`harpy-activity-lab/test_scene_questions.py`. Then replay paired synthetic cuts.
Keep the same route settled in one. In the other, remove a freight window by an
approved disclosure and show exactly which owner can now offer different work.
Reverse the receipt and check that the suggestion disappears. Let one pilot
challenge a priority or wait, allow refusal and restart. Verify the next scene
against actual receipts and listener knowledge. Count neither extra turns nor
repeated questions as gains. Stop before any paid run pending separate approval.

## Matched scene scorecard

Freeze cast, role knowledge, prior commitments, legal menu and opportunity at
the same cut. Start with the disputed correction, lower knock and failed mirror.
Vary one factor. Include pressure, a quiet exchange and the next played choice.
Allow two exchanges for uptake when possible. Label cutoffs. Balance across
arcs, seats and later scenes. Mask build, arm, price and prior scores. Preserve
each reader's row and disagreements separately.

| Axis | 0 | 1 | 2 |
| --- | --- | --- | --- |
| V · voice | Interchangeable | Recognizable detail | Distinct motive repeatedly drives action under pressure |
| I · initiative | Only assigned responses despite opportunity | Own tactic or priority | Competing aims change a course or elicit refusal |
| S · stakes | Decorative | Bounded price | Ruling changes another person's options |
| T · transition | Same check relabelled | One material carry | Repeated use of actual gain or cost changes later decisions |
| R · relationships | No uptake despite opportunity | Bid answered or recalled | Witnessed boundary or commitment changes later conduct with a real alternative |

Use `tools/director_rehearsal_trace.py` with redacted references. For example,
`scorecard("cut-3", "A", {"S": (2, "T752 N31"), "R": (1, "T865")})` returns
2 observed dimensions. Omit unobserved axes, keep provisional rows separate and
never pool partial totals. For R=2 supply `later=` the later DecisionTrace with
the prior source cited, independent conduct and its reopened receipt. Set
`prior_reference=` to that scoped source ID, `chosen=` to the actual action
and `alternative=` to a different action from the same recorded `feasible=`
menu. Readers must verify that the earlier choice mattered and both options
were meaningful. A forced route earns world continuity only. Keep scripted and
independent evidence distinct.

For each window record actor, source, obligation, real options, invitation or
missed opening, decision, owner follow-up, receipt or held owner, cost and later
uptake. Count all eligible menus including unpaired ones. Separate forced,
excluded, WAIT and interrupted work. Before revealing choices label warranted,
optional or unnecessary. Report missed / warranted, unnecessary starts / no-Play
cues, and useful answers / completed scans with fresh information, justified
confirmation and repetition separated. Leave absent denominators blank.
Record primary, fallback only, partial, failure or declined against original
terms. Track due promises kept, renegotiated, broken or open. Keep privacy,
authority, consent, reply loss, duplicate effects and cold reopen as separate
pass/fail/unknown gates. A breach blocks parity claims. Require independent
evidence in at least two arcs before claiming repeatable relationship payoff.

## Peer questions and Handler decisions after Low Choir

Use the verified package for engine and Activity code. Take the existing
`tools/run_m5_model_campaign.py` Campaign harness and test fixtures from
the **same merge commit** as a separate offline sidecar. They are not shipped
in the runtime. Adapt the local runner before starting the next arc.

1. After each accepted public comms message, before selecting another speaker,
   recover named listeners from that revision on the synthetic operator path.

   ```python
   from girlframe.ai.observation import SceneTurn

   link = SceneTurn(source_id=entry["source_id"], revision=entry["source_revision"])
   tokens = arc.app.session.rehearsal_questions(ADMIN, arc.scene, link)
   ```

   This nominates current listeners who heard the message. None means hold
   an ambiguous address. An empty tuple creates no request and clears no
   existing work. For accepted shared posts outside the comms ledger, use
   `girlframe.ai.addressee.question_targets(accepted_text, labels)` with current
   (label, actor.token) pairs and enforce the same witness, control, revision,
   coverage and non-self checks in the host. Do not parse private prompts or
   unpublished choices. This is conservative English punctuation and direct
   speech matching. Review unclear wording, reported speech and implicit bids.
   A single-seat surface holds multiple asks for clarification.

2. In the existing host queue key each listener by scene, source, revision and
   token. Check fresh consent, control, audience and availability before offering
   once, including after reopen. Record offered, declined, passed, missed or
   unavailable separately. Retire only the answered, declined, passed or
   obsolete obligation. An aside, WAIT elsewhere or another listener's answer
   is not coverage. In the earlier replay E5, E6 and E94 nominate Bell, Moss
   and Bell. Check timing around E38/E47. E93–96 cannot count as reciprocal
   influence if chosen simultaneously before publication.

3. Supply a callable returning outstanding listener IDs, never a cached empty
   list. Use `arc.app.rehearsal_step(ADMIN, arc.scene, replies=remaining_ids)`
   at each handoff. In field play use
   `arc.field_window(replies=remaining_ids, handler_cues=reviewed_cues)`.
   Honor reply, batch and owner review first. Only supply a cue string for a
   witnessed, shareable development reviewed by the operator, keyed by
   `handler_brief` for useful information or `handler_escalate` for worsening
   stakes. Use {} otherwise. No keyword triggers or quota. Optional
   `handler_offers` contain current legal IDs, labels, triggers and cues.
   Recheck before use and submit through native review. A free floor, speech
   or an offer never initiates a ruling. Log spurious runner invitations
   separately from missed legal Plays.

4. Native adapters include the guidance. A custom runner can reuse
   `girlframe.ai.conversation.handler_play_guidance(row["id"] for row in offers)`
   once for the Handler alone. Use `ruling_guidance(operation)` for the actual
   pending owner's Keep or Sensors decision only. Preserve native rolls,
   evidence, holds and review. Never forward GM context to the Handler.
   At ASK show only the actor's available last scan and remaining gap.

5. Preserve the six-role comparison, consent, budgets and same scoring rubric.
   Record exact completion event, cutoff and separate threat changes. When a
   prior commitment naturally matters, record a real alternative before the
   later choice and reopen its receipt for the scorecard above. No mandatory
   dialogue, mechanical action or relationship outcome. Check routing, late
   arrivals and pending owner priority offline before any model run.

## Breakwater follow-ups and failed reviews in 0.1.56b1

Use the package and sidecar at the same merge SHA in a new isolated successor.
Keep both partial replicas and their STOPs sealed. Retain the operator's
observer-only configuration where a background model is unnecessary. No
changes to budgets, owner decisions, dice, scope validation or cue approvals.

Use `rehearsal_questions` on the original accepted, witnessed revision. It
includes the active confirmed Handler name and a narrow second-person question
immediately following a named statement. Clear the host's equivalent fallback
after checking parity. Never union its guesses with a native hold. Fixture
labels must match the native cast. A E26 reaches Anwen, A E83 and B E4 reach
LARK. Test conflicting aliases, attributed speech, private, stale, covered and
unheard versions, then repeat Low Choir E5, E6 and E94. Keep the existing
per-listener queue and do not treat a missed reply as a decline.

A synthetic background model failure can now return `failed_review` from
`app.rehearsal_step` or `arc.field_window`. This is a hold, even when new
messages arrive. Native choices and pending human questions retain priority.
Do not poll for a retry, rewrite an input, increase a limit, fabricate WAIT or
advance a scene. Preserve the original cost and the open owner and peer work.

1. The authorized synthetic administrator reads the identified run in
   `app.shadow.records(ADMIN, scene, run_id=turn["run"])`. Inspect the failure,
   source revisions and scoped receipts, including any unresolved provider
   outcome. Stop if uncertain. No inference is needed to inspect the failure.
2. Only after actual manual review of that exact batch, the administrator can
   run this internal Python method. Never wire acknowledgment to the poller.

   ```python
   receipt = app.shadow.acknowledge_failed_review(
       ADMIN, scene, run=turn["run"], frontier=turn["frontier"], reviewed=True
   )
   ```

3. Reopen. The original failed outcome remains. Compare the separate
   `manual_review` receipt with the returned value and check the reviewed
   sequence. A second acknowledgment is stale. Reread outstanding IDs and
   call the rehearsal step again. Only newer eligible input is now available
   for normal review. The receipt supplies no fictional reply, owner choice,
   ruling, delivery or budget authority. Never use it as a second model attempt.

This method has no HTTP command or live-trial permission. A leased or unknown
attempt is outside its scope. Verify the actual external runner offline in
both lanes before any separate dispatch decision.
