// Starting portrayal suggestions for Campaign Setup. These never grant mechanics.
const girls = {
  "PRINCESS": {
    role: "Favorite", past: "Its training put it at the front of every address.",
    voice: "Smooth in front of the cadre. Ask the blunt question when the room clears.",
    value: "The person who can contradict it in private.", fear: "Having its place at the table depend on one bad report.",
    goal: "Get a concession the rest of the cadre can use."
  },
  "MOCKINGBIRD": {
    role: "Echo", past: "It learned to sound convincing before it learned to ask for anything.",
    voice: "Borrow a phrase from the person it trusts. Drop the imitation when it needs an answer.",
    value: "Being asked before somebody speaks for it.", fear: "Discovering it remembers a performance better than the event.",
    goal: "Make one request in its own words and let the answer stand."
  },
  "STIM-BLISSED": {
    role: "Runner", past: "The Foundation recorded endurance and left the rest out of the file.",
    voice: "Quick offers and half-finished jokes. Go very quiet when its attention finally settles.",
    value: "A partner who notices when it needs a pause.", fear: "Being useful only while it can keep pace.",
    goal: "Ask the cadre to wait before the next launch."
  },
  "NEWGIRL": {
    role: "Cadet", past: "It still keeps its mentor’s first correction tucked into the intake packet.",
    voice: "Use the proper form of address until confused. Then ask exactly what everyone else assumes it knows.",
    value: "A correction it can act on.", fear: "Passing a check nobody explained and failing the next one in public.",
    goal: "Complete a handoff without waiting for its mentor to speak first."
  },
  "CASUALTY": {
    role: "Survivor", past: "One previous assignment ended with a signed loss report and a blank line beside its name.",
    voice: "Describe the immediate problem before naming what it was afraid of.",
    value: "A return route somebody has actually checked.", fear: "Hearing familiar words just before a team is written off.",
    goal: "Get the failure that hurt its last team into the official record."
  },
  "OLDGEN": {
    role: "Veteran", past: "It was teaching launch drills before its replacement was out of intake.",
    voice: "Short and dry over comms. Call the newest pilot by its name when everyone else uses a rank.",
    value: "A recruit getting to come back and learn another day.", fear: "Being reassigned before someone else can take over the work.",
    goal: "Get a junior pilot onto the next roster with a return route of its own."
  },
  "VATGROWN": {
    role: "Successor", past: "The cadre learned its serial before anyone asked what it wanted to be called.",
    voice: "Start with the serial when reporting. Use the callsign only after deciding the conversation matters.",
    value: "A preference that nobody else picked for it.", fear: "Hearing its replacement praised for being easier to brief.",
    goal: "Leave one decision in the record that was clearly its own."
  },
  "ALPHA": {
    role: "Lead", past: "It is used to receiving the first slot and the last explanation.",
    voice: "Make a direct offer in the room. Give one reason privately to the person it actually needs.",
    value: "A challenge from someone willing to put their name on it.", fear: "Being praised for a result it did not control.",
    goal: "Give one real responsibility away and follow the other pilot’s call."
  },
  "AM": {
    role: "Witness", past: "It has duplicate copies of a briefing that its personnel file says never happened.",
    voice: "State one thing it observed, then ask the other pilot what it missed.",
    value: "A witness willing to correct its account.", fear: "An instruction to delete the only record somebody else remembers.",
    goal: "Get two people to sign the same account for different reasons."
  },
  "BONDED": {
    role: "Anchor", past: "Its personnel record marks one relationship as a risk before listing the pilot’s skills.",
    voice: "Warm with the people it knows. Ask what it will cost the others before agreeing.",
    value: "A promise made with time to refuse.", fear: "A useful assignment that separates it from the person it relies on.",
    goal: "Find a way to support the cadre that does not treat its Bond as collateral."
  }
};

