"""Own-account presentation and saved cosmetic draft recovery, isolated campaign only."""

import json
import sqlite3
from http import HTTPStatus
from uuid import uuid4

from test_artwork_activity import upload_image
from test_campaign_role_access import CONFIG, TESTER, request, role_activity
from test_handler_scene_choices import wait_for


def login(host, code):
    nonce = request(host, "/api/discord/challenge", data={})["nonce"]
    return request(
        host,
        "/api/discord/session",
        data={"nonce": nonce, "code": code, "guild_id": CONFIG.guild_id},
    )["session"]


def test_handler_own_draft_view_and_roster_callsign(tmp_path):
    with role_activity(tmp_path) as host:
        token = login(host, "handler")
        campaign = request(host, "/api/campaigns", token)["campaigns"][0]["id"]
        route = "/api/player-setup?campaign=" + campaign
        desk = request(host, route, token)
        assert desk["stage"] == "handler" and desk["handler_account"]
        own = request(host, route + "&perspective=pilot", token)
        assert own["stage"] == "profile"
        assert own["enrollment"]["owner_id"] == CONFIG.handler_user_id
        assert "handler_pilot_notice" not in own
        request(
            host,
            "/api/player-setup/profile?campaign=" + campaign + "&perspective=pilot",
            token,
            {"revision": own["revision"], "callsign": "HANDLER PILOT"},
        )
        draft = request(host, route + "&perspective=pilot", token)
        assert draft["stage"] == "draft" and draft["callsign"] == "HANDLER PILOT"
        assert not draft["review"]["ready"]
        request(
            host,
            "/api/player-setup/activate" + route[route.index("?") :] + "&perspective=pilot",
            token,
            {"fingerprint": draft["review"]["fingerprint"]},
            status=HTTPStatus.CONFLICT,
        )
        again = request(host, route, token)
        assert again["stage"] == "handler" and again["callsign"] == "HANDLER PILOT"
        members = request(host, "/api/presence?campaign=" + campaign, token)["members"]
        assert any(p["name"] == "HANDLER PILOT" and p["handler"] for p in members)
        peer = login(host, "invited")
        record = request(host, route + "&perspective=pilot", peer)
        assert not record["handler_account"] and record["stage"] != "handler"
        request(
            host,
            "/api/player-setup/handler-play-start?campaign=" + campaign + "&perspective=pilot",
            peer,
            {},
            status=HTTPStatus.FORBIDDEN,
        )
        reopened = login(host, "handler")
        assert request(host, route + "&perspective=pilot", reopened)["callsign"] == "HANDLER PILOT"


def keep_choice_data(room, choice, answer):
    return {
        "room": room,
        "id": choice["id"],
        "revision": choice["revision"],
        "role": choice["role"],
        "answer": answer,
    }


def test_keep_tag_adjudication_stays_with_the_handler_for_a_shared_account():
    from scene_plays import pilot_keep_choice

    owner = CONFIG.handler_user_id
    source = {
        "actor_id": owner,
        "data": {"actor_basic": {"ref": {"kind": "pilot", "entity": owner}}},
    }
    assert pilot_keep_choice(source, {"actor_id": owner, "kind": "tag_window"})
    for kind in ("tag_marker_selection", "actor_tag_selection", "handler_keep"):
        assert not pilot_keep_choice(source, {"actor_id": owner, "kind": kind})


