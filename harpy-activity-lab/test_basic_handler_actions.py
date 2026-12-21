"""Signed Activity ranked Orders and the original base Sensor answer variants."""

import json
from http import HTTPStatus

import pytest
from basic_handler_actions import RULES
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_discovery import RULE as DISCOVERY_RULE
from test_handler_discovery import debts, native, prepare, prepare_refusal, sandbox
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_ordinary_handler_reply import OPTIONS, enable_handler, set_clock, wait_for

from girlframe.engine.m2 import sensor_question_text

BASE = "/api/activity/handler-"
ORDER = "Record the reading at the near relay."
PRIVATE = "Synthetic private detail outside the requested Sensor answers."


def authorize_basic_fixture(runtime, query):
    path = sandbox(runtime, query) / "synthetic-policy.json"
    policy = json.loads(path.read_bytes())
    approval = policy["m3_approval"]
    assert (
        policy["sandbox"] == str(path.parent) and approval["reviewer"] == "synthetic fixture only"
    )
    approval.update(
        reviewer="Basic Handler signed synthetic fixture",
        reference="Original plain ranked order and base sensor response only",
        subsystems=sorted(set(approval["subsystems"]) | {"plays"}),
        activity_specialist_rules=sorted(
            set(approval.get("activity_specialist_rules", ())) | {*RULES.values(), DISCOVERY_RULE}
        ),
        native_risk_plays=sorted(set(approval.get("native_risk_plays", ())) | {"disobey_orders"}),
    )
    path.write_text(json.dumps(policy), encoding="utf-8")


def model_calls(runtime):
    path = runtime / "basic-handler-calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def preparations(host, query, lead, play, room):
    view = request(host, SETUP + query + "&perspective=handler", lead)
    return {
        identity: row
        for identity, row in view.get("handler_play_preparations", {}).items()
        if row["play"] == play and row["room"] == room
    }


def choice(host, token, query, room, role, kind):
    desk = query + "&perspective=handler" if role == "handler" else query

    def read():
        view = request(host, SETUP + desk + "&scene=" + room, token)
        if role == "handler":
            return [r["choice"] for r in view["handler_choices"] if r["room"] == room]
        return [card for receipt in view["scene_mail"] for card in receipt["pending"]]

    return wait_for(lambda: next((r for r in read() if r["kind"] == kind), None), bool)


def respond(host, token, query, room, role, card, answer, status=HTTPStatus.OK):
    perspective = "&perspective=handler" if role == "handler" else ""
    return request(
        host,
        SETUP + "/scene-choice" + query + perspective,
        token,
        {
            "room": room,
            "role": role,
            "id": card["id"],
            "revision": card["revision"],
            "answer": answer,
        },
        status,
    )


def start_sensors(host, query, room, lead, pilot, wanted):
    scoped = query + "&scene=" + room
    view = request(host, SETUP + scoped, pilot)["active_scene"]["options"]["check_sensors"]
    action = request(
        host,
        SETUP + "/scene-start" + query,
        pilot,
        {
            "room": room,
            "play": "check_sensors",
            "context": PRIVATE,
            "confirmed": True,
            "character_revision": view["character_revision"],
            "target": None,
        },
    )
    for token, role in ((lead, "handler"), (pilot, "pilot")):
        tag = choice(host, token, query, room, role, "tag_window")
        respond(host, token, query, room, role, tag, {"options": ["pass"]})
    questions = choice(host, pilot, query, room, "pilot", "actor_sensors")
    respond(host, pilot, query, room, "pilot", questions, wanted)
    sensor = choice(host, lead, query, room, "handler", "handler_sensors")
    return action["action_id"], sensor


