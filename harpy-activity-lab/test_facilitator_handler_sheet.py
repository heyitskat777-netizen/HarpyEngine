"""Exercise the bot sheet through the managed Activity and its real engine."""

import json
from collections import Counter
from http import HTTPStatus
from pathlib import Path
from uuid import uuid4

from p2_scene import FACILITATOR_HANDLER_READ
from test_bot_enrollment import enroll_two_discord_pilots
from test_campaign_role_access import CONFIG, request, role_activity
from test_handler_pilot_view import login

from girlframe.engine.m3_handler_state import PLAYBOOKS, Draft

ROOT = "/api/campaign-opening/"
SETUP = "/api/player-setup"
ZERO = ROOT + "session-zero"


def test_handler_profiles_keep_the_catalog_and_give_each_preset_distinct_stakes():
    folder = Path(__file__).parent
    catalog = json.loads((folder / "handler-profiles.json").read_bytes())
    tested = json.loads(
        (folder.parent / "tools/fixtures/p2_handler_personality_pairs.json").read_bytes()
    )
    assert Counter(row["playbook"] for row in catalog) == dict.fromkeys(PLAYBOOKS, 3)
    assert len({row["name"] for row in catalog}) == len(catalog)
    priorities = set()
    for row in catalog:
        sheet = Draft.model_validate_json(json.dumps(row))
        assert sheet.notes and sheet.notes.personality
        assert not sheet.starting and not sheet.npc_starting
        assert sheet.notes.voice and sheet.notes.priority and sheet.notes.intervention
        assert sheet.notes.concern and sheet.notes.repair
        priorities.add(sheet.notes.priority)
    assert len(priorities) == len(catalog)
    assert {(book, name) for book, entries in tested.items() for name in entries} <= {
        (row["playbook"], row["name"]) for row in catalog
    }


def prepare_handler_campaign(host, first, second, query):
    enroll_two_discord_pilots(host, first, second, query)

    zero = request(host, ZERO + query, first)
    request(
        host,
        ZERO + "-group" + query,
        first,
        {
            "revision": zero["revision"],
            "members": [CONFIG.handler_user_id, CONFIG.invited_user_id],
        },
    )
    zero = request(host, ZERO + query, first)
    request(
        host,
        ZERO + "-plan" + query,
        first,
        {
            "revision": zero["revision"],
            "difficulty": "normal",
            "goals": "Synthetic relay check.",
            "facilitator": CONFIG.handler_user_id,
            "facilitator_only": False,
            "seats": {"player_count": 2},
        },
    )
    zero = request(host, ZERO + query, first)
    request(
        host,
        ZERO + "-plan-vote" + query,
        first,
        {"proposal": zero["plan_proposal"], "approve": True},
    )


