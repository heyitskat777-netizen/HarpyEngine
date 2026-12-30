"""Exercise daily DMs through real Activity endpoints and a synthetic Discord relay."""

import asyncio
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import discord
import pytest
from campaign_inbox import DAILY_DIGEST, InboxNotices, deliver_one
from scene_notifications import SceneNotifications, digest_slot
from test_campaign_inbox import CAMPAIGN, ROLE, SECOND, sent_message
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP, prepare_handler_campaign
from test_handler_pilot_view import login
from test_ledger import OTHER as NATIVE_OTHER
from test_ledger import ledger as ledger
from test_ledger import seed

SETTINGS = "/api/activity/scene-updates"
# Use a future winter date so the synthetic clock starts after the host is created
# and does not cross a DST boundary during the multi-day fixture.
FIXTURE_YEAR = datetime.now(ZoneInfo("America/Chicago")).year + 1
NOW = int(datetime(FIXTURE_YEAR, 1, 15, 12, tzinfo=ZoneInfo("America/Chicago")).timestamp())
EVENING = NOW + 6 * 3600
DAY = 24 * 3600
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
    return [item for item in done["sent"] if item["kind"] == DAILY_DIGEST]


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


def test_daily_digest_uses_only_fresh_activity_for_the_original_audience(tmp_path):
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True, scene_dms=True) as host:
        lead, pilot, outside, query = setup_campaign(host)
        room = open_room(host, query, pilot, "Test shared scene", second=(lead, LEAD))
        solo = open_room(host, query, pilot, "Test private scene")
        assert dispatch(tmp_path, EVENING) == []
        assert dispatch(tmp_path, EVENING + DAY - 120) == []
        post(host, query, pilot, room, "Visible fixture post")
        post(host, query, pilot, solo, "Private fixture post")
        assert dispatch(tmp_path, EVENING + DAY - 1) == []
        sent = dispatch(tmp_path, EVENING + DAY)
        assert [dm["to"] for dm in sent] == [LEAD]
        assert sent[0]["body"] == (
            "Check HarpyEngine for new scene activity or work that needs your response."
        )
        assert request(host, SETUP + query, lead)["daily_digest_status"] == "sent"
        assert request(host, SETUP + query, pilot).get("daily_digest_status") is None
        assert dispatch(tmp_path, EVENING + DAY + 61) == []
        assert dispatch(tmp_path, EVENING + 2 * DAY) == []


def test_daily_slot_uses_campaign_timezone_and_skips_overnight():
    def at(value):
        return datetime.fromisoformat(value).timestamp()

    assert digest_slot(at("2026-03-07T23:59:59+00:00"), "America/Chicago") is None
    assert digest_slot(at("2026-03-08T00:00:00+00:00"), "America/Chicago")[0] == "2026-03-07"
    assert digest_slot(at("2026-03-08T23:00:00+00:00"), "America/Chicago")[0] == "2026-03-08"
    assert digest_slot(at("2026-03-08T23:15:00+00:00"), "America/Chicago") is None
    assert digest_slot(at("2026-03-09T01:00:00+00:00"), "America/Los_Angeles")[0] == "2026-03-08"


def fixture_delivery():
    sent = []
    mode = ["transient"]

    async def send(message, **_):
        sent.append(message)
        if mode[0] == "blocked":
            raise discord.Forbidden(SimpleNamespace(status=403, reason="blocked"), {"code": 50007})
        if mode[0] == "ambiguous":
            raise TimeoutError
        return sent_message()

    async def fetch(_):
        if mode[0] == "transient":
            raise OSError("fixture lookup failed")
        return SimpleNamespace(bot=False, pending=False, get_role=lambda _: True, send=send)

    bot = SimpleNamespace(
        target=SimpleNamespace(id=1),
        activity_id=2,
        get_guild=lambda _: SimpleNamespace(fetch_member=fetch),
    )
    registry = SimpleNamespace(
        bindings=lambda *_: [
            SimpleNamespace(id=key, guild_id="1", role_id=str(ROLE), name="private scope")
            for key in (CAMPAIGN, "9af87500-1f24-4ebd-98cf-8753e97806c6")
        ]
    )
    return bot, registry, mode, sent