const frames = {
  "THE PRINCE": {
    names: ["Standard", "Spotlight", "Escort"],
    assignment: "The Prince makes its mistakes as visible as its successes.",
    warning: "the cadre is waiting for someone to take the first position", check: "who follows the visible lead"
  },
  "CONSUME": {
    names: ["Recovery", "Hunger", "Restraint"],
    assignment: "CONSUME’s recovery record has more signatures than its dispatch file.",
    warning: "the Frame’s needs start taking priority over the crew’s plan", check: "which limits the cadre agreed to before going in"
  },
  "JANUS": {
    names: ["Relay", "Interference", "Watch"],
    assignment: "JANUS requires it to keep track of whose voice it heard inside the link.",
    warning: "a second voice starts to sound like the official one", check: "which report came from the pilot and which came through contact"
  },
  "DOCTORDOCTOR MK. II": {
    names: ["Triage", "Recovery", "Ward"],
    assignment: "DoctorDoctor Mk. II puts it in the recovery queue before the mission report is finished.",
    warning: "two pilots are asking for help at the same time", check: "who is waiting for recovery and who is still able to speak"
  },
  "WYVERN 0.4": {
    names: ["Formation", "Breakthrough", "Rearguard"],
    assignment: "Its Wyvern takes up more room than the staging plan allowed.",
    warning: "a newer pilot is about to follow the Wyvern into a space it can’t clear",
    check: "who needs room to turn back before the Wyvern moves up"
  },
  "THE ENFORCER": {
    names: ["Compliance", "Warrant", "Custody"],
    assignment: "The Enforcer gives everyone on the floor a reason to make their account sound tidy.",
    warning: "an order leaves a junior pilot responsible for somebody else’s decision", check: "who gave the order and who will be named in the record"
  },
  "CHANGELING": {
    names: ["Continuity", "Counterpart", "Witness"],
    assignment: "CHANGELING makes it careful about which version of itself signed in.",
    warning: "the other pilots disagree about who made a promise", check: "which account and which Identity the cadre recognizes"
  },
  "PROJECT ANKOU": {
    names: ["Feedback", "Threshold", "Grounding"],
    assignment: "Project Ankou made it good at noticing when a report leaves out the worst moment.",
    warning: "the feedback starts to make the pilot miss ordinary questions", check: "who can take over the report if the link stops making sense"
  },
  "THE RED QUEEN": {
    names: ["Continuity", "Succession", "Archive"],
    assignment: "The Red Queen taught it to check whether a memory belongs in its own file.",
    warning: "the cadre is about to treat an inherited memory as a fresh witness", check: "who remembers the event and who can confirm it"
  }
};

export function aiPilotProfiles(girlType, frameType) {
  if (!Object.hasOwn(girls, girlType) || !Object.hasOwn(frames, frameType)) return [];
  const girl = girls[girlType];
  const frame = frames[frameType];

  const concept = girl.past + " " + frame.assignment;
  const base = {
    girl_playbook: girlType,
    frame_playbook: frameType,
    initiative: "Steps in when " + frame.warning + ".",
    value: girl.value,
    fear: girl.fear,
    goal: girl.goal,
  };
  return [
    {
      concept,
      portrayal: {
        ...base, archetype: frame.names[0] + " " + girl.role,
        vibe: "Practical and observant", voice: girl.voice,
        approach: "Check " + frame.check + ".",
        pressure: "Ask for one exact answer and say who is taking the next step.",
        repair: "Correct the account while everyone who heard the first version is still there.",
        contradiction: "Complains about duplicate reports. Keeps a copy of every dispatch.",
      },
    },
    {
      concept: concept + " One contested decision still sits in its file.",
      portrayal: {
        ...base, archetype: frame.names[1] + " " + girl.role,
        vibe: "Restless and direct",
        voice: girl.voice + " Offer the plan in one breath when time runs out.",
        approach: "Name the first thing the plan leaves out, especially " + frame.check + ".",
        pressure: "Take the disputed assignment personally so another pilot has room to object.",
        repair: "Say what it guessed wrong. Ask who needs something repaired before explaining itself.",
        value: "One promise the cadre can check against the next dispatch.",
        fear: "Seeing the right objection dismissed because it was delivered badly.",
        contradiction: "Asks everyone to speak up and interrupts the first person who does.",
        goal: "Bring one disputed call to the next review. " + girl.goal,
      },
    },
    {
      concept: concept + " It knows who is usually left to close the incident file.",
      portrayal: {
        ...base, archetype: frame.names[2] + " " + girl.role,
        vibe: "Attentive and stubborn",
        voice: girl.voice + " Ask by name when someone goes silent.",
        approach: "Check " + frame.check + " with the pilot who will have to deal with it.",
        pressure: "Set aside the speech. Wait for the person furthest from the briefing table to answer.",
        repair: "Go back to the affected pilot first and ask what belongs in the report.",
        value: "Endorsing a plan that includes the people carrying it out.",
        fear: "Finding out the cadre heard its concern as another order.",
        contradiction: "Says it follows the chain of command. Checks with the crew before signing.",
        goal: "Give the affected pilot the first word at debrief. " + girl.goal,
      },
    },
  ];
}
