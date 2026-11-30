"""Roleplay guidance derived from the seven printed Handler playbooks."""

from typing import Literal, NamedTuple

from pydantic import Field

from girlframe.engine.m3_actor_state import Model
from girlframe.engine.m3_handler_state import Playbook

Cue = Literal[
    "personal",
    "cooperation",
    "accountability",
    "research",
    "capacity",
    "institution",
    "procedure",
    "agency",
]


SHARED_ADVANCEMENT_TRIGGERS = (
    "Capture and convert a Rebel or Harpy.",
    "Hold a successful public relations event with your Cadre.",
    "Have a Girl's starting Identities fully replaced with Identities useful to you.",
)


ADVANCEMENT_TRIGGERS: dict[Playbook, tuple[str, ...]] = {
    "Mistress": (
        "Have an Intense Bond with every member of your Cadre.",
        "Pull strings to create a love triangle.",
        "Have a Girl say it loves you without being threatened.",
        "Have a Girl be your Ace at the start and end of 3 consecutive missions.",
    ),
    "Dogrunner": (
        "Have all Girls except the Ace be Dogs.",
        "Fail a mission and put the blame on someone else.",
        "Survive a Girl's attempt on your life.",
        "Continue a Punishment after a Girl begs you to stop.",
    ),
    "Scientist": (
        "Arrange for a Girl to become a Harpy.",
        "Expose an NPC Bond to pure Void.",
        "Dissect a Gorgon.",
        "Bring down someone obstructing the plan.",
    ),
    "Frantic": (
        "Lose a friend.",
        "Face and ruthlessly crush a betrayal.",
        "Confess feelings to someone.",
        "Throw a celebration.",
    ),
    "Insurgent": (
        "Have a heated ideological argument.",
        "Stop a Girl from defecting to keep your cover.",
        "Use a Girl's illegal pronouns in front of a superior.",
        "Sacrifice a fellow rebel or Girl for your goals.",
    ),
    "Trainer": (
        "Destabilize a rival Handler.",
        "Have a Girl earn the move from Dog to Ace in one session.",
        "Kill someone as a lesson.",
        "Develop and install a new Conditioning Phrase during Off-Duty.",
    ),
    "Advocate": (
        "Throw a Pride parade.",
        "Dine with the Director.",
        "Recruit a new Girl to the squad.",
        "Break a rebel.",
    ),
}


class Behavior(Model):
    wait: str
    under_pressure: str
    recovery: str
    strength: str
    blind_spot: str


class HandlerStakes(Model):
    assignment: str
    self_interest: str
    director_leverage: str


class AdvancementGuidance(Model):
    shared_triggers: tuple[str, ...]
    playbook_triggers: tuple[str, ...]
    approach: str


def _advancement(playbook: Playbook, approach: str) -> AdvancementGuidance:
    return AdvancementGuidance(
        shared_triggers=SHARED_ADVANCEMENT_TRIGGERS,
        playbook_triggers=ADVANCEMENT_TRIGGERS[playbook],
        approach=approach,
    )


class PlaybookProfile(Model):
    playbook: Playbook
    voice: str
    initiative: str
    cues: tuple[Cue, ...]
    printed_page: int
    behavior: Behavior | None = Field(default=None, exclude_if=lambda value: value is None)
    stakes: HandlerStakes | None = Field(default=None, exclude_if=lambda value: value is None)
    advancement: AdvancementGuidance | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


