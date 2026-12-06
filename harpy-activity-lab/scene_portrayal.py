"""Facilitator-authored dialogue in the Activity's existing scene ledger."""

import sqlite3
from contextlib import closing

import sqlalchemy as sa
from activity_artwork import current_handler_subject
from activity_facilitators import may_facilitate
from activity_introduction import handler_name
from activity_records import RELAY
from activity_scene_work import checked_text

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.m3_actors import ActorService
from girlframe.services.m3_cast import CastService
from girlframe.services.m3_missions import MissionService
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
            return RELAY["name"], native, set(native["participants"]), True

        self.records.require_open(db, room)
        row = db.execute(
            """SELECT r.name, rc.channel, i.opening, h.room IS NOT NULL AS handler_present
               FROM rooms r LEFT JOIN room_channels rc ON rc.room = r.id
               LEFT JOIN introduction_rooms i ON i.room = r.id
               LEFT JOIN room_handlers h ON h.room = r.id WHERE r.id = ?""",
            (room,),
        ).fetchone()
        if not row:
            raise WorkflowError("This scene is unavailable for impersonation.")
        name, channel, introduction, handler_present = row
        if introduction:
            record = opening(c, self.store.campaign_id)
            if not record or record.scene != introduction or viewer.user_id not in record.audience:
                raise WorkflowError("This introduction is private to its approved group.")
            self.records.require_member(db, viewer, room)
        participants = {
            actor
            for (actor,) in db.execute("SELECT actor FROM participants WHERE room = ?", (room,))
        }
        native = self.game.scene(c, channel, check_slot=False) if channel is not None else None
        if native is not None:
            participants.update(native["participants"])
        return name, native, participants, bool(handler_present or introduction)

    def _characters(self, c, viewer, state, native, participants, handler_present):
        members = dict(
            c.execute(
                sa.select(t.members.c.user_id, t.members.c.role).where(
                    t.members.c.campaign_id == self.store.campaign_id, t.members.c.active.is_(True)
                )
            )
            .tuples()
            .all()
        )
        choices = {}
        handler = active_handler(state)
        if (
            handler_present
            and handler is not None
            and handler.entity == str(self.setup.handler.user_id)
            and handler.entity in members
        ):
            choices[handler.token] = {
                "name": handler_name(state, state.handler, self.store.policy.application_id),
                "kind": "Handler",
                "portrait": current_handler_subject(state, state.handler) or "handler",
            }
        for identity, sheet in state.sheets.items():
            if identity not in members or sheet.character_id is None:
                continue
            ai = members[identity] == AI_PILOT_ROLE
            if ai or sheet.owner in participants:
                actor = ActorRef(kind="pilot", entity=identity, incarnation=sheet.character_id)
                choices[actor.token] = {
                    "name": sheet.callsign,
                    "kind": "AI Pilot" if ai else "Pilot",
                    "portrait": sheet.character_id,
                }
        if native is not None:
            cast = CastService(ActorService(MissionService(self.store)))
            try:
                roles = cast.view(viewer, int(native["channel_id"]))["roles"]
            except WorkflowError:
                # Legacy scenes can still have a valid dialogue audience without a proved cast.
                roles = ()
            labels = {
                "npc": "NPC",
                "external_pilot": "Cast",
                "gorgon": "Gorgon",
                "clone_am": "AM copy",
            }
            for role in roles:
                kind = labels.get(role["ref"]["kind"])
                if kind and not role["stale"]:
                    choices[role["token"]] = {
                        "name": role["perceived_part"] or role["label"],
                        "kind": kind,
                        "portrait": role["token"],
                    }
        return choices

    def view(self, viewer, room):
        with self.store.engine.connect() as c, closing(sqlite3.connect(self.records.path)) as db:
            self._authorize(c, viewer)
            name, native, participants, handler_present = self._scope(c, db, viewer, room)
            state = load_state(c, self.store.campaign_id)
            choices = self._characters(c, viewer, state, native, participants, handler_present)
        return {
            "room": room,
            "name": name,
            "characters": [
                {"id": identity, "name": item["name"], "kind": item["kind"]}
                for identity, item in sorted(
                    choices.items(), key=lambda row: (row[1]["kind"], row[1]["name"].casefold())
                )
            ],
        }

    def post(self, viewer, key, room, actor, text):
        text = checked_text(text, required=True)
        key = f"scene-portrayal:{viewer.user_id}:{key}"
        with self.store.transaction() as c, self.setup.scene_work.write() as db:
            self._authorize(c, viewer)
            _, native, participants, handler_present = self._scope(c, db, viewer, room)
            self.game.unpaused(c)
            if native is not None:
                self.game.scene_unpaused(c, native["id"])
            previous = db.execute(
                """SELECT rowid, room, actor, body, json_extract(portrayal_json, '$.character')
                   FROM dialogue WHERE request_key = ?""",
                (key,),
            ).fetchone()
            if previous:
                if tuple(previous)[1:] != (room, viewer.user_id, text, actor):
                    raise WorkflowError("This transmission already has a different result.")
                return {"entry": previous[0]}
            state = load_state(c, self.store.campaign_id)
            selected = self._characters(
                c, viewer, state, native, participants, handler_present
            ).get(actor)
            if not selected:
                raise WorkflowError(
                    "The character is unavailable. Reopen the current scene picker."
                )
            own = state.sheets.get(str(viewer.user_id))
            by = (
                own.callsign if own else self.records.discord_names().get(str(viewer.user_id))
            ) or "Facilitator · " + str(viewer.user_id)[-4:]
            return self.records._append_dialogue(
                db,
                viewer.user_id,
                key,
                selected["name"],
                room,
                text,
                selected["portrait"],
                portrayal={"by": by, "character": actor},
            )
