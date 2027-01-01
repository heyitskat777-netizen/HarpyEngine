# Private rehearsal · BETA

Use the runner packaged with the current beta/releases source or the verified public BETA archive. Python 3.12 with the project dependencies and Git with access to this repository are required. BETA runs independently of installed Discord and never uses its project, permissions, live saves or DM channels.

## Watching a run

Launch **Watch-Rehearsals.cmd** from the BETA Windows folder, or run `python harpy-activity-lab/rehearse.py --watch`. The read-only viewer opens the local history. Choose a run and a seat. The active seat is marked before its input or generation. The selected seat stays selected as the timeline updates. Model deliberations, draft plans and hidden notes stay outside this feed. The viewer does not impersonate a player.

The source of truth for public history is a dedicated SQLite file under the operator's Harpy Rehearsals folder. A standalone HTML view refreshes from that folder. Use the same explicit `--history` path for writer and viewer to select a different private folder. Concurrent runs have separate identities. Never use the campaign data directory. Do not combine histories across owners. An interrupted run can show a stale signal. Verify usage before retrying.

## Starting a run

- No flags performs an offline preflight with zero calls.
- `--simulate` uses the fixed Rime House comparison, including fixture answers for both models. It runs real scheduling, receipt checks, model adapters and source validation. Both run modes check the current remote beta/releases SHA before entering the scenario. A network error or stale version stops before a paid call.
- `--live` uses the fixed table with real Director and Handler calls. The dedicated project operator supplies HARPY_REHEARSAL_API_KEY and HARPY_REHEARSAL_PROJECT separately. There is no fallback to Activity or generic credentials. No automatic retries. Capture stdout privately for model decisions and metering. Supply both --handler-rates and --director-rates in the order ordinary input, cached input, output, 30-minute writes, 12-hour writes in USD per million. Unknown costs are left blank.
- `--live --interactive` uses the same synthetic cast. The operator supplies public pilot lines, Handler-reviewed briefs, closeouts and current Front facts. Only type fictional material. Leave the brief blank to decline. The Director receives the supplied closeout instead of a prewritten next crisis. Review the proposal before proceeding. This is a facilitated rehearsal. Combat, approvals, time and the cast are simulated. The passive viewer can never send a line.
- The separate Windows private publisher must integrate the signed spectator overlay before Discord can read a selected rehearsal folder. No update to a running service, signed grant, purchase authorization or existing ledger follows from this release. A remote host such as MOTHDEN has a separate history unless the qualified host supplies the same owner-scoped projection.

The rehearsal uses the BETA introduction, Bible, Front validation, Handler dialogue and promise services. Fixture pilot lines are identified explicitly. A dedicated in-memory ledger isolates dialogue. The shared history contains public actions and cost totals only. No draft escalates itself into a real mission, dispatch or penalty.

To add the supplied earlier synthetic reports once, use `python harpy-activity-lab/rehearse.py --import-archive earlier-rehearsals.json`. Reimporting identical records is safe. A conflicting run ID stops the transaction. Archived excerpts carry no fabricated timestamps or live state.
