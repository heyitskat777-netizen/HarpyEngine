"""Native bot-owned setup, private ownership and full owner activation."""

from uuid import uuid4

import mission_lab as mission_lab
import pytest
import sqlalchemy as sa
from bot_enrollment import BotEnrollment
from test_creation import selected
from test_ledger import ADMIN, OTHER, PLAYER, seed
from test_ledger import ledger as ledger_fixture

from girlframe.database import tables
from girlframe.engine.bonds import BondProposal
from girlframe.engine.creation_details import InitialConditions
from girlframe.engine.creation_review import CreationRulings
from girlframe.engine.m2 import ReleaseApproval
from girlframe.engine.m2_registry import registry_digest
from girlframe.engine.session_zero import CHARACTER_NOTES_LIMIT
from girlframe.engine.shared_setup import CallsignChoice
from girlframe.services.activity_session_zero import SessionZeroDesk
from girlframe.services.bonds import BondService
from girlframe.services.creation import CreationService
from girlframe.services.creation_coordination import CoordinationService
from girlframe.services.creation_review import CreationReviewService
from girlframe.services.handler_setup import HandlerService
from girlframe.services.m2_game import GameService
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError
from girlframe.services.read_only_bot import GuildViewer
from girlframe.services.session_zero import SessionZeroService
from girlframe.services.shared_setup import SharedSetupService

ledger = ledger_fixture


def count(store, table):
    with store.engine.connect() as c:
        return c.scalar(sa.select(sa.func.count()).select_from(table))


def prepare(store, girl="MOCKINGBIRD", frame="JANUS"):
    store.policy = store.policy.model_copy(
        update={
            "owner_initial_conditions": InitialConditions(),
            "owner_creation_rulings": CreationRulings(provenance="owner_approved_campaign_ruling"),
            "owner_intense_tag_bonus": 2,
            "m2_approval": ReleaseApproval(
                registry_sha256=registry_digest(),
                reviewer="synthetic bot enrollment test",
                reference="isolated test only",
            ),
        }
    )
    seed(store, PLAYER, girl=girl, frame=frame)
    seed(store, OTHER)
    store.join(ADMIN, "join-setup-owner")
    bot = GuildViewer(store.policy.application_id, store.policy.guild_id, True, False)
    store.join(bot, "join-handler-bot")
    HandlerService(store).appoint(ADMIN, "appoint-handler-bot", 0, bot.user_id)
    return BotEnrollment(store, bot)


def tasks(store, owner=PLAYER):
    with store.engine.connect() as c:
        return CoordinationService(store)._latest(c, owner.user_id)


def request(bot, owner=PLAYER, retry=False, key=None):
    view = bot.view(owner)
    data = {"character_revision": view["character_revision"], "context": view["context"]}
    if retry:
        data["retry_declined"] = True
    return bot.request(owner, key or str(uuid4()), data), data


@pytest.mark.parametrize("session_zero", [False, True])
def test_bot_assigns_status_and_both_owners_activate_and_reopen(ledger, session_zero):
    bot = prepare(ledger)
    before = count(ledger, tables.creation_drafts)
    bot.reconcile()
    assert count(ledger, tables.creation_drafts) == before
    handler = HandlerService(ledger)
    with ledger.engine.connect() as c:
        order = handler.current(c)[1].status_order
        assert [ref.user_id for ref in order] == [PLAYER.user_id, OTHER.user_id]
        assert not load_state(c, ledger.campaign_id).sheets
    events = count(ledger, tables.events)
    assert bot.reconcile()["actions"] == []
    assert count(ledger, tables.events) == events
    bonds = BondService(ledger)
    row = bonds.propose(
        PLAYER,
        "pilot-bond-offer",
        1,
        1,
        BondProposal(target_id=OTHER.user_id, prompt=0, context="A synthetic shared assignment."),
    )
    assert row["state"] == "pending"
    bot.reconcile()
    assert bonds.get(PLAYER, row["id"])["state"] == "pending"
    bonds.decide(OTHER, "target-accepts-own-bond", row["id"], 1, "accept")
    creation = CreationService(ledger)
    review = CreationReviewService(ledger)
    for owner in (PLAYER, OTHER):
        creation.save(
            owner, "owner-build-" + str(owner.user_id), 0, 1, selected("MOCKINGBIRD", "JANUS")
        )
    current = creation.get(OTHER)
    review.select_bond(
        OTHER, "other-selects-own-primary", current.revision, 1, current.draft, row["id"]
    )
    if session_zero:
        desk = SessionZeroDesk(
            SessionZeroService(ledger, group_owner=bot.bot.user_id, setup_organizer=ADMIN.user_id),
            None,
        )
        group = desk.write(
            ADMIN,
            "status-group",
            "session-zero-group",
            {"revision": 0, "members": ["1", "2", "3"]},
        )
        view = desk.read(ADMIN, "session-zero")
        assert {x["owner"] for x in view["status_recommendation"]} == {"2", "3"}
        plan = {
            "revision": group["revision"],
            "goals": "Find the relay.",
            "difficulty": "normal",
            "facilitator": "1",
            "facilitator_only": True,
            "seats": {"player_count": 2, "ai_pilots": []},
            "starting_status": {"ace": "3", "dog": "2"},
        }
        with pytest.raises(WorkflowError, match="distinct"):
            desk.write(
                ADMIN,
                "ineligible-status",
                "session-zero-plan",
                plan | {"starting_status": {"ace": "1", "dog": "2"}},
            )
        desk.write(ADMIN, "manual-status-plan", "session-zero-plan", plan)
        proposal = desk.read(ADMIN, "session-zero")["plan_proposal"]
        assert not review.get(OTHER).sheet.ready_for_rules_review
        with pytest.raises(WorkflowError, match="nominated facilitator"):
            desk.write(
                OTHER,
                "wrong-plan-voter",
                "session-zero-plan-vote",
                {"proposal": proposal, "approve": True},
            )
        desk.write(
            ADMIN,
            "approve-status",
            "session-zero-plan-vote",
            {"proposal": proposal, "approve": True},
        )
        assert desk.read(OTHER, "session-zero")["starting_status"] == {"ace": "3", "dog": "2"}
        assert review.get(OTHER).sheet.status == "Ace"
        assert review.get(PLAYER).sheet.status == "Dog"
    bot.reconcile()
    game = GameService(ledger)
    with pytest.raises(WorkflowError):
        review.get(bot.bot)
    for owner in (PLAYER, OTHER):
        view = review.get(owner)
        assert view.sheet.ready_for_rules_review
        assert not view.saved_current
        review.save(
            owner, "owner-reviews-" + str(owner.user_id), view.saved_revision, view.fingerprint
        )
        game.activate(owner, "owner-activates-" + str(owner.user_id), view.fingerprint)
    ledger.engine.dispose()
    reopened = GameService(ledger)
    assert reopened.sheet(PLAYER)["callsign"] == ledger.draft(PLAYER)["callsign"]
    assert reopened.sheet(OTHER)["callsign"] == ledger.draft(OTHER)["callsign"]
    with ledger.engine.connect() as c:
        state = load_state(c, ledger.campaign_id)
        assert state.handler == bot.bot.user_id and set(state.sheets) == {
            str(PLAYER.user_id),
            str(OTHER.user_id),
        }
        frozen = state.order
        assert frozen == (
            (OTHER.user_id, PLAYER.user_id) if session_zero else (PLAYER.user_id, OTHER.user_id)
        )
    before = count(ledger, tables.events)
    bot.reconcile()
    assert count(ledger, tables.events) == before
    with ledger.engine.connect() as c:
        assert load_state(c, ledger.campaign_id).order == frozen

    late = GuildViewer(4, ledger.policy.guild_id, True, False)
    peer = GuildViewer(5, ledger.policy.guild_id, True, False)
    seed(ledger, late, callsign="Synthetic late pilot")
    seed(ledger, peer, callsign="Synthetic late peer")
    requests = handler.late_wing_requests(bot.bot)
    assert {item["owner"] for item in requests} == {"4", "5"}
    assert bot.reconcile(owner=late.user_id)["actions"] == ["WING PLACEMENT FILED"]
    with ledger.engine.connect() as c:
        assert load_state(c, ledger.campaign_id).order == frozen
    assert bot.reconcile(owner=late.user_id)["actions"] == []
    pending = bonds.propose(
        late,
        "late-starting-bond",
        1,
        1,
        BondProposal(target_id=peer.user_id, prompt=0, context="Filed together after launch."),
    )
    bonds.decide(peer, "late-peer-accepts", pending["id"], 1, "accept")
    creation.save(late, "late-pilot-build", 0, 1, selected("MOCKINGBIRD", "JANUS"))
    draft = review.get(late)
    assert draft.sheet.status == "Wings" and draft.sheet.ready_for_rules_review
    review.save(late, "late-pilot-approves-review", draft.saved_revision, draft.fingerprint)
    game.activate(late, "late-pilot-activates-own-sheet", draft.fingerprint)
    ledger.engine.dispose()
    with ledger.engine.connect() as c:
        assert load_state(c, ledger.campaign_id).order == (frozen[0], late.user_id, frozen[-1])


