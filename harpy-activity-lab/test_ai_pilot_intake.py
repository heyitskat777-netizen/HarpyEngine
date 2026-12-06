"""Starting kits and consensual enrollment in a synthetic Discord Activity."""

import json
import sqlite3
from contextlib import closing
from http import HTTPStatus
from uuid import UUID, uuid4

from player_setup import OWNER_CREATION_FIELDS
from test_campaign_role_access import CONFIG, request, role_activity
from test_creation import selected
from test_handler_pilot_view import login
from test_handler_scene_choices import wait_for

from girlframe.engine.ai_pilot_intake import frame_kit, girl_kit
from girlframe.engine.creation import CreationDraft
from girlframe.engine.creation_catalog import CATALOG
from girlframe.engine.playbooks import FRAME_TYPES, GIRL_TYPES
from girlframe.engine.starting_assets import DESCRIPTIONS

ZERO = "/api/campaign-opening/session-zero"
SETUP = "/api/player-setup"
INTAKE = "/api/ai-pilot-enrollment/"
DOSSIER = "/api/ai-pilot-dossiers/"


def test_all_profile_kits_follow_the_native_catalog():
    names = {name for playbook in CATALOG.values() for name in playbook["assets"]}
    assert set(DESCRIPTIONS) == names | {"Enormous"}
    assert len(set(DESCRIPTIONS.values())) == len(DESCRIPTIONS)
    for girl in GIRL_TYPES:
        for frame in FRAME_TYPES:
            for variant in range(3):
                fields = girl_kit(girl, variant) | frame_kit(frame, variant)
                draft = CreationDraft.model_validate_json(
                    json.dumps(fields | {"girl_playbook": girl, "frame_playbook": frame})
                )
                assert len(draft.npc_bonds) == (2 if girl == "OLDGEN" else 1)
                assert len(draft.frame_assets) == 2
                assert len(draft.girl_assets) == (0 if girl == "BONDED" else 2)
                for asset in (*draft.girl_assets, *draft.frame_assets):
                    assert asset.description == DESCRIPTIONS[asset.name]
                missing = []
                if girl == "BONDED":
                    missing.append("Pair-owned Girl Asset selection")
                if frame == "THE RED QUEEN":
                    missing.append("accepted external Court assignment")
                assert draft.missing() == missing


def file_pilot(host, token, query, callsign):
    state = request(host, SETUP + query, token)
    request(
        host,
        SETUP + "/profile" + query,
        token,
        {"revision": state["revision"], "callsign": callsign},
    )
    state = request(host, SETUP + query, token)
    draft = selected("MOCKINGBIRD", "JANUS").model_dump(mode="json")
    request(
        host,
        SETUP + "/build" + query,
        token,
        {
            "revision": state["revision"],
            "character_revision": state["character_revision"],
            "draft": {key: value for key, value in draft.items() if key in OWNER_CREATION_FIELDS},
        },
    )


def proposal(state, target):
    choices = state["bond_setup"]
    option = next(row for row in choices["targets"] if row["id"] == target)
    return {
        "target": target,
        "source_revision": choices["source_revision"],
        "target_revision": option["revision"],
        "prompt": 0,
        "context": "A synthetic shared patrol.",
    } | ({"target_plan": option["plan"]} if "plan" in option else {})


