"""Owned AI Bond choices in the offline Discord Activity."""

import json
from http import HTTPStatus
from uuid import uuid4

from test_ai_pilot_intake import INTAKE, SETUP, ZERO
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import prepare_handler_campaign
from test_handler_pilot_view import login
from test_handler_scene_choices import wait_for

from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_mockingbird_state import PERSON


def test_scene_impersonation_uses_the_selected_active_ai_pilot(tmp_path):
    options = {"bot_handler": True, "session_zero_setup": True, "bond_ai": True, "rolls": [(4, 4)]}
    with role_activity(tmp_path, **options) as host:
        facilitator, peer = (login(host, name) for name in ("handler", "invited"))
        query = "?campaign=" + request(host, "/api/campaigns", facilitator)["campaigns"][0]["id"]
        prepare_handler_campaign(host, facilitator, peer, query)

        def read(path, viewer=facilitator):
            return request(host, path + query, viewer)

        def write(path, data, viewer=facilitator, status=HTTPStatus.OK, *, key=None):
            return request(host, path + query, viewer, data, status, key=key)

        plan = read(ZERO)
        kits = plan["pilot_generator"]
        seats = []
        for name, girl, frame in (
            ("WATCH", "MOCKINGBIRD", "JANUS"),
            ("LARK", "STIM-BLISSED", "THE ENFORCER"),
        ):
            books = {"girl_playbook": girl, "frame_playbook": frame}
            draft = kits["girl_kits"][girl][0] | kits["frame_kits"][frame][0] | books
            seats.append(
                {
                    "callsign": name,
                    "portrayal": books | {"voice": "Report observed facts in short sentences."},
                    "creation": draft,
                }
            )
        write(
            ZERO + "-plan",
            {
                "revision": plan["revision"],
                "difficulty": "normal",
                "goals": "Run the relay drill.",
                "facilitator": CONFIG.handler_user_id,
                "seats": {"player_count": 2, "ai_pilots": seats + [{"callsign": "RESERVE"}]},
            },
        )
        write(ZERO + "-plan-vote", {"proposal": read(ZERO)["plan_proposal"], "approve": True})
        enrolled = read(ZERO)["ai_enrollment"]["pilots"]
        write("/api/activity/ai-settings", {"enabled": True, "revision": 0})
        for pilot in enrolled[:2]:
            wait_for(
                lambda pilot=pilot: [read(INTAKE + pilot["id"])],
                lambda dossier: dossier["stage"] == "active",
            )
        policy = read("/api/activity/ai-setup")["policy"]
        write("/api/activity/ai-settings", {"enabled": False, "revision": policy["revision"]})

        room = write(SETUP + "/room-create", {"name": "AI relay drill", "location": "Hangar Deck"})[
            "room"
        ]
        invite = write(SETUP + "/scene-invite", {"room": room, "recipient": CONFIG.invited_user_id})
        write(SETUP + "/scene-invite-decision", {"id": invite["id"], "decision": "accept"}, peer)
        write(SETUP + "/enter-scene", {"room": room}, peer)

        impersonate = "/api/activity/impersonate"
        plays = impersonate + "/plays"
        picker = impersonate + query + "&room=" + room
        actors = {
            entry["name"]: entry["id"] for entry in request(host, picker, facilitator)["characters"]
        }
        assert set(actors) == {"WATCH", "LARK"}

        def inspect(actor, viewer=facilitator, status=HTTPStatus.OK):
            path = plays + query + "&room=" + room + "&character=" + actor
            return request(host, path, viewer, status=status)

        def file(actor, step, data, status=HTTPStatus.OK, *, key=None):
            return write(
                plays,
                {"room": room, "character": actor, "step": step, "data": data},
                status=status,
                key=key,
            )

        watch, lark = actors["WATCH"], actors["LARK"]
        inspect(watch, peer, HTTPStatus.FORBIDDEN)
        assert inspect(watch)["scene"] is None
        human = ActorRef(
            kind="pilot",
            entity=CONFIG.invited_user_id,
            incarnation=read(SETUP, peer)["sheet_reset"]["character"],
        ).token
        inspect(human, status=HTTPStatus.FORBIDDEN)
        file(human, "enter-scene", {}, HTTPStatus.CONFLICT)

        for actor in (watch, lark):
            file(actor, "enter-scene", {})
        watch_scene, lark_scene = (inspect(actor)["scene"] for actor in (watch, lark))
        assert PERSON in {item["id"] for item in watch_scene["plays"]}
        assert PERSON not in {item["id"] for item in lark_scene["plays"]}
        assert {target["label"] for target in watch_scene["options"]["flirt"]["targets"]} == {
            "LARK",
            "BOT ONE",
        }
        invalid = {
            "play": PERSON,
            "target": [human],
            "character_revision": lark_scene["keep"]["character_revision"],
            "confirmed": True,
            "context": "Attempt to use the other pilot’s specialist Play.",
        }
        file(lark, "scene-start", invalid, HTTPStatus.BAD_REQUEST)
        reason = "The feedback is rising while WATCH holds the receiver."
        data = {
            "context": "Hold the receiver through the feedback.",
            "trigger_reason": "  " + reason + "  ",
            "confirmed": True,
            "character_revision": watch_scene["keep"]["character_revision"],
        }
        invalid_trigger = file(
            watch, "keep-start", data | {"trigger_reason": "   "}, HTTPStatus.CONFLICT
        )
        assert "Explain why this Play triggers" in invalid_trigger["error"]
        file(watch, "keep-start", data | {"character_revision": -1}, HTTPStatus.CONFLICT)
        key = str(uuid4())
        roll = file(watch, "keep-start", data, key=key)
        assert file(watch, "keep-start", data, key=key) == roll
        assert inspect(watch)["scene"]["keep"]["current"]["trigger_reason"] == reason
        assert not inspect(lark)["scene"]["keep"]["can_start"]
        transcript = f"/api/rooms/{room}/transcript"
        receipt = wait_for(
            lambda: read(transcript, peer)["receipts"], lambda item: item["roll"] is not None
        )
        assert receipt["id"] == roll["action_id"]
        assert receipt["pilot"] == "WATCH" and receipt["filed_by"] == "BOT ZERO"
        assert receipt["roll"] == {"faces": [4, 4], "pre_total": 8}
        assert "trigger_reason" not in receipt
        (peer_choice,) = receipt["pending"]
        assert peer_choice["kind"] == "tag_window" and peer_choice["owner"] == "viewer"
        file(
            watch,
            "keep-choice",
            {
                "role": "pilot",
                "id": peer_choice["id"],
                "revision": peer_choice["revision"],
                "answer": {"options": ["pass"]},
            },
            HTTPStatus.CONFLICT,
        )
        file(watch, "keep-choice", {"role": "handler"}, HTTPStatus.BAD_REQUEST)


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
        peer = next(
            x for x in read(SETUP, second)["live_bonds"]["options"] if x["callsign"] == "LARK"
        )
        assert peer["accepted_note"] == initiated["proposal_note"]
        assert initiated["proposal_note"] not in json.dumps(read(SETUP, outsider))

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
