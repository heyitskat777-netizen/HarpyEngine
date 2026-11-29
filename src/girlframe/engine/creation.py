"""Source-backed starting choices. This model cannot activate a playable character."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from girlframe.engine.cadre_history import PriorMission
from girlframe.engine.creation_catalog import CATALOG
from girlframe.engine.creation_details import GirlDetails
from girlframe.engine.fanbase import Fanbase
from girlframe.engine.frame_setup import FrameSetup, frame_setup
from girlframe.engine.npc_bonds import NpcBond
from girlframe.engine.playbooks import canonical_frame, canonical_girl, normalize_frame_name


def official_frame(label: str) -> str:
    return normalize_frame_name(label)


class AssetChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=700)


class CreationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    girl_playbook: str
    frame_playbook: str
    girl_assets: tuple[AssetChoice, ...] = Field(default=(), max_length=2)
    frame_assets: tuple[AssetChoice, ...] = Field(default=(), max_length=2)
    void_asset: str | None = None
    frame_name: str = Field(default="", max_length=80)
    girl_appearance: str = Field(default="", max_length=700)
    frame_appearance: str = Field(default="", max_length=700)

    pair_asset_descriptions: tuple[AssetChoice, ...] = Field(default=(), max_length=2)
    frame_setup: FrameSetup | None = None
    pair_source_token: str | None = Field(default=None, max_length=160)

    shared_tokens: tuple[str, ...] = Field(default=(), max_length=2)

    npc_bonds: tuple[NpcBond, ...] = Field(default=(), max_length=2)

    dna_basis: str = Field(default="", max_length=300)
    fanbase: Fanbase | None = None
    prior_missions: tuple[PriorMission, ...] = Field(default=(), max_length=25)
    cadre_discussed: bool = False
    starting_bond_id: str | None = Field(default=None, min_length=36, max_length=36)
    additional_starting_bond_id: str | None = Field(default=None, min_length=36, max_length=36)
    girl_details: GirlDetails | None = None
    starting_requisition: str | None = Field(
        default=None, min_length=1, max_length=140, exclude_if=lambda value: value is None
    )
    starting_exploration: tuple[str, ...] = Field(
        default=(), max_length=2, exclude_if=lambda value: not value
    )

    @field_validator("starting_exploration")
    @classmethod
    def exploration(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        from girlframe.engine.m3_wyvern import QUESTIONS

        questions = tuple(question.strip() for question in value if question.strip())
        if any(len(question) > 1000 or question in QUESTIONS.values() for question in questions):
            raise ValueError("Each question must be new and at most 1,000 characters.")
        if len(questions) != len(set(questions)):
            raise ValueError("Write two different questions about the Frame.")
        return questions

    @field_validator("girl_playbook")
    @classmethod
    def girl(cls, value: str) -> str:
        return canonical_girl(value)

    @field_validator("frame_playbook")
    @classmethod
    def frame(cls, value: str) -> str:
        return canonical_frame(value)

    @model_validator(mode="after")
    def legal_choices(self) -> Self:
        if self.starting_exploration:
            from girlframe.engine.m3_wyvern import DEEP

            if self.starting_requisition != DEEP:
                raise ValueError("Only Deep Exploration adds starting Frame questions.")
        details = self.girl_details
        if details is not None:
            if details.own_standard is not None and self.girl_playbook != "PRINCESS":
                raise ValueError("Only Princess chooses an own standard")
            if details.maxims and self.girl_playbook != "OLDGEN":
                raise ValueError("Only Oldgen chooses maxims")
            if details.investors and (
                self.girl_playbook != "VATGROWN"
                or not {x.npc_slot for x in details.investors} <= {x.slot for x in self.npc_bonds}
            ):
                raise ValueError("Investor desires must match selected Vatgrown NPC roles")
        if len({x.user_id for x in self.prior_missions}) != len(self.prior_missions):
            raise ValueError("Declare each Cadre counterpart only once")
        if (self.prior_missions or self.cadre_discussed) and self.girl_playbook != "NEWGIRL":
            raise ValueError("Prior-mission declarations belong to Newgirl")
        if self.frame_setup is not None and self.frame_setup != frame_setup(self.frame_playbook):
            raise ValueError("Frame baseline must match the verified starting facts")
        if self.pair_source_token is not None and self.girl_playbook != "BONDED":
            raise ValueError("Pair provenance applies only to Bonded")
        pair_names = [x.name for x in self.pair_asset_descriptions]
        if pair_names and (
            self.girl_playbook != "BONDED"
            or len(set(pair_names)) != len(pair_names)
            or not set(pair_names) <= set(CATALOG["BONDED"]["assets"])
        ):
            raise ValueError("Pair descriptions must use distinct Bonded Asset names")
        if len({x.slot for x in self.npc_bonds}) != len(self.npc_bonds):
            raise ValueError("Choose distinct NPC roles")
        for choices, name in (
            (self.girl_assets, self.girl_playbook),
            (self.frame_assets, official_frame(self.frame_playbook)),
        ):
            names = [choice.name for choice in choices]
            if len(set(names)) != len(names) or not set(names) <= set(CATALOG[name]["assets"]):
                raise ValueError("Choose distinct Assets from the selected playbook")
        if self.girl_playbook == "BONDED" and self.girl_assets:
            raise ValueError(
                "Bonded Girl Assets must be selected by the Pair, outside owner choice fields"
            )
        if self.void_asset is not None and (
            self.girl_playbook != "MOCKINGBIRD"
            or self.void_asset not in {a.name for a in self.girl_assets}
        ):
            raise ValueError("Only a selected Mockingbird Girl Asset can start Void-altered")
        if self.dna_basis and self.girl_playbook != "VATGROWN":
            raise ValueError("DNA basis is a Vatgrown creation choice")
        if self.fanbase is not None and official_frame(self.frame_playbook) != "THE PRINCE":
            raise ValueError("Fanbase is a Prince creation choice")
        return self

    @property
    def identities(self) -> tuple[str, ...]:
        return tuple(CATALOG[self.girl_playbook]["identities"])

    @property
    def intrinsic_frame_assets(self) -> tuple[str, ...]:
        return ("Enormous",) if official_frame(self.frame_playbook) == "WYVERN 0.4" else ()

    def missing(self, pair_names: tuple[str, ...] = ()) -> list[str]:
        missing = []
        if self.girl_playbook == "BONDED":
            if len(pair_names) != 2:
                missing.append("Pair-owned Girl Asset selection")
            elif set(pair_names) != {x.name for x in self.pair_asset_descriptions} or any(
                not x.description.strip() for x in self.pair_asset_descriptions
            ):
                missing.append("owner descriptions for Pair-selected Girl Assets")
        elif len(self.girl_assets) != 2:
            missing.append("two Girl Assets")
        if len(self.frame_assets) != 2:
            missing.append("two chosen Frame Assets")
        if any(not a.description.strip() for a in self.girl_assets + self.frame_assets):
            missing.append("descriptions for chosen Assets")
        if self.girl_playbook == "MOCKINGBIRD" and self.void_asset is None:
            missing.append("one selected Girl Asset altered by the Void")
        for field, label in (
            (self.frame_name, "Frame name"),
            (self.girl_appearance, "Girl appearance"),
            (self.frame_appearance, "Frame appearance"),
        ):
            if not field.strip():
                missing.append(label)
        if self.girl_playbook == "VATGROWN" and not self.dna_basis.strip():
            missing.append("DNA basis")
        if official_frame(self.frame_playbook) == "THE PRINCE":
            missing.extend((self.fanbase or Fanbase()).missing())
        if len(self.npc_bonds) < (2 if self.girl_playbook == "OLDGEN" else 1):
            missing.append(
                "two NPC Bonds" if self.girl_playbook == "OLDGEN" else "one or two NPC Bonds"
            )
        if self.frame_playbook == "THE RED QUEEN" and not any(
            x.startswith("court:") for x in self.shared_tokens
        ):
            missing.append("accepted external Court assignment")
        if self.girl_playbook == "NEWGIRL" and not any(
            x.startswith("callsign:") for x in self.shared_tokens
        ):
            missing.append("accepted Mentor callsign")
        return missing
