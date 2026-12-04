"""Exercise Session Zero ownership with the Activity's simulated Discord sign-in."""

from http import HTTPStatus
from uuid import UUID, uuid4

import mission_lab
from campaign_registry import CampaignRegistry
from discord_test_host import CONFIG, IDENTITIES, MANAGED_CHANNELS
from test_artwork_activity import offline_activity, request, sign_in

from girlframe.services.m2_game import GameService
from girlframe.services.p1_facilitator import FacilitatorService
from girlframe.services.read_only_bot import GuildViewer


def file_fixture_appointment(runtime, monkeypatch, campaign, person, *, key="fixture-appoint"):
    monkeypatch.setattr(mission_lab, "RUNTIME", runtime)
    registry = CampaignRegistry(next(runtime.rglob("managed-fixture.sqlite3")))
    binding = next(
        item
        for item in registry.bindings(CONFIG.client_id, CONFIG.guild_id)
        if UUID(item.id) == UUID(campaign)
    )
    admin = GuildViewer(int(CONFIG.handler_user_id), int(binding.guild_id), True, True)
    store = mission_lab.open_managed_campaign(binding, initialize=False).store
    try:
        return FacilitatorService(GameService(store)).configure(admin, key, "user", int(person))[
            "event"
        ]
    finally:
        store.engine.dispose()


def assert_shared_setup(host, path, owner, *, can_file_ai_pilot=False, goals=""):
    # Campaign members can read the setup summary without entering the private group.
    shared = request(host, path, owner)
    assert shared["shared_campaign_setup"] and not shared["in_group"]
    assert shared["goals"] == goals
    assert not shared["can_set_group"]
    assert not shared["can_edit_plan"] and not shared["can_manage_plan_settings"]
    assert not shared.get("can_approve_plan")
    assert not shared["handler_review"]["can_decide"]
    assert shared["handler_review"]["appointment"] is None
    assert {"own_notes", "sheets", "input_status", "profile", "seats"}.isdisjoint(shared)
    assert shared["can_file_ai_pilot"] is can_file_ai_pilot
    assert ("pilot_generator" in shared) is can_file_ai_pilot
    worksheet = path.replace("/session-zero?", "/session-zero-worksheet?", 1)
    request(host, worksheet, owner, status=HTTPStatus.FORBIDDEN)


