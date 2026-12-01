# AI setup for multiple Discord campaigns

One installed Activity, one Discord application, and one `OPENAI_API_KEY` on the
host can serve separate campaigns. Use the UUID shown in Campaign Setup for an
existing campaign. Eligibility does not grant any Discord role, name a Facilitator,
enable observation, or authorize model calls.

## Make a second campaign eligible

1. Keep the existing TLW environment, including `GIRLFRAME_ACTIVITY_AI_CAMPAIGN`,
   the optional legacy Facilitator ID, and the legacy model/limit defaults.
   Add the second UUID to the comma-separated `GIRLFRAME_ACTIVITY_AI_CAMPAIGNS`
   list alongside any already listed UUIDs. The old single UUID and the new list
   are combined and deduplicated. Example with placeholders:

   ```text
   GIRLFRAME_ACTIVITY_AI_CAMPAIGNS=<existing-eligible-uuid>,<second-campaign-uuid>
   GIRLFRAME_ACTIVITY_AI_HOST_ATTEMPTS=60
   ```

   Do not put the key in Discord or the Activity. Leave it in the installed host's
   secrets. Changes to the host allowlist or cap take effect on the next
   separately authorized Activity restart.
2. The campaign's approved Facilitator opens **Campaign Setup → AI setup** in that
   campaign, sets its Handler, Pilot and Director models and campaign limits,
   then saves. Leaving Pilot or Director blank disables that role's model.
   A new campaign defaults to AI off, a Handler default of `gpt-6.1-sol`, no
   Pilot/Director model, 30 campaign attempts per day, and 700 output tokens per
   call. It does not inherit TLW's provider models, Facilitator or saved policy.
3. The Facilitator explicitly enables AI there when ready, then checks each
   configured role. A check is a real, synthetic provider request on an enabled
   live configuration and uses one attempt. Normal scene notices and consent
   are still required. Existing manual play, approvals, review and engine-owned
   outcomes are unchanged.

The legacy settings and enabled state are read from the original campaign's
existing records. Merely adding a campaign does not write a settings or policy
event. Keep the legacy variables while TLW relies on environment-only defaults.
You can drop the legacy nomination after adding TLW to the new list and saving
its intended models and limits in the Activity, provided the campaign has an
approved Facilitator without the legacy fallback.

## Limits, queues, and restart

- The Activity atomically reserves an attempt against both the selected
  campaign's limit and the host cap before sending a request. All configured
  models and connection checks count. Failed or timed-out sends count, as
  they may have reached the provider. Rejection before dispatch is not charged.
  The host cap is 1–1,000 attempts per UTC day and defaults to the greater of
  30 and the legacy `GIRLFRAME_ACTIVITY_AI_ATTEMPTS`. A campaign can set 1–1,000
  daily attempts and 128–8,000 output tokens per call. Attempts and output limits
  bound usage, not a dollar budget. The UI shows only that campaign's count and
  whether the host refused a request because it was capped.
- Keep `activity-ai-usage.sqlite3` in the installed Activity runtime directory
  (`HARPY_ACTIVITY_RUNTIME_ROOT` when set). Do not replace it when installing
  source or rolling back. It stores only UUIDs and count totals per day, not
  credentials, transcripts, tokens, or player IDs. Attempts survive restart and
  reset at UTC midnight. An unreadable ledger stops requests. Per-model token
  statistics and connection-check replay responses are process-local.
- Turning off AI affects only the selected campaign. New dispatch checks current
  opt-in again, including delayed review and Session Zero drafting. An HTTP
  request already sent cannot be undone. Existing engine consent epochs prevent
  old scene observations from resuming just because the switch goes back on.
  Refresh the scene notice and get current consent. Review records and receipts
  stay in their original campaign and still require its authorization.
- Restart does not submit connection checks automatically. Use a new deliberate
  check only if needed. Existing review claims follow the engine's lease and
  freshness rules on reopen. An interrupted attempt remains spent, and a
  subsequent eligible attempt is charged independently.

## Roll back

To remove eligibility for one campaign, turn it off in its AI setup first,
remove its UUID from the applicable host list, and restart in a separate
maintenance window. This preserves its settings, receipts and campaign history.
Removing eligibility alone suspends AI for that install without rewriting the
saved switch. If the UUID is later restored, any previously saved on/off state
returns. To roll back to code that only supports the single-campaign setting,
remove provider access from that process until the operator explicitly reviews
what AI may resume. That code does not honor the shared daily ledger. Keep the
new ledger and campaign stores intact. No campaign export, database downgrade,
or deletion is required.
