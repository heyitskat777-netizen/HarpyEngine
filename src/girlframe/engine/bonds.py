"""Starting player-Bond constraints; no gameplay or consent is inferred by AI."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from girlframe.engine.identity import Snowflake

# Paraphrased prompt labels; source pages are in creation_catalog.py.
PROMPTS = {
    "PRINCESS": ("Past fame", "Kept a damaging secret"),
    "MOCKINGBIRD": ("Harpy obsession", "Remembering former humanity"),
    "STIM-BLISSED": ("Shared intoxication", "Sedation before piloting"),
    "NEWGIRL": ("Mentor",),
    "CASUALTY": ("A lost mutual friend", "Piloting expectations"),
    "OLDGEN": ("Meeting again years later", "Last Cadre survivors"),
    "VATGROWN": ("Watching from afar", "An earlier conversation"),
    "ALPHA": ("Past violence", "A visit to the bunk"),
    "AM": ("Body maintenance", "Recruitment"),
    "BONDED": ("Support after breaking", "A sister's protection"),
}


class BondProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    target_id: Snowflake
    prompt: int = Field(ge=0, le=1)
    context: str = Field(default="", max_length=500)


def starting_kind(girl: str) -> Literal["Personal", "Intense"]:
    return "Intense" if girl == "BONDED" else "Personal"


def starting_role(girl: str) -> str:
    return {"BONDED": "Pair", "NEWGIRL": "Mentor"}.get(girl, "Girl")


def starting_bond_eligible(
    girl: str, depth: str, *, outgoing: bool, is_assigned_mentor: bool | None = None
) -> bool:
    if girl == "NEWGIRL" and is_assigned_mentor is not None:
        return is_assigned_mentor
    return depth == starting_kind(girl) and (girl != "NEWGIRL" or outgoing)


def starting_pair(candidates: tuple[tuple[str, bool], ...], chosen: str | None) -> str | None:
    if chosen is not None:
        return chosen if any(identity == chosen for identity, _ in candidates) else None
    outgoing = tuple(identity for identity, sent in candidates if sent)
    if len(outgoing) == 1:
        return outgoing[0]
    return candidates[0][0] if len(candidates) == 1 else None
