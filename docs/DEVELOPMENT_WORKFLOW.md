> Owner clarification2026-11-14: final offline P1 regression includes both existing
> `test_session_mix_distinct_roster.py` and `test_session_mix_interference.py`.
> Their prior pause is lifted only for that run; hourly/new simulation automation,
> bot startup/deployment and model calls remain separately unauthorized.

# Current P2 preparation

The owner separately authorized synthetic P2 development before P1 human
acceptance. The approved Activity-first Director design is in
[AI_DIRECTOR_ARCHITECTURE.md](AI_DIRECTOR_ARCHITECTURE.md), with one next bounded
[observation work order](work_orders/P2_DIRECTOR_OBSERVATION.md). Earlier AI holds
below are historical for that authorized synthetic scope. Real transcript capture,
model calls, live mode and deployment remain separate. This design checkpoint
needs documentation/link/repository validation; it adds no runtime or migrations.
Keep the lean staffing, focused evidence and final-candidate gates below.

# Active P1 workflow — November8 owner update

Use `work_orders/P1_PLAYABLE_RELEASE.md` and `P1_CURRENT_QUEUE.md`. Close existing W0 integration first; then durable human-DM escalation and dependency-ready ordinary workflows for every Girl/Frame. AI follows accepted P1 under separate authorization; the original full-rule backlog remains. Bot OFF.

**Testing override:** defer most automated testing to the final P1 candidate. During implementation run only the bare minimum likely-flow smoke, or a narrowly necessary check after a concrete failure. Workers author meaningful normal-flow tests without running pytest; root consolidates the minimum checks after integration. Preserve existing tests, author meaningful new normal-flow cases without speculative expansion, and mark unrun cases honestly. Do not repeat old passes, per-tier matrices, broad compatibility sweeps or full runs at every checkpoint. At the final frozen P1 commit, run full regression/global static and applicable migration/privacy/restore checks; repeat only for relevant fixes or changes. Remote focused green does not replace final regression, independent review or human acceptance.

The lean ownership and integrity rules below still apply; earlier references to M3-end/per-checkpoint testing are historical where superseded by this update.

# Development workflow and M3 delivery path

Owner-approved usage policy, 2026-11-05. This is the current execution policy;
it supersedes older four-agent defaults and exhaustive per-change test plans.
The M3 scope, official rules authority and release gates remain unchanged.
The owner's November 5 workflow handoff reaffirms this policy; its `12a08c2`
reference is historical. Preserve newer commits, local work and completed handoffs.
Reconcile only relevant changes; do not restart a source audit or completed unit.

## Staffing and work limits

- Use at most two implementation sub-agents by default. Root owns shared routing,
  integration and the current integration deliverable.
- Give each agent one named workflow, explicit file ownership and a small API
  handoff. Do not duplicate source investigation or edit the same shared region.
- Use an extra agent only temporarily for clearly independent work with an
  expected saving in total effort. Four agents are no longer the standing setup.
- Finish, hand off or explicitly block an assignment before opening another.
  Agents stop after their deliverable rather than automatically expanding scope.

## Fixed deliverables

Before coding, record a short contract in the assignment or existing handoff:
normal player flow; actual sheet/world effects; files and dependencies; one
completion demonstration; explicit unsupported cases. Use existing reducers,
services and native Discord controls. Add infrastructure only when the named
workflow cannot work correctly without it.

Distinct printed result branches and their immediate consequences are normal
outcomes and must each have focused evidence. They are not optional edge cases.
Do not multiply those branches across speculative actor/lifecycle combinations.

Implement required normal outcomes and immediate consequences. Do not expand into
speculative role combinations, rare lifecycle intersections or general frameworks.
Record those gaps with their existing fail-closed boundary. Deferral does not make
a required M3 rule complete; required gaps stay in the milestone backlog.

## Current delivery order

The concise assignment/dependency/action/evidence view is
[M3_CURRENT_QUEUE.md](M3_CURRENT_QUEUE.md). Update it at useful handoffs rather
than copying historical checkpoint narratives into the active queue.

Owner efficiency update, 2026-11-07: finish or safely integrate active work before
shared infrastructure changes. Pilot only demonstrated repeated operations with
near-term consumers; keep unusual eligibility/effects/ownership/lifecycle explicit.
The current pilots cover acquisition/proof, matching Inbox entry shape and neutral
real scenario setup. They do not authorize an engine rewrite, generic DSL or broad
suite migration. Preserve schemas/events/idempotency and synthetic approval bounds;
run focused affected old/new flows and relevant permission/privacy/stale/rollback/
retry checks. Do not claim faster tests without measuring a comparable workload.

After these pilots, resume the next dependency-ready whole gameplay workflow.
Required unfinished core rules still block M3 completion. Ancillary, AI/M4,
deployment and publication remain outside this path; the bot stays off.