def test_facilitator_files_bot_sheet_and_only_each_owner_can_answer(tmp_path):
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        first = login(host, "handler")
        second = login(host, "invited")
        outsider = login(host, "other")
        campaign = request(host, "/api/campaigns", first)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        sheet_path = ROOT + FACILITATOR_HANDLER_READ + query
        save_path = ROOT + "facilitator-persona-save" + query
        send_path = ROOT + "facilitator-persona-propose" + query
        activate_path = ROOT + "facilitator-persona-activate" + query
        answer_path = ROOT + "persona-answer" + query
        request(host, sheet_path, first, status=HTTPStatus.FORBIDDEN)
        prepare_handler_campaign(host, first, second, query)
        assert request(host, SETUP + query, first)["can_file_handler_sheet"]
        assert not request(host, SETUP + query, second)["can_file_handler_sheet"]
        request(host, sheet_path, second, status=HTTPStatus.FORBIDDEN)

        model = request(host, sheet_path, first)
        sheet = model["sheet"]
        preset = next(row for row in model["presets"] if row["name"] == "Brass")
        draft = preset | {
            "name": "Brass · 試験",
            "background": "PRIVATE_HANDLER_DOSSIER",
            "notes": preset["notes"] | {"priority": "PRIVATE_HANDLER_PRIORITY"},
            "starting": [
                {"pilot": pilot["ref"], "rank": rank, "depth": 1, "history": history}
                for pilot, rank, history in zip(
                    sheet["pilots"],
                    ("ace", "dog"),
                    ("You signed the first log.", "You found the missing log."),
                    strict=True,
                )
            ],
        }
        saved = {
            "revision": sheet["revision"],
            "generation": sheet["generation"],
            "appointment": sheet["appointment"],
            "draft": draft,
        }
        request(host, save_path, second, saved, HTTPStatus.CONFLICT)
        save_key = str(uuid4())
        receipt = request(host, save_path, first, saved, key=save_key)
        assert request(host, save_path, first, saved, key=save_key) == receipt
        assert request(host, sheet_path, first)["sheet"]["draft"]["notes"] == draft["notes"]

        controller = request(host, ZERO + query, first)["handler_controller"]
        changed = request(
            host,
            ZERO + "-handler-control" + query,
            first,
            {"revision": controller["revision"], "controller": CONFIG.invited_user_id},
        )
        request(host, save_path, first, saved, HTTPStatus.CONFLICT, key=save_key)
        request(
            host,
            ZERO + "-handler-control" + query,
            first,
            {"revision": changed["revision"], "controller": CONFIG.client_id},
        )

        send = {"revision": receipt["revision"], "generation": sheet["generation"]}
        send_key = str(uuid4())
        requests = request(host, send_path, first, send, key=send_key)["ids"]
        assert request(host, send_path, first, send, key=send_key)["ids"] == requests
        assert len(requests) == 2
        assert request(host, SETUP + query, outsider)["handler_relationships"] == []
        own, peer = (
            request(host, SETUP + query, viewer)["handler_relationships"][0]
            for viewer in (first, second)
        )
        assert {own["id"], peer["id"]} == set(requests)
        assert own["actionable"] and peer["actionable"]
        review = ROOT + "persona-agreement/" + peer["id"] + query
        request(host, review, first, status=HTTPStatus.FORBIDDEN)
        visible = request(host, review, second)
        assert visible["proposal"]["handler"] == CONFIG.client_id
        assert "PRIVATE_HANDLER" not in json.dumps(visible)
        request(
            host,
            answer_path,
            first,
            {"id": peer["id"], "revision": peer["revision"], "accept": True},
            HTTPStatus.CONFLICT,
        )
        sheet = request(host, sheet_path, first)["sheet"]
        activation = {
            "revision": sheet["revision"],
            "game_revision": sheet["game_revision"],
            "confirmed": True,
        }
        request(host, activate_path, first, activation, HTTPStatus.CONFLICT)
        request(
            host, answer_path, first, {"id": own["id"], "revision": own["revision"], "accept": True}
        )

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        first, second = (login(host, code) for code in ("handler", "invited"))
        assert request(host, review, second)["can_answer"]
        assert request(host, SETUP + query, second)["handler_relationships"] == [peer]
        model = request(host, sheet_path, first)
        assert model["sheet"]["draft"]["name"] == draft["name"]
        assert {item["state"] for item in model["requests"]} >= {"pending", "accepted"}

        key = str(uuid4())
        data = {"id": peer["id"], "revision": peer["revision"], "accept": True}
        response = request(host, answer_path, second, data, key=key)
        assert request(host, answer_path, second, data, key=key) == response
        activation["game_revision"] = request(host, sheet_path, first)["sheet"]["game_revision"]
        result = request(host, activate_path, first, activation)
        model = request(host, sheet_path, first)
        assert result["activated"] and model["sheet"]["activated"]
        assert model["sheet"]["persona_id"] == result["id"]
        assert model["sheet"]["draft"]["notes"] == draft["notes"]
        updated_notes = draft["notes"] | {"voice": "Ask the pilot who checked the relay log."}
        request(
            host,
            ROOT + "facilitator-persona-notes" + query,
            first,
            {
                "revision": model["sheet"]["revision"],
                "persona_id": result["id"],
                "notes": updated_notes,
            },
        )
        active = request(host, sheet_path, first)["sheet"]
        assert active["persona_id"] == result["id"]
        assert active["draft"] == model["sheet"]["draft"] | {"notes": updated_notes}
        for viewer in (first, second):
            record = request(host, SETUP + query, viewer)
            assert record["stage"] == "active"
            (mail,) = record["handler_relationships"]
            assert mail["state"] == "accepted" and not mail["actionable"]
