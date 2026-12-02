"""Scene-opening and Handler communications contracts through the Activity entry points."""

import json
from http import HTTPStatus

from test_activity_introduction import attach_sheets, file_handler
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP, ZERO, prepare_handler_campaign
from test_handler_pilot_view import login

WORK = "/api/activity/scene-work"


def select_campaign(host):
    facilitator, pilot = (login(host, code) for code in ("handler", "invited"))
    campaign = request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
    query = "?campaign=" + campaign
    prepare_handler_campaign(host, facilitator, pilot, query)
    file_handler(host, facilitator, query)
    return facilitator, pilot, query


def resolve(identity, revision, texts, action="file"):
    return {"id": identity, "revision": revision, "texts": texts, "action": action}


def test_both_opening_voices_are_reviewed_and_filed_once(tmp_path):
    options = dict(bot_handler=True, session_zero_setup=True, scene_ai=True, inbox=True)
    with role_activity(tmp_path, **options) as host:
        facilitator, pilot, query = select_campaign(host)
        ai = request(host, "/api/activity/ai-setup" + query, facilitator)
        request(
            host,
            "/api/activity/ai-settings" + query,
            facilitator,
            {"enabled": True, "revision": ai["policy"]["revision"]},
        )
        payload = {
            "name": "Hangar inspection",
            "location": "Hangar Deck",
            "recipients": [CONFIG.handler_user_id],
            "brief": {
                "texts": {"gm": "", "handler": ""},
                "request_ai": True,
                "notes": "The night shift found an open inspection hatch.",
            },
        }
        path = SETUP + "/room-create" + query
        saved = request(host, path, pilot, payload, key="opening-request")
        assert request(host, path, pilot, payload, key="opening-request") == saved
        assert saved.keys() == {"work"}
        identity = saved["work"]
        assert not request(host, SETUP + query, facilitator)["scene_invites"]
        assert all(
            row["name"] != payload["name"]
            for row in request(host, SETUP + query, pilot)["directory"]["rooms"]
        )
        (assigned,) = request(host, WORK + query, facilitator)["items"]
        assert assigned["id"] == identity and assigned["review"]
        (waiting,) = request(host, WORK + query, pilot)["items"]
        assert waiting["owner"] and not waiting["review"]
        draft = WORK + "/draft" + query
        first = {"id": identity, "voice": "gm", "revision": 0}
        request(host, draft, pilot, first, HTTPStatus.FORBIDDEN)
        gm = request(host, draft, facilitator, first, key="gm-opening-draft")
        assert gm["draft_status"] == "ready"
        assert request(host, draft, facilitator, first, key="gm-opening-draft") == gm
        handler = request(
            host,
            draft,
            facilitator,
            {"id": identity, "voice": "handler", "revision": gm["revision"]},
            key="handler-opening-draft",
        )
        assert handler["draft"] == {
            "gm": "The service lamps come on one by one.",
            "handler": "Sign the duty ledger and report your first concern.",
        }
        calls = tmp_path / "role-runtime" / "scene-model-calls.jsonl"
        gm_packet, handler_packet = [json.loads(line) for line in calls.read_text().splitlines()]
        assert gm_packet["model"] == "synthetic-director"
        assert "handler" not in gm_packet["packet"]
        assert handler_packet["model"] == "synthetic-handler"
        assert handler_packet["packet"]["handler"]["name"] == "Mara"
        (waiting,) = request(host, WORK + query, pilot)["items"]
        assert "draft" not in waiting
        opening = resolve(
            identity,
            handler["revision"],
            handler["draft"] | {"handler": "Sign in. Tell me who inspected the hatch."},
        )
        file_path = WORK + "/resolve" + query
        request(host, file_path, pilot, opening, HTTPStatus.CONFLICT)
        request(host, file_path, facilitator, opening | {"revision": 0}, HTTPStatus.CONFLICT)
        filed = request(host, file_path, facilitator, opening, key="file-opening")
        replay = request(host, file_path, facilitator, opening, key="file-opening")
        assert replay == filed and filed["status"] == "filed"
        room = filed["room"]
        transcript = f"/api/rooms/{room}/transcript" + query
        result = request(host, transcript, pilot)
        assert [entry["callsign"] for entry in result["entries"]] == ["GM", "Mara"]
        assert [entry["voice"] for entry in result["brief"]] == ["gm", "handler"]
        assert result["brief"][1]["body"] == opening["texts"]["handler"]
        request(host, transcript, facilitator, status=HTTPStatus.FORBIDDEN)
        (invitation,) = request(host, SETUP + query, facilitator)["scene_invites"]
        assert invitation["room"] == room

    with role_activity(tmp_path, **options) as host:
        pilot = login(host, "invited")
        assert request(host, transcript, pilot)["brief"] == result["brief"]
        request(host, SETUP + "/room-end" + query, pilot, {"room": room})
        reopened = request(host, transcript, pilot)
        assert reopened["archived_at"] and reopened["brief"] == result["brief"]


