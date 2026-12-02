"""Daily scene digest fixtures with a real ledger and a synthetic Discord relay."""

import asyncio
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from types import SimpleNamespace

from activity_records import ActivityRecords
from campaign_inbox import SCENE_UPDATE, InboxNotices, SceneUpdateReady, SentDM, send_notice
from daily_scene_updates import DailySceneUpdates
from test_campaign_inbox import CAMPAIGN, ROLE, SECOND, sent_message
from test_campaign_role_access import request, role_activity
from test_facilitator_handler_sheet import SETUP, prepare_handler_campaign
from test_handler_creation import ready
from test_handler_pilot_view import login
from test_ledger import OTHER, PLAYER
from test_ledger import ledger as ledger

SETTINGS = "/api/activity/scene-updates"


def test_daily_threshold_excludes_own_read_archived_and_other_scenes(ledger, tmp_path):
    ready(ledger)
    records = ActivityRecords(tmp_path / "records.sqlite3", PLAYER.user_id)
    setup = SimpleNamespace(store=ledger, records=records, relay_member=lambda _viewer: False)
    notices = InboxNotices(tmp_path / "notices.sqlite3")
    updates = DailySceneUpdates(notices)
    campaign = ledger.campaign_id
    created = records.create_room(OTHER, "joined-scene", {"name": "Joined"})
    room = created["room"]
    invited = records.issue_scene_invite(OTHER, "joined-scene-invite", room, PLAYER.user_id)
    records.decide_scene_invite(PLAYER, invited["id"], "accept")
    other = records.create_room(OTHER, "unjoined-scene", {"name": "Private"})["room"]

    def post(author, target, key):
        return records.post_dialogue(author, key, "Pilot", target, "Report filed.", character=None)[
            "entry"
        ]

    baseline = post(OTHER, room, "prior-to-enabling")
    now = datetime(2026, 12, 2, 1, tzinfo=UTC)
    policy = {"enabled": True, "minimum": 2, "send_time": "01:15", "revision": 0}
    assert updates.save(campaign, policy, baseline, now=now)["revision"] == 1
    assert updates.save(campaign, policy, baseline, now=now)["revision"] == 1
    assert not updates.due(now)

    post(OTHER, other, "private-post")
    post(PLAYER, room, "own-post")
    archived = records.create_room(OTHER, "archived-scene", {"name": "Closed"})
    archived_id = archived["room"]
    invited = records.issue_scene_invite(
        OTHER, "archived-scene-invite", archived_id, PLAYER.user_id
    )
    records.decide_scene_invite(PLAYER, invited["id"], "accept")
    post(OTHER, archived_id, "should-not-count")
    records.archive(OTHER, archived_id, lambda *_: ({}, {}))
    first = post(OTHER, room, "first-unread")
    latest = post(OTHER, room, "second-unread")

    def scan(when):
        (schedule,) = updates.due(when)
        updates.scan_campaign(setup, schedule, when.date().isoformat())
        assert not updates.due(when)
        return schedule

    due = now + timedelta(minutes=15)
    schedule = scan(due)
    item = notices.claim()
    assert item[1] == SCENE_UPDATE and item[3] == str(PLAYER.user_id)
    assert updates.pending(setup, item) == SceneUpdateReady(2, 1)
    updates.scan_campaign(setup, schedule, due.date().isoformat())
    assert notices.claim() is None
    assert records.mark_scene_read(PLAYER, room, first) == first
    assert updates.pending(setup, item) is False
    notices.finish(item, "skipped")

    post(OTHER, room, "next-day-unread")
    updates = DailySceneUpdates(InboxNotices(notices.path))
    scan(due + timedelta(days=1))
    second = notices.claim()
    assert updates.pending(setup, second) == SceneUpdateReady(2, 1)
    notices.finish(second, "sent", SentDM("1", "2"))
    assert notices.claim_cleanup() is None
    assert records.scene_read_positions(PLAYER) == {room: first}
    scan(due + timedelta(days=2))
    assert notices.claim() is None
    records.mark_scene_read(PLAYER, room, latest)
    assert records.mark_scene_read(PLAYER, room, first) == latest


