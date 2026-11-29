"""The managed Activity uses real creation choices and Core authority boundaries."""

from http import HTTPStatus
from uuid import uuid4

import pytest
from player_setup import OWNER_CREATION_FIELDS, PlayerSetup
from test_campaign_role_access import CONFIG, request, role_activity
from test_creation import selected
from test_creation_review import ready as ready_creation
from test_handler_pilot_view import login
from test_ledger import ADMIN, OTHER, PLAYER
from test_ledger import ledger as ledger_fixture
from test_m2_game import state
from test_world_service import ready as ready_world

from girlframe.engine import m3_wyvern as wyvern
from girlframe.engine.creation import CreationDraft
from girlframe.engine.creation_review import CreationRulings
from girlframe.engine.m2 import ReleaseApproval
from girlframe.engine.m2_registry import registry_digest
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.m3_world_state import Npc
from girlframe.services.m2_game import GameService
from girlframe.services.m3_privileges import purchase_proof
from girlframe.services.onboarding import WorkflowError

ledger = ledger_fixture


def test_two_bonded_pilots_activate_in_a_short_campaign_and_admit_a_core(tmp_path):
    setup = "/api/player-setup"
    rulings = "/api/campaign-opening/intake-rulings"
    cores = "/api/campaign-opening/core-setup"
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        first, second, organizer, late = (
            login(host, role) for role in ("role-pilot", "invited", "handler", "other")
        )
        query = "?campaign=" + request(host, "/api/campaigns", first)["campaigns"][0]["id"]

        def get(path, who):
            return request(host, path + query, who)

        def post(path, who, body, status=HTTPStatus.OK, *, key=None):
            return request(host, path + query, who, body, status, key=key)

        def profile(who, callsign, girl, frame):
            post(
                setup + "/profile",
                who,
                {
                    "revision": get(setup, who)["revision"],
                    "callsign": callsign,
                    "girl_playbook": girl,
                    "frame_playbook": frame,
                },
            )

        mode = {
            "operation": "requisition-mode",
            "mode": "short_game",
            "revision": get(rulings, organizer)["revision"],
        }
        post(rulings, first, mode, HTTPStatus.CONFLICT)
        post(rulings, organizer, mode)
        for who, name, frame in ((first, "LATCH", "JANUS"), (second, "CATCH", "THE ENFORCER")):
            profile(who, name, "BONDED", frame)
        presenter = get(setup, first)["bond_setup"]
        peer = next(x for x in presenter["targets"] if x["id"] == CONFIG.invited_user_id)
        proposal = post(
            setup + "/bond",
            first,
            {
                "target": peer["id"],
                "source_revision": presenter["source_revision"],
                "target_revision": peer["revision"],
                "prompt": 0,
                "context": "A synthetic pair.",
            },
        )
        post(
            setup + "/bond-decision",
            second,
            {
                "id": proposal["id"],
                "revision": proposal["revision"],
                "decision": "accept",
            },
        )
        expected = {}
        for who, target, indices in ((first, second, (0, 1)), (second, first, (2, 3))):
            file = get(setup, who)
            assert file["review"]["starting_bonds"]["primary"] == proposal["id"]
            (work,) = file["creation_choices"]["pairs"]
            names = [file["creation_choices"]["pair_assets"][index] for index in indices]
            post(
                setup + "/creation-choice",
                who,
                {
                    "operation": "pair",
                    "id": work["bond_id"],
                    "bond_revision": work["bond_revision"],
                    "revision": work["revision"],
                    "choice": {"names": names},
                },
            )
            expected[target] = names
        frames = (
            (first, "JANUS", "frame.janus.universal-plug", "Universal Plug"),
            (second, "THE ENFORCER", "frame.enforcer.personal-firearm", "Personal Firearm"),
        )
        for who, frame, rule, title in frames:
            file = get(setup, who)
            assert file["enrollment"]["pair_names"] == expected[who]
            assert rule in {item["id"] for item in file["options"]["starting_requisitions"]}
            base = selected("BONDED", frame).model_dump(mode="json")
            draft = {k: value for k, value in base.items() if k in OWNER_CREATION_FIELDS}
            draft.update(
                starting_requisition=rule,
                pair_asset_descriptions=[
                    {"name": name, "description": "Synthetic Asset."} for name in expected[who]
                ],
            )
            build = {
                "revision": file["revision"],
                "character_revision": file["character_revision"],
                "pair_token": file["draft"]["pair_source_token"],
                "draft": draft,
            }
            post(
                setup + "/build",
                who,
                build
                | {
                    "draft": draft | {"starting_requisition": "frame.wyvern.crushing-bulk"},
                },
                HTTPStatus.CONFLICT,
            )
            post(setup + "/build", who, build)
            review = get(setup, who)["review"]
            assert review["ready"], review["issues"]
            post(
                setup + "/review",
                who,
                {
                    "revision": review["revision"],
                    "fingerprint": review["fingerprint"],
                },
            )
            post(setup + "/activate", who, {"fingerprint": review["fingerprint"]})
            profile_data = get(setup, who)["profile"]
            assert profile_data["starting_requisition"] == title
            if frame == "THE ENFORCER":
                assert (
                    sum(
                        asset["name"] == "Personal Firearm" for asset in profile_data["girl_assets"]
                    )
                    == 1
                )

        profile(late, "RESERVE", "PRINCESS", "JANUS")
        desk = get(rulings, organizer)
        (pilot,) = desk["princesses"]
        assert desk["mode_locked"] and pilot["callsign"] == "RESERVE"
        ruling = {
            "operation": "princess-status",
            "revision": desk["revision"],
            "pilot": pilot["id"],
            "character_revision": pilot["revision"],
            "reason": "Preserve the existing Ace appointment.",
        }
        post(rulings, late, ruling, HTTPStatus.CONFLICT)
        post(rulings, organizer, ruling)
        reserve = get(setup, late)
        assert reserve["review"]["status"] == "Wings"
        assert get(setup, first)["profile"]["status"] == "Dog"
        assert get(setup, second)["profile"]["status"] == "Ace"

        assert get(cores, first)["can_request"]
        core = post(cores, first, {"operation": "request", "controller": CONFIG.invited_user_id})[
            "id"
        ]
        detail = cores + "?record=" + core + "&campaign=" + query.partition("=")[2]
        source = request(host, detail, second)
        change = {
            "id": core,
            "revision": source["revision"],
            "game_revision": source["game_revision"],
        }
        facts = {
            "appearance": "An established original Core.",
            "heat": 0,
            "identities": ["Resolute"],
            "girl_assets": [],
            "exposed": False,
            "account": "Original inspection fixture.",
            "facts_confirmed": True,
            "recovered_profile": "bereaved",
        }
        post(cores, first, change | {"operation": "facts", "facts": facts}, HTTPStatus.CONFLICT)
        post(cores, second, change | {"operation": "facts", "facts": facts})
        assert request(host, detail, first)["setup"]["facts"] is None
        request(host, detail, late, status=HTTPStatus.FORBIDDEN)
        source = request(host, detail, organizer)
        assert source["judge"] and source["setup"]["facts"]["account"] == facts["account"]
        assert source["setup"]["facts"]["recovered_profile"] == "bereaved"
        approve = {
            "id": core,
            "revision": source["revision"],
            "game_revision": source["game_revision"],
            "operation": "review",
            "approve": True,
            "account": "Established facts checked.",
        }
        post(cores, second, approve, HTTPStatus.CONFLICT)
        assert not get(setup, first)["cadre_cores"]
        key = str(uuid4())
        result = post(cores, organizer, approve, key=key)
        assert result["phase"] == "admitted"
        assert post(cores, organizer, approve, key=key) == result

    with role_activity(tmp_path, bot_handler=True) as reopened:
        first = login(reopened, "role-pilot")
        second = login(reopened, "invited")
        result = request(reopened, cores + query, first)
        assert len(result["cores"]) == 1
        assert result["tasks"][0]["phase"] == "admitted"
        expected = {
            "actor": result["cores"][0]["actor"],
            "name": "Harpy Core",
            "frame": "JANUS",
            "frame_name": "Synthetic Frame",
            "frame_owner": "LATCH",
            "attached": True,
            "alive": True,
        }
        assert request(reopened, setup + query, first)["cadre_cores"] == [expected]
        assert request(reopened, setup + query, second)["cadre_cores"] == [
            expected | {"frame_name": None}
        ]
        stored = request(reopened, detail, second)["setup"]["facts"]
        assert stored["recovered_profile"] == "bereaved"
        assert (
            request(reopened, setup + query, first)["profile"]["starting_requisition"]
            == "Universal Plug"
        )