def test_status_recommendation_weights_both_playbooks_and_keeps_princess_first():
    from girlframe.engine.playbooks import FRAME_TYPES, GIRL_TYPES
    from girlframe.engine.starting_status import FRAME_WEIGHTS, GIRL_WEIGHTS, recommendation

    assert GIRL_WEIGHTS.keys() == GIRL_TYPES.keys() and FRAME_WEIGHTS.keys() == FRAME_TYPES.keys()
    ranked = recommendation(
        {
            3: ("Model Pilot", "OLDGEN", "THE PRINCE"),
            4: ("Foundation Prototype", "AM", "PROJECT ANKOU"),
            5: ("Model Pilot with Void equipment", "OLDGEN", "CHANGELING"),
            6: ("Public face", "PRINCESS", "JANUS"),
        }
    )
    assert [row["owner"] for row in ranked] == ["6", "3", "5", "4"]
    assert ranked[1]["score"] == ranked[1]["girl_weight"] + ranked[1]["frame_weight"]


@pytest.mark.parametrize(
    "girl,role", [("PRINCESS", "princess_handler"), ("VATGROWN", "vatgrown_handler")]
)
def test_only_bot_owned_offers_are_proposed_and_owner_decides(ledger, girl, role):
    bot = prepare(ledger, girl)
    bot.reconcile()
    rows = tasks(ledger)
    assert len(rows) == 1 and rows[0]["role"] == role
    row = rows[0]
    assert row["author_id"] == str(bot.bot.user_id) and row["owner_id"] == str(PLAYER.user_id)
    assert row["state"] == "pending"
    service = CoordinationService(ledger)
    for wrong in (OTHER, bot.bot):
        with pytest.raises(WorkflowError):
            service.decide(wrong, str(uuid4()), row["id"], row["revision"], "accept")
    with pytest.raises(ValueError):
        bot.request(OTHER, str(uuid4()), {"owner": str(PLAYER.user_id), "answer": "accept"})
    service.decide(PLAYER, "owner-declines", row["id"], row["revision"], "decline")
    before = count(ledger, tables.events)
    bot.reconcile()
    assert count(ledger, tables.events) == before
    key = str(uuid4())
    receipt, data = request(bot, retry=True, key=key)
    offered = [row for row in tasks(ledger) if row["state"] == "pending"]
    assert len(offered) == 1 and offered[0]["choice_json"] != row["choice_json"]
    new = offered[0]
    service.decide(PLAYER, "owner-declines-second", new["id"], new["revision"], "decline")
    assert bot.request(PLAYER, key, data) == receipt
    assert not any(row["state"] == "pending" for row in tasks(ledger))
    _, new_data = request(bot, retry=True)
    pending = next(row for row in tasks(ledger) if row["state"] == "pending")
    service.decide(PLAYER, "owner-accepts-third", pending["id"], pending["revision"], "accept")
    bot.reconcile()
    accepted = service.accepted
    with ledger.engine.connect() as c:
        assert {item.role for item in accepted(c, PLAYER.user_id)} == {role}
    ledger.engine.dispose()
    assert CoordinationService(ledger).get(PLAYER, pending["id"])["state"] == "accepted"


