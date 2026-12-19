# Handler Play routing

Source baseline `f6e2334b4ce6d335fcfd7946b2db0df439cffe2f`. The inventory combines the rule registry, the native finite grants, the seven Handler playbooks, and the Activity’s existing specialist and Off-Duty controls. Each row distinguishes what the Activity can file from what an AI can propose or execute. Registry entries continue to require their existing rules review and campaign approval.

| Play | Activity and native resolution | Reviewed model eligibility and handoff | Standalone Handler |
| --- | --- | --- | --- |
| Brief Them on the Situation | Handler Plays. A reviewed briefing binds the original Pilot and exact wording. Its native notice is scoped to that participant. | Scoped batch or source-based reply. The original Handler starts the grant and files it through the native effect form. | Shared Brief gated on recipient verification. Private dialogue works. Private native Brief dispatch is missing from this checkout. |
| Punish Them | Handler Plays and Discipline. Separate original target, executor, attendance and execution work. | Source-based reply or reviewed native initiative. Original owners must supply the required instruction and choices. | Gated on original owners and Discipline. |
| Escalate the Situation | Handler Plays. Original Handler files the change and stakes. | Source-based reply or reviewed initiative. Batch can suggest it when a known tactical update or reviewed urgent report links to established evidence shared with its original speaker. The draft creates no dialogue delivery. | Native dispatch missing. |
| Introduce the Support | Handler Plays. Requires a canonical location and the native employee record. | Batch can suggest a shared, established support arrival with a canonical location available. Source-based reply and reviewed initiative can open the owned form. | Native dispatch missing. |
| Mess with Status, Tags or Assets | Handler Plays. Original affected actor and valid Status, Tag or undamaged Asset. Native follow-ups retain their owners. | Source-based reply or reviewed initiative. The original Handler chooses the specific effect. | Gated on the native owner and effect. |
| Place an Expectation on Them | Handler Plays. Requires the expectation and stakes. A separate player response stays with its owner. | Scoped batch, source-based reply or reviewed initiative. Original Handler files the effect. | Native dispatch missing. |
| Go Off-Duty | Handler Plays and Off-Duty. Requires an actual period and the original participating Girls. | Source-based reply or reviewed native initiative when the period exists. Follow-up scene, recovery and Status work retain their owners. | Gated on the actual period and participants. |
| Catch More Flies With Honey | Signature work. Uses the original immediate Receive Orders response and the original reward decision. | Batch can flag the exact pending native choice. Original controllers keep reward decisions. | Gated on the actual Order and owned answers. |
| Dress Them Down | Handler Plays and separate performance, Order and Discipline steps. | Batch can prepare the scoped Dogrunner grant. A source-based reply can link an existing eligible grant. | Gated on the current playbook, source and original owners. |
| Head to the Lab | Off-Duty signature form for the original eligible Scientist, period and participant. | Batch can flag the exact Off-Duty assignment. The Project and two participants’ work remain native. | Gated on the period, Project and participants. |
| Break Down | Signature work. Uses original Frantic scene, native roll and assigned consequences. | Batch can start the original Handler’s confirmed native account. The roll and later choices stay in native forms. | Gated on the original scene and assigned choices. |
| Rebel Sympathizers | Signature work. Uses witnessed dissent and a separately witnessed disclosure. | Batch can flag the exact pending observation or disclosure. Original Handler files it. | Gated on witnesses and original decision owner. |
| Conditioning Phrases | Signature work and Off-Duty or Punishment installation. Requires an installed phrase and actual speaker eligibility. | Batch can flag the actual native use. Original Order, child Play and target answers stay separate. | Gated on the installed phrase and actual actors. |
| Get Them Alone | Signature work. Requires the original private Handler–Girl scene. The Girl answers privately and the Handler owns the follow-up. | Batch can prepare the scoped private start. The Handler chooses the offered Order. | Gated on the actual two-person source and separate answers. |
| Intercept Them | Specialist form for original Tracker Implant and scene. | Reviewed initiative can open original specialist work. Source-based reply can link the exact earned grant. | Gated on original Tracker grant. |
| Play Voyeur to a Private Moment | Specialist form requires the original Tracker and the actual private moment. Notice is Handler-only. | Reviewed initiative or exact earned-grant link. The report never substitutes for the private moment. | Gated on original private Tracker source. |
| Warp the Quarantined Area | Specialist form for the original zone and validated cell. | Reviewed initiative or exact earned-grant link. The engine validates the original zone. | Gated on original quarantined zone. |
| Give Advice on How to Lead | Handler Plays. Requires the earned Successor acquisition and original scene. Later lessons and Stars use separate work. | Reviewed initiative or exact earned-grant link. | Gated on the original acquisition and scene. |
| Casualty Parts | Handler specialist form for actual eligible Casualty, body part and scene. | Reviewed native initiative opens the source-owned specialist form. | Gated on original native source. |