def test_session_zero_difficulty_and_cast_use_the_current_private_group(tmp_path, monkeypatch):
    with offline_activity(tmp_path, "--bound-roster", "--managed-campaigns") as host:
        handler, pilot, other = (sign_in(host, role) for role in ("handler", "invited", "other"))
        campaigns = request(host, f"/api/campaigns?channel={MANAGED_CHANNELS[0]}", handler)
        north = campaigns["preferred"]
        south = next(
            row["id"] for row in campaigns["campaigns"] if row["name"] == "Southern Signal"
        )

        def route(name, campaign=north):
            return f"/api/campaign-opening/{name}?campaign={campaign}"

        def get(owner=handler, campaign=north):
            return request(host, route("session-zero", campaign), owner)

        def post(name, owner, data, status=HTTPStatus.OK):
            return request(host, route("session-zero-" + name), owner, data, status=status)

        for owner in (pilot, other):
            request(host, f"/api/player-setup?campaign={north}", owner)
            assert_shared_setup(host, route("session-zero"), owner)
        hm, pm = (IDENTITIES[role] for role in ("handler", "invited"))
        members = {"revision": get()["revision"], "members": [hm, pm]}
        post("group", pilot, members, HTTPStatus.CONFLICT)
        post("group", handler, members)
        profile = {
            "member": hm,
            "control": "ai",
            "name": "Sable",
            "archetype": "Advocate",
            "appearance": "A blue flight jacket.",
            "personality": "Waits for a call.",
        }
        post("propose", handler, {"revision": get()["revision"], "profile": profile})
        nomination = get()["proposal"]
        assert get()["handler_review"]["status"] == "unassigned"
        assert not get()["handler_review"]["can_decide"]
        rejected = post(
            "handler-vote",
            handler,
            {
                "proposal": nomination,
                "approve": True,
                "appointment": "missing",
            },
            HTTPStatus.CONFLICT,
        )
        assert "Assign a named Facilitator" in rejected["error"]
        appointment = file_fixture_appointment(tmp_path, monkeypatch, north, hm)
        pending = get()
        assert pending["handler_review"] == {
            "status": "awaiting",
            "can_decide": True,
            "appointment": appointment,
        }
        assert "approvals" not in pending and "own_approval" not in pending
        assert not pending["plan_proposal"]
        intent = {"proposal": nomination, "approve": True, "appointment": appointment}
        assert not get(pilot)["handler_review"]["can_decide"]
        assert get(pilot)["handler_review"]["appointment"] is None
        post("handler-vote", pilot, intent, HTTPStatus.CONFLICT)
        post("handler-vote", other, intent, HTTPStatus.CONFLICT)
        post("handler-vote", handler, intent)
        assert get(pilot)["handler_review"]["status"] == "approved"
        assert get(pilot)["handler_ready"] == hm
        assert get(pilot)["player_count"] == 1
        assert set(get(pilot)["difficulty_options"]) == {"narrative", "normal", "hard"}
        presets = get()["pilot_generator"]["portrayals"]
        assert len({item["archetype"] for item in presets}) == len(presets) == 12
        assert get(pilot)["can_file_ai_pilot"]
        assert not get(pilot)["can_manage_plan_settings"]
        assert get(pilot)["pilot_generator"]["portrayals"] == presets
        plan = {
            "revision": get()["revision"],
            "difficulty": "narrative",
            "goals": "Find out who owns the relay.",
            "seats": {"player_count": 1, "ai_pilots": [{"callsign": "Orchard"}]},
        }
        post("plan", pilot, plan, HTTPStatus.CONFLICT)
        post("plan", handler, plan | {"seats": {"player_count": 2}}, HTTPStatus.CONFLICT)
        post("plan", handler, plan)
        first_plan = get()
        assert first_plan["facilitator"] == hm and first_plan["can_approve_plan"]
        assert not get(pilot)["can_approve_plan"]
        prior = first_plan["plan_proposal"]
        post("plan-vote", pilot, {"proposal": prior, "approve": True}, HTTPStatus.CONFLICT)
        post("plan-vote", handler, {"proposal": prior, "approve": True})
        mixed = presets[0] | {"voice": presets[1]["voice"], "vibe": "Quiet and irreverent"}
        post(
            "plan",
            handler,
            plan
            | {
                "revision": get()["revision"],
                "difficulty": "hard",
                "facilitator": pm,
                "facilitator_only": False,
                "seats": {
                    "player_count": 1,
                    "ai_pilots": [{"callsign": "Orchard", "portrayal": mixed}],
                },
            },
        )
        assert get(pilot)["plan_approvals"] == 0
        assert get(pilot)["facilitator"] == pm and get(pilot)["is_pilot"]
        assert get(pilot)["seats"]["ai_pilots"][0]["callsign"] == "Orchard"
        assert get(pilot)["seats"]["ai_pilots"][0]["portrayal"] == mixed
        post("plan-vote", pilot, {"proposal": prior, "approve": True}, HTTPStatus.CONFLICT)
        post("plan-vote", pilot, {"proposal": get()["plan_proposal"], "approve": True})
        assert get()["plan_approved"] and get()["handler_review"]["can_decide"]
        assert not get(pilot)["handler_review"]["can_decide"]
        assert_shared_setup(
            host, route("session-zero"), other, can_file_ai_pilot=True, goals=plan["goals"]
        )
        assert get(handler, south)["members"] == []
        post(
            "open",
            handler,
            {"revision": get()["revision"], "introduction": "Cadre, check in.", "days": 3},
            HTTPStatus.CONFLICT,
        )

    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_CAMPAIGNS", str(UUID(north)))
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-token")
    with offline_activity(
        tmp_path, "--bound-roster", "--managed-campaigns", "--ai-provider-stub"
    ) as reopened:
        fresh = sign_in(reopened, "handler")
        path = f"/api/campaign-opening/session-zero?campaign={north}"
        request(reopened, path, handler, status=HTTPStatus.UNAUTHORIZED)
        state = request(reopened, path, fresh)
        assert state["handler_ready"] == hm and state["handler_review"]["can_decide"]
        assert state["handler_review"]["status"] == "approved"
        peer = sign_in(reopened, "invited")
        scene_vote = f"/api/director/{uuid4()}/session-zero-handler-vote?campaign={north}"
        # The other server-side adapter cannot fall back to unanimous voting.
        request(
            reopened,
            scene_vote,
            peer,
            {"proposal": nomination, "approve": True},
            HTTPStatus.BAD_REQUEST,
        )
        request(reopened, scene_vote, peer, intent, HTTPStatus.CONFLICT)
        request(
            reopened,
            f"/api/campaign-opening/session-zero-handler-vote?campaign={north}",
            fresh,
            intent | {"approve": False},
        )
        after = request(reopened, path, fresh)
        assert after["handler_review"]["status"] == "awaiting" and after["plan_approved"]