def test_newgirl_mentor_is_bot_owned_callsign_remains_player_owned(ledger):
    bot = prepare(ledger, "NEWGIRL")
    bot.reconcile()
    handler = HandlerService(ledger)
    with ledger.engine.connect() as c:
        mentor = handler.mentor_for(c, PLAYER.user_id)
        assert mentor and mentor.mentor.user_id == OTHER.user_id
    shared = SharedSetupService(ledger)
    assert shared.list(PLAYER) == []
    bonds = BondService(ledger)
    bond = bonds.propose(
        PLAYER,
        "newgirl-proposes-own-mentor-bond",
        1,
        1,
        BondProposal(target_id=OTHER.user_id, prompt=0, context="A synthetic Mentor agreement."),
    )
    bot.reconcile()
    assert bonds.get(PLAYER, bond["id"])["state"] == "pending"
    bonds.decide(OTHER, "mentor-accepts-own-bond", bond["id"], 1, "accept")
    context = shared.prepare(OTHER, PLAYER.user_id, "callsign")
    row = shared.propose(
        OTHER,
        "mentor-chooses-own-callsign",
        PLAYER.user_id,
        "callsign",
        context,
        CallsignChoice(callsign="MENTOR CHOICE"),
    )
    bot.reconcile()
    assert shared.get(PLAYER, row["id"])["state"] == "pending"
    with pytest.raises(WorkflowError):
        shared.decide(bot.bot, "bot-cannot-answer-callsign", row["id"], 1, "accept")
    shared.decide(PLAYER, "newgirl-countersigns", row["id"], 1, "accept")
    assert shared.get(PLAYER, row["id"])["state"] == "accepted"
    assert count(ledger, tables.creation_drafts) == 0


@pytest.mark.parametrize("replace_callsign", [False, True])
def test_mentor_desk_uses_incoming_approved_bond_after_reopening(tmp_path, replace_callsign):
    from http import HTTPStatus

    from player_setup import OWNER_CREATION_FIELDS
    from test_campaign_role_access import request, role_activity
    from test_handler_pilot_view import login

    setup = "/api/player-setup"
    desk = "/api/campaign-opening/mentor-bonds"
    private_context = "Shared privately with the recruited pilot."
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        learner = login(host, "role-pilot")
        mentor = login(host, "invited")
        observer = login(host, "handler")
        query = "?campaign=" + request(host, "/api/campaigns", learner)["campaigns"][0]["id"]
        choices_path = setup + "/creation-choice" + query
        for token, callsign, girl in ((learner, "LEARNER", "NEWGIRL"), (mentor, "MENTOR", "AM")):
            profile = request(host, setup + query, token)
            request(
                host,
                setup + "/profile" + query,
                token,
                {
                    "revision": profile["revision"],
                    "callsign": callsign,
                    "girl_playbook": girl,
                    "frame_playbook": "JANUS",
                },
            )
        (entry,) = request(host, desk + query, learner)["records"]
        if "request" in entry:  # A learner who registered first can request its assignment.
            assert entry["state"] == "unassigned"
            request(host, setup + "/bot-enrollment" + query, learner, entry["request"])
        (entry,) = request(host, desk + query, learner)["records"]
        assert entry["state"] == "unfiled" and entry["mentor"]["callsign"] == "MENTOR"
        assert entry["offer"]["target"] == entry["mentor"]["id"]
        sender = request(host, setup + query, mentor)["bond_setup"]
        receipt = request(
            host,
            setup + "/bond" + query,
            mentor,
            {
                "target": entry["newgirl"]["id"],
                "source_revision": sender["source_revision"],
                "target_revision": entry["newgirl"]["revision"],
                "prompt": 1,
                "context": private_context,
            },
        )
        (pending,) = request(host, desk + query, learner)["records"]
        assert pending["state"] == "pending" and pending["waiting_on"] == "LEARNER"
        assert pending["decisions"] == ["accept", "decline"] and "offer" not in pending
        (mentor_pending,) = request(host, desk + query, mentor)["records"]
        assert "callsign_edit" not in mentor_pending
        (owner_view,) = request(host, desk + query, observer)["records"]
        assert owner_view["state"] == "pending"
        assert not {"prompt", "context", "decisions", "record"} & owner_view.keys()
        decision = {"id": receipt["id"], "revision": receipt["revision"], "decision": "accept"}
        request(host, setup + "/bond-decision" + query, mentor, decision, HTTPStatus.CONFLICT)
        request(host, setup + "/bond-decision" + query, learner, decision)
        enrollment = request(host, setup + query, learner)
        assert len(enrollment["bonds"]) == 1
        assert enrollment["bonds"][0]["primary_eligible"]
        assert all("countersigned Bond" not in issue for issue in enrollment["review"]["issues"])
        draft = {
            key: value
            for key, value in selected("NEWGIRL", "JANUS").model_dump(mode="json").items()
            if key in OWNER_CREATION_FIELDS
        }
        draft["prior_missions"] = [
            {"user_id": item["id"], "character_revision": item["revision"], "missions": 0}
            for item in enrollment["enrollment"]["cadre"]
        ]
        draft["cadre_discussed"] = True
        request(
            host,
            setup + "/build" + query,
            learner,
            {
                "revision": enrollment["revision"],
                "character_revision": enrollment["character_revision"],
                "draft": draft,
            },
        )
        review = request(host, setup + query, learner)["review"]
        assert review["ready"], review["issues"]
        request(
            host,
            setup + "/review" + query,
            learner,
            {"revision": review["revision"], "fingerprint": review["fingerprint"]},
        )
        (mentor_row,) = request(host, desk + query, mentor)["records"]
        assert mentor_row["activation_callsign"] == "LEARNER"
        assert mentor_row["callsign_edit"]["target"] == entry["newgirl"]["id"]
        (learner_row,) = request(host, desk + query, learner)["records"]
        assert "callsign_edit" not in learner_row
        payload = {
            "operation": "mentor-callsign",
            **mentor_row["callsign_edit"],
            "callsign": "ISSUED",
        }
        request(host, choices_path, learner, payload, HTTPStatus.CONFLICT)
        request(host, choices_path, observer, payload, HTTPStatus.CONFLICT)
        if replace_callsign:
            key = str(uuid4())
            filed = request(host, choices_path, mentor, payload, key=key)
            assert request(host, choices_path, mentor, payload, key=key) == filed
            assert filed["state"] == "accepted"
            (mentor_row,) = request(host, desk + query, mentor)["records"]
            assert mentor_row["activation_callsign"] == "ISSUED"
            request(host, choices_path, mentor, payload, HTTPStatus.CONFLICT)
            payload |= mentor_row["callsign_edit"] | {"callsign": "FINAL"}
            updated = request(host, choices_path, mentor, payload)
            assert updated == filed | {"revision": filed["revision"] + 1}
            request(
                host,
                choices_path,
                learner,
                {
                    "operation": "decide",
                    "family": "shared",
                    "id": updated["id"],
                    "revision": updated["revision"],
                    "decision": "withdraw",
                },
                HTTPStatus.CONFLICT,
            )
            (observed,) = request(host, desk + query, observer)["records"]
            assert "activation_callsign" not in observed and "callsign_edit" not in observed
            request(
                host,
                setup + "/activate" + query,
                learner,
                {"fingerprint": review["fingerprint"]},
                HTTPStatus.CONFLICT,
            )
    with role_activity(tmp_path, bot_handler=True) as host:
        learner = login(host, "role-pilot")
        mentor = login(host, "invited")
        (accepted,) = request(host, desk + query, learner)["records"]
        assert accepted["state"] == "accepted" and accepted["depth"] == "Personal"
        assert accepted["record"] == {"id": receipt["id"], "revision": receipt["revision"] + 1}
        assert accepted["context"] == private_context
        callsign = "FINAL" if replace_callsign else "LEARNER"
        assert accepted["activation_callsign"] == callsign
        enrollment = request(host, setup + query, learner)
        assert not any(
            row["kind"] == "callsign" for row in enrollment["creation_choices"]["requests"]
        )
        review = enrollment["review"]
        assert review["ready"] and review["saved"] == (not replace_callsign)
        if replace_callsign:
            request(
                host,
                setup + "/review" + query,
                learner,
                {"revision": review["revision"], "fingerprint": review["fingerprint"]},
            )
        (editable,) = request(host, desk + query, mentor)["records"]
        request(host, setup + "/activate" + query, learner, {"fingerprint": review["fingerprint"]})
        assert not request(host, desk + query, mentor)["records"]
        request(
            host,
            choices_path,
            mentor,
            {"operation": "mentor-callsign", **editable["callsign_edit"], "callsign": "TOO LATE"},
            HTTPStatus.CONFLICT,
        )
    with role_activity(tmp_path, bot_handler=True) as reopened:
        learner = login(reopened, "role-pilot")
        active = request(reopened, setup + query, learner)
        assert active["stage"] == "active" and active["callsign"] == callsign


