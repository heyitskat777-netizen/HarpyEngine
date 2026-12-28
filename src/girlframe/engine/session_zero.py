"""Human-authored Session Zero proposals and character-sheet references."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from girlframe.engine.campaign_opening import (
    DEFAULT_DIFFICULTY,
    CampaignSeats,
    Difficulty,
    HandlerControl,
)
from girlframe.engine.identity import Snowflake
from girlframe.engine.m2 import Model
from girlframe.engine.m3_handler_state import Playbook
from girlframe.engine.m3_strain import StartingScenario

MAX_GROUP = 15
CHARACTER_NOTES_LIMIT = 4_000


def nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("Enter a description.")
    return value.strip()


Name = Annotated[str, Field(max_length=100), AfterValidator(nonblank)]
Description = Annotated[str, Field(max_length=400), AfterValidator(nonblank)]
CharacterNote = Annotated[str, Field(max_length=CHARACTER_NOTES_LIMIT)]


class HandlerProfile(Model):
    member: Snowflake
    player_name: Name | None = None
    name: Name
    archetype: Playbook
    appearance: Description
    personality: Description
    control: HandlerControl = Field(default="player", exclude_if=lambda x: x == "player")


class PlayerHandlerReference(Model):
    member: Snowflake
    control: Literal["player"] = "player"
    source: Literal["handler_sheet"] = "handler_sheet"


class CharacterNotes(Model):
    goal: CharacterNote = ""
    hook: CharacterNote = ""
    spotlight: CharacterNote = ""
    relationships: CharacterNote = Field(default="", exclude_if=lambda value: not value)
    portrayal: CharacterNote = Field(default="", exclude_if=lambda value: not value)

    @property
    def filed(self) -> bool:
        values = (self.goal, self.hook, self.spotlight, self.relationships, self.portrayal)
        return any(value.strip() for value in values)


class HandlerUpdate(Model):
    text: CharacterNote
    filed_at: str


class SheetReference(Model):
    kind: Literal["active", "saved_review"]
    character: str
    version: str
    callsign: str
    girl: str
    frame: str


class CharacterSubmission(Model):
    sheet: SheetReference
    notes: CharacterNotes = Field(default_factory=CharacterNotes)


class StartingStatus(Model):
    ace: Snowflake
    dog: Snowflake
    wings: tuple[Snowflake, ...] = Field(default=(), exclude_if=lambda x: not x)


class HandlerProposalApproval(Model):
    proposal: str
    facilitator: Snowflake
    appointment: str


class SessionZero(Model):
    revision: int = 0
    single_intro_scene: bool = Field(default=False, exclude_if=lambda value: not value)
    members: tuple[Snowflake, ...] = ()
    proposal: str | None = None
    handler: HandlerProfile | PlayerHandlerReference | None = None
    approvals: tuple[Snowflake, ...] = ()
    handler_approval: HandlerProposalApproval | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    submissions: dict[str, CharacterSubmission] = Field(default_factory=dict)
    goals: str = Field(default="", max_length=800)
    difficulty: Difficulty = DEFAULT_DIFFICULTY
    plan_proposal: str | None = None
    plan_approvals: tuple[Snowflake, ...] = ()
    seats: CampaignSeats | None = Field(default=None, exclude_if=lambda x: x is None)
    facilitator: Snowflake | None = Field(default=None, exclude_if=lambda x: x is None)
    facilitator_only: bool = Field(default=False, exclude_if=lambda x: not x)
    starting_status: StartingStatus | None = Field(default=None, exclude_if=lambda x: x is None)
    starting_scenario: StartingScenario | None = Field(default=None, exclude_if=lambda x: x is None)

    @property
    def starting_order(self) -> tuple[Snowflake, ...]:
        if self.starting_status is None:
            return ()
        ace, dog = self.starting_status.ace, self.starting_status.dog
        wings = self.starting_status.wings or tuple(
            uid for uid in self.pilots if uid not in (ace, dog)
        )
        return (ace, *wings, dog)

    @property
    def plan_approvers(self) -> tuple[Snowflake, ...]:
        return (self.facilitator,) if self.facilitator is not None else self.members

    @property
    def plan_approved(self) -> bool:
        return self.plan_proposal is not None and set(self.plan_approvers).issubset(
            self.plan_approvals
        )

    @property
    def approved(self) -> bool:
        return self.handler is not None and set(self.members) == set(self.approvals)

    @property
    def pilots(self) -> tuple[Snowflake, ...]:
        return tuple(
            uid
            for uid in self.members
            if (self.handler is None or uid != self.handler.member)
            and (not self.facilitator_only or uid != self.facilitator)
        )

    @property
    def human_players(self) -> int:
        return len(self.pilots) + int(self.handler is not None and self.handler.control == "player")
