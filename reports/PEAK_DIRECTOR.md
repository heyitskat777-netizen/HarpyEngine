# Peak GIRL FRAME · Activity guide

## Participation in new campaigns

Starting with 0.1.41 and 0.1.41b1, opening a new single-scene Activity introduction records a campaign default. Joining means participating in the AI features the host has configured. No separate grant is needed for the features below. Existing campaigns keep their original controls. No past introduction or dialogue is imported. A specific opt-out takes precedence over the default.

- Before closing the intro, use **Campaign bible** to exclude the intro or turn off personal or cast sources. An excluded participant blocks sending the group introduction. Only selected sheet fields, goal, hook, desired spotlight and eligible starting Bond histories can accompany it. Either participant can exclude a shared Bond. A later permission change invalidates earlier review for future use. It cannot retract a previous request.
- Under **AI replies**, pilots can stop Handler memory or cancel an opening for that room. An eligible empty shared room can receive one check-in after two quiet minutes. A prior player post cancels the opportunity. No pending commitment means no opening request. New dialogue can record and settle promises automatically. Manual tracking, reopening and release remain available.
- The host still chooses the provider, enables the campaign features and assigns roles. A proposal gives no authority to dispatch or settle an outcome. Existing stop, observation, audience and private-scene restrictions remain in force.

The sections below document the sequence of offline rehearsals. References to opt-in controls describe earlier campaigns and are superseded by the defaults above for new Activity campaigns.

## Where it appears

1. In the private Campaign bible review, the proposed first mission can now carry a structure, 1–10 intensity, Foundation priority, opposition, hard choice and potential reward. Existing drafts without this field still load. The reviewed objective is still the only objective passed to first briefing review.
2. In Facilitator review → Private ensemble planning, choose a confirmed Play outcome or reviewed closeout with a current sourced Front. Draft and open the plan. A consequential source can produce one private arc revision alongside zero to three actor moves. It identifies the change, the advantage to preserve, a route to drop, an Off-Duty question and a conditional next job or no job. Inspect the cited evidence before approval. Silence remains valid.
3. Use the normal briefing editor to prepare an offer from authorized facts. The Handler still owns the terms and dispatch. The private proposal never flows automatically into a briefing. Each invitee still answers independently. The separate briefing writer has the same seven mission structures and guidance on earned advantages. Its v3 prompt makes older queued or unapproved v2 requests stale under the existing freshness check.

## Pacing and evidence

The rulebook supplies the seven structures (printed pp. 120–121) and Strain (pp. 140–150). The editorial preferences in `src/girlframe/ai/mission_direction.py` are suggestions. They do not change odds, difficulty, rewards, consequences, clock ticks or starting settings.

The baseline repeats after every three completed missions in the campaign. It suggests mission intensities 5, 7 and 9, interleaved with Off-Duty 3 and 5 and aftermath 2. Offers, cancellations, proposals and scene count do not advance it. This count is deliberately a fallback, not an arc ledger. Branches and early endings depend on supplied evidence and review. The private packet includes effective High tracks when available and Off-Duty context. Severity alone proves no event. No raw debrief, prior private proposal or campaign transcript is imported. New plans require approved evidence carried into the current context.

The reviewer must check semantic grounding and narrative quality. Structural checks cover the chosen Front, current citations for both trigger and Front, connection to actor moves and distinct evidence. Arc advice cannot bridge unrelated moves. Actor knowledge and recipient gates still run separately. Changed context hides obsolete advice. Approval applies no game effects and cannot enqueue an operation.

## Salt Crown update

At intensity 7, show two interests competing for a scarce opportunity and explain the cost of each route before the players commit. Allow good preparation to secure both. At Off-Duty 5, offer a choice about a personal cost, with a way to pass. For a mixed result, record the Handler's success or failure ruling in the mission workflow and carry each verified gain and loss in an approved report and Front. The planning service does not read raw debriefs. There is no new mechanical outcome tier.

Each planning request supplies the eligible full Front IDs as enums on both citation fields. The transport still requests a JSON object. Application checks enforce scope. When no Front is eligible, the prompt schema allows no moves and no arc revision. If the provider returns a unique eligible short key, the service proposes its full ID for private review, retaining the correction in the ledger. Check the displayed mapping and evidence before approving. No new provider call is made. Unrecognized IDs, ambiguous keys, duplicate moves or invalid evidence still fail closed. Older held attempts without stored responses are not reopened.