def test_intro_reply_keeps_the_exact_source_and_files_only_after_review(tmp_path):
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True, scene_ai=True) as host:
        facilitator, pilot, query = select_campaign(host)
        attach_sheets(host, (facilitator, pilot), query)
        state = request(host, ZERO + query, facilitator)
        opening = request(
            host,
            ZERO + "-open" + query,
            facilitator,
            {
                "revision": state["revision"],
                "introduction": "Bring the previous watch's report.",
                "days": 2,
            },
        )
        room = opening["room"]
        transcript = f"/api/rooms/{room}/transcript" + query
        assert (
            request(host, transcript, pilot)["brief"][0]["body"]
            == "Bring the previous watch's report."
        )
        source = request(
            host,
            SETUP + "/room-post" + query,
            pilot,
            {"target": room, "text": "The west door was open when I arrived."},
        )["entry"]
        request(
            host,
            SETUP + "/room-post" + query,
            facilitator,
            {"target": room, "text": "Unrelated narration stays out of the request."},
        )
        ask = WORK + "/ask" + query
        question = {"room": room, "source": source, "cue": "report", "text": "Shall I secure it?"}
        request(host, ask, facilitator, question, HTTPStatus.CONFLICT)
        saved = request(host, ask, pilot, question, key="west-door-report")
        assert request(host, ask, pilot, question, key="west-door-report") == saved
        (assigned,) = request(host, WORK + query, facilitator)["items"]
        assert assigned["source"]["id"] == source
        assert assigned["source"]["body"] == "The west door was open when I arrived."
        assert len(request(host, transcript, pilot)["entries"]) == 3
        draft_path = WORK + "/draft" + query
        draft_request = {"id": saved["work"], "voice": "handler", "revision": assigned["revision"]}
        request(host, draft_path, facilitator, draft_request, HTTPStatus.CONFLICT)
        ai = request(host, "/api/activity/ai-setup" + query, facilitator)
        request(
            host,
            "/api/activity/ai-settings" + query,
            facilitator,
            {"enabled": True, "revision": ai["policy"]["revision"]},
        )
        drafted = request(host, draft_path, facilitator, draft_request)
        assert drafted["draft_status"] == "ready"
        calls = tmp_path / "role-runtime" / "scene-model-calls.jsonl"
        (call,) = [json.loads(line) for line in calls.read_text().splitlines()]
        assert call["model"] == "synthetic-handler"
        assert call["packet"]["handler_brief"] == ["Bring the previous watch's report."]
        assert call["packet"]["transmission"] == assigned["source"]["body"]
        assert call["packet"]["request"] == question["text"]
        assert "Unrelated narration" not in json.dumps(call)
        assert len(request(host, transcript, pilot)["entries"]) == 3
        reply = resolve(
            saved["work"],
            drafted["revision"],
            {"handler": "Post a watch at that door. Tell me who had the key."},
        )
        route = WORK + "/resolve" + query
        request(host, route, pilot, reply, HTTPStatus.CONFLICT)
        sent = request(host, route, facilitator, reply, key="answer-west-door")
        assert request(host, route, facilitator, reply, key="answer-west-door") == sent
        entries = request(host, transcript, pilot)["entries"]
        assert len(entries) == 4
        assert entries[-1]["callsign"] == "Mara"
        assert entries[-1]["body"] == reply["texts"]["handler"]
        assert entries[-1]["id"] == sent["entry"]
        (resolved,) = request(host, WORK + query, pilot)["items"]
        assert resolved["status"] == "filed"