def prepare_dual_role_keep(host, query, handler, peer, room):
    setup = "/api/player-setup"
    pilot = query + "&perspective=pilot"
    view = setup + pilot + "&scene=" + room
    keep = setup + "/keep-choice"
    roll = setup + "/keep-start"
    transcript = f"/api/rooms/{room}/transcript"
    revision = request(host, view, handler)["active_scene"]["keep"]["character_revision"]
    start = {
        "room": room,
        "context": "Hold the relay.",
        "confirmed": True,
        "character_revision": revision,
    }
    request(host, roll + query, handler, start, HTTPStatus.FORBIDDEN)
    request(host, roll + pilot + "&perspective=", handler, start, HTTPStatus.FORBIDDEN)
    began = request(host, roll + pilot, handler, start, key="native-keep-start")
    assert request(host, roll + pilot, handler, start, key="native-keep-start") == began
    receipt_id = began["action_id"]

    def own_choice(kind):
        return wait_for(
            lambda: request(host, view, handler)["active_scene"]["keep"]["choices"],
            lambda card: card["kind"] == kind,
        )

    tag = own_choice("tag_window")
    assert tag["role"] == "pilot"
    desk = request(host, setup + query, handler)
    assert room in {row["id"] for row in desk["directory"]["rooms"] if row["joined"]}
    assert desk["scene_decision_counts"] == {"pilot": 1, "handler": 0}
    assert not desk["handler_choices"]
    assert not request(host, transcript + query, handler)["receipts"][0]["pending"]
    assert (
        request(host, transcript + pilot, handler)["receipts"][0]["pending"][0]["id"] == tag["id"]
    )
    passing = {"options": ["pass"]}
    payload = keep_choice_data(room, tag, passing)
    request(host, keep + query, handler, payload | {"role": "handler"}, HTTPStatus.CONFLICT)
    request(host, keep + pilot, peer, payload, HTTPStatus.CONFLICT)
    request(host, keep + pilot, handler, payload)
    peer_tag = wait_for(
        lambda: request(host, setup + query + "&scene=" + room, peer)["active_scene"]["keep"][
            "choices"
        ],
        lambda card: card["kind"] == "tag_window",
    )
    request(host, keep + query, peer, keep_choice_data(room, peer_tag, passing))

    traits = own_choice("actor_keep")
    request(
        host,
        keep + pilot,
        handler,
        keep_choice_data(room, traits, {"options": ["vicious", "tough"], "denied": ["desperate"]}),
    )
    card = wait_for(
        lambda: request(host, setup + query, handler)["handler_choices"],
        lambda item: item["receipt"] == receipt_id and item["choice"]["kind"] == "handler_keep",
    )
    ruling = card["choice"]
    assert ruling["role"] == "handler"
    as_pilot = request(host, view, handler)
    assert as_pilot["active_scene"]["keep"]["choices"] == []
    assert as_pilot["handler_review_links"] == [
        {"room": room, "receipt": receipt_id, "choice": ruling["id"]}
    ]
    assert as_pilot["scene_decision_counts"] == {"pilot": 0, "handler": 1}
    (waiting,) = request(host, transcript + pilot, handler)["receipts"]
    assert waiting["pending"] == [] and waiting["waiting_on"] == ["Handler"]
    assert waiting["roll"] == {"faces": [4, 4], "pre_total": 8}
    return receipt_id, ruling, waiting["roll"]


