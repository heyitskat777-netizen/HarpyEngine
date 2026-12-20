"""Signed, synthetic handoff from the requesting Pilot to one existing native grant."""

import json
import os
import subprocess
from http import HTTPStatus
from pathlib import Path

import pytest
from test_activity_scene_work import WORK, resolve
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_ordinary_handler_reply import (
    ASK,
    OPTIONS,
    TEXT,
    enable_handler,
    ledger,
    log_calls,
    prepare,
    set_clock,
    wait_for,
)


def prepare_grant(host, lead, query, room, original):
    change_control(host, lead, query, CONFIG.handler_user_id)
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    (target,) = [row["ref"] for row in book["targets"] if row["ref"]["entity"] == original]
    grant = request(
        host,
        SETUP + "/handler-play-start" + desk,
        lead,
        {"revision": book["revision"], "targets": [target], "room": room, "play": "escalate"},
    )
    change_control(host, lead, query, CONFIG.client_id)
    return grant["id"]


@pytest.mark.parametrize("interruption", [None, "withdraw", "stop_resume", "crash", "wrong_target"])
def test_one_addressed_report_can_file_only_its_original_escalation(tmp_path, interruption):
    runtime, query, _, question, _ = prepare(tmp_path)
    mode = {
        "withdraw": "escalation-hold",
        "stop_resume": "escalation-hold",
        "crash": "escalation-crash",
    }.get(interruption, "escalation")
    with role_activity(tmp_path, ordinary_handler=mode, **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        if interruption == "wrong_target":
            other_room = request(
                host,
                SETUP + "/room-create" + query,
                lead,
                {"name": "Separate inspection", "location": "Hangar Deck", "include_handler": True},
            )["room"]
            request(
                host,
                SETUP + "/room-post" + query,
                lead,
                {"target": other_room, "text": "I open the other inspection station."},
            )
            prepare_grant(host, lead, query, other_room, CONFIG.handler_user_id)
        else:
            grant = prepare_grant(host, lead, query, question["room"], CONFIG.invited_user_id)
        data = question | {"cue": "report", "allow_handler_escalation": True}
        if interruption == "wrong_target":
            denied = request(host, ASK + query, pilot, data, HTTPStatus.CONFLICT)
            assert "original Pilot" in denied["error"]
            assert not ledger(runtime) and not log_calls(runtime)
            return
        request(
            host, ASK + query, pilot, data | {"source": question["source"] + 1}, HTTPStatus.CONFLICT
        )
        saved = request(host, ASK + query, pilot, data, key="addressed-escalation")
        assert request(host, ASK + query, pilot, data, key="addressed-escalation") == saved
        request(host, ASK + query, pilot, data, HTTPStatus.CONFLICT, key="duplicate-escalation")
        work = saved["work"]
        set_clock(runtime, 1620)
        if interruption in ("withdraw", "stop_resume"):
            wait_for(lambda: ledger(runtime), lambda rows: rows == ((work, "claimed", None),))
            if interruption == "withdraw":
                request(host, WORK + "/resolve" + query, pilot, resolve(work, 0, {}, "withdraw"))
            else:
                path = "/api/activity/safety" + query
                for paused in (True, False):
                    revision = request(host, path, pilot)["revision"]
                    request(host, path, pilot, {"pause": paused, "revision": revision})
            (runtime / "ordinary-release").touch()
            wait_for(lambda: ledger(runtime), lambda rows: rows == ((work, "blocked", None),))
            assert request(host, SETUP + query, pilot)["handler_notices"] == []
            return

        notices = wait_for(
            lambda: request(host, SETUP + query, pilot)["handler_notices"], lambda rows: bool(rows)
        )
        assert [notice["id"] for notice in notices] == [grant]
        assert notices[0]["play"] == "escalate" and notices[0]["state"] == "complete"
        assert notices[0]["detail"] == "The open hatch is now the immediate priority."
        assert not request(host, SETUP + query, lead).get("handler_notices", [])
        if interruption == "crash":
            assert ledger(runtime) == ((work, "claimed", None),)

    with role_activity(tmp_path, ordinary_handler="escalation", **OPTIONS) as host:
        pilot = login(host, "invited")
        wait_for(lambda: ledger(runtime), lambda rows: rows == ((work, "committed", None),))
        assert request(host, SETUP + query, pilot)["handler_notices"] == notices
        assert request(host, ASK + query, pilot, data, key="addressed-escalation") == saved
        assert log_calls(runtime) == [work]


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run the isolated Activity browser check with HARPY_ACTIVITY_HANDLER_BROWSER=1.",
)
def test_browser_pilot_consents_to_one_prepared_escalation(tmp_path):
    runtime, query, _, question, _ = prepare(tmp_path)
    with role_activity(tmp_path, ordinary_handler="escalation", **OPTIONS) as host:
        lead = enable_handler(host, query)
        grant = prepare_grant(host, lead, query, question["room"], CONFIG.invited_user_id)
        fixture = {
            **host,
            "runtime": str(runtime),
            "campaign": query.removeprefix("?campaign="),
            "guild": CONFIG.guild_id,
            "application": CONFIG.client_id,
            "users": {"invited": CONFIG.invited_user_id},
            "rooms": {
                "private": {
                    "title": "Inspection station",
                    "id": question["room"],
                    "transmission": question["source"],
                }
            },
            "grant": grant,
            "transmission": TEXT,
            "time": 1500,
        }
        path = tmp_path / "escalation-browser.json"
        path.write_text(json.dumps(fixture), encoding="utf-8")
        browser = Path(__file__).with_name("verify-handler-activity.cjs")
        result = subprocess.run(
            ["node", str(browser), str(path), "escalation"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