def test_delivery_rechecks_unread_after_discord_role_lookup():
    sent = []
    still_unread = True
    member = SimpleNamespace(
        bot=False, pending=False, get_role=lambda identifier: identifier == ROLE
    )

    async def send(message, **options):
        sent.append((message, options))
        return sent_message()

    member.send = send

    async def fetch_member(recipient):
        nonlocal still_unread
        assert recipient == int(SECOND)
        still_unread = False

        return member

    binding = SimpleNamespace(id=CAMPAIGN, guild_id="222", role_id=str(ROLE), name="TLW")
    registry = SimpleNamespace(bindings=lambda *_: [binding])
    guild = SimpleNamespace(fetch_member=fetch_member)
    bot = SimpleNamespace(
        activity_id=111, target=SimpleNamespace(id=222), get_guild=lambda _: guild
    )
    item = CAMPAIGN, SCENE_UPDATE, "digest-source", SECOND
    result = asyncio.run(
        send_notice(
            bot, registry, item, lambda *_: SceneUpdateReady(4, 2) if still_unread else False
        )
    )
    assert result == "skipped" and not sent
    result = asyncio.run(send_notice(bot, registry, item, lambda *_: SceneUpdateReady(4, 2)))
    assert isinstance(result, SentDM)
    message, options = sent[0]
    assert message == (
        "**TLW** — Daily scene update. 4 unread messages across 2 active scenes. "
        "Open Shift Handover in HarpyEngine to catch up."
    )
    assert options["allowed_mentions"].to_dict() == {"parse": []}


def test_facilitator_settings_and_recipient_read_cursor_survive_restart(tmp_path):
    opts = dict(bot_handler=True, session_zero_setup=True, inbox=True)
    with role_activity(tmp_path, **opts) as host:
        facilitator, pilot = (login(host, role) for role in ("handler", "invited"))
        query = "?campaign=" + request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        prepare_handler_campaign(host, facilitator, pilot, query)
        settings_path = SETTINGS + query
        initial = request(host, settings_path, facilitator)
        assert not initial["enabled"]
        assert request(host, SETUP + query, facilitator)["can_configure_scene_updates"]
        assert not request(host, SETUP + query, pilot)["can_configure_scene_updates"]
        request(host, settings_path, pilot, status=HTTPStatus.FORBIDDEN)
        changed = initial | {"enabled": True, "send_time": "18:30", "minimum": 3}
        request(host, settings_path, pilot, changed, HTTPStatus.FORBIDDEN)
        request(host, settings_path, facilitator, changed | {"minimum": 0}, HTTPStatus.BAD_REQUEST)
        saved = request(host, settings_path, facilitator, changed)
        assert saved["revision"] == initial["revision"] + 1
        request(host, settings_path, facilitator, changed | {"minimum": 2}, HTTPStatus.CONFLICT)

        room = request(host, SETUP + "/room-create" + query, pilot, {"name": "Shift log"})["room"]
        entry = request(
            host, SETUP + "/room-post" + query, pilot, {"target": room, "text": "Filed."}
        )["entry"]
        mark = f"/api/rooms/{room}/read" + query
        request(host, mark, facilitator, {"through": entry}, HTTPStatus.FORBIDDEN)
        request(host, mark, pilot, {"through": entry + 1}, HTTPStatus.FORBIDDEN)
        assert request(host, mark, pilot, {"through": entry}) == {"through": entry}
    with role_activity(tmp_path, **opts) as host:
        facilitator, pilot = (login(host, role) for role in ("handler", "invited"))
        assert request(host, settings_path, facilitator) == saved
        assert request(host, SETUP + query, pilot)["scene_read_positions"] == {room: entry}
        assert request(host, SETUP + query, facilitator)["scene_read_positions"] == {}
