"""Original signed disclosure feeds the native Handler decision and exactly one debt."""

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http import HTTPStatus
from uuid import UUID

import pytest
from handler_discovery import DISCLOSED, NATIVE, RULE
from test_activity_introduction import file_handler
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP, ZERO, prepare_handler_campaign
from test_handler_pilot_view import login
from test_ordinary_handler_reply import OPTIONS, enable_handler, set_clock, wait_for

ROUTE = "/api/activity/handler-discovery/"
ORDER = "Log the synthetic relay readings."
PRIVATE = "A private refusal: I check the tally alone."


def prepare(tmp_path):
    with role_activity(tmp_path, **OPTIONS) as host:
        lead, pilot = (login(host, role) for role in ("handler", "invited"))
        campaigns = request(host, "/api/campaigns", lead)["campaigns"]
        primary, neighboring = (row["id"] for row in campaigns)
        query = "?campaign=" + primary
        prepare_handler_campaign(host, lead, pilot, query)
        file_handler(host, lead, query, preset_name="Rivet", starting_depths=(1, 1))
        room = request(
            host,
            SETUP + "/room-create" + query,
            pilot,
            {
                "name": "Inspection station",
                "location": "Hangar Deck",
                "include_handler": True,
            },
        )["room"]
        request(host, SETUP + "/enter-scene" + query, pilot, {"room": room})
    runtime = tmp_path / "role-runtime"
    set_clock(runtime, 1500)
    return runtime, query, neighboring, room


def sandbox(runtime, query):
    return runtime / "playtest-campaigns" / ("activity-" + UUID(query.split("=")[1]).hex)


def scoped_review(runtime, query, *, discovery=True):
    path = sandbox(runtime, query) / "synthetic-policy.json"
    policy = json.loads(path.read_text())
    approval = policy["m3_approval"]
    assert (
        policy["sandbox"] == str(path.parent) and approval["reviewer"] == "synthetic fixture only"
    )
    approval["reviewer"] = "Disobey discovery offline fixture"
    approval["reference"] = "Signed synthetic discovery only"
    approval["subsystems"] = sorted(set(approval["subsystems"]) | {"plays"})
    if discovery:
        approval["activity_specialist_rules"] = sorted(
            set(approval.get("activity_specialist_rules", ())) | {RULE}
        )
    approval["native_risk_plays"] = sorted(
        set(approval.get("native_risk_plays", ())) | {"disobey_orders"}
    )
    path.write_text(json.dumps(policy), encoding="utf-8")


def native(runtime, query, sql, values=()):
    path = sandbox(runtime, query) / "missions.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(sql, values).fetchall()


def debts(runtime, query, action):
    ((body,),) = native(runtime, query, "SELECT body_json FROM m2_state")
    return [
        item
        for item in json.loads(body)["obligations"]
        if item["action"] == action and item["kind"] == "punishment"
    ]


def model_calls(runtime):
    path = runtime / "discovery-calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def control(host, query, lead, actor):
    view = request(host, ZERO + query, lead)["handler_controller"]
    request(
        host,
        ZERO + "-handler-control" + query,
        lead,
        {"revision": view["revision"], "controller": actor},
    )


def prepare_refusal(
    host, runtime, query, room, lead, pilot, *, resolve=True, witnessed=False, parent=None
):
    control(host, query, lead, CONFIG.handler_user_id)
    desk = query + "&perspective=handler"
    scene = query + "&scene=" + room
    if parent is None:
        owner = request(host, SETUP + desk + "&scene=" + room, lead)
        form = next(
            row
            for row in owner["specialist_work"]
            if row["action"] == "scene_orders" and row["room"] == room
        )
        direct = {"target": CONFIG.invited_user_id, "instruction": ORDER}
        parent = request(
            host,
            SETUP + "/scene-orders" + desk,
            lead,
            form | {"answer": {"operation": "direct", "values": direct}},
        )

    def pilot_cards():
        view = request(host, SETUP + scene, pilot)
        return [card for receipt in view["scene_mail"] for card in receipt["pending"]]

    def handler_cards():
        return [
            row["choice"]
            for row in request(host, SETUP + desk, lead)["handler_choices"]
            if row["room"] == room
        ]

    def card(read, kind):
        return wait_for(lambda: next((row for row in read() if row["kind"] == kind), None), bool)

    def file(token, perspective, item, answer, status=HTTPStatus.OK):
        return request(
            host,
            SETUP + "/scene-choice" + perspective,
            token,
            {
                "room": room,
                "role": "handler" if perspective == desk else "pilot",
                "id": item["id"],
                "revision": item["revision"],
                "answer": answer,
            },
            status,
        )

    def refusal_choices():
        return request(host, SETUP + scene, pilot)["active_scene"]["options"]["receive_orders"][
            "choices"
        ]

    file(pilot, query, card(pilot_cards, "order_response"), {"options": ["disobey"]})
    refusal = card(refusal_choices, "order_disobey")
    child = file(
        pilot,
        query,
        refusal,
        {
            "context": PRIVATE,
            "heat": 0,
            "witnessed": witnessed,
            "character_revision": refusal["character_revision"],
        },
    )
    card(pilot_cards, "tag_window")
    for token, perspective, read in ((pilot, query, pilot_cards), (lead, desk, handler_cards)):
        for item in read():
            if item["kind"] == "tag_window":
                file(token, perspective, item, {"options": ["pass"]})
    file(pilot, query, card(pilot_cards, "mockingbird_risk"), {})
    if resolve:
        outcome = card(refusal_choices, "actor_disobey")
        answer = (
            {"flag": True}
            if any(field["key"] == "flag" for field in outcome["fields"])
            else {"options": ["tag_heat"], "text": "Synthetic dissent", "number": 1}
        )
        file(pilot, query, outcome, answer)
    discovery = card(handler_cards, "handler_disobey") if resolve else None
    return parent["action_id"], child["action_id"], discovery