def test_campaign_setup_member_can_file_status_for_an_enrolling_ai_pilot(tmp_path):
    from test_bot_enrollment import enroll_two_discord_pilots

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        facilitator, peer, member = (login(host, code) for code in ("handler", "invited", "other"))
        campaigns = request(host, "/api/campaigns", facilitator)["campaigns"]
        query = "?campaign=" + campaigns[0]["id"]
        enroll_two_discord_pilots(host, facilitator, peer, query, activate=False)
        setup = request(host, ZERO + query, member)
        assert not setup["in_group"]
        request(
            host,
            ZERO + "-group" + query,
            facilitator,
            {
                "revision": setup["revision"],
                "members": [CONFIG.handler_user_id, CONFIG.invited_user_id],
            },
        )
        plan = request(host, ZERO + query, facilitator)
        portrayal = {"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"}
        request(
            host,
            ZERO + "-plan" + query,
            facilitator,
            {
                "revision": plan["revision"],
                "difficulty": "normal",
                "goals": "Synthetic intake.",
                "facilitator": CONFIG.handler_user_id,
                "seats": {
                    "player_count": 2,
                    "ai_pilots": [
                        {"callsign": "FEAR", "portrayal": portrayal},
                        {
                            "callsign": "RESERVE",
                            "portrayal": portrayal,
                            "creation": girl_kit("MOCKINGBIRD", 0)
                            | frame_kit("JANUS", 0)
                            | portrayal,
                        },
                    ],
                },
            },
        )
        plan = request(host, ZERO + query, facilitator)
        request(
            host,
            ZERO + "-plan-vote" + query,
            facilitator,
            {
                "proposal": plan["plan_proposal"],
                "approve": True,
            },
        )
        plan = request(host, ZERO + query, facilitator)
        fear, reserve = plan["ai_enrollment"]["pilots"]
        assert reserve["registered"] and not fear["registered"]
        setup = request(host, ZERO + query, member)
        status = setup["enrollment_status"]
        refs = {
            row["owner"]: {"owner": row["owner"], "character_revision": row["character_revision"]}
            for row in status["pilots"]
        }
        payload = {
            "setup_revision": setup["setup_revision"],
            "order": [
                refs[CONFIG.invited_user_id],
                refs[reserve["id"]],
                refs[CONFIG.handler_user_id],
            ],
        }
        command = ZERO + "-status-order" + query
        request(host, command, member, payload)
        request(host, command, member, payload, HTTPStatus.CONFLICT)
        assert request(host, ZERO + query, member)["enrollment_status"]["order"] == [
            CONFIG.invited_user_id,
            reserve["id"],
            CONFIG.handler_user_id,
        ]
        for token in (peer, facilitator):
            if token == facilitator:
                # The first activation froze RESERVE's unactivated slot.
                # Remove the reservation before opening the remaining human's review.
                request(
                    host,
                    ZERO + "-ai-pilot-remove" + query,
                    facilitator,
                    {
                        "revision": plan["revision"],
                        "pilot": reserve["id"],
                        "callsign": reserve["callsign"],
                        "context": reserve["removal"],
                    },
                )
            review = request(host, SETUP + query, token)["review"]
            request(
                host,
                SETUP + "/review" + query,
                token,
                {
                    "revision": review["revision"],
                    "fingerprint": review["fingerprint"],
                },
            )
            request(
                host, SETUP + "/activate" + query, token, {"fingerprint": review["fingerprint"]}
            )

        picker = request(host, ZERO + query, facilitator)["handler_controller"]
        request(
            host,
            ZERO + "-handler-control" + query,
            facilitator,
            {
                "revision": picker["revision"],
                "controller": CONFIG.invited_user_id,
            },
        )
        intake = INTAKE + fear["id"] + query
        request(host, intake, facilitator, {"step": "register", "payload": {}})
        before = request(host, intake, facilitator)["review"]
        assert before["status"] is None and any(
            "Wing placement" in text for text in before["issues"]
        )
        setup = request(host, ZERO + query, member)
        (job,) = setup["enrollment_status"]["late_wings"]
        assert job["callsign"] == "FEAR"
        placement = {
            "setup_revision": job["setup_revision"],
            "pilot": {"owner": job["owner"], "character_revision": job["character_revision"]},
        }
        limited = login(host, "role-pilot")
        request(
            host,
            ZERO + "-wing-placement?campaign=" + campaigns[1]["id"],
            limited,
            placement,
            HTTPStatus.FORBIDDEN,
        )
        request(host, ZERO + "-wing-placement" + query, member, placement)
        review = request(host, intake, facilitator)["review"]
        assert review["status"] == "Wings"
        assert not any("Wing placement" in text for text in review["issues"])
        assert request(host, SETUP + query, facilitator)["profile"]["status"] == "Dog"
        assert "enrollment_status" not in request(host, ZERO + query, member)
        request(host, intake, member, status=HTTPStatus.FORBIDDEN)


