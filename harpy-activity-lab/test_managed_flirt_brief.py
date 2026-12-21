"""High Flirt may use signed channel evidence and only the original pair's consent."""

import json
import os
from http import HTTPStatus

import pytest
from managed_flirt_brief import NATIVE
from player_setup import OWNER_CREATION_FIELDS
from test_activity_handler_launcher import candidate_browser
from test_basic_handler_actions import choice, respond
from test_campaign_role_access import CONFIG, request, role_activity
from test_creation import selected
from test_facilitator_handler_sheet import SETUP
from test_handler_discovery import native, sandbox
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_managed_handler_scene import prepare
from test_ordinary_handler_reply import OPTIONS, enable_handler, set_clock, wait_for

ROUTE = "/api/activity/handler-flirt-brief/"
REVIEW_SCENES = "/api/activity/review-scenes"
CALL = "The relay call is an exercise."
PRIVATE = "I worry about tonight's quiet watch."
EXPECT = (
    "Channel check. That earlier transmission used the shared line "
    "with both of you, me and one other Pilot."
)


def calls(runtime):
    journal = runtime / "flirt-brief-calls"
    return (
        [json.loads(line) for line in journal.read_text().splitlines()] if journal.exists() else []
    )


def enroll_bystander(host, query, pilot, other, room):
    current = request(host, SETUP + query, other)
    request(
        host,
        SETUP + "/profile" + query,
        other,
        {"revision": current["revision"], "callsign": "WATCH"},
    )
    current = request(host, SETUP + query, other)
    draft = selected("MOCKINGBIRD", "JANUS").model_dump(mode="json")
    request(
        host,
        SETUP + "/build" + query,
        other,
        {
            "revision": current["revision"],
            "character_revision": current["character_revision"],
            "draft": {key: value for key, value in draft.items() if key in OWNER_CREATION_FIELDS},
        },
    )
    current = request(host, SETUP + query, pilot)["bond_setup"]
    peer = next(row for row in current["targets"] if row["id"] == CONFIG.other_user_id)
    proposed = request(
        host,
        SETUP + "/bond" + query,
        pilot,
        {
            "target": peer["id"],
            "source_revision": current["source_revision"],
            "target_revision": peer["revision"],
            "prompt": 0,
            "context": "Synthetic watch.",
        },
    )
    incoming = next(
        row for row in request(host, SETUP + query, other)["bonds"] if row["id"] == proposed["id"]
    )
    request(
        host,
        SETUP + "/bond-decision" + query,
        other,
        {
            "id": incoming["id"],
            "revision": incoming["revision"],
            "decision": "accept",
        },
    )
    current = request(host, SETUP + query, other)
    request(
        host,
        SETUP + "/select-bond" + query,
        other,
        {
            "id": incoming["id"],
            "revision": current["revision"],
            "character_revision": current["character_revision"],
        },
    )
    review = request(host, SETUP + query, other)["review"]
    assert review["ready"]
    request(
        host,
        SETUP + "/review" + query,
        other,
        {
            "revision": review["revision"],
            "fingerprint": review["fingerprint"],
        },
    )
    request(host, SETUP + "/activate" + query, other, {"fingerprint": review["fingerprint"]})
    invitation = request(
        host,
        SETUP + "/scene-invite" + query,
        pilot,
        {
            "room": room,
            "recipient": CONFIG.other_user_id,
        },
    )
    request(
        host,
        SETUP + "/scene-invite-decision" + query,
        other,
        {
            "id": invitation["id"],
            "decision": "accept",
        },
    )
    request(host, SETUP + "/enter-scene" + query, other, {"room": room})


def accepted_input(host, query, scene_route, pilot, mode):
    state = request(host, scene_route + "status" + query, pilot)
    assert state["consented"]
    return request(
        host,
        scene_route + "input" + query,
        pilot,
        {
            "expected_scene_revision": state["scene_revision"],
            "speaker": "pilot",
            "text": CALL if mode == "comms" else PRIVATE,
            "fictional_channel": mode,
        },
    )["input"]


