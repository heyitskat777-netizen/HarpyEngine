"""The printed free Frame requisition comes from the pilot's confirmed enrollment."""

from typing import TYPE_CHECKING, cast
from uuid import uuid4

from girlframe.engine import m3_wyvern as wyvern
from girlframe.engine.creation import CreationDraft
from girlframe.engine.creation_review import ReviewSheet
from girlframe.engine.m2 import GameState, PilotSheet
from girlframe.engine.m3_actor_bonds import change
from girlframe.engine.m3_actor_state import ActorRef, ProfileBinding
from girlframe.engine.m3_enforcer_requisitions import frame as current_frame
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.engine.m3_requisition_state import FrameRuleReceipt
from girlframe.services.m3_access import load_registry

if TYPE_CHECKING:
    from girlframe.engine.rules_registry import Entry


# These purchases also require actual player-authored material or Handler evidence.
# A selection on a draft alone cannot complete the source record.
SEPARATE_SETUP = {
    "frame.consume.cannibal-requisition-forms": "Requires a target and Handler hierarchy review.",
    "frame.wyvern.renovation-permission-forms": "Requires a room, found object and source review.",
}


def options(frame: str) -> tuple["Entry", ...]:
    registry = load_registry()
    return tuple(
        entry
        for entry in registry.entries
        if entry.frame_playbook == frame
        and entry.frame_rule == "requisition"
        and entry.module in registry.enabled_modules
        and entry.implementation != "unimplemented"
    )


def selectable(frame: str, identity: str) -> bool:
    return identity not in SEPARATE_SETUP and any(entry.id == identity for entry in options(frame))


def issue(draft: CreationDraft) -> str | None:
    if not draft.starting_requisition or not selectable(
        draft.frame_playbook, draft.starting_requisition
    ):
        return "Choose one starting Requisition from your Frame."
    if draft.starting_requisition == wyvern.DEEP and len(draft.starting_exploration) != 2:
        return "Write two new Frame questions for Deep Exploration."
    return None


def filed(state: GameState, sheet: PilotSheet) -> FrameRuleReceipt | None:
    if not sheet.character_id:
        return None
    actor = ActorRef(kind="pilot", entity=str(sheet.owner), incarnation=sheet.character_id)
    frame = current_frame(state, actor)
    return next(
        (
            receipt
            for receipt in state.requisitions
            if isinstance(receipt, FrameRuleReceipt)
            and receipt.price == 0
            and receipt.actor == actor
            and receipt.frame_instance == frame
        ),
        None,
    )


def grant(
    state: GameState,
    actor: ActorRef,
    bindings: tuple[ProfileBinding, ...],
    review: ReviewSheet,
    event: str,
) -> GameState:
    from girlframe.engine import m3_enforcer_requisitions as enforcer
    from girlframe.engine import m3_personal_firearm as firearm
    from girlframe.engine import m3_prince as prince

    rule = review.creation.starting_requisition
    if not review.rulings or review.rulings.requisition_mode != "short_game":
        return state
    book = review.creation.frame_playbook
    frame = current_frame(state, actor)
    error = issue(review.creation)
    if error or rule is None or frame is None:
        raise ValueError(error or "Complete your own starting Frame Requisition before activation.")
    identity, grant_id = str(uuid4()), str(uuid4())
    receipt = FrameRuleReceipt(
        id=identity,
        kind="ability_unlock",
        actor=actor,
        frame_instance=frame,
        frame=book,
        donor_frame=book,
        rule_id=rule,
        grant=grant_id,
        price=0,
        account="Pilot confirmed the short campaign's starting Frame Requisition.",
        source_event=event,
    )
    state.requisitions.append(receipt)
    if rule in prince.RULES:
        handler = active_handler(state) if rule == prince.BAD else None
        if rule == prince.BAD and handler is None:
            raise ValueError("Bad Girl requires the actual appointed Handler.")
        prince.put(
            state,
            prince.Grant(
                id=grant_id,
                actor=actor,
                frame=frame,
                rule=rule,
                purchase=identity,
                event=event,
                handler=handler,
            ),
        )
        if rule == prince.HERO:
            prince.promote(state, actor, first=True)
            prince.put(
                state,
                prince.Hero(
                    id=grant_id,
                    actor=actor,
                    frame=frame,
                    grant=grant_id,
                    first=True,
                    event=event,
                ),
            )
    elif rule in enforcer.RULES:
        handler = active_handler(state) if rule == enforcer.MASTER else None
        if rule == enforcer.MASTER and handler is None:
            raise ValueError("Master's Dog requires the actual appointed Handler.")
        if handler is not None:
            state = change(state, actor, handler, 1, event)
        ability = enforcer.Grant(
            id=grant_id,
            actor=actor,
            frame=frame,
            rule=rule,
            purchase=identity,
            source_event=event,
            counterpart=handler,
        )
        state.facts.append(dict(kind="enforcer_rule_acquired", body=ability.model_dump_json()))
    elif rule == firearm.RULE:
        state = firearm.grant(
            state,
            actor,
            bindings,
            frame,
            grant_id,
            event,
            purchase=identity,
        )
    elif rule == wyvern.DEEP:
        wyvern.put(
            state,
            wyvern.DeepQuestions(
                id=identity,
                actor=actor,
                frame=frame,
                receipt=identity,
                questions=cast(tuple[str, str], review.creation.starting_exploration),
                event=event,
            ),
        )
    return state