@pytest.mark.parametrize("dice", [(4, 5), (5, 6)], ids=["mid", "high"])
def test_signed_discovery_follows_only_actual_voluntary_disclosure(tmp_path, dice):
    runtime, query, neighboring, room = prepare(tmp_path)
    scoped_review(runtime, query)
    with role_activity(tmp_path, ordinary_handler="discovery", rolls=[dice], **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, outsider = (login(host, role) for role in ("invited", "other"))
        _, child, decision = prepare_refusal(host, runtime, query, room, lead, pilot)
        path = ROUTE + decision["id"] + query
        assert not model_calls(runtime) and not debts(runtime, query, child)
        control(host, query, lead, CONFIG.client_id)
        visible = request(host, path, pilot)
        assert visible["status"] == "available" and visible["order"] == ORDER
        assert request(host, SETUP + query, pilot)["handler_discoveries"] == [visible]
        assert request(host, SETUP + query, outsider)["handler_discoveries"] == []
        request(host, path, outsider, status=HTTPStatus.FORBIDDEN)
        request(
            host,
            ROUTE + decision["id"] + "?campaign=" + neighboring,
            pilot,
            status=HTTPStatus.NOT_FOUND,
        )
        request(host, path, lead, status=HTTPStatus.FORBIDDEN)
        form = {"action": "disclose", "scope": visible["scope"]}
        request(host, path, outsider, form, HTTPStatus.CONFLICT)
        request(host, path, lead, form, HTTPStatus.CONFLICT)
        request(host, path, pilot, form | {"scope": "stale"}, HTTPStatus.CONFLICT)
        assert not model_calls(runtime) and not debts(runtime, query, child)
        release = request(host, path, pilot, form, key="signed-original-disclosure")
        assert request(host, path, pilot, form, key="signed-original-disclosure") == release
        request(host, path, pilot, form, HTTPStatus.CONFLICT, key="alternate-disclosure-key")
        assert release["status"] == "released"
        assert not model_calls(runtime)
        set_clock(runtime, 1620)
        filed = wait_for(lambda: request(host, path, pilot), lambda view: view["status"] == "filed")
        assert filed == {"id": decision["id"], "native": child, "status": "filed"}
        assert request(host, path, pilot, form, key="signed-original-disclosure") == release
        assert model_calls(runtime) == [{"order": ORDER}]
        [debt] = debts(runtime, query, child)
        assert debt["owner"] == int(CONFIG.invited_user_id) and debt["target"] == int(
            CONFIG.client_id
        )
        assert debt["details"]["cause"] == "Disobey Orders"
        [(actor, kind)] = native(
            runtime,
            query,
            "SELECT actor_id, kind FROM events WHERE command_key=?",
            (NATIVE + decision["id"],),
        )
        assert (actor, kind) == (CONFIG.client_id, "m2.choice_resolved")


def signed_refusal(host, runtime, query, room, *, witnessed=False):
    lead = enable_handler(host, query)
    pilot = login(host, "invited")
    _, child, decision = prepare_refusal(
        host, runtime, query, room, lead, pilot, witnessed=witnessed
    )
    control(host, query, lead, CONFIG.client_id)
    return lead, pilot, child, decision


def native_manual(host, query, room, lead, decision, discovered):
    return request(
        host,
        SETUP + "/scene-choice" + query + "&perspective=handler",
        lead,
        {
            "room": room,
            "role": "handler",
            "id": decision["id"],
            "revision": decision["revision"],
            "answer": {"flag": discovered},
        },
        key="original-native-manual-discovery",
    )


@pytest.mark.parametrize("mode", ["undisclosed", "policy", "stale", "wait", "expire"])
def test_unknown_or_unconfirmed_refusal_never_creates_an_ai_debt(tmp_path, mode):
    runtime, query, _, room = prepare(tmp_path)
    scoped_review(runtime, query, discovery=mode != "policy")
    choice = "discovery-wait" if mode == "wait" else "discovery"
    with role_activity(tmp_path, ordinary_handler=choice, rolls=[(4, 5)], **OPTIONS) as host:
        lead, pilot, child, decision = signed_refusal(
            host, runtime, query, room, witnessed=mode == "undisclosed"
        )
        path = ROUTE + decision["id"] + query
        if mode == "policy":
            assert request(host, SETUP + query, pilot)["handler_discoveries"] == []
            request(host, path, pilot, status=HTTPStatus.FORBIDDEN)
            response = request(
                host, path, pilot, {"action": "disclose", "scope": "unsigned"}, HTTPStatus.CONFLICT
            )
            assert "independent_review=pending" in response["error"]
        else:
            scope = request(host, path, pilot)["scope"]
            if mode == "stale":
                control(host, query, lead, CONFIG.handler_user_id)
                native_manual(host, query, room, lead, decision, False)
                control(host, query, lead, CONFIG.client_id)
                request(
                    host, path, pilot, {"action": "disclose", "scope": scope}, HTTPStatus.CONFLICT
                )
            elif mode in {"wait", "expire"}:
                request(host, path, pilot, {"action": "disclose", "scope": scope})
                set_clock(runtime, 1620 if mode == "wait" else 2101)
                expected = {"waiting"} if mode == "wait" else {"expired", "blocked"}
                wait_for(lambda: request(host, path, pilot), lambda row: row["status"] in expected)
            else:
                set_clock(runtime, 1800)
                assert request(host, path, pilot)["status"] == "available"
                assert (
                    native(runtime, query, "SELECT id FROM events WHERE kind=?", (DISCLOSED,)) == []
                )
        assert debts(runtime, query, child) == []
        assert model_calls(runtime) == ([{"order": ORDER}] if mode == "wait" else [])


@pytest.mark.parametrize("mode", ["stop", "withdraw", "competing"])
def test_inflight_discovery_rechecks_pause_consent_and_competing_native_response(tmp_path, mode):
    runtime, query, _, room = prepare(tmp_path)
    scoped_review(runtime, query)
    with role_activity(
        tmp_path, ordinary_handler="discovery-hold", rolls=[(4, 5)], **OPTIONS
    ) as host:
        lead, pilot, child, decision = signed_refusal(host, runtime, query, room)
        path = ROUTE + decision["id"] + query
        scope = request(host, path, pilot)["scope"]
        disclosed = request(host, path, pilot, {"action": "disclose", "scope": scope})
        set_clock(runtime, 1620)
        wait_for(lambda: model_calls(runtime), bool)
        if mode == "stop":
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": pause, "revision": revision})
        elif mode == "withdraw":
            assert request(
                host, path, pilot, {"action": "withdraw", "disclosure": disclosed["disclosure"]}
            ) == {
                "status": "withdrawn",
            }
        else:
            control(host, query, lead, CONFIG.handler_user_id)
            manual = native_manual(host, query, room, lead, decision, True)
            assert native_manual(host, query, room, lead, decision, True) == manual
            control(host, query, lead, CONFIG.client_id)
        (runtime / "ordinary-release").touch()
        expected = "withdrawn" if mode == "withdraw" else "blocked"
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == expected)
        assert len(debts(runtime, query, child)) == int(mode == "competing")
        assert model_calls(runtime) == [{"order": ORDER}]
        assert (
            native(
                runtime,
                query,
                "SELECT id FROM events WHERE command_key=?",
                (NATIVE + decision["id"],),
            )
            == []
        )


