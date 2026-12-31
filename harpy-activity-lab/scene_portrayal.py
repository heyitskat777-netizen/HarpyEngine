"""Scene-scoped facilitator controls for AI Pilots and introductory Handler dialogue."""

import sqlite3
from contextlib import closing

import sqlalchemy as sa
from activity_artwork import current_handler_subject
from activity_facilitators import may_facilitate
from activity_introduction import handler_name
from activity_records import RELAY
from activity_scene_work import checked_text
from handler_control import HandlerControl
from scene_plays import PLAY_PORTRAYAL_PREFIX

from girlframe.database import tables as t
from girlframe.engine.ai_pilot_intake import AI_PILOT_ROLE
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError

PLAY_STEPS = frozenset(
    (
        "enter-scene",
        "keep-start",
        "keep-choice",
        "scene-start",
        "scene-choice",
        "scene-specialist",
        "scene-orders",
    )
)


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
            native = self.game.scene(c, record.channel, check_slot=False)
            if native["id"] != introduction:
                raise WorkflowError("This introduction is no longer open for impersonation.")
            return name, native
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

    def _intro_handler(self, c, db, room, state):
        if not self.records._opening(db, room):
            return None, None
        record = opening(c, self.store.campaign_id)
        bot = self.store.policy.application_id
        if record is None:
            return None, "The introduction has no active AI Handler."
        if (
            record.handler != bot
            or state.handler != bot
            or record.handler_control == "player"
            or HandlerControl(self.store).human_control(c)
        ):
            return None, "The player Handler files their own transmissions."
        handler = active_handler(state)
        if handler is None:
            return None, "The introduction has no active AI Handler."
        return {
            "id": handler.token,
            "name": handler_name(state, bot, bot),
            "kind": "AI Handler",
        }, None

    def view(self, viewer, room):
        with self.store.engine.connect() as c, closing(sqlite3.connect(self.records.path)) as db:
            self._authorize(c, viewer)
            name, _ = self._scope(c, db, viewer, room)
            state = load_state(c, self.store.campaign_id)
            pilots = self._pilots(c, state)
            handler, handler_unavailable = self._intro_handler(c, db, room, state)
        return {
            "room": room,
            "name": name,
            "characters": ([handler] if handler else [])
            + [
                {"id": identity, "name": sheet.callsign, "kind": "AI Pilot"}
                for identity, sheet in sorted(
                    pilots.items(), key=lambda row: row[1].callsign.casefold()
                )
            ],
        } | ({"handler_unavailable": handler_unavailable} if handler_unavailable else {})

    def _play_room(self, c, db, viewer, room, handler_mode):
        self._authorize(c, viewer)
        name, native = self._scope(c, db, viewer, room)
        if self.records._is_introduction(db, room):
            raise WorkflowError("This introduction is reserved for roleplay.")
        handler_id = None
        if viewer == self.setup.handler or (
            handler_mode and HandlerControl(self.store).allows(c, viewer)
        ):
            handler_id = self.setup.handler.user_id
        if room == RELAY["id"]:
            if not self.setup.relay_member(viewer):
                raise WorkflowError("Open this scene as a participant to file Plays for its cast.")
        else:
            self.records.require_member(db, viewer, room, handler_id=handler_id)
        return {"id": room, "name": name}, native, handler_id

    def _pilot(self, c, state, actor):
        pilot = self._pilots(c, state).get(actor)
        if pilot is None:
            raise WorkflowError("Only active AI pilots can be impersonated.")
        return pilot

    @staticmethod
    def _entered(db, room, native, owner):
        return (
            native is not None
            and owner in native["participants"]
            and (
                room == RELAY["id"]
                or db.execute(
                    "SELECT 1 FROM participants WHERE room = ? AND actor = ?", (room, owner)
                ).fetchone()
                is not None
            )
        )

    def plays(self, viewer, room, actor, *, handler_mode=False):
        with self.store.engine.connect() as c, closing(sqlite3.connect(self.records.path)) as db:
            record, native, _ = self._play_room(c, db, viewer, room, handler_mode)
            state = load_state(c, self.store.campaign_id)
            pilot = self._pilot(c, state, actor)
            if not self._entered(db, room, native, pilot.owner):
                return {"pilot": pilot.callsign, "scene": None}
        principal = self.setup.activity_scene_actor(pilot.owner)
        channel = int(native["channel_id"])
        adapter = self.setup.scene_plays.for_channel(channel)
        scene = self.setup.scene_projection(
            principal,
            record,
            channel,
            {"revision": pilot.revision},
            {"revision": pilot.revision},
            state,
            adapter.safety_status(principal),
            adapter.off_duty_status(principal),
        )
        return {"pilot": pilot.callsign, "scene": scene}

    def perform_play(self, viewer, key, room, actor, step, data, *, handler_mode=False):
        if not isinstance(step, str) or step not in PLAY_STEPS or not isinstance(data, dict):
            raise ValueError("Use the controls for this AI pilot’s scene.")
        entering = step == "enter-scene"
        if (entering and data) or (
            step in ("keep-choice", "scene-choice") and data.get("role") != "pilot"
        ):
            raise ValueError("Use the AI pilot’s own assigned response.")
        key = f"{PLAY_PORTRAYAL_PREFIX}{viewer.user_id}:{key}"

        with self.store.engine.connect() as c, closing(sqlite3.connect(self.records.path)) as db:
            _, native, handler_id = self._play_room(c, db, viewer, room, handler_mode)
            pilot = self._pilot(c, load_state(c, self.store.campaign_id), actor)
            if entering and self.records._opening(db, room):
                # A portrayal cannot extend a private opening's audience.
                self.records.require_member(db, self.setup.activity_scene_actor(pilot.owner), room)
            if not entering and not self._entered(db, room, native, pilot.owner):
                raise WorkflowError("Enter this scene as the AI pilot before using its Plays.")

        principal = self.setup.activity_scene_actor(pilot.owner)
        if entering:
            adapter = self.setup.room_plays(viewer, room, enter=True, handler_id=handler_id)
            channel = adapter.channel
        else:
            channel = int(native["channel_id"])

        def require_original_source(c):
            with closing(sqlite3.connect(self.records.path)) as db:
                _, current, _ = self._play_room(c, db, viewer, room, handler_mode)
                self._pilot(c, load_state(c, self.store.campaign_id), actor)
                if (
                    current is None
                    or int(current["channel_id"]) != channel
                    or (
                        not entering
                        and (
                            current["id"] != native["id"]
                            or not self._entered(db, room, current, pilot.owner)
                        )
                    )
                ):
                    raise WorkflowError("Reopen the AI pilot’s current scene before filing.")

        with self.store.source_guard(require_original_source):
            if not entering:
                return self.setup.perform(principal, key, step, data | {"room": room})
            result = adapter.enter(principal, key)
        if room != RELAY["id"]:
            with self.setup.scene_work.write() as db:
                self.records.require_open(db, room)
                db.execute("INSERT OR IGNORE INTO participants VALUES (?, ?)", (room, pilot.owner))
        return result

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
            handler, _ = self._intro_handler(c, db, room, state)
            if handler and handler["id"] == actor:
                name = handler["name"]
                character = current_handler_subject(state, self.store.policy.application_id)
                character = character or "handler"
            else:
                pilot = self._pilot(c, state, actor)
                name, character = pilot.callsign, pilot.character_id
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
                name,
                room,
                text,
                character,
                portrayal={"by": by, "character": actor},
                response=False,
                connection=c,
            )