def test_activity_links_only_the_owners_saved_npc_bond(ledger):
    world, game = ready_world(ledger)
    activity = PlayerSetup(ledger, ADMIN, PLAYER, OTHER, bound_roster=True)
    bond = state(game).sheets[str(PLAYER.user_id)].review.creation.npc_bonds[0]
    npc = Npc(
        id="contact",
        name=bond.name or "Test Contact",
        detail="A synthetic contact.",
        jobs=("civilian",),
        controller=ADMIN.user_id,
        cell=(0, 0),
        revealed=True,
    )
    world.npc(ADMIN, "introduce-contact", state(game).revision, npc)
    with ledger.engine.connect() as connection:
        options = activity.profile_bonds(connection, PLAYER, state(game))["npc_assignment"]
    target, _ = next(item for item in options["options"] if item[0].endswith(":contact"))
    form = {"target": target, "revision": options["game_revision"]}
    with pytest.raises(WorkflowError, match="own saved"):
        activity.perform(ADMIN, "wrong-owner", "npc-bond", form)
    saved = activity.perform(PLAYER, "link-contact", "npc-bond", form)
    assert activity.perform(PLAYER, "link-contact", "npc-bond", form) == saved
    assert state(game).world.npcs[0].bonds == {"pilot:2": 1}
    with ledger.engine.connect() as connection:
        view = activity.profile_bonds(connection, PLAYER, state(game))
    (contact,) = [row for row in view["npc_bonds"] if row["callsign"] == npc.name]
    assert contact["token"] == ActorRef(kind="npc", entity=npc.id).token
    assert contact["origin"] == "Starting NPC Bond" and not contact.get("status")