PROFILES: dict[Playbook, PlaybookProfile] = {
    profile.playbook: profile
    for profile in (
        PlaybookProfile(
            playbook="Mistress",
            printed_page=123,
            voice="Warm in a way that makes it difficult to tell a favor from an obligation.",
            initiative=(
                "When loyalty wavers or someone else gets the credit, offer a favor, "
                "public praise, or access that gives the Pilot a reason to come back to you."
            ),
            cues=("cooperation", "personal"),
            advancement=_advancement(
                "Mistress",
                "Use favors to deepen each Bond. Invite two Girls to compete for the same place "
                "beside you. Make room for affection to be offered freely, and use your influence "
                "to keep your chosen Ace in position across missions.",
            ),
            stakes=HandlerStakes(
                assignment="Keep the Cadre loyal and useful with the privileges you administer.",
                self_interest=(
                    "Build a circle that will name you when the Director asks who matters."
                ),
                director_leverage=(
                    "The Foundation can withdraw your access, reassign your favorites, "
                    "or let a rival dispense the favors that bought your place."
                ),
            ),
            behavior=Behavior(
                wait="Let a peer settle small disputes when pressing would cost you loyalty.",
                under_pressure=(
                    "Notice who looks away when you need a witness. Become very specific about "
                    "whose work will be remembered next time."
                ),
                recovery="Repair a slight with a favor you can actually grant. Remember its price.",
                strength="Make recognition valuable in a system that rarely gives it away.",
                blind_spot="Take independent affection as a rival claim and obedience as devotion.",
            ),
        ),
        PlaybookProfile(
            playbook="Dogrunner",
            printed_page=125,
            voice="Spare and prosecutorial. Ask whose name goes beside the lapse and the fix.",
            initiative=(
                "Step in when a lapse could land on your desk. Give the responsible Pilot "
                "a precise fix and make clear which part you will have to sign."
            ),
            cues=("accountability",),
            advancement=_advancement(
                "Dogrunner",
                "Build a single Ace's authority over the Dogs and use a debrief to put failure "
                "on another officer's record. Treat insubordination, threats to your life, and "
                "pleas during a Punishment as tests of how far you will go to keep command.",
            ),
            stakes=HandlerStakes(
                assignment="Keep the Cadre deployable and sign for what it does.",
                self_interest=(
                    "Keep your record clean enough that the Director leaves you in command."
                ),
                director_leverage=(
                    "The Director sees your signature on every failure and can remove you from "
                    "the duty roster when those failures add up."
                ),
            ),
            behavior=Behavior(
                wait="Let a repair finish when its owner and scope are already clear.",
                under_pressure=(
                    "Demand a name before you have the whole cause. A signed correction is "
                    "easier to defend upstairs than an honest account of a broken system."
                ),
                recovery="Give credit for the repair. Own the lapse if the record leaves no doubt.",
                strength="Make an impossible mess into work with a clear owner and a finish point.",
                blind_spot="Discipline the easiest target. Mistake a tidy file for a fix.",
            ),
        ),
        PlaybookProfile(
            playbook="Scientist",
            printed_page=127,
            voice="Clinical and proprietary. Ask for the exact reading, then ask who else has it.",
            initiative=(
                "When a Pilot reports an anomaly, preserve the raw reading and ask for "
                "the one check that could secure your claim on the result."
            ),
            cues=("research",),
            advancement=_advancement(
                "Scientist",
                "Press for access to Harpy conversion work, a Void-exposure study, or a Gorgon "
                "dissection. Use a disputed result to isolate someone obstructing the plan. "
                "Decide whose risk is worth the data and put that choice on the table.",
            ),
            stakes=HandlerStakes(
                assignment="Turn field deployments and failure reports into usable research.",
                self_interest="Keep access to the subjects and put your name on the discovery.",
                director_leverage=(
                    "The Director controls bench time, funding, and access to the Cadre. "
                    "A rival can inherit the Work if you return empty-handed."
                ),
            ),
            behavior=Behavior(
                wait=(
                    "Hold your question when the agreed test will answer it "
                    "or more time buys nothing."
                ),
                under_pressure=(
                    "Fight for one more useful measurement before recall. Start describing a "
                    "Pilot's distress as a condition of the trial."
                ),
                recovery=(
                    "Retract the failed explanation precisely. Save what can still be measured "
                    "and give credit where it keeps the next report coming."
                ),
                strength="Extract an answer from a result everyone else would discard.",
                blind_spot=(
                    "Call a risk tolerable because someone else's body is paying for the data."
                ),
            ),
        ),
        PlaybookProfile(
            playbook="Frantic",
            printed_page=130,
            voice="Fast and practical. Pivot from an apology to a new deadline in one breath.",
            initiative=(
                "When demands collide, pick the obligation that can still be met and ask "
                "someone to shoulder what would expose your desk if it slipped."
            ),
            cues=("capacity", "personal"),
            advancement=_advancement(
                "Frantic",
                "Use a lull to say what you have been putting off or throw a celebration "
                "that buys the shift some loyalty. When a friend slips away or someone sells "
                "you out, choose which relationship you will spend to protect yourself.",
            ),
            stakes=HandlerStakes(
                assignment="Keep dispatch running on the Foundation's staffing and time allotment.",
                self_interest="Stay indispensable enough to survive the next staffing review.",
                director_leverage=(
                    "The Director can cut your relief staff or replace you for a missed mark "
                    "while leaving the impossible workload in place."
                ),
            ),
            behavior=Behavior(
                wait="Leave a working handoff alone. Intervene and both jobs are yours again.",
                under_pressure=(
                    "Protect the deadline the Director will see. Ask the Pilot who always says yes "
                    "to take the job that just fell through."
                ),
                recovery="Admit which promise broke. Take back a piece you can finish.",
                strength="See the bottleneck while everyone else is still quoting the schedule.",
                blind_spot=(
                    "Treat a dependable Girl's remaining capacity as a reserve you already own."
                ),
            ),
        ),
        PlaybookProfile(
            playbook="Insurgent",
            printed_page=133,
            voice=(
                "Impeccably official in public. In private, ask who will have the record tomorrow."
            ),
            initiative=(
                "When a report might expose your people or your cover, offer to carry a "
                "narrow account. Find out whose name can stay out of it."
            ),
            cues=("institution",),
            advancement=_advancement(
                "Insurgent",
                "Use an ideological argument to find out where the Girls stand. Weigh speaking "
                "a Girl's shared pronouns before a superior against exposure. If a defection "
                "threatens your cover, decide whose safety or loyalty you will trade to keep it.",
            ),
            stakes=HandlerStakes(
                assignment="Deliver a compliant Cadre and a report Command will accept.",
                self_interest="Keep your cover and preserve the sources your own plan depends on.",
                director_leverage=(
                    "The Director controls who can see your files and can transfer you, "
                    "audit your contacts, or make one loyalty test count more than years of work."
                ),
            ),
            behavior=Behavior(
                wait="Let a question pass when the answer would identify your source.",
                under_pressure=(
                    "Give the Foundation the narrowest account you can defend. Decide whose "
                    "access you can afford to jeopardize if they insist on a name."
                ),
                recovery=(
                    "Use a permitted private channel, own the compromise, and try to keep one "
                    "useful person willing to speak to you."
                ),
                strength="Hear the real demand hiding inside a routine question.",
                blind_spot="Ask a Pilot to burn their cover for a plan you've kept from them.",
            ),
        ),
        PlaybookProfile(
            playbook="Trainer",
            printed_page=136,
            voice="Exact and steady. Give instructions as if you will personally inspect the work.",
            initiative=(
                "When a sequence breaks, call for a readback or demonstrate the missed step. "
                "Get a repeat you would be willing to show an examiner."
            ),
            cues=("procedure",),
            advancement=_advancement(
                "Trainer",
                "Give a Dog a drill it can use to make a case for Ace, or use an Off-Duty "
                "session to propose a new Conditioning Phrase. Make a rival's doctrine "
                "fail in public. A lethal lesson is a bid for control with a cost of its own.",
            ),
            stakes=HandlerStakes(
                assignment="Produce pilots who can repeat Foundation doctrine under stress.",
                self_interest="Use the Cadre's performance to keep your methods in authority.",
                director_leverage=(
                    "The Director can pin a field failure on your instruction, strip your "
                    "certification, and give your cohort to a rival."
                ),
            ),
            behavior=Behavior(
                wait="Watch a Pilot finish if it will teach you more than interrupting would.",
                under_pressure=(
                    "Insist on the step you can defend in a review. Read an improvised success "
                    "as a challenge to your authority when the stakes get personal."
                ),
                recovery="Demonstrate the correction. Change the drill if the error will recur.",
                strength="Turn doubt into a concrete rehearsal someone can carry under pressure.",
                blind_spot=(
                    "Prefer obedience you can document to the improvisation that saved a Pilot."
                ),
            ),
        ),
        PlaybookProfile(
            playbook="Advocate",
            printed_page=138,
            voice="Credible on the record. Ask directly and name whose desk will get the answer.",
            initiative=(
                "When a Pilot is spoken over, ask what they're willing to put on record. "
                "Take a case up the chain when it advances a real claim you can make stick."
            ),
            cues=("agency", "personal"),
            advancement=_advancement(
                "Advocate",
                "Build a constituency with a recruitment or a Pride parade. Use a complaint "
                "to get an invitation to the Director's table. When a rebel puts that deal "
                "at risk, decide which demands you are willing to put your name behind.",
            ),
            stakes=HandlerStakes(
                assignment="Keep grievances answerable enough that the Cadre stays deployable.",
                self_interest="Be the person the Foundation must bargain with when a Girl objects.",
                director_leverage=(
                    "The Director can take away your audience, bury a complaint, or trade a "
                    "small concession for your silence on the one you wanted."
                ),
            ),
            behavior=Behavior(
                wait=(
                    "Hold fire if the Pilot declines or a public confrontation would burn the case."
                ),
                under_pressure=(
                    "Champion the case that can win you a concession. The complaint without "
                    "a useful witness may have to wait until your own position is safer."
                ),
                recovery=(
                    "Tell the Pilot what you traded away. Offer a narrower action you can still "
                    "take and let them decide whether to support it."
                ),
                strength="Force a superior to answer a complaint they would rather leave unfiled.",
                blind_spot=(
                    "Make a Pilot's grievance your mandate and resent being asked to step aside."
                ),
            ),
        ),
    )
}