def test_campaign_members_file_ai_pilot_drafts_for_facilitator_approval(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True}
    with role_activity(tmp_path, **options) as host:
        facilitator, peer, member = (login(host, code) for code in ("handler", "invited", "other"))
        query = "?campaign=" + request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        route = ZERO + "-ai-pilot-draft" + query
        file_pilot(host, peer, query, "ECHO")
        initial = request(host, ZERO + query, facilitator)
        assert not initial["can_file_ai_pilot"]
        group = request(
            host,
            ZERO + "-group" + query,
            facilitator,
            {
                "revision": initial["revision"],
                "members": [CONFIG.handler_user_id, CONFIG.invited_user_id],
            },
        )
        portrayal = {"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"}
        kit = girl_kit("MOCKINGBIRD", 0) | frame_kit("JANUS", 0) | portrayal
        watch = {"callsign": "WATCH", "portrayal": portrayal, "creation": kit}
        request(
            host,
            ZERO + "-plan" + query,
            facilitator,
            {
                "revision": group["revision"],
                "difficulty": "hard",
                "goals": "Reach the synthetic checkpoint.",
                "facilitator": CONFIG.handler_user_id,
                "seats": {"player_count": 2, "ai_pilots": [watch]},
            },
        )
        before = request(host, ZERO + query, facilitator)
        original_vote = {"proposal": before["plan_proposal"], "approve": True}
        request(host, ZERO + "-plan-vote" + query, facilitator, original_vote)
        plan = request(host, ZERO + query, facilitator)
        assert plan["plan_approved"]
        assert plan["ai_enrollment"]["pilots"][0]["registered"]

        shared = request(host, ZERO + query, peer)
        assert shared["can_file_ai_pilot"] and not shared["can_manage_plan_settings"]
        assert "creation" not in shared["seats"]["ai_pilots"][0]
        public = request(host, ZERO + query, member)
        assert public["can_file_ai_pilot"] and not public["in_group"]
        assert "seats" not in public and "own_notes" not in public
        request(host, ZERO + "-worksheet" + query, member, status=HTTPStatus.FORBIDDEN)

        draft = {"revision": shared["revision"], "pilot": watch | {"callsign": "RESERVE"}}
        request(
            host,
            route,
            peer,
            draft | {"pilot": draft["pilot"] | {"controller_id": CONFIG.handler_user_id}},
            HTTPStatus.CONFLICT,
        )
        duplicate = draft | {"pilot": draft["pilot"] | {"callsign": "echo"}}
        request(host, route, peer, duplicate, HTTPStatus.CONFLICT)
        key = str(uuid4())
        receipt = request(host, route, peer, draft, key=key)
        assert request(host, route, peer, draft, key=key) == receipt
        second = draft | {"pilot": draft["pilot"] | {"callsign": "RELAY"}}
        request(host, route, member, second, HTTPStatus.CONFLICT)
        request(host, route, member, second | {"revision": receipt["revision"]})

        updated = request(host, ZERO + query, facilitator)
        assert not updated["plan_approved"] and updated["plan_proposal"] != plan["plan_proposal"]
        assert updated["seats"]["ai_pilots"][0] == plan["seats"]["ai_pilots"][0]
        assert {
            row["callsign"]: row["registered"] for row in updated["ai_enrollment"]["pilots"]
        } == {
            "WATCH": True,
            "RESERVE": False,
            "RELAY": False,
        }
        for field in ("goals", "difficulty", "facilitator", "handler_ready"):
            assert updated[field] == plan[field]
        request(host, ZERO + "-plan-vote" + query, facilitator, original_vote, HTTPStatus.CONFLICT)
        vote = {"proposal": updated["plan_proposal"], "approve": True}
        request(host, ZERO + "-plan-vote" + query, peer, vote, HTTPStatus.CONFLICT)

    with role_activity(tmp_path, **options) as host:
        facilitator = login(host, "handler")
        state = request(host, ZERO + query, facilitator)
        assert [pilot["callsign"] for pilot in state["seats"]["ai_pilots"]] == [
            "WATCH",
            "RESERVE",
            "RELAY",
        ]
        request(host, ZERO + "-plan-vote" + query, facilitator, vote)
        approved = request(host, ZERO + query, facilitator)
        assert approved["plan_approved"]
        assert all(pilot["registered"] for pilot in approved["ai_enrollment"]["pilots"])


