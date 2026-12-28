"""Group-approved campaign settings and the fictional introductory interval."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, field_validator, model_validator

from girlframe.engine.creation import CreationDraft
from girlframe.engine.identity import Snowflake
from girlframe.engine.m2 import Model
from girlframe.engine.m3_strain import StartingScenario
from girlframe.engine.pilot_portrayal import PilotPortrayal

Difficulty = Literal["narrative", "normal", "hard"]
HandlerControl = Literal["player", "ai"]
DIFFICULTIES: tuple[Difficulty, ...] = ("narrative", "normal", "hard")
DEFAULT_DIFFICULTY: Difficulty = "normal"
RESTRICTED_PUNISHMENTS = frozenset({"execution", "lobotomization", "indefinite_imprisonment"})
DIFFICULTY_DESCRIPTIONS: dict[Difficulty, str] = {
    "narrative": "Allow up to one player-character death. Restrict the most severe punishments.",
    "normal": "Use the existing GIRL FRAME rules and campaign rulings.",
    "hard": "Use the normal rules and brief an extra obstacle for later missions.",
}


def _trim_callsign(value: str) -> str:
    if not value.strip():
        raise ValueError("Enter a callsign for each planned AI Pilot.")
    return value.strip()


class PlannedAIPilot(Model):
    callsign: Annotated[str, Field(max_length=100), AfterValidator(_trim_callsign)]
    concept: str = Field(default="", max_length=400)
    portrayal: PilotPortrayal | None = Field(default=None, exclude_if=lambda x: x is None)
    creation: CreationDraft | None = Field(default=None, exclude_if=lambda x: x is None)
    controller_id: str | None = Field(
        default=None, pattern=r"^[1-9][0-9]{0,19}$", exclude_if=lambda x: x is None
    )

    @model_validator(mode="after")
    def validate_kit(self) -> "PlannedAIPilot":
        draft = self.creation
        if draft is None:
            return self
        if self.portrayal is None or (draft.girl_playbook, draft.frame_playbook) != (
            self.portrayal.girl_playbook,
            self.portrayal.frame_playbook,
        ):
            raise ValueError("Match the starting kit to the selected Girl and Frame.")
        if (
            draft.shared_tokens
            or draft.pair_source_token is not None
            or draft.pair_asset_descriptions
            or draft.prior_missions
            or draft.cadre_discussed
            or draft.starting_bond_id is not None
            or draft.additional_starting_bond_id is not None
        ):
            raise ValueError("File shared starting choices through the pilot's enrollment.")
        return self


class CampaignSeats(Model):
    player_count: int = Field(ge=1, le=15)
    ai_pilots: tuple[PlannedAIPilot, ...] = Field(default=(), max_length=15)

    def without_starting_kits(self) -> "CampaignSeats":
        return self.model_copy(
            update={
                "ai_pilots": tuple(
                    pilot.model_copy(update={"creation": None}) for pilot in self.ai_pilots
                )
            }
        )

    @field_validator("ai_pilots")
    @classmethod
    def distinct_callsigns(cls, pilots: tuple[PlannedAIPilot, ...]) -> tuple[PlannedAIPilot, ...]:
        if len({pilot.callsign.casefold() for pilot in pilots}) != len(pilots):
            raise ValueError("Choose distinct callsigns for the planned AI Pilots.")
        return pilots


class Opening(Model):
    scene: str
    channel: Snowflake
    handler: Snowflake
    audience: tuple[Snowflake, ...]
    plan: str
    goals: str
    difficulty: Difficulty
    introduction: str = Field(min_length=1, max_length=1200)
    location: str | None = Field(default=None, max_length=80, exclude_if=lambda x: x is None)
    first_mission_day: int
    single_intro_scene: bool = Field(default=False, exclude_if=lambda value: not value)
    handler_control: HandlerControl | None = Field(default=None, exclude_if=lambda x: x is None)
    seats: CampaignSeats | None = Field(default=None, exclude_if=lambda x: x is None)
    facilitator: Snowflake | None = Field(default=None, exclude_if=lambda x: x is None)
    facilitator_only: bool = Field(default=False, exclude_if=lambda x: not x)
    starting_scenario: StartingScenario | None = Field(default=None, exclude_if=lambda x: x is None)
