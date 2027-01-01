# Offline handoff for consequential turns

Use an isolated, consenting synthetic Activity shadow ledger. These are internal Python
services for the existing operator. Nothing installs a scheduler, calls a provider,
migrates data, publishes dialogue or applies a Play. Keep the default lane for other
games. The local MOTHDEN extension is outside this repository.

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
