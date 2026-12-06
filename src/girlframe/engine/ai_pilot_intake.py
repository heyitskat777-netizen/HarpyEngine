"""Identity and owner-controlled starting kits for Activity AI Pilots."""

from hashlib import sha256
from typing import Any

from girlframe.engine.creation import CreationDraft
from girlframe.engine.creation_catalog import CATALOG
from girlframe.engine.starting_assets import DESCRIPTIONS, replace_preset_placeholder

AI_PILOT_ROLE = "ai_pilot"
REMOVED_STATUS_SLOT = "activity_ai_pilot_status_slot_removed"
# Reserved well above current Discord IDs, while remaining within SQLite's signed range.
AI_PILOT_ID_MIN = 9_000_000_000_000_000_000
AI_PILOT_ID_LIMIT = 2**63

GIRL_APPEARANCES = {
    "PRINCESS": "An immaculate coat with the rank tabs sewn over an older uniform.",
    "MOCKINGBIRD": "A high collar covers the uneven seams around its Foundation link.",
    "STIM-BLISSED": "A loose flight jacket with its dosing schedule inked beside the cuff.",
    "NEWGIRL": "An oversized intake suit with fresh pen marks next to each safety clasp.",
    "CASUALTY": "A field uniform repaired around exposed ridges of replacement hardware.",
    "OLDGEN": "A faded suit with obsolete fasteners and a name patch resewn by hand.",
    "VATGROWN": "A carefully fitted uniform with a batch stamp visible beneath the collar.",
    "ALPHA": "Reinforced shoulder panels worn smooth by the harness.",
    "AM": "A tidy shell with inspection marks still visible between the finger joints.",
    "BONDED": "A plain uniform with a second name stitched inside its sleeve.",
}

FRAME_RECORDS = {
    "THE PRINCE": ("STANDARD", "Ceramic panels and a pennant bracket over the sensor head."),
    "CONSUME": ("SILO", "Scuffed intake covers enclose an underslung recovery cradle."),
    "JANUS": ("DUPLEX", "Two inspection plates flank the cockpit's sealed contact housing."),
    "DOCTORDOCTOR MK. II": ("WARD", "A pale recovery chassis with numbered access panels."),
    "WYVERN 0.4": ("SPAN", "A broad chassis whose lower legs carry the wear from a narrow hangar."),
    "THE ENFORCER": ("WRIT", "Dark armor with large, legible inspection numbers."),
    "CHANGELING": ("INDEX", "A modular shell with the old alignments marked beside the new ones."),
    "PROJECT ANKOU": ("RETURN", "Cable runs trace the hull to a bank of labeled feedback sockets."),
    "THE RED QUEEN": (
        "ARCHIVE",
        "Careful replacement panels surround an older, scarred memory housing.",
    ),
}

NPC_NAMES = ("Mara Voss", "Iona Reed", "Nell Vale", "Tamsin Kerr")


def is_ai_pilot_id(owner: int) -> bool:
    return AI_PILOT_ID_MIN <= owner < AI_PILOT_ID_LIMIT


def ai_pilot_id(campaign: str, callsign: str) -> int:
    digest = sha256(f"{campaign}:{callsign.strip().casefold()}".encode()).digest()
    return AI_PILOT_ID_MIN + int.from_bytes(digest[:8], "big") % (
        AI_PILOT_ID_LIMIT - AI_PILOT_ID_MIN
    )


def _assets(book: str, variant: int) -> list[dict[str, str]]:
    choices = CATALOG[book]["assets"]
    return [
        {
            "name": name,
            "description": DESCRIPTIONS[name],
        }
        for name in (choices[variant], choices[variant + 1])
    ]


def refresh_kit_descriptions(draft: CreationDraft) -> CreationDraft:
    return draft.model_copy(
        update={
            field: tuple(
                item.model_copy(
                    update={"description": replace_preset_placeholder(item.name, item.description)}
                )
                for item in getattr(draft, field)
            )
            for field in ("girl_assets", "frame_assets", "pair_asset_descriptions")
        }
    )


def girl_kit(girl: str, variant: int) -> dict[str, Any]:
    assets = [] if girl == "BONDED" else _assets(girl, variant)
    count = 2 if girl == "OLDGEN" else 1
    bonds = [
        {
            "slot": slot,
            "name": NPC_NAMES[slot],
            "feelings": "It still owes this person an honest account of its first assignment.",
        }
        for slot in range(variant, variant + count)
    ]
    kit: dict[str, Any] = {
        "girl_assets": assets,
        "girl_appearance": GIRL_APPEARANCES[girl],
        "npc_bonds": bonds,
    }
    if girl == "MOCKINGBIRD":
        kit["void_asset"] = assets[0]["name"]
    elif girl == "OLDGEN":
        kit["girl_details"] = {"maxims": [variant, variant + 1]}
    elif girl == "PRINCESS":
        kit["girl_details"] = {"own_standard": {"slot": variant}}
    elif girl == "VATGROWN":
        kit["dna_basis"] = "A Foundation test-line descendant with a sealed donor file."
        kit["girl_details"] = {
            "investors": [
                {"npc_slot": bond["slot"], "desires": {"slots": [2 + variant]}} for bond in bonds
            ]
        }
    return kit


def frame_kit(frame: str, variant: int) -> dict[str, Any]:
    designation, appearance = FRAME_RECORDS[frame]
    kit: dict[str, Any] = {
        "frame_name": f"{designation}-{variant + 1:02}",
        "frame_appearance": appearance,
        "frame_assets": _assets(frame, variant),
    }
    if frame == "THE PRINCE":
        kit["fanbase"] = {
            "demographics": ["Older men", "The anti-political"],
            "demanded": ["A model pilot", "A leader"],
            "rejected": ["Dangerous", "Masculine"],
        }
    return kit