def test_facilitator_sets_starting_bonds_from_the_ai_dossier(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True, "inbox": True}
    with role_activity(tmp_path, **options) as host:
        facilitator, player, outsider = (
            login(host, code) for code in ("handler", "invited", "other")
        )
        query = "?campaign=" + request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        file_pilot(host, facilitator, query, "BRIDGE")
        file_pilot(host, player, query, "ECHO")
        request(
            host,
            ZERO + "-group" + query,
            facilitator,
            {"revision": 0, "members": [CONFIG.handler_user_id, CONFIG.invited_user_id]},
        )
        plan = request(host, ZERO + query, facilitator)
        portrayal = {"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"}
        draft = {
            **plan["pilot_generator"]["girl_kits"]["MOCKINGBIRD"][0],
            **plan["pilot_generator"]["frame_kits"]["JANUS"][0],
            **portrayal,
        }
        request(
            host,
            ZERO + "-plan" + query,
            facilitator,
            {
                "revision": plan["revision"],
                "goals": "Set up the AI Pilot's relationships.",
                "difficulty": "normal",
                "facilitator": CONFIG.handler_user_id,
                "seats": {
                    "player_count": 2,
                    "ai_pilots": [
                        {
                            "callsign": "WATCH",
                            "concept": "A quiet synthetic pilot.",
                            "portrayal": portrayal,
                            "creation": draft,
                        }
                    ],
                },
            },
        )
        plan = request(host, ZERO + query, facilitator)
        (seat,) = plan["ai_enrollment"]["pilots"]
        route = INTAKE + seat["id"] + query
        dossier = DOSSIER + seat["id"] + query
        request(host, dossier, facilitator, status=HTTPStatus.FORBIDDEN)
        request(
            host,
            ZERO + "-plan-vote" + query,
            facilitator,
            {"proposal": plan["plan_proposal"], "approve": True},
        )
        private = request(host, dossier, facilitator)
        assert private["audience"] == "owner" and private["sheet"]["assets"]
        public = request(host, dossier, player)
        assert public["audience"] == "public"
        assert public["sheet"]["callsign"] == "WATCH"
        assert {"assets", "bonds", "private_notes"}.isdisjoint(public["sheet"])
        request(host, dossier, outsider, status=HTTPStatus.FORBIDDEN)

        echo = request(host, SETUP + query, player)
        first = request(host, SETUP + "/bond" + query, player, proposal(echo, seat["id"]))
        ai = request(host, route, facilitator)
        assert [row["id"] for row in ai["bonds"] if row["incoming"]] == [first["id"]]
        assert "awaiting_reply" not in ai["bonds"][0]
        countersign = {
            "step": "bond-decision",
            "payload": {"id": first["id"], "revision": first["revision"], "decision": "accept"},
        }
        request(host, route, player, countersign, HTTPStatus.CONFLICT)
        accepted = request(host, route, facilitator, countersign)
        assert accepted["state"] == "accepted"
        ai = request(host, route, facilitator)
        primary = {
            "id": first["id"],
            "revision": ai["revision"],
            "character_revision": ai["character_revision"],
        }
        request(host, route, facilitator, {"step": "select-bond", "payload": primary})
        ai = request(host, route, facilitator)
        form = {"step": "bond", "payload": proposal(ai, CONFIG.handler_user_id)}
        key = str(uuid4())
        second = request(host, route, facilitator, form, key=key)
        assert request(host, route, facilitator, form, key=key)["id"] == second["id"]
        assert second["state"] == "pending"
        reply = {"id": second["id"], "revision": second["revision"], "decision": "accept"}
        request(
            host,
            route,
            facilitator,
            {"step": "bond-decision", "payload": reply},
            HTTPStatus.CONFLICT,
        )
        assert (
            request(host, SETUP + "/bond-decision" + query, facilitator, reply)["state"]
            == "accepted"
        )
        ai = request(host, route, facilitator)
        request(
            host,
            route,
            facilitator,
            {
                "step": "select-bond",
                "payload": primary
                | {"id": second["id"], "revision": ai["revision"], "additional": True},
            },
        )
        assert not (tmp_path / "role-runtime" / "bond-calls.jsonl").exists()

    with role_activity(tmp_path, **options) as host:
        facilitator = login(host, "handler")
        ai = request(host, route, facilitator)
        assert ai["review"]["starting_bonds"]["primary"] == first["id"]
        assert ai["review"]["starting_bonds"]["second"] == second["id"]
        sheet = request(host, dossier, facilitator)
        assert set(sheet["members"].values()) == {"BRIDGE", "ECHO"}