On this update, the existing Director and Handler planning modules passed all seven tests in 88.36 seconds. Replaying the rejected Mount Votive response with fixture ownership restored yielded the exact previously corrected answer. Ambiguous keys, missing IDs and unrelated evidence were rejected. Ruff passed on the five changed Python modules, targeted mypy passed on the four engine files and Node parsed the desk module. No live call, browser acceptance or full regression.

## Local verification

- Existing focused selection ran with `python -m pytest -q tests/test_m5_director_planning.py tests/test_m5_handler_planning.py tests/rules/test_ai_mission_briefing.py harpy-activity-lab/test_activity_introduction.py::test_single_intro_closes_once_and_gates_native_first_offer`. 14 passed in 132.65 seconds before the final connectivity and display refinement.
- Final offline walkthrough used the existing synthetic closeout fixture, a temporary ledger and an in-memory response through ModelDirectorPlanning. The private arc revision with two connected actor moves was saved, reviewed and reopened as approved with effects_applied false. A separate earlier walkthrough left moves empty.
- Final Ruff checks, mypy with silent imports over the seven changed engine modules, and Node module syntax passed. Seven pre-existing Python files matched both pinned revisions by Git blob. Each changed JavaScript hunk matched once in each pinned UI source. Other local UI edits are excluded.
- No new test files, full regression, browser acceptance, paid calls, real campaign data or remote changes. The offline response demonstrates the contract and review route. It does not measure a live model's storytelling.

## Mercy Row update · personal hooks and introductory Handler

In the single playable introduction, grant Bible access and optionally share character hooks. The additional grant covers goal, story hook and desired spotlight for the active attached character. An accepted starting pilot Bond needs both grants, matching history on both sheets and positive current depth. Existing transcript permission does not add the new grant. This control governs the Director path. The opening Handler still uses the existing Session Zero worksheet.

Review the proposed trigger, opportunity, payoff, boundary and introduction citation alongside the first offer. Approval binds the source text and character identities. The Bond may grow normally. A changed source set, withdrawal or missing active Bond invalidates the set. Check the current cast again before each private planning request. The optional character_hooks field carries at most six entries. The arc_revision may cite up to two distinct hook_refs. last_suggested records the prior reviewed proposal in another scene. Carry actual choices by report and Front, including any refusals the players want remembered. Never use a hook as evidence. Review private prose for disclosure before using an offer. No extra model pass or automatic dispatch.

An enrolled AI Handler can now respond through the managed queue in the bound introductory room. Check the opening and its frozen audience, active controller, current speaker, opt-outs, and native scene. Legacy unbound rooms stay out. The Handler's participation does not authorize personal hooks.

Scope is local synthetic Activity planning. NPC and Handler Bonds, later-created relationships without a shared sheet history, automatic hook retirement and a mid-campaign reapproval flow are outside this slice.

Local verification used the existing planning modules and single introduction close-to-offer check (8 passed). Ruff, targeted mypy and desk module syntax passed. An offline synthetic rehearsal recorded three accepted missions, two completed Off-Duty periods and a live Bond depth of 2 after the first mission. Check for all eligible hooks after normal depth growth. No live provider, browser or deployment verification.

## Dross Nine update · pilot Bonds with NPCs and the Handler

Use the new **Allow intro, sheets and NPC / Handler Bonds** control before closing the single playable introduction. Story sharing stays separate. Existing grants do not include this option. A manual Handler must grant access too. The managed bot path checks original control. Turning off either grant preserves the other. Changing a permission invalidates the earlier review.

- A pilot’s starting NPC slot must be linked to an actual living, revealed NPC through the world service. Share only the public name, role, pilot’s saved perspective and positive current depth. A name match alone establishes nothing.
- For the current Handler, check the activated persona and accepted starting agreement against the proposal and answer receipts. Share its wording, name and current depth. No background or private Handler notes go through this path.
- Each new source is bound independently to the pilot character and counterpart. Recheck depth and identity before planning. A zero-depth link disappears without disabling unrelated links. The pilot must be in the scene. Mentioning a counterpart does not put them there, make them a witness, or authorize a move.
- Use current Front evidence for what anyone actually promised or did. The Director can propose a decision or opportunity but cannot apply a Bond change. Keep Handler speech on its separate role-known input path. No new automatic model calls.

