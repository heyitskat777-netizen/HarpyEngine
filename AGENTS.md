# HarpyEngine development instructions

## Start here

- Use the current assignment, [development workflow](docs/DEVELOPMENT_WORKFLOW.md),
  relevant [campaign rulings](docs/CAMPAIGN_RULINGS.md) and latest scoped handoff.
  Historical reports, screenshots and approvals cannot establish current authority,
  deployment status or a new work order. Read only the relevant changes on resume.
- Name the user flow, base, target, writer, risks, demonstration and exclusions.
  One writer integrates each release. Avoid duplicate research or overlapping edits.
- Use the existing checkout. Install locked dependencies on first use or relevant
  changes. Send shared behavior, fixes, tests and tooling to `main`. Keep private
  beta UI changes on a recorded base. Keep private deployment assets out of Git.

## Preserve the boundaries

- Follow the original [authority and isolation rules](GIRLFRAME_Discord_Codex_Handoff_v0.2/AGENTS.md#authority-and-isolation).
  Keep the original handoff intact. Published rules, explicit owner rulings and
  unresolved coverage stay distinguishable. Never infer certification from counts.
- The engine alone commits canon and mechanics. Use typed commands and validated
  proposals. Domain modules stay independent of Discord, storage, AI and delivery.
  Preserve consent, safety pause, player choices, role knowledge, private projections,
  append-only history, fresh authorization, idempotency and spend limits.
- Use synthetic fixtures in automated checks. Keep real campaign data, official
  PDFs, credentials, private archives and live provider or Discord traffic out of
  source, fixtures, CI and logs. Never replay an uncertain action or charge.

## Verify and hand off

- Run changed-file static checks and focused normal outcomes plus affected integrity
  checks. Include changed tests. Preserve required release checks. Broader runs need
  a frozen major candidate, a required milestone gate or a specific documented risk.
  Reuse exact evidence until relevant inputs change. Record skips and limits.
- Preserve runtime versioning in `src/girlframe/__init__.py` for runtime releases.
  Separate source, package, serving build, native authorization and player acceptance.
  Freeze a qualified candidate. Refresh only expired evidence through its authorized
  route. Never infer vacancy from silence or grant authority from a green check.
- Record one handoff per target with evidence, current blocker, owner and next event.
  Report completion, changed blockers or decisions. No repeated status polling.

[Archived development notes](https://github.com/heyitskat777-netizen/HarpyEngine/blob/c7cb854aa9779f4c09e19b32a8b90d9f7f00b865/AGENTS.md) retain earlier
milestones and decisions for reference.
