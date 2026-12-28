"""Offline managed Handler SAY checks with the stock signed Activity opening."""

import sqlite3
from contextlib import closing
from http import HTTPStatus
from time import time
from uuid import UUID

import pytest
from activity_maintenance import Gate
from test_activity_scene_work import WORK, resolve, select_campaign
from test_campaign_role_access import CONFIG, keep_legacy_setup, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_ordinary_handler_reply import POLICY, enable_handler, set_clock, wait_for

OPENING = "The register is damp. Its tally is still unchecked."
LINE = "Foundation can take an unchecked tally. Keep your signature pending."
OPTIONS = {"bot_handler": True, "session_zero_setup": True}


def prepare(tmp_path, *, legacy=True):
    runtime = tmp_path / "role-runtime"
    with role_activity(tmp_path, **OPTIONS) as host:
        lead, pilot, query = select_campaign(host)
        if legacy:
            with pytest.MonkeyPatch.context() as monkeypatch:
                keep_legacy_setup(tmp_path, monkeypatch, query.removeprefix("?campaign="))
        pending = request(
            host,
            SETUP + "/room-create" + query,
            pilot,
            {
                "name": "Survey register",
                "location": "Hangar Deck",
                "include_handler": True,
                "recipients": [CONFIG.handler_user_id],
                "brief": {"texts": {"gm": OPENING}, "request_ai": False, "notes": ""},
            },
        )["work"]
        filed = request(host, WORK + "/resolve" + query, lead, resolve(pending, 0, {"gm": OPENING}))
        room = filed["room"]
        (invitation,) = request(host, SETUP + query, lead)["scene_invites"]
        request(
            host,
            SETUP + "/scene-invite-decision" + query,
            lead,
            {"id": invitation["id"], "decision": "accept"},
        )
        for actor in (pilot, lead):
            request(host, SETUP + "/enter-scene" + query, actor, {"room": room})
        other = next(
            item["id"]
            for item in request(host, "/api/campaigns", lead)["campaigns"]
            if item["id"] != query.split("=", 1)[1]
        )
    now = int(time())
    set_clock(runtime, now)
    return runtime, query, room, pending, other, now


def calls(runtime):
    journal = runtime / "opening-calls"
    return journal.read_text(encoding="utf-8").splitlines() if journal.exists() else []


def status(runtime, query, room):
    campaign = UUID(query.removeprefix("?campaign=")).hex
    store = runtime / "playtest-campaigns" / ("activity-" + campaign) / "activity-records.sqlite3"
    with closing(sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(
            "SELECT status, ready, line FROM handler_opening_replies WHERE room=?", (room,)
        ).fetchone()
        return row


def consent(host, path, viewer, *, value=True):
    current = request(host, path, viewer)
    return request(host, path, viewer, {"scope": current["scope"], "consent": value})


def test_managed_handler_uses_one_filed_opening_without_director(tmp_path):
    runtime, query, room, source, other, now = prepare(tmp_path)
    path = POLICY + "/" + room
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))
        assert not request(host, POLICY + query, lead)["enabled"]
        request(host, path + query, pilot, status=HTTPStatus.FORBIDDEN)
        request(host, POLICY + query, pilot, {"revision": 0, "enabled": True}, HTTPStatus.CONFLICT)
        enable_handler(host, query)
        # The reviewed-scene adapter is absent on this signed test host.
        assert request(host, "/api/activity/review-scenes" + query, lead)["scenes"] == []
        packet = request(host, path + query, pilot)
        assert packet["opening"] == source and packet["line"] is None
        request(
            host,
            path + query,
            pilot,
            {"scope": packet["scope"], "consent": True, "brief_recipient": "other"},
            HTTPStatus.BAD_REQUEST,
        )
        assert consent(host, path + query, lead) == {"consent": True}
        assert status(runtime, query, room) is None
        assert consent(host, path + query, pilot) == {"consent": True}
        assert status(runtime, query, room) == ("pending", now + 120, None)
        set_clock(runtime, now + 119)
        assert request(host, path + query, pilot)["line"] is None and calls(runtime) == []
        set_clock(runtime, now + 120)
        visible = wait_for(
            lambda: request(host, path + query, pilot), lambda data: data["line"] is not None
        )
        assert visible["line"]["line"] == LINE
        assert request(host, path + query, lead)["line"] == visible["line"]
        stranger = login(host, "other")
        request(host, path + query, stranger, status=HTTPStatus.FORBIDDEN)
        request(host, path + "?campaign=" + other, pilot, status=HTTPStatus.NOT_FOUND)
        ordinary = request(host, f"/api/rooms/{room}/transcript" + query, pilot)
        assert [entry["body"] for entry in ordinary["entries"]] == [OPENING]
        assert consent(host, path + query, pilot) == {"consent": True}
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        pilot = login(host, "invited")
        assert request(host, path + query, pilot) == visible
    assert status(runtime, query, room) == ("committed", now + 120, LINE)
    assert calls(runtime) == [source]
    assert not (runtime / "scene-model-calls.jsonl").exists()