def approve_release(host, query, lead, pilot, play, grant, card, fields, *, outsider=None):
    path = BASE + play + "/" + grant + query
    approval = {"action": "approve", "room": card["room"], "revision": card["revision"], **fields}
    if outsider:
        request(host, path, outsider, approval, HTTPStatus.CONFLICT)
    approved = request(host, path, lead, approval, key="basic-original-approval")
    assert request(host, path, lead, approval, key="basic-original-approval") == approved
    request(host, path, pilot, status=HTTPStatus.FORBIDDEN)
    change_control(host, lead, query, CONFIG.client_id)
    preview = request(host, path, pilot)
    assert preview["status"] == "approved"
    if outsider:
        assert not request(host, SETUP + query, outsider)["handler_play_approvals"]
        request(host, path, outsider, status=HTTPStatus.FORBIDDEN)
    release = {"action": "release", "approval": approved["approval"]}
    if outsider:
        request(host, path, outsider, release, HTTPStatus.CONFLICT)
    assert request(host, path, pilot, release, key="basic-original-release") == {
        "status": "released"
    }
    assert request(host, path, pilot, release, key="basic-original-release") == {
        "status": "released"
    }
    request(host, path, pilot, release, HTTPStatus.CONFLICT, key="basic-duplicate-release")
    return path, release, preview


def native_filing(runtime, query, play, grant):
    return native(
        runtime,
        query,
        "SELECT actor_id, kind, id FROM events WHERE command_key=?",
        (f"handler-deferred-{play}:{grant}",),
    )


