"""Signed Activity verification of the shared native Brief recipient boundary."""

import sqlite3
from contextlib import closing
from http import HTTPStatus
from uuid import UUID

import pytest
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_managed_handler_scene import OPENING, OPTIONS, calls, prepare, status
from test_ordinary_handler_reply import POLICY, enable_handler, set_clock, wait_for

from girlframe.services.m3_handler_plays import MANAGED_SHARED_BRIEF


def native_events(runtime, query, grant):
    campaign = UUID(query.removeprefix("?campaign=")).hex
    path = runtime / "playtest-campaigns" / ("activity-" + campaign) / "missions.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(
            "SELECT id FROM events WHERE command_key=? AND kind='m3.handler_play_applied'",
            (MANAGED_SHARED_BRIEF + grant,),
        ).fetchall()


def file_target_grant(host, lead, query, room, recipients):
    change_control(host, lead, query, CONFIG.handler_user_id)
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    targets = [row["ref"] for row in book["targets"] if row["ref"]["entity"] in recipients]
    assert {target["entity"] for target in targets} == recipients
    result = request(
        host,
        SETUP + "/handler-play-start" + desk,
        lead,
        {"revision": book["revision"], "targets": targets, "room": room, "play": "brief"},
    )
    change_control(host, lead, query, CONFIG.client_id)
    return result["id"]


@pytest.mark.parametrize(
    "interrupt", [None, "wrong_target", "withdraw", "stop_resume", "role", "audience"]
)
def test_exact_addressed_pilots_own_the_shared_brief_receipt(tmp_path, interrupt):
    runtime, query, room, source, other, now = prepare(tmp_path)
    path = POLICY + "/" + room
    mode = "brief-hold" if interrupt in ("withdraw", "stop_resume", "role", "audience") else "brief"
    with role_activity(tmp_path, ordinary_handler=mode, **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, stranger = (login(host, code) for code in ("invited", "other"))
        recipients = {CONFIG.invited_user_id}
        if interrupt != "wrong_target":
            recipients.add(CONFIG.handler_user_id)
        grant = file_target_grant(host, lead, query, room, recipients)
        packet = request(host, path + query, pilot)
        decision = {"scope": packet["scope"], "brief": True, "consent": True}
        if interrupt == "wrong_target":
            assert "brief" not in packet
            error = request(host, path + query, pilot, decision, HTTPStatus.CONFLICT)
            assert "every original addressed Pilot" in error["error"]
            assert status(runtime, query, room) is None
            assert calls(runtime) == []
            assert not native_events(runtime, query, grant)
            return
        assert packet["brief"] is True and packet["opening"] == source and packet["line"] is None
        request(host, path + query, stranger, status=HTTPStatus.FORBIDDEN)
        request(host, path + "?campaign=" + other, pilot, status=HTTPStatus.NOT_FOUND)
        assert request(host, path + query, pilot, decision) == {"consent": True}
        assert status(runtime, query, room) is None
        assert calls(runtime) == []
        assert request(host, path + query, lead, decision) == {"consent": True}
        assert request(host, path + query, lead, decision) == {"consent": True}
        set_clock(runtime, now + 120)
        wait_for(lambda: calls(runtime), lambda seen: seen == [source])
        if mode == "brief-hold":
            if interrupt == "withdraw":
                request(host, path + query, pilot, decision | {"consent": False})
            elif interrupt == "role":
                change_control(host, lead, query, CONFIG.handler_user_id)
                change_control(host, lead, query, CONFIG.client_id)
            elif interrupt == "audience":
                invitation = request(
                    host,
                    SETUP + "/scene-invite" + query,
                    pilot,
                    {"room": room, "recipient": CONFIG.other_user_id},
                )
                request(
                    host,
                    SETUP + "/scene-invite-decision" + query,
                    stranger,
                    {"id": invitation["id"], "decision": "accept"},
                )
            else:
                safety = "/api/activity/safety" + query
                for pause in (True, False):
                    current = request(host, safety, pilot)
                    request(host, safety, pilot, {"pause": pause, "revision": current["revision"]})
            (runtime / "ordinary-release").touch()
            wait_for(lambda: status(runtime, query, room), lambda row: row[0] == "blocked")
            assert not native_events(runtime, query, grant)
            if interrupt == "audience":
                for actor in (pilot, lead, stranger):
                    request(host, path + query, actor, status=HTTPStatus.FORBIDDEN)
            else:
                assert request(host, path + query, lead)["line"] is None
                assert request(host, path + query, pilot)["line"] is None
            return
        visible = wait_for(
            lambda: request(host, path + query, pilot), lambda payload: payload["line"] is not None
        )
        assert visible["line"]["line"] == OPENING
        committed = native_events(runtime, query, grant)
        assert len(committed) == 1
        assert request(host, path + query, lead)["line"] == visible["line"]
        for actor in (pilot, lead, stranger):
            assert not request(host, SETUP + query, actor).get("handler_notices")
        request(host, path + query, stranger, status=HTTPStatus.FORBIDDEN)
        assert request(host, path + query, pilot, decision) == {"consent": True}

    with role_activity(tmp_path, ordinary_handler="brief", **OPTIONS) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))
        assert request(host, path + query, pilot) == visible
        assert request(host, path + query, lead)["line"] == visible["line"]
        request(host, path + query, pilot, decision | {"consent": False})
        for actor in (pilot, lead):
            assert request(host, path + query, actor)["line"] is None
            assert not request(host, SETUP + query, actor).get("handler_notices")
    assert calls(runtime) == [source]
    assert native_events(runtime, query, grant) == committed
