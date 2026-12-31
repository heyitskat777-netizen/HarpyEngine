# Milestone evidence · 30 December 2026

[Return to product roadmap](../PROJECT_ROADMAP.md) · [Pinned source](https://github.com/heyitskat777-netizen/HarpyEngine/tree/c7cb854aa9779f4c09e19b32a8b90d9f7f00b865)
This index records source and the limits of prior evidence. Keep current operational state private.

## Foundation and rules

- [Original contracts](../../GIRLFRAME_Discord_Codex_Handoff_v0.2/docs/MILESTONE_MASTER_PLAN.md) and [M0 report](../../reports/M0_ACCEPTANCE.md).
  Later [owner status](https://github.com/heyitskat777-netizen/HarpyEngine/blob/c7cb854aa9779f4c09e19b32a8b90d9f7f00b865/AGENTS.md#L189-L204) records M0 acceptance.
  [M1 evidence](../../reports/M1_ACCEPTANCE.md) bounds the dice, ledger and safety smoke.
- [M2 review](../M2_REVIEW_HANDOFF.md), [P1 automated candidate](../../reports/P1_FINAL_CANDIDATE_20261114.md)
  and [scoped follow-up](../P1_CURRENT_QUEUE.md) supersede early scheduling flags.
  The old W0 list is insufficient to reopen a defect. Retain [human gates](../P1_PLAYER_TEST_PLAN.md).
- Use the [r285 type map](../R285_TYPE_COVERAGE.csv) for 10 Girls and 10 Frame labels
  (JANUS-B shares JANUS). Reconcile the specific [ruling](../CAMPAIGN_RULINGS.md) and
  [registry entry](../../rules/registry.json) against current code. [M3 remaining work](../M3_REMAINING_WORK.md)
  and the [P1–P3 plan](../R285_MILESTONE_PLAN.md) preserve obligations, including unresolved cases.

## Campaigns

- [M4 canon](../../integrations/activity/M4_CANON_HANDOFF.md), [Director](../AI_DIRECTOR_ARCHITECTURE.md)
  and [Handler](../../reports/ACTIVITY_HANDLER_INTEGRATION_REVIEW.md) document boundaries.
  [Pilot routing](../../harpy-activity-lab/PILOT-PLAY-ROUTING.md) separates human controls,
  reviewed proposals and background work. [Parity limits](../../harpy-activity-lab/AI-PLAY-PARITY.md#source-and-engine-limitations)
  are leads to verify on the requested actor and source.
- [#56](https://github.com/heyitskat777-netizen/HarpyEngine/pull/56) shared replies → [#57](https://github.com/heyitskat777-netizen/HarpyEngine/pull/57) new opening, private bible and offer →
  [#58](https://github.com/heyitskat777-netizen/HarpyEngine/pull/58) read position, addressed questions and blockers →
  [#59](https://github.com/heyitskat777-netizen/HarpyEngine/pull/59) signed approval and legacy coverage → [#60](https://github.com/heyitskat777-netizen/HarpyEngine/pull/60) cue binding and WAIT.
  [Saved opening](../../src/girlframe/services/campaign_difficulty.py#L250-L268) determines the route.
  [Activity notices](../../harpy-activity-lab/README.md#L195-L233) separate transport from reading.
- [#61](https://github.com/heyitskat777-netizen/HarpyEngine/pull/61) and [#63](https://github.com/heyitskat777-netizen/HarpyEngine/pull/63/files) have different targets.
  [MAIN vs beta](https://github.com/heyitskat777-netizen/HarpyEngine/compare/c7cb854aa9779f4c09e19b32a8b90d9f7f00b865...0983bf2d9410950c6ff4acb539da6c88a78a996a)
  starts at [`e9537d1`](https://github.com/heyitskat777-netizen/HarpyEngine/commit/e9537d1826a6fa73bba8f981558500b1b361b5fa).
  Review `m3_missions.py`, `m3_handler_plays.py`, `m3_dogrunner_dress.py` under
  `src/girlframe/services/` and changed tests separately from the UI.

## Release

- [#62 package run](https://github.com/heyitskat777-netizen/HarpyEngine/actions/runs/52482911952) used the [release workflow](../../.github/workflows/activity-release.yml).
  [Player post policy](../ACTIVITY_PLAYER_POST_POLICY.md) describes intent.
  [Guarded update](../ACTIVITY_GUARDED_UPDATE.md) is a prior candidate.
  [#64](https://github.com/heyitskat777-netizen/HarpyEngine/pull/64) distinguishes the journal from vacancy and lacks configured production authorization.
  [#37](https://github.com/heyitskat777-netizen/HarpyEngine/pull/37) is compatibility evidence only.
- [#4](https://github.com/heyitskat777-netizen/HarpyEngine/pull/4) describes overlap with [#3](https://github.com/heyitskat777-netizen/HarpyEngine/pull/3). Retain both drafts.
  Before assigning work, check only a named residual behavior on current MAIN.