This slice requires starting records before Bible approval. It does not infer links for characters introduced later or authorize the NPC Bond Play. The existing local rules registry still gates that Play separately. Synthetic verification covered the introduction, planning, seven Handler creation variants and the existing NPC Play fixture (16 checks). No live service, browser acceptance or remote rollout.

## Chapel Deep update · AI Handler relationship memory

In the managed scene's **AI replies** panel, each human pilot can allow memory for their current character. This is separate from Bible permissions and ordinary reply permission. The default is off. Permission is scoped to the current campaign, Handler enrollment and character. Every pilot present must opt in. Changing an opt-in starts a new history for that group, even after re-enabling. Turning it off leaves transcripts untouched. This narrow path skips groups with AI pilots or a separate introductory observer.

On an eligible new shared turn, retrieve up to four previously delivered public replies from this Handler to this pilot with the same cast. The source is the dialogue ledger. The memory index stores verified references and fingerprints. No retroactive import of old messages. Do not send IDs, other pilots’ replies, private scenes, player transcripts, Director advice or the Bible through this field. The existing prompt receives a chronological list only when available. Recent reply memory alone adds no generation or mechanical effect. The optional quiet opening below has its own permission and one model decision.

Lookup respects control changes, enrollment scope, policy epoch, character incarnations and the current grants. Check the original speaker, recipient, reply status, room, text fingerprint and source withdrawals. Recompute before delivery so a change can block a pending reply. An unmarked line establishes only what the Handler said. Players or the table establish follow-through. Later replies can correct earlier ones. Private requests, other NPCs and AI pilots do not receive this memory.

## Saint Orra update · Persistent promises and quiet openings

In **AI replies**, a pilot with shared Handler memory enabled can select one of the last four eligible Handler replies addressed to them and choose **Track promise**. Check the line actually contains the commitment. Pinning preserves its reference through later conversations and service restarts with the same enrollment, grants and cast. A terse answer may omit details. No player transcript or private note is imported to fill gaps.

That pilot can manually mark the promise **fulfilled** after play or **release** it. Those manual choices are final. The store keeps the original verified reference, status, revision and whether a check-in was delivered. Up to six open promises and the four most recent fulfilled source lines per relationship can be projected alongside recent dialogue. Released lines are excluded from recall. Previous withdrawal and identity protections still apply. The service verifies any automatic update as described below.

In a fresh shared room outside the introduction, every pilot must separately allow the Handler to speak first. After two quiet minutes the normal worker can offer one SAY or WAIT decision on the oldest open promise without a delivered check-in. No pilot post is required. No eligible promise means no call. Only the selected line and its open status go into this turn alongside recipient and voice cues. A new post, loss of permission, changed source, safety stop or stale claim can invalidate it. Unclaimed opportunities expire after the normal freshness window. A claimed opportunity is never replayed. WAIT leaves the promise eligible in a later room. Delivering the check-in uses its one opportunity and normally leaves the obligation open.

The opening is a public line, with no mission dispatch, Bond change or other rules effect. It does not replace role-specific memory for ordinary replies. These controls are separate from private Director planning. Scheduled and out-of-scene messaging are outside this path.

## Rime House update · Automatic promises

Under **AI replies**, new shared memory grants include automatic tracking. Older grants stay manual until each owner enables the upgrade. This keeps existing references. Detection starts with new dialogue after all current pilots agree. Permission to start a conversation remains separate and per room.

The ordinary Handler decision can identify one specific, first-person future undertaking. The local service requires a verbatim passage in a delivered public answer. It saves offsets into that verified answer. Ambiguous requests should get a clarification before an agreement. The service rejects ungrounded wording and common hedges. It does not keep the pilot’s request in memory or use the private Bible. The manual control remains for missed agreements.

