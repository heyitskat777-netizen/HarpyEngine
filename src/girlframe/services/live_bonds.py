"""Countersigned amendments to a campaign's current pilot Bonds."""

import json
from collections.abc import Callable
from hashlib import sha256
from typing import Any, Literal, cast
from uuid import uuid4

import sqlalchemy as sa
from pydantic import Field, field_validator
from sqlalchemy import Connection

from girlframe.ai.model_transport import ModelUnavailable
from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE, is_ai_pilot_id
from girlframe.engine.m2 import GameState, pair_key
from girlframe.engine.m3_actor_bonds import depth, set_depth
from girlframe.engine.m3_actor_state import ActorRef, Model
from girlframe.services.campaign_difficulty import review_facilitator
from girlframe.services.confirmed_ai_pilots import ConfirmedAIPilot, confirmed_ai_pilots
from girlframe.services.director_context import DirectorContextService
from girlframe.services.live_bond_knowledge import shared_bond_knowledge
from girlframe.services.m2_game import GameService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

PROPOSED = "character.live_bond_proposed"
DECIDED = "character.live_bond_decided"
AI_RESPONSE = "character.live_bond_ai_response"
Depth = Literal[0, 1, 2]
Decision = Literal["accept", "decline", "withdraw"]


class BondRequest(Model):
    source: ActorRef
    target: ActorRef
    source_name: str
    target_name: str
    before: Depth
    after: Depth
    game_revision: int = Field(ge=0)
    edge_event: str | None
    ai_target: bool = Field(default=False, exclude_if=lambda value: not value)
    ai_source: bool = Field(default=False, exclude_if=lambda value: not value)
    note: str = Field(default="", max_length=800, exclude_if=lambda value: not value)

    @property
    def automatic_target(self) -> bool:
        return self.ai_target and is_ai_pilot_id(int(self.target.entity))


class AIBondReply(Model):
    stance: Literal["accept", "refuse", "wait"]
    text: str = Field(min_length=1, max_length=800)

    @field_validator("text")
    @classmethod
    def speech(cls, value: str) -> str:
        if not (line := value.strip()):
            raise ValueError("A Bond response needs in-character speech.")
        return line


def held_automatic_attempt(prior: dict[str, Any], basis: str) -> bool:
    """Elapsed time cannot prove a timed-out or interrupted generation was unbilled."""
    return prior.get("basis") == basis and (
        prior.get("status") == "drafting" or prior.get("uncertain") is True
    )


