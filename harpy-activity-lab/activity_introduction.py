"""File the approved opening in Scenes and keep Handler suggestions private until review."""

import json
from datetime import datetime
from hashlib import sha256

import sqlalchemy as sa
from activity_artwork import current_handler_subject
from activity_campaign_bible import ActivityCampaignBible
from handler_control import HandlerControl
from pydantic import Field

from girlframe.ai.contracts import Contract
from girlframe.ai.model_transport import ModelUnavailable
from girlframe.database import tables
from girlframe.engine.m3_handler_consequences import active_handler
from girlframe.engine.session_zero import HandlerProfile
from girlframe.services import campaign_time_history as calendar
from girlframe.services import session_zero_opening as intro
from girlframe.services.campaign_difficulty import EVENT, opening
from girlframe.services.campaign_time import CampaignTimeService
from girlframe.services.m2_state import load_state
from girlframe.services.m3_handler_creation import HandlerCreationService
from girlframe.services.onboarding import WorkflowError
from girlframe.services.session_zero import INTRO_POST

INTRO_BRIEF = (
    "Draft the Handler's opening briefing as in-character speech of at most 1200 "
    "characters. Use the shared Session Zero plan, starting Strain and Handler portrayal. "
    "Give each named pilot one pointed question grounded in its shared worksheet or "
    "sheet, so the Handler has a clear reply to follow up on. Respect their agency. "
    "Keep worksheet intimacies and Handler-only details private. Invent no events, mission "
    "results, rolls, or mechanical changes."
    " Let the Handler's voice show through one specific, grounded sign of care or tension."
)

SUGGESTION = "activity.introduction_suggestion"
INTRO_WRITES = {
    "session-zero-intro-draft",
    "session-zero-intro-file",
    "session-zero-day-proposal",
    "session-zero-bible-consent",
    "session-zero-bible-retry",
    "session-zero-bible-approve",
}


class HandlerText(Contract):
    text: str = Field(min_length=1, max_length=1200)


def handler_name(state, owner, application):
    persona = state.handler_persona
    if persona and persona.owner == owner and persona.draft.name:
        return persona.draft.name
    return "HarpyEngine" if owner == application else "Handler"


def handler_portrayal(store, c, state):
    persona = state.handler_persona
    if not persona or persona.owner != state.handler:
        raise WorkflowError("File HarpyEngine's Handler sheet before requesting a draft.")
    draft = persona.draft
    actor = active_handler(state)
    notes = HandlerCreationService(store).active_notes(c, state, actor) if actor else None
    return {
        "name": draft.name,
        "playbook": persona.playbook,
        "appearance": draft.appearance,
        "outfit": draft.outfit,
        "background": draft.background,
        "portrayal": notes.model_dump(mode="json") if notes else {},
    }


