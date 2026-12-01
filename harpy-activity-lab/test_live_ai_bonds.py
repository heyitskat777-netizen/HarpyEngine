"""Reviewed AI Bond changes in the offline Discord Activity."""

import json
from http import HTTPStatus
from uuid import uuid4

from test_ai_pilot_intake import INTAKE, SETUP, ZERO, proposal
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import prepare_handler_campaign
from test_handler_pilot_view import login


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

        def intake(route, step, values):
            return write(route, {"step": step, "payload": values})

        bond = intake(watch, "bond", proposal(read(watch), pilots["LARK"]))
        write(
            SETUP + "/bond-decision",
            {"id": bond["id"], "revision": bond["revision"], "decision": "accept"},
        )
        draft = read(lark)
        intake(
            lark,
            "select-bond",
            {
                "id": bond["id"],
                "revision": draft["revision"],
                "character_revision": draft["character_revision"],
            },
        )
        bond = intake(extra, "bond", proposal(read(extra), pilots["WATCH"]))
        write(
            SETUP + "/bond-decision",
            {"id": bond["id"], "revision": bond["revision"], "decision": "accept"},
        )
        for route in (watch, lark, extra):
            review = read(route)["review"]
            assert review["ready"], review["issues"]
            intake(
                route,
                "review",
                {"revision": review["revision"], "fingerprint": review["fingerprint"]},
            )
            intake(route, "activate", {"fingerprint": review["fingerprint"]})
        assert read(extra)["stage"] == "active"
        bond_options = read(SETUP)["live_bonds"]["options"]
        assert {row["callsign"] for row in bond_options if row.get("ai_pilot")} == {
            "WATCH",
            "LARK",
        }
        assert not {"EXTRA", "UNFILED"} & {row["callsign"] for row in bond_options}

        def file_change(name, level, viewer=first, *, key=None):
            state = read(SETUP, viewer)["live_bonds"]
            target = next(row for row in state["options"] if row["callsign"] == name)
            values = {
                "actor": state["actor"],
                "peer": target["token"],
                "revision": state["revision"],
                "after": level,
            }
            return write(SETUP + "/live-bond", values, viewer, key=key)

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

        held = file_change("LARK", 1)["id"]
        assert mail(held, first)["awaiting"] == "Awaiting independent reviewer"
        assert mail(held, second) is None
        decide(held, "accept", first, HTTPStatus.CONFLICT)
        decide(held, "accept", second, HTTPStatus.CONFLICT)
        calls = tmp_path / "role-runtime" / "bond-calls.jsonl"
        assert not calls.exists()

        write("/api/activity/ai-settings", {"enabled": True, "revision": 0})
        phone_key = str(uuid4())
        filed = file_change("WATCH", 2, key=phone_key)
        assert filed["ai_status"] == "ready"
        change = filed["id"]
        assert file_change("WATCH", 2, key=phone_key)["id"] == change
        assert len(calls.read_text().splitlines()) == 1
        assert mail(change, first)["awaiting"] == "Awaiting countersignature"
        assert mail(change, first)["ai_stance"] == "accept"
        assert "ai_reply" not in mail(change, first)
        countersign = mail(change, second)
        assert countersign["actionable"] and countersign["recipient_id"] == CONFIG.invited_user_id
        assert countersign["ai_reply"]["stance"] == "accept"
        assert mail(change, outsider) is None
        assert (
            next(row for row in read(SETUP)["live_bonds"]["options"] if row["callsign"] == "WATCH")[
                "depth"
            ]
            == 0
        )
        decide(change, "accept", outsider, HTTPStatus.CONFLICT)
        decide(change, "accept", first, HTTPStatus.CONFLICT)
        countersign_key = str(uuid4())
        accepted = decide(change, "accept", second, key=countersign_key)
        assert decide(change, "accept", second, key=countersign_key) == accepted
        assert mail(change, first)["ai_reply"] == countersign["ai_reply"]

        fallback = file_change("WATCH", 1, second)["id"]
        assert mail(fallback, first)["actionable"]
        assert mail(fallback, first)["ai_reply"]["stance"] == "wait"
        decide(fallback, "accept", second, HTTPStatus.CONFLICT)
        decide(fallback, "decline", first)

        refusal = file_change("WATCH", 0)["id"]
        assert mail(refusal, second)["ai_reply"]["stance"] == "refuse"
        decide(refusal, "decline", second)
        assert "ai_reply" not in mail(refusal, first)
        response = write(SETUP + "/live-bond-ai-response", {"id": held})
        assert response["ai_status"] == "ready" and mail(held, first)["ai_stance"] == "wait"
        assert mail(held, first)["recipient_id"] is None
        packets = [json.loads(line) for line in calls.read_text().splitlines()]
        assert len(packets) == 4
        assert packets[0]["dossier"]["voice"] == portrayal["voice"]
        assert packets[0]["counterpart"] == "BOT ZERO"
        assert packets[0]["shared_accounts"] == [] and "controller_id" not in packets[0]

    with role_activity(tmp_path, **options) as host:
        first = login(host, "handler")
        second = login(host, "invited")
        state = request(host, SETUP + query, first)
        record = next(row for row in state["live_bonds"]["requests"] if row["id"] == change)
        assert record["status"] == "accepted" and record["ai_reply"]["stance"] == "accept"
        waiting = next(row for row in state["live_bonds"]["requests"] if row["id"] == held)
        assert waiting["status"] == "pending" and waiting["recipient_id"] is None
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
        assert not any(
            row["id"] == held
            for row in request(host, SETUP + query, second)["live_bonds"]["requests"]
        )
