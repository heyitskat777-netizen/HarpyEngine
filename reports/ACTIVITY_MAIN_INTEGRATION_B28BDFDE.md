# Discord Activity main integration candidate

The intake comparison is base `d396039957a65c3f40486ad571b44ac84f00c0c0`
and pinned source `b28bdfde8be4f5db5e81b797327f02d36da9700e`.
Both refs were fetched and matched the requested pins. The base was the direct
ancestor of all 27 source commits, so they were retained in order without
cherry-pick changes. The source delta is 88 files. There were no newer commits
on the fetched source ref at intake.

## Source commit accounting

Each commit is listed once under its primary review area. The combined intake
commit also affects status, requisitions, Core registration, and UI badges.

| Primary area | Source commits retained |
| --- | --- |
| Facilitator and Handler-reviewed AI Pilot dossiers | `5c46094` facilitator review and `27d2434` reviewed AI Pilot portrayal |
| Intake, Session Zero, Status, Requisitions and Core registration | `cdc1181` late enrollment and Status, `8961572` Session Zero input and filing, `07e6b63` intake completion and badges |
| Bonds, Mentor and Pair ownership | `41e22c4` recognize existing Mentor Bonds, `6bd1a19` live Bonds, `6488110` roster and optional second starting Bond, `bd5d9cf` Mentor filing and badges |
| Specialist Plays and recovery | `353880a` specialist assignments in the Activity, `326f46c` eligible-scene binding for standalone Harpy Defeat |
| Private Inbox, Comms and reminder lifecycle | `d4e31fa` reminder cleanup, `4bcd9e6` delivery receipts, `119a8dd` pre-first-sign-in reminder checks, `f498dc7` dispatch folders, `08542c4` private Comms alerts |
| Shell, accessibility and personnel presentation | `cff0729` training visibility, `8f3b4ba` Girl Assets, `4699e45` mobile Campaign Setup, `8bdb94d` asset stamps, `505f035` folder scrolling, `4583e8b` toolbar and records, `74a8b69` profile controls, `fe1f95e` dossiers and Comms layout, `ca5fe0e` contact rows, `dd5dd48` HUD and decision presentation, `b28bdfd` badge standardization |

## Authority and scope

Activity forms submit ownership-checked actions to HarpyEngine rather than
committing scene mechanics themselves. Session Zero, intake Status and
requisitions retain their campaign policy and recorded authority. The native
rule and approval gates, participant consent and private delivery scopes
remain active. Reviewed AI Pilot portrayal stays a draft until the authorized
approval flow files it. Tests include original-owner denials, retry and
process recovery, private projection and reminder cleanup. No provider or
live Discord credentials are needed for these synthetic checks.

The pinned JANUS flow uses the existing `JanusService` for pilot request,
original controller facts and assigned Foundation review in Activity
`core-setup`. This overlaps the earlier separate local JANUS work at
`0c044a0` at the workflow level. The earlier handoff described an admitted
Core sheet, Tag treatment and Muzzled checks on the reviewed dialogue path.
Those extensions are not assumed to be present here. The earlier local Git
object was not available in this workspace, so this is a behavior/route
comparison, not a byte-for-byte diff. No unpublished JANUS commit was imported.

Leave the updater, desktop launcher changes, and unrelated narrative
experiments out of this integration. Keep the documented unsupported
rules, including independent NPC Flirt, the missing source-dependent Harpy
and specialist continuations, and independent-review subsets, gated as
described in [the Play and specialist report](M5_ALTERNATE_ACTOR_PLAYS.md).
This is not player acceptance, release authorization or an invitation to
restart the Activity.

## Verification and approval

CI policy is a separate commit. The base-to-candidate map selects broad
verification here because activation uses a shared game service and the
Activity changes affect its common request, permissions and persistence
paths. See the [standing merge workflow](../docs/DEVELOPMENT_WORKFLOW.md).
Consult the PR checks and their scope/JUnit artifacts for the exact tested
tree and results. Review any local focused evidence separately from a full
hosted result. If the base or candidate changes, re-evaluate the affected
selection before approval. Do not merge without approval of the exact
tested revision.