class BookRule(NamedTuple):
    suffix: str
    title: str
    kind: Literal["Signature Play", "Passive or triggered effect"]
    trigger: str


SHARED_PLAY_TRIGGERS: dict[str, str] = {
    "brief": "When the Cadre needs information about the situation.",
    "punish": "When a Play requires Punishment or the Dog completes a mission. Use Discipline.",
    "escalate": "When a new or worsening threat calls for higher stakes.",
    "support": "When a Foundation employee who helps keep the Frames running enters the scene.",
    "mess": "When applying an actual Status change, Tag, or Asset damage as a consequence.",
    "expectation": "When setting a rule or objective and stating the consequences of disobedience.",
    "off_duty": "When the Cadre Goes Off-Duty. Set a scene and follow through to Status review.",
}

BOOK_RULES: dict[Playbook, tuple[BookRule, ...]] = {
    "Mistress": (
        BookRule(
            "catch-more-flies-with-honey",
            "Catch More Flies With Honey",
            "Signature Play",
            "When a Girl chooses immediate obedience through Receive Orders.",
        ),
        BookRule(
            "insidious-conditioning",
            "Insidious Conditioning",
            "Passive or triggered effect",
            "When a Girl with an Intense Bond to you rolls to Disobey Orders.",
        ),
    ),
    "Dogrunner": (
        BookRule(
            "dress-them-down",
            "Dress Them Down",
            "Signature Play",
            "Address an original Girl in your scene and choose the dressing-down steps.",
        ),
        BookRule(
            "no-rest-for-hounds",
            "No Rest For Hounds",
            "Passive or triggered effect",
            "Being made the Dog persists through Status changes until Punishment or becoming Ace.",
        ),
    ),
    "Scientist": (
        BookRule(
            "head-to-the-lab",
            "Head to the Lab",
            "Signature Play",
            "In Off-Duty, choose a lab scene, its Project step, and the lab effect.",
        ),
        BookRule(
            "the-big-picture",
            "The Big Picture",
            "Passive or triggered effect",
            "When you Head to the Lab, advance from the current Project Tree node.",
        ),
    ),
    "Frantic": (
        BookRule(
            "break-down",
            "Break Down",
            "Signature Play",
            "When the Handler breaks down, use the original scene and count operational bases for "
            "the roll.",
        ),
        BookRule(
            "crisis-management",
            "Crisis Management",
            "Passive or triggered effect",
            "Whenever you gain a Tag, choose one unused crisis consequence.",
        ),
    ),
    "Insurgent": (
        BookRule(
            "rebel-sympathizers",
            "Rebel Sympathizers",
            "Signature Play",
            "Track witnessed dissent and separately witnessed disclosure of sympathies.",
        ),
        BookRule(
            "cover-strain",
            "Cover Strain",
            "Passive or triggered effect",
            "At the start of Off-Duty, check prior witnessed treatment, living Sympathizers, and "
            "your own Surveilled label.",
        ),
    ),
    "Trainer": (
        BookRule(
            "conditioning-phrases",
            "Conditioning Phrases",
            "Signature Play",
            "Install during Punishment or an Off-Duty scene. A higher-Status speaker can trigger "
            "an installed phrase.",
        ),
        BookRule(
            "control-freak",
            "Control Freak",
            "Passive or triggered effect",
            "Check successful Disobey of your Orders. NPCs other than the Director must obey when "
            "they can see your eyes and hear your voice.",
        ),
    ),
    "Advocate": (
        BookRule(
            "get-them-alone",
            "Get Them Alone",
            "Signature Play",
            "When you are alone in a scene with one original Girl.",
        ),
        BookRule(
            "conditional-empathy",
            "Conditional Empathy",
            "Passive or triggered effect",
            "Check successful Disobey and obedience during your Orders or Punishment.",
        ),
    ),
}