def test_wyvern_starting_questions_are_owned_and_free(ledger):
    review, creation, handler = ready_creation(ledger, frame=wyvern.FRAME)
    ledger.policy = ledger.policy.model_copy(
        update={
            "owner_intense_tag_bonus": 2,
            "m2_approval": ReleaseApproval(
                registry_sha256=registry_digest(),
                reviewer="synthetic fixture",
                reference="local only",
            ),
        }
    )
    handler.rulings(
        ADMIN,
        "short-game",
        handler.roster(ADMIN)["revision"],
        CreationRulings(requisition_mode="short_game"),
    )
    questions = ["What sleeps in the unused crane?", "Why did the clocks go silent?"]
    for count in (1, 2):
        current = creation.get(PLAYER)
        body = current.draft.model_dump(mode="python") | {
            "starting_requisition": wyvern.DEEP,
            "starting_exploration": tuple(questions[:count]),
        }
        draft = CreationDraft.model_validate(body)
        creation.save(
            PLAYER,
            "exploration-" + str(count),
            current.revision,
            current.character_revision,
            draft,
            expected_pair_token=draft.pair_source_token,
        )
        progress = review.get(PLAYER)
        assert progress.sheet.ready_for_rules_review is (count == 2)
    review.save(PLAYER, "confirm-creation", progress.saved_revision, progress.fingerprint)
    game = GameService(ledger)
    game.activate(PLAYER, "activate-with-questions", progress.fingerprint)
    active = state(game)
    actor = current_ref(active, PLAYER.user_id)
    (receipt,) = active.requisitions
    assert receipt.actor == actor and receipt.rule_id == wyvern.DEEP and receipt.price == 0
    assert set(questions) <= set(wyvern.questions(active, actor).values())
    with ledger.engine.connect() as connection:
        purchase_proof(connection, ledger, receipt)
