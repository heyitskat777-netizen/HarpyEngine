# Pilot Play routing

Activity source base `f6e2334b4ce6d335fcfd7946b2db0df439cffe2f` (Foundation Daily #40).
The [Play catalog](../src/girlframe/services/director_play_catalog.py) identifies the
native operations. Human controls and reviewed proposals use the existing Play rail,
specialist forms, Battlefield, or exact assigned work. Background execution uses
the narrower menu in `activity_pilot_worker.py`. Entries require the applicable
sheet, original role and source, campaign policy and safety state.

| Native Pilot Play IDs | Activity player or reviewed proposal | Background AI Pilot |
| --- | --- | --- |
| `keep_your_head`, `engage`, `check_sensors` | Scene or Battlefield form and separate original rulings | Mid scene Engage pairs two distinct maneuvers with explicit first and second Asset selections. The same eligible Asset may serve both. Low retains its damage choice. When M3 Plays requires a Battlefield opponent, the room cannot start Engage. Battlefield retains its separate turn menu. |
| `flirt`, `flirt_followthrough` | Original target, questions, effects, and later native obligation | An ordinary consented room can send the printed question or low rejection prompt to the original AI Pilot target. The initiating Pilot receives only the printed return question. Answers, follow-through confirmation and further assigned work use separate native cards. Intimacy, variant questions, identity changes and human choices remain with their original owners. |
| `receive_orders`, `disobey_orders` | Issued order, exact recipient and refusal child | Bounded response/refusal to an already issued order when its issuer and exact text match the consented cue. |
| `put_someone_beneath_you`, `dive_deep` | Scene forms and exact original rulings and continuations | The acting Pilot gets its original audible cue and printed effect labels. Beneath binds the original eligible cue author. Separate rulings, table responses and affected-owner choices stay with their assigned participants. |
| `defeat`, `reject_tag` | Native assignment and continuations | Bounded scene routing when exactly one eligible assignment is present. Later specialty and consent work remains assigned. |
| `go_off_duty`, `void_observation` | Period-specific starter and owned work | Ordinary background cue and supported activity, attendance, and recovery choices. The original period owns each continuation. |
| `all_out_assault`, `go_for_the_core` | Battlefield declaration, independent confirmation, turn and reach checks | Explicit Battlefield cue, current turn and confirmed declaration. The worker supports bounded owned damage choices. |
| `mockingbird_person` | Scene conversation trigger, saved-source roll, capabilities, counterpart Tag, group agreement, and departure | Ordinary cue can file a source for the exact eligible cue author, roll that saved source at zero Heat, and answer the Pilot's capabilities. An assigned AI interlocutor can author its own missing-capability Tag. Group agreement and departure stay in the existing owned controls. |
| `old_dog_new_pups` | Native Scene form needs the independently admitted rule, an original adviser or proven one-use lesson, and an eligible counterpart in the ordinary cast. The engine assigns the maxim and listening steps. | A consented ordinary cue can offer `ADVISE` for the exact cue author's Pilot incarnation. A confirmed AI Pilot can write its own maxim or answer advice assigned to it. Optional Low unmarking and directed or counter Plays use their existing native controls. |
| `snoop` | Native Scene form needs independent Snoop admission, a proven paid Requisition for this Frame, a known eligible owner and actual property access. The popup reports the gate that is blocking it. The property owner and facilitator retain their native private findings and factual choices. | A confirmed AI Pilot can select printed questions for its already-started, exact native Snoop. An ordinary cue alone supplies no reviewed property access. Background declaration and private findings, object confirmation, physical consequences, and capacity choices remain in the original Activity controls. |
| `brutalize`, `dose_up`, `easy_target`, `unassuming_doll`, `am_scrutinized`, `am_just_code`, `bonded_side` | Original scene specialist forms and source/decision owners | Reviewed native handoff. Background starter and specialist follow-ups remain open. |
| `living_battery`, `pandora_birth`, `consume_eat`, `consume_feral`, `consume_partake`, `prince_performer`, `nanobot_injection`, `doctor_support`, `enforcement_initiative`, `wyvern_explore`, `wyvern_rouse`, `wyvern_wraith`, `wyvern_protector`, `changeling_blank_slate`, `changeling_body_of_clay`, `ankou_processor`, `red_queen_consult`, `red_queen_panopticon`, `red_queen_memory`, `red_queen_transfer` | Battlefield Frame form, specialist scene form, or owned continuation according to the native source. Requisitions, range, prior work and actual authorization can gate each form. | Reviewed native handoff or owned Activity controls. Autonomous Frame starter and specialist follow-up routing remain open. |
| `mockingbird_sex`, `alpha_sex`, `princess_sex`, `stim_sex`, `oldgen_sex`, `casualty_sex`, `vatgrown_sex`, `newgirl_sex`, `bonded_sex` | Separate consent and individual registry gates | Private sources remain facilitator and owner work. |

The [existing source matrix](AI-PLAY-PARITY.md) records learned riders, contextual
actions, and individual continuation evidence. Handler, Harpy, and Gorgon control
routes have separate owners and are outside this Pilot verification.

## Mockingbird admission

The canonical rule `girl.mockingbird.bad-at-being-a-person` is implemented in
subset form and awaits independent review. Previously the Activity projected it
from the sheet but its preview, trigger filing, and roll required independent
registry verification. Those operations now recognize an explicit, digest-bound
`activity_specialist_rules` grant for a canonical Pilot. The omitted default is
still empty. The real registry and existing campaign settings are unchanged.
Fixture policy opts in to this one Pilot rule. Alternate-body and private-Play
admission retain their existing independent gates.

The reviewed suggestion and the Activity popup use the same native option ID.
The background start requires the cue author's exact actor token to occur in the
native counterpart list. It saves the native trigger and its worker receipt
atomically, then starts only that trigger in the original scene. The native roll
and choices use distinct durable keys. An interlocutor assignment checks the
original scene lock, queued native choice owner and exact giver actor.

## Focused verification

Run from the repository root with the locked development environment.

```sh
.venv/bin/python -m pytest -q \
  harpy-activity-lab/test_background_pilots.py \
  harpy-activity-lab/test_activity_pilot_continuations.py \
  harpy-activity-lab/test_scene_popup_plays.py \
  harpy-activity-lab/test_play_catalog.py \
  tests/rules/test_mockingbird_person.py \
  tests/rules/test_activity_integration.py \
  -k 'mockingbird or parity_checklist or specialist_scope or background_full_post or original_flirt_followthrough or battlefield_cue_waits or scene_followthrough'
```

Result: 24 passed, 99 deselected. Signed-in localhost tests exercised the Activity
post, native scene start and response endpoints. They checked the exact counterpart,
forged target denial, idempotent post and response replay, both Pilot roles,
saved authorship, one roll per conversation, and no added roll for Flirt
follow-through. The Battlefield fixture covered its explicit cue and original
declaration review. Popup and rule tests covered unapproved, low, and high
Mockingbird paths, distinct owners, and original departure rights. The synthetic
model fixture returned fixed choices. Browser rendering and live operation
require separate verification.

## Oldgen and Snoop follow-up

The follow-up starts from PR #44 head `4c8620c3448fa6ff239a4facda45e42f0b411216`.
Native Oldgen may materialize the ordinary scene cast while committing a
declaration. The worker saves the continuation's resulting scene scope in that
transaction and still rechecks current authority when it resumes. The recipient
receives the proved original maxim for the listening step. Snoop choices expose
printed question IDs on the exact pending native card. Choosing a question
does not answer it, assert that property exists, or confirm access to it.

```sh
HARPY_ACTIVITY_LOOPBACK_ONLY=1 .venv/bin/python -m pytest -q \
  harpy-activity-lab/test_pilot_specialist_routing.py \
  harpy-activity-lab/test_specialist_continuations.py \
  harpy-activity-lab/test_background_pilots.py \
  harpy-activity-lab/test_activity_pilot_continuations.py \
  harpy-activity-lab/test_play_catalog.py \
  tests/rules/test_enforcer_snoop.py tests/rules/test_oldgen.py \
  -k 'pilot_specialist_routing or snoop or oldgen or mockingbird or original_flirt_followthrough or parity_checklist or battlefield_cue_waits'
```

Result: 40 passed, 89 deselected. The signed-in localhost fixture exercised a
consented Activity post, an AI adviser and human listener, and the private
property owner's real response form after an AI Pilot selected Snoop questions.
It checked independent-review denial, missing paid Requisition denial, forged
target and wrong-owner rejection, exact replay, and one roll for each Play. These
fixtures use a temporary registry and fixed model responses.

The existing simulated Discord Playwright check passed on PR #44 and on the
follow-up with Chromium. It verifies both Pilot sheets, a separate Handler ruling,
retry, and the original roll after restart. The new specialist scenarios were
exercised through the signed-in Activity HTTP routes.
