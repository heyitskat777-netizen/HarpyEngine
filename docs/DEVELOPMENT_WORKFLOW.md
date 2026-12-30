# Development and release workflow

[Active instructions](../AGENTS.md) govern routine development. The
[previous workflow](https://github.com/heyitskat777-netizen/HarpyEngine/blob/c7cb854aa9779f4c09e19b32a8b90d9f7f00b865/docs/DEVELOPMENT_WORKFLOW.md) and
[earlier instructions](https://github.com/heyitskat777-netizen/HarpyEngine/blob/c7cb854aa9779f4c09e19b32a8b90d9f7f00b865/AGENTS.md) preserve
historical scope and decisions. Check current authorization for operational work.

## One assignment and one release writer

Start from a named flow, user-visible result, base revision, affected files, risks,
one demonstration and explicit gaps. Use the existing owner-private handoff for
operations. Only the writer for that target updates the release record. Other
contributors return a diff or evidence against a named revision. Reconcile a
moved base or stale handoff before integrating. Never discard concurrent work.

Shared engine, AI, update, packaging, test and tooling changes target `main`.
Review beta differences against an exact main base. Extract shared behavior with
its tests for main review. Keep intentional private UI overrides separate.
Do not merge a stale beta wholesale or commit private wiring.

## Choose the evidence that answers the decision

| Question | Focused evidence |
| --- | --- |
| Does the rule work? | Distinct normal branches and immediate consequences with deterministic synthetic inputs. |
| Does the workflow persist correctly? | One native service or loopback flow, with readback after restart where relevant. Cover affected permission, privacy, stale state, duplicate, loss, charge or rollback risks. |
| Will the package start? | Verify the exact artifact and manifest in the affected environment. Check launcher, Windows paths, backup or rollback when touched. |
| Does it play well? | Separately authorized signed Discord and live model play with human review. For arc acceptance, observe linked missions, Off Duty and downtime, role boundaries, initiative and continuity. |

Use a single synthetic reproduction to diagnose a failure. Compare against the
base when attribution is unclear. Fix the contract or fixture and rerun the affected
flow. Preserve failed evidence. Do not weaken assertions, multiply role matrices,
repeat unrelated passes or substitute a scripted response for real acceptance.

## CI contract

- Foundation compares the checked tree to the PR base or push predecessor. A new
  branch uses the merge base with main. It records both revisions and scope.
  Changed Python files get lint and format checks, and changed engine source gets
  applicable types. Ordinary Markdown documentation skips gameplay on ordinary
  runs. Registry, original planning and publishable-file checks remain.
- [Foundation selection](../tools/focused_foundation.py) keeps isolation, duplicate
  restart, rollback and safety checks. Add changed engine test files, including new
  files, and mapped workflows. Add an explicit mapping for a newly affected flow
  without direct test changes. Unmapped engine inputs, rules, migrations, shared
  test support, deleted tests and dependency changes retain the
  [standing packet](../.github/ci-tests.txt). Review the printed targets and reasons
  in `offline-test-results`. If a changed risk is missing, supply its exact check
  before merging. A missing selected file or empty required packet is an error.
- [Activity PR checks](../.github/workflows/activity-pr.yml) request the
  [focused Activity selector](../tools/focused_activity_release.py) with the signed
  synthetic introduction. Inspect its separate selection and applicable Windows
  results. For uncovered Activity behavior, extend the selection or attach the
  exact focused evidence. A CI merge tree can differ from a Windows PR head.
- A main push runs [Verified Activity release](../.github/workflows/activity-release.yml).
  Keep its full standing Foundation packet, affected checks, exact job and step
  names, and SHA-bound artifact verification. Do not substitute branch checks for
  release qualification. An explicit major dispatch on main uses `major_release=true`.
  For a required full verification without packaging use `full_suite=true` on the
  offline workflow. Preserve global lint, format, types, engine and both Activity
  suites, plus required migration, restore, privacy and independent review gates.
  Never fall back to a minor run after a failed major verification.

## Release record and stop conditions

Keep one revisioned record per target in the existing private location. Publish
only sanitized evidence. Mark unknown fields unknown.

```text
Target / writer / record revision / phase
Base / PR head / tested tree / packaged SHA / installed SHA / serving SHA / rollback
Run and attempt / artifact ID and digest / manifest digest / environment
Completed flow / exact checks and scope / failures, skips and remaining risk
Authorization issuer, scope and expiry / applicable vacancy source and freshness
Blocker / accountable owner / next state change or required decision
```

Freeze qualified bytes. A stale grant or expired vacancy proof requires current
native evidence. Rebuild only if relevant inputs change or integrity is in doubt.
Check existing grant scope before requesting another decision. A changed target,
expired authority or uncertain outcome must be reconciled through the approved
route. Keep approval, signed owner action, consent and budget distinct.

Before a cutover, follow the [guarded update procedure](ACTIVITY_GUARDED_UPDATE.md)
for the installed controller. Revalidate exact identities, applicable fresh quiet
and occupancy evidence, drained writers, authorization and a verified restore
before stopping. Unknown presence or an uncertain stop stays blocked. Preserve
attempts, charges and receipts. Reconcile first. Only a genuinely new authorized
event may advance an interrupted rehearsal.

Wake on completion, changed blocker, an actionable expiry or a decision. Keep
required native monitoring running. Measure time to useful failure, CI critical
path and runner time separately from issuer, vacancy and recovery waits. Count
escaped defects and completed playable phases with reviewer verdicts.