An opening can itself keep a promise to say particular words at a quiet break. The words must be in the original request and quoted in the delivered agreement. Only an exact delivery, ignoring case and an optional recipient prefix, counts. Otherwise the check-in alone leaves the agreement open. For other actions a normal reply decision can point to the pilot’s own report of completion. The service checks the current transmission, recipient, promise revision, exact evidence, shared vocabulary and past action, and filters out questions, negatives and uncertain wording. A held or stale decision cannot settle a promise. Receipts are verified against the original ledger before recall. A pilot can reopen a mistaken automatic completion.

These are conservative English-language checks. They cannot prove an offscreen event, infer the right trigger for every future condition or resolve all pronouns. A commitment is a relationship record only. It cannot alter a Bond, dispatch an order, settle a rules decision or certify a mission result. The feature adds no separate classifier call.

When the addressed pilot answers an opening, the Handler can see her own verified opening in the same room with the same listeners. Preserve the owner of an item and the agreed timing. If the pilot accepts a clear offer, follow through on Anwen’s side and leave the pilot’s response to them. The opening and an acceptance alone do not establish that an item changed hands.

## Scene recall in 0.1.43 and 0.1.43b1

Activity keeps the original campaign ledger, consent checks, audience projection,
quiet windows and review steps. The shared selector in
`src/girlframe/ai/scene_recall.py` works only on the sources available for one
request. It adds no storage, provider calls or game effects. The engine still
checks the complete source snapshot before applying a response.

- In **Private ensemble planning**, the confirmed trigger, eligible Front evidence,
  mission terms, native outcomes and dossier sources stay in scope. Location,
  scene details, the current event and Front situation can recall other matching
  evidence and approved hooks. Off-Duty can surface a quiet-break hook. Recent
  suggestions and pilot spotlight break ties. A hook can suggest an opportunity
  only in private planning. It cannot serve as evidence for an actor's move.
- **Reviewed Activity** builds the Handler and Pilot views independently. The
  latest two current references, scene details and sources for active opportunities,
  decisions, relationships and prior contributions remain available. Private
  Handler debriefs stay separate. Pilot speech is selected again from the view
  shared with the intended listeners. A link between accounts is visible only
  if the native view supplied it. Keep competing claims and corrections together
  in source order. Use their original classifications to assess what is confirmed.
- In an **ordinary shared room**, the Handler can recall up to two matching older
  lines from the last 24 memory references for that speaker and exact consenting
  cast, plus the latest eligible follow-up in the same room. Promise receipts,
  quiet openings and their priority retain their own checks. The background Pilot
  can recall one matching earlier reply alongside its latest one to that speaker.
  These are the character's own words. Another Pilot's dialogue, a private
  request or an unapproved transcript cannot supply new memories here.

Matching uses case-folded whole words of at least three characters and skips
common words. It can miss a paraphrase or match a word used in two senses.
Optional references are limited to six and 8 KiB per collection. An entire
linked group must fit. Optional hooks are limited to four and 12 KiB. Older
dialogue has a 1 KiB allowance. These budgets count escaped JSON items.
Required evidence takes priority and the existing transport limit still applies.

