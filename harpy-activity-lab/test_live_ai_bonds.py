"""Owned AI Bond choices in the offline Discord Activity."""

import json
from http import HTTPStatus
from uuid import uuid4

from test_ai_pilot_intake import INTAKE, SETUP, ZERO
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import prepare_handler_campaign
from test_handler_pilot_view import login
from test_handler_scene_choices import wait_for


def test_ai_starting_bond_can_be_accepted_by_an_active_human_pilot(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True, "bond_ai": True}
    with role_activity(tmp_path, **options) as host:
        facilitator, human = (login(host, role) for role in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        prepare_handler_campaign(host, facilitator, human, query)
        before = request(host, SETUP + query, human)
        assert before["stage"] == "active" and before["callsign"] == "BOT ONE"
        plan = request(host, ZERO + query, facilitator)
        portrayal = {
            "girl_playbook": "MOCKINGBIRD",
            "frame_playbook": "JANUS",
            "voice": "Speak plainly to the person already on watch.",
        }
        request(
            host,
            ZERO + "-plan" + query,
            facilitator,
            {
                "revision": plan["revision"],
                "goals": "An isolated enrollment rehearsal.",
                "difficulty": "normal",
                "facilitator": CONFIG.handler_user_id,
                "facilitator_only": False,
                "seats": {
                    "player_count": 2,
                    "ai_pilots": [{"callsign": "ANCHOR", "portrayal": portrayal}],
                },
            },
        )
        plan = request(host, ZERO + query, facilitator)
        request(
            host,
            ZERO + "-plan-vote" + query,
            facilitator,
            {"proposal": plan["plan_proposal"], "approve": True},
        )
        (pilot,) = plan["ai_enrollment"]["pilots"]
        enrollment = INTAKE + pilot["id"] + query
        request(host, enrollment, facilitator, {"step": "register", "payload": {}})
        draft = request(host, enrollment, facilitator)
        assert draft["stage"] == "draft"
        assert [target["callsign"] for target in draft["bond_setup"]["targets"]] == [
            "BOT ONE",
            "BOT ZERO",
        ]
        request(
            host,
            "/api/activity/ai-settings" + query,
            facilitator,
            {"enabled": True, "revision": 0},
        )
        proposal = wait_for(
            lambda: request(host, SETUP + query, human)["bonds"],
            lambda row: row["incoming"] and row["counterpart"] == "ANCHOR",
        )
        assert proposal["can_accept"] and proposal["state"] == "pending"
        decision = {"id": proposal["id"], "revision": proposal["revision"], "decision": "accept"}
        reply = SETUP + "/bond-decision" + query
        request(host, reply, facilitator, decision, HTTPStatus.CONFLICT)
        assert request(host, enrollment, facilitator)["stage"] == "draft"
        reopened = login(host, "invited")
        assert proposal in request(host, SETUP + query, reopened)["bonds"]
        key = str(uuid4())
        accepted = request(host, reply, reopened, decision, key=key)
        assert accepted["state"] == "accepted"
        assert request(host, reply, reopened, decision, key=key) == accepted

        active = wait_for(
            lambda: [request(host, enrollment, facilitator)], lambda row: row["stage"] == "active"
        )
        assert any(row["id"] == proposal["id"] for row in active["sheet"]["review"]["bonds"])
        current = request(host, SETUP + query, reopened)
        assert current["sheet_reset"]["character"] == before["sheet_reset"]["character"]
        assert any(
            row["callsign"] == "ANCHOR" and row["depth"] == 1
            for row in current["live_bonds"]["options"]
        )


def test_ai_bond_mail_and_character_bound_acceptance(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True, "bond_ai": True}
    with role_activity(tmp_path, **options) as host:
        first = login(host, "handler")
        second = login(host, "invited")
        outsider = login(host, "other")
        campaign = request(host, "/api/campaigns", first)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        prepare_handler_campaign(host, first, second, query)

        def read(route, viewer=first):
            return request(host, route + query, viewer)

        def write(route, values, viewer=first, status=HTTPStatus.OK, *, key=None):
            return request(host, route + query, viewer, values, status, key=key)

        plan = read(ZERO)
        kit = (
            plan["pilot_generator"]["girl_kits"]["MOCKINGBIRD"][0]
            | (plan["pilot_generator"]["frame_kits"]["JANUS"][0])
        )
        portrayal = {
            "girl_playbook": "MOCKINGBIRD",
            "frame_playbook": "JANUS",
            "voice": "Speak plainly and answer a question with a practical condition.",
        }
        seats = [
            {
                "callsign": name,
                "portrayal": portrayal,
                "controller_id": controller,
                "creation": kit | {"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"},
            }
            for name, controller in (
                ("WATCH", CONFIG.invited_user_id),
                ("LARK", CONFIG.handler_user_id),
                ("EXTRA", CONFIG.invited_user_id),
            )
        ]
        seats[-1]["portrayal"] = {"girl_playbook": "MOCKINGBIRD", "frame_playbook": "JANUS"}
        seats.append({"callsign": "UNFILED", "portrayal": portrayal})
        write(
            ZERO + "-plan",
            {
                "revision": plan["revision"],
                "goals": "Synthetic Bond review.",
                "difficulty": "normal",
                "facilitator": CONFIG.handler_user_id,
                "facilitator_only": False,
                "seats": {"player_count": 2, "ai_pilots": seats},
            },
        )
        write(ZERO + "-plan-vote", {"proposal": read(ZERO)["plan_proposal"], "approve": True})
        pilots = {row["callsign"]: row["id"] for row in read(ZERO)["ai_enrollment"]["pilots"]}
        assert not any(row.get("ai_pilot") for row in read(SETUP)["live_bonds"]["options"])
        watch, lark, extra = (INTAKE + pilots[name] for name in ("WATCH", "LARK", "EXTRA"))

        write("/api/activity/ai-settings", {"enabled": True, "revision": 0})
        for route in (watch, lark):
            active = wait_for(
                lambda route=route: [read(route)], lambda item: item["stage"] == "active"
            )
            assert active["sheet"]["review"]["bonds"]
        assert read(extra)["stage"] == "draft"
        bond_options = read(SETUP)["live_bonds"]["options"]
        assert {row["callsign"] for row in bond_options if row.get("ai_pilot")} == {
            "WATCH",
            "LARK",
        }
        assert not {"EXTRA", "UNFILED"} & {row["callsign"] for row in bond_options}
        ai_bond = wait_for(
            lambda: next(row for row in read(SETUP)["cadre"] if row["callsign"] == "WATCH")[
                "relationships"
            ],
            lambda row: row["callsign"] == "LARK" and row["depth"] == "Intense",
        )
        assert ai_bond["depth"] == "Intense"
        assert not any(
            {row["sender"], row["recipient"]} == {"WATCH", "LARK"}
            for row in read(SETUP)["live_bonds"]["requests"]
        )

        def change_fields(name, level, viewer=first):
            state = read(SETUP, viewer)["live_bonds"]
            target = next(row for row in state["options"] if row["callsign"] == name)
            return {
                "actor": state["actor"],
                "peer": target["token"],
                "revision": state["revision"],
                "after": level,
            }

        def file_change(name, level, viewer=first):
            return write(SETUP + "/live-bond", change_fields(name, level, viewer), viewer)

        def mail(identity, viewer):
            return next(
                (
                    row
                    for row in read(SETUP, viewer)["live_bonds"]["requests"]
                    if row["id"] == identity
                ),
                None,
            )

        def decide(identity, decision, viewer, status=HTTPStatus.OK, key=None):
            return write(
                SETUP + "/live-bond-decision",
                {"id": identity, "decision": decision},
                viewer,
                status,
                key=key,
            )

        initiated = wait_for(
            lambda: read(SETUP, second)["live_bonds"]["requests"],
            lambda row: row["sender"] == "LARK" and row["incoming"],
        )
        assert initiated["status"] == "pending" and initiated.get("actionable", True)
        assert "next watch" in initiated["proposal_note"]
        assert mail(initiated["id"], outsider) is None
        decide(initiated["id"], "accept", first, HTTPStatus.CONFLICT)
        decide(initiated["id"], "accept", second)
        assert mail(initiated["id"], second)["status"] == "accepted"

        calls = tmp_path / "role-runtime" / "bond-calls.jsonl"
        write("/api/activity/ai-settings", {"enabled": False, "revision": 1})
        held = file_change("LARK", 2)["id"]
        assert mail(held, first)["awaiting"] == "Awaiting AI Pilot response"
        assert mail(held, second) is None  # LARK's controller cannot read or act.
        decide(held, "accept", first, HTTPStatus.CONFLICT)
        decide(held, "accept", second, HTTPStatus.CONFLICT)
        before = len(calls.read_text().splitlines())
        assert mail(held, first)["status"] == "pending"
        assert len(calls.read_text().splitlines()) == before
        write("/api/activity/ai-settings", {"enabled": True, "revision": 2})
        phone_key = str(uuid4())
        fields = change_fields("WATCH", 2)
        filed = write(SETUP + "/live-bond", fields, key=phone_key)
        assert filed["automatic_target"]
        change = filed["id"]
        accepted = wait_for(
            lambda: read(SETUP)["live_bonds"]["requests"],
            lambda row: row["id"] == change and row["status"] == "accepted",
        )
        assert accepted["ai_reply"]["stance"] == "accept"
        assert accepted["recipient_id"] is None and mail(change, second) is None
        assert mail(change, outsider) is None
        assert write(SETUP + "/live-bond", fields, key=phone_key) == filed

        refusal = file_change("WATCH", 0)["id"]
        refused = wait_for(
            lambda: read(SETUP)["live_bonds"]["requests"],
            lambda row: row["id"] == refusal and row["status"] == "declined",
        )
        assert refused["ai_reply"]["stance"] == "refuse"
        fallback = file_change("WATCH", 1, second)["id"]
        waiting = wait_for(
            lambda: read(SETUP, second)["live_bonds"]["requests"],
            lambda row: row["id"] == fallback and row.get("ai_stance") == "wait",
        )
        assert waiting["status"] == "pending" and waiting["recipient_id"] is None
        assert mail(fallback, first) is None

        packets = [json.loads(line) for line in calls.read_text().splitlines()]
        handled = [
            packet
            for packet in packets
            if packet.get("pilot") == "WATCH" and packet.get("counterpart") == "BOT ZERO"
        ]
        assert [packet["proposed_bond"] for packet in handled] == ["Intense", "None"]
        assert handled[0]["dossier"]["voice"] == portrayal["voice"]
        assert handled[0]["shared_accounts"] == [] and "controller_id" not in handled[0]

    with role_activity(tmp_path, **options) as host:
        first = login(host, "handler")
        second = login(host, "invited")
        state = request(host, SETUP + query, first)
        record = next(row for row in state["live_bonds"]["requests"] if row["id"] == change)
        assert record["status"] == "accepted" and record["ai_reply"]["stance"] == "accept"
        persisted = request(host, SETUP + query, second)["live_bonds"]["requests"]
        waiting = next(row for row in persisted if row["id"] == fallback)
        assert waiting["status"] == "pending" and waiting["ai_reply"]["stance"] == "wait"
        assert waiting["recipient_id"] is None
        watcher = next(row for row in state["cadre"] if row["callsign"] == "WATCH")
        owner = next(row for row in state["cadre"] if row["callsign"] == "BOT ZERO")
        assert any(
            row["callsign"] == "BOT ZERO" and row["depth"] == "Intense"
            for row in watcher["relationships"]
        )
        assert any(
            row["callsign"] == "WATCH" and row["depth"] == "Intense"
            for row in owner["relationships"]
        )
        assert not any(row["id"] == held for row in persisted)