def test_cadre_uses_current_bond_depth_and_mentor_roles(ledger):
    from player_setup import cadre_relationships
    from test_m2_game import setup_game

    setup_game(ledger, "NEWGIRL", incoming_bond=True)
    with ledger.engine.connect() as c:
        state = load_state(c, ledger.campaign_id)
        roster = HandlerService(ledger)._roster(c)
    learner, mentor = str(PLAYER.user_id), str(OTHER.user_id)
    state.bonds[f"{learner}:{mentor}"] = 2
    relationships = cadre_relationships(state, roster)
    assert relationships == {
        learner: [
            {
                "callsign": state.sheets[mentor].callsign,
                "depth": "Intense",
                "roles": ["Mentored by"],
            }
        ],
        mentor: [
            {
                "callsign": state.sheets[learner].callsign,
                "depth": "Intense",
                "roles": ["Mentor for"],
            }
        ],
    }


def test_campaign_organizer_can_file_mentor_selection_without_answering_bond(tmp_path):
    from http import HTTPStatus

    from test_campaign_role_access import request, role_activity
    from test_handler_pilot_view import login

    setup = "/api/player-setup"
    desk = "/api/campaign-opening/mentor-bonds"
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        organizer = login(host, "handler")
        learner = login(host, "role-pilot")
        first = login(host, "invited")
        second = login(host, "other")
        query = "?campaign=" + request(host, "/api/campaigns", learner)["campaigns"][0]["id"]
        for token, name, girl in (
            (first, "FIRST", "AM"),
            (second, "SECOND", "AM"),
            (learner, "LEARNER", "NEWGIRL"),
            (organizer, "CADET", "NEWGIRL"),
        ):
            profile = request(host, setup + query, token)
            request(
                host,
                setup + "/profile" + query,
                token,
                {
                    "revision": profile["revision"],
                    "callsign": name,
                    "girl_playbook": girl,
                    "frame_playbook": "JANUS",
                },
            )
        rows = request(host, desk + query, organizer)["records"]
        assert [row["newgirl"]["callsign"] for row in rows] == ["CADET", "LEARNER"]
        _, row = rows
        assert row["mentor"]["callsign"] == "FIRST"
        assert "assignment" not in request(host, desk + query, learner)["records"][0]

        def ref(pilot):
            return {"user_id": pilot["id"], "character_revision": pilot["revision"]}

        options = {pilot["callsign"]: pilot for pilot in row["assignment"]["options"]}
        assert set(options) == {"CADET", "FIRST", "SECOND"}
        path = setup + "/creation-choice" + query
        choice = {
            "operation": "mentor",
            "revision": row["assignment"]["revision"],
            "newgirl": ref(row["newgirl"]),
            "mentor": ref(options["SECOND"]),
        }
        key = str(uuid4())
        request(host, path, learner, choice, HTTPStatus.CONFLICT, key=key)
        request(
            host,
            path,
            organizer,
            choice
            | {
                "mentor": choice["mentor"] | {"user_id": int(choice["mentor"]["user_id"])},
            },
            HTTPStatus.BAD_REQUEST,
        )
        receipt = request(host, path, organizer, choice, key=key)
        assert request(host, path, organizer, choice, key=key) == receipt

        (selected,) = request(host, desk + query, learner)["records"]
        assert selected["state"] == "unfiled" and selected["mentor"]["callsign"] == "SECOND"
        (current,) = [
            item
            for item in request(host, desk + query, organizer)["records"]
            if item["newgirl"]["callsign"] == "LEARNER"
        ]
        offer = request(host, setup + "/bond" + query, learner, selected["offer"] | {"context": ""})
        request(
            host,
            path,
            organizer,
            choice
            | {
                "revision": current["assignment"]["revision"],
                "mentor": ref(options["FIRST"]),
            },
            HTTPStatus.CONFLICT,
        )
        bond_path = setup + "/bond-decision" + query
        decision = {"id": offer["id"], "revision": offer["revision"], "decision": "accept"}
        request(host, bond_path, organizer, decision, HTTPStatus.CONFLICT)
        request(host, bond_path, second, decision)

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        organizer = login(host, "handler")
        rows = request(host, desk + query, organizer)["records"]
        (selected,) = [row for row in rows if row["newgirl"]["callsign"] == "LEARNER"]
        assert selected["mentor"]["callsign"] == "SECOND" and selected["state"] == "accepted"
        assert "assignment" not in selected


