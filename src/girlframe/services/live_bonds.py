"""Countersigned amendments to a campaign's current pilot Bonds."""

from typing import Any, Literal, cast
from uuid import uuid4

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.m2 import GameState, pair_key
from girlframe.engine.m3_actor_bonds import depth, set_depth
from girlframe.engine.m3_actor_state import ActorRef, Model
from girlframe.services.m2_game import GameService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer

PROPOSED = "character.live_bond_proposed"
DECIDED = "character.live_bond_decided"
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
        self, c: Connection, state: GameState, pilots: dict[str, ActorRef], request: BondRequest
    ) -> bool:
        first, second = request.source, request.target
        if pilots.get(first.entity) != first or pilots.get(second.entity) != second:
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
                ),
            )
        )
        if identity is not None:
            query = query.where(proposals.c.id == identity)
        return [dict(row) for row in c.execute(query.order_by(proposals.c.seq.desc())).mappings()]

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
        own = pilots.get(str(viewer.user_id))
        options = []
        if own and include_options:
            for uid, peer in pilots.items():
                if peer == own:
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
                    }
                )
        records = []
        pending = {}
        for row in self._records(c, viewer, identity):
            request = BondRequest.model_validate_json(row["payload_json"])
            incoming = request.target.entity == str(viewer.user_id)
            status = {"accept": "accepted", "decline": "declined", "withdraw": "withdrawn"}.get(
                row["decision"]
            )
            if status is None:
                status = "pending" if self._current(c, state, pilots, request) else "superseded"
            if status == "pending":
                peer = request.source if incoming else request.target
                pending[peer.entity] = (
                    "Review in Inbox" if incoming else "Awaiting countersignature"
                )
            records.append(
                {
                    "id": row["id"],
                    "created": row["created_utc"],
                    "status": status,
                    "incoming": incoming,
                    "sender": request.source_name,
                    "recipient": request.target_name,
                    "recipient_id": request.target.entity,
                    "before": request.before,
                    "after": request.after,
                }
            )
        for option in options:
            if option["pilot"] in pending:
                option["status"] = pending[option["pilot"]]
        return {
            "revision": state.revision,
            "actor": own.token if own else None,
            "options": sorted(options, key=lambda entry: entry["callsign"].casefold()),
            "requests": records,
        }

    def propose(
        self, viewer: GuildViewer, key: str, actor: str, peer: str, revision: int, after: Depth
    ) -> dict[str, Any]:
        def operation(c: Connection) -> dict[str, Any]:
            state = load_state(c, self.store.campaign_id)
            pilots = self._pilots(c, state)
            source = pilots.get(str(viewer.user_id))
            target = next((ref for ref in pilots.values() if ref.token == peer), None)
            if source is None or source.token != actor or target is None or source == target:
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
                    c, state, pilots, pending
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
            )
            identity = self.store._audit(
                c, viewer.user_id, key, PROPOSED, request.model_dump(mode="json")
            )
            return {"id": identity}

        return self.store._write(
            viewer,
            key,
            PROPOSED,
            {"actor": actor, "peer": peer, "revision": revision, "after": after},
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
            owner = request.source if decision == "withdraw" else request.target
            if owner.entity != str(viewer.user_id):
                raise WorkflowError("This decision belongs to the other pilot.")
            state = load_state(c, self.store.campaign_id)
            pilots = self._pilots(c, state)
            if not self._current(c, state, pilots, request):
                raise WorkflowError("STALE_BOND: the original Bond or pilots changed.")
            result = {"request": identity, "decision": decision}
            if decision != "accept":
                self.store._audit(c, viewer.user_id, key, DECIDED, result)
                return result
            self.game.authorize(c, viewer)
            self.game.unpaused(c)
            event = str(uuid4())
            first, second = request.source, request.target
            if request.edge_event is None and state.handler not in (
                int(first.entity),
                int(second.entity),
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
