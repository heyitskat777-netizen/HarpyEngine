"""Exercise the exact Support approval, selection, and world receipt offline."""

import json
import sqlite3
from contextlib import closing
from http import HTTPStatus
from uuid import UUID

import pytest
from deferred_handler_play import DeferredHandlerPlay
from handler_playbook import RULES, support_effect
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_ordinary_handler_reply import OPTIONS, enable_handler, prepare, set_clock, wait_for
from test_world import initial

from girlframe.engine.m3_world import introduce_npc, update
from girlframe.engine.m3_world_state import Faction, NpcRecruitment
from girlframe.services.onboarding import WorkflowError

STAFF = {
    "account": "A mechanic reports to the inspection station.",
    "name": "Technician Rowan",
    "department": "mechanic",
    "description": "An assigned Foundation maintenance employee.",
}
BASE = "Hangar Deck"
DOSSIER = STAFF | {"location": BASE}


def sandbox(runtime, query):
    return runtime / "playtest-campaigns" / ("activity-" + UUID(query.split("=")[1]).hex)


def approve_support_fixture(runtime, query):
    path = sandbox(runtime, query) / "synthetic-policy.json"
    policy = json.loads(path.read_bytes())
    approval = policy["m3_approval"]
    assert approval["reviewer"] == "synthetic fixture only"
    assert policy["sandbox"] == str(path.parent)
    approval["reviewer"] = "Support adapter synthetic fixture only"
    approval["reference"] = "Exact Support handoff test, no release certification"
    approval["subsystems"] = sorted(set(approval["subsystems"]) | {"plays", "world"})
    approval["activity_specialist_rules"] = [RULES["support"]]
    path.write_text(json.dumps(policy), encoding="utf-8")


def native_state(runtime, query):
    db = sandbox(runtime, query) / "missions.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as c:
        (body,) = c.execute("SELECT body_json FROM m2_state").fetchone()
        return json.loads(body)


def native_receipts(runtime, query, grant):
    db = sandbox(runtime, query) / "missions.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as c:
        return c.execute(
            "SELECT actor_id, id FROM events "
            "WHERE kind='m3.handler_play_applied' AND command_key=?",
            ("handler-deferred-support:" + grant,),
        ).fetchall()


def open_support_world(host, query, lead):
    change_control(host, lead, query, CONFIG.handler_user_id)
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    request(
        host,
        "/api/battlefield/open" + desk,
        lead,
        {
            "revision": book["revision"],
            "locations": [
                BASE,
                "Depot",
                "Relay Base",
                "North City",
                "South City",
                "Tower",
                "Sluice",
                "Hill",
            ],
            "name": "Synthetic Class Zero",
            "type": "incubus",
            "base": 0,
            "assets": ["Synthetic Sensor", "Synthetic Hull"],
            "weakness": "Synthetic weakness",
        },
    )


def prepare_support(host, query, room, lead, runtime):
    open_support_world(host, query, lead)
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    (target,) = [
        row["ref"] for row in book["targets"] if row["ref"]["entity"] == CONFIG.invited_user_id
    ]
    grant = request(
        host,
        SETUP + "/handler-play-start" + desk,
        lead,
        {"revision": book["revision"], "targets": [target], "room": room, "play": "support"},
    )
    locations = native_state(runtime, query)["world"]["locations"]
    (site,) = [row for row in locations if row["name"] == BASE]
    path = "/api/activity/handler-support/" + grant["id"] + query
    fields = STAFF | {
        "action": "approve",
        "location": site["id"],
        "revision": grant["game_revision"],
        "room": room,
    }
    return grant["id"], path, fields


def model_calls(runtime):
    path = runtime / "support-calls"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize("mode", ["filed", "review", "wait", "withdraw", "stop", "resume"])