The printed private Plays for **Mistress, Dogrunner, Scientist, Frantic, Insurgent, Trainer, and Advocate** each remain gated on the original private source, participants, consent, and independent rules review. None is a direct model option or a standalone dispatch route. The seven passive or triggered playbook effects use their own condition consumers. Handler acquisitions, advancement and campaign settings stay in their own native workflows. A required Flirt, battle or other counter still uses the original typed grant and chooser.

The signed reviewed route starts the exact approved basic or batch Play, or links the exact authorized specialist grant. Review approval and a successful link leave native effects pending. The Activity can reopen that pending grant in the Handler desk. The same engine command key covers a retry of the originating draft, even when the signed transport supplies a new request key. Scoped manual starts also retain the selected Play and cannot switch effects on the same grant.

The standalone managed `SAY`/`WAIT` worker and the Director-reviewed Activity have separate authority. The reviewed route requires the original signed Handler principal. A facilitator review or a bot’s appointment alone cannot supply that principal. The standalone managed route has no general Play executor. Production recipient delivery, managed bot effect dispatch and real provider decisions have not been tested by this patch.

## Reproduce the offline checks

Use the locked Python environment and built offline Activity SDK. Run these commands from the repository root with synthetic fixtures.

```sh
export PYTHONPATH=src:harpy-activity-lab:tests:tests/rules
python -m pytest -q \
  tests/rules/test_director_handler_play_examples.py \
  tests/rules/test_handler_play_routes.py \
  tests/rules/test_p2_handler_archetype_missions.py \
  tests/rules/test_activity_handler_signatures.py \
  harpy-activity-lab/test_handler_scene_sources.py \
  harpy-activity-lab/test_handler_scene_choices.py::test_bound_handler_owns_scene_choices \
  harpy-activity-lab/test_ai_native_plays.py::test_handler_suggestion_exposes_the_actual_effect_without_applying_it \
  harpy-activity-lab/test_ai_native_plays.py::test_dress_suggestion_and_native_performances_stay_with_original_owners \
  harpy-activity-lab/test_ai_native_plays.py::test_successor_advice_form_needs_real_acquisition_and_owned_scene \
  tests/test_m5_activity_batch.py::test_reviewed_escalation_requires_shared_corroboration_and_files_once \
  tests/test_m5_activity_batch.py::test_reviewed_activity_trial_has_fresh_opt_in_and_owner_scoped_play
python -m pytest -q tests/test_director_handler_needs.py tests/test_director_model_adapters.py
HARPY_ACTIVITY_HANDLER_BROWSER=1 HARPY_ACTIVITY_TEST_CHROME=/usr/bin/chromium \
  python -m pytest -q harpy-activity-lab/test_activity_handler_launcher.py::test_browser_handler_controls_use_the_signed_installed_activity
```

The broader `verify-mission.cjs /usr/bin/chromium --handler-plays-check` stopped at the Pilot Profile roster assertion on both the source baseline and this patch, before reaching its Handler Play browser steps. The signed HTTP check exercises Handler Play preparation, the exact submitted effect, recipient filtering and repeat requests. The standalone Chromium check exercises signed installation, consent, withdrawal, Stop and private readback.
