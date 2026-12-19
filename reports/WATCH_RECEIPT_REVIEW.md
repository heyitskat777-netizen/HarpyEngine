# Ordinary Flirt follow-through readback

Base `f6e2334b4ce6d335fcfd7946b2db0df439cffe2f` includes Foundation Daily.
Receipt fix and signed-in regression are in `1a8244115a9dcc2ddee43f74f57f0ddfcafc61dc`.
The [watch rehearsal](../docs/WATCH_REHEARSAL.md) includes the reproduction.

## Contract and failure

[Activity coverage](../harpy-activity-lab/ACTIVITY-COVERAGE.md) assigns the
follow-through decision to the other Pilot. The [Activity guide](../harpy-activity-lab/README.md)
keeps decisions and receipts with their scene. [Background Pilots](../integrations/activity/BACKGROUND_PILOTS.md)
requires a current obligation tied to the speaker. None specifies a second
notification or requires a public post. This change restores the respondent's
own readback in existing recipient-scoped views. It creates no additional mail,
public alert, delivery permission, roll or Bond operation.

1. `GameService.fulfill` binds an obligation ID on a diceless action. There is
   no `prepared.target`. The worker requests `followthrough_confirm` from the
   obligation's target. `GameService.respond` records the exact answering actor
   under `choices`. The choice engine commits `confirmed` and `response`.
2. `GameService.inspect` previously identified only the initiator and the
   absent prepared target. The respondent received the generic total and tier
   projection. Neither exists on this diceless action.
3. `ScenePlays.receipts` omits rows with no roll, visible result or pending
   choice. After the choice closed, the action still appeared complete in
   the popup, but both `scene_mail` and the transcript lost the receipt.
4. The fix checks the original respondent's exact saved choice key on this
   Play after the existing campaign, membership, participant and completion
   checks. Only the confirmation and response are returned to that respondent.
   Existing archived snapshots are unchanged. No access is derived from a
   current roster name, current Bond, Handler status or an outstanding task.

## Local evidence

Before the fix the synthetic target recovered **0 of 2** rows in each view
after restarting the server. The initiator recovered both. After the fix both
Pilots recovered **2 of 2** in each view. Replaying each choice returned its
original result. The Handler received HTTP 403 for the Pilot transcript and
neither answer appeared in Handler setup. This is an offline sign-in fixture.

The focused Flirt and follow-through selection passed 9 tests with 68 deselected.
The final signed-in test also passed with the exact respondent fields asserted.
Ruff checks passed for the changed files and strict mypy passed on the service.
Both scripted bell conditions produced the same five entries and fourth pass.
Piped manual inputs exercised name masking, a different pass and the local
stop command. No independent readers or models were evaluated.

A disposable integration tree `8f12c6f8451c059c94adab4736b3e3d5c774028f`
combined the receipt fix with PR #42 at `1be9f63da291e3726967a525e501b8e2b84936b1`
and PR #44 at `4c8620c3448fa6ff239a4facda45e42f0b411216`. Eight focused
tests passed in 43.57 seconds, including the new readback, the five #42 cases,
the #44 AI-owned follow-through and the existing scene popup test. The patch
touches no Pilot or Handler adapter. No protected branch was updated.