class LiveBondService:
    def __init__(self, game: GameService):
        self.game, self.store = game, game.store

    def _pilots(self, c: Connection, state: GameState) -> dict[str, ActorRef]:
        members = set(
            c.scalars(
                sa.select(t.members.c.user_id).where(
                    t.members.c.campaign_id == self.store.campaign_id, t.members.c.active.is_(True)
                )
            )
        )
        return {
            uid: ActorRef(kind="pilot", entity=uid, incarnation=sheet.character_id)
            for uid, sheet in state.sheets.items()
            if uid in members and sheet.character_id
        }

    def _reviewer(
        self, c: Connection, request: BondRequest, ai: ConfirmedAIPilot | None
    ) -> str | None:
        if not request.ai_target:
            return request.target.entity
        if ai is None:
            return None
        if request.automatic_target:
            return request.target.entity
        proposer = int(request.source.entity)
        reviewer: int | None = ai.controller
        if reviewer is None or reviewer == proposer:
            reviewer = review_facilitator(c, self.store)
        if (
            reviewer is None
            or reviewer in (proposer, self.store.policy.application_id)
            or is_ai_pilot_id(reviewer)
        ):
            return None
        return c.scalar(
            sa.select(t.members.c.user_id).where(
                t.members.c.campaign_id == self.store.campaign_id,
                t.members.c.user_id == str(reviewer),
                t.members.c.role != AI_PILOT_ROLE,
                t.members.c.active.is_(True),
            )
        )

    @staticmethod
    def _edge(state: GameState, first: ActorRef, second: ActorRef) -> str | None:
        return next(
            (
                edge.source_event
                for edge in state.actor_bonds
                if {edge.first, edge.second} == {first, second}
            ),
            None,
        )

    def _current(
        self,
        c: Connection,
        state: GameState,
        pilots: dict[str, ActorRef],
        request: BondRequest,
        confirmed: dict[ActorRef, ConfirmedAIPilot],
    ) -> bool:
        first, second = request.source, request.target
        if pilots.get(first.entity) != first or pilots.get(second.entity) != second:
            return False
        if is_ai_pilot_id(int(first.entity)) and (not request.ai_source or first not in confirmed):
            return False
        if request.ai_target != (second in confirmed) or (
            is_ai_pilot_id(int(second.entity)) and not request.ai_target
        ):
            return False
        try:
            if depth(state, first, second) != request.before:
                return False
        except ValueError:
            return False
        if self._edge(state, first, second) != request.edge_event:
            return False
        if request.edge_event is not None:
            return True
        # Older numeric relationships have no per-edge revision. Check actual intervening
        # snapshots so that a change away from and back to the original depth is stale too.
        history = t.m2["m2_state_history"]
        path = '$.bonds."' + pair_key(int(first.entity), int(second.entity)) + '"'
        return (
            c.scalar(
                sa.select(history.c.revision)
                .where(
                    history.c.campaign_id == self.store.campaign_id,
                    history.c.revision > request.game_revision,
                    sa.func.coalesce(sa.func.json_extract(history.c.body_json, path), 0)
                    != request.before,
                )
                .limit(1)
            )
            is None
        )

    def _records(
        self, c: Connection, viewer: GuildViewer, identity: str | None = None
    ) -> list[dict[str, Any]]:
        proposals, decisions = t.events.alias("bond_proposals"), t.events.alias("bond_decisions")
        user = str(viewer.user_id)
        query = (
            sa.select(
                proposals.c.id,
                proposals.c.payload_json,
                proposals.c.created_utc,
                decisions.c.actor_id.label("decided_by"),
                sa.func.json_extract(decisions.c.payload_json, "$.decision").label("decision"),
            )
            .outerjoin(
                decisions,
                sa.and_(
                    decisions.c.campaign_id == proposals.c.campaign_id,
                    decisions.c.kind == DECIDED,
                    sa.func.json_extract(decisions.c.payload_json, "$.request") == proposals.c.id,
                ),
            )
            .where(
                proposals.c.campaign_id == self.store.campaign_id,
                proposals.c.kind == PROPOSED,
                sa.or_(
                    proposals.c.actor_id == user,
                    sa.func.json_extract(proposals.c.payload_json, "$.target.entity") == user,
                    sa.func.json_extract(proposals.c.payload_json, "$.ai_target") == 1,
                ),
            )
        )
        if identity is not None:
            query = query.where(proposals.c.id == identity)
        return [dict(row) for row in c.execute(query.order_by(proposals.c.seq.desc())).mappings()]

    def _reply(self, c: Connection, identity: str, *, command: str | None = None) -> dict[str, Any]:
        query = sa.select(t.events.c.payload_json).where(
            t.events.c.campaign_id == self.store.campaign_id,
            t.events.c.kind == AI_RESPONSE,
            sa.func.json_extract(t.events.c.payload_json, "$.request") == identity,
        )
        if command:
            query = query.where(t.events.c.command_key == command)
        raw = c.scalar(query.order_by(t.events.c.seq.desc()).limit(1))
        return dict(json.loads(raw)) if raw else {}

    def _recommendation_context(
        self,
        c: Connection,
        viewer: GuildViewer,
        identity: str,
        context: DirectorContextService | None,
    ) -> tuple[str, dict[str, object]]:
        self.game.authorize(c, viewer)
        self.game.unpaused(c)
        if context is not None and context.store.campaign_id != self.store.campaign_id:
            raise WorkflowError("Use this campaign’s authorized AI context.")
        rows = self._records(c, viewer, identity)
        if len(rows) != 1 or rows[0]["decision"] is not None:
            raise WorkflowError("This Bond change is unavailable or already filed.")
        request = BondRequest.model_validate_json(rows[0]["payload_json"])
        state = load_state(c, self.store.campaign_id)
        pilots = self._pilots(c, state)
        confirmed = confirmed_ai_pilots(c, self.store, state, pilots)
        ai = confirmed.get(request.target)
        if (
            not request.ai_target
            or ai is None
            or request.automatic_target != viewer.ai_pilot
            or str(viewer.user_id) not in (request.source.entity, self._reviewer(c, request, ai))
            or not self._current(c, state, pilots, request, confirmed)
        ):
            raise WorkflowError("The current AI Pilot Bond is unavailable for a response.")
        shared = shared_bond_knowledge(c, context, ai, request.source, request.target)
        notes = [
            note.text
            for note in ai.relationships
            if note.subject == request.source and not note.knowledge_refs
        ]
        packet: dict[str, object] = {
            "pilot": request.target_name,
            "dossier": ai.profile.model_dump(mode="json"),
            "counterpart": request.source_name,
            "current_bond": ("None", "Personal", "Intense")[request.before],
            "proposed_bond": ("None", "Personal", "Intense")[request.after],
            "shared_accounts": shared,
            "personal_impression": notes,
        }
        if request.note:
            packet["proposal_note"] = request.note
        return ai.confirmation, packet

    def recommend(
        self,
        viewer: GuildViewer,
        key: str,
        identity: str,
        generate: Callable[[dict[str, object]], AIBondReply],
        *,
        context: DirectorContextService | None = None,
        guard: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any]:
        """Record an owned AI decision or a legacy controller's advisory draft."""
        command = f"live-bond-response:{identity}:{key}"
        with self.store.transaction() as c:
            if guard is not None:
                guard(c)
            confirmation, packet = self._recommendation_context(c, viewer, identity, context)
            prior = self._reply(c, identity)
            previous_call = self._reply(c, identity, command=command)
            if previous_call:
                return {"ai_status": previous_call["status"]}
            automatic = viewer.ai_pilot
            basis = sha256(json.dumps(packet, sort_keys=True).encode()).hexdigest()
            settled = prior.get("status") == "ready" and (
                not automatic or prior["reply"]["stance"] != "wait" or prior.get("basis") == basis
            )
            if (
                prior.get("confirmation") == confirmation
                and prior.get("automatic", False) == automatic
                and (
                    settled
                    or (automatic and held_automatic_attempt(prior, basis))
                    or prior.get("status") in ("drafting", "unavailable")
                    and self.store.clock() - prior["started"] < 120
                )
            ):
                return {"ai_status": prior["status"]}
            claim = {
                "request": identity,
                "confirmation": confirmation,
                "status": "drafting",
                "started": self.store.clock(),
                "attempt": command,
                "automatic": automatic,
                "basis": basis,
            }
            self.store._audit(c, viewer.user_id, command, AI_RESPONSE, claim)
        try:
            draft = generate(packet)
            result: dict[str, Any] = {"status": "ready", "reply": draft.model_dump(mode="json")}
        except ModelUnavailable as error:
            result = {"status": "unavailable"}
            if automatic and error.status == "timeout":
                result["uncertain"] = True
        with self.store.transaction() as c:
            if guard is not None:
                guard(c)
            current, fresh_packet = self._recommendation_context(c, viewer, identity, context)
            if self._reply(c, identity).get("attempt") != command:
                return {"ai_status": "drafting"}
            if current != confirmation or fresh_packet != packet:
                result = {"status": "unavailable"}
            self.store._audit(
                c, viewer.user_id, command, AI_RESPONSE, claim | result, event_index=1
            )
            return {"ai_status": result["status"]}

    def view(
        self,
        c: Connection,
        viewer: GuildViewer,
        state: GameState,
        *,
        identity: str | None = None,
        include_options: bool = True,
    ) -> dict[str, Any]:
        self.game.authorize(c, viewer, game=False)
        pilots = self._pilots(c, state)
        confirmed = confirmed_ai_pilots(c, self.store, state, pilots)
        user = str(viewer.user_id)
        own = pilots.get(str(viewer.user_id))
        options: list[dict[str, Any]] = []
        if own and include_options:
            for uid, peer in pilots.items():
                if peer == own or (is_ai_pilot_id(int(uid)) and peer not in confirmed):
                    continue
                try:
                    level = depth(state, own, peer)
                except ValueError:
                    continue
                options.append(
                    {
                        "pilot": uid,
                        "token": peer.token,
                        "callsign": state.sheets[uid].callsign,
                        "depth": level,
                        **({"ai_pilot": True} if peer in confirmed else {}),
                    }
                )
        records = []
        pending = {}
        accepted_changes: dict[str, tuple[Depth, str, dict[str, Any]]] = {}
        for row in self._records(c, viewer, identity):
            request = BondRequest.model_validate_json(row["payload_json"])
            ai = confirmed.get(request.target)
            reviewer = self._reviewer(c, request, ai)
            incoming = reviewer == user
            if request.ai_target and not (
                incoming or request.source.entity == user or row["decided_by"] == user
            ):
                continue
            status = {"accept": "accepted", "decline": "declined", "withdraw": "withdrawn"}.get(
                row["decision"]
            )
            if status is None:
                status = (
                    "pending"
                    if self._current(c, state, pilots, request, confirmed)
                    else "superseded"
                )
            metadata: dict[str, Any] = {}
            if request.ai_target:
                reply = self._reply(c, row["id"])
                if row["decision"] is None and (
                    ai is None
                    or reply.get("confirmation") != ai.confirmation
                    or reply.get("automatic", False) != request.automatic_target
                ):
                    reply = {}
                if (
                    reply.get("status") == "drafting"
                    and self.store.clock() - reply["started"] >= 120
                ):
                    reply = {"status": "unavailable"}
                ready = reply.get("status") == "ready"
                waiting = (
                    "AI Pilot needs more time"
                    if request.automatic_target and ready and reply["reply"]["stance"] == "wait"
                    else "Awaiting AI Pilot response"
                    if request.automatic_target
                    else "Awaiting independent reviewer"
                    if reviewer is None
                    else "Awaiting countersignature"
                    if ready
                    else "Awaiting AI response"
                )
                metadata = {
                    "ai_target": True,
                    "automatic_target": request.automatic_target,
                    "awaiting": waiting,
                    "actionable": status == "pending" and incoming and ready,
                    "ai_status": reply.get("status", "waiting"),
                }
                if ready:
                    metadata["ai_stance"] = reply["reply"]["stance"]
                    if (
                        incoming
                        or row["decided_by"] == user
                        or row["decision"] == "accept"
                        or (request.automatic_target and request.source.entity == user)
                    ):
                        metadata["ai_reply"] = reply["reply"]
            if options and status == "accepted" and own in (request.source, request.target):
                peer = request.target if own == request.source else request.source
                accepted_changes.setdefault(
                    peer.token, (request.after, request.note, metadata.get("ai_reply", {}))
                )
            if status == "pending":
                peer = request.source if incoming else request.target
                pending[peer.entity] = (
                    "Review in Inbox"
                    if incoming
                    else metadata.get("awaiting", "Awaiting countersignature")
                )
            records.append(
                {
                    "id": row["id"],
                    "created": row["created_utc"],
                    "status": status,
                    "incoming": incoming,
                    "sender": request.source_name,
                    "recipient": request.target_name,
                    "recipient_id": reviewer
                    if not request.automatic_target
                    and (not request.ai_target or metadata["ai_status"] == "ready")
                    else None,
                    "before": request.before,
                    "after": request.after,
                    **({"proposal_note": request.note} if request.note else {}),
                    **metadata,
                }
            )
        for option in options:
            change = accepted_changes.get(option["token"])
            if change and option["depth"] and change[0] == option["depth"]:
                _, note, reply = change
                if note:
                    option["accepted_note"] = note
                if reply.get("text"):
                    option["accepted_reply"] = reply["text"]
            if option["pilot"] in pending:
                option["status"] = pending[option["pilot"]]
        return {
            "revision": state.revision,
            "actor": own.token if own and not viewer.ai_pilot else None,
            "options": sorted(options, key=lambda entry: entry["callsign"].casefold()),
            "requests": records,
        }

    def propose(
        self,
        viewer: GuildViewer,
        key: str,
        actor: str,
        peer: str,
        revision: int,
        after: Depth,
        *,
        note: str = "",
    ) -> dict[str, Any]:
        def operation(c: Connection) -> dict[str, Any]:
            state = load_state(c, self.store.campaign_id)
            pilots = self._pilots(c, state)
            confirmed = confirmed_ai_pilots(c, self.store, state, pilots)
            source = pilots.get(str(viewer.user_id))
            target = next((ref for ref in pilots.values() if ref.token == peer), None)
            if (
                viewer.user_id == self.store.policy.application_id
                or source is None
                or source.token != actor
                or (viewer.ai_pilot and source not in confirmed)
                or (note and not viewer.ai_pilot)
                or target is None
                or source == target
                or (is_ai_pilot_id(int(target.entity)) and target not in confirmed)
            ):
                raise WorkflowError("Choose your own active pilot and a current squadmate.")
            if state.revision != revision:
                raise WorkflowError("STALE_BOND: synchronize the profile before filing again.")
            try:
                current = depth(state, source, target)
            except ValueError:
                raise WorkflowError(
                    "This Bond needs source review before it can be changed."
                ) from None
            if current not in (0, 1, 2) or current == after:
                raise WorkflowError("Select a different Bond depth.")
            for row in self._records(c, viewer):
                if row["decision"] is not None:
                    continue
                pending = BondRequest.model_validate_json(row["payload_json"])
                if {pending.source, pending.target} == {source, target} and self._current(
                    c, state, pilots, pending, confirmed
                ):
                    raise WorkflowError("A Bond change between these pilots is already pending.")
            request = BondRequest(
                source=source,
                target=target,
                source_name=state.sheets[source.entity].callsign,
                target_name=state.sheets[target.entity].callsign,
                before=cast(Depth, current),
                after=after,
                game_revision=state.revision,
                edge_event=self._edge(state, source, target),
                ai_target=target in confirmed,
                ai_source=viewer.ai_pilot,
                note=note,
            )
            identity = self.store._audit(
                c, viewer.user_id, key, PROPOSED, request.model_dump(mode="json")
            )
            return {
                "id": identity,
                **({"ai_target": True} if request.ai_target else {}),
                **({"automatic_target": True} if request.automatic_target else {}),
            }

        return self.store._write(
            viewer,
            key,
            PROPOSED,
            {"actor": actor, "peer": peer, "revision": revision, "after": after}
            | ({"note": note} if note else {}),
            operation,
            auto_audit=False,
            authorize=lambda c: self.game.authorize(c, viewer, game=False),
        )

    def decide(
        self, viewer: GuildViewer, key: str, identity: str, decision: Decision
    ) -> dict[str, Any]:
        def operation(c: Connection) -> dict[str, Any]:
            rows = self._records(c, viewer, identity)
            if len(rows) != 1 or rows[0]["decision"] is not None:
                raise WorkflowError("This Bond change is unavailable or already filed.")
            request = BondRequest.model_validate_json(rows[0]["payload_json"])
            state = load_state(c, self.store.campaign_id)
            pilots = self._pilots(c, state)
            confirmed = confirmed_ai_pilots(c, self.store, state, pilots)
            ai = confirmed.get(request.target)
            owner = (
                request.source.entity if decision == "withdraw" else self._reviewer(c, request, ai)
            )
            if owner != str(viewer.user_id):
                if not request.ai_target and decision != "withdraw":
                    raise WorkflowError("This decision belongs to the other pilot.")
                raise WorkflowError("This decision belongs to its assigned reviewer.")
            if not self._current(c, state, pilots, request, confirmed):
                raise WorkflowError("STALE_BOND: the original Bond or pilots changed.")
            result = {"request": identity, "decision": decision}
            if request.automatic_target and decision != "withdraw":
                self.game.unpaused(c)
                reply = self._reply(c, identity)
                if (
                    ai is None
                    or not viewer.ai_pilot
                    or reply.get("confirmation") != ai.confirmation
                    or not reply.get("automatic")
                    or reply.get("status") != "ready"
                    or reply["reply"]["stance"]
                    != {"accept": "accept", "decline": "refuse"}[decision]
                ):
                    raise WorkflowError("The AI Pilot's own current Bond decision is required.")
            if decision != "accept":
                self.store._audit(c, viewer.user_id, key, DECIDED, result)
                return result
            self.game.authorize(c, viewer)
            self.game.unpaused(c)
            if request.ai_target:
                reply = self._reply(c, identity)
                if (
                    ai is None
                    or reply.get("confirmation") != ai.confirmation
                    or reply.get("status") != "ready"
                ):
                    raise WorkflowError("The current AI recommendation is still pending.")
            event = str(uuid4())
            first, second = request.source, request.target
            if (
                not (request.ai_target or request.ai_source)
                and request.edge_event is None
                and state.handler
                not in (
                    int(first.entity),
                    int(second.entity),
                )
            ):
                # Preserve numeric authority for existing M2 consumers of ordinary pilot Bonds.
                pair = pair_key(int(first.entity), int(second.entity))
                if request.after:
                    state.bonds[pair] = request.after
                else:
                    state.bonds.pop(pair, None)
            else:
                state = set_depth(state, first, second, request.after, event)
            self.game.event(
                c,
                viewer.user_id,
                key,
                DECIDED,
                state,
                event_id=event,
                request=identity,
                decision=decision,
            )
            return result

        return self.store._write(
            viewer,
            key,
            DECIDED,
            {"request": identity, "decision": decision},
            operation,
            auto_audit=False,
            authorize=lambda c: self.game.authorize(c, viewer, game=False),
        )
