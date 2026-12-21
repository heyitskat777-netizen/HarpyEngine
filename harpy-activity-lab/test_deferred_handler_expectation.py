"""Signed approval and release, then one choice on the exact native effect."""

import json
from http import HTTPStatus

import pytest
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_ordinary_handler_reply import (
    OPTIONS,
    enable_handler,
    log_calls,
    prepare,
    set_clock,
    wait_for,
)

EFFECT = {
    "account": "Record the condition of the hatch.",
    "detail": "File one tally.",
    "stakes": "The next shift needs the original tally.",
}


def prepare_expectation(host, query, room, lead):
    change_control(host, lead, query, CONFIG.handler_user_id)
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    (target,) = [
        row["ref"] for row in book["targets"] if row["ref"]["entity"] == CONFIG.invited_user_id
    ]
    grant = request(
        host,
        SETUP + "/handler-play-start" + desk,
        lead,
        {"revision": book["revision"], "targets": [target], "room": room, "play": "expectation"},
    )
    path = "/api/activity/handler-expectation/" + grant["id"] + query
    command = EFFECT | {"action": "approve", "room": room, "revision": grant["game_revision"]}
    return grant, path, command


def model_calls(runtime):
    path = runtime / "expectation-calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize(
    "interrupt",
    [None, "withdraw", "stop", "handoff", "floor", "expire", "wait", "during", "resume"],
)
def test_signed_expectation_is_an_exact_revocable_handoff(tmp_path, interrupt):
    runtime, query, _, question, _ = prepare(tmp_path)
    room = question["room"]

    def read_notices(host, viewer):
        return request(host, SETUP + query, viewer).get("handler_notices", [])

    with role_activity(tmp_path, ordinary_handler="expectation", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, stranger = (login(host, code) for code in ("invited", "other"))
        grant, path, command = prepare_expectation(host, query, room, lead)
        request(host, path, pilot, command, HTTPStatus.CONFLICT)
        request(host, path, lead, command | {"room": "elsewhere"}, HTTPStatus.CONFLICT)
        approval = request(host, path, lead, command, key="original-approval")
        assert approval["status"] == "approved"
        assert request(host, path, lead, command, key="original-approval") == approval
        request(host, path, lead, command | {"detail": "File a substitute."}, HTTPStatus.CONFLICT)
        release = {"action": "release", "approval": approval["approval"]}
        request(host, path, pilot, release, HTTPStatus.CONFLICT)
        assert not read_notices(host, pilot)
        assert not model_calls(runtime)

        change_control(host, lead, query, CONFIG.client_id)
        assert not read_notices(host, pilot)
        request(host, path, stranger, status=HTTPStatus.FORBIDDEN)
        request(host, path, stranger, release, HTTPStatus.CONFLICT)
        request(host, path, lead, release, HTTPStatus.CONFLICT)
        request(host, path, pilot, release | {"approval": "wrong"}, HTTPStatus.CONFLICT)
        preview = request(host, path, pilot)
        assert preview["status"] == "approved"
        assert {field: preview["effect"][field] for field in EFFECT} == EFFECT
        assert request(host, path, pilot, release, key="original-release") == {"status": "released"}
        assert request(host, path, pilot, release, key="original-release") == {"status": "released"}
        assert not read_notices(host, pilot)

        if interrupt == "withdraw":
            assert request(host, path, lead, release | {"action": "withdraw"}) == {
                "status": "withdrawn"
            }
        elif interrupt == "stop":
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": pause, "revision": revision})
        elif interrupt == "handoff":
            change_control(host, lead, query, CONFIG.handler_user_id)
            change_control(host, lead, query, CONFIG.client_id)
        elif interrupt == "floor":
            request(
                host,
                SETUP + "/room-post" + query,
                pilot,
                {"target": room, "text": "The next shift already left."},
            )

    # Reopen before the approved job is ready. No in-memory claim is needed.
    set_clock(runtime, 2101 if interrupt == "expire" else 1620)
    mode = {"wait": "expectation-wait", "during": "expectation-hold", "resume": "expectation-crash"}
    with role_activity(
        tmp_path, ordinary_handler=mode.get(interrupt, "expectation"), **OPTIONS
    ) as host:
        lead, pilot, stranger = (login(host, code) for code in ("handler", "invited", "other"))
        if interrupt == "during":
            wait_for(lambda: model_calls(runtime), bool)
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": pause, "revision": revision})
            (runtime / "ordinary-release").touch()
        expected = {
            None: "filed",
            "withdraw": "withdrawn",
            "wait": "waiting",
            "resume": "chosen",
        }.get(interrupt, "blocked")
        result = wait_for(
            lambda: request(host, path, lead), lambda body: body["status"] == expected
        )
        if interrupt not in (None, "resume"):
            assert not read_notices(host, pilot)
            request(host, path, pilot, release, HTTPStatus.CONFLICT)
            assert model_calls(runtime) == (
                [list(EFFECT.values())] if interrupt in ("wait", "during") else []
            )
            return
        assert not read_notices(host, stranger)
        assert request(host, path, pilot, release, key="original-release") == {"status": "released"}
        if interrupt == "resume":
            assert not read_notices(host, pilot)

    with role_activity(tmp_path, ordinary_handler="expectation", **OPTIONS) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))
        filed = wait_for(lambda: request(host, path, pilot), lambda body: body["status"] == "filed")
        assert filed["receipt"]["id"] == grant["id"]
        if interrupt is None:
            assert filed == result
        notices = read_notices(host, pilot)
        assert [(row["id"], row["play"], row["state"]) for row in notices] == [
            (grant["id"], "expectation", "complete")
        ]
        assert {field: notices[0][field] for field in EFFECT} == EFFECT
        assert not read_notices(host, lead)
    assert model_calls(runtime) == [list(EFFECT.values())]
    assert not log_calls(runtime)
