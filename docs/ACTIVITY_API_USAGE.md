# Reviewed Activity API usage

Activity records provider usage without changing model selection, pricing,
cache policy or permissions.

## Reading the numbers

The existing authorized AI setup view shows the campaign's UTC-day attempts,
reported input and output, reads, writes by lifetime and reasoning. Each attempt
is counted once even when roles share a model. The per-model section covers
the current client since startup. Do not add those values to daily totals.

The shared transport exposes process-local totals and counts of observations
per field via `token_usage()`. The reviewed Activity host also writes one
content-free reservation in `ai_provider_attempts` in its existing private
usage database, atomically with the original daily cap. The row records the
configured model, invoking role, output contract class and final transport
status. It contains no prompt, message, response body, key or provider error.
No campaign save or rules migration is required. Existing counters survive
the additive schema change. Earlier attempts have no backfilled details.

A reservation is not proof of a send or a charge. An interrupted attempt
can remain reserved. Missing usage stays unknown, including after a timeout.
Failed and incomplete responses may still report usage. Cache reads and writes
are subsets of input. The two lifetime counts split writes. Reasoning is part
of output. No token count here establishes a visible post or an invoice.

For a private operator breakdown, query the host ledger read-only, binding
the campaign and UTC day locally. No new public endpoint exposes these rows.

```sql
SELECT role, model, task, status, COUNT(*) AS attempts,
       COUNT(input_tokens) AS reported, SUM(input_tokens) AS input,
       SUM(output_tokens) AS output, SUM(cached_tokens) AS reads,
       SUM(cache_write_tokens) AS writes, SUM(ttl_30m_tokens) AS writes_30m,
       SUM(ttl_12h_tokens) AS writes_12h, SUM(reasoning_tokens) AS reasoning
FROM ai_provider_attempts
WHERE campaign = ? AND day = ?
GROUP BY role, model, task, status
```

Sums cover reported values only. Use COUNT on a detail column to check its
coverage. Compare totals with provider reporting before estimating savings.
Project-limited clients outside the reviewed host have process counters only.
The separate beta owner exchange and legacy briefing transport are out of scope.
On BETA, an owner-enrolled ledger retains only its existing attempt counters.
It receives no new tables or token records. Managed Pilot authorization and
one-shot exchange rules remain mandatory even when only WAIT is available.

## What can skip a request

- An unmanaged Pilot whose sole legal choice is WAIT uses the existing validation and
  receipt path locally. Optional speech, actions and discretionary WAIT
  remain model choices.
- Concurrent connection checks for one campaign, model and output cap share
  the in-flight result, including later polling with each participating key.
  An explicit new check after completion still works. This coalescing is
  process-local.
- Automatic Bond proposals and replies hold an interrupted draft or explicit
  timeout on the same source and packet, even after the old 120-second delay.
  A later tick or restart cannot establish that it is safe to repeat a paid
  call. This can leave an unchanged request pending. Review the underlying
  work and use the existing withdrawal or revised proposal flow where available.
  No new retry override, decision, or automatic approval is introduced.
  Other unavailable results retain the previous backoff. Manual recommendations
  and changed evidence keep their existing authorization checks.

## Offline checks

Use the existing development environment with the repository CI import paths.
The focused cases in `tests/test_model_usage.py` and
`harpy-activity-lab/test_activity_ai_usage.py` use synthetic responses.
The existing multi-campaign tests exercise actual isolation and reservation
limits with an offline provider. Keep rehearsal and live configuration separate.
