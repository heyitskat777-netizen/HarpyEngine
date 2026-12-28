"""Exercise scene DMs through real Activity endpoints on a synthetic Discord relay."""

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http import HTTPStatus
from threading import Event, Thread
from types import SimpleNamespace
from uuid import UUID, uuid4

import discord
import pytest
from activity_maintenance import Gate
from campaign_inbox import (
    DELIVERY_WINDOW,
    SCENE_ACTIVITY,
    SCENE_NOTICES,
    SCENE_REMINDER,
    SCENE_UPDATE,
    InboxNotices,
    deliver_notices,
    deliver_one,
    scan_notices,
    send_notice,
)
from scene_notifications import REMINDER_DELAY
from test_activity_introduction import attach_sheets, file_handler
from test_campaign_inbox import CAMPAIGN, ROLE, SECOND, sent_message
from test_campaign_role_access import CONFIG, keep_legacy_setup, request, role_activity
from test_facilitator_handler_sheet import SETUP, ZERO, prepare_handler_campaign
from test_handler_pilot_view import login

SETTINGS = "/api/activity/scene-updates"
NOW = 1_790_000_000
LEAD, PILOT, OTHER = CONFIG.handler_user_id, CONFIG.invited_user_id, CONFIG.other_user_id


def write_record(path, data):
    staging = path.with_suffix(".pending")
    staging.write_text(json.dumps(data), encoding="utf-8")
    staging.replace(path)


def fixture_protected_rooms(runtime):
    """Supply a synthetic protected audience. The native worker still files the roll."""
    import sqlalchemy as sa

    from girlframe.database import tables
    from girlframe.services import m3_scene_requisitions

    native_audience = m3_scene_requisitions.audience
    fixture = runtime / "protected-test-room.json"

    def audience(c, store, scene):
        if fixture.is_file() and store.policy.sandbox.is_relative_to(runtime):
            config = json.loads(fixture.read_bytes())
            if config["campaign"] == store.campaign_id:
                scenes = tables.m2["m2_scenes"]
                channel = c.scalar(
                    sa.select(scenes.c.channel_id).where(
                        scenes.c.campaign_id == store.campaign_id,
                        scenes.c.id == scene,
                    )
                )
                with closing(
                    sqlite3.connect(store.policy.sandbox / "activity-records.sqlite3")
                ) as db:
                    if db.execute(
                        "SELECT 1 FROM room_channels WHERE room = ? AND channel = ?",
                        (config["room"], channel),
                    ).fetchone():
                        return int(LEAD), int(PILOT)
        return native_audience(c, store, scene)

    m3_scene_requisitions.audience = audience