## Verification budget

- Reuse existing tests. Run a small focused selection for the changed workflow's
  expected behaviors and base functionality. Avoid exhaustive actor/tier matrices.
- Retain narrowly relevant checks where changed code risks saved-state loss,
  duplicate rolls/charges, privacy disclosure or bypassed player consent.
- At a coherent handoff, run formatting/lint over **all changed Python files**,
  including every shared interface and test file, plus applicable source type
  checks. Feature-only static scopes are insufficient. Fix reported defects;
  reuse passing evidence until a relevant change or concern invalidates it.
- Do not delete or weaken existing tests to obtain a passing result. New expected
  gameplay outcomes still need meaningful verification, not mirrored assertions.
- Reserve the full existing regression and global static/migration/privacy checks
  for the final M3 review candidate. Run earlier migration or privacy checks only
  when the current change actually affects those boundaries. Further broad runs
  need a relevant failure, change or unresolved integration concern.
- A focused pass is scoped evidence, not full regression or independent approval.
  Human play-testing remains separate; unusual combinations carry less assurance.

## Continuous integration

For merges to `main`, verify the exact integration tree against the current main
base. Record the base SHA, candidate SHA, affected behavior and dependent
engine/Activity workflows. Changes to the candidate or its base invalidate any
previous claim of verification for that pair. Evidence can be reused for an
unchanged source tree and scope when the exact differences and separately
verified additions are recorded. Never assume a previous green check applies
to a different tree.

`tools/ci_change_scope.py` is the standing changed-area map. It maps feature
writers and shared boundaries to explicit engine, standalone Activity,
Activity integration and browser checks. A changed test can add coverage, but
test-file names alone do not decide which dependent behavior to run. A
runtime deletion or rename uses the old path as well as any new path. Ordinary
Markdown-only changes may skip gameplay with a recorded reason. Unmapped
runtime changes, missing or ambiguous diffs, and changes to broad authority,
rules, persistence or test infrastructure select full verification. The
legacy `.github/ci-tests.txt` list is not the merge gate.

PR runs verify the merge tree for the requested head against a freshly fetched
target. A stale or unavailable PR base triggers full diagnostics and cannot satisfy the
merge gate. Refresh the PR and its checks before approval.
A main push compares the event's pre-push SHA with the actual pushed SHA.
A non-main push tests its exact head against fetched main, but cannot substitute
for the PR merge tree. A PR and a branch push are independent runs. Keep the
existing `offline-foundation` and `offline-activity` check names. Completion
requires every selected suite. An unexpected skipped required job is a failure.

For local candidate reproduction and scope evidence:

```bash
base=$(git rev-parse origin/main)
head=$(git rev-parse HEAD)
uv run --no-sync python tools/ci_change_scope.py --base "$base" --head "$head"
uv run --no-sync python tools/ci_change_scope.py --run static
```

Read `var/ci-scope.txt` and run the selected `--run engine`, `--run activity`,
`--run integration` and `--run browser` lanes with the same checkout and
fixture environment defined in CI. CI uploads the plan, JUnit results and browser check outcomes.
Record skipped or incomplete coverage explicitly, including an unfinished
lane or a real-service operation not validated by synthetic tests. Do not
re-run old main simply to repeat existing evidence.

Manual `workflow_dispatch` with `full_suite=true` still selects an independent
full candidate run, regardless of changes. Preserve global static checks,
repository and rules contracts, runtime provenance and offline fixtures. A
merge-gate result is not release eligibility. The separate updater's hosted
full-release evidence, confirmed-empty installation window and verified backup
requirements remain in place, as do independent/player review responsibilities.
No branch protection settings or deployment authority are changed here.

## Context and reporting

Keep one compact handoff per assignment: changed files/API, completed behavior,
exact validation result, remaining gaps and next action. Store private details
under ignored `var/`; public summaries contain sanitized facts only. Read the
handoff and changed code when resuming rather than repeating whole-book or whole-
repository audits. Reread source only for a new rule or genuine ambiguity.

Consolidate public acceptance/ruling updates at completed workflow boundaries.
Preserve historical test evidence without copying it into every status report.
Tie evidence to its exact commit or an ignored reproducible source snapshot with
changed-file hashes. Never attach an older full-suite result to newer edits.

Use this compact status when reporting a handoff:

```text
Checkpoint: <commit or reproducible source snapshot>
Completed: <named workflow and supported boundary>
Validation: <exact command, result, focused/full scope>
Active: <assignment and owner>
Blocked or unsupported: <specific dependency or remaining behavior>
Next: <one concrete action>
```

Use brief milestone/blocker updates and avoid repeated polling or large outputs;
continue necessary user-facing progress communication during longer work.

Track finished named workflows, active work and remaining systems. Do not convert
test counts, registry counts or unequal units into percentages or credit promises.
