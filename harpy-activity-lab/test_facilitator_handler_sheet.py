"""Exercise the bot sheet through the managed Activity and its real engine."""

import json
from collections import Counter
from http import HTTPStatus
from pathlib import Path
from uuid import uuid4

from p2_scene import FACILITATOR_HANDLER_READ
from test_artwork_activity import upload_image
from test_bot_enrollment import enroll_two_discord_pilots
from test_campaign_role_access import CONFIG, request, role_activity
from test_handler_pilot_view import login

from girlframe.engine.m3_actor_state import ActorRef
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
    off_duty_cues = set()
    ambitions = set()
    for row in catalog:
        sheet = Draft.model_validate_json(json.dumps(row))
        assert sheet.notes and sheet.notes.personality
        assert not sheet.starting and not sheet.npc_starting
        assert sheet.notes.voice and sheet.notes.priority and sheet.notes.intervention
        assert sheet.notes.concern and sheet.notes.repair
        assert sheet.notes.off_duty_cue and sheet.notes.personal_habit
        assert sheet.notes.advancement_focus
        priorities.add(sheet.notes.priority)
        off_duty_cues.add(sheet.notes.off_duty_cue)
        ambitions.add(sheet.notes.advancement_focus)
    assert len(priorities) == len(catalog)
    assert len(off_duty_cues) == len(ambitions) == len(catalog)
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


def test_facilitator_activates_bot_sheet_and_starting_pilot_bonds_without_countersigns(tmp_path):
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
        request(host, sheet_path, first, status=HTTPStatus.FORBIDDEN)
        prepare_handler_campaign(host, first, second, query)
        assert request(host, SETUP + query, first)["can_file_handler_sheet"]
        assert not request(host, SETUP + query, second)["can_file_handler_sheet"]
        request(host, sheet_path, second, status=HTTPStatus.FORBIDDEN)

        model = request(host, sheet_path, first)
        sheet = model["sheet"]
        assert sheet["pilot_countersigns_required"] is False
        assert sheet["npc_countersigns_required"] is False
        bond_options = model["starting_bonds"]
        assert {name: value["depths"] for name, value in bond_options.items()} == dict.fromkeys(
            PLAYBOOKS, [1, 1]
        ) | {"Mistress": [1, 2], "Scientist": [1]}
        assert [book for book, value in bond_options.items() if value["npc_labels"]] == [
            "Insurgent"
        ]
        mistress_histories = bond_options["Mistress"]["histories"]
        assert mistress_histories[2]["text"] == "You saw my last ‘pet’ die."
        preset = next(row for row in model["presets"] if row["name"] == "Mara")
        draft = preset | {
            "name": "Mara · 試験",
            "background": "PRIVATE_HANDLER_DOSSIER",
            "notes": preset["notes"] | {"priority": "PRIVATE_HANDLER_PRIORITY"},
            "starting": [
                {
                    "pilot": pilot["ref"],
                    "rank": rank,
                    "depth": depth,
                    "prompt": prompt,
                    "history": mistress_histories[prompt]["text"],
                }
                for pilot, rank, depth, prompt in zip(
                    sheet["pilots"],
                    ("ace", "dog"),
                    (2, 1),
                    (2, 0),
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
        request(host, ROOT + "persona-save" + query, second, saved, status=HTTPStatus.CONFLICT)
        ace, dog = draft["starting"]
        wrong_depths = draft | {"starting": [ace | {"depth": 1}, dog]}
        incomplete = request(host, save_path, first, saved | {"draft": wrong_depths})
        review = request(host, sheet_path, first)["sheet"]
        assert "one Personal and one Intense starting Bond" in review["missing"]
        assert (
            "one Personal and one Intense starting Bond"
            in request(
                host,
                activate_path,
                first,
                {
                    "revision": review["revision"],
                    "game_revision": review["game_revision"],
                    "confirmed": True,
                },
                status=HTTPStatus.CONFLICT,
            )["error"]
        )
        saved["revision"] = incomplete["revision"]
        save_key = str(uuid4())
        receipt = request(host, save_path, first, saved, key=save_key)
        assert request(host, save_path, first, saved, key=save_key) == receipt
        filed = request(host, sheet_path, first)["sheet"]
        assert filed["draft"]["notes"] == draft["notes"]
        artwork_path = SETUP + "/artwork-upload" + query
        subject = filed["artwork_subject"]
        portrait = {
            "kind": "handler",
            "target": subject,
            "subject": subject,
            "previous": None,
            "image": upload_image(),
            "crop": [50, 50],
        }
        request(host, artwork_path, second, portrait, HTTPStatus.CONFLICT)
        artwork = request(host, artwork_path, first, portrait)["artwork"]

        controller = request(host, ZERO + query, first)["handler_controller"]
        changed = request(
            host,
            ZERO + "-handler-control" + query,
            first,
            {"revision": controller["revision"], "controller": CONFIG.invited_user_id},
        )
        request(host, save_path, first, saved, HTTPStatus.CONFLICT, key=save_key)
        request(host, artwork_path, first, portrait, HTTPStatus.CONFLICT)
        request(
            host,
            ZERO + "-handler-control" + query,
            first,
            {"revision": changed["revision"], "controller": CONFIG.client_id},
        )

        send = {"revision": receipt["revision"], "generation": sheet["generation"]}
        send_key = str(uuid4())
        assert request(host, send_path, first, send, key=send_key)["ids"] == []
        assert request(host, send_path, first, send, key=send_key)["ids"] == []
        for viewer in (first, second, outsider):
            assert request(host, SETUP + query, viewer)["handler_relationships"] == []
        sheet = request(host, sheet_path, first)["sheet"]
        activation = {
            "revision": sheet["revision"],
            "game_revision": sheet["game_revision"],
            "confirmed": True,
        }
        request(host, activate_path, second, activation, status=HTTPStatus.CONFLICT)
        request(
            host,
            activate_path,
            first,
            activation | {"game_revision": sheet["game_revision"] - 1},
            status=HTTPStatus.CONFLICT,
        )
        key = str(uuid4())
        result = request(host, activate_path, first, activation, key=key)
        assert result["activated"]
        assert request(host, activate_path, first, activation, key=key) == result

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        first, second = (login(host, code) for code in ("handler", "invited"))
        model = request(host, sheet_path, first)
        assert model["sheet"]["draft"]["name"] == draft["name"]
        assert model["sheet"]["activated"]
        assert model["sheet"]["persona_id"] == result["id"]
        assert model["sheet"]["artwork"] == artwork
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
        handler = ActorRef(kind="handler", entity=CONFIG.client_id, incarnation=result["id"])
        starting = {item["pilot"]["entity"]: item for item in draft["starting"]}
        for viewer, owner in ((first, CONFIG.handler_user_id), (second, CONFIG.invited_user_id)):
            record = request(host, SETUP + query, viewer)
            assert record["stage"] == "active"
            assert record["handler_relationships"] == []
            assert record["profile"]["status"] == starting[owner]["rank"].capitalize()
            assert any(
                row["token"] == handler.token and row["depth"] == starting[owner]["depth"]
                for row in record["live_bonds"]["other_bonds"]
            )
