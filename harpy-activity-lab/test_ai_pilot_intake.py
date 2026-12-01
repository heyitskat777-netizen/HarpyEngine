"""Starting kits and consensual enrollment in a synthetic Discord Activity."""

import json
from http import HTTPStatus
from uuid import uuid4

from player_setup import OWNER_CREATION_FIELDS
from test_campaign_role_access import CONFIG, request, role_activity
from test_creation import selected
from test_handler_pilot_view import login

from girlframe.engine.ai_pilot_intake import frame_kit, girl_kit
from girlframe.engine.creation import CreationDraft
from girlframe.engine.creation_catalog import CATALOG
from girlframe.engine.playbooks import FRAME_TYPES, GIRL_TYPES
from girlframe.engine.starting_assets import DESCRIPTIONS

ZERO = "/api/campaign-opening/session-zero"
SETUP = "/api/player-setup"
INTAKE = "/api/ai-pilot-enrollment/"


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


def test_native_ai_enrollment_and_starting_bonds_survive_restart(tmp_path):
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True, inbox=True) as host:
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
        ripe = request(host, SETUP + "/bond" + query, player, payload, key=bond_key)
        dm_receipt = ripe.pop("dm_receipt")
        assert ripe == bond
        delivery = "/api/dm-receipts/" + dm_receipt + query
        assert [row["name"] for row in request(host, delivery, player)["recipients"]] == ["BRIDGE"]
        request(host, delivery, outsider, status=HTTPStatus.NOT_FOUND)
        review_row = request(host, SETUP + query, facilitator)["ai_starting_bond_reviews"][0]
        assert review_row["id"] == bond["id"]
        assert (review_row["counterpart"], review_row["recipient"]) == ("ECHO", "WATCH")
        assert request(host, SETUP + query, player)["ai_starting_bond_reviews"] == []
        decision = {"id": bond["id"], "revision": 1, "decision": "accept"}
        request(host, SETUP + "/bond-decision" + query, player, decision, HTTPStatus.CONFLICT)
        request(host, SETUP + "/bond-decision" + query, outsider, decision, HTTPStatus.CONFLICT)
        request(
            host,
            route,
            facilitator,
            {"step": "bond-decision", "payload": decision},
            HTTPStatus.CONFLICT,
        )
        decision_key = str(uuid4())
        accepted = request(
            host, SETUP + "/bond-decision" + query, facilitator, decision, key=decision_key
        )
        assert (accepted["state"], accepted["revision"]) == ("accepted", 2)
        assert (
            request(host, SETUP + "/bond-decision" + query, facilitator, decision, key=decision_key)
            == accepted
        )

        def file(step, payload):
            return request(host, route, facilitator, {"step": step, "payload": payload})

        record = request(host, route, facilitator)
        file(
            "select-bond",
            {
                "id": bond["id"],
                "revision": record["revision"],
                "character_revision": record["character_revision"],
            },
        )
        review = request(host, route, facilitator)["review"]
        assert review["ready"], review["issues"]
        file("review", {"revision": review["revision"], "fingerprint": review["fingerprint"]})
        file("activate", {"fingerprint": review["fingerprint"]})
        record = request(host, route, facilitator)
        assert record["stage"] == "active"
        assert record["sheet"]["review"]["creation"]["frame_name"] == kit["frame_name"]
        assert record["sheet"]["identities"]

        first = request(host, SETUP + query, facilitator)
        second_bond = request(host, SETUP + "/bond" + query, facilitator, proposal(first, owner))
        assert second_bond["state"] == "pending"  # The proposer cannot review its own Bond.
        assert "dm_receipt" not in second_bond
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
        pending = request(
            host,
            legacy_route,
            facilitator,
            {"step": "bond", "payload": proposal(legacy_draft, CONFIG.handler_user_id)},
        )
        assert pending["state"] == "pending"  # The human still owns the reply.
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

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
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
        } == {second_bond["id"]: "pending", pending["id"]: "pending"}
        assert (
            request(host, SETUP + query, facilitator)["ai_starting_bond_reviews"][0]["state"]
            == "accepted"
        )
