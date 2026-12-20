"""Opening briefs and scene-addressed Handler transmissions."""

import json
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace

from activity_artwork import current_handler_subject
from activity_facilitators import may_facilitate
from activity_introduction import HandlerText, handler_name, handler_portrayal
from handler_control import HandlerControl

from girlframe.ai.model_transport import ModelUnavailable
from girlframe.services.campaign_difficulty import opening
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError

VOICES = ("gm", "handler")
CUES = {"question", "report", "orders", "check_in"}
ROOM_ID = re.compile(r"[0-9a-f]{16}")
WORK_ID = re.compile(r"[0-9a-f]{32}")
PRIVATE_HANDLER_CONSENT = "allow_private_handler_reply"
HANDLER_ESCALATION_CONSENT = "allow_handler_escalation"


def checked_text(value, *, limit=1200, required=False):
    if not isinstance(value, str):
        raise ValueError("Enter text in the current scene form.")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise WorkflowError(
            f"Enter text of {'1 to ' if required else 'at most '}{limit} characters."
        )
    return value


class ActivitySceneWork:
    def __init__(self, setup):
        self.setup = setup
        self.records = setup.records
        self.game = setup.game
        self.store = setup.store

    @contextmanager
    def write(self):
        with closing(sqlite3.connect(self.records.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def record(db, identity):
        row = db.execute("SELECT * FROM scene_work WHERE id = ?", (identity,)).fetchone()
        if not row:
            raise WorkflowError("Scene filing unavailable.")
        return row

    def clearance(self, c, viewer):
        self.game.authorize(c, viewer, game=False)
        facilitator = may_facilitate(c, self.store, viewer)
        on_duty = viewer == self.setup.handler or HandlerControl(self.store).allows(c, viewer)
        return facilitator, on_duty

    def handler_room(self, c, db, room):
        handler = self.setup.handler.user_id
        if self.records._handler_access(db, room, handler):
            return True
        bound = db.execute(
            "SELECT opening FROM introduction_rooms WHERE room = ?", (room,)
        ).fetchone()
        if not bound:
            return False
        intro = opening(c, self.store.campaign_id)
        return bool(
            intro and intro.scene == bound["opening"] and str(intro.handler) == str(handler)
        )

    def can_review(self, c, db, row, facilitator, on_duty):
        return facilitator or (
            on_duty and row["kind"] == "reply" and self.handler_room(c, db, row["room"])
        )

    def save_request(self, db, viewer, key, kind, payload, *, room=None, admit=None):
        body = json.dumps(payload, sort_keys=True)
        existing = db.execute("SELECT * FROM scene_work WHERE request_key = ?", (key,)).fetchone()
        if existing:
            if (existing["owner"], existing["kind"], existing["payload"], existing["room"]) != (
                viewer.user_id,
                kind,
                body,
                room,
            ):
                raise WorkflowError("This request already has a different scene filing.")
            return {"work": existing["id"]}
        identity = secrets.token_hex(16)
        db.execute(
            """INSERT INTO scene_work (id, request_key, owner, room, kind, payload)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (identity, key, viewer.user_id, room, kind, body),
        )
        if admit is not None:
            admit(identity)
        return {"work": identity}

    def request_opening(self, viewer, key, form, brief, recipients, include_handler):
        if not isinstance(brief, dict) or brief.keys() != {"texts", "notes", "request_ai"}:
            raise ValueError("Use the current opening brief fields.")
        texts = brief["texts"]
        request_ai = brief["request_ai"]
        if (
            type(request_ai) is not bool
            or not isinstance(texts, dict)
            or (not texts or texts.keys() - set(VOICES))
        ):
            raise ValueError("Select the voices for this scene brief.")
        name, location = self.records.room_fields(form)
        pilot = self.game.sheet(viewer)
        payload = {
            "name": name,
            "location": location,
            "recipients": sorted(recipients),
            "include_handler": include_handler or "handler" in texts,
            "texts": {
                voice: checked_text(text, required=not request_ai) for voice, text in texts.items()
            },
            "notes": checked_text(brief["notes"]),
            "request_ai": request_ai,
            "pilot": pilot["character_id"],
            "callsign": pilot["callsign"],
        }
        with self.write() as db:
            return self.save_request(db, viewer, key, "opening", payload)

    def request_reply(self, viewer, key, data, *, private_handler=None, escalation=False):
        if data.keys() != {"room", "source", "cue", "text"} or (
            not isinstance(data["room"], str) or not ROOM_ID.fullmatch(data["room"])
        ):
            raise ValueError("Open a scene to address its Handler.")
        room, source, cue = (data[name] for name in ("room", "source", "cue"))
        if (source is not None and (type(source) is not int or source < 1)) or (
            not isinstance(cue, str) or cue not in CUES
        ):
            raise ValueError("Choose a current transmission and a request type.")
        pilot = self.setup.check_room(viewer, room, posting=True)
        text = checked_text(data["text"], required=source is None)
        canonical = (
            self.store.transaction if private_handler is not None else self.store.engine.connect
        )
        with canonical() as c, self.write() as db:
            self.game.unpaused(c)
            self.records.require_open(db, room)
            self.records.require_member(db, viewer, room)
            if not self.handler_room(c, db, room):
                raise WorkflowError("This scene has no Handler attendance.")
            selected = None
            if source is not None:
                selected = db.execute(
                    """SELECT rowid AS id, callsign, body FROM dialogue
                       WHERE room = ? AND rowid = ? AND actor = ? AND portrayal_json IS NULL""",
                    (room, source, viewer.user_id),
                ).fetchone()
                if not selected:
                    raise WorkflowError("Choose one of your own transmissions in this scene.")
            payload = {
                "name": db.execute("SELECT name FROM rooms WHERE id = ?", (room,)).fetchone()[0],
                "source": dict(selected) if selected else None,
                "cue": cue,
                "text": text,
                "callsign": pilot["callsign"],
                "pilot": pilot.get("character_id"),
            }
            if private_handler is not None:
                if viewer.ai_pilot:
                    raise WorkflowError("Only the human Pilot can consent to the private reply.")
                # Kept in the original request hash, so replay cannot retroactively grant consent.
                payload[HANDLER_ESCALATION_CONSENT if escalation else PRIVATE_HANDLER_CONSENT] = (
                    True
                )
                return self.save_request(
                    db,
                    viewer,
                    key,
                    "reply",
                    payload,
                    room=room,
                    admit=lambda identity: private_handler.admit(c, db, identity),
                )
            return self.save_request(db, viewer, key, "reply", payload, room=room)

    def item(self, db, viewer, row, review):
        result = json.loads(row["result"]) if row["result"] else {}
        pending = not result and not (
            row["room"]
            and db.execute("SELECT 1 FROM scene_archives WHERE room = ?", (row["room"],)).fetchone()
        )
        payload = json.loads(row["payload"])
        return {
            "id": row["id"],
            "kind": row["kind"],
            "revision": row["revision"],
            "room": result.get("room", row["room"]),
            "owner": row["owner"] == viewer.user_id,
            **(
                {"private_handler": True}
                if row["owner"] == viewer.user_id and payload.get(PRIVATE_HANDLER_CONSENT)
                else {}
            ),
            **(
                {"handler_escalation": True}
                if row["owner"] == viewer.user_id and payload.get(HANDLER_ESCALATION_CONSENT)
                else {}
            ),
            "status": result.get("status", "pending" if pending else "scene_closed"),
            "review": bool(review and pending),
            "title": payload["name"],
            "callsign": payload["callsign"],
            **(
                {
                    "texts": payload["texts"],
                    "notes": payload["notes"],
                    "request_ai": payload["request_ai"],
                    "location": payload["location"],
                }
                if row["kind"] == "opening"
                else {
                    "text": payload["text"],
                    "source": payload["source"],
                    "cue": payload["cue"],
                }
            ),
            **(
                {
                    "draft": json.loads(row["draft"] or "{}"),
                    "draft_status": row["generation_status"],
                }
                if review
                else {}
            ),
        }

    def view(self, viewer):
        with self.store.engine.connect() as c, closing(sqlite3.connect(self.records.path)) as db:
            facilitator, on_duty = self.clearance(c, viewer)
            db.row_factory = sqlite3.Row
            items = []
            for row in db.execute(
                """SELECT * FROM scene_work WHERE owner = ? OR (? AND result IS NULL)
                   ORDER BY result IS NOT NULL, rowid DESC""",
                (viewer.user_id, facilitator or on_duty),
            ):
                review = self.can_review(c, db, row, facilitator, on_duty)
                if review or row["owner"] == viewer.user_id:
                    item = self.item(db, viewer, row, review)
                    if item["status"] == "pending" or item["owner"]:
                        items.append(item)
                if len(items) >= 50:
                    break
            return {"items": items, "facilitator": facilitator}

    def current(self, c, db, viewer, row, revision, *, owner_allowed=False):
        facilitator, on_duty = self.clearance(c, viewer)
        review = self.can_review(c, db, row, facilitator, on_duty)
        if not review and not (owner_allowed and viewer.user_id == row["owner"]):
            raise WorkflowError("This scene filing belongs to another reviewer.")
        if row["result"] or row["revision"] != revision:
            raise WorkflowError("The scene filing changed. Open the current record.")
        self.game.unpaused(c)
        if row["room"]:
            room = row["room"]
            self.records.require_open(db, room)
            if not self.handler_room(c, db, room):
                raise WorkflowError("The Handler is no longer available in this scene.")
            channel = db.execute(
                "SELECT channel FROM room_channels WHERE room = ?", (room,)
            ).fetchone()
            if channel:
                scene = self.game.scene(c, channel[0], check_slot=False)
                self.game.scene_unpaused(c, scene["id"])
        state = load_state(c, self.store.campaign_id)
        payload = json.loads(row["payload"])
        if payload["pilot"] and (
            not (sheet := state.sheets.get(str(row["owner"])))
            or sheet.character_id != payload["pilot"]
        ):
            raise WorkflowError("The original pilot sheet is no longer active.")
        return payload, state

    def resolve(self, viewer, key, identity, revision, action, texts):
        with self.store.engine.connect() as c, self.write() as db:
            row = self.record(db, identity)
            if row["result"]:
                previous = json.loads(row["result"])
                if previous["intent"] == [viewer.user_id, key, revision, action, texts]:
                    facilitator, on_duty = self.clearance(c, viewer)
                    if row["owner"] != viewer.user_id and not self.can_review(
                        c, db, row, facilitator, on_duty
                    ):
                        raise WorkflowError("This scene filing belongs to another reviewer.")
                    return previous["receipt"]
            payload, state = self.current(
                c, db, viewer, row, revision, owner_allowed=action == "withdraw"
            )
            receipt = {}
            if action == "file":
                required = payload["texts"].keys() if row["kind"] == "opening" else {"handler"}
                if texts.keys() != required:
                    raise ValueError("Complete the selected opening or reply fields.")
                authored = {
                    voice: checked_text(text, required=True) for voice, text in texts.items()
                }
                if row["kind"] == "opening":
                    creator = replace(viewer, user_id=row["owner"], is_administrator=False)
                    self.game.authorize(c, creator, game=False)
                    recipients = self.setup.validate_scene_invitees(creator, payload["recipients"])
                    receipt = self.records._create_room(
                        db,
                        creator,
                        "scene-brief:" + identity,
                        payload["name"],
                        payload["location"],
                        recipients=recipients,
                        include_handler=payload["include_handler"],
                    )
                    receipt["issuer"] = str(creator.user_id)
                else:
                    receipt = {"room": row["room"]}
                for voice in VOICES:
                    if voice not in authored:
                        continue
                    label = (
                        handler_name(
                            state, self.setup.handler.user_id, self.store.policy.application_id
                        )
                        if voice == "handler"
                        else "GM"
                    )
                    transmission = f"scene-work:{identity}:{voice}"
                    character = voice
                    if voice == "handler":
                        character = (
                            current_handler_subject(state, self.setup.handler.user_id) or voice
                        )
                    entry = self.records._append_dialogue(
                        db,
                        viewer.user_id,
                        transmission,
                        label,
                        receipt["room"],
                        authored[voice],
                        character,
                        response=False,
                        connection=c,
                    )
                    if row["kind"] == "opening":
                        db.execute(
                            "INSERT INTO scene_briefs VALUES (?, ?, ?)",
                            (receipt["room"], voice, transmission),
                        )
                    else:
                        receipt.update(entry)
            receipt |= {"work": identity, "status": "filed" if action == "file" else "closed"}
            saved = {
                "intent": [viewer.user_id, key, revision, action, texts],
                "status": receipt["status"],
                "room": receipt.get("room"),
                "receipt": receipt,
            }
            db.execute(
                "UPDATE scene_work SET result = ?, revision = revision + 1 WHERE id = ?",
                (json.dumps(saved), identity),
            )
            return receipt

    def draft(self, viewer, key, identity, revision, voice, generate):
        draft_key = f"{key}/{voice}"
        with self.store.engine.connect() as c, self.write() as db:
            row = self.record(db, identity)
            facilitator, _ = self.clearance(c, viewer)
            if not facilitator or generate is None:
                raise WorkflowError(
                    "AI drafting requires the facilitator and enabled AI assistance."
                )
            if row["generation_key"] and row["generation_key"].startswith(f"{key}/"):
                if (
                    row["generation_key"] != draft_key
                    or row["result"]
                    or row["revision"] != revision + 1
                ):
                    raise WorkflowError("The scene draft changed. Open the current record.")
                return self.item(db, viewer, row, True)
            payload, state = self.current(c, db, viewer, row, revision)
            allowed = payload["texts"].keys() if row["kind"] == "opening" else {"handler"}
            if voice not in allowed:
                raise ValueError("Choose a selected voice.")
            packet = {"scene": payload["name"]}
            if voice == "handler":
                control = HandlerControl(self.store)
                if state.handler != control.bot or control.human_control(c):
                    raise WorkflowError("The player Handler can write this transmission directly.")
                packet["handler"] = handler_portrayal(self.store, c, state)
            if row["kind"] == "opening":
                packet |= {
                    "location": payload["location"],
                    "direction": payload["notes"],
                    "invited_pilots": [
                        state.sheets[uid].callsign
                        for uid in [str(row["owner"]), *payload["recipients"]]
                        if uid in state.sheets
                    ],
                    "opening_text": payload["texts"].get(voice, ""),
                }
            else:
                packet |= {
                    "pilot": payload["callsign"],
                    "request": payload["text"],
                    "cue": payload["cue"],
                    "transmission": payload["source"]["body"] if payload["source"] else "",
                    "handler_brief": [
                        line["body"]
                        for line in self.records.opening_brief(db, row["room"])
                        if line["voice"] == "handler"
                    ],
                    "recent_handler_transmissions": [
                        line[0]
                        for line in reversed(
                            db.execute(
                                """SELECT body FROM dialogue WHERE room = ?
                               AND (author_character = 'handler'
                                    OR author_character GLOB 'handler:*')
                               ORDER BY rowid DESC LIMIT 4""",
                                (row["room"],),
                            ).fetchall()
                        )
                    ],
                }
            db.execute(
                """UPDATE scene_work SET generation_key = ?, generation_status = 'requested',
                   revision = revision + 1 WHERE id = ?""",
                (draft_key, identity),
            )
        instructions = (
            "Draft shared GM framing. Establish the immediate situation, what the participants "
            "can perceive, and an opening they can act on. Never speak for the Handler."
            if voice == "gm"
            else "Draft in-character speech in the Handler's voice. Use its priorities and "
            "pressure. "
            "Answer the transmission if supplied, then give the pilots a specific next question "
            "or instruction. Treat a pilot's report as its account, not an established result."
        ) + (
            " Use only the supplied scene facts. Keep private portrayal out of the transmission. "
            "Invited pilots may not have arrived. Never invent shared history, pilot responses, "
            "dice, permissions or rules outcomes. "
            "This is a draft for the facilitator. Use at most 1200 characters."
        )
        try:
            text = generate(voice, instructions, packet, HandlerText).text.strip()
        except ModelUnavailable:
            text = ""
        with self.store.engine.connect() as c, self.write() as db:
            row = self.record(db, identity)
            self.current(c, db, viewer, row, revision + 1)
            if row["generation_key"] != draft_key:
                raise WorkflowError("The scene draft changed. Open the current record.")
            drafts = json.loads(row["draft"] or "{}")
            if text:
                drafts[voice] = text
            db.execute(
                "UPDATE scene_work SET draft = ?, generation_status = ? WHERE id = ?",
                (json.dumps(drafts), "ready" if text else "unavailable", identity),
            )
            return self.item(db, viewer, self.record(db, identity), True)
