"""Private draft-sheet contract. Review snapshots never authorize gameplay."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from girlframe.engine.bonds import starting_bond_eligible, starting_pair
from girlframe.engine.creation import CreationDraft
from girlframe.engine.creation_details import (
    AcceptedCoordination,
    InitialConditions,
    PsychStringAnchor,
)
from girlframe.engine.identity import Snowflake
from girlframe.engine.shared_setup import AcceptedSetup

SOURCE_VERSION: Literal["m2-creation-review-2"] = "m2-creation-review-2"
STARTING_ACCESS = (
    "Room with a bunk",
    "Combat knife",
    "Pilot suit and civilian outfit",
    "Surgically implanted neural link",
)


class CreationRulings(BaseModel):
    """Explicit campaign choices, not a claim about printed starting defaults."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    starting_heat: Literal[0] = 0
    consume_hunger: Literal["Quiet"] = "Quiet"
    obsolescence_marked: Literal[0] = 0
    requisition_mode: Literal["long_game", "short_game", "short_game_unimplemented"] = "long_game"
    provenance: Literal["handler_confirmed_campaign_ruling", "owner_approved_campaign_ruling"] = (
        "handler_confirmed_campaign_ruling"
    )


class ReviewIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    code: str
    message: str
    category: Literal["missing", "unresolved", "review"] = "missing"


class SheetBond(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    id: str
    revision: int
    counterpart: Snowflake
    depth: Literal["Personal", "Intense"]
    outgoing: bool
    context: str


def selected_starting_bonds(
    draft: CreationDraft,
    bonds: tuple[SheetBond, ...],
    mentor_id: int | None,
    *,
    legacy_mentor: bool = False,
) -> tuple[SheetBond, ...]:
    if draft.girl_playbook == "NEWGIRL" and not legacy_mentor:
        return tuple(bond for bond in bonds if bond.counterpart == mentor_id)
    if draft.girl_playbook == "BONDED":
        eligible = tuple((bond.id, bond.outgoing) for bond in bonds if bond.depth == "Intense")
        identity = starting_pair(eligible, draft.starting_bond_id)
        return tuple(bond for bond in bonds if bond.id == identity)
    return tuple(
        bond
        for bond in bonds
        if (
            bond.id == draft.starting_bond_id
            if draft.starting_bond_id
            else bond.outgoing and bond.id != draft.additional_starting_bond_id
        )
        and starting_bond_eligible(draft.girl_playbook, bond.depth, outgoing=bond.outgoing)
    )


class ReviewSheet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal[1] = 1
    source_version: Literal["m2-creation-review-1", "m2-creation-review-2"] = SOURCE_VERSION
    state: Literal["draft_rules_unverified"] = "draft_rules_unverified"
    owner: Snowflake
    callsign: str
    activation_callsign: str
    character_revision: int
    creation_revision: int
    setup_revision: int
    creation: CreationDraft
    bonds: tuple[SheetBond, ...] = ()
    mentor_id: Snowflake | None = Field(default=None, exclude_if=lambda x: x is None)
    required_starting_bonds: Literal[1, 2] = 1
    optional_second_starting_bond: bool = False
    starting_bond_test_bypass: bool = False
    shared: tuple[AcceptedSetup, ...] = ()
    received_court: tuple[AcceptedSetup, ...] = ()
    coordination: tuple[AcceptedCoordination, ...] = ()
    psych_strings: tuple[PsychStringAnchor, ...] = ()
    initial_conditions: InitialConditions | None = None
    status: str | None = None
    rulings: CreationRulings | None = None
    access: tuple[str, ...] = STARTING_ACCESS
    issues: tuple[ReviewIssue, ...] = ()
    # Dependency material stays in private review storage. It is never an event payload.
    dependency_tokens: tuple[str, ...] = Field(default=())

    @property
    def primary_starting_bond(self) -> SheetBond | None:
        candidates = selected_starting_bonds(
            self.creation, self.bonds, self.mentor_id, legacy_mentor=self.mentor_id is None
        )
        return candidates[0] if candidates else None

    def can_use_starting_bond(self, bond: SheetBond) -> bool:
        assigned = None if self.mentor_id is None else bond.counterpart == self.mentor_id
        return starting_bond_eligible(
            self.creation.girl_playbook,
            bond.depth,
            outgoing=bond.outgoing,
            is_assigned_mentor=assigned,
        )

    @property
    def ready_for_rules_review(self) -> bool:
        return not any(x.category != "review" for x in self.issues)
