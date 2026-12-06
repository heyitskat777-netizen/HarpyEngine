"""Facilitator-authored AI Pilot dialogue in the Activity scene ledger."""

import sqlite3
from contextlib import closing

import sqlalchemy as sa
from activity_facilitators import may_facilitate
from activity_records import RELAY
from activity_scene_work import checked_text

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError


class ScenePortrayal:
    def __init__(self, setup, relay_channel, *, relay_allowed=True):
        self.setup, self.records, self.store = setup, setup.records, setup.store
        self.game = setup.game
        self.relay_channel, self.relay_allowed = relay_channel, relay_allowed

    def _authorize(self, c, viewer):
        self.game.authorize(c, viewer, game=False)
        if not self.store.managed_activity or not may_facilitate(c, self.store, viewer):
            raise WorkflowError("Scene impersonation requires an appointed facilitator.")

    def _relay(self, c):
        if not self.relay_allowed or self.setup.relay_reserved_for_introduction(c):
            return None
        try:
            return self.game.scene(c, self.relay_channel, check_slot=False)
        except WorkflowError:
            return None

    def rooms(self, viewer):
        with self.store.engine.connect() as c:
            self._authorize(c, viewer)
            rooms = [
                {"id": row["id"], "name": row["name"]}
                for row in self.records.directory(viewer, {})
                if row["archived_at"] is None
            ]
            if self._relay(c) is not None:
                rooms.insert(0, {"id": RELAY["id"], "name": RELAY["name"]})
        return {"rooms": rooms}

    def _scope(self, c, db, viewer, room):
        if room == RELAY["id"]:
            native = self._relay(c)
            if native is None:
                raise WorkflowError("This scene is unavailable for impersonation.")
            return RELAY["name"], native

        self.records.require_open(db, room)
        row = db.execute(
            """SELECT r.name, rc.channel, i.opening
               FROM rooms r LEFT JOIN room_channels rc ON rc.room = r.id
               LEFT JOIN introduction_rooms i ON i.room = r.id WHERE r.id = ?""",
            (room,),
        ).fetchone()
        if not row:
            raise WorkflowError("This scene is unavailable for impersonation.")
        name, channel, introduction = row
        if introduction:
            record = opening(c, self.store.campaign_id)
            if not record or record.scene != introduction or viewer.user_id not in record.audience:
                raise WorkflowError("This introduction is private to its approved group.")
            self.records.require_member(db, viewer, room)
        native = self.game.scene(c, channel, check_slot=False) if channel is not None else None
        return name, native

    def _pilots(self, c, state):
        owners = c.scalars(
            sa.select(t.members.c.user_id).where(
                t.members.c.campaign_id == self.store.campaign_id,
                t.members.c.active.is_(True),
                t.members.c.role == AI_PILOT_ROLE,
            )
        )
        pilots = {}
        for identity in owners:
            sheet = state.sheets.get(identity)
            if sheet is not None and sheet.character_id is not None:
                actor = ActorRef(kind="pilot", entity=identity, incarnation=sheet.character_id)
                pilots[actor.token] = sheet
        return pilots

    def view(self, viewer, room):
        with self.store.engine.connect() as c, closing(sqlite3.connect(self.records.path)) as db:
            self._authorize(c, viewer)
            name, _ = self._scope(c, db, viewer, room)
            state = load_state(c, self.store.campaign_id)
            pilots = self._pilots(c, state)
        return {
            "room": room,
            "name": name,
            "characters": [
                {"id": identity, "name": sheet.callsign, "kind": "AI Pilot"}
                for identity, sheet in sorted(
                    pilots.items(), key=lambda row: row[1].callsign.casefold()
                )
            ],
        }

    def post(self, viewer, key, room, actor, text):
        text = checked_text(text, required=True)
        key = f"scene-portrayal:{viewer.user_id}:{key}"
        with self.store.transaction() as c, self.setup.scene_work.write() as db:
            self._authorize(c, viewer)
            _, native = self._scope(c, db, viewer, room)
            self.game.unpaused(c)
            if native is not None:
                self.game.scene_unpaused(c, native["id"])
            state = load_state(c, self.store.campaign_id)
            pilot = self._pilots(c, state).get(actor)
            if pilot is None:
                raise WorkflowError("Only active AI pilots can be impersonated.")
            previous = db.execute(
                """SELECT rowid, room, actor, body, json_extract(portrayal_json, '$.character')
                   FROM dialogue WHERE request_key = ?""",
                (key,),
            ).fetchone()
            if previous:
                if tuple(previous)[1:] != (room, viewer.user_id, text, actor):
                    raise WorkflowError("This transmission already has a different result.")
                return {"entry": previous[0]}
            own = state.sheets.get(str(viewer.user_id))
            by = (
                own.callsign if own else self.records.discord_names().get(str(viewer.user_id))
            ) or "Facilitator · " + str(viewer.user_id)[-4:]
            return self.records._append_dialogue(
                db,
                viewer.user_id,
                key,
                pilot.callsign,
                room,
                text,
                pilot.character_id,
                portrayal={"by": by, "character": actor},
            )