def test_managed_order_issues_ranked_once_and_only_pilot_responds(tmp_path):
    runtime, query, _, room = prepare(tmp_path)
    authorize_basic_fixture(runtime, query)
    with role_activity(tmp_path, ordinary_handler="order", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, outsider = (login(host, role) for role in ("invited", "other"))
        change_control(host, lead, query, CONFIG.handler_user_id)
        [(grant, card)] = preparations(host, query, lead, "order", room).items()
        path, _, preview = approve_release(
            host,
            query,
            lead,
            pilot,
            "order",
            grant,
            card,
            {"instruction": ORDER},
            outsider=outsider,
        )
        assert preview["approved_details"] == {"instruction": ORDER}
        assert not model_calls(runtime) and not native_filing(runtime, query, "order", grant)
        set_clock(runtime, 1620)
        filed = wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
        card = choice(host, pilot, query, room, "pilot", "order_response")
        order = request(host, SETUP + query + "&scene=" + room, pilot)["active_scene"]["options"][
            "receive_orders"
        ]
        assert ORDER in next(row for row in order["choices"] if row["id"] == card["id"])["prompt"]
        respond(
            host,
            outsider,
            query,
            room,
            "pilot",
            card,
            {"options": ["obedient"]},
            HTTPStatus.CONFLICT,
        )
        respond(host, pilot, query, room, "pilot", card, {"options": ["obedient"]})
        [(state, raw)] = native(
            runtime,
            query,
            "SELECT state, body_json FROM m2_actions WHERE id=?",
            (filed["receipt"]["action_id"],),
        )
        body = json.loads(raw)
        assert state == "complete" and body["result"]["response"] == "obedient"
        assert body["ranked_order"]["issuer"]["kind"] == "handler"
        assert body["ranked_order"]["target"]["entity"] == CONFIG.invited_user_id
    with role_activity(tmp_path, ordinary_handler="order", **OPTIONS) as host:
        assert request(host, path, login(host, "invited")) == filed
        assert model_calls(runtime) == [{"instruction": ORDER}]
        [(actor, kind, _)] = native_filing(runtime, query, "order", grant)
        assert (actor, kind) == (CONFIG.client_id, "m3.ranked_order_issued")


def test_ranked_order_refusal_still_requires_original_discovery_disclosure(tmp_path):
    runtime, query, _, room = prepare(tmp_path)
    authorize_basic_fixture(runtime, query)
    with role_activity(tmp_path, ordinary_handler="order", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        change_control(host, lead, query, CONFIG.handler_user_id)
        [(grant, card)] = preparations(host, query, lead, "order", room).items()
        path, _, _ = approve_release(
            host, query, lead, pilot, "order", grant, card, {"instruction": ORDER}
        )
        set_clock(runtime, 1620)
        filed = wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
    with role_activity(tmp_path, ordinary_handler="discovery", rolls=[(4, 5)], **OPTIONS) as host:
        lead, pilot = login(host, "handler"), login(host, "invited")
        parent, refusal, decision = prepare_refusal(
            host, runtime, query, room, lead, pilot, parent=filed["receipt"]
        )
        assert parent == filed["receipt"]["action_id"]
        change_control(host, lead, query, CONFIG.client_id)
        disclosure = BASE + "discovery/" + decision["id"] + query
        assert not debts(runtime, query, refusal)
        available = request(host, disclosure, pilot)
        assert available["order"] == ORDER and available["status"] == "available"
        request(host, disclosure, pilot, {"action": "disclose", "scope": available["scope"]})
        set_clock(runtime, 1740)
        read = wait_for(
            lambda: request(host, disclosure, pilot), lambda row: row["status"] == "filed"
        )
        assert read["native"] == refusal
        [debt] = debts(runtime, query, refusal)
        assert str(debt["owner"]) == CONFIG.invited_user_id


SENSOR_CASES = [
    pytest.param((3, 3), ["foundation_destination"], {}, "", id="low-listed"),
    pytest.param(
        (4, 5),
        ["foundation_destination"],
        {"q1": "Is the inspection gate lit?"},
        "",
        id="mid-custom",
    ),
    pytest.param(
        (5, 6),
        ["foundation_destination", "enemy_activity"],
        {"q1": sensor_question_text("orders")},
        "",
        id="high-printed-equivalent",
    ),
    pytest.param(
        (5, 6),
        ["foundation_destination", "enemy_activity"],
        {"q1": "Is the inspection gate lit?"},
        "incomplete_information",
        id="high-incomplete",
    ),
    pytest.param(
        (5, 6),
        ["foundation_destination", "enemy_activity"],
        {"q1": "Is the inspection gate lit?"},
        "punishment_later",
        id="high-signed-debt",
    ),
]


@pytest.mark.parametrize(("dice", "listed", "custom", "consequence"), SENSOR_CASES)
def test_exact_original_sensor_answer_variants(tmp_path, dice, listed, custom, consequence):
    runtime, query, _, room = prepare(tmp_path)
    authorize_basic_fixture(runtime, query)
    with role_activity(tmp_path, ordinary_handler="sensors", rolls=[dice], **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, outsider = (login(host, role) for role in ("invited", "other"))
        change_control(host, lead, query, CONFIG.handler_user_id)
        action, sensor = start_sensors(
            host, query, room, lead, pilot, {"options": listed, "fields": custom}
        )
        [(grant, card)] = preparations(host, query, lead, "sensors", room).items()
        assert grant == sensor["id"]
        assert card["questions"] == [sensor_question_text(q) for q in (*listed, *custom.values())]
        assert card["consequence"] is bool(consequence)
        fields = {
            f"a{i + 1}": f"Signed original answer {i + 1}." for i in range(len(card["questions"]))
        }
        respond(
            host, pilot, query, room, "handler", sensor, {"fields": fields}, HTTPStatus.CONFLICT
        )
        if consequence:
            request(
                host,
                BASE + "sensors/" + grant + query,
                lead,
                {
                    "action": "approve",
                    "room": room,
                    "revision": card["revision"],
                    "known": True,
                    "answers": fields,
                    "consequence": "",
                },
                HTTPStatus.BAD_REQUEST,
            )
        path, _, preview = approve_release(
            host,
            query,
            lead,
            pilot,
            "sensors",
            grant,
            card,
            {"answers": fields, "consequence": consequence, "known": True},
            outsider=outsider,
        )
        permitted = {
            "answers": [[q, a] for q, a in zip(card["questions"], fields.values(), strict=True)],
            "consequence": consequence,
        }
        assert preview["approved_details"] == permitted and PRIVATE not in json.dumps(preview)
        assert not debts(runtime, query, action)
        set_clock(runtime, 1620)
        filed = wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
        assert filed["receipt"]["action_id"] == action
        assert model_calls(runtime) == [permitted]
        [(state, raw)] = native(
            runtime, query, "SELECT state, body_json FROM m2_actions WHERE id=?", (action,)
        )
        result = json.loads(raw)["result"]
        assert state == "complete" and result["answers"] == fields
        assert result["consequence"] == ([consequence] if consequence else [])
        actual_debts = debts(runtime, query, action)
        assert len(actual_debts) == int(consequence == "punishment_later")
        if actual_debts:
            assert str(actual_debts[0]["owner"]) == CONFIG.invited_user_id
        [(actor, kind, _)] = native_filing(runtime, query, "sensors", grant)
        assert (actor, kind) == (CONFIG.client_id, "m2.choice_resolved")


@pytest.mark.parametrize("mode", ["wait", "stop", "withdraw", "restart", "no-grant"])
def test_ranked_filing_honors_signed_scope_and_worker_lifecycle(tmp_path, mode):
    runtime, query, _, room = prepare(tmp_path)
    if mode != "no-grant":
        authorize_basic_fixture(runtime, query)
    answer = {"wait": "order-wait", "restart": "order-crash"}.get(mode, "order-hold")
    with role_activity(tmp_path, ordinary_handler=answer, **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        change_control(host, lead, query, CONFIG.handler_user_id)
        prepared = preparations(host, query, lead, "order", room)
        if mode == "no-grant":
            assert not prepared and not model_calls(runtime)
            return
        [(grant, card)] = prepared.items()
        path, release, _ = approve_release(
            host, query, lead, pilot, "order", grant, card, {"instruction": ORDER}
        )
        set_clock(runtime, 1620)
        wait_for(lambda: model_calls(runtime), bool)
        if mode == "restart":
            wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "chosen")
            assert not native_filing(runtime, query, "order", grant)
        elif mode == "wait":
            wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "waiting")
        else:
            if mode == "stop":
                safety = "/api/activity/safety" + query
                for pause in (True, False):
                    current = request(host, safety, pilot)
                    request(host, safety, pilot, {"pause": pause, "revision": current["revision"]})
                expected = "blocked"
            else:
                request(host, path, pilot, release | {"action": "withdraw"})
                expected = "withdrawn"
            (runtime / "ordinary-release").touch()
            wait_for(
                lambda: native(
                    runtime,
                    query,
                    "SELECT id FROM events WHERE command_key=?",
                    ("activity.handler_order_closed:" + grant,),
                ),
                bool,
            )
            assert request(host, path, pilot)["status"] == expected
        assert not native_filing(runtime, query, "order", grant)
    with role_activity(tmp_path, ordinary_handler="order", **OPTIONS) as host:
        pilot = login(host, "invited")
        final = {"restart": "filed", "wait": "waiting", "stop": "blocked", "withdraw": "withdrawn"}[
            mode
        ]
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == final)
        assert len(native_filing(runtime, query, "order", grant)) == int(mode == "restart")
        assert model_calls(runtime) == [{"instruction": ORDER}]


def test_sensor_wait_leaves_owned_answer_and_creates_no_consequence(tmp_path):
    runtime, query, _, room = prepare(tmp_path)
    authorize_basic_fixture(runtime, query)
    with role_activity(
        tmp_path, ordinary_handler="sensors-wait", rolls=[(5, 6)], **OPTIONS
    ) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        change_control(host, lead, query, CONFIG.handler_user_id)
        action, offered = start_sensors(
            host,
            query,
            room,
            lead,
            pilot,
            {
                "options": ["foundation_destination", "enemy_activity"],
                "fields": {"q1": "Is the inspection gate lit?"},
            },
        )
        [(grant, card)] = preparations(host, query, lead, "sensors", room).items()
        assert grant == offered["id"]
        path, _, _ = approve_release(
            host,
            query,
            lead,
            pilot,
            "sensors",
            grant,
            card,
            {
                "answers": {
                    "a1": "Wait at base.",
                    "a2": "The frontier is quiet.",
                    "a3": "The gate is lit.",
                },
                "consequence": "punishment_later",
                "known": True,
            },
        )
        set_clock(runtime, 1620)
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "waiting")
    with role_activity(tmp_path, ordinary_handler="sensors", **OPTIONS) as host:
        assert request(host, path, login(host, "invited"))["status"] == "waiting"
        assert len(model_calls(runtime)) == 1
        assert not native_filing(runtime, query, "sensors", grant) and not debts(
            runtime, query, action
        )
        assert native(runtime, query, "SELECT state FROM m2_choices WHERE id=?", (grant,)) == [
            ("pending",)
        ]
