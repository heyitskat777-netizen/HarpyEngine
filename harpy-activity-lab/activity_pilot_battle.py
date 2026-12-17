"""Native Battlefield offers for the original consented AI Pilot turn."""

import json
from dataclasses import dataclass
from itertools import islice

import sqlalchemy as sa

from girlframe.database import tables as t
from girlframe.engine.m3_battle_state import Context
from girlframe.services.m3_scene_requisitions import audience as protected_audience
from girlframe.services.onboarding import WorkflowError


@dataclass(frozen=True)
class BattleOffer:
    prefix: str
    turn: str
    revision: int
    target: str
    weapon: str
    asset: str | None
    label: str

    def body(self, account):
        return {
            "turn": self.turn,
            "revision": self.revision,
            "target": self.target,
            "attacking_asset": self.weapon,
            "account": account,
        } | ({"target_asset": self.asset} if self.prefix == "assault" else {})


def native_turn(arena, c, scene, state, actor):
    if arena is None or protected_audience(c, arena.store, scene["id"]) is not None:
        return None
    record = arena.turn_record(state, scene)
    active = arena.current_turn(record, arena.placed(c, state, scene))
    if not active or active[1] != actor.token:
        return None
    return f"{record['epoch']}:{active[0]}"


def battle_menu(arena, c, scene, state, viewer, actor):
    turn = native_turn(arena, c, scene, state, actor)
    if turn is None:
        return (), False
    view = arena._view(viewer)
    if (
        view["revision"] != state.revision
        or view["encounter"]["turn"] != turn
        or view["busy"]
        or view["declarations"]
    ):
        return (), False
    choices = (
        BattleOffer(
            "assault" if op["id"] == "all_out_assault" else "core",
            turn,
            state.revision,
            target["id"],
            weapon["id"],
            asset["id"] if asset else None,
            f"{op['label']} against {target['label']} using {weapon['name']}"
            + (f" on {asset['name']}" if asset else ""),
        )
        for op in view["actions"]
        if op["id"] in ("all_out_assault", "go_for_the_core")
        for target in op["targets"]
        for weapon in op["attacking_assets"]
        for asset in (target["assets"] if op["id"] == "all_out_assault" else (None,))
    )
    return tuple(islice(choices, 24)), view["encounter"]["can_end_turn"]


def battle_answer(options, values):
    answer = values.get("declaration")
    for index, option in enumerate(options, 1):
        if values.keys() == {"declaration"} and answer == (str(index),):
            return option
    raise WorkflowError("PILOT_CHOICE: choose an exact offered Battlefield declaration.")


def native_receipt(c, campaign, key):
    raw = c.scalar(
        sa.select(t.commands.c.outcome_json).where(
            t.commands.c.campaign_id == campaign, t.commands.c.interaction_key == key
        )
    )
    return json.loads(raw) if raw else {}


def native_action(c, campaign, key):
    return native_receipt(c, campaign, key).get("action_id")


def battle_context(c, campaign, state, key):
    identity = native_receipt(c, campaign, key).get("id")
    for fact in reversed(state.facts):
        if fact.get("kind") == "battle_context" and fact.get("id") == identity:
            return Context.model_validate_json(fact["body"])
    return None
