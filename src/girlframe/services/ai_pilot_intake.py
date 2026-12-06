"""Register Activity AI seats and scope their native enrollment controls."""

import json
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import (
    AI_PILOT_ROLE,
    REMOVED_STATUS_SLOT,
    ai_pilot_id,
    frame_kit,
    girl_kit,
    refresh_kit_descriptions,
)
from girlframe.engine.campaign_opening import PlannedAIPilot
from girlframe.engine.creation import CreationDraft
from girlframe.engine.drafts import DraftInput
from girlframe.engine.frame_setup import frame_setup
from girlframe.engine.m2 import GameState
from girlframe.engine.session_zero import SessionZero
from girlframe.services.character_transfer import CharacterTransferService
from girlframe.services.creation import CreationService
from girlframe.services.m2_state import active, load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

if TYPE_CHECKING:
    from girlframe.services.session_zero import SessionZeroService

REGISTERED = "character.ai_pilot_registered"


class AIPilotIntake:
    def __init__(self, zero: "SessionZeroService"):
        self.zero = zero
        self.store = zero.store

    def _can_control(self, c: Connection, viewer: GuildViewer, plan: SessionZero) -> bool:
        return (
            self.store.managed_activity
            and viewer.user_id in plan.members
            and plan.plan_approved
            and self.zero._active_group(c, plan)
            and self.zero.handler._member(c, viewer.user_id)
            and viewer.user_id == (plan.facilitator or self.zero._ready_handler(c, plan))
        )

    def seats(self, plan: SessionZero) -> dict[int, PlannedAIPilot]:
        return {
            ai_pilot_id(self.store.campaign_id, seat.callsign): seat
            for seat in (plan.seats.ai_pilots if plan.seats else ())
        }

    def registered(self, c: Connection) -> set[int]:
        return {
            int(owner)
            for owner in c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id,
                    t.members.c.active.is_(True),
                    t.members.c.role == AI_PILOT_ROLE,
                )
            )
        }

    def removed(self, c: Connection) -> set[int]:
        return {
            int(owner)
            for owner in c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id,
                    t.members.c.active.is_(False),
                    t.members.c.role == AI_PILOT_ROLE,
                )
            )
        }

    @staticmethod
    def _removal_context(state: GameState, owner: int, registered: set[int]) -> str:
        if sheet := state.sheets.get(str(owner)):
            return f"active:{sheet.character_id}:{sheet.revision}"
        return "enrollment" if owner in registered else "planned"

    def starting_bond_targets(self, c: Connection) -> tuple[str, dict[int, PlannedAIPilot]]:
        plan = self.zero._latest(c)
        registered = set(
            int(owner)
            for owner in c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id
                )
            )
        )
        return str(plan.plan_proposal or plan.revision), {
            owner: seat
            for owner, seat in self.seats(plan).items()
            if owner not in registered
            and 1 <= len(seat.callsign) <= 32
            and seat.callsign.casefold() != "recruit"
            and seat.portrayal
            and seat.portrayal.girl_playbook
            and seat.portrayal.frame_playbook
        }

    def register_bond_target(
        self, c: Connection, viewer: GuildViewer, key: str, owner: int, expected_plan: str
    ) -> None:
        plan, seats = self.starting_bond_targets(c)
        if plan != expected_plan or owner not in seats:
            raise WorkflowError("STALE_PLAN: reopen Starting Bonds to use the filed AI Pilot.")
        self._register(c, viewer, key, owner, seats[owner])

    def view(
        self, c: Connection, viewer: GuildViewer, plan: SessionZero, state: GameState
    ) -> dict[str, Any]:
        registered = self.registered(c)
        can_control = self._can_control(c, viewer, plan)
        return {
            "can_control": can_control,
            "pilots": [
                {
                    "id": str(owner),
                    "callsign": pilot.callsign,
                    "registered": owner in registered,
                    "active": owner in registered and str(owner) in state.sheets,
                    "playbooks_filed": bool(
                        pilot.portrayal
                        and pilot.portrayal.girl_playbook
                        and pilot.portrayal.frame_playbook
                    ),
                    **(
                        {"removal": self._removal_context(state, owner, registered)}
                        if can_control
                        else {}
                    ),
                }
                for owner, pilot in self.seats(plan).items()
            ],
        }

    def remove(
        self,
        viewer: GuildViewer,
        key: str,
        expected: int,
        owner: int,
        callsign: str,
        context: str,
    ) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            self.store._membership(c, viewer)
            if not self._can_control(c, viewer, self.zero._latest(c)):
                raise WorkflowError("Only the approved AI Pilot roster manager can remove a pilot.")

        def update(c: Connection, plan: SessionZero) -> SessionZero:
            self.zero._expect(plan, expected)
            seat = self.seats(plan).get(owner)
            if seat is None or seat.callsign != callsign.strip() or plan.seats is None:
                raise WorkflowError("Type the current callsign of the AI Pilot to remove.")
            state = load_state(c, self.store.campaign_id)
            registered = self.registered(c)
            if context != self._removal_context(state, owner, registered):
                raise WorkflowError("The AI Pilot's status changed. Reopen the current dossier.")
            if owner in state.order or str(owner) in state.sheets:
                self._remove_from_cadre(c, viewer, key, state, owner)
            if owner in registered:
                c.execute(
                    t.members.update()
                    .where(
                        t.members.c.campaign_id == self.store.campaign_id,
                        t.members.c.user_id == str(owner),
                        t.members.c.role == AI_PILOT_ROLE,
                    )
                    .values(active=False)
                )
            plan.seats = plan.seats.model_copy(
                update={"ai_pilots": tuple(item for item in plan.seats.ai_pilots if item != seat)}
            )
            if placement := plan.starting_status:
                plan.starting_status = (
                    None
                    if owner in (placement.ace, placement.dog)
                    else placement.model_copy(
                        update={"wings": tuple(uid for uid in placement.wings if uid != owner)}
                    )
                )
            return plan

        return self.zero._write(
            viewer,
            key,
            "ai_pilot_removed",
            {"expected": expected, "pilot": str(owner), "callsign": callsign, "context": context},
            update,
            access=authorize,
        )

    def _remove_from_cadre(
        self, c: Connection, viewer: GuildViewer, key: str, state: GameState, owner: int
    ) -> None:
        from girlframe.engine.m3_actor_bonds import current_ref
        from girlframe.engine.m3_missions import Mission
        from girlframe.services.m2_game import GameService
        from girlframe.services.m3_access import Access
        from girlframe.services.m3_careers import CareerService, end_in_transaction, synchronize_end

        game = GameService(self.store)
        active_sheet = str(owner) in state.sheets
        if active_sheet:
            Access(self.store).authorize(c, viewer, "playbooks")
        else:
            game.authorize(c, viewer)
        game.unpaused(c)
        try:
            CareerService(self.store)._idle(c)
        except WorkflowError as error:
            raise WorkflowError(
                "Resolve pending Plays and restore chat before removing a pilot."
            ) from error
        event = str(uuid4())
        archive = None
        if active_sheet:
            missions = t.m3["m3_missions"]
            for body in c.scalars(
                sa.select(missions.c.body_json).where(
                    missions.c.campaign_id == self.store.campaign_id,
                    missions.c.phase.in_(("active", "ending", "awaiting_consequences")),
                )
            ):
                if owner in Mission.model_validate_json(body).participants:
                    raise WorkflowError("Finish this pilot's current mission before removing them.")
            archive = str(uuid4())
            state = end_in_transaction(
                c,
                game,
                state,
                current_ref(state, owner),
                reason="retirement",
                source_event=event,
                account="The facilitator confirmed removal from the AI Pilot roster.",
                archive_id=archive,
            )
        else:
            state.order = tuple(uid for uid in state.order if uid != owner)
            state.facts.append({"kind": REMOVED_STATUS_SLOT, "pilot": str(owner)})
        game.event(
            c,
            viewer.user_id,
            key,
            "m3.activity_ai_pilot_removed",
            state,
            event_id=event,
            event_index=1,
            pilot=str(owner),
            archive_id=archive,
        )
        if archive is not None:
            synchronize_end(c, game, state.career_archives[-1])

    def dossier(self, viewer: GuildViewer, owner: int) -> dict[str, Any]:
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            plan = self.zero._latest(c)
            self.zero._group_member(c, viewer, plan)
            if owner not in self.seats(plan) or owner not in self.registered(c):
                raise WorkflowError("Choose a registered AI Pilot from this campaign plan.")
            controls = self._can_control(c, viewer, plan)
            roster = self.zero.handler._roster(c) if controls else {}
            actor = (
                GuildViewer(owner, viewer.guild_id, True, False, ai_pilot=True)
                if controls
                else viewer
            )
            snapshot = CharacterTransferService(self.store).snapshot(
                actor, "owner" if controls else "public", owner, connection=c
            )
            result = snapshot.model_dump(mode="json")
            result["members"] = {
                member: roster[int(member)]["callsign"]
                for bond in snapshot.sheet.get("bonds", ())
                if (member := bond.get("counterpart_id", "")).isdecimal() and int(member) in roster
            }
            return result

    def _approved(self, c: Connection, viewer: GuildViewer, owner: int) -> PlannedAIPilot:
        self.store.guild_member(viewer)
        self.store._membership(c, viewer)
        plan = self.zero._latest(c)
        if not self._can_control(c, viewer, plan):
            raise WorkflowError("Only the approved AI Pilot controller can open this enrollment.")
        seat = self.seats(plan).get(owner)
        if seat is None:
            raise WorkflowError("Choose an AI Pilot on the current approved campaign plan.")
        return seat

    def actor(
        self, c: Connection, viewer: GuildViewer, owner: int, *, enrolling: bool = False
    ) -> GuildViewer:
        self._approved(c, viewer, owner)
        actor = GuildViewer(owner, viewer.guild_id, True, False, ai_pilot=True)
        self.store._membership(c, actor)
        if enrolling and active(c, self.store.campaign_id, owner):
            raise WorkflowError("Starting Bond setup is closed for this active AI Pilot.")
        return actor

    def _register(
        self, c: Connection, viewer: GuildViewer, key: str, owner: int, seat: PlannedAIPilot
    ) -> dict[str, Any]:
        portrayal = seat.portrayal
        if not portrayal or not portrayal.girl_playbook or not portrayal.frame_playbook:
            raise WorkflowError("File a Girl and Frame on this AI Pilot's campaign plan first.")
        if not 1 <= len(seat.callsign) <= 32 or seat.callsign.casefold() == "recruit":
            raise WorkflowError("Give the AI Pilot a unique callsign of up to 32 characters.")
        profile = DraftInput(
            callsign=seat.callsign,
            girl_playbook=portrayal.girl_playbook,
            frame_playbook=portrayal.frame_playbook,
        )
        roster = self.zero.handler._roster(c)
        if owner in roster:
            old = roster[owner]
            if owner not in self.registered(c) or any(
                old[k] != v for k, v in profile.model_dump(exclude={"notes"}).items()
            ):
                raise WorkflowError(
                    "The registered AI Pilot's name and playbooks are already on file."
                )
            return {"registered": True, "pilot": str(owner)}
        if any(row["callsign"].casefold() == seat.callsign.casefold() for row in roster.values()):
            raise WorkflowError("Choose a callsign that no other pilot in this campaign has filed.")
        actor = GuildViewer(owner, viewer.guild_id, True, False, ai_pilot=True)
        self.store._join_member(c, owner, role=AI_PILOT_ROLE)
        saved = self.store._save_draft_in_transaction(c, actor, 0, profile)
        event = self.store._audit(
            c,
            viewer.user_id,
            key + ":registration",
            REGISTERED,
            {"pilot": str(owner), "character_id": saved["id"]},
        )
        self.store._snapshot_draft(c, owner, event)
        draft = seat.creation
        if draft is None:
            recap = girl_kit(profile.girl_playbook, 0) | frame_kit(profile.frame_playbook, 0)
            draft = CreationDraft.model_validate_json(
                json.dumps(
                    recap
                    | {
                        "girl_playbook": profile.girl_playbook,
                        "frame_playbook": profile.frame_playbook,
                    }
                )
            )
        draft = refresh_kit_descriptions(draft).model_copy(
            update={"frame_setup": frame_setup(profile.frame_playbook)}
        )
        creation = CreationService(self.store)
        creation._authorize_save(c, actor, draft, None)
        creation._save_in_transaction(c, actor, key + ":kit", 0, saved["revision"], draft)
        return {"registered": True, "pilot": str(owner)}

    def register(self, viewer: GuildViewer, key: str, owner: int) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            self._approved(c, viewer, owner)

        return self.store._write(
            viewer,
            key,
            "character.ai_pilot_enroll",
            {"pilot": str(owner)},
            lambda c: self._register(c, viewer, key, owner, self._approved(c, viewer, owner)),
            authorize=authorize,
            auto_audit=False,
        )

    def register_approved(
        self, c: Connection, viewer: GuildViewer, key: str, plan: SessionZero
    ) -> None:
        if not self._can_control(c, viewer, plan):
            return
        registered = self.registered(c)
        for owner, pilot in self.seats(plan).items():
            if pilot.creation is not None and owner not in registered:
                self._register(c, viewer, f"{key}:ai:{owner}", owner, pilot)
