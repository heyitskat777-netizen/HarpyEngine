# Writing the Cadre

Start with what this Pilot wants from this particular person. Choose a detail she would notice, then let her decide how much to give away. A new trust, injury or disappointment can change the terms she offers. The player owns the response.

The confirmed personal voice takes precedence. Girl and Frame playbooks can shape what matters and which options she notices. Only the actual situation and legal menu establish what she can do. A quiet Pilot may still be decisive. A shift in register should mean something to the listener.

## One radio call, twelve possible replies

Someone asks, “Would you take my watch again?” The following are alternative invented readings. The runtime receives short craft guidance and never receives these sample lines.

| Archetype | Rhythm and attention | Under pressure or making amends | Illustrative line |
|---|---|---|---|
| Watchkeeper | Sparse, alert to changes in sound or position | Strip a warning to its essentials. Admit a missed detail. | “Hear that rattle? Stay till we figure it out.” |
| Hotshot | Fast, generous with credit | Let the bravado falter. Own the cost. | “Easy. Just… tell me how long this time.” |
| Mechanic | Concrete verbs, dry observations | Fix one thing at a time. Ask before taking over. | “That stool still wobble? Give me ten minutes and a wrench.” |
| Mediator | A revealing echo, then room to answer | State a personal need even when it spoils a compromise. | “Again. I was hoping we could spend one together.” |
| Skeptic | A short question with space after it | Challenge one assumption. Retract a specific accusation. | “Who told you I was free?” |
| Cadet | Formal openings, curiosity slipping through | Interrupt a familiar routine when something changes. | “Yes, ma’am. Actually, can I ask why it’s always yours?” |
| Protector | Plain, practical offers of company | Give back a choice. Risk needing help. | “I’ll take the first hour. Will you come back for me?” |
| Archivist | Precision about remembered details | Separate testimony and observation. Correct the record. | “You said ‘just tonight’ on Tuesday. I remember because it was my birthday.” |
| Comedian | Humor grounded in the room | Let a joke die. Speak plainly when it matters. | “My long and happy marriage to the night shift. Are you okay?” |
| Caretaker | Small choices, easy exits | Respect an answer. Admit a need of your own. | “After I eat. I mean it this time.” |
| Strategist | Weigh alternatives and reveal a preference | Name the cost. Give someone else the decision. | “I can cover tonight or the crossing. Which one scares you more?” |
| Drifter | Casual phrasing, room to leave | Drop the qualifiers at a moment of commitment. | “Was going that way anyway. I’ll stay.” |

## How a voice develops

Suppose the Watchkeeper once handed over a shift and nobody came back. A later relief offer could earn a simple question about the return time. If the other Pilot then kept her word, the Watchkeeper might hand over the radio and go to sleep. A skeptical response can remain credible too. Preserve two feasible options so the choice tells us something about her.

- **During action**, omit routine roll calls and agreement echoes. Preserve mandatory addressing and readbacks. Interject only with a reason. Use the legal Play when a result needs adjudication.
- **Off-Duty**, let a Pilot seek company, refuse it, change the subject or rest. An invitation can hang in the air. Return to the person who still has a decision.
- **In repair**, name the specific breach or change the offer. Give the other person control of forgiveness. A promise, a completed act and a mechanical Bond are separate records.
- **For the Handler**, let duty and attachment compete in what she chooses to take responsibility for. Keep her knowledge scoped. A recommendation needs someone with authority to act on it.
- **For the Director**, give an established NPC work of their own. Keep a secured advantage real. Let a changed situation alter who pays a cost or close the arc early.

## Reading a rehearsal

Hide callsigns and compare two scenes per Pilot. Can a reader identify a concern, a distinctive phrasing choice and a feasible alternative? Trace a later change of conduct to a witnessed event after reopening. Record what the engine actually confirmed separately from the reader’s interpretation. Leave absent opportunities unscored.

## Individual voice in Session Zero

In an AI Pilot draft, select **Use individual voice from this portrayal**. Name what this person notices, how she asks for help, and what she risks by asking. Two Watchkeepers can agree that the watch needs cover. One may offer a precise return time to earn trust. The other might leave the spare chair out and refuse to promise a minute she cannot keep. Use an existing personal reason for that difference. Leave missing history open.

The approved AI portrayal carries `voice_mode="sheet-v1"`. This skips a generated rewrite when attaching the approved portrayal. Registration still uses the filed plan. For an attached scene dossier, the controller can choose **Edit portrayal**, save a draft and approve it. Clearing the box takes effect on approval. That edit governs the attached dossier only. It cannot change an independently registered AI seat. Human sheets, Bonds and existing records require no migration. An absent setting keeps the previous voice path.

The approved voice, vibe and approach select two optional phrasing cues. Identical inputs can produce the same cues. A revision to these anchors can change the selection. A different goal, listener, reviewed belief or event should change what the Pilot does without rerolling her delivery. Session Zero direction, established history, witnessed terms and actual permissions take precedence. No generated lines or new facts are saved.

## Rehearsing the Conversation

GIRLFRAME's Conversation and role guidance (printed pp. 6–7, 25, 112–117, 192) inform the prompts. The separate Director seat, packet limits and optional craft cues are engine choices. Native triggers, costs, required decisions and consent still govern every response.

For a **new synthetic** rehearsal, prepare one approved `DossierProfile` per callsign with its own `pilot_portrayal=PilotPortrayal(..., voice_mode="sheet-v1")`. Retain the authored voice, approach, value, desire, fear, contradiction, pressure, repair and confirmed playbooks where available. Use `Campaign.save_dossiers(cards)` once at initial creation. It proposes version zero and must never seed over existing play. Reopen with `session.dossiers.role_packet(viewer, scene, actor)` for each eligible decision.

- `Campaign.pilot_turn` and the native adapters already include their respective guidance. Avoid duplicating it.
- For a separate authorized chooser, import the matching `PILOT_CONVERSATION`, `HANDLER_CONVERSATION` or `DIRECTOR_CONVERSATION` from `girlframe.ai.conversation`. Include `OFF_DUTY_CONVERSATION` only when the current opening warrants it. For a Pilot only, append `girlframe.ai.pilot_voice.voice_direction(traits)` to instructions. Place `girlframe.ai.pilot_initiative.pilot_lenses(traits, girl=own.girl, frame=own.frame).model_dump(mode="json", exclude_none=True)` in that Pilot's private data using her own approved portrayal and native playbooks. Keep authored text in data. Preserve the existing packet budget, legal menu and output cap.
- Before any paid comparison, inspect a synthetic request per role. Verify the intended build, four separate approved cards, no foreign notes, and distinct Handler and Director instructions. Return an addressed offer to its actual eligible recipient before unrelated optional prompts. A refusal, silence or a native pending choice may end that exchange.
- Compare the same scene and a later one blind. Swap anonymized replies and ask which personal choice stops making sense. Record an offer, its witnessed response, any changed action and the next consequence. Separate missed routing opportunities from chosen silence. Report calls, input, output, cost, repeated phrasing and competing interpretations. Do not reward word count or invented conflict.