def test_native_ai_enrollment_and_starting_bonds_survive_restart(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True, "inbox": True, "bond_ai": True}
    with role_activity(tmp_path, **options) as host:
        facilitator = login(host, "handler")
        player = login(host, "invited")
        outsider = login(host, "other")
        campaign = request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        file_pilot(host, facilitator, query, "BRIDGE")
        file_pilot(host, player, query, "ECHO")
        request(
            host,
            ZERO + "-group" + query,
            facilitator,
            {"revision": 0, "members": [CONFIG.handler_user_id, CONFIG.invited_user_id]},
        )
        plan = request(host, ZERO + query, facilitator)
        kit = (
            plan["pilot_generator"]["girl_kits"]["MOCKINGBIRD"][1]
            | (plan["pilot_generator"]["frame_kits"]["JANUS"][1])
        )
        kit["frame_name"] = "ISOLATED KIT EDIT"
        kit["girl_assets"][0]["description"] = "Issued to this pilot and scuffed from drill."
        kit["girl_assets"][1]["description"] = "A deliberately edited description."
        request(
            host,
            ZERO + "-plan" + query,
            facilitator,
            {
                "revision": plan["revision"],
                "goals": "Test regular Pilot enrollment.",
                "difficulty": "normal",
                "facilitator": CONFIG.handler_user_id,
                "facilitator_only": False,
                "seats": {
                    "player_count": 2,
                    "ai_pilots": [
                        {
                            "callsign": "WATCH",
                            "concept": "A synthetic AI Pilot.",
                            "portrayal": {
                                "girl_playbook": "MOCKINGBIRD",
                                "frame_playbook": "JANUS",
                            },
                            "creation": kit
                            | {"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"},
                        },
                        {
                            "callsign": "RIVET",
                            "portrayal": {
                                "girl_playbook": "OLDGEN",
                                "frame_playbook": "CONSUME",
                                "voice": "Speak like a veteran of salvage duty.",
                            },
                        },
                        {"callsign": "PLACEHOLDER"},
                    ],
                },
            },
        )
        plan = request(host, ZERO + query, facilitator)
        seat, legacy, placeholder = plan["ai_enrollment"]["pilots"]
        owner = seat["id"]
        route = INTAKE + owner + query
        assert not seat["registered"]
        request(host, route, facilitator, status=HTTPStatus.FORBIDDEN)
        pending_targets = request(host, SETUP + query, player)["bond_setup"]["targets"]
        assert {item["callsign"] for item in pending_targets if item.get("enrolling")} == {
            "WATCH",
            "RIVET",
        }
        assert not placeholder["playbooks_filed"]
        assert (
            plan["seats"]["ai_pilots"][0]["creation"]["girl_assets"][0]["description"]
            == (DESCRIPTIONS[kit["girl_assets"][0]["name"]])
        )
        payload = proposal(request(host, SETUP + query, player), owner)
        request(
            host,
            SETUP + "/bond" + query,
            player,
            payload | {"target_plan": str(uuid4())},
            HTTPStatus.CONFLICT,
        )
        assert not request(host, ZERO + query, facilitator)["ai_enrollment"]["pilots"][0][
            "registered"
        ]
        bond_key = str(uuid4())
        bond = request(host, SETUP + "/bond" + query, player, payload, key=bond_key)
        assert (bond["state"], bond["revision"]) == ("pending", 1)
        assert request(host, SETUP + "/bond" + query, player, payload, key=bond_key) == bond
        assert request(host, ZERO + query, facilitator)["ai_enrollment"]["pilots"][0]["registered"]
        request(
            host,
            ZERO + "-plan-vote" + query,
            facilitator,
            {"proposal": plan["plan_proposal"], "approve": True},
        )
        assert "creation" not in request(host, ZERO + query, player)["seats"]["ai_pilots"][0]
        assert not request(host, ZERO + query, player)["ai_enrollment"]["can_control"]
        request(host, route, player, status=HTTPStatus.FORBIDDEN)
        request(host, route, outsider, status=HTTPStatus.FORBIDDEN)
        record = request(host, route, facilitator)
        assert record["stage"] == "draft" and record["draft"]["frame_name"] == kit["frame_name"]
        assert (
            record["draft"]["girl_assets"][0]["description"]
            == (DESCRIPTIONS[kit["girl_assets"][0]["name"]])
        )
        assert record["draft"]["girl_assets"][1] == kit["girl_assets"][1]
        assert record["draft"]["frame_assets"] == kit["frame_assets"]
        assert not record["review"]["ready"]
        assert request(host, SETUP + "/bond" + query, player, payload, key=bond_key) == bond
        assert not request(host, SETUP + query, facilitator)["bonds"]
        assert request(host, SETUP + query, player)["bonds"][0]["awaiting_reply"] == (
            "Awaiting AI Pilot response"
        )
        decision = {"id": bond["id"], "revision": 1, "decision": "accept"}
        for token in (player, facilitator, outsider):
            request(host, SETUP + "/bond-decision" + query, token, decision, HTTPStatus.CONFLICT)
        request(
            host,
            route,
            player,
            {"step": "bond-decision", "payload": decision},
            HTTPStatus.CONFLICT,
        )
        assert not (tmp_path / "role-runtime" / "bond-calls.jsonl").exists()
        request(
            host,
            "/api/activity/ai-settings" + query,
            facilitator,
            {"enabled": True, "revision": 0},
        )
        accepted = wait_for(
            lambda: request(host, SETUP + query, player)["bonds"],
            lambda row: row["id"] == bond["id"] and row["state"] == "accepted",
        )
        assert accepted["revision"] == 2 and "ECHO" in accepted["ai_reply"]

        record = wait_for(
            lambda: [request(host, route, facilitator)],
            lambda item: item["stage"] == "active",
        )
        assert record["sheet"]["review"]["creation"]["frame_name"] == kit["frame_name"]
        assert record["sheet"]["identities"]
        dossier = DOSSIER + owner + query
        private = request(host, dossier, facilitator)
        assert private["sheet"]["state"] == "active_m2_subset"
        assert private["sheet"]["frame_name"] == kit["frame_name"]
        assert private["sheet"]["heat"] == 0
        public = request(host, dossier, player)
        assert public["audience"] == "public" and "heat" not in public["sheet"]
        request(
            host,
            route,
            facilitator,
            {"step": "bond-decision", "payload": decision},
            HTTPStatus.CONFLICT,
        )

        legacy_route = INTAKE + legacy["id"] + query
        request(host, legacy_route, facilitator, status=HTTPStatus.FORBIDDEN)
        registration = {"step": "register", "payload": {}}
        registration_key = str(uuid4())
        registered = request(host, legacy_route, facilitator, registration, key=registration_key)
        assert (
            request(host, legacy_route, facilitator, registration, key=registration_key)
            == registered
        )
        legacy_draft = request(host, legacy_route, facilitator)
        assert len(legacy_draft["draft"]["npc_bonds"]) == 2
        assert legacy_draft["draft"]["girl_details"]["maxims"] == [0, 1]
        pending = wait_for(
            lambda: request(host, SETUP + query, facilitator)["bonds"],
            lambda row: row["incoming"] and row["counterpart"] == "RIVET",
        )
        assert pending["state"] == "pending"  # The human still owns the reply.
        notices = tmp_path / "role-runtime"
        with closing(sqlite3.connect(next(notices.glob("activity-inbox-notices-*.sqlite3")))) as db:
            recipients = wait_for(
                lambda: db.execute(
                    "SELECT recipient FROM notices WHERE kind='bond' AND record=?",
                    (pending["id"],),
                ).fetchall(),
                lambda item: item[0] == CONFIG.handler_user_id,
            )
            assert recipients == (CONFIG.handler_user_id,)
            assert not db.execute(
                "SELECT 1 FROM notices WHERE kind='bond' AND record=?", (bond["id"],)
            ).fetchone()
        own = request(host, SETUP + query, player)
        request(
            host,
            SETUP + "/select-bond" + query,
            player,
            {
                "id": bond["id"],
                "revision": own["revision"],
                "character_revision": own["character_revision"],
            },
        )
        player_review = request(host, SETUP + query, player)["review"]
        assert player_review["ready"]
        request(
            host,
            SETUP + "/review" + query,
            player,
            {"revision": player_review["revision"], "fingerprint": player_review["fingerprint"]},
        )
        request(
            host, SETUP + "/activate" + query, player, {"fingerprint": player_review["fingerprint"]}
        )

    with role_activity(tmp_path, **options) as host:
        facilitator = login(host, "handler")
        player = login(host, "invited")
        reopened = request(host, route, facilitator)["sheet"]
        assert reopened["review"]["creation"]["frame_name"] == kit["frame_name"]
        request(host, route, player, status=HTTPStatus.FORBIDDEN)
        assert request(host, SETUP + query, player)["stage"] == "active"
        assert {
            row["id"]: row["state"] for row in request(host, SETUP + query, player)["bonds"]
        } == {bond["id"]: "accepted"}
        assert {
            row["id"]: row["state"] for row in request(host, SETUP + query, facilitator)["bonds"]
        } == {pending["id"]: "pending"}

        room = request(
            host,
            SETUP + "/room-create" + query,
            player,
            {"name": "AI pilot rehearsal", "location": "Hangar Deck", "include_handler": True},
        )["room"]
        impersonate = "/api/activity/impersonate" + query
        actors = request(host, impersonate + "&room=" + room, facilitator)["characters"]
        assert [(row["kind"], row["name"]) for row in actors] == [("AI Pilot", "WATCH")]
        transmission = {
            "room": room,
            "character": actors[0]["id"],
            "text": "I will cover the relay.",
        }
        request(host, impersonate, player, transmission, HTTPStatus.CONFLICT)
        key = "file-ai-portrayal"
        filed = request(host, impersonate, facilitator, transmission, key=key)
        assert request(host, impersonate, facilitator, transmission, key=key) == filed
        transcript = f"/api/rooms/{room}/transcript" + query
        request(host, transcript, facilitator, status=HTTPStatus.FORBIDDEN)
        (portrayal,) = request(host, transcript, player)["entries"]
        assert portrayal["callsign"] == "WATCH"
        assert portrayal["portrayed_by"] and portrayal["portrayed_by"] != "WATCH"

        original = request(host, SETUP + query, player)["sheet_reset"]["character"]
        remove = ZERO + "-ai-pilot-remove" + query
        for callsign in ("RIVET", "WATCH", "PLACEHOLDER"):
            plan = request(host, ZERO + query, facilitator)
            file = next(
                row for row in plan["ai_enrollment"]["pilots"] if row["callsign"] == callsign
            )
            payload = {
                "revision": plan["revision"],
                "pilot": file["id"],
                "callsign": callsign,
                "context": file["removal"],
            }
            request(host, remove, player, payload, HTTPStatus.CONFLICT)
            request(host, remove, facilitator, payload | {"callsign": "WRONG"}, HTTPStatus.CONFLICT)
            key = str(uuid4())
            result = request(host, remove, facilitator, payload, key=key)
            assert request(host, remove, facilitator, payload, key=key) == result
        plan = request(host, ZERO + query, facilitator)
        assert plan["plan_approved"] and plan["seats"]["ai_pilots"] == []
        assert request(host, impersonate + "&room=" + room, facilitator)["characters"] == []
        request(host, impersonate, facilitator, transmission, HTTPStatus.CONFLICT, key=key)
        request(host, SETUP + "/room-end" + query, player, {"room": room})
        assert request(host, transcript, player)["entries"] == [portrayal]
        retired = request(
            host,
            ZERO + "-ai-pilot-draft" + query,
            facilitator,
            {
                "revision": plan["revision"],
                "pilot": {
                    "callsign": "WATCH",
                    "portrayal": {
                        "girl_playbook": "MOCKINGBIRD",
                        "frame_playbook": "JANUS",
                    },
                },
            },
            HTTPStatus.CONFLICT,
        )
        assert "retired" in retired["error"]
        request(host, route, facilitator, status=HTTPStatus.FORBIDDEN)
        owner_view = request(host, SETUP + query, login(host, "invited"))
        assert not any(pilot["callsign"] == "WATCH" for pilot in owner_view["cadre"])
        assert owner_view["sheet_reset"]["character"] == original
        assert request(host, SETUP + query, facilitator)["bonds"] == []
        ledger = (
            tmp_path
            / "role-runtime"
            / "playtest-campaigns"
            / ("activity-" + UUID(campaign).hex)
            / "missions.sqlite3"
        )
        with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
            state = json.loads(
                db.execute(
                    "SELECT body_json FROM m2_state WHERE campaign_id = ?", (str(UUID(campaign)),)
                ).fetchone()[0]
            )
        archived = next(row for row in state["career_archives"] if row["actor"]["entity"] == owner)
        assert archived["ending"] == "retirement"
        assert json.loads(archived["sheet_json"])["callsign"] == "WATCH"