The design draws on WyvernChat's [lorebook triggers](https://wiki.wyvern.chat/Features/Lorebooks),
[personal and story timelines](https://wiki.wyvern.chat/en/Features/Memories)
and [location context](https://wiki.wyvern.chat/en/Features/Worlds/Environments-Locations).
HarpyEngine keeps its own campaign and character boundaries.

### Offline comparison and later rehearsal

The three synthetic Rime House closeouts used 18 hook inclusions on 0.1.42
and 10 with scene recall. Together the three Director requests went from
60,548 to 54,425 serialized bytes with the same offline transport settings.
The two input message contents, including the supplied schema, went from
15,431 to 14,026 tokens under the offline o200k_base encoding (9.1% fewer).
All three recorded decisions still passed source validation. This measures
one fixture. Live token counts, cache behavior, costs and prose quality remain
unknown. A relevant older Pilot reply can increase a short request.

Use the focused Activity checks in `test_scene_recall.py` and
`test_campaign_reply_pilots.py`. In a later authorized rehearsal, revisit a
named location or NPC after a topic change, check two speakers' different
accounts, and retire one source. Confirm that the next response respects the
remaining evidence, the right listener and an explicit opt-out. Let a quiet
opening pass, then check that a later eligible commitment can surface once.
Review the private plan and spectator transcript separately for disclosure,
voice and pacing. Compare the usage ledger for comparable turns.

## Pilot voice and continuity in 0.1.44 and 0.1.44b1

Read the [writing guide](../docs/PILOT_WRITING_GUIDE.md) for the twelve Pilot archetypes. Each has a different cadence at ease, under pressure and during repair. The short runtime guidance follows the approved archetype at creation, in reviewed scenes and in ordinary background Pilot dialogue. Custom voice text remains in place. Unknown archetypes receive no borrowed style.

**Persistence.** The approved dossier and current source records remain authoritative. File changes to personal pressures, intentions and relationships through the existing reviewed memory controls. The private audience decision receives a short index into the Pilot's current view. It highlights up to two open pressures, terms with the speaker, related decisions, recent continuity and relevant experiences. Exact word overlap and record order break ties. After reopening, rebuilding the index uses current evidence and the same consent checks. The public drafting step receives no index. Ordinary rooms still use their own narrower memory path. No extra provider request, automatic personality rewrite, private transcript store or migration is needed.

**Conversation.** During a reviewed batch, an eligible named question can stay in focus across an aside. Named questions take precedence over tracked opportunities, then a matching initiative cue can lead before ordinary rotation. A voluntary match yields priority on the next batch. Existing holds and human ownership still apply. This is one reviewed choice per batch. Several questions to the same Pilot can still need separate follow-up. In ordinary rooms, an undirected line can favor a matching Pilot among equally rested candidates only. Explicit addressees, quiet windows and the original claim guard remain in force.

**Care and consequences.** The Handler distinguishes immediate company from future duties. A narrow check excludes simple offers to sit, wait or stay with someone now. Explicit future offers remain eligible and require the existing evidence for settlement. Old records are unchanged. Use the existing review controls for ambiguous cases. Director guidance asks who can implement a recommendation, which established NPC has an independent interest and what a different downtime activity could offer. The Handler still judges mission outcomes. Only native resolutions can change mechanics.

**Evaluation.** These controls create opportunities. They do not establish that personalities are distinguishable in play, that two Pilots will disagree, or that a past interaction will materially change a later decision. Evaluate those on fresh scenes with the scoring criteria outside actor instructions. Local operator extensions need their own integration check.

### Offline checks for this change

MAIN started at `e8f60433` and BETA at `006bd298`. The following commands used Python 3.12, the repository dependencies, the locally built SDK and synthetic responses. Run from the checkout with `PYTHONPATH=src:tests:harpy-activity-lab`.

```sh
# Both branches, 14 cases
python -m pytest -q harpy-activity-lab/test_scene_recall.py harpy-activity-lab/test_scene_questions.py harpy-activity-lab/test_campaign_reply_pilots.py tests/test_peak_direction_memory.py tests/test_native_ai_pilot_initiative.py

# MAIN, another 33 cases
python -m pytest -q tests/test_m5_activity_pilots.py
python -m pytest -q harpy-activity-lab/test_background_pilots.py::test_ordinary_dialogue_reserves_one_current_pilot_turn
python -m pytest -q tests/test_director_decision_evidence.py::test_kept_promise_needs_two_parties_and_an_actual_result_then_reopens tests/rules/test_handler_personality_pairs.py::test_approved_pilot_experience_changes_the_same_handlers_next_mission tests/test_m5_activity_batch.py::test_handler_action_use_rechecks_attestation_through_review_and_reopen

# BETA, another 16 cases
python -m pytest -q tests/test_m5_activity_pilots.py -k 'each_archetype or direct_question or voluntary_initiative or pressure_revision or keeps_authorized or keeps_spoken_term or eligible_girls_rotate'
python -m pytest -q harpy-activity-lab/test_rehearsal_watch.py
```

All 47 MAIN and 30 BETA cases passed. Reruns are counted once. MAIN initially lacked Pillow and the compiled SDK. Installing the locked dependencies and building the SDK resolved those setup errors. Both branches passed Ruff lint and format checks on the changed Python files and mypy on the changed engine modules. Full regression, paid model play, remote CI and deployment are outside these local results.
