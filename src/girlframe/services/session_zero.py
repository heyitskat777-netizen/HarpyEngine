"""Campaign-scoped Session Zero intake and group-only worksheet generation."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import replace
from html import escape
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE, ai_pilot_id, is_ai_pilot_id
from girlframe.engine.campaign_opening import (
    DIFFICULTY_DESCRIPTIONS,
    CampaignSeats,
    Difficulty,
    Opening,
    PlannedAIPilot,
)
from girlframe.engine.drafts import DraftInput
from girlframe.engine.handler_setup import HandlerSetup
from girlframe.engine.identity import Snowflake
from girlframe.engine.m2 import GameState
from girlframe.engine.m3_strain import SCENARIOS, StartingScenario
from girlframe.engine.session_zero import (
    MAX_GROUP,
    CharacterNotes,
    CharacterSubmission,
    HandlerProfile,
    HandlerProposalApproval,
    PlayerHandlerReference,
    SessionZero,
    SheetReference,
    StartingStatus,
)
from girlframe.services import campaign_time_history as calendar
from girlframe.services import session_zero_opening as introduction
from girlframe.services.ai_pilot_intake import AIPilotIntake
from girlframe.services.campaign_bible import current_close
from girlframe.services.campaign_difficulty import (
    bound_facilitator_record,
    historical_mission,
    opening,
)
from girlframe.services.character_direction import CharacterDirectionService
from girlframe.services.creation_review import CreationReviewService
from girlframe.services.handler_setup import HandlerService, princess_needs_ace
from girlframe.services.m2_game import GameService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer

EVENT = "campaign.session_zero_saved"
INTRO_POST = "session_zero.introductory_post"


class SessionZeroService:
    def __init__(
        self,
        store: OnboardingStore,
        *,
        group_owner: int | None = None,
        setup_organizer: int | None = None,
    ):
        self.store = store
        self.handler = HandlerService(store)
        self.reviews = CreationReviewService(store)
        self.direction = CharacterDirectionService(store)
        self.group_owner = group_owner
        self.setup_organizer = setup_organizer
        self.facilitator_handler_approval = store.managed_activity

    def _bot_setup(self, c: Connection) -> bool:
        return (
            self.setup_organizer is not None
            and self.group_owner == self.store.policy.application_id
            and self.handler.current(c)[1].handler_id == self.group_owner
        )

    def _organizes_bot_setup(
        self, c: Connection, viewer: GuildViewer, current: SessionZero
    ) -> bool:
        return self._bot_setup(c) and (
            viewer.user_id == self.setup_organizer
            or (
                current.plan_approved
                and viewer.user_id == current.facilitator
                and self._active_group(c, current)
            )
        )

    def _can_manage_group(self, c: Connection, viewer: GuildViewer) -> bool:
        if self._bot_setup(c):
            self.store.guild_member(viewer)
            self.store._membership(c, viewer)
            return self._organizes_bot_setup(c, viewer, self._latest(c))
        if viewer.is_administrator and self.store.policy.allow_guild_administrators:
            return True
        if viewer.user_id == self.group_owner:
            self.handler.authorize(c, viewer)
            return True
        return False

    def _latest(self, c: Connection) -> SessionZero:
        raw = c.scalar(
            sa.select(t.events.c.payload_json)
            .where(t.events.c.campaign_id == self.store.campaign_id, t.events.c.kind == EVENT)
            .order_by(t.events.c.seq.desc())
            .limit(1)
        )
        return SessionZero.model_validate_json(raw) if raw is not None else SessionZero()

    def _group_member(self, c: Connection, viewer: GuildViewer, current: SessionZero) -> None:
        self.store.guild_member(viewer)
        self.store._membership(c, viewer)
        if viewer.user_id not in current.members:
            raise WorkflowError("Only members of this Session Zero group can access the worksheet.")

    def _active_group(self, c: Connection, current: SessionZero) -> bool:
        return all(self.handler._member(c, person) for person in current.members)

    def _status_recommendation(
        self, c: Connection, members: tuple[Snowflake, ...]
    ) -> list[dict[str, str | int]]:
        from girlframe.engine.starting_status import recommendation

        return recommendation(
            {
                uid: (profile["callsign"], profile["girl_playbook"], profile["frame_playbook"])
                for uid, profile in self.handler._roster(c).items()
                if uid in members and profile["callsign"].casefold() != "recruit"
            }
        )

    def _starting_scenario_view(
        self, c: Connection, current: SessionZero, record: Opening | None, state: GameState
    ) -> dict[str, Any]:
        strain = state.strain
        locked = (
            record is not None
            or strain is not None
            or historical_mission(c, self.store.campaign_id)
        )
        selection = record.starting_scenario if record else None
        if not locked:
            selection = current.starting_scenario
        scenario = strain.scenario if strain else selection.scenario if selection else None
        return {
            "label": SCENARIOS[scenario].label if scenario else None,
            "selection": selection.model_dump(mode="json") if selection else None,
            "levels": selection.levels if selection else None,
            "filed": strain is not None,
            "locked": locked,
        }

    @staticmethod
    def _expect(current: SessionZero, expected: int) -> None:
        if current.revision != expected:
            raise WorkflowError(
                "STALE_SESSION_ZERO: reopen Session Zero to see the latest changes."
            )

    def _write(
        self,
        viewer: GuildViewer,
        key: str,
        operation: str,
        payload: dict[str, Any],
        update: Callable[[Connection, SessionZero], SessionZero],
        *,
        manage_group: bool = False,
        access: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            if access is not None:
                access(c)
            elif manage_group:
                self.store.guild_member(viewer)
                if not self._can_manage_group(c, viewer):
                    raise WorkflowError("Only the campaign organizer can set the group.")
            else:
                self._group_member(c, viewer, self._latest(c))

        def apply(c: Connection) -> dict[str, Any]:
            current = self._latest(c)
            result = update(c, current)
            result.revision = current.revision + 1
            receipt = self.store._audit(
                c,
                viewer.user_id,
                key,
                EVENT,
                result.model_dump(mode="json"),
                ruleset_version="session-zero-v1",
            )
            return {"revision": result.revision, "receipt": receipt}

        return self.store._write(
            viewer,
            key,
            "session_zero." + operation,
            payload,
            apply,
            authorize=authorize,
            auto_audit=False,
        )

    def set_group(
        self, viewer: GuildViewer, key: str, expected: int, members: tuple[int, ...]
    ) -> dict[str, Any]:
        members = tuple(sorted(members))

        def update(c: Connection, current: SessionZero) -> SessionZero:
            if opening(c, self.store.campaign_id) is not None:
                raise WorkflowError("The group's Session Zero is already complete.")
            if historical_mission(c, self.store.campaign_id):
                raise WorkflowError("Session Zero starts before the campaign's first mission.")
            self._expect(current, expected)
            if (
                not 2 <= len(members) <= MAX_GROUP
                or len(set(members)) != len(members)
                or any(
                    type(x) is not int or is_ai_pilot_id(x) or not self.handler._member(c, x)
                    for x in members
                )
            ):
                raise WorkflowError(
                    "Choose the distinct Handler and Pilots who joined the campaign."
                )
            if self._bot_setup(c):
                if self.setup_organizer not in members or self.group_owner in members:
                    raise WorkflowError(
                        "Include the setup organizer and human pilots. "
                        "HarpyEngine already holds the Handler seat."
                    )
            elif self.group_owner is not None and self.group_owner not in members:
                raise WorkflowError("Include the campaign's appointed Handler controller.")
            if members == current.members:
                raise WorkflowError("This group is already saved.")
            # A different audience requires fresh opt-in before sharing contributions.
            updated = SessionZero(
                members=members,
                single_intro_scene=current.single_intro_scene
                or (current.revision == 0 and self.store.managed_activity),
            )
            if self.store.managed_activity:
                intake = AIPilotIntake(self)
                registered = intake.registered(c)
                pilots = tuple(
                    seat for uid, seat in intake.seats(current).items() if uid in registered
                )
                if pilots:
                    updated.seats = CampaignSeats(
                        player_count=updated.human_players, ai_pilots=pilots
                    )
            return updated

        return self._write(
            viewer,
            key,
            "group",
            {"expected": expected, "members": list(members)},
            update,
            manage_group=True,
        )

    def propose(
        self,
        viewer: GuildViewer,
        key: str,
        expected: int,
        profile: HandlerProfile | PlayerHandlerReference,
    ) -> dict[str, Any]:
        profile = type(profile).model_validate_json(profile.model_dump_json())

        def update(c: Connection, current: SessionZero) -> SessionZero:
            if opening(c, self.store.campaign_id) is not None:
                raise WorkflowError("The group's Session Zero is already complete.")
            self._expect(current, expected)
            if profile.member not in current.members or not self._active_group(c, current):
                raise WorkflowError("Choose an active member of this Session Zero group.")
            if self.group_owner is not None and profile.member != self.group_owner:
                raise WorkflowError("Use the current campaign-bound Handler controller.")
            if profile == current.handler or (
                isinstance(profile, PlayerHandlerReference)
                and current.handler is not None
                and current.handler.member == profile.member
                and current.handler.control == "player"
            ):
                raise WorkflowError("This Handler proposal is already open for approval.")
            return current.model_copy(
                update={
                    "handler": profile,
                    "proposal": str(uuid4()),
                    "approvals": (),
                    "handler_approval": None,
                    "plan_proposal": None,
                    "plan_approvals": (),
                    "seats": None,
                    "starting_status": None,
                    "facilitator_only": current.facilitator_only
                    and current.facilitator != profile.member,
                    "submissions": {
                        uid: x
                        for uid, x in current.submissions.items()
                        if uid != str(profile.member)
                    },
                    "goals": current.goals
                    if current.handler and current.handler.member == profile.member
                    else "",
                }
            )

        return self._write(
            viewer,
            key,
            "proposal",
            {"expected": expected, "profile": profile.model_dump(mode="json")},
            update,
        )

    def _handler_facilitator(self, c: Connection) -> tuple[int, str] | None:
        # A plan is neither required nor a source of authority for this approval.
        from girlframe.services.p1_facilitator import explicit_facilitator

        explicit = explicit_facilitator(c, self.store.campaign_id)
        if explicit is not None:
            if (
                explicit.kind == "user"
                and explicit.id != self.store.policy.application_id
                and self.handler._member(c, explicit.id)
            ):
                return explicit.id, explicit.event
            return None
        bound = bound_facilitator_record(c, self.store.campaign_id)
        return bound if bound and bound[0] != self.store.policy.application_id else None

    @staticmethod
    def _approved_by(
        current: SessionZero,
        assigned: tuple[int, str] | None,
    ) -> bool:
        approval = current.handler_approval
        return bool(
            current.handler
            and current.proposal
            and approval
            and assigned
            and current.proposal == approval.proposal
            and assigned == (approval.facilitator, approval.appointment)
        )

    def _handler_approved(self, c: Connection, current: SessionZero) -> bool:
        if not self.facilitator_handler_approval:
            return current.approved
        record = opening(c, self.store.campaign_id)
        if record is not None:
            # Opening froze the original authority. Do not reopen that vote on upgrade.
            return current.handler is not None and current.handler.member == record.handler
        return self._approved_by(current, self._handler_facilitator(c))

    def _decide_as_facilitator(
        self, viewer: GuildViewer, key: str, proposal: str, approve: bool, appointment: str | None
    ) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            self.store._membership(c, viewer)
            assigned = self._handler_facilitator(c)
            if assigned is None:
                raise WorkflowError("Assign a named Facilitator before approving the Handler.")
            if viewer.user_id != assigned[0]:
                raise WorkflowError("Only the assigned Facilitator may approve the Handler.")
            if appointment != assigned[1]:
                raise WorkflowError("STALE_FACILITATOR: refresh the current Handler proposal.")
            if opening(c, self.store.campaign_id) is not None:
                raise WorkflowError("The group's Session Zero is already complete.")
            current = self._latest(c)
            if self._bot_setup(c) or current.proposal != proposal or current.handler is None:
                raise WorkflowError("STALE_PROPOSAL: review the latest Handler proposal.")
            if not self._active_group(c, current):
                raise WorkflowError("Update the group after campaign membership changes.")

        def update(c: Connection, current: SessionZero) -> SessionZero:
            assigned = self._handler_facilitator(c)
            if assigned is None:
                raise WorkflowError("Assign a named Facilitator before approving the Handler.")
            if self._approved_by(current, assigned) == approve:
                raise WorkflowError("Facilitator approval is already in that state.")
            return current.model_copy(
                update={
                    "handler_approval": HandlerProposalApproval(
                        proposal=proposal, facilitator=assigned[0], appointment=assigned[1]
                    )
                    if approve
                    else None,
                }
            )

        return self._write(
            viewer,
            key,
            "handler_facilitator_decision",
            {"proposal": proposal, "approve": approve, "appointment": appointment},
            update,
            access=authorize,
        )

    def decide(
        self,
        viewer: GuildViewer,
        key: str,
        proposal: str,
        *,
        approve: bool,
        appointment: str | None = None,
    ) -> dict[str, Any]:
        if self.facilitator_handler_approval:
            return self._decide_as_facilitator(viewer, key, proposal, approve, appointment)

        def update(c: Connection, current: SessionZero) -> SessionZero:
            if opening(c, self.store.campaign_id) is not None:
                raise WorkflowError("The group's Session Zero is already complete.")
            if current.proposal != proposal or current.handler is None:
                raise WorkflowError("STALE_PROPOSAL: review the latest Handler proposal.")
            if not self._active_group(c, current):
                raise WorkflowError("Update the group after campaign membership changes.")
            approvals = set(current.approvals)
            if (viewer.user_id in approvals) == approve:
                raise WorkflowError("Your approval is already in that state.")
            if approve:
                approvals.add(viewer.user_id)
            else:
                approvals.discard(viewer.user_id)
            return current.model_copy(update={"approvals": tuple(sorted(approvals))})

        return self._write(
            viewer, key, "decision", {"proposal": proposal, "approve": approve}, update
        )

    def appoint(
        self, viewer: GuildViewer, key: str, setup_revision: int, proposal: str, nominee: int
    ) -> dict[str, Any]:
        def check(c: Connection) -> None:
            current = self._latest(c)
            if (
                current.proposal != proposal
                or current.handler is None
                or current.handler.member != nominee
                or not self._handler_approved(c, current)
                or not self._active_group(c, current)
            ):
                raise WorkflowError(
                    "Confirm the current Facilitator-approved Handler proposal first."
                    if self.facilitator_handler_approval
                    else "Confirm the current group-approved Handler proposal first."
                )
            if self.handler.current(c)[1].handler_id is not None:
                raise WorkflowError(
                    "Use the existing Handler appointment review for a replacement."
                )
            if load_state(c, self.store.campaign_id).handler not in (None, nominee):
                raise WorkflowError("Resolve the existing canonical Handler through setup first.")

        return self.handler.appoint(viewer, key, setup_revision, nominee, apply_check=check)

    def _initial_handler_choices(self, c: Connection, owner: int) -> dict[str, Any] | None:
        current = self._latest(c)
        revision, setup = self.handler.current(c)
        game = load_state(c, self.store.campaign_id)
        if (
            opening(c, self.store.campaign_id) is not None
            or historical_mission(c, self.store.campaign_id)
            or game.handler is not None
            or game.sheets
            or game.order
            or game.career_archives
            or game.handler_persona
            or setup != HandlerSetup(handler_id=setup.handler_id)
            or current
            != SessionZero(
                revision=current.revision,
                members=current.members,
                single_intro_scene=current.single_intro_scene,
            )
        ):
            return None
        members = {
            user_id: active
            for user_id, active in c.execute(
                sa.select(t.members.c.user_id, t.members.c.active).where(
                    t.members.c.campaign_id == self.store.campaign_id
                )
            )
        }
        bot = str(self.store.policy.application_id)
        options = (
            [bot]
            if members.get(bot) is not False and (not current.members or owner in current.members)
            else []
        )
        options.extend(
            user
            for user, active in members.items()
            if (active and user != bot and (not current.members or int(user) in current.members))
        )
        return {
            "revision": revision,
            "current": str(setup.handler_id) if setup.handler_id else None,
            "options": options,
        }

    def initial_handler_choices(self, viewer: GuildViewer, owner: int) -> dict[str, Any] | None:
        if viewer.user_id != owner:
            return None
        self.store.guild_member(viewer)
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            self.store._membership(c, viewer)
            return self._initial_handler_choices(c, owner)

    def select_initial_handler(
        self, viewer: GuildViewer, key: str, expected: int, member: int, *, owner: int
    ) -> dict[str, Any]:
        if viewer.user_id != owner:
            raise WorkflowError("Only the campaign owner can set its initial Handler.")

        def check(c: Connection) -> None:
            self.store._membership(c, viewer)
            choices = self._initial_handler_choices(c, owner)
            if choices is None:
                raise WorkflowError(
                    "Handler changes require review once campaign setup or play is underway."
                )
            if str(member) not in choices["options"]:
                raise WorkflowError("Choose an eligible member of this campaign or HarpyEngine.")
            if member == self.store.policy.application_id:
                self.store._join_member(c, member)

        return self.handler.appoint(
            replace(viewer, is_administrator=True), key, expected, member, apply_check=check
        )

    def _ready_handler(self, c: Connection, current: SessionZero) -> int | None:
        if self._bot_setup(c):
            if (
                current.members
                and self._active_group(c, current)
                and load_state(c, self.store.campaign_id).handler == self.group_owner
            ):
                return self.group_owner
            return None
        if (
            self._handler_approved(c, current)
            and current.handler
            and self._active_group(c, current)
            and self.handler.current(c)[1].handler_id == current.handler.member
        ):
            return current.handler.member
        return None

    def _opening_operator(self, c: Connection, current: SessionZero) -> int | None:
        handler = self._ready_handler(c, current)
        if handler is not None and self._bot_setup(c):
            return current.facilitator if current.plan_approved else None
        return handler

    def _draft_character_id(self, c: Connection, owner: int) -> str | None:
        identity = c.scalar(
            sa.select(t.characters.c.id).where(
                t.characters.c.campaign_id == self.store.campaign_id,
                t.characters.c.user_id == str(owner),
            )
        )
        return str(identity) if identity is not None else None

    def _sheet(self, c: Connection, game: GameState, owner: int) -> SheetReference:
        active = game.sheets.get(str(owner))
        if active is not None:
            return SheetReference(
                kind="active",
                version=hashlib.sha256(active.model_dump_json().encode()).hexdigest(),
                character=active.character_id or active.source_fingerprint,
                callsign=active.callsign,
                girl=active.girl,
                frame=active.frame,
            )
        # The private review is read only for freshness. Its body never enters Session Zero.
        review = self.reviews._current_for_owner(c, owner)
        if not review.saved_current or not review.sheet.ready_for_rules_review:
            raise WorkflowError("Finish and save your current /character review before attaching.")
        character = self._draft_character_id(c, owner)
        if character is None:
            raise WorkflowError("Save your character before attaching its review.")
        return SheetReference(
            kind="saved_review",
            version=review.fingerprint,
            character=character,
            callsign=review.sheet.activation_callsign,
            girl=review.sheet.creation.girl_playbook,
            frame=review.sheet.creation.frame_playbook,
        )

    def _pilot(self, c: Connection, current: SessionZero, viewer: GuildViewer) -> None:
        if self._ready_handler(c, current) is None or viewer.user_id not in current.pilots:
            raise WorkflowError("Approve and appoint the Handler before attaching Pilot sheets.")

    def _plan_permissions(
        self,
        c: Connection,
        viewer: GuildViewer,
        current: SessionZero,
        *,
        bot_setup: bool,
        ready: int | None,
    ) -> tuple[bool, bool]:
        if viewer.user_id not in current.members or not self._active_group(c, current):
            return False, False
        manage_settings = (
            self._organizes_bot_setup(c, viewer, current) if bot_setup else ready == viewer.user_id
        )
        draft = manage_settings or (
            self.store.managed_activity
            and (bot_setup or ready is not None)
            and not historical_mission(c, self.store.campaign_id)
        )
        return draft, manage_settings

    def _plan_approvers(self, current: SessionZero) -> tuple[Snowflake, ...]:
        if self.store.managed_activity and current.facilitator is None:
            return ()
        return current.plan_approvers

    def _can_file_ai_pilot(self, c: Connection, viewer: GuildViewer, current: SessionZero) -> bool:
        return (
            self.store.managed_activity
            and not viewer.ai_pilot
            and viewer.user_id != self.store.policy.application_id
            and bool(current.members)
            and self._active_group(c, current)
            and not historical_mission(c, self.store.campaign_id)
        )

    def file_ai_pilot_draft(
        self, viewer: GuildViewer, key: str, expected: int, pilot: PlannedAIPilot
    ) -> dict[str, Any]:
        def update(c: Connection, current: SessionZero) -> SessionZero:
            if (
                not self._can_file_ai_pilot(c, viewer, current)
                or opening(c, self.store.campaign_id) is not None
            ):
                raise WorkflowError(
                    "AI Pilot drafts require an open Session Zero and a saved group."
                )
            self._expect(current, expected)
            if pilot.controller_id is not None:
                raise WorkflowError("Assign an AI Pilot controller through the campaign plan.")
            book = pilot.portrayal
            if book is None or not book.girl_playbook or not book.frame_playbook:
                raise WorkflowError("Choose a Girl and Frame for the AI Pilot.")
            if not 1 <= len(pilot.callsign) <= 32 or pilot.callsign.casefold() == "recruit":
                raise WorkflowError("Give the AI Pilot a unique callsign of up to 32 characters.")
            profile = DraftInput(
                callsign=pilot.callsign,
                girl_playbook=book.girl_playbook,
                frame_playbook=book.frame_playbook,
            )
            roster = self.handler._roster(c)
            existing = current.seats.ai_pilots if current.seats else ()
            names = {seat.callsign.casefold() for seat in existing}
            names.update(row["callsign"].casefold() for row in roster.values())
            if profile.callsign.casefold() in names:
                raise WorkflowError("That callsign is already on file in this campaign.")
            if ai_pilot_id(self.store.campaign_id, profile.callsign) in AIPilotIntake(self).removed(
                c
            ):
                raise WorkflowError("Choose a different callsign. That AI Pilot file was retired.")
            if len(existing) >= MAX_GROUP:
                raise WorkflowError(f"The campaign plan can hold up to {MAX_GROUP} AI Pilots.")
            current.seats = CampaignSeats(
                player_count=current.seats.player_count if current.seats else current.human_players,
                ai_pilots=(*existing, pilot),
            )
            if current.plan_proposal:
                current.plan_proposal = str(uuid4())
                current.plan_approvals = ()
            return current

        return self._write(
            viewer,
            key,
            "ai_pilot_draft",
            {"expected": expected, "pilot": pilot.model_dump(mode="json")},
            update,
            access=lambda c: self.store._membership(c, viewer),
        )

    def attach(self, viewer: GuildViewer, key: str, expected: int) -> dict[str, Any]:
        def update(c: Connection, current: SessionZero) -> SessionZero:
            self._expect(current, expected)
            self._pilot(c, current, viewer)
            sheet = self._sheet(c, load_state(c, self.store.campaign_id), viewer.user_id)
            previous = current.submissions.get(str(viewer.user_id))
            if previous and previous.sheet == sheet:
                raise WorkflowError("Your current character sheet is already attached.")
            notes = (
                previous.notes
                if previous and previous.sheet.character == sheet.character
                else CharacterNotes()
            )
            current.submissions[str(viewer.user_id)] = CharacterSubmission(sheet=sheet, notes=notes)
            return current

        return self._write(viewer, key, "attach", {"expected": expected}, update)

    def notes(
        self, viewer: GuildViewer, key: str, expected: int, notes: CharacterNotes
    ) -> dict[str, Any]:
        includes_relationships = "relationships" in notes.model_fields_set
        notes = CharacterNotes.model_validate_json(notes.model_dump_json())
        payload = notes.model_dump(mode="json")
        if includes_relationships:
            payload["relationships"] = notes.relationships

        def update(c: Connection, current: SessionZero) -> SessionZero:
            self._expect(current, expected)
            self._pilot(c, current, viewer)
            submission = current.submissions.get(str(viewer.user_id))
            sheet = self._sheet(c, load_state(c, self.store.campaign_id), viewer.user_id)
            if submission is None or submission.sheet != sheet:
                raise WorkflowError("Attach your current character sheet before adding input.")
            if sheet.kind == "active" and self.direction.stored(
                c, str(viewer.user_id), sheet.character
            ):
                raise WorkflowError("Edit the current Character Direction from Pilot Profile.")
            submission.notes = (
                notes
                if includes_relationships
                else notes.model_copy(update={"relationships": submission.notes.relationships})
            )
            return current

        return self._write(
            viewer,
            key,
            "notes",
            {"expected": expected, "notes": payload},
            update,
        )

    def goals(
        self,
        viewer: GuildViewer,
        key: str,
        expected: int,
        goals: str,
        difficulty: Difficulty | None = None,
        seats: CampaignSeats | None = None,
        *,
        facilitator: Snowflake | None = None,
        facilitator_only: bool = False,
        starting_status: StartingStatus | None = None,
        starting_scenario: StartingScenario | None = None,
    ) -> dict[str, Any]:
        if len(goals.strip()) > 800:
            raise WorkflowError("Use at most 800 characters for the short-term goals.")

        def update(c: Connection, current: SessionZero) -> SessionZero:
            self._expect(current, expected)
            if opening(c, self.store.campaign_id) is not None:
                raise WorkflowError("The group's Session Zero is already complete.")
            bot_setup = self._bot_setup(c)
            ready = None if bot_setup else self._ready_handler(c, current)
            can_draft, manage_settings = self._plan_permissions(
                c, viewer, current, bot_setup=bot_setup, ready=ready
            )
            if not can_draft:
                raise WorkflowError("Campaign planning needs the active group and a ready Handler.")
            if not manage_settings and (facilitator is not None or seats is not None):
                raise WorkflowError(
                    "The setup organizer or Handler files facilitator and AI Pilot assignments."
                )
            if bot_setup and not self.store.managed_activity and facilitator is None:
                raise WorkflowError("Nominate a facilitator from the group.")
            if facilitator is not None:
                if (
                    type(facilitator) is not int
                    or facilitator not in current.members
                    or not self.handler._member(c, facilitator)
                    or (
                        self.store.managed_activity
                        and facilitator == self.store.policy.application_id
                    )
                ):
                    raise WorkflowError("Choose an active member of this Session Zero group.")
                if facilitator_only and facilitator == ready and not bot_setup:
                    raise WorkflowError("Choose a separate member for a facilitator-only seat.")
                current.facilitator = facilitator
                current.facilitator_only = facilitator_only
            elif self.store.managed_activity and current.facilitator is None:
                assigned = self._handler_facilitator(c)
                if assigned and assigned[0] in current.members:
                    current.facilitator = assigned[0]
            if not current.pilots:
                raise WorkflowError("Keep at least one Pilot in the group.")
            state = load_state(c, self.store.campaign_id)
            if starting_scenario is not None:
                if state.strain is not None or historical_mission(c, self.store.campaign_id):
                    raise WorkflowError(
                        "Starting Strain can only be selected before the campaign begins."
                    )
                current.starting_scenario = starting_scenario
            status_locked = bool(state.order)
            proposed_seats = seats if seats is not None else current.seats
            if proposed_seats is not None and (
                proposed_seats.player_count != current.human_players
            ):
                raise WorkflowError("Match the human player count to the Pilot and Handler seats.")
            if seats is not None and self.store.managed_activity:
                if any(
                    pilot.controller_id
                    and (
                        (controller := int(pilot.controller_id)) not in current.members
                        or controller == self.store.policy.application_id
                        or is_ai_pilot_id(controller)
                    )
                    for pilot in seats.ai_pilots
                ):
                    raise WorkflowError("Choose a human controller from the Session Zero group.")
                intake = AIPilotIntake(self)
                filed = intake.registered(c).intersection(intake.seats(current))
                new = intake.seats(current.model_copy(update={"seats": seats}))
                if intake.removed(c).intersection(new):
                    raise WorkflowError("Choose a different callsign for any retired AI Pilot.")
                if not filed <= new.keys():
                    raise WorkflowError("Keep the registered AI Pilots on the campaign plan.")
                for owner in filed:
                    old = intake.seats(current)[owner].portrayal
                    proposed = new[owner].portrayal
                    if (
                        old
                        and proposed
                        and (old.girl_playbook, old.frame_playbook)
                        == (proposed.girl_playbook, proposed.frame_playbook)
                    ):
                        continue
                    raise WorkflowError("Keep the registered AI Pilot's filed Girl and Frame.")
            ranking_group = self._ranked_pilots(c, current)
            if starting_status is not None:
                if status_locked:
                    raise WorkflowError("Starting Status was filed when the first pilot activated.")
                current.starting_status = starting_status
            if (status := current.starting_status) is not None and not status_locked:
                ranked = self._status_recommendation(c, ranking_group)
                order_hint = dict.fromkeys(
                    [*(int(item["owner"]) for item in ranked), *ranking_group]
                )
                current.starting_status = status.model_copy(
                    update={
                        "wings": tuple(
                            uid for uid in order_hint if uid not in (status.ace, status.dog)
                        )
                    }
                )
            order = current.starting_order
            if order and (
                len(order) != len(set(order))
                or not set(current.pilots) <= set(order) <= set(ranking_group)
            ):
                raise WorkflowError("Choose distinct Ace and Dog pilots from the Cadre.")
            if order:
                roster = self.handler._roster(c)
                setup = self.handler.current(c)[1]
                princesses = [
                    uid for uid in order if princess_needs_ace(setup, uid, roster.get(uid))
                ]
                if princesses and princesses != [order[0]]:
                    raise WorkflowError(
                        "Princess must start as Ace. Resolve competing Princesses first."
                    )
            current.goals = goals.strip()
            current.difficulty = difficulty if difficulty is not None else current.difficulty
            current.plan_proposal = str(uuid4()) if current.goals else None
            current.plan_approvals = ()
            if seats is not None:
                current.seats = seats
            return current

        return self._write(
            viewer,
            key,
            "goals",
            {"expected": expected, "goals": goals}
            | ({"difficulty": difficulty} if difficulty is not None else {})
            | ({"seats": seats.model_dump(mode="json")} if seats is not None else {})
            | (
                {"starting_status": starting_status.model_dump(mode="json")}
                if starting_status is not None
                else {}
            )
            | (
                {"starting_scenario": starting_scenario.model_dump(mode="json")}
                if starting_scenario is not None
                else {}
            )
            | (
                {"facilitator": facilitator, "facilitator_only": facilitator_only}
                if facilitator is not None
                else {}
            ),
            update,
        )

    def _registered_ai_pilots(self, c: Connection, plan: SessionZero) -> set[int]:
        if not self.store.managed_activity:
            return set()
        intake = AIPilotIntake(self)
        return intake.registered(c).intersection(intake.seats(plan))

    def _ranked_pilots(self, c: Connection, plan: SessionZero) -> tuple[int, ...]:
        return (*plan.pilots, *sorted(self._registered_ai_pilots(c, plan)))

    def _ai_sheets_ready(self, c: Connection, plan: SessionZero, state: GameState) -> bool:
        return all(str(owner) in state.sheets for owner in self._registered_ai_pilots(c, plan))

    def enrollment_order(
        self, c: Connection, roster: dict[int, dict[str, Any]]
    ) -> tuple[Snowflake, ...] | None:
        """Use the approved Session Zero order for first activation when one was filed."""
        current = self._latest(c)
        order = current.starting_order
        if not order:
            return None
        eligible = set(self._ranked_pilots(c, current))
        if (
            not current.plan_approved
            or not self._active_group(c, current)
            or len(order) != len(set(order))
            or not set(current.pilots) <= set(order) <= eligible
            or any(
                uid not in roster or roster[uid]["callsign"].casefold() == "recruit"
                for uid in order
            )
        ):
            return ()
        order = (*order[:-1], *sorted(eligible - set(order)), order[-1])
        if any(uid not in roster for uid in order):
            return ()
        setup = self.handler.current(c)[1]
        princesses = [uid for uid in order if princess_needs_ace(setup, uid, roster[uid])]
        return order if not princesses or princesses == [order[0]] else ()

    def decide_plan(
        self, viewer: GuildViewer, key: str, proposal: str, *, approve: bool
    ) -> dict[str, Any]:
        def authorize(c: Connection) -> None:
            current = self._latest(c)
            self._group_member(c, viewer, current)
            if viewer.user_id not in self._plan_approvers(current):
                raise WorkflowError(
                    "Only the nominated facilitator may approve this campaign plan."
                )

        def update(c: Connection, current: SessionZero) -> SessionZero:
            if opening(c, self.store.campaign_id) is not None:
                raise WorkflowError("The group's Session Zero is already complete.")
            if (
                not proposal
                or current.plan_proposal != proposal
                or not (
                    self._active_group(c, current)
                    if self._bot_setup(c)
                    else self._ready_handler(c, current) is not None
                )
            ):
                raise WorkflowError("STALE_PLAN: review the group's current goals and difficulty.")
            approvals = set(current.plan_approvals)
            if (viewer.user_id in approvals) == approve:
                raise WorkflowError("Your plan approval is already in that state.")
            if approve:
                approvals.add(viewer.user_id)
            else:
                approvals.discard(viewer.user_id)
            current.plan_approvals = tuple(sorted(approvals))
            if approve and self.store.managed_activity and current.plan_approved:
                AIPilotIntake(self).register_approved(c, viewer, key, current)
            return current

        return self._write(
            viewer,
            key,
            "plan_decision",
            {"proposal": proposal, "approve": approve},
            update,
            access=authorize,
        )

    def require_introduction_ready(
        self, c: Connection, viewer: GuildViewer, current: SessionZero
    ) -> None:
        self._group_member(c, viewer, current)
        if self._opening_operator(c, current) != viewer.user_id:
            if self._bot_setup(c):
                raise WorkflowError("Only the approved facilitator can open the introduction.")
            raise WorkflowError("The approved and appointed Handler opens the introduction.")
        if not current.plan_approved:
            raise WorkflowError("The current goals and difficulty still need approval.")
        if any(status != "attached" for status in self._submissions(c, current).values()):
            raise WorkflowError("Every Pilot must attach a current character sheet first.")
        if not self._ai_sheets_ready(c, current, load_state(c, self.store.campaign_id)):
            raise WorkflowError("Finish the registered AI Pilots' activation reviews first.")

    def complete(
        self,
        viewer: GuildViewer,
        key: str,
        expected: int,
        channel: int,
        account: str,
        days: int | None = introduction.DEFAULT_ROLEPLAY_DAYS,
        *,
        reuse_empty: bool = False,
        location: str | None = None,
        verify_draft: Callable[[Connection, SessionZero], None] | None = None,
    ) -> dict[str, Any]:
        def update(c: Connection, current: SessionZero) -> SessionZero:
            self._expect(current, expected)
            self.require_introduction_ready(c, viewer, current)
            if verify_draft is not None:
                verify_draft(c, current)
            introduction.launch(
                c,
                self.store,
                viewer,
                key,
                current,
                channel,
                account,
                days,
                reuse_empty=reuse_empty,
                handler=self._ready_handler(c, current),
                location=location,
            )
            return current

        return self._write(
            viewer,
            key,
            "complete",
            {"expected": expected, "channel": channel, "introduction": account, "days": days}
            | ({"reuse_empty": True} if reuse_empty else {})
            | ({"location": location} if location else {}),
            update,
        )

    def advance_opening(
        self,
        viewer: GuildViewer,
        key: str,
        expected_anchor: str,
        *,
        proposal: str | None = None,
        verify_day: Callable[[Connection, Opening], None] | None = None,
    ) -> dict[str, Any]:
        def access(c: Connection) -> None:
            current = self._latest(c)
            self._group_member(c, viewer, current)
            if self._opening_operator(c, current) != viewer.user_id:
                if self._bot_setup(c):
                    raise WorkflowError(
                        "Only the approved facilitator advances an introductory day."
                    )
                raise WorkflowError("Only the appointed Handler advances an introductory day.")

        def operation(c: Connection) -> dict[str, Any]:
            record = opening(c, self.store.campaign_id)
            if record is None or record.handler != self._ready_handler(c, self._latest(c)):
                raise WorkflowError("Open the group's introduction first.")
            if verify_day is not None:
                verify_day(c, record)
            return introduction.advance(c, self.store, viewer, key, expected_anchor, record)

        return self.store._write(
            viewer,
            key,
            "session_zero.advance_opening",
            {"anchor": expected_anchor} | ({"proposal": proposal} if proposal else {}),
            operation,
            authorize=access,
            auto_audit=False,
        )

    def post_intro(
        self, viewer: GuildViewer, key: str, expected_anchor: str, text: str
    ) -> dict[str, Any]:
        text = text.strip()
        if not text or len(text) > 1200:
            raise WorkflowError("Write 1–1200 characters of introductory roleplay.")

        def authorize(c: Connection) -> None:
            self._group_member(c, viewer, self._latest(c))
            record = opening(c, self.store.campaign_id)
            if record is None or viewer.user_id not in record.audience:
                raise WorkflowError("This introduction is private to its approved group.")
            if record.facilitator_only and viewer.user_id == record.facilitator:
                raise WorkflowError("Only the cast can post introductory roleplay.")

        def operation(c: Connection) -> dict[str, Any]:
            GameService(self.store).unpaused(c)
            record = opening(c, self.store.campaign_id)
            anchor = calendar.anchor(c, self.store.campaign_id)
            if record is None or anchor is None or anchor[0] != expected_anchor:
                raise WorkflowError("STALE_INTRODUCTION: refresh the current introductory day.")
            day = anchor[1].position.day
            if record.single_intro_scene:
                raise WorkflowError("Post in the filed introductory scene.")
            if day >= record.first_mission_day:
                raise WorkflowError("The introduction has ended. Continue in the mission scene.")
            member = str(viewer.user_id)
            current = self._latest(c)
            attached = current.submissions.get(member)
            if record.handler == viewer.user_id:
                if isinstance(current.handler, HandlerProfile):
                    label = current.handler.name
                else:
                    sheet = HandlerCreationService(self.store).sheet_reference(c, viewer.user_id)
                    label = sheet.get("name", "Handler")
            else:
                label = attached.sheet.callsign if attached else "Pilot"
            receipt = self.store._audit(
                c,
                viewer.user_id,
                key,
                INTRO_POST,
                {"scene": record.scene, "day": day, "author": label, "text": text},
                ruleset_version="session-zero-v1",
            )
            return {"receipt": receipt, "day": day}

        return self.store._write(
            viewer,
            key,
            INTRO_POST,
            {"anchor": expected_anchor, "text": text},
            operation,
            authorize=authorize,
            auto_audit=False,
        )

    def _intro_posts(self, c: Connection, record: Opening) -> list[dict[str, Any]]:
        rows = c.execute(
            calendar.query(self.store.campaign_id, INTRO_POST)
            .with_only_columns(t.events.c.id, t.events.c.payload_json)
            .where(sa.func.json_extract(t.events.c.payload_json, "$.scene") == record.scene)
            .order_by(t.events.c.seq.desc())
            .limit(50)
        )
        return [{"id": row.id, **json.loads(row.payload_json)} for row in reversed(list(rows))]

    def _submissions(
        self, c: Connection, current: SessionZero, *, game: GameState | None = None
    ) -> dict[int, str]:
        if game is None:
            game = load_state(c, self.store.campaign_id)
        statuses = {}
        for uid in current.pilots:
            submission = current.submissions.get(str(uid))
            if submission is None:
                statuses[uid] = "missing"
                continue
            try:
                sheet = self._sheet(c, game, uid)
            except WorkflowError:
                statuses[uid] = "refresh"
            else:
                statuses[uid] = "attached" if sheet == submission.sheet else "refresh"
        return statuses

    def _input_status(self, c: Connection, current: SessionZero, game: GameState) -> dict[str, str]:
        statuses = {}
        for uid in current.pilots:
            owner = str(uid)
            statuses[owner] = "pending"
            active = game.sheets.get(owner)
            if active and active.character_id:
                direction = self.direction.stored(c, owner, active.character_id)
                if direction is not None:
                    if direction.notes.filed:
                        statuses[owner] = "filed"
                    continue
            submission = current.submissions.get(owner)
            if submission is None or not submission.notes.filed:
                continue
            character = (
                active.character_id or active.source_fingerprint
                if active is not None
                else self._draft_character_id(c, uid)
            )
            if submission.sheet.character == character:
                statuses[owner] = "filed"
        return statuses

    def _profile_view(
        self,
        c: Connection,
        profile: HandlerProfile | PlayerHandlerReference | None,
        *,
        use_player_sheet: bool,
    ) -> dict[str, Any] | None:
        if profile is None:
            return None
        if isinstance(profile, PlayerHandlerReference) or (
            use_player_sheet and profile.control == "player"
        ):
            return {
                **PlayerHandlerReference(member=profile.member).model_dump(),
                "sheet": HandlerCreationService(self.store).sheet_reference(c, profile.member),
            }
        return profile.model_dump()

    def view(
        self, viewer: GuildViewer, *, include_campaign_summary: bool = False
    ) -> dict[str, Any]:
        self.store.guild_member(viewer)
        admin = viewer.is_administrator and self.store.policy.allow_guild_administrators
        shared_summary = self.store.managed_activity and include_campaign_summary
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            current = self._latest(c)
            group = viewer.user_id in current.members
            manage_group = self._can_manage_group(c, viewer)
            bot_setup = self._bot_setup(c)
            record = opening(c, self.store.campaign_id)
            assigned = (
                self._handler_facilitator(c)
                if self.facilitator_handler_approval and not bot_setup and record is None
                else None
            )
            can_review = assigned is not None and viewer.user_id == assigned[0]
            if group or not (manage_group or can_review or shared_summary):
                self._group_member(c, viewer, current)
            elif can_review or shared_summary:
                self.store._membership(c, viewer)
            setup_revision, setup = self.handler.current(c)
            ready = self._ready_handler(c, current)
            proposal = current.handler
            approved = self._handler_approved(c, current)
            result: dict[str, Any] = {
                "revision": current.revision,
                "members": current.members,
                "admin": admin,
                "in_group": group,
                "proposal": current.proposal,
                "nominee": proposal.member if proposal else None,
                "approvals": len(current.approvals),
                "approved": approved,
                "own_approval": viewer.user_id in current.approvals,
                "handler_ready": ready,
                "appointed": setup.handler_id,
                "setup_revision": setup_revision,
                "can_set_group": manage_group
                and record is None
                and not historical_mission(c, self.store.campaign_id),
                "can_appoint": admin
                and approved
                and setup.handler_id is None
                and self._active_group(c, current),
            }
            if self.facilitator_handler_approval and not bot_setup:
                can_decide = (
                    can_review
                    and proposal is not None
                    and current.proposal is not None
                    and self._active_group(c, current)
                )
                result["handler_review"] = {
                    "status": "approved" if approved else "awaiting" if assigned else "unassigned",
                    "can_decide": can_decide,
                    "appointment": assigned[1] if assigned is not None and can_decide else None,
                }
                result.pop("approvals")
                result.pop("own_approval")
                if can_review and not group and proposal is not None:
                    # The designated reviewer gets the proposal, never the group worksheet.
                    result["profile"] = self._profile_view(
                        c, proposal, use_player_sheet=include_campaign_summary
                    )
            if result["can_set_group"]:
                available = c.scalars(
                    sa.select(t.members.c.user_id).where(
                        t.members.c.campaign_id == self.store.campaign_id,
                        t.members.c.active.is_(True),
                        t.members.c.role != AI_PILOT_ROLE,
                    )
                )
                result["group_options"] = tuple(
                    sorted(
                        int(user)
                        for user in available
                        if not bot_setup or int(user) != self.group_owner
                    )
                )
            if self.store.managed_activity:
                result["shared_campaign_setup"] = True
                result["can_file_ai_pilot"] = record is None and self._can_file_ai_pilot(
                    c, viewer, current
                )
            can_edit_plan, manage_settings = (
                self._plan_permissions(c, viewer, current, bot_setup=bot_setup, ready=ready)
                if record is None
                else (False, False)
            )
            result.update(can_edit_plan=can_edit_plan, can_manage_plan_settings=manage_settings)
            if bot_setup:
                result.update(
                    bot_managed=True,
                    required_group_member=str(self.setup_organizer),
                )
            campaign = load_state(c, self.store.campaign_id) if shared_summary or group else None
            submissions = (
                self._submissions(c, current, game=campaign)
                if campaign is not None and ready is not None
                else {}
            )
            anchor = (
                calendar.anchor(c, self.store.campaign_id)
                if record and campaign is not None
                else None
            )
            if shared_summary and campaign is not None:
                registered_ai = self._registered_ai_pilots(c, current)
                can_attach_sheet = False
                if ready is not None and viewer.user_id in current.pilots and record is None:
                    can_attach_sheet = submissions.get(viewer.user_id) == "attached"
                    if not can_attach_sheet:
                        try:
                            self._sheet(c, campaign, viewer.user_id)
                        except WorkflowError:
                            pass
                        else:
                            can_attach_sheet = True
                result["setup_progress"] = {
                    "group_filed": ready is not None
                    or bool(current.members and self._active_group(c, current)),
                    "handler_ready": ready is not None,
                    "plan": "approved"
                    if current.plan_approved
                    else "filed"
                    if current.plan_proposal
                    else "unfiled",
                    "pilot_sheets": {
                        "required": len(current.pilots),
                        "attached": sum(status == "attached" for status in submissions.values()),
                    },
                    "ai_sheets": {
                        "registered": len(registered_ai),
                        "active": sum(str(owner) in campaign.sheets for owner in registered_ai),
                    },
                    "introduction": (
                        "complete"
                        if record
                        and (
                            current_close(c, self.store.campaign_id, record)
                            if record.single_intro_scene
                            else anchor and anchor[1].position.day >= record.first_mission_day
                        )
                        else "open"
                        if record
                        else "unopened"
                    ),
                    "can_attach_sheet": can_attach_sheet,
                }
            if (
                shared_summary
                and campaign is not None
                and not viewer.ai_pilot
                and viewer.user_id != self.store.policy.application_id
            ):
                status = self.handler.enrollment_status(
                    c, setup_revision, setup, campaign, has_plan_order=bool(current.starting_order)
                )
                if status is not None:
                    result["enrollment_status"] = status
            if shared_summary and not group:
                assert campaign is not None
                result.update(
                    goals=current.goals if current.plan_proposal else "",
                    difficulty=current.difficulty,
                    difficulty_options=DIFFICULTY_DESCRIPTIONS,
                    player_count=current.human_players,
                    facilitator=current.facilitator,
                    facilitator_only=current.facilitator_only,
                    plan_proposal=current.plan_proposal,
                    plan_approved=current.plan_approved,
                    starting_scenario=self._starting_scenario_view(c, current, record, campaign),
                )
            if group:
                assert campaign is not None
                own = current.submissions.get(str(viewer.user_id))
                active = campaign.sheets.get(str(viewer.user_id))
                direction = (
                    self.direction.stored(c, str(viewer.user_id), active.character_id)
                    if active and active.character_id
                    else None
                )
                ranked = self._status_recommendation(
                    c,
                    (
                        *current.members,
                        *(
                            uid
                            for uid in self._ranked_pilots(c, current)
                            if uid not in current.members
                        ),
                    ),
                )
                status_profiles = {item["owner"]: item["callsign"] for item in ranked}
                approvers = self._plan_approvers(current)
                result.update(
                    profile=self._profile_view(
                        c, proposal, use_player_sheet=include_campaign_summary
                    ),
                    sheets=submissions,
                    input_status=self._input_status(c, current, campaign),
                    own_notes=direction.notes.model_dump()
                    if direction
                    else own.notes.model_dump()
                    if own
                    else {},
                    direction_on_profile=active is not None,
                    goals=current.goals,
                    difficulty=current.difficulty,
                    difficulty_options=DIFFICULTY_DESCRIPTIONS,
                    player_count=current.human_players,
                    facilitator=current.facilitator,
                    facilitator_only=current.facilitator_only,
                    is_pilot=viewer.user_id in current.pilots,
                    seats=(
                        current.seats
                        if manage_settings or viewer.user_id == ready
                        else current.seats.without_starting_kits()
                    ).model_dump(mode="json")
                    if current.seats
                    else None,
                    plan_proposal=current.plan_proposal,
                    plan_approvals=len(set(approvers).intersection(current.plan_approvals)),
                    plan_approval_required=1 if self.store.managed_activity else len(approvers),
                    can_approve_plan=record is None
                    and current.plan_proposal is not None
                    and (bot_setup or ready is not None)
                    and self._active_group(c, current)
                    and viewer.user_id in approvers,
                    plan_approved=current.plan_approved,
                    starting_status=(
                        {
                            "ace": str(current.starting_status.ace),
                            "dog": str(current.starting_status.dog),
                        }
                        if current.starting_status
                        else None
                    ),
                    starting_wings=[str(uid) for uid in current.starting_order[1:-1]],
                    status_locked=bool(campaign.order),
                    starting_scenario=self._starting_scenario_view(c, current, record, campaign),
                    status_names=status_profiles,
                    status_recommendation=ranked,
                    own_plan_approval=viewer.user_id in current.plan_approvals,
                    opening=record.model_dump(mode="json", exclude={"audience"})
                    if record
                    else None,
                    opening_day=anchor[1].position.day if anchor else None,
                    opening_anchor=anchor[0] if anchor else None,
                    single_intro_scene=record.single_intro_scene
                    if record
                    else current.single_intro_scene,
                    can_open_introduction=record is None
                    and current.plan_approved
                    and viewer.user_id == self._opening_operator(c, current)
                    and bool(submissions)
                    and all(value == "attached" for value in submissions.values())
                    and self._ai_sheets_ready(c, current, campaign),
                    can_advance_introduction=record is not None
                    and anchor is not None
                    and not record.single_intro_scene
                    and anchor[1].position.day < record.first_mission_day
                    and viewer.user_id == self._opening_operator(c, current),
                    opening_posts=self._intro_posts(c, record)
                    if record and viewer.user_id in record.audience
                    else [],
                    can_generate=bool(submissions)
                    and all(x == "attached" for x in submissions.values()),
                )
                if self.store.managed_activity and current.seats and current.seats.ai_pilots:
                    result["ai_enrollment"] = AIPilotIntake(self).view(c, viewer, current, campaign)
            return result

    def _worksheet_snapshot(
        self, viewer: GuildViewer, expected: int
    ) -> tuple[SessionZero, Opening | None, dict[str, str] | None]:
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            current = self._latest(c)
            self._group_member(c, viewer, current)
            self._expect(current, expected)
            if self._ready_handler(c, current) is None:
                raise WorkflowError("Approve and appoint the group's Handler before generating.")
            statuses = self._submissions(c, current)
            if not statuses or any(x != "attached" for x in statuses.values()):
                raise WorkflowError("Every listed Pilot must attach their current character sheet.")
            for owner, submission in current.submissions.items():
                if submission.sheet.kind == "active":
                    direction = self.direction.stored(c, owner, submission.sheet.character)
                    if direction is not None:
                        submission.notes = direction.notes
            sheet = (
                HandlerCreationService(self.store).sheet_reference(c, current.handler.member)
                if isinstance(current.handler, PlayerHandlerReference)
                else None
            )
            return current, opening(c, self.store.campaign_id), sheet

    def generate(self, viewer: GuildViewer, expected: int) -> str:
        current, record, sheet = self._worksheet_snapshot(viewer, expected)
        return _worksheet(current, current.handler, record, player_sheet=sheet)

    def activity_worksheet(self, viewer: GuildViewer, expected: int) -> dict[str, Any]:
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            return self.worksheet(c, viewer, expected)

    def worksheet(self, c: Connection, viewer: GuildViewer, expected: int) -> dict[str, Any]:
        current = self._latest(c)
        self._group_member(c, viewer, current)
        self._expect(current, expected)
        state = load_state(c, self.store.campaign_id)
        roster = self.handler._roster(c)
        statuses = self._submissions(c, current) if self._ready_handler(c, current) else {}
        record = opening(c, self.store.campaign_id)
        filed = self._input_status(c, current, state) if record else {}
        pilots = []
        for uid in current.pilots:
            owner = str(uid)
            if not self.handler._member(c, uid):
                continue
            submission = (
                current.submissions.get(owner)
                if statuses.get(uid) == "attached" or filed.get(owner) == "filed"
                else None
            )
            active = state.sheets.get(owner)
            direction = (
                self.direction.stored(c, owner, active.character_id)
                if active and active.character_id
                else None
            )
            sheet = submission.sheet if submission and not direction else active
            callsign = sheet.callsign if sheet else roster.get(uid, {}).get("callsign")
            pilot = {
                "id": owner,
                "callsign": callsign if callsign and callsign.casefold() != "recruit" else None,
                "answers": None,
            }
            notes = direction.notes if direction else submission.notes if submission else None
            if direction and active and notes and notes.filed:
                pilot.update(
                    girl=active.girl,
                    frame=active.frame,
                    kind="active",
                    answers=notes.model_dump(mode="json"),
                )
            elif submission and notes and notes.filed:
                pilot.update(
                    girl=submission.sheet.girl,
                    frame=submission.sheet.frame,
                    kind=submission.sheet.kind,
                    answers=notes.model_dump(mode="json"),
                )
            pilots.append(pilot)
        appointed = self.handler.current(c)[1].handler_id
        profile = (
            current.handler if current.handler and current.handler.member == appointed else None
        )
        is_bot = appointed == self.store.policy.application_id
        handler_sheet = (
            HandlerCreationService(self.store).sheet_reference(c, appointed)
            if appointed and not is_bot and (profile is None or profile.control == "player")
            else None
        )
        return {
            "handler": {
                "id": str(appointed),
                "name": "HarpyEngine"
                if is_bot
                else handler_sheet.get("name")
                if handler_sheet
                else profile.name
                if isinstance(profile, HandlerProfile)
                else None,
                "kind": "bot" if is_bot else "player",
                **({"sheet": handler_sheet} if handler_sheet else {}),
                "profile": (
                    {
                        "playbook": profile.archetype,
                        "appearance": profile.appearance,
                        "personality": profile.personality,
                    }
                    if isinstance(profile, HandlerProfile) and handler_sheet is None
                    else None
                ),
            }
            if appointed
            else None,
            "difficulty": current.difficulty.title(),
            "human_players": current.human_players,
            "ai_pilots": [
                {"callsign": pilot.callsign, "concept": pilot.concept}
                for pilot in (current.seats.ai_pilots if current.seats else ())
            ],
            "goals": current.goals,
            "plan_approved": current.plan_approved,
            "starting_scenario": self._starting_scenario_view(c, current, record, state),
            "introduction": {
                "text": record.introduction,
                "first_mission_day": record.first_mission_day,
            }
            if record
            else None,
            "pilots": pilots,
        }


def _text(value: str) -> str:
    return re.sub(
        r"[\\`*_{}\[\]()#+.!|]", lambda match: "\\" + match[0], escape(value, quote=False)
    )


def _worksheet(
    current: SessionZero,
    profile: HandlerProfile | PlayerHandlerReference | None,
    record: Opening | None = None,
    *,
    player_sheet: dict[str, str] | None = None,
) -> str:
    lines = ["# Session Zero", "## Handler"]
    if profile is None:
        lines.append("**HarpyEngine**")
    elif isinstance(profile, PlayerHandlerReference):
        handler_record = player_sheet or {}
        lines.append(f"**{_text(handler_record.get('name', 'Player Handler'))}**")
        if playbook := handler_record.get("playbook"):
            lines.append(playbook)
    else:
        lines.extend(
            [
                f"**{_text(profile.name)}** · {profile.archetype}",
                ("AI-assisted. Reviewed by " if profile.control == "ai" else "Played by ")
                + _text(profile.player_name or f"Discord member {profile.member}"),
                f"**Appearance**\n\n{_text(profile.appearance)}",
                f"**Personality**\n\n{_text(profile.personality)}",
            ]
        )
    lines.extend(
        [
            "## Campaign plan",
            f"**Difficulty** · {current.difficulty.title()}",
            f"**Human players** · {current.human_players}",
            "**Agreed short-term goals**" if current.plan_approved else "**Short-term goal draft**",
            _text(current.goals)
            if current.goals
            else "Use the character goals and hooks to agree on shared goals.",
        ]
    )
    if current.seats and current.seats.ai_pilots:
        lines.append("## Planned AI Pilots")
        lines.extend(
            _text(pilot.callsign) + (f" · {_text(pilot.concept)}" if pilot.concept else "")
            for pilot in current.seats.ai_pilots
        )
    if current.facilitator is not None:
        lines.append(f"**Facilitator** · Discord member {current.facilitator}")
    if record is not None:
        lines.extend(
            (
                "## Cadre Introduction",
                _text(record.introduction),
                f"The first mission can start on Day {record.first_mission_day}.",
            )
        )
    lines.append("## Characters and campaign input")
    for uid in current.pilots:
        item = current.submissions[str(uid)]
        sheet = item.sheet
        lines.extend(
            (
                "### " + _text(sheet.callsign),
                f"{_text(sheet.girl)} / {_text(sheet.frame)}",
                "Active character sheet" if sheet.kind == "active" else "Saved character review",
            )
        )
        for label, value in (
            ("Character goal", item.notes.goal),
            ("Story hook", item.notes.hook),
            ("Desired spotlight", item.notes.spotlight),
            ("Relationships with other characters", item.notes.relationships),
            ("Portrayal notes", item.notes.portrayal),
        ):
            if value.strip():
                lines.append(f"**{label}**\n\n{_text(value)}")
    return "\n\n".join(lines) + "\n"