def test_bonds_panel_recovers_late_starting_agreement_and_shows_actual_npc(ledger):
    from player_setup import PlayerSetup
    from rulebook_text import NPC_BOND_ROLES
    from test_m2_game import setup_game
    from test_world import initial

    from girlframe.engine.m3_actor_bonds import current_ref, set_depth
    from girlframe.engine.m3_actor_state import ActorRef
    from girlframe.engine.m3_world import update
    from girlframe.engine.m3_world_state import Npc, StartingNpcLink

    game, *_ = setup_game(ledger)
    setup = PlayerSetup(ledger, ADMIN, PLAYER, OTHER, bound_roster=True)
    late = GuildViewer(6, PLAYER.guild_id, True, False)
    seed(ledger, late, callsign="LATE PILOT")
    offer = setup.bonds.propose(
        PLAYER, "late-bond", 2, 1, BondProposal(target_id=late.user_id, prompt=0)
    )
    setup.bonds.decide(late, "late-accept", offer["id"], 1, "accept")
    with ledger.transaction() as c:
        state = load_state(c, ledger.campaign_id)
        own = current_ref(state, PLAYER.user_id)
        sheet = state.sheets[own.entity]
        draft = sheet.review.creation
        npc_bond = draft.npc_bonds[0].model_copy(update={"feelings": "We keep the old tools."})
        sheet.review = sheet.review.model_copy(
            update={"creation": draft.model_copy(update={"npc_bonds": (npc_bond,)})}
        )
        npc = Npc(
            id="owned-link",
            name="Workshop NPC",
            detail="Synthetic minor cast",
            jobs=("guard",),
            cell=(0, 0),
            controller=OTHER.user_id,
            bonds={"pilot:" + own.entity: 2},
        )
        state.world = update(
            initial(),
            npcs=(npc,),
            starting_npc_links=(
                StartingNpcLink(
                    owner=PLAYER.user_id,
                    character_id=own.incarnation,
                    slot=0,
                    npc=npc.id,
                ),
            ),
        )
        game.event(c, PLAYER.user_id, "visible-bond", "synthetic.npc_bond", state)
    with ledger.engine.connect() as c:
        state = load_state(c, ledger.campaign_id)
        view = setup.profile_bonds(c, PLAYER, state)
    assert view["starting_waiting"][0]["origin"] == "Second starting Bond"
    assert view["starting_waiting"][0]["callsign"] == "LATE PILOT"
    npc_ref = ActorRef(kind="npc", entity=npc.id)
    (linked,) = view["npc_bonds"]
    assert linked["token"] == npc_ref.token
    assert linked["callsign"] == "Workshop NPC"
    assert linked["depth"] == 2 and linked["origin"] == "Starting NPC Bond"
    assert linked["wording"] == [
        {"prompt": NPC_BOND_ROLES["MOCKINGBIRD"][0], "context": "We keep the old tools."}
    ]
    with ledger.transaction() as c:
        changed = set_depth(state, own, npc_ref, 0, "synthetic-removal")
        game.event(c, PLAYER.user_id, "removed-bond", "synthetic.npc_bond", changed)
    with ledger.engine.connect() as c:
        assert not setup.profile_bonds(c, PLAYER, load_state(c, ledger.campaign_id))["npc_bonds"]


def test_frame_court_and_missing_owner_approval_are_not_fabricated(ledger):
    bot = prepare(ledger, frame="THE RED QUEEN")
    ledger.policy = ledger.policy.model_copy(
        update={"owner_initial_conditions": None, "owner_creation_rulings": None}
    )
    result = bot.reconcile()
    assert any("campaign-owner" in text for text in result["blocked"])
    assert SharedSetupService(ledger).list(PLAYER) == []
    assert count(ledger, tables.creation_drafts) == 0
    assert count(ledger, tables.creation_reviews) == 0
    with ledger.engine.connect() as c:
        assert not load_state(c, ledger.campaign_id).sheets


def enroll_two_discord_pilots(host, first, second, query, *, handler_pilot=False, activate=True):
    from player_setup import OWNER_CREATION_FIELDS
    from test_campaign_role_access import CONFIG, request

    first_query = query + "&perspective=pilot" if handler_pilot else query
    pilots = ((first, first_query, "BOT ZERO"), (second, query, "BOT ONE"))
    for token, route, callsign in pilots:
        current = request(host, "/api/player-setup" + route, token)
        request(
            host,
            "/api/player-setup/profile" + route,
            token,
            {"revision": current["revision"], "callsign": callsign},
        )
    for token, route, _ in pilots:
        state = request(host, "/api/player-setup" + route, token)
        if not handler_pilot:
            assert len(state["bot_enrollment"]["status_order"]) == 2
            assert state["bot_enrollment"]["status"] == "BOT HANDLER ON DUTY"
        source = selected("MOCKINGBIRD", "JANUS").model_dump(mode="json")
        request(
            host,
            "/api/player-setup/build" + route,
            token,
            {
                "revision": state["revision"],
                "character_revision": state["character_revision"],
                "draft": {
                    key: value for key, value in source.items() if key in OWNER_CREATION_FIELDS
                },
            },
        )
    a = request(host, "/api/player-setup" + first_query, first)
    target = next(row for row in a["bond_setup"]["targets"] if row["id"] == CONFIG.invited_user_id)
    bond = request(
        host,
        "/api/player-setup/bond" + first_query,
        first,
        {
            "target": target["id"],
            "source_revision": a["bond_setup"]["source_revision"],
            "target_revision": target["revision"],
            "prompt": 0,
            "context": "A synthetic API agreement.",
        },
    )
    peer = request(host, "/api/player-setup" + query, second)
    incoming = next(row for row in peer["bonds"] if row["id"] == bond["id"])
    assert incoming["state"] == "pending"
    request(
        host,
        "/api/player-setup/bond-decision" + query,
        second,
        {
            "id": incoming["id"],
            "revision": incoming["revision"],
            "decision": "accept",
        },
    )
    peer = request(host, "/api/player-setup" + query, second)
    request(
        host,
        "/api/player-setup/select-bond" + query,
        second,
        {
            "id": bond["id"],
            "revision": peer["revision"],
            "character_revision": peer["character_revision"],
        },
    )
    for token, route, callsign in pilots:
        state = request(host, "/api/player-setup" + route, token)
        assert state["review"]["ready"] and not state["review"]["saved"]
        request(
            host,
            "/api/player-setup/review" + route,
            token,
            {
                "revision": state["review"]["revision"],
                "fingerprint": state["review"]["fingerprint"],
            },
        )
        if not activate:
            continue
        state = request(host, "/api/player-setup" + route, token)
        request(
            host,
            "/api/player-setup/activate" + route,
            token,
            {"fingerprint": state["review"]["fingerprint"]},
        )
        assert request(host, "/api/player-setup" + route, token)["callsign"] == callsign