def scene_with_input(tmp_path, mode, *, with_prior_shared=False):
    runtime, query, room, _, _, now = prepare(tmp_path)
    path = sandbox(runtime, query) / "synthetic-policy.json"
    policy = json.loads(path.read_bytes())
    assert (
        policy["sandbox"] == str(path.parent)
        and policy["m3_approval"]["reviewer"] == "synthetic fixture only"
    )
    approval = policy["m3_approval"]
    approval["subsystems"] = sorted(set(approval["subsystems"]) | {"plays"})
    path.write_text(json.dumps(policy), encoding="utf-8")
    with role_activity(tmp_path, ordinary_handler="flirt-brief", scene_ai=True, **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, other = (login(host, part) for part in ("invited", "other"))
        enroll_bystander(host, query, pilot, other, room)
        conf = request(host, "/api/activity/ai-setup" + query, lead)["policy"]
        request(
            host,
            "/api/activity/ai-settings" + query,
            lead,
            {
                "revision": conf["revision"],
                "enabled": True,
            },
        )
        [scene] = [
            entry["id"]
            for entry in request(host, REVIEW_SCENES + query, pilot)["scenes"]
            if entry["label"] == "Survey register"
        ]
        route = f"/api/director/{scene}/"
        current = request(host, route + "status" + query, pilot)
        request(host, route + "configure" + query, lead, {"revision": current["policy_revision"]})
        if with_prior_shared:
            assert accepted_input(host, query, route, pilot, "comms")["status"] == "accepted"
        assert accepted_input(host, query, route, pilot, mode)["status"] == "accepted"
    return runtime, query, room, now


def start_flirt(host, query, room, lead, pilot, other, *, reciprocal=False):
    route = query + "&scene=" + room
    current = request(host, SETUP + route, pilot)["active_scene"]["options"]["flirt"]
    played = request(
        host,
        SETUP + "/scene-start" + query,
        pilot,
        {
            "room": room,
            "play": "flirt",
            "context": "I ask about the night watch.",
            "confirmed": True,
            "character_revision": current["character_revision"],
            "target": CONFIG.handler_user_id,
        },
    )
    change_control(host, lead, query, CONFIG.handler_user_id)
    for person, perspective, role in (
        (pilot, query, "pilot"),
        (lead, query + "&perspective=pilot", "pilot"),
        (other, query, "pilot"),
        (lead, query, "handler"),
    ):
        tag = choice(host, person, perspective, room, role, "tag_window")
        respond(host, person, perspective, room, role, tag, {"options": ["pass"]})
    question = choice(host, pilot, query, room, "pilot", "actor_flirt")
    respond(
        host,
        pilot,
        query,
        room,
        "pilot",
        question,
        {
            "options": ["fears"],
            "fields": {"extra": "handler"},
            "text": "I say too much.",
        },
    )
    lead_pilot = query + "&perspective=pilot"
    answer = choice(host, lead, lead_pilot, room, "pilot", "target_flirt")
    respond(
        host,
        lead,
        lead_pilot,
        room,
        "pilot",
        answer,
        {
            "options": ["name"] if reciprocal else [],
            "text": PRIVATE,
        },
    )
    original = choice(host, lead, query, room, "handler", "handler_brief")
    change_control(host, lead, query, CONFIG.client_id)
    return played["action_id"], original["id"]


def filed_events(runtime, query, choice_id):
    return native(
        runtime,
        query,
        "SELECT id, actor_id, kind FROM events WHERE command_key=? "
        "AND kind='m3.handler_play_applied'",
        (NATIVE + choice_id,),
    )


def release_pair(host, query, path, lead, pilot, other):
    first = request(host, path, pilot)
    assert first["effect"]["account"] == EXPECT
    request(host, path, other, status=HTTPStatus.FORBIDDEN)
    release = {"action": "release", "scope": first["scope"]}
    request(host, path, other, release, HTTPStatus.CONFLICT)
    one = request(host, path, pilot, release, key="first-flirt-release")
    assert request(host, path, pilot, release, key="first-flirt-release") == one
    assert one["status"] == "waiting_for_recipient"
    second = request(host, path, lead)
    assert second["scope"] == first["scope"]
    end = request(host, path, lead, release, key="second-flirt-release")
    assert request(host, path, lead, release, key="second-flirt-release") == end
    assert end["status"] == "released"
    return release, one


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run the signed Activity browser ceremony with Chromium enabled.",
)
def test_reviewed_high_flirt_brief_uses_the_signed_approval_dialog(tmp_path):
    runtime, query, room, now = scene_with_input(tmp_path, "comms")
    with role_activity(
        tmp_path, ordinary_handler="flirt-brief", scene_ai=True, rolls=[(6, 6)], **OPTIONS
    ) as host:
        lead, pilot, other = (login(host, part) for part in ("handler", "invited", "other"))
        _, identity = start_flirt(host, query, room, lead, pilot, other)
        candidate_browser(
            host,
            runtime,
            query,
            "high-flirt-brief",
            {
                "choice": identity,
                "wording": EXPECT,
                "time": now,
            },
        )
        assert len(filed_events(runtime, query, identity)) == 1
        assert calls(runtime) == [{"briefing": EXPECT}]