def test_digest_outbox_retry_role_recheck_and_durable_cross_campaign_dedupe(tmp_path):
    clock = [EVENING]
    path = tmp_path / "digest.sqlite3"
    notices = InboxNotices(path, clock=lambda: clock[0])
    bot, registry, mode, sent = fixture_delivery()
    record = SceneNotifications.record(digest_slot(clock[0], "America/Chicago"))

    def pending(*_):
        return True

    notices.file(CAMPAIGN, DAILY_DIGEST, record, [SECOND])
    item = notices.claim()
    with pytest.raises(OSError):
        asyncio.run(deliver_one(bot, registry, notices, pending, item))
    assert notices.claim() is None
    assert sent == []
    clock[0] += 30
    mode[0] = "accepted"
    reopened = InboxNotices(path, clock=lambda: clock[0])
    assert reopened.claim() == item
    asyncio.run(deliver_one(bot, registry, reopened, pending, item))
    other = registry.bindings()[1].id
    reopened.file(other, DAILY_DIGEST, record, [SECOND])
    asyncio.run(deliver_one(bot, registry, reopened, pending, reopened.claim()))
    assert len(sent) == 1
    assert "private scope" not in sent[0]
    assert reopened.digest_checkpoint(SECOND, record) is None

    for offset, behavior, expected in (
        (1, "blocked", "unavailable"),
        (2, "ambiguous", "unconfirmed"),
    ):
        clock[0] = EVENING + offset * DAY
        record = SceneNotifications.record(digest_slot(clock[0], "America/Chicago"))
        mode[0] = behavior
        reopened.file(CAMPAIGN, DAILY_DIGEST, record, [SECOND])
        attempt = reopened.claim()
        if behavior == "ambiguous":
            with pytest.raises(TimeoutError):
                asyncio.run(deliver_one(bot, registry, reopened, pending, attempt))
        else:
            asyncio.run(deliver_one(bot, registry, reopened, pending, attempt))
        with closing(sqlite3.connect(path)) as db:
            assert db.execute(
                "SELECT outcome FROM notices WHERE record=? AND kind=?", (record, DAILY_DIGEST)
            ).fetchone() == (expected,)
        assert reopened.claim() is None


def test_native_pending_decision_repeats_daily_and_stops_when_resolved(
    tmp_path, monkeypatch, ledger
):
    import scene_notifications

    clock = [NOW]
    notices = InboxNotices(tmp_path / "digest.sqlite3", clock=lambda: clock[0])
    updates = SceneNotifications(notices, relay_channel=1)
    seed(ledger, NATIVE_OTHER)
    store = ledger
    campaign = store.campaign_id
    records = SimpleNamespace(path=tmp_path / "activity-records.sqlite3")
    with closing(sqlite3.connect(records.path)) as db, db:
        updates._prepare_records(db)

    setup = SimpleNamespace(
        store=store,
        records=records,
        game=SimpleNamespace(authorize=lambda *a, **kw: None, unpaused=lambda *_: None),
    )
    assert updates.view(campaign)["timezone"] == "America/Chicago"
    obligations = {("play", "fixture:1"), ("mission", "offer")}
    monkeypatch.setattr(
        scene_notifications,
        "pending_interactions",
        lambda *a: obligations if a[-1].user_id == NATIVE_OTHER.user_id else set(),
    )
    recipient = str(NATIVE_OTHER.user_id)

    def scan():
        slot = digest_slot(clock[0], "America/Chicago")
        updates.scan(setup, None, None, updates.policy(campaign), slot)
        return notices.claim()

    clock[0] = EVENING
    assert scan() is None
    clock[0] = EVENING + DAY - 60
    for kind, identity in obligations:
        notices.file(campaign, kind, identity, [recipient])
        notices.finish((campaign, kind, identity, recipient), "sent")
    clock[0] = EVENING + DAY
    assert scan() is None

    for day in (2, 3):
        clock[0] = EVENING + day * DAY
        item = scan()
        assert item[1] == DAILY_DIGEST and item[-1] == recipient
        assert updates.pending(setup, None, None, item)
        assert notices.start_digest_attempt(item)
        notices.finish(item, "sent")
        assert scan() is None

    obligations.clear()
    clock[0] += DAY
    assert scan() is None