def test_two_discord_pilots_complete_bot_enrollment_and_reopen_after_server_restart(tmp_path):
    from http import HTTPStatus

    from test_campaign_role_access import CONFIG, request, role_activity
    from test_handler_pilot_view import login
    from test_handler_scene_choices import wait_for

    zero = "/api/campaign-opening/session-zero"
    worksheet = zero + "-worksheet"
    unfiled = {CONFIG.handler_user_id: "pending", CONFIG.invited_user_id: "pending"}
    filed = unfiled | {CONFIG.handler_user_id: "filed"}
    # Four full fields of supplementary characters exercise the escaped JSON byte limit.
    notes = {
        "goal": "🧭" * CHARACTER_NOTES_LIMIT,
        "hook": "🔧" * CHARACTER_NOTES_LIMIT,
        "spotlight": "📝" * CHARACTER_NOTES_LIMIT,
        "relationships": "🤝" * CHARACTER_NOTES_LIMIT,
    }
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        first = login(host, "handler")
        second = login(host, "invited")
        campaign = request(host, "/api/campaigns", first)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        enroll_two_discord_pilots(host, first, second, query)
        organizer = first
        state = request(host, zero + query, organizer)
        request(
            host,
            zero + "-group" + query,
            organizer,
            {"revision": state["revision"], "members": list(unfiled)},
        )
        state = request(host, zero + query, organizer)
        request(
            host,
            zero + "-plan" + query,
            organizer,
            {
                "revision": state["revision"],
                "difficulty": "normal",
                "goals": "Make contact with the relay.",
                "facilitator": CONFIG.handler_user_id,
                "facilitator_only": False,
                "seats": {
                    "player_count": 2,
                    "ai_pilots": [
                        {"callsign": "KESTREL"},
                        {"callsign": "LARK"},
                    ],
                },
            },
        )
        state = request(host, zero + query, first)
        assert state["input_status"] == unfiled
        assert state["character_notes_limit"] == CHARACTER_NOTES_LIMIT
        request(host, zero + "-attach" + query, first, {"revision": state["revision"]})
        state = request(host, zero + query, first)
        payload = {"revision": state["revision"], "notes": notes}
        request(
            host,
            zero + "-notes" + query,
            first,
            payload | {"notes": notes | {"goal": notes["goal"] + "x"}},
            HTTPStatus.BAD_REQUEST,
        )
        request(host, zero + "-notes" + query, first, payload)
        assert request(host, zero + query, first)["own_notes"] == notes
        peer = request(host, zero + query, second)
        assert peer["input_status"] == filed and peer["own_notes"] == {}
        partial = request(host, worksheet + query, second)
        assert partial["human_players"] == 2
        assert [item["callsign"] for item in partial["ai_pilots"]] == ["KESTREL", "LARK"]
        assert {item["callsign"]: item["answers"] for item in partial["pilots"]} == {
            "BOT ZERO": notes,
            "BOT ONE": None,
        }
        request(host, zero + "-attach" + query, second, {"revision": peer["revision"]})
        result = request(host, worksheet + query, second)
        records = {row["callsign"]: row for row in result["pilots"]}
        assert set(records) == {"BOT ZERO", "BOT ONE"}
        assert records["BOT ZERO"]["answers"] == notes
        assert records["BOT ONE"]["answers"] is None
        assert result["goals"] == "Make contact with the relay."
        assert result["handler"]["name"] == "HarpyEngine"
        outsider = login(host, "other")
        request(host, "/api/player-setup" + query, outsider)
        request(host, worksheet + query, outsider, status=HTTPStatus.FORBIDDEN)
        public = request(host, zero + query, outsider)
        assert public["shared_campaign_setup"] and not public["in_group"]
        assert public["goals"] == "Make contact with the relay."
        assert "own_notes" not in public and "seats" not in public
        assert public["can_file_ai_pilot"] and "pilot_generator" in public
        assert not public["can_edit_plan"]
        state = request(host, zero + query, organizer)
        vote = {"proposal": state["plan_proposal"], "approve": True}
        assert state["can_approve_plan"] and state["plan_approval_required"] == 1
        request(host, zero + "-plan-vote" + query, second, vote, HTTPStatus.CONFLICT)
        request(host, zero + "-plan-vote" + query, organizer, vote)
        state = request(host, zero + query, organizer)
        assert state["plan_approved"] and state["plan_approvals"] == 1
        peer = request(host, zero + query, second)
        assert peer["can_edit_plan"] and not peer["can_manage_plan_settings"]
        assert peer["can_file_ai_pilot"] and "pilot_generator" in peer
        proposal = {
            "revision": peer["revision"],
            "difficulty": "hard",
            "goals": "Trace the relay to the source.",
            "starting_scenario": {"scenario": "disaster_management", "high": ["budget"]},
        }
        for unauthorized in (
            {"facilitator": CONFIG.invited_user_id},
            {"seats": {"player_count": 2, "ai_pilots": []}},
        ):
            request(
                host, zero + "-plan" + query, second, proposal | unauthorized, HTTPStatus.CONFLICT
            )
        request(host, zero + "-plan" + query, outsider, proposal, HTTPStatus.CONFLICT)
        request(host, zero + "-plan" + query, second, proposal)
        state = request(host, zero + query, organizer)
        assert not state["plan_approved"] and state["plan_approval_required"] == 1
        assert state["goals"] == proposal["goals"] and state["difficulty"] == "hard"
        assert state["starting_scenario"]["label"] == "Disaster Management"
        assert state["facilitator"] == CONFIG.handler_user_id
        assert state["seats"] == peer["seats"]
        assert state["input_status"] == filed
        request(host, zero + "-plan-vote" + query, organizer, vote, HTTPStatus.CONFLICT)
        updated_vote = {"proposal": state["plan_proposal"], "approve": True}
        request(host, zero + "-plan-vote" + query, second, updated_vote, HTTPStatus.CONFLICT)
        request(host, zero + "-plan-vote" + query, organizer, updated_vote)
        state = request(host, zero + query, organizer)
        assert request(host, zero + query, second)["plan_approved"]
        setup = "/api/player-setup"
        desk = setup + query + "&perspective=handler"
        speech = "/api/activity/handler-speech" + query
        scene = request(
            host,
            setup + "/room-create" + query,
            first,
            {"name": "Synthetic Watch", "location": "Synthetic Relay"},
        )["room"]
        transcript = f"/api/rooms/{scene}/transcript" + query
        message = {"room": scene, "text": "Watch the gantry. <b>Hold position.</b>"}
        request(host, speech, second, message, HTTPStatus.FORBIDDEN)
        entry_key = str(uuid4())
        entry = request(host, speech, organizer, message, key=entry_key)
        assert request(host, speech, organizer, message, key=entry_key) == entry
        (row,) = request(host, transcript, first)["entries"]
        assert row["callsign"] == "Handler" and row["body"] == message["text"]
        request(host, transcript, second, status=HTTPStatus.FORBIDDEN)

        private = request(
            host,
            setup + "/room-create" + query,
            second,
            {"name": "Private watch", "location": "Synthetic Annex"},
        )["room"]
        request(host, setup + "/enter-scene" + query, second, {"room": private})
        requests = "/api/facilitator-reviews"
        candidates = request(host, requests + query + "&room=" + private, second)
        report = request(
            host,
            requests + query,
            second,
            {
                "room": private,
                "source": candidates["sources"][0][0],
                "rule": candidates["unlisted_rule"],
                "revision": candidates["game_revision"],
                "reason": "Can the Handler give us a go or no-go?",
            },
        )
        report_view = request(host, requests + "/" + report["id"] + query, organizer)
        assert report_view["shared_with_reviewer"]
        review_tasks = request(host, requests + query, organizer)["reviews"]
        decision = next(item for item in review_tasks if item["id"] == report["id"])
        assert decision["scene"] == "Private watch" and decision["source_kind"] == "scene"
        assert "reason" not in decision and "channel" not in decision
        assert report["id"] not in {
            item["id"] for item in request(host, requests + query, outsider)["reviews"]
        }
        referral = {"review": report["id"], "text": "You are cleared to continue."}
        request(host, speech, second, referral, HTTPStatus.FORBIDDEN)
        request(host, speech, organizer, referral)
        private_transcript = f"/api/rooms/{private}/transcript" + query
        request(host, private_transcript, organizer, status=HTTPStatus.FORBIDDEN)
        (private_entry,) = request(host, private_transcript, second)["entries"]
        assert private_entry["callsign"] == "Handler" and private_entry["body"] == referral["text"]

        request(host, setup + "/enter-scene" + query, first, {"room": scene})
        pilot = setup + query + "&scene=" + scene
        keep = request(host, pilot, first)["active_scene"]["keep"]
        request(
            host,
            setup + "/keep-start" + query,
            first,
            {
                "room": scene,
                "context": "Endure the relay alarms.",
                "confirmed": True,
                "character_revision": keep["character_revision"],
            },
        )
        original = wait_for(
            lambda: request(host, transcript, first)["receipts"],
            lambda row: row["roll"] is not None,
        )
        assert all(choice["owner"] == "viewer" for choice in original["pending"])
        result = request(host, worksheet + query, second)

        switch = zero + "-handler-control" + query
        picker = state["handler_controller"]
        assert picker["current"] == CONFIG.client_id
        assert {"id": CONFIG.invited_user_id, "label": "BOT ONE · Player"} in picker["options"]
        assignment = {"revision": picker["revision"], "controller": CONFIG.invited_user_id}
        request(host, switch, second, assignment, HTTPStatus.FORBIDDEN)
        request(host, desk, second, status=HTTPStatus.CONFLICT)
        key = str(uuid4())
        handover = request(host, switch, organizer, assignment, key=key)
        assert request(host, switch, organizer, assignment, key=key) == handover
        request(
            host,
            switch,
            organizer,
            assignment | {"controller": CONFIG.client_id},
            HTTPStatus.CONFLICT,
        )
        request(host, desk, first, status=HTTPStatus.CONFLICT)
        assert request(host, desk, second)["stage"] == "handler"
        assert request(host, setup + query, second)["callsign"] == "BOT ONE"
        assert request(host, setup + query, first)["bot_enrollment"] is None
        request(host, speech, second, message, HTTPStatus.CONFLICT)

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as reopened:
        first = login(reopened, "handler")
        second = login(reopened, "invited")
        assert request(reopened, desk, second)["can_operate_handler"]
        saved_worksheet = request(reopened, worksheet + query, second)
        assert saved_worksheet.pop("handler_controller")["current"] == CONFIG.invited_user_id
        assert saved_worksheet == {
            key: value for key, value in result.items() if key != "handler_controller"
        }
        pending = wait_for(
            lambda: request(reopened, desk, second)["handler_choices"],
            lambda row: row["room"] == scene and row["choice"]["kind"] == "tag_window",
        )
        choice = pending["choice"]
        answer = {
            "room": scene,
            "id": choice["id"],
            "revision": choice["revision"],
            "role": choice["role"],
            "answer": {"options": ["pass"]},
        }
        choice_path = setup + "/keep-choice" + query
        request(reopened, choice_path, second, answer, HTTPStatus.CONFLICT)
        request(reopened, choice_path + "&perspective=handler", second, answer)
        pilot_choice = wait_for(
            lambda: request(reopened, pilot, first)["active_scene"]["keep"]["choices"],
            lambda item: item["kind"] == "tag_window",
        )
        request(
            reopened,
            choice_path + "&perspective=handler",
            second,
            answer
            | {
                "id": pilot_choice["id"],
                "revision": pilot_choice["revision"],
                "role": "pilot",
            },
            HTTPStatus.CONFLICT,
        )
        current = request(reopened, transcript, first)
        assert current["receipts"][0]["roll"] == original["roll"]
        assert current["entries"][0]["id"] == entry["entry"]
        request(
            reopened,
            switch,
            first,
            {"revision": handover["revision"], "controller": CONFIG.client_id},
        )
        request(reopened, desk, second, status=HTTPStatus.CONFLICT)
        restored_scene = request(reopened, transcript, first)
        assert restored_scene["receipts"][0]["roll"] == original["roll"]
        assert any(
            item["id"] == pilot_choice["id"] for item in restored_scene["receipts"][0]["pending"]
        )
        for code, callsign in (("handler", "BOT ZERO"), ("invited", "BOT ONE")):
            token = login(reopened, code)
            record = request(reopened, "/api/player-setup" + query, token)
            assert record["stage"] == "active" and record["callsign"] == callsign
            own = next(pilot for pilot in record["cadre"] if pilot["own"])
            assert (own["frame"], own["frame_class"]) == ("JANUS", "priestess")
            assert not record["bot_enrollment"]["can_request"]
            session_zero = request(reopened, zero + query, token)
            assert session_zero["input_status"] == filed
            assert (
                session_zero["plan_proposal"] == updated_vote["proposal"]
                and session_zero["plan_approved"]
            )
            assert session_zero["handler_controller"]["current"] == CONFIG.client_id
            assert session_zero["revision"] == state["revision"]
            if code == "handler":
                assert session_zero["own_notes"] == notes
            else:
                assert not any(session_zero["own_notes"].values())