def test_player_handler_enrolls_and_resolves_keep_in_both_workspaces(tmp_path):
    from test_bot_enrollment import enroll_two_discord_pilots

    options = {"session_zero_setup": True, "rolls": [(4, 4)]}
    with role_activity(tmp_path, **options) as host:
        handler, peer = (login(host, code) for code in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", handler)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        setup = "/api/player-setup"
        opening = "/api/campaign-opening/"
        handler_sheet = opening + "persona-setup" + query
        zero = opening + "session-zero"
        request(host, setup + query, peer)
        setup_view = request(host, zero + query, handler)
        request(
            host,
            zero + "-group" + query,
            handler,
            {
                "revision": setup_view["revision"],
                "members": [CONFIG.handler_user_id, CONFIG.invited_user_id],
            },
        )
        profile = {"member": CONFIG.handler_user_id, "control": "player"}

        def propose(viewer, details, status=HTTPStatus.OK):
            state = request(host, zero + query, viewer)
            return request(
                host,
                zero + "-propose" + query,
                viewer,
                {"revision": state["revision"], "profile": details},
                status,
            )

        propose(peer, profile | {"member": CONFIG.invited_user_id}, HTTPStatus.CONFLICT)
        propose(peer, profile | {"control": "ai"}, HTTPStatus.BAD_REQUEST)
        ai = profile | {
            "control": "ai",
            "name": "Relay review",
            "archetype": "Scientist",
            "appearance": "Grey uniform",
            "personality": "Methodical",
        }
        propose(peer, ai)
        assert request(host, zero + query, peer)["profile"] == ai | {"player_name": None}
        propose(peer, profile)
        expected = profile | {"source": "handler_sheet"}
        assert request(host, zero + query, peer)["profile"] == expected | {
            "sheet": {"status": "unfiled"}
        }

        def save_draft(sheet, draft, token, status=HTTPStatus.OK):
            return request(
                host,
                opening + "persona-save" + query,
                token,
                {key: sheet[key] for key in ("revision", "generation", "appointment")}
                | {"draft": draft},
                status,
            )

        enrollment = request(host, setup + query, handler)["handler_enrollment"]
        assert enrollment["status"] == "unfiled"
        assert not request(host, setup + query, peer).get("handler_enrollment")
        assert request(host, handler_sheet, peer)["sheet"] is None
        sheet = request(host, handler_sheet, handler)["sheet"]
        assert sheet["editable"] and sheet["missing"]
        draft = {
            "name": "Relay Warden",
            "playbook": "Scientist",
            "appearance": "Copper spectacles",
            "outfit": "Unmarked slate uniform",
            "background": "Filed forty relay repairs · 試験",
            "gear": [
                {"kind": "weapon", "description": "Service baton"},
                {"kind": "studio", "description": "Bench laboratory"},
            ],
        }
        save_draft(sheet, draft, peer, HTTPStatus.CONFLICT)
        save_draft(sheet, draft, handler)
        subject = request(host, handler_sheet, handler)["sheet"]["artwork_subject"]
        artwork_route = setup + "/artwork-upload" + query
        portrait = {
            "kind": "handler",
            "target": subject,
            "subject": subject,
            "previous": None,
            "image": upload_image("WEBP"),
            "crop": [50, 50],
        }
        request(host, artwork_route, peer, portrait, HTTPStatus.CONFLICT)
        artwork = request(host, artwork_route, handler, portrait)["artwork"]
        handler = login(host, "handler")
        assert request(host, setup + query, handler)["handler_enrollment"] == enrollment | {
            "status": "draft"
        }
        assert (
            request(host, handler_sheet, handler)["sheet"]["draft"]["background"]
            == draft["background"]
        )
        assert request(host, zero + query, peer)["profile"] == expected | {
            "sheet": {"status": "draft"}
        }

        enroll_two_discord_pilots(host, handler, peer, query, handler_pilot=True, activate=False)
        pilot = query + "&perspective=pilot"
        for route, viewer in ((pilot, handler), (query, peer)):
            record = request(host, setup + route, viewer)
            assert record["stage"] == "draft" and record["review"]["saved"]
        sheet = request(host, handler_sheet, handler)["sheet"]
        other = next(
            row for row in sheet["pilots"] if row["ref"]["entity"] == CONFIG.invited_user_id
        )
        assert other["pending"] and other["label"] == "BOT ONE"
        starting = {
            "pilot": other["ref"],
            "rank": "ace",
            "depth": 1,
            "history": "We calibrated the relay together.",
            "prompt": None,
        }
        forged = starting | {"pilot": other["ref"] | {"incarnation": str(uuid4())}}
        save_draft(sheet, draft | {"starting": [forged]}, handler, HTTPStatus.CONFLICT)
        save_draft(
            sheet,
            draft | {"starting": [starting]},
            handler,
        )
        handler = login(host, "handler")
        saved = request(host, handler_sheet, handler)["sheet"]
        assert saved["draft"]["starting"] == [starting]
        assert saved["waiting_for_pilots"] == ["BOT ONE"]
        own = request(host, setup + pilot, handler)
        request(
            host,
            setup + "/activate" + pilot,
            handler,
            {"fingerprint": own["review"]["fingerprint"]},
        )
        waiting = request(host, handler_sheet, handler)["sheet"]
        blocked = request(
            host,
            opening + "persona-activate" + query,
            handler,
            {
                "revision": waiting["revision"],
                "game_revision": waiting["game_revision"],
                "confirmed": True,
            },
            HTTPStatus.CONFLICT,
        )
        assert "BOT ONE" in blocked["error"]
        pending_peer = request(host, setup + query, peer)
        request(
            host,
            setup + "/activate" + query,
            peer,
            {"fingerprint": pending_peer["review"]["fingerprint"]},
        )
        active = request(host, setup + pilot, handler)
        assert active["stage"] == "active" and active["callsign"] == "BOT ZERO"
        assert active["profile"]["status"] in {"Ace", "Wings", "Dog"}
        assert not active.get("handler_enrollment")
        sheet = request(host, handler_sheet, handler)["sheet"]
        assert not sheet["missing"]
        assert sheet["waiting_for_pilots"] == []
        assert sheet["draft"]["starting"] == [starting]
        assert other | {"pending": False} in sheet["pilots"]
        result = request(
            host,
            opening + "persona-activate" + query,
            handler,
            {
                "revision": sheet["revision"],
                "game_revision": sheet["game_revision"],
                "confirmed": True,
            },
        )
        assert result["activated"]
        at_desk = request(host, setup + query, handler)
        assert at_desk["stage"] == "handler" and at_desk["handler_enrollment"]["status"] == "active"
        assert at_desk["callsign"] == "Relay Warden"
        summary = {"status": "active", "name": "Relay Warden", "playbook": "Scientist"}
        peer = login(host, "invited")
        contacts = request(host, setup + query, peer)["communications"]
        assert (
            next(contact for contact in contacts if contact["role"] == "Handler")["portrait"]
            == artwork
        )
        assert request(host, zero + query, peer)["profile"] == expected | {"sheet": summary}
        worksheet = request(host, zero + "-worksheet" + query, peer)["handler"]
        assert worksheet["name"] == "Relay Warden" and worksheet["sheet"] == summary
        assert worksheet["profile"] is None

        created = request(
            host,
            setup + "/room-create" + pilot,
            handler,
            {
                "name": "Dual-role checkout",
                "location": "Relay",
                "recipients": [CONFIG.invited_user_id],
            },
        )
        room = created["room"]
        request(
            host,
            setup + "/scene-invite-decision" + query,
            peer,
            {"id": created["invitations"][0]["id"], "decision": "accept"},
        )
        request(host, setup + "/enter-scene" + query, peer, {"room": room})
        speech = "/api/activity/handler-speech" + query
        request(host, speech, handler, {"room": room, "text": "File the relay report."})
        transcript = f"/api/rooms/{room}/transcript" + query
        assert request(host, transcript, peer)["entries"][-1]["portrait"] == artwork
        request(
            host,
            setup + "/room-post" + pilot,
            handler,
            {"target": room, "text": "I checked the relay."},
        )
        assert request(host, transcript, handler)["entries"][-1]["callsign"] == "BOT ZERO"
        receipt_id, ruling, original_roll = prepare_dual_role_keep(host, query, handler, peer, room)

    with role_activity(tmp_path, **options) as host:
        handler, peer = (login(host, code) for code in ("handler", "invited"))
        sheet = request(host, handler_sheet, handler)["sheet"]
        assert sheet["activated"] and sheet["persona_id"] == result["id"]
        assert sheet["artwork"] == artwork
        assert sheet["draft"]["name"] == draft["name"]
        assert request(host, setup + pilot, handler)["callsign"] == "BOT ZERO"
        assert request(host, transcript, handler)["entries"][-1]["body"] == "I checked the relay."
        (recovered,) = request(host, setup + query, handler)["handler_choices"]
        assert recovered["receipt"] == receipt_id and recovered["choice"] == ruling
        keep = setup + "/keep-choice"
        ruling_payload = keep_choice_data(room, ruling, {"flag": True, "text": "Hold confirmed."})
        request(
            host, keep + pilot, handler, ruling_payload | {"role": "pilot"}, HTTPStatus.CONFLICT
        )
        request(host, keep + query, peer, ruling_payload, HTTPStatus.CONFLICT)
        response = request(host, keep + query, handler, ruling_payload, key="native-keep-ruling")
        assert (
            request(host, keep + query, handler, ruling_payload, key="native-keep-ruling")
            == response
        )
        (filed,) = request(host, transcript + "&perspective=pilot", handler)["receipts"]
        assert filed["id"] == receipt_id and filed["roll"] == original_roll
        assert filed["state"] == "complete" and filed["pending"] == []
        assert filed["result"]["enough"] and filed["result"]["ruling"] == "Hold confirmed."
        assert request(host, setup + pilot, handler)["handler_review_links"] == []


def shared_role_scene(host):
    from test_facilitator_handler_sheet import prepare_handler_campaign

    pilot, peer = login(host, "handler"), login(host, "invited")
    campaign = request(host, "/api/campaigns", pilot)["campaigns"][0]["id"]
    query = "?campaign=" + campaign
    prepare_handler_campaign(host, pilot, peer, query)
    zero = "/api/campaign-opening/session-zero"
    picker = request(host, zero + query, pilot)["handler_controller"]
    controller = request(
        host,
        zero + "-handler-control" + query,
        pilot,
        {"revision": picker["revision"], "controller": CONFIG.handler_user_id},
    )
    room, other = [
        request(
            host,
            "/api/player-setup/room-create" + query,
            token,
            {"name": name, "location": "Synthetic relay"},
        )["room"]
        for token, name in ((pilot, "Shared relay watch"), (peer, "Restricted debrief"))
    ]
    return query, pilot, peer, room, other, controller["revision"]


def start_role_scene_play(host, query, token, target):
    request(host, "/api/player-setup/enter-scene" + query, token, {"room": target})
    current = request(host, "/api/player-setup" + query + "&scene=" + target, token)[
        "active_scene"
    ]["keep"]
    request(
        host,
        "/api/player-setup/keep-start" + query,
        token,
        {
            "room": target,
            "context": "Hold the line.",
            "confirmed": True,
            "character_revision": current["character_revision"],
        },
    )


def test_role_workspace_links_exact_owned_decision_without_opening_other_transcripts(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True, "rolls": [(4, 4)]}
    with role_activity(tmp_path, **options) as host:
        query, pilot, peer, room, other, revision = shared_role_scene(host)
        start_role_scene_play(host, query, pilot, room)
        start_role_scene_play(host, query, peer, other)
        pilot_path = "/api/player-setup" + query + "&scene=" + room
        handler_path = "/api/player-setup" + query + "&perspective=handler"
        transcript = f"/api/rooms/{room}/transcript" + query
        keep = "/api/player-setup/keep-choice" + query
        speech = "/api/activity/handler-speech" + query + "&perspective=handler"

        def answer(token, choice, value, *, handler=False, status=HTTPStatus.OK):
            return request(
                host,
                keep + ("&perspective=handler" if handler else ""),
                token,
                {
                    "room": room,
                    "id": choice["id"],
                    "revision": choice["revision"],
                    "role": choice["role"],
                    "answer": value,
                },
                status,
            )

        def handler_choice(kind):
            return wait_for(
                lambda: request(host, handler_path, pilot)["handler_choices"],
                lambda card: card["room"] == room and card["choice"]["kind"] == kind,
            )

        hold = handler_choice("tag_window")
        other_hold = wait_for(
            lambda: request(host, handler_path, pilot)["handler_choices"],
            lambda card: card["room"] == other and card["choice"]["kind"] == "tag_window",
        )
        original = wait_for(
            lambda: request(host, transcript, pilot)["receipts"], lambda item: item["roll"]
        )
        data = request(host, pilot_path, pilot)
        assert data["handler_review_links"] == [
            {"room": room, "receipt": original["id"], "choice": hold["choice"]["id"]}
        ]
        assert original["roll"] == {"faces": [4, 4], "pre_total": 8}
        assert hold["receipt"] == original["id"]
        assert other_hold["receipt"] != original["id"]
        desk = request(host, handler_path, pilot)
        assert desk["workspace"] == data["workspace"] and desk["mailbox"] != data["mailbox"]
        assert desk["perspective"] == "handler" and data["perspective"] == "pilot"
        assert desk["scene_decision_counts"] == data["scene_decision_counts"]
        assert desk["scene_decision_counts"] == {
            "pilot": len(data["active_scene"]["keep"]["choices"]),
            "handler": 2,
        }
        assert {item["id"] for item in desk["directory"]["rooms"]} == {room}
        request(
            host, "/api/rooms/" + other + "/transcript" + query, pilot, status=HTTPStatus.FORBIDDEN
        )
        request(host, transcript, peer, status=HTTPStatus.FORBIDDEN)
        request(host, handler_path, peer, status=HTTPStatus.CONFLICT)
        answer(pilot, hold["choice"], {"options": ["pass"]}, status=HTTPStatus.CONFLICT)
        answer(pilot, hold["choice"], {"options": ["pass"]}, handler=True)
        tag = wait_for(
            lambda: request(host, pilot_path, pilot)["active_scene"]["keep"]["choices"],
            lambda item: item["kind"] == "tag_window",
        )
        assert request(host, handler_path, pilot)["scene_decision_counts"]["pilot"] == 1
        answer(pilot, tag, {"options": ["pass"]}, handler=True, status=HTTPStatus.CONFLICT)
        answer(pilot, tag, {"options": ["pass"]})
        traits = wait_for(
            lambda: request(host, pilot_path, pilot)["active_scene"]["keep"]["choices"],
            lambda item: item["kind"] == "actor_keep",
        )
        answer(pilot, traits, {"options": ["vicious", "tough"], "denied": ["desperate"]})
        ruling = handler_choice("handler_keep")
        assert request(host, pilot_path, pilot)["handler_review_links"] == [
            {"room": room, "receipt": original["id"], "choice": ruling["choice"]["id"]}
        ]
        answer(pilot, ruling["choice"], {"flag": True, "text": "The line holds."}, handler=True)
        request(host, speech, pilot, {"room": room, "text": "Maintain the watch."})
        request(
            host,
            "/api/campaign-opening/session-zero-handler-control" + query,
            pilot,
            {"revision": revision, "controller": CONFIG.client_id},
        )
        request(
            host,
            speech,
            pilot,
            {"room": room, "text": "Stale Handler draft."},
            HTTPStatus.FORBIDDEN,
        )
        request(host, handler_path, pilot, status=HTTPStatus.CONFLICT)
        assert "handler_review_links" not in request(host, pilot_path, pilot)

    with role_activity(tmp_path, **options) as host:
        pilot = login(host, "handler")
        restored = request(host, transcript, pilot)
        assert restored["entries"][-1]["callsign"] == "Handler"
        assert restored["entries"][-1]["body"] == "Maintain the watch."
        (filed,) = restored["receipts"]
        assert filed["id"] == original["id"] and filed["roll"] == original["roll"]
        assert filed["result"]["ruling"] == "The line holds." and filed["pending"] == []


def test_handler_attends_selected_room_without_separate_invitation(tmp_path):
    from test_facilitator_handler_sheet import prepare_handler_campaign

    options = {"bot_handler": True, "session_zero_setup": True}
    setup = "/api/player-setup"
    with role_activity(tmp_path, **options) as host:
        controller, pilot = (login(host, code) for code in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", controller)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        handler_query = query + "&perspective=handler"
        prepare_handler_campaign(host, controller, pilot, query)
        zero = "/api/campaign-opening/session-zero"
        appointment = request(host, zero + query, controller)["handler_controller"]
        request(
            host,
            zero + "-handler-control" + query,
            controller,
            {"revision": appointment["revision"], "controller": CONFIG.handler_user_id},
        )
        create = setup + "/room-create" + query
        form = {"name": "Briefing", "include_handler": True}
        assert request(host, setup + query, pilot)["directory"]["can_include_handler"]
        opened = request(host, create, pilot, form, key="handler-briefing")
        assert opened == request(host, create, pilot, form, key="handler-briefing")
        assert opened.keys() == {"room"}
        request(
            host,
            create,
            pilot,
            form | {"include_handler": False},
            HTTPStatus.CONFLICT,
            key="handler-briefing",
        )
        room = opened["room"]
        closed_door = request(host, create, pilot, {"name": "Pilot debrief"})["room"]
        entries = f"/api/rooms/{room}/transcript"
        private = f"/api/rooms/{closed_door}/transcript"

        rooms = request(host, setup + handler_query, controller)["directory"]["rooms"]
        assert {row["id"] for row in rooms} == {room}
        assert rooms[0]["handler_present"] and rooms[0]["can_post"]
        assert not request(host, entries + handler_query, controller)["entries"]
        request(host, private + handler_query, controller, status=HTTPStatus.FORBIDDEN)
        request(host, entries + query, controller, status=HTTPStatus.FORBIDDEN)
        speech = "/api/activity/handler-speech" + handler_query
        request(host, speech, controller, {"room": room, "text": "Report in."})
        request(
            host,
            speech,
            controller,
            {"room": closed_door, "text": "Report in."},
            HTTPStatus.CONFLICT,
        )
        (line,) = request(host, entries + query, pilot)["entries"]
        assert line["callsign"] == "Handler" and line["body"] == "Report in."

    with role_activity(tmp_path, **options) as host:
        controller, pilot = (login(host, code) for code in ("handler", "invited"))
        assert request(host, entries + handler_query, controller)["entries"] == [line]
        request(host, setup + "/room-end" + query, pilot, {"room": room})
        archive = request(host, entries + handler_query, controller)
        assert archive["archived_at"] and archive["entries"][0]["body"] == "Report in."
        request(
            host,
            speech,
            controller,
            {"room": room, "text": "A late transmission."},
            HTTPStatus.CONFLICT,
        )


def test_ai_handler_review_uses_joined_pilots_without_consent_notices(tmp_path):
    from test_facilitator_handler_sheet import prepare_handler_campaign

    setup = "/api/player-setup"
    with role_activity(
        tmp_path, bot_handler=True, session_zero_setup=True, introduction_ai=True
    ) as host:
        facilitator, pilot = (login(host, code) for code in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        prepare_handler_campaign(host, facilitator, pilot, query)
        ai = request(host, "/api/activity/ai-setup" + query, facilitator)
        request(
            host,
            "/api/activity/ai-settings" + query,
            facilitator,
            {"enabled": True, "revision": ai["policy"]["revision"]},
        )
        created = request(
            host,
            setup + "/room-create" + query,
            pilot,
            {
                "name": "Briefing",
                "include_handler": True,
                "recipients": [CONFIG.handler_user_id],
            },
        )
        room = created["room"]
        request(host, setup + "/enter-scene" + query, pilot, {"room": room})
        scenes = "/api/activity/review-scenes" + query
        selection = next(
            row for row in request(host, scenes, pilot)["scenes"] if row["label"] == "Briefing"
        )
        director = f"/api/director/{selection['id']}/"
        state = request(host, director + "status" + query, pilot)
        assert state["attendance_consent"] and state["mode"] == "off"
        request(
            host,
            director + "configure" + query,
            facilitator,
            {"revision": state["policy_revision"]},
        )
        state = request(host, director + "status" + query, pilot)
        assert state["consented"] and state["mode"] == "shadow"

        (invitation,) = created["invitations"]
        request(
            host,
            setup + "/scene-invite-decision" + query,
            facilitator,
            {"id": invitation["id"], "decision": "accept"},
        )
        request(host, setup + "/enter-scene" + query, facilitator, {"room": room})
        assert request(host, director + "status" + query, pilot)["consented"]
        for member in (pilot, facilitator):
            state = request(host, director + "status" + query, member)
            assert state["consented"]
            saved = request(
                host,
                director + "input" + query,
                member,
                {
                    "expected_scene_revision": state["scene_revision"],
                    "speaker": "pilot",
                    "text": "Reporting for briefing.",
                    "fictional_channel": "comms",
                },
            )
            assert saved["input"]["status"] == "accepted"

        assert not (tmp_path / "role-runtime" / "introduction-calls.jsonl").exists()


def test_retired_frame_draft_normalizes_read_without_losing_notes(tmp_path):
    with role_activity(tmp_path) as host:
        token = login(host, "role-pilot")
        campaign = request(host, "/api/campaigns", token)["campaigns"][0]["id"]
        route = "/api/player-setup?campaign=" + campaign
        current = request(host, route, token)
        request(
            host,
            "/api/player-setup/profile?campaign=" + campaign,
            token,
            {"revision": current["revision"], "callsign": "SAVED CALLSIGN"},
        )
        database = (
            tmp_path
            / "role-runtime/playtest-campaigns"
            / ("activity-" + campaign.replace("-", ""))
            / "missions.sqlite3"
        )
        with sqlite3.connect(database) as db:
            uid, raw = db.execute(
                "SELECT user_id,public_json FROM characters WHERE user_id=?", (TESTER,)
            ).fetchone()
            public = json.loads(raw)
            public["frame_playbook"] = "JANUS-B"
            db.execute(
                "UPDATE characters SET public_json=?,private_json=? WHERE user_id=?",
                (json.dumps(public), json.dumps({"notes": "Retain these owner notes."}), uid),
            )
        recovered = request(host, route, token)
        assert recovered["stage"] == "draft"
        assert recovered["callsign"] == "SAVED CALLSIGN"
        assert recovered["options"]["frame"] == "JANUS"
        assert recovered["draft"]["frame_playbook"] == "JANUS"
        with sqlite3.connect(database) as db:
            assert (
                json.loads(
                    db.execute(
                        "SELECT public_json FROM characters WHERE user_id=?", (uid,)
                    ).fetchone()[0]
                )["frame_playbook"]
                == "JANUS-B"
            )
        request(
            host,
            "/api/player-setup/profile?campaign=" + campaign,
            token,
            {
                "revision": recovered["character_revision"],
                "callsign": recovered["callsign"],
                "girl_playbook": recovered["options"]["girl"],
                "frame_playbook": "JANUS",
            },
        )
        assert request(host, route, token)["stage"] == "draft"
        with sqlite3.connect(database) as db:
            assert (
                json.loads(
                    db.execute(
                        "SELECT private_json FROM characters WHERE user_id=?", (uid,)
                    ).fetchone()[0]
                )["notes"]
                == "Retain these owner notes."
            )
        members = request(host, "/api/presence?campaign=" + campaign, token)["members"]
        assert any(p["name"] == "SAVED CALLSIGN" and not p["enrolled"] for p in members)