def test_signed_support_preserves_employee_site_and_recipient(tmp_path, mode):
    runtime, query, _, question, _ = prepare(tmp_path)
    if mode != "review":
        approve_support_fixture(runtime, query)

    def notices(host, viewer):
        return request(host, SETUP + query, viewer).get("handler_notices", [])

    with role_activity(tmp_path, ordinary_handler="support", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, stranger = (login(host, actor) for actor in ("invited", "other"))
        grant, path, draft = prepare_support(host, query, question["room"], lead, runtime)
        before = native_state(runtime, query)
        assert model_calls(runtime) == [] and not notices(host, pilot)
        if mode == "review":
            error = request(host, path, lead, draft, HTTPStatus.CONFLICT)
            assert "independent_review=pending" in error["error"]
            assert native_state(runtime, query) == before
            assert native_receipts(runtime, query, grant) == [] and model_calls(runtime) == []
            return

        if mode == "filed":
            (elsewhere,) = [
                row["id"] for row in before["world"]["locations"] if row["name"] == "Depot"
            ]
            request(host, path, lead, draft | {"location": elsewhere}, HTTPStatus.CONFLICT)
            request(host, path, lead, draft | {"department": "doctor"}, HTTPStatus.CONFLICT)
            request(
                host,
                path,
                lead,
                draft | {"controller": CONFIG.other_user_id},
                HTTPStatus.BAD_REQUEST,
            )
            request(host, path, pilot, draft, HTTPStatus.CONFLICT)
            wrong = path.replace("handler-support", "handler-expectation")
            expectation = {key: draft[key] for key in ("action", "room", "revision", "account")}
            request(
                host,
                wrong,
                lead,
                expectation | {"detail": "Wrong play", "stakes": "Not eligible"},
                HTTPStatus.CONFLICT,
            )
        approved = request(host, path, lead, draft, key="exact-support-approval")
        assert request(host, path, lead, draft, key="exact-support-approval") == approved
        release = {"action": "release", "approval": approved["approval"]}
        request(host, path, pilot, release, HTTPStatus.CONFLICT)
        change_control(host, lead, query, CONFIG.client_id)
        request(host, path, stranger, status=HTTPStatus.FORBIDDEN)
        request(host, path, stranger, release, HTTPStatus.CONFLICT)
        request(host, path, lead, release, HTTPStatus.CONFLICT)
        preview = request(host, path, pilot)
        assert preview["location"] == {"id": draft["location"], "name": BASE, "cell": [0, 0]}
        assert preview["effect"]["account"] == STAFF["account"]
        employee = preview["effect"]["npc"]
        assert employee["id"] == "support-" + grant
        assert employee["controller"] == int(CONFIG.client_id)
        assert employee["jobs"] == ["mechanic"] and employee["employment"] == "foundation"
        assert employee["revealed"] and employee["alive"]
        assert request(host, path, pilot, release, key="exact-support-release") == {
            "status": "released"
        }
        assert request(host, path, pilot, release, key="exact-support-release") == {
            "status": "released"
        }
        assert model_calls(runtime) == [] and not notices(host, pilot)
        if mode == "withdraw":
            assert request(host, path, pilot, release | {"action": "withdraw"}) == {
                "status": "withdrawn"
            }

    set_clock(runtime, 1620)
    choice = {"wait": "support-wait", "stop": "support-hold", "resume": "support-crash"}
    with role_activity(tmp_path, ordinary_handler=choice.get(mode, "support"), **OPTIONS) as host:
        lead, pilot = (login(host, actor) for actor in ("handler", "invited"))
        if mode == "stop":
            wait_for(lambda: model_calls(runtime), bool)
            safety = "/api/activity/safety" + query
            for paused in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": paused, "revision": revision})
            (runtime / "ordinary-release").touch()
        expected = {
            "filed": "filed",
            "wait": "waiting",
            "withdraw": "withdrawn",
            "stop": "blocked",
            "resume": "chosen",
        }[mode]
        result = wait_for(
            lambda: request(host, path, lead), lambda data: data["status"] == expected
        )
        if mode != "filed":
            assert native_state(runtime, query)["world"] == before["world"]
            assert not notices(host, pilot) and native_receipts(runtime, query, grant) == []
        if mode not in ("filed", "resume"):
            assert model_calls(runtime) == ([] if mode == "withdraw" else [DOSSIER])
            return

    with role_activity(tmp_path, ordinary_handler="support", **OPTIONS) as host:
        lead, pilot, stranger = (login(host, actor) for actor in ("handler", "invited", "other"))
        final = wait_for(lambda: request(host, path, pilot), lambda data: data["status"] == "filed")
        assert final["receipt"]["id"] == grant
        if mode == "filed":
            assert final == result
        (notice,) = notices(host, pilot)
        assert (notice["id"], notice["play"], notice["state"], notice["employee"]) == (
            grant,
            "support",
            "complete",
            {"name": STAFF["name"]},
        )
        assert not notices(host, stranger) and not notices(host, lead)
        request(host, path, stranger, status=HTTPStatus.FORBIDDEN)
        ((actor, _),) = native_receipts(runtime, query, grant)
        assert actor == CONFIG.client_id
        after = native_state(runtime, query)
        assert after["world"] == before["world"] | {"npcs": [*before["world"]["npcs"], employee]}
        for key in ("sheets", "scene_casts", "obligations"):
            assert after[key] == before[key]
        assert model_calls(runtime) == [DOSSIER]


def test_the_native_city_recruitment_change_is_outside_the_support_handoff():
    original = initial()
    world = update(
        original,
        factions=(
            Faction(id="local-faction", name="Local faction", kind="rebel", cells=((0, 4),)),
        ),
        npc_recruitment=(
            NpcRecruitment(
                id="fixture-recruitment",
                source_work="fixture-work",
                faction="local-faction",
                city="city0",
            ),
        ),
    )
    effect = support_effect("fixture", 2, STAFF["account"], STAFF, (0, 4))
    native = introduce_npc(world, effect.npc)
    assert native.npcs[-1].secret_factions == ("local-faction",) and not native.npc_recruitment
    with pytest.raises(WorkflowError, match="separate review"):
        DeferredHandlerPlay._support_preview(world, effect)
    assert world.npc_recruitment and not world.npcs