def test_worksheet_initial_handler_choice_follows_native_owner_after_restart(tmp_path):
    from http import HTTPStatus

    from test_campaign_role_access import CONFIG, TESTER, request, role_activity
    from test_handler_pilot_view import login

    zero = "/api/campaign-opening/session-zero"
    setup = "/api/player-setup"
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        owner = login(host, "handler")
        player = login(host, "invited")
        recruit = login(host, "role-pilot")
        query = "?campaign=" + request(host, "/api/campaigns", owner)["campaigns"][0]["id"]
        request(host, setup + query, player)
        request(host, setup + query, recruit)
        state = request(host, zero + query, owner)
        picker = state["handler_picker"]
        assert picker["current"] == CONFIG.client_id
        assert {"id": CONFIG.invited_user_id, "label": "Synthetic invited · Player"} in picker[
            "options"
        ]
        edit = zero + "-handler-select" + query
        payload = {"revision": picker["revision"], "handler": CONFIG.invited_user_id}
        request(host, edit, player, payload, HTTPStatus.FORBIDDEN)
        request(host, edit, owner, payload | {"handler": "999999999999999999"}, HTTPStatus.CONFLICT)
        key = str(uuid4())
        receipt = request(host, edit, owner, payload, key=key)
        assert request(host, edit, owner, payload, key=key) == receipt
        assert request(host, setup + query, player)["stage"] == "handler"
        assert (
            request(host, zero + query, owner)["handler_picker"]["current"]
            == CONFIG.invited_user_id
        )

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as reopened:
        owner = login(reopened, "handler")
        player = login(reopened, "invited")
        assert request(reopened, setup + query, player)["stage"] == "handler"
        picker = request(reopened, zero + query, owner)["handler_picker"]
        assert picker["current"] == CONFIG.invited_user_id
        request(
            reopened, edit, owner, {"revision": picker["revision"], "handler": CONFIG.client_id}
        )
        assert request(reopened, setup + query, player)["stage"] != "handler"
        state = request(reopened, zero + query, owner)
        assert state["handler_picker"]["current"] == CONFIG.client_id
        request(
            reopened,
            zero + "-group" + query,
            owner,
            {
                "revision": state["revision"],
                "members": [CONFIG.handler_user_id, CONFIG.invited_user_id, TESTER],
            },
        )
        worksheet = request(reopened, zero + "-worksheet" + query, owner)
        assert worksheet["handler"]["name"] == "HarpyEngine"
        assert worksheet["human_players"] == 3
        pending = next(item for item in worksheet["pilots"] if item["id"] == TESTER)
        assert pending["callsign"] is None and pending["answers"] is None
        assert pending["discord_name"] == "Mira Worksheet"  # This pilot has not signed in again.
        state = request(reopened, zero + query, owner)
        request(
            reopened,
            zero + "-plan" + query,
            owner,
            {
                "revision": state["revision"],
                "difficulty": "normal",
                "goals": "Check the relay.",
                "facilitator": CONFIG.handler_user_id,
                "facilitator_only": True,
                "seats": {"player_count": 2},
            },
        )
        assert "handler_picker" not in request(reopened, zero + "-worksheet" + query, owner)
        request(
            reopened,
            edit,
            owner,
            {
                "revision": state["setup_revision"],
                "handler": CONFIG.invited_user_id,
            },
            HTTPStatus.CONFLICT,
        )