def offline_delivery(runtime):
    """Drive production scan, claim and send logic without a Discord connection."""

    @contextmanager
    def commands(
        config,
        registry,
        token,
        provision,
        *,
        inbox_notices,
        notice_pending,
        scan_interactions,
        **kwargs,
    ):
        stop = Event()
        timestamp = NOW
        inbox_notices.clock = lambda: timestamp

        async def deliver(options):
            sent = []
            scan_interactions()

            async def fetch_member(recipient):
                uid = str(recipient)

                async def send(message, **parameters):
                    assert parameters["allowed_mentions"].to_dict() == {"parse": []}
                    if uid in options.get("blocked", ()):
                        raise discord.Forbidden(SimpleNamespace(status=403, reason="blocked"), "")
                    sent.append({"kind": item[1], "record": item[2], "to": uid, "body": message})
                    return sent_message()

                return SimpleNamespace(
                    bot=False,
                    pending=False,
                    send=send,
                    get_role=lambda _: None if uid in options.get("revoked", ()) else True,
                )

            guild = SimpleNamespace(fetch_member=fetch_member)
            bot = SimpleNamespace(
                activity_id=int(config.client_id),
                get_guild=lambda _: guild,
                target=SimpleNamespace(id=int(config.guild_id)),
            )
            while (item := inbox_notices.claim()) is not None:
                await deliver_one(bot, registry, inbox_notices, notice_pending, item)
            return sent

        def run():
            nonlocal timestamp
            while not stop.wait(0.01):
                for control in runtime.glob("scene-dm-*.request"):
                    result = control.with_suffix(".result")
                    if result.exists():
                        continue
                    options = json.loads(control.read_bytes())
                    timestamp = options["at"]
                    try:
                        write_record(result, {"sent": asyncio.run(deliver(options))})
                    except Exception as error:
                        write_record(result, {"error": repr(error)})

        worker = Thread(target=run, daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join(timeout=10)

    return commands


def dispatch(tmp_path, when, **options):
    from test_handler_scene_choices import wait_for

    control = tmp_path / "role-runtime" / f"scene-dm-{uuid4()}.request"
    result = control.with_suffix(".result")
    write_record(control, {"at": when} | options)
    done = wait_for(
        lambda: [json.loads(result.read_bytes())] if result.exists() else [],
        lambda _: True,
    )
    assert "error" not in done, done
    return [item for item in done["sent"] if item["kind"] in (*SCENE_NOTICES, SCENE_UPDATE)]


def setup_campaign(host):
    lead, pilot, outside = (login(host, role) for role in ("handler", "invited", "other"))
    campaign = request(host, "/api/campaigns", lead)["campaigns"][0]["id"]
    query = "?campaign=" + campaign
    prepare_handler_campaign(host, lead, pilot, query)
    return lead, pilot, outside, query


def open_room(host, query, owner, name, *, second=None, handler=False):
    room = request(
        host,
        SETUP + "/room-create" + query,
        owner,
        {"name": name, "include_handler": handler},
    )["room"]
    if second is not None:
        token, uid = second
        invite = request(
            host,
            SETUP + "/scene-invite" + query,
            owner,
            {"room": room, "recipient": uid},
        )
        request(
            host,
            SETUP + "/scene-invite-decision" + query,
            token,
            {"id": invite["id"], "decision": "accept"},
        )
    return room


def post(host, query, author, room, text, *, key=None):
    return request(
        host,
        SETUP + "/room-post" + query,
        author,
        {"target": room, "text": text},
        key=key,
    )["entry"]


def test_activity_scene_notifications_repeat_only_after_a_same_scene_reply(tmp_path):
    opts = dict(bot_handler=True, session_zero_setup=True, scene_dms=True)
    with role_activity(tmp_path, **opts) as host:
        lead, pilot, outside, query = setup_campaign(host)
        campaign = str(UUID(query.split("=")[1]))
        settings = SETTINGS + query
        initial = request(host, settings, lead)
        assert initial == {"revision": 0, "enabled": True}
        assert request(host, SETUP + query, lead)["can_configure_scene_updates"]
        assert not request(host, SETUP + query, pilot)["can_configure_scene_updates"]
        request(host, settings, pilot, status=HTTPStatus.FORBIDDEN)
        request(host, settings, pilot, initial, HTTPStatus.FORBIDDEN)
        request(host, settings, lead, initial | {"enabled": 0}, HTTPStatus.BAD_REQUEST)
        paused = request(host, settings, lead, initial | {"enabled": False})
        assert request(host, settings, lead, initial | {"enabled": False}) == paused
        room = open_room(host, query, pilot, "Restricted drill", second=(lead, LEAD))
        prior = post(host, query, pilot, room, "PRE-ACTIVATION SOURCE")
        enabled = request(host, settings, lead, paused | {"enabled": True})
        request(host, settings, lead, initial | {"enabled": False}, HTTPStatus.CONFLICT)
        path = next((tmp_path / "role-runtime").glob("activity-inbox-notices-*.sqlite3"))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                """INSERT INTO notices (campaign, kind, record, recipient, created, next_attempt)
                   VALUES (?, ?, 'legacy-digest', ?, ?, ?)""",
                (campaign, SCENE_UPDATE, LEAD, NOW, NOW),
            )
        assert dispatch(tmp_path, NOW) == []
        with closing(sqlite3.connect(path)) as db:
            assert db.execute(
                "SELECT outcome FROM notices WHERE kind = ?", (SCENE_UPDATE,)
            ).fetchone() == ("skipped",)
        request(host, f"/api/rooms/{room}/transcript" + query, outside, status=HTTPStatus.FORBIDDEN)
        lead_character = request(host, SETUP + query, lead)["sheet_reset"]["character"]
        request(
            host,
            SETUP + "/share-intel" + query,
            pilot,
            {"room": room, "recipients": [lead_character], "text": "Private intel copy."},
        )
        assert dispatch(tmp_path, NOW) == []
        late_room = open_room(host, query, pilot, "Late arrival")
        post(host, query, pilot, late_room, "Only the author has entered so far.")
        invite = request(
            host, SETUP + "/scene-invite" + query, pilot, {"room": late_room, "recipient": LEAD}
        )["id"]
        request(
            host,
            SETUP + "/scene-invite-decision" + query,
            lead,
            {"id": invite, "decision": "accept"},
        )
        assert dispatch(tmp_path, NOW) == []
        secret = "@everyone PRIVATE SCENE TEXT"
        key = str(uuid4())
        first = post(host, query, pilot, room, secret, key=key)
        assert post(host, query, pilot, room, secret, key=key) == first > prior
        late = post(host, query, pilot, room, "Second line in the same unanswered stretch.")
        (alert,) = dispatch(tmp_path, NOW + 1)
        assert alert["kind"] == SCENE_ACTIVITY and alert["to"] == LEAD
        assert alert["record"] == f"{room}:{first}"
        assert request(host, SETUP + query, lead)["scene_dm_status"][room] == {"alert": "sent"}
        assert room not in request(host, SETUP + query, pilot)["scene_dm_status"]
        assert "https://discord.com/channels/" in alert["body"]
        assert all(text not in alert["body"] for text in (secret, "Restricted drill", room))
        mark = f"/api/rooms/{room}/read" + query
        request(host, mark, outside, {"through": late}, HTTPStatus.FORBIDDEN)
        request(host, mark + "&next=1", lead, {"through": late}, HTTPStatus.FORBIDDEN)
        assert request(host, mark, lead, {"through": late}) == {"through": late}
        elsewhere = open_room(host, query, lead, "Another scene")
        post(host, query, lead, elsewhere, "This reply is in a different scene.")
        assert dispatch(tmp_path, NOW + REMINDER_DELAY // 2) == []
        post(host, query, pilot, room, "The first deadline still applies.")
        restart_room = open_room(
            host, query, pilot, "Dispatch survives restart", second=(lead, LEAD)
        )
        saved = post(host, query, pilot, restart_room, "New activity committed before restart.")

    with role_activity(tmp_path, **opts) as host:
        lead, pilot = (login(host, role) for role in ("handler", "invited"))
        assert request(host, settings, lead) == enabled
        assert request(host, SETUP + query, lead)["scene_read_positions"] == {room: late}
        (restored,) = dispatch(tmp_path, NOW + REMINDER_DELAY)
        assert (
            restored["kind"] == SCENE_ACTIVITY and restored["record"] == f"{restart_room}:{saved}"
        )
        request(host, SETUP + "/room-end" + query, pilot, {"room": restart_room})
        (reminder,) = dispatch(tmp_path, NOW + REMINDER_DELAY + 1)
        assert reminder["kind"] == SCENE_REMINDER and reminder["to"] == LEAD
        assert reminder["record"] == alert["record"] and secret not in reminder["body"]
        assert request(host, SETUP + query, lead)["scene_dm_status"][room] == {
            "alert": "sent",
            "reminder": "sent",
        }
        assert dispatch(tmp_path, NOW + REMINDER_DELAY * 3) == []
        reply = post(host, query, lead, room, "Acknowledged.")
        assert room not in request(host, SETUP + query, lead)["scene_dm_status"]
        (advance,) = dispatch(tmp_path, NOW + REMINDER_DELAY * 3 + 1)
        assert advance["to"] == PILOT and advance["record"] == f"{room}:{reply}"
        post(host, query, pilot, room, "Responding before my reminder.")
        (new_stretch,) = dispatch(tmp_path, NOW + REMINDER_DELAY * 3 + 2)
        assert new_stretch["to"] == LEAD and new_stretch["record"] != alert["record"]
        request(host, SETUP + "/room-end" + query, pilot, {"room": room})
        assert dispatch(tmp_path, NOW + REMINDER_DELAY * 5) == []


def test_introduction_notice_uses_approved_audience_and_human_handler_is_eligible(tmp_path):
    opts = dict(bot_handler=True, session_zero_setup=True, scene_dms=True)
    with role_activity(tmp_path, **opts) as host:
        lead, pilot, outside, query = setup_campaign(host)
        with pytest.MonkeyPatch.context() as monkeypatch:
            keep_legacy_setup(tmp_path, monkeypatch, query.removeprefix("?campaign="))
        # A human controlling the Handler can receive dialogue intended for that role
        # even when their own pilot has not joined this scene.
        state = request(host, ZERO + query, lead)
        request(
            host,
            ZERO + "-handler-control" + query,
            lead,
            {
                "revision": state["handler_controller"]["revision"],
                "controller": LEAD,
            },
        )
        room = open_room(host, query, pilot, "Handler attendance", handler=True)
        post(host, query, pilot, room, "Report for the Handler.")
        (alert,) = dispatch(tmp_path, NOW)
        assert alert["to"] == LEAD
        speech = "/api/activity/handler-speech" + query + "&perspective=handler"
        request(host, speech, lead, {"room": room, "text": "Handler replies in the same scene."})
        assert dispatch(tmp_path, NOW + 1, revoked=[PILOT]) == []
        assert dispatch(tmp_path, NOW + REMINDER_DELAY + 1) == []
        request(host, SETUP + "/room-end" + query, pilot, {"room": room})
        paused_room = open_room(host, query, pilot, "Paused scene", handler=True)
        post(host, query, pilot, paused_room, "Hold this dispatch.")
        safety = "/api/activity/safety" + query
        status = request(host, safety, pilot)
        request(host, safety, pilot, {"revision": status["revision"], "pause": True})
        assert dispatch(tmp_path, NOW + REMINDER_DELAY + 1) == []
        status = request(host, safety, pilot)
        request(host, safety, pilot, {"revision": status["revision"], "pause": False})
        request(host, SETUP + "/room-end" + query, pilot, {"room": paused_room})
        state = request(host, ZERO + query, lead)
        request(
            host,
            ZERO + "-handler-control" + query,
            lead,
            {
                "revision": state["handler_controller"]["revision"],
                "controller": CONFIG.client_id,
            },
        )
        file_handler(host, lead, query)
        attach_sheets(host, (lead, pilot), query)
        state = request(host, ZERO + query, lead)
        intro = request(
            host,
            ZERO + "-open" + query,
            lead,
            {
                "revision": state["revision"],
                "introduction": "Private briefing.",
                "days": 2,
            },
        )["room"]
        (opening_alert,) = dispatch(tmp_path, NOW + REMINDER_DELAY + 2)
        assert opening_alert["to"] == PILOT and opening_alert["record"].startswith(f"{intro}:")
        assert "Private briefing." not in opening_alert["body"]
        request(
            host, f"/api/rooms/{intro}/transcript" + query, outside, status=HTTPStatus.FORBIDDEN
        )
        (character,) = request(
            host,
            "/api/activity/impersonate" + query + "&room=" + intro,
            lead,
        )["characters"]
        request(
            host,
            "/api/activity/impersonate" + query,
            lead,
            {
                "room": intro,
                "character": character["id"],
                "text": "A second private Handler briefing.",
            },
        )
        assert dispatch(tmp_path, NOW + REMINDER_DELAY + 3) == []
        post(host, query, pilot, intro, "I acknowledge the briefing.")
        assert dispatch(tmp_path, NOW + REMINDER_DELAY + 4, blocked=[LEAD]) == []
        assert dispatch(tmp_path, NOW + REMINDER_DELAY * 3) == []


def test_delivery_rechecks_scope_after_discord_membership_request():
    sent = []
    still_pending = True

    async def send(message, **options):
        sent.append(message)
        return sent_message()

    async def fetch_member(recipient):
        nonlocal still_pending
        assert recipient == int(SECOND)
        still_pending = False
        return SimpleNamespace(
            bot=False, pending=False, get_role=lambda identity: identity == ROLE, send=send
        )

    binding = SimpleNamespace(
        id=CAMPAIGN, guild_id="222", role_id=str(ROLE), name="TLW", channel_id="333"
    )
    registry = SimpleNamespace(bindings=lambda *_: [binding])
    bot = SimpleNamespace(
        activity_id=111,
        target=SimpleNamespace(id=222),
        get_guild=lambda _: SimpleNamespace(fetch_member=fetch_member),
    )
    item = CAMPAIGN, SCENE_REMINDER, "room:1", SECOND
    assert asyncio.run(send_notice(bot, registry, item, lambda *_: still_pending)) == "skipped"
    assert not sent


def test_unknown_ack_retries_same_nonce_and_only_one_poller_claims(tmp_path):
    now = NOW
    notices = InboxNotices(tmp_path / "outbox.sqlite3", clock=lambda: now)
    notices.file(CAMPAIGN, SCENE_ACTIVITY, "room:1", [SECOND])
    # A queued notice must survive a restart longer than the retry window.
    now += REMINDER_DELAY
    duplicate = InboxNotices(notices.path, clock=lambda: now)
    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(pool.map(lambda queue: queue.claim(), (notices, duplicate)))
    assert claimed.count(None) == 1
    item = next(row for row in claimed if row)
    accepted = {}
    calls = []

    async def send(message, *, nonce, **options):
        calls.append(nonce)
        if nonce not in accepted:
            accepted[nonce] = sent_message()
            raise TimeoutError("Discord accepted the DM before acknowledgment was lost.")
        return accepted[nonce]

    async def fetch_member(_recipient):
        return SimpleNamespace(bot=False, pending=False, get_role=lambda _: True, send=send)

    binding = SimpleNamespace(
        id=CAMPAIGN, guild_id="222", role_id=str(ROLE), name="TLW", channel_id=None
    )
    registry = SimpleNamespace(bindings=lambda *_: [binding])
    bot = SimpleNamespace(
        activity_id=111,
        target=SimpleNamespace(id=222),
        get_guild=lambda _: SimpleNamespace(fetch_member=fetch_member),
    )
    with pytest.raises(TimeoutError):
        asyncio.run(deliver_one(bot, registry, notices, lambda *_: True, item))
    now += 29
    assert duplicate.claim() is None
    now += 1
    assert duplicate.claim() == item
    asyncio.run(deliver_one(bot, registry, duplicate, lambda *_: True, item))
    assert len(calls) == 2 and len(accepted) == 1
    with closing(sqlite3.connect(notices.path)) as db:
        assert db.execute("SELECT outcome, next_attempt FROM notices").fetchone() == ("sent", now)
    assert notices.claim_cleanup() is None
    assert notices.claim() is None
    notices.file(CAMPAIGN, SCENE_ACTIVITY, "room:2", [SECOND])
    assert notices.claim()[2] == "room:2"
    now += DELIVERY_WINDOW + 1
    assert duplicate.claim() is None


def test_scene_roll_receipts_alert_public_audience_and_count_visible_replies(tmp_path):
    from test_handler_scene_choices import wait_for

    opts = dict(
        bot_handler=True,
        session_zero_setup=True,
        scene_dms=True,
        rolls=[(4, 4)],
    )
    with role_activity(tmp_path, **opts) as host:
        lead, pilot, outside, query = setup_campaign(host)
        activity = SETUP + query

        def roll_keep(room, context):
            for viewer in (lead, pilot):
                request(host, SETUP + "/enter-scene" + query, viewer, {"room": room})
            profile = request(host, activity + "&scene=" + room, lead)
            keep = profile["active_scene"]["keep"]
            form = {
                "room": room,
                "context": context,
                "confirmed": True,
                "character_revision": keep["character_revision"],
            }
            key = str(uuid4())
            started = request(host, SETUP + "/keep-start" + query, lead, form, key=key)
            transcript = f"/api/rooms/{room}/transcript" + query
            receipt = wait_for(
                lambda: request(host, transcript, pilot)["receipts"],
                lambda row: row["id"] == started["action_id"] and row["roll"] is not None,
            )
            assert request(host, SETUP + "/keep-start" + query, lead, form, key=key) == started
            return receipt, transcript

        settings = SETTINGS + query
        disabled = request(host, settings, lead, {"revision": 0, "enabled": False})
        prior = open_room(host, query, pilot, "Earlier drill", second=(lead, LEAD))
        roll_keep(prior, "This public roll happened while scene alerts were paused.")
        request(host, settings, lead, disabled | {"enabled": True})
        assert dispatch(tmp_path, NOW) == []

        room = open_room(host, query, pilot, "Public relay drill", second=(lead, LEAD))
        first = post(host, query, pilot, room, "Can you handle the feedback?")
        (question,) = dispatch(tmp_path, NOW)
        assert question["to"] == LEAD and question["record"] == f"{room}:{first}"
        receipt, transcript = roll_keep(room, "I keep calm through the feedback.")
        assert receipt["state"] != "complete"
        request(host, transcript, outside, status=HTTPStatus.FORBIDDEN)
        (notice,) = dispatch(tmp_path, NOW + 1)
        assert notice["kind"] == SCENE_ACTIVITY and notice["to"] == PILOT
        assert notice["record"].startswith(f"{room}:roll:")
        assert all(text not in notice["body"] for text in ("keep calm", "Keep Your Head", "4 + 4"))
        (own_choice,) = receipt["pending"]
        assert own_choice["kind"] == "tag_window"
        request(
            host,
            SETUP + "/keep-choice" + query,
            pilot,
            {
                "room": room,
                "id": own_choice["id"],
                "role": "pilot",
                "revision": own_choice["revision"],
                "answer": {"options": ["pass"]},
            },
        )
        assert dispatch(tmp_path, NOW + 2) == []

        protected = open_room(host, query, pilot, "Protected room", second=(lead, LEAD))
        first_private = post(host, query, pilot, protected, "Please check in.")
        (original,) = dispatch(tmp_path, NOW + 3)
        assert original["to"] == LEAD and original["record"] == f"{protected}:{first_private}"
        runtime = tmp_path / "role-runtime"
        campaign = str(UUID(query.removeprefix("?campaign=")))
        write_record(
            runtime / "protected-test-room.json", {"campaign": campaign, "room": protected}
        )
        private, _ = roll_keep(protected, "This roll is filed to a protected audience.")
        with closing(
            sqlite3.connect(
                runtime
                / "playtest-campaigns"
                / f"activity-{UUID(campaign).hex}"
                / "missions.sqlite3"
            )
        ) as db:
            recipients = db.execute(
                """SELECT json_extract(body_json, '$.private_recipient') FROM m2_outbox
                   WHERE action_id = ? AND json_extract(body_json, '$.kind') = 'receipt'""",
                (private["id"],),
            ).fetchall()
        assert {str(uid) for (uid,) in recipients} == {LEAD, PILOT}
        assert dispatch(tmp_path, NOW + 4) == []

    with role_activity(tmp_path, **opts) as host:
        # The public Play answered the first scene. The protected receipt did not.
        assert dispatch(tmp_path, NOW + REMINDER_DELAY) == []
        (reminder,) = dispatch(tmp_path, NOW + REMINDER_DELAY + 1)
        assert reminder["kind"] == SCENE_REMINDER and reminder["to"] == PILOT
        assert reminder["record"] == notice["record"]
        (reminder,) = dispatch(tmp_path, NOW + REMINDER_DELAY + 3)
        assert reminder["kind"] == SCENE_REMINDER and reminder["to"] == LEAD
        assert reminder["record"] == original["record"]
        assert dispatch(tmp_path, NOW + 2 * REMINDER_DELAY) == []


def test_reserved_maintenance_blocks_scene_scans_and_discord_claims(tmp_path):
    clock = [100.0]
    gate = Gate(tmp_path / "gate.sqlite3", clock=lambda: clock[0])
    base, target = "a" * 40, "b" * 40
    epoch = gate.start(base, 123, None)
    gate.heartbeat(epoch)
    gate.confirm_empty()
    clock[0] += 2
    reservation = gate.reserve(target, 1, current=base)
    assert reservation
    notices = InboxNotices(tmp_path / "outbox.sqlite3", clock=lambda: clock[0])
    notices.file(CAMPAIGN, SCENE_ACTIVITY, "room:roll:1", [SECOND])

    async def check():
        entered = asyncio.Event()
        checks = 0

        @contextmanager
        def guarded():
            nonlocal checks
            with gate.work(defer=True) as allowed:
                yield allowed
            checks += 1
            if checks == 2:
                entered.set()

        async def ready():
            pass

        def unexpected(*args):
            pytest.fail("Maintenance should block both reading for alerts and sending.")

        bot = SimpleNamespace(wait_until_ready=ready)
        jobs = [
            asyncio.create_task(scan_notices(bot, unexpected, guarded)),
            asyncio.create_task(deliver_notices(bot, None, notices, unexpected, guarded)),
        ]
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    asyncio.run(check())
    with closing(sqlite3.connect(notices.path)) as db:
        assert db.execute("SELECT first_attempt, outcome FROM notices").fetchone() == (None, None)