class ActivityIntroduction:
    def __init__(self, session_zero, setup, provider=None, bible_provider=None):
        self.zero = session_zero.service
        self.channel = session_zero.channel
        self.setup = setup
        self.store = setup.store
        self.records = setup.records
        self.provider = provider
        self.bible = ActivityCampaignBible(self, bible_provider)

    def _operator(self, c, viewer, current):
        self.zero._group_member(c, viewer, current)
        if self.zero._opening_operator(c, current) != viewer.user_id:
            raise WorkflowError("The approved introduction operator must file this record.")

    def _handler(self, c, current):
        state = load_state(c, self.store.campaign_id)
        if self.zero._ready_handler(
            c, current
        ) != self.store.policy.application_id or HandlerControl(self.store).human_control(c):
            raise WorkflowError("Use the player Handler's own briefing.")
        return handler_portrayal(self.store, c, state)

    @staticmethod
    def _cast(record):
        return tuple(
            uid
            for uid in record.audience
            if not record.facilitator_only or uid != record.facilitator
        )

    def _day_preview(self, c, viewer, record, anchor):
        room = self.records.introduction_room(record.scene)
        if room is None or room["archived_at"] is None:
            raise WorkflowError("End the Cadre introduction in Scenes before advancing the day.")
        if self.records.active_group_rooms(self._cast(record)):
            raise WorkflowError("Close the cadre's open scenes before advancing the day.")
        time = CampaignTimeService(self.store)
        cut = intro.next_day_cut(c, time, anchor, record)
        preview, _ = time._preview(c, viewer, cut)
        if preview["blockers"]:
            raise WorkflowError("Resolve the pending scene or rules work before advancing.")
        return preview

    def _context(self, c, viewer, current, kind, expected):
        self._operator(c, viewer, current)
        self.setup.game.unpaused(c)
        handler = self._handler(c, current)
        record = opening(c, self.store.campaign_id)
        if kind == "brief":
            if record is not None:
                raise WorkflowError("The introduction has already opened.")
            self.zero._expect(current, expected)
            self.zero.require_introduction_ready(c, viewer, current)
            sheet = self.zero.worksheet(c, viewer, expected)
            packet = {
                "handler": handler,
                "difficulty": sheet["difficulty"],
                "goals": sheet["goals"],
                "starting_scenario": sheet["starting_scenario"],
                "pilots": [
                    {key: value for key, value in pilot.items() if key != "id"}
                    for pilot in sheet["pilots"]
                ],
                "planned_ai_pilots": sheet["ai_pilots"],
            }
            basis = [current.revision, current.plan_proposal, packet]
        else:
            if record is None:
                raise WorkflowError("Open the introduction first.")
            preview = self._day_preview(c, viewer, record, expected)
            next_day = preview["target"]["position"]["day"]
            packet = {
                "handler": handler,
                "day": next_day - 1,
                "proposed_day": next_day,
                "first_mission_day": record.first_mission_day,
                "scene_status": "The cadre's introductory scenes are filed.",
            }
            basis = [record.scene, preview["token"], packet]
        digest = sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()
        return digest, packet

    def _saved(self, c, viewer, kind, basis):
        row = (
            c.execute(
                calendar.query(self.store.campaign_id, SUGGESTION)
                .where(
                    tables.events.c.actor_id == str(viewer.user_id),
                    sa.func.json_extract(tables.events.c.payload_json, "$.kind") == kind,
                    sa.func.json_extract(tables.events.c.payload_json, "$.basis") == basis,
                    sa.func.json_extract(tables.events.c.payload_json, "$.status") == "ready",
                )
                .order_by(tables.events.c.seq.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        return {"id": row["id"], "text": json.loads(row["payload_json"])["text"]} if row else None

    def _suggest(self, viewer, key, kind, expected):
        if self.provider is None:
            raise WorkflowError("Configure a Handler model before requesting an AI draft.")
        command = f"activity-introduction:{kind}:{key}"
        with self.store.transaction() as c:
            basis, packet = self._context(c, viewer, self.zero._latest(c), kind, expected)
            prior = list(
                c.execute(
                    calendar.query(self.store.campaign_id, SUGGESTION)
                    .where(tables.events.c.command_key == command)
                    .order_by(tables.events.c.event_index.desc())
                ).mappings()
            )
            if prior:
                result = json.loads(prior[0]["payload_json"])
                if prior[0]["actor_id"] != str(viewer.user_id) or result["basis"] != basis:
                    raise WorkflowError("The introduction changed. Request a new draft.")
                return {
                    "id": prior[0]["id"],
                    "status": result["status"],
                    **({"text": result["text"]} if "text" in result else {}),
                }
            self.store._audit(
                c,
                viewer.user_id,
                command,
                SUGGESTION,
                {"kind": kind, "basis": basis, "status": "drafting"},
            )
        instructions = (
            INTRO_BRIEF
            if kind == "brief"
            else "As the Handler, recommend the given day in one or two short sentences. "
            "The scenes are closed. Give a reason tied to the Handler's duties and the schedule. "
            "You are asking the facilitator to approve; you cannot advance time, resolve scenes, "
            "or offer a mission. Do not invent what happened in a closed scene."
        )
        try:
            text = self.provider(instructions, packet, HandlerText).text.strip()
        except ModelUnavailable:
            text = ""
        with self.store.transaction() as c:
            fresh, _ = self._context(c, viewer, self.zero._latest(c), kind, expected)
            if fresh != basis:
                raise WorkflowError("The review context changed. Request a fresh draft.")
            result = {"kind": kind, "basis": basis, "status": "ready" if text else "unavailable"}
            if text:
                result["text"] = text
            saved = self.store._audit(c, viewer.user_id, command, SUGGESTION, result, event_index=1)
            return {"id": saved, "status": result["status"], "text": text}

    def _check_suggestion(self, c, viewer, current, kind, expected, identity):
        basis, _ = self._context(c, viewer, current, kind, expected)
        saved = self._saved(c, viewer, kind, basis)
        if not saved or saved["id"] != identity:
            raise WorkflowError("This draft is out of date. Review the current opening record.")

    def _file(self, viewer, *, location=None, announce=False):
        campaign = self.store.campaign_id
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            current = self.zero._latest(c)
            self._operator(c, viewer, current)
            record = opening(c, campaign)
            anchor = calendar.anchor(c, campaign)
            if record is None or anchor is None:
                raise WorkflowError("The introductory window is no longer open.")
            saved = self.records.introduction_room(record.scene)
            recipients = [uid for uid in self._cast(record) if uid != record.handler]
            if saved:
                return {
                    "room": saved["id"],
                    "notice_recipients": recipients if saved["archived_at"] is None else [],
                }
            if not record.single_intro_scene and anchor[1].position.day >= record.first_mission_day:
                raise WorkflowError("The introductory window is no longer open.")
            event, _ = next(calendar.history(c, campaign, EVENT))
            state = load_state(c, campaign)
            label = handler_name(state, record.handler, self.store.policy.application_id)
            if (
                isinstance(current.handler, HandlerProfile)
                and current.handler.member == record.handler
                and label == "Handler"
            ):
                label = current.handler.name
            stamp = int(datetime.fromisoformat(event["created_utc"]).timestamp())
            subject = current_handler_subject(state, record.handler) or "handler"
            entries = [(record.handler, label, record.introduction, event["id"], stamp, subject)]
            for row, post in calendar.history(c, campaign, INTRO_POST):
                actor = row["actor_id"]
                if post["scene"] != record.scene or int(actor) not in self._cast(record):
                    continue
                sheet = state.sheets.get(actor)
                entries.append(
                    (
                        int(actor),
                        post["author"],
                        post["text"],
                        row["id"],
                        int(datetime.fromisoformat(row["created_utc"]).timestamp()),
                        sheet.character_id if sheet and sheet.callsign == post["author"] else None,
                    )
                )
            room = self.records.file_introduction(
                viewer,
                record.scene,
                record.location or location or "Foundation briefing room",
                record.audience,
                entries,
                announce=announce,
                channel=record.channel if record.single_intro_scene else None,
                connection=c,
            )
            return {"room": room, "notice_recipients": recipients}

    def view(self, viewer, projection):
        if not projection.get("in_group"):
            return
        projection["intro_scene_flow"] = True
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            current = self.zero._latest(c)
            operator = viewer.user_id == self.zero._opening_operator(c, current)
            record = opening(c, self.store.campaign_id)
            if record is not None and viewer.user_id in record.audience:
                room = self.records.introduction_room(record.scene)
                projection["introduction_room"] = room
                if record.single_intro_scene:
                    projection["can_file_introduction"] = bool(operator and room is None)
                    self.bible.view(c, viewer, record, room, projection)
                    return
                in_intro = projection["opening_day"] < record.first_mission_day
                projection["can_file_introduction"] = bool(operator and in_intro and room is None)
                if not room or not projection["can_advance_introduction"]:
                    return
                kind, expected = "advance", projection["opening_anchor"]
                try:
                    self._day_preview(c, viewer, record, expected)
                except WorkflowError as error:
                    projection["intro_advance_blocker"] = str(error)
                    return
            elif projection.get("can_open_introduction"):
                kind, expected = "brief", current.revision
            else:
                return
            if kind == "brief" and projection.get("bot_managed") and self.provider is None:
                projection["intro_ai_blocker"] = "Configure a Handler model in AI setup to draft."
            if self.provider is not None and projection.get("bot_managed"):
                try:
                    basis, _ = self._context(c, viewer, current, kind, expected)
                except WorkflowError as error:
                    projection["intro_ai_blocker"] = str(error)
                    return
                projection["intro_ai_available"] = True
                projection["intro_ai_suggestion"] = self._saved(c, viewer, kind, basis)

    def perform(self, viewer, key, route, data, fallback):
        if route == "session-zero-bible-consent":
            return self.bible.consent(viewer, key, data)
        if route == "session-zero-bible-retry" and not data:
            return self.bible.generate(viewer, retry_key=key)
        if route == "session-zero-bible-approve":
            return self.bible.approve(viewer, key, data)
        if (
            route == "session-zero-intro-draft"
            and data.keys() == {"revision"}
            and type(data["revision"]) is int
        ):
            return self._suggest(viewer, key, "brief", data["revision"])
        if (
            route == "session-zero-day-proposal"
            and data.keys() == {"anchor"}
            and isinstance(data["anchor"], str)
        ):
            return self._suggest(viewer, key, "advance", data["anchor"])
        if route == "session-zero-intro-file" and not data:
            return self._file(viewer)
        if route == "session-zero-open":
            if (
                not {"revision", "introduction"} <= data.keys()
                or data.keys() - {"revision", "introduction", "days", "location", "draft"}
                or type(data["revision"]) is not int
                or ("days" in data and type(data["days"]) is not int)
                or not isinstance(data["introduction"], str)
            ):
                raise ValueError("Use the current introduction form.")
            location = data.get("location")
            if location is not None:
                if not isinstance(location, str) or len(location.strip()) > 80:
                    raise ValueError("Use a scene location of at most 80 characters.")
                location = location.strip() or None
            draft = data.get("draft")
            if draft is not None and not isinstance(draft, str):
                raise ValueError("Choose the exact saved draft.")
            receipt = self.zero.complete(
                viewer,
                key,
                data["revision"],
                self.channel,
                data["introduction"],
                data.get("days"),
                reuse_empty=True,
                location=location,
                verify_draft=(
                    lambda c, current: self._check_suggestion(
                        c, viewer, current, "brief", data["revision"], draft
                    )
                )
                if draft
                else None,
            )
            return receipt | self._file(viewer, announce=True)
        if route == "session-zero-post":
            with self.store.engine.connect() as c:
                record = opening(c, self.store.campaign_id)
                if record and self.records.introduction_room(record.scene):
                    raise WorkflowError("Post in the filed Cadre introduction scene.")
        if route == "session-zero-advance":
            anchor, proposal = data.get("anchor"), data.get("proposal")
            if (
                data.keys() - {"anchor", "proposal"}
                or not isinstance(anchor, str)
                or (proposal is not None and not isinstance(proposal, str))
            ):
                raise ValueError("Use the current day review.")

            def verify(c, record):
                if proposal:
                    self._check_suggestion(
                        c, viewer, self.zero._latest(c), "advance", anchor, proposal
                    )
                else:
                    self._day_preview(c, viewer, record, anchor)

            return self.zero.advance_opening(
                viewer, key, anchor, proposal=proposal, verify_day=verify
            )
        if route in INTRO_WRITES:
            raise ValueError("Use the current introduction review.")
        return fallback(data)


def upgrade_opening(setup):
    """Reconcile the existing pair before workers start. Never replay the opening."""
    import sqlite3
    from contextlib import closing

    from girlframe.services.campaign_difficulty import (
        PLAYABLE_OPENING,
        historical_mission,
        opening_record,
    )
    from girlframe.services.session_zero import SessionZeroService

    store = setup.store
    campaign = store.campaign_id
    with closing(sqlite3.connect(setup.records.path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        with store.transaction() as c:
            saved = opening_record(c, campaign)
            if not saved:
                return
            record, event = saved
            rows = db.execute(
                """SELECT i.room, r.owner, r.request_key, rc.channel FROM introduction_rooms i
                   LEFT JOIN rooms r ON r.id=i.room LEFT JOIN room_channels rc ON rc.room=i.room
                   LEFT JOIN scene_archives a ON a.room=i.room WHERE a.room IS NULL"""
            ).fetchall()
            if not rows:
                return
            error = WorkflowError("Opening bindings need review. No scene was migrated.")
            if len(rows) != 1:
                raise error
            ((room, owner, key, channel),) = rows
            if key != "introduction:" + record.scene or setup.records._opening(db, room) != (
                record.scene,
            ):
                raise error
            plan = calendar.booking(c, campaign, record.scene)
            if not plan or channel not in (None, record.channel):
                raise error
            if channel is not None and not plan.narrative_only:
                return
            zero = SessionZeroService(store)
            current = zero._latest(c)
            anchor = calendar.anchor(c, campaign)
            if historical_mission(c, campaign) or (
                not record.single_intro_scene
                and anchor
                and anchor[1].position.day >= record.first_mission_day
            ):
                return
            scene = setup.game.scene(c, record.channel, check_slot=False)
            group = {
                p[0] for p in db.execute("SELECT actor FROM participants WHERE room=?", (room,))
            }
            brief = db.execute(
                "SELECT request_key FROM dialogue WHERE room=? ORDER BY rowid LIMIT 1", (room,)
            ).fetchone()
            if (
                scene["id"] != record.scene
                or not anchor
                or not plan.start.order <= anchor[1].position.order <= plan.end.order
                or not zero._active_group(c, current)
                or (
                    not record.single_intro_scene
                    and (not plan.narrative_only or plan.end.day + 1 != record.first_mission_day)
                )
                or set(plan.participants) != set(ActivityIntroduction._cast(record))
                or not set(scene["participants"]) <= group | {record.handler}
                or group != set(record.audience)
                or group != set(current.members)
                or not current.plan_approved
                or current.plan_proposal != record.plan
                or setup.handler.user_id != record.handler
                or owner
                != (
                    record.facilitator
                    if record.handler == store.policy.application_id
                    else record.handler
                )
                or brief != (event,)
                or db.execute(
                    "SELECT 1 FROM room_channels WHERE channel=? AND room!=?",
                    (record.channel, room),
                ).fetchone()
            ):
                raise error
            # Append first. A restart between commits completes only the missing binding.
            if not record.single_intro_scene:
                store._audit(
                    c,
                    "system",
                    "adopt-opening:" + record.scene,
                    PLAYABLE_OPENING,
                    {"opening": event, "scene": record.scene, "day": anchor[1].position.day},
                )
            if plan.narrative_only:
                store._audit(
                    c,
                    "system",
                    "upgrade-opening:" + record.scene,
                    calendar.SCHEDULED,
                    {
                        "scene": record.scene,
                        "channel": record.channel,
                        "chapter": intro.CHAPTER,
                        "plan": plan.model_copy(update={"narrative_only": False}).model_dump(
                            mode="json"
                        ),
                    },
                    ruleset_version="timeline-v1",
                )
        if channel is None:
            db.execute("INSERT INTO room_channels VALUES (?,?)", (room, record.channel))