def test_native_princess_priority_and_conflict_are_preserved(ledger):
    bot = prepare(ledger)
    bot.reconcile()
    from girlframe.engine.drafts import DraftInput

    ledger.save_draft(
        OTHER,
        "owner-chooses-princess",
        1,
        DraftInput(callsign="PRINCESS OWNER", girl_playbook="PRINCESS", frame_playbook="JANUS"),
    )
    bot.reconcile()
    with ledger.engine.connect() as c:
        assert HandlerService(ledger).current(c)[1].status_order[0].user_id == OTHER.user_id
    ledger.save_draft(
        PLAYER,
        "second-owner-chooses-princess",
        1,
        DraftInput(callsign="SECOND PRINCESS", girl_playbook="PRINCESS", frame_playbook="JANUS"),
    )
    report = bot.reconcile()
    assert (
        "Starting Ace assignment requires a ruling on the competing Princess files."
        in report["blocked"]
    )
    assert "STARTING STATUS FILED" not in report["actions"]

    from girlframe.engine.handler_setup import PilotRef

    handler = HandlerService(ledger)
    with ledger.engine.connect() as c:
        revision = handler.current(c)[0]
    handler.rule_princess_status(
        bot.bot,
        "competing-princess-ruling",
        revision,
        PilotRef(user_id=PLAYER.user_id, character_revision=2),
        "Both pilots have a claim. Preserve the prior Ace appointment.",
    )
    report = bot.reconcile()
    assert not any("competing Princess files" in reason for reason in report["blocked"])
    with ledger.engine.connect() as c:
        assert handler.current(c)[1].status_order[0].user_id == OTHER.user_id


def test_context_is_owner_bound_and_human_handler_is_not_automated(ledger):
    bot = prepare(ledger)
    bot.reconcile()
    a = bot.view(PLAYER)
    b = bot.view(OTHER)
    assert a["context"] != b["context"]
    before = count(ledger, tables.events)
    with pytest.raises(WorkflowError, match="STALE_CONTEXT"):
        bot.request(
            PLAYER,
            str(uuid4()),
            {"character_revision": a["character_revision"], "context": b["context"]},
        )
    assert count(ledger, tables.events) == before
    with ledger.engine.connect() as c:
        revision = HandlerService(ledger).current(c)[0]
    HandlerService(ledger).appoint(ADMIN, "human-handler-restored", revision, ADMIN.user_id)
    before = count(ledger, tables.events)
    assert bot.reconcile()["enabled"] is False
    assert bot.view(PLAYER) is None
    assert count(ledger, tables.events) == before
