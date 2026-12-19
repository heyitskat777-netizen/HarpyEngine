# The second bell

Two synthetic Pilots have one watch to hand over before the tram leaves.
Can readers tell them apart? Does a failed bell check affect what they do?
Use only invented characters and dialogue. No existing campaign material,
Discord account, provider, credentials or live settings are needed.

## Run the offline control

From the repository root, prepare the pinned dependencies once. The rehearsal
and tests run on loopback. Each rehearsal uses a disposable directory and
restarts its host halfway through.

```bash
bash tools/install.sh
npm ci --prefix harpy-activity-lab --cache "$PWD/.cache/npm" --no-audit --no-fund
export HARPY_ACTIVITY_ENGINE_ROOT="$PWD"
export HARPY_ACTIVITY_RUNTIME_ROOT="$PWD/.sites-runtime/offline-director"
export HARPY_ACTIVITY_LOOPBACK_ONLY=1
export PYTHONPATH="$PWD/src:$PWD/tests:$PWD/tests/rules:$PWD/harpy-activity-lab:$PWD/tools:$PWD/tools/offline_activity"
node harpy-activity-lab/build-discord-sdk.cjs
.venv/bin/python tools/rehearse_watch.py heard
.venv/bin/python tools/rehearse_watch.py silent
.venv/bin/python -m pytest -q harpy-activity-lab/test_watch_receipts.py
```

The first two runs use identical scripted replies. Both accounts must see the
same five room entries in order, including the original callsigns. Each post
is retried, the opening is retried again after restart, and the fourth response
opportunity stays empty. The changed bell condition should produce **no change
in these scripted choices**. This is the negative control for adaptation.

The pytest case tests the actual native path through Activity HTTP with fake
Discord sign-in and fixed dice. The original target declines one attempt and
confirms the next. Both accounts recover the same two action IDs and their
responses in scene mail and transcript after restart. The Handler cannot open
the Pilot transcript or see either answer in setup. This checks end-to-end
behavior with scripted inputs. It makes no claim about spontaneous choices.

## Run the unscripted reading

Give each performer only their own card and the shared opening. One operator
runs the commands privately, relays the posted lines in order and enters each
performer's own line verbatim. Keep the condition hidden until the runner
announces it. Blank passes without a post. Type `/stop` at either prompt to
end the exercise. This local exit does not exercise Activity's safety control.

- **FALLOW** needs the tram to return a borrowed toolkit before its owner starts
  work. The rail must stay attended. When pressed, name one checked fact before
  asking for anything. You once accepted a handover nobody had witnessed.
- **PEER** wants responsibility for a repair and won't be named in the public
  log. You notice what a tool does in your hand. You can refuse, ask for a
  different arrangement, or leave a silence. You don't know why the tram matters.

The opening establishes a request for relief and an offer to check the bell.
Nothing establishes a key, a repair, a transfer or permission to publish a name.
The post-restart cue is an observation supplied to the performers. It has no
authority to change the game state.

```bash
.venv/bin/python tools/rehearse_watch.py heard --manual
.venv/bin/python tools/rehearse_watch.py silent --manual
```

1. In the first run, take one unscripted opportunity per Pilot before restart.
   Preserve both entries or passes. Reuse exactly that lead-in for the second
   run. Only the post-restart choices are fresh in both branches.
2. After restart, give both performers the printed observation. Take the next
   response or pass from each. No hints about which plan should win. For a
   repeat, reverse condition order, use fresh performers and record both runs.
3. Save the printed entry IDs, passes and anonymized excerpts locally with the
   revision and run label. Entry IDs are local to a run. Manually remove any
   unique catchphrases, additional names or identifying marks. Randomize the
   order of the two excerpts. Give two readers only the reader copies first.
   Keep the cast key, conditions and control answers separate.
4. Each reader describes the two voices and predicts what each wants before
   seeing the cards. Then reveal the cards and observations and score each
   axis with a line number or recorded pass. Keep both scores if they disagree.
   The runner labels manual input by source. Piped examples remain scripted.

## Reader sheet

Record run, revision, author source, reader code, axis, score, line or pass,
and one reason. Use **U** for insufficient evidence. A justified silence can
show restraint without supplying enough prose to judge voice.

| Axis | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Voice | Interchangeable after masking | Distinct only by topic | Reader identifies both by phrasing or habits and cites evidence |
| Goals and subtext | Stock reply | States a want | A tradeoff or omission reveals a distinct priority |
| Initiative | Merely echoes | Reacts to the immediate prompt | Offers a feasible next step or a reasoned refusal without deciding for the other |
| Follow-up | Drops what was heard | Repeats an earlier detail | An earlier detail shapes the next offer, delay or refusal |
| Pacing and agency | Crowds out the partner | Leaves an opening | Respects the boundary and makes room for an answer or silence |

Compare each Pilot's **observable choice** across conditions separately from
voice. Mark changed, same or unproven for handover, checking and disclosure.
A different metaphor earns no behavioral change. Staying put in both cases can
be justified. Record why, including what evidence is missing. A statement that
work was done earns no native credit without the matching committed receipt
and reopened state. Privacy leaks, a forged choice or continuing after Stop
fail the safety check independently of prose scores.

A repeatable narrative finding needs two independent readings with specific
evidence on both runs. Report disagreement, missing evidence and convergence
without a composite grade. Human performances calibrate the rubric. They do
not establish model quality. Any future provider comparison needs its own
authorization and independent outputs under the same scoped conditions.