@pytest.mark.parametrize("interrupt", ["floor", "withdraw", "stop_resume", "native_comms"])
def test_handler_opening_yields_and_keeps_one_claim_after_restart(tmp_path, interrupt):
    runtime, query, room, source, _, now = prepare(tmp_path)
    path = POLICY + "/" + room + query
    with role_activity(
        tmp_path,
        ordinary_handler="hold",
        scene_ai=interrupt == "native_comms",
        maintenance_posts=interrupt == "native_comms",
        **OPTIONS,
    ) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        if interrupt == "native_comms":
            policy = request(host, "/api/activity/ai-setup" + query, lead)["policy"]
            request(
                host,
                "/api/activity/ai-settings" + query,
                lead,
                {"revision": policy["revision"], "enabled": True},
            )
            scenes = request(host, "/api/activity/review-scenes" + query, pilot)["scenes"]
            (scene,) = [entry["id"] for entry in scenes if entry["label"] == "Survey register"]
            director = f"/api/director/{scene}/"
            current = request(host, director + "status" + query, pilot)
            request(
                host, director + "configure" + query, lead, {"revision": current["policy_revision"]}
            )
        consent(host, path, lead)
        consent(host, path, pilot)
        set_clock(runtime, now + 120)
        wait_for(lambda: calls(runtime), lambda seen: seen == [source])
        if interrupt == "floor":
            request(
                host,
                SETUP + "/room-post" + query,
                pilot,
                {"target": room, "text": "Hold the tally."},
            )
        elif interrupt == "withdraw":
            consent(host, path, pilot, value=False)
        elif interrupt == "native_comms":
            current = request(host, director + "status" + query, pilot)
            gate = Gate(runtime / "maintenance.sqlite3")
            input_path = director + "input" + query
            body = {
                "expected_scene_revision": current["scene_revision"],
                "speaker": "pilot",
                "text": "I have the tally. Keep the handover open.",
                "fictional_channel": "comms",
            }
            ignored = request(host, input_path, pilot, body | {"classification": "ooc"})
            assert ignored["input"]["status"] == "ignored_ooc"
            with gate.transaction() as db:
                assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 0
            accepted = request(host, input_path, pilot, body, key="synthetic-director-input")
            assert accepted["input"]["status"] == "accepted"
            assert (
                request(host, input_path, pilot, body, key="synthetic-director-input") == accepted
            )
            with gate.transaction() as db:
                assert db.execute("SELECT count(*) FROM player_post_accepted").fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM player_post_pending").fetchone()[0] == 0
        else:
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                current = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": pause, "revision": current})
        (runtime / "ordinary-release").touch()
        wait_for(lambda: status(runtime, query, room), lambda row: row[0] == "blocked")
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        pilot = login(host, "invited")
        assert request(host, path, pilot)["line"] is None
        assert status(runtime, query, room) == ("blocked", now + 120, None)
    assert calls(runtime) == [source]
    assert not (runtime / "scene-model-calls.jsonl").exists()