def test_restart_after_durable_choice_files_once_without_reprompt(tmp_path):
    runtime, query, _, room = prepare(tmp_path)
    scoped_review(runtime, query)
    with role_activity(
        tmp_path, ordinary_handler="discovery-crash", rolls=[(4, 5)], **OPTIONS
    ) as host:
        _, pilot, child, decision = signed_refusal(host, runtime, query, room)
        path = ROUTE + decision["id"] + query
        scope = request(host, path, pilot)["scope"]
        body = {"action": "disclose", "scope": scope}

        def release(number):
            return request(
                host, path, pilot, body, status=None, key=f"same-source-attempt-{number}"
            )

        with ThreadPoolExecutor(2) as clients:
            results = list(clients.map(release, (1, 2)))
        assert sorted(status for status, _ in results) == [200, 409]
        set_clock(runtime, 1620)
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "chosen")
        assert not debts(runtime, query, child)
    with role_activity(tmp_path, ordinary_handler="discovery-wait", **OPTIONS) as host:
        pilot = login(host, "invited")
        result = wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
        assert result["native"] == child
        assert len(debts(runtime, query, child)) == 1
        assert model_calls(runtime) == [{"order": ORDER}]
        assert (
            len(
                native(
                    runtime,
                    query,
                    "SELECT id FROM events WHERE command_key=?",
                    (NATIVE + decision["id"],),
                )
            )
            == 1
        )


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1", reason="Run signed Chromium explicitly."
)
def test_browser_discloses_original_refusal_without_cross_player_leakage(tmp_path):
    import subprocess
    from pathlib import Path

    runtime, query, _, room = prepare(tmp_path)
    scoped_review(runtime, query)
    with role_activity(tmp_path, ordinary_handler="discovery", rolls=[(4, 5)], **OPTIONS) as host:
        _, _, child, decision = signed_refusal(host, runtime, query, room)
        fixture = tmp_path / "discovery-browser.json"
        fixture.write_text(
            json.dumps(
                host
                | {
                    "runtime": str(runtime),
                    "campaign": query.removeprefix("?campaign="),
                    "guild": CONFIG.guild_id,
                    "application": CONFIG.client_id,
                    "choice": decision["id"],
                    "users": {"invited": CONFIG.invited_user_id, "other": CONFIG.other_user_id},
                    "order": ORDER,
                    "privateContext": PRIVATE,
                    "time": 1500,
                }
            ),
            encoding="utf-8",
        )
        script = Path(__file__).with_name("verify-handler-activity.cjs")
        result = subprocess.run(
            ["node", str(script), str(fixture), "discovery"],
            capture_output=True,
            text=True,
            timeout=65,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert len(debts(runtime, query, child)) == 1
        assert model_calls(runtime) == [{"order": ORDER}]


def test_original_disclosure_cannot_assign_the_refusal_debt_to_another_person(
    tmp_path, monkeypatch
):
    from uuid import uuid4

    import mission_lab
    from campaign_registry import CampaignRegistry

    from girlframe.engine.m3_actor_bonds import current_ref
    from girlframe.engine.m3_handler_consequences import active_handler
    from girlframe.engine.m3_intracadre_marriage import Acquisition, put
    from girlframe.services.m2_state import load_state

    runtime, query, _, room = prepare(tmp_path)
    scoped_review(runtime, query)
    catalog = (
        runtime / "playtest-campaigns" / "discord-offline-single-role" / "managed-fixture.sqlite3"
    )
    binding = next(
        row
        for row in CampaignRegistry(catalog).bindings(CONFIG.client_id, CONFIG.guild_id)
        if UUID(row.id) == UUID(query.removeprefix("?campaign="))
    )
    with monkeypatch.context() as patch:
        patch.setattr(mission_lab, "RUNTIME", runtime)
        missions = mission_lab.open_managed_campaign(binding, initialize=False)
        assert missions.store.policy.sandbox == sandbox(runtime, query)
        with missions.store.transaction() as c:
            state = load_state(c, missions.store.campaign_id)
            subject = current_ref(state, int(CONFIG.invited_user_id))
            other = current_ref(state, int(CONFIG.handler_user_id))
            event = str(uuid4())
            put(
                state,
                Acquisition(
                    id="synthetic-family-allocation",
                    award="fixture-only",
                    appointment="fixture-only",
                    handler=active_handler(state),
                    first=subject,
                    second=other,
                    punished=other,
                    status_from=subject,
                    financial=subject,
                    event=event,
                    account="Synthetic native allocation.",
                    initial_permissions=(0, 0),
                ),
            )
            missions.game.event(
                c,
                CONFIG.client_id,
                "discovery-test-reassignment",
                "synthetic.state",
                state,
                event_id=event,
            )
        missions.store.engine.dispose()
    with role_activity(tmp_path, ordinary_handler="discovery", rolls=[(4, 5)], **OPTIONS) as host:
        _, pilot, child, decision = signed_refusal(host, runtime, query, room)
        path = ROUTE + decision["id"] + query
        assert request(host, SETUP + query, pilot)["handler_discoveries"] == []
        request(host, path, pilot, status=HTTPStatus.FORBIDDEN)
        denied = request(
            host, path, pilot, {"action": "disclose", "scope": "forged"}, HTTPStatus.CONFLICT
        )
        assert "discipline allocation" in denied["error"]
        assert model_calls(runtime) == [] and debts(runtime, query, child) == []