@pytest.mark.parametrize("mode", ["scene", "private"])
def test_native_high_flirt_with_bystanders_leaves_unproved_channel_unfiled(tmp_path, mode):
    runtime, query, room, now = scene_with_input(tmp_path, mode, with_prior_shared=True)
    with role_activity(
        tmp_path, ordinary_handler="flirt-brief", scene_ai=True, rolls=[(6, 6)], **OPTIONS
    ) as host:
        lead, pilot, other = (login(host, part) for part in ("handler", "invited", "other"))
        action, identity = start_flirt(host, query, room, lead, pilot, other)
        for token in (pilot, lead, other):
            view = request(host, SETUP + query, token)
            assert not any(r["id"] == identity for r in view["handler_play_approvals"])
            request(host, ROUTE + identity + query, token, status=HTTPStatus.FORBIDDEN)
        set_clock(runtime, now + 150)
        assert not calls(runtime) and not filed_events(runtime, query, identity)
        assert native(
            runtime,
            query,
            "SELECT state FROM m2_choices WHERE id=? AND action_id=?",
            (identity, action),
        ) == [("pending",)]


@pytest.mark.parametrize("outcome", ["filed", "wait", "stop", "withdraw"])
def test_shared_source_brief_keeps_native_audience_and_freshness(tmp_path, outcome):
    runtime, query, room, now = scene_with_input(tmp_path, "comms")
    mode = "flirt-brief" + {"wait": "-wait", "stop": "-hold", "withdraw": "-hold"}.get(outcome, "")
    with role_activity(
        tmp_path, ordinary_handler=mode, scene_ai=True, rolls=[(6, 6)], **OPTIONS
    ) as host:
        lead, pilot, other = (login(host, part) for part in ("handler", "invited", "other"))
        action, identity = start_flirt(
            host, query, room, lead, pilot, other, reciprocal=outcome == "filed"
        )
        path = ROUTE + identity + query
        assert not calls(runtime) and not filed_events(runtime, query, identity)
        release, first = release_pair(host, query, path, lead, pilot, other)
        assert not calls(runtime)
        set_clock(runtime, now + 120)
        wait_for(lambda: calls(runtime), bool)
        if outcome == "stop":
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                current = request(host, safety, pilot)
                request(host, safety, pilot, {"pause": pause, "revision": current["revision"]})
        elif outcome == "withdraw":
            assert request(
                host, path, pilot, {"action": "withdraw", "approval": first["approval"]}
            ) == {"status": "withdrawn"}
        if outcome in {"stop", "withdraw"}:
            (runtime / "ordinary-release").touch()
            wait_for(
                lambda: native(
                    runtime,
                    query,
                    "SELECT id FROM events WHERE command_key=?",
                    ("activity.handler_flirt_brief_closed:" + identity,),
                ),
                bool,
            )
        expected = {
            "filed": "filed",
            "wait": "waiting",
            "stop": "blocked",
            "withdraw": "withdrawn",
        }[outcome]
        assert wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == expected)
        assert request(host, path, pilot, release, key="first-flirt-release") == first
        if outcome == "filed":
            [(effect, actor, kind)] = filed_events(runtime, query, identity)
            assert actor == CONFIG.client_id and kind == "m3.handler_play_applied"
            for actor in (pilot, lead, other):
                notices = request(host, SETUP + query, actor)["handler_notices"]
                found = [notice for notice in notices if notice["account"] == EXPECT]
                assert len(found) == int(actor in (pilot, lead))
                assert all(notice["state"] == "complete" for notice in found)
            assert EXPECT not in json.dumps(
                request(host, f"/api/rooms/{room}/transcript" + query, other)
            )
            assert request(host, path, other, status=HTTPStatus.FORBIDDEN)
            pending = choice(host, pilot, query, room, "pilot", "actor_flirt_answer")
            respond(host, pilot, query, room, "pilot", pending, {"text": "Use my callsign."})
            assert native(runtime, query, "SELECT state FROM m2_actions WHERE id=?", (action,)) == [
                ("complete",)
            ]
            [(event_id, _, _)] = filed_events(runtime, query, identity)
            assert event_id == effect
        else:
            assert not filed_events(runtime, query, identity)
            assert native(
                runtime, query, "SELECT state FROM m2_choices WHERE id=?", (identity,)
            ) == [("pending",)]
    with role_activity(tmp_path, ordinary_handler="flirt-brief", scene_ai=True, **OPTIONS) as host:
        assert request(host, path, login(host, "invited"))["status"] == expected
        assert len(filed_events(runtime, query, identity)) == int(outcome == "filed")
        assert calls(runtime) == [{"briefing": EXPECT}]
