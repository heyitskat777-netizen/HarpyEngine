"""Signed Activity ceremonies and native outcomes for managed Punish rulings."""

import json
import os
from http import HTTPStatus

import pytest
from test_campaign_role_access import CONFIG, request, role_activity
from test_deferred_handler_tag_off_duty import (
    approve_rules,
    model_calls,
    native_rows,
    native_state,
    receipts,
    start_play,
)
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_native_dispatch import change_control
from test_ordinary_handler_reply import OPTIONS, enable_handler, prepare, set_clock, wait_for

from girlframe.engine.m2 import GameState
from girlframe.engine.m3_actor_bonds import current_depth
from girlframe.engine.m3_actor_state import ActorRef

ROUTE = "/api/activity/handler-punish"
ACCOUNT = "The fictional inspection crew skipped the simulation debrief."
TAG = "Debrief Logged"
REGULATION = "Log the tally before leaving the fictional inspection station."
BOND_TERMS = "Reduce the existing Bond with the original executor by one."
MINOR_WAIT_ACCOUNT = (
    "The drill tally has a blank debrief entry. The log does not identify who attended "
    "or whether the debrief took place. The Handler has no confirmed account yet."
)
DEBRIEF_LINE = "I missed the simulator debrief while resetting the display. I can make it up."
DEBRIEF_ACCOUNT = (
    "The Pilot reported missing the simulator debrief while resetting the display and "
    "volunteered to do a short make-up debrief. The independent executor's decision is pending."
)


def begin(host, runtime, query, room, lead, *, kinds=None, executor=None, account=ACCOUNT):
    change_control(host, lead, query, CONFIG.handler_user_id)
    grant, path, draft, _ = start_play(host, query, room, lead, "punish")
    desk = query + "&perspective=handler"
    book = request(host, SETUP + desk, lead)["handler_playbook"]
    (task,) = [item for item in book["tasks"] if item["id"] == grant]
    state = native_state(runtime, query)
    if executor is None:
        ref = ActorRef(
            kind="handler", entity=CONFIG.client_id, incarnation=state["handler_persona"]["id"]
        )
    else:
        ref = ActorRef(
            kind="pilot", entity=executor, incarnation=state["sheets"][executor]["character_id"]
        )
    (token,) = [token for token, _ in task["executors"] if token == ref.token]
    options = {"reduced_socialization": ""} if kinds is None else kinds
    return grant, path, draft | {"account": account, "options": options, "executor": token}


def debrief_draft(host, runtime, query, room, lead, pilot):
    request(
        host,
        SETUP + "/room-post" + query,
        pilot,
        {"target": room, "text": DEBRIEF_LINE},
        key="signed-pilot-debrief-account",
    )
    return begin(
        host,
        runtime,
        query,
        room,
        lead,
        kinds={"quality_time": TAG},
        executor=CONFIG.other_user_id,
        account=DEBRIEF_ACCOUNT,
    )


def release(host, query, path, lead, pilot, approved):
    change_control(host, lead, query, CONFIG.client_id)
    return request(host, path, pilot, {"action": "release", "approval": approved["approval"]})


def wait_for_ruling(host, path, viewer, status):
    return wait_for(lambda: request(host, path, viewer), lambda row: row["status"] == status)


def native_card(host, query, viewer, case, action):
    rows = request(host, SETUP + query, viewer)["handler_punishments"]
    return next(row for row in rows if row["id"] == case and row["action"] == action)


def native_action(host, query, actor, card, answer, expected=HTTPStatus.OK, *, key=None):
    data = {k: card[k] for k in ("id", "revision", "action")} | {"answer": answer}
    return request(host, SETUP + "/handler-punishment" + query, actor, data, expected, key=key)


def test_signed_minor_ruling_once_after_separate_native_filing(tmp_path):
    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, "punish")
    with role_activity(tmp_path, ordinary_handler="punish-reduced", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, outsider = (login(host, actor) for actor in ("invited", "other"))
        grant, path, draft = begin(host, runtime, query, question["room"], lead)
        request(host, path, lead, draft | {"options": {"execution": ""}}, HTTPStatus.BAD_REQUEST)
        before = native_state(runtime, query)
        approved = request(host, path, lead, draft, key="prepare-original-ruling")
        assert request(host, path, lead, draft, key="prepare-original-ruling") == approved
        assert request(host, path, pilot)["options"] == [
            {"kind": "reduced_socialization", "severity": "minor", "terms": BOND_TERMS},
        ]
        request(host, path, outsider, status=HTTPStatus.FORBIDDEN)
        assert request(host, ROUTE + query, outsider) == {"rulings": []}
        release(host, query, path, lead, pilot, approved)
        set_clock(runtime, 1620)
        proposed = wait_for_ruling(host, path, pilot, "ready")
        assert native_state(runtime, query) == before and not receipts(
            runtime, query, "punish", grant
        )
        assert model_calls(runtime, "punish") == [
            {"account": ACCOUNT, "options": [["REDUCED_SOCIALIZATION", BOND_TERMS]]}
        ]
        filing = {"action": "file", "proposal": proposed["proposal"]}
        request(host, path, pilot, filing, HTTPStatus.CONFLICT)
        request(host, path, lead, filing, HTTPStatus.CONFLICT)
        change_control(host, lead, query, CONFIG.handler_user_id)
        request(host, path, lead, filing | {"proposal": approved["approval"]}, HTTPStatus.CONFLICT)
        receipt = request(host, path, lead, filing, key="file-native-punish-once")
        assert request(host, path, lead, filing, key="file-native-punish-once") == receipt
        assert request(host, path, lead, filing) == receipt
        assert receipt["receipt"]["state"] == "awaiting_effect"
        case = receipt["receipt"]["case"]
        filed = native_state(runtime, query)
        assert len(filed["role_punishments"]) == len(before["role_punishments"]) + 1
        assert filed["sheets"] == before["sheets"]
        native = next(row for row in filed["role_punishments"] if row["id"] == case)
        assert native["attendance"] == [] and native["effect_event"] is None
        assert json.loads(native["instruction"]["details_json"])["bond_with"] == int(
            CONFIG.client_id
        )
        ((actor, _),) = receipts(runtime, query, "punish", grant)
        assert actor == CONFIG.client_id
        handoff = native_rows(
            runtime,
            query,
            "SELECT actor_id FROM events WHERE kind=?",
            ("activity.handler_punish_filed",),
        )
        assert handoff == [(CONFIG.handler_user_id,)]
        desk = query + "&perspective=handler"
        scene = native_card(host, desk, lead, case, "scene")
        native_action(
            host,
            desk,
            lead,
            scene | {"action": "instruct"},
            {"kind": "demotion"},
            HTTPStatus.CONFLICT,
        )
        native_action(
            host,
            desk,
            lead,
            scene | {"action": "execute"},
            "Blocked before play.",
            HTTPStatus.CONFLICT,
        )
        native_action(host, desk, lead, scene, "The crew debriefs at the inspection station.")
        attest = native_card(host, query, pilot, case, "attest")
        native_action(host, query, pilot, attest, True)
        execute = native_card(host, desk, lead, case, "execute")
        native_action(
            host, query, pilot, execute, "This belongs to the actual executor.", HTTPStatus.CONFLICT
        )
        final = native_action(
            host,
            desk,
            lead,
            execute,
            "The fictional debrief is complete.",
            key="complete-native-once",
        )
        assert (
            native_action(
                host,
                desk,
                lead,
                execute,
                "The fictional debrief is complete.",
                key="complete-native-once",
            )
            == final
        )
        state = native_state(runtime, query)
        actual = next(row for row in state["handler_plays"] if row["id"] == grant)
        assert actual["state"] == "complete"
        subject, executor = int(CONFIG.invited_user_id), int(CONFIG.client_id)
        assert current_depth(
            GameState.model_validate_json(json.dumps(state)), subject, executor
        ) == (
            current_depth(GameState.model_validate_json(json.dumps(before)), subject, executor) - 1
        )
        assert len(receipts(runtime, query, "punish", grant)) == 1
        assert state["sheets"].get(CONFIG.other_user_id) == before["sheets"].get(
            CONFIG.other_user_id
        )


@pytest.mark.parametrize(
    "mode", ["wait", "invalid", "withdraw", "stop", "expire", "after-file", "policy"]
)
def test_unperformed_ruling_fails_closed(tmp_path, mode):
    runtime, query, _, question, _ = prepare(tmp_path)
    if mode != "policy":
        approve_rules(runtime, query, "punish")
    choice = "punish-" + mode if mode in {"wait", "invalid"} else "punish-reduced"
    with role_activity(tmp_path, ordinary_handler=choice, **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        grant, path, draft = begin(host, runtime, query, question["room"], lead)
        request(host, path, lead, draft | {"room": "wrong-scene"}, HTTPStatus.CONFLICT)
        if mode == "policy":
            denied = request(host, path, lead, draft, HTTPStatus.CONFLICT)
            assert "independent_review=pending" in denied["error"]
            assert not model_calls(runtime, "punish")
            assert not receipts(runtime, query, "punish", grant)
            return
        approved = request(host, path, lead, draft)
        release(host, query, path, lead, pilot, approved)
        set_clock(runtime, 1620)
        expected = {"wait": "waiting", "invalid": "unavailable"}.get(mode, "ready")
        row = wait_for_ruling(host, path, pilot, expected)
        if mode not in {"wait", "invalid"}:
            filing = {"action": "file", "proposal": row["proposal"]}
            revoke = {"action": "withdraw", "approval": approved["approval"]}
            change_control(host, lead, query, CONFIG.handler_user_id)
            if mode == "withdraw":
                assert request(host, path, pilot, revoke) == {"status": "withdrawn"}
            elif mode == "stop":
                safety = "/api/activity/safety" + query
                for pause in (True, False):
                    revision = request(host, safety, pilot)["revision"]
                    request(host, safety, pilot, {"pause": pause, "revision": revision})
            elif mode == "expire":
                set_clock(runtime, 2101)
            else:
                receipt = request(host, path, lead, filing)["receipt"]
                desk = query + "&perspective=handler"
                scene = native_card(host, desk, lead, receipt["case"], "scene")
                native_action(host, desk, lead, scene, "A synthetic debrief was played.")
                native_action(
                    host,
                    query,
                    pilot,
                    native_card(host, query, pilot, receipt["case"], "attest"),
                    True,
                )
                execute = native_card(host, desk, lead, receipt["case"], "execute")
                assert request(host, path, pilot, revoke) == {"status": "withdrawn"}
                native_action(
                    host, desk, lead, execute, "Cannot bypass a withdrawal.", HTTPStatus.CONFLICT
                )
                filed = native_state(runtime, query)["role_punishments"][-1]
                assert filed["id"] == receipt["case"] and filed["effect_event"] is None
                return
            request(host, path, lead, filing, HTTPStatus.CONFLICT)
        assert receipts(runtime, query, "punish", grant) == []
        assert not native_state(runtime, query)["role_punishments"]
        assert len(model_calls(runtime, "punish")) == 1


@pytest.mark.parametrize("reviewed", [False, True])
def test_moderate_requires_facilitator_review_before_any_native_case(tmp_path, reviewed):
    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, "punish")
    with role_activity(tmp_path, ordinary_handler="punish-moderate", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, stranger = (login(host, person) for person in ("invited", "other"))
        grant, path, draft = begin(
            host, runtime, query, question["room"], lead, kinds={"strict_regulations": REGULATION}
        )
        approved = request(host, path, lead, draft)
        release(host, query, path, lead, pilot, approved)
        set_clock(runtime, 1620)
        proposed = wait_for_ruling(host, path, lead, "facilitator_review")
        assert proposed["options"] == [
            {"kind": "strict_regulations", "severity": "moderate", "terms": REGULATION},
        ]
        assert request(host, ROUTE + query, stranger) == {"rulings": []}
        before = native_state(runtime, query)
        review = {"action": "review", "proposal": proposed["proposal"], "approve": True}
        request(host, path, pilot, review, HTTPStatus.CONFLICT)
        request(host, path, stranger, review, HTTPStatus.CONFLICT)
        if reviewed:
            assert request(host, path, lead, review, key="signed-facilitator-review") == {
                "status": "reviewed"
            }
            assert request(host, path, lead, review, key="signed-facilitator-review") == {
                "status": "reviewed"
            }
        change_control(host, lead, query, CONFIG.handler_user_id)
        filing = {"action": "file", "proposal": proposed["proposal"]}
        assert native_state(runtime, query) == before
        if not reviewed:
            rejected = request(host, path, lead, filing, HTTPStatus.CONFLICT)
            assert "Facilitator review" in rejected["error"]
            assert not receipts(runtime, query, "punish", grant)
            return
        filed = request(host, path, lead, filing)["receipt"]
        state = native_state(runtime, query)
        assert state["regulations"] == before["regulations"]
        case = state["role_punishments"][-1]
        assert case["id"] == filed["case"] and case["instruction"]["kind"] == "strict_regulations"
        assert case["attendance"] == [] and case["effect_event"] is None
        assert len(receipts(runtime, query, "punish", grant)) == 1


def prepare_independent_executor(tmp_path):
    from test_activity_introduction import file_handler
    from test_bot_enrollment import enroll_two_discord_pilots
    from test_facilitator_handler_sheet import ZERO

    with role_activity(tmp_path, **OPTIONS) as host:
        lead, pilot, executor = (login(host, actor) for actor in ("handler", "invited", "other"))
        query = "?campaign=" + request(host, "/api/campaigns", lead)["campaigns"][0]["id"]
        enroll_two_discord_pilots(host, executor, pilot, query)
        group = request(host, ZERO + query, lead)
        request(
            host,
            ZERO + "-group" + query,
            lead,
            {
                "revision": group["revision"],
                "members": [CONFIG.handler_user_id, CONFIG.invited_user_id, CONFIG.other_user_id],
            },
        )
        group = request(host, ZERO + query, lead)
        request(
            host,
            ZERO + "-plan" + query,
            lead,
            {
                "revision": group["revision"],
                "difficulty": "normal",
                "goals": "Synthetic roster review.",
                "facilitator": CONFIG.handler_user_id,
                "facilitator_only": True,
                "seats": {"player_count": 2},
            },
        )
        plan = request(host, ZERO + query, lead)
        request(
            host,
            ZERO + "-plan-vote" + query,
            lead,
            {"proposal": plan["plan_proposal"], "approve": True},
        )
        file_handler(host, lead, query)
        room = request(
            host,
            SETUP + "/room-create" + query,
            pilot,
            {
                "name": "Synthetic debrief",
                "include_handler": True,
            },
        )["room"]
        invite = request(
            host,
            SETUP + "/scene-invite" + query,
            pilot,
            {
                "room": room,
                "recipient": CONFIG.other_user_id,
            },
        )
        request(
            host,
            SETUP + "/scene-invite-decision" + query,
            executor,
            {
                "id": invite["id"],
                "decision": "accept",
            },
        )
        for person in (pilot, executor):
            request(host, SETUP + "/enter-scene" + query, person, {"room": room})
    runtime = tmp_path / "role-runtime"
    set_clock(runtime, 1500)
    return runtime, query, room


def test_independent_executor_authorizes_original_role_and_performs(tmp_path):
    runtime, query, room = prepare_independent_executor(tmp_path)
    approve_rules(runtime, query, "punish")
    with role_activity(tmp_path, ordinary_handler="punish", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, executor = (login(host, actor) for actor in ("invited", "other"))
        grant, path, draft = debrief_draft(host, runtime, query, room, lead, pilot)
        approved = request(host, path, lead, draft)
        release(host, query, path, lead, pilot, approved)
        set_clock(runtime, 1620)
        ruling = wait_for_ruling(host, path, lead, "facilitator_review")
        request(host, path, executor, status=HTTPStatus.FORBIDDEN)
        decision = {"action": "review", "proposal": ruling["proposal"], "approve": True}
        request(host, path, executor, decision, HTTPStatus.CONFLICT)
        request(host, path, lead, decision)
        proof = request(host, path, executor)
        assert proof["status"] == "executor_consent" and "accept" in proof["actions"]
        assert proof["options"] == [{"kind": "quality_time", "severity": "minor", "terms": TAG}]
        assert not receipts(runtime, query, "punish", grant)
        assert not native_state(runtime, query)["role_punishments"]
        accept = {"action": "accept", "proposal": ruling["proposal"]}
        request(host, path, lead, accept, HTTPStatus.CONFLICT)
        request(host, path, pilot, accept, HTTPStatus.CONFLICT)
        request(host, path, executor, accept, key="actual-executor-accepts")
        assert request(host, path, executor, accept, key="actual-executor-accepts") == {
            "status": "accepted"
        }
        change_control(host, lead, query, CONFIG.handler_user_id)
        filed = request(host, path, lead, {"action": "file", "proposal": ruling["proposal"]})[
            "receipt"
        ]
        case = filed["case"]
        card = native_card(host, query, executor, case, "scene")
        native_action(
            host, query, pilot, card, "Another person cannot play this.", HTTPStatus.CONFLICT
        )
        native_action(host, query, executor, card, "We conduct the fictional debrief together.")
        native_action(host, query, pilot, native_card(host, query, pilot, case, "attest"), True)
        execute = native_card(host, query, executor, case, "execute")
        native_action(host, query, executor, execute, "The fictional debrief is logged.")
        state = native_state(runtime, query)
        original = next(row for row in state["role_punishments"] if row["id"] == case)
        assert original["executor_controller"] == int(CONFIG.other_user_id)
        assert original["subject_controller"] == int(CONFIG.invited_user_id)
        assert original["completion_event"] is not None
        tags = [
            tag for tag in state["sheets"][CONFIG.invited_user_id]["tags"] if tag["label"] == TAG
        ]
        assert len(tags) == 1 and tags[0]["giver"] == int(CONFIG.other_user_id)
        assert len(receipts(runtime, query, "punish", grant)) == 1


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1",
    reason="Run the isolated signed Activity browser rehearsal explicitly.",
)
def test_browser_releases_and_files_the_original_punish_ruling(tmp_path):
    import subprocess
    from pathlib import Path

    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, "punish")
    with role_activity(tmp_path, ordinary_handler="punish-reduced", **OPTIONS) as host:
        lead = enable_handler(host, query)
        change_control(host, lead, query, CONFIG.handler_user_id)
        canonical = native_state(runtime, query)
        executor = ActorRef(
            kind="handler", entity=CONFIG.client_id, incarnation=canonical["handler_persona"]["id"]
        ).token
        fixture = tmp_path / "punish-browser.json"
        fixture.write_text(
            json.dumps(
                host
                | {
                    "runtime": str(runtime),
                    "campaign": query.removeprefix("?campaign="),
                    "guild": CONFIG.guild_id,
                    "application": CONFIG.client_id,
                    "users": {
                        "handler": CONFIG.handler_user_id,
                        "invited": CONFIG.invited_user_id,
                        "other": CONFIG.other_user_id,
                    },
                    "author": {"room": question["room"], "executor": executor},
                    "time": 1500,
                    "account": ACCOUNT,
                }
            ),
            encoding="utf-8",
        )
        script = Path(__file__).with_name("verify-handler-activity.cjs")
        result = subprocess.run(
            ["node", str(script), str(fixture), "punish"],
            capture_output=True,
            text=True,
            timeout=65,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        proof = json.loads((runtime / "candidate-punish-receipt.json").read_bytes())
        assert len(receipts(runtime, query, "punish", proof["grant"])) == 1
        assert proof["receipt"]["state"] == "awaiting_effect"
        assert native_state(runtime, query)["role_punishments"][-1]["attendance"] == []


def test_reopen_saves_the_ruling_without_calling_the_model_or_opening_a_case_again(tmp_path):
    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, "punish")
    with role_activity(tmp_path, ordinary_handler="punish-reduced", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        grant, path, draft = begin(host, runtime, query, question["room"], lead)
        approved = request(host, path, lead, draft)
        release(host, query, path, lead, pilot, approved)
        set_clock(runtime, 1620)
        ruling = wait_for_ruling(host, path, pilot, "ready")
        assert not receipts(runtime, query, "punish", grant)
    with role_activity(tmp_path, ordinary_handler="punish-invalid", **OPTIONS) as host:
        lead = login(host, "handler")
        assert request(host, path, lead)["proposal"] == ruling["proposal"]
        change_control(host, lead, query, CONFIG.handler_user_id)
        filed = request(host, path, lead, {"action": "file", "proposal": ruling["proposal"]})
        assert len(receipts(runtime, query, "punish", grant)) == 1
        assert filed["receipt"]["state"] == "awaiting_effect"
        assert len(model_calls(runtime, "punish")) == 1


def test_native_recipient_reassignment_refers_without_disclosing_or_allocating(
    tmp_path, monkeypatch
):
    from uuid import UUID, uuid4

    import mission_lab
    from campaign_registry import CampaignRegistry
    from test_deferred_handler_tag_off_duty import sandbox

    from girlframe.engine.m3_actor_bonds import current_ref
    from girlframe.engine.m3_handler_consequences import active_handler
    from girlframe.engine.m3_intracadre_marriage import Acquisition, put
    from girlframe.services.m2_state import load_state

    runtime, query, _ = prepare_independent_executor(tmp_path)
    approve_rules(runtime, query, "punish")
    root = (
        runtime / "playtest-campaigns" / "discord-offline-single-role" / "managed-fixture.sqlite3"
    )
    binding = next(
        row
        for row in CampaignRegistry(root).bindings(CONFIG.client_id, CONFIG.guild_id)
        if UUID(row.id) == UUID(query.removeprefix("?campaign="))
    )
    with monkeypatch.context() as patch:
        patch.setattr(mission_lab, "RUNTIME", runtime)
        missions = mission_lab.open_managed_campaign(binding, initialize=False)
        assert missions.store.policy.sandbox == sandbox(runtime, query)
        with missions.store.transaction() as c:
            state = load_state(c, missions.store.campaign_id)
            target = current_ref(state, int(CONFIG.invited_user_id))
            other = current_ref(state, int(CONFIG.other_user_id))
            identity = str(uuid4())
            put(
                state,
                Acquisition(
                    id="synthetic-marriage",
                    award="fixture-only",
                    handler=active_handler(state),
                    appointment="fixture-only",
                    event=identity,
                    account="Synthetic native allocation fixture.",
                    first=target,
                    second=other,
                    financial=target,
                    punished=other,
                    status_from=target,
                    initial_permissions=(0, 0),
                ),
            )
            missions.game.event(
                c,
                CONFIG.client_id,
                "signed-punish-fixture-marriage",
                "synthetic.state",
                state,
                event_id=identity,
            )
        missions.store.engine.dispose()
    with role_activity(tmp_path, ordinary_handler="punish-reduced", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, other = (login(host, actor) for actor in ("invited", "other"))
        room = request(
            host,
            SETUP + "/room-create" + query,
            pilot,
            {
                "name": "Original private review",
                "include_handler": True,
            },
        )["room"]
        request(host, SETUP + "/enter-scene" + query, pilot, {"room": room})
        grant, path, draft = begin(host, runtime, query, room, lead)
        before = native_state(runtime, query)
        approved = request(host, path, lead, draft)
        assert approved["status"] == "reassignment_review"
        request(host, path, other, status=HTTPStatus.FORBIDDEN)
        view = request(host, path, lead)
        assert "roles" not in view and "account" not in view and "options" not in view
        assert view["proposal"] == approved["approval"]
        release = {"action": "release", "approval": approved["approval"]}
        request(host, path, pilot, release, HTTPStatus.CONFLICT)
        review = {"action": "review", "proposal": view["proposal"], "approve": True}
        request(host, path, lead, review, HTTPStatus.CONFLICT)
        assert request(host, path, lead, review | {"approve": False}) == {
            "status": "reassignment_referred",
        }
        assert native_state(runtime, query) == before
        assert not model_calls(runtime, "punish") and not receipts(runtime, query, "punish", grant)


def test_facilitator_only_receives_mandated_reviews(tmp_path):
    runtime, query, _, question, _ = prepare(tmp_path)
    approve_rules(runtime, query, "punish")
    with role_activity(tmp_path, ordinary_handler="punish-reduced", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, operator = (login(host, actor) for actor in ("invited", "other"))
        request(host, SETUP + query, operator)
        change_control(host, lead, query, CONFIG.other_user_id)
        grant, path, draft, _ = start_play(host, query, question["room"], operator, "punish")
        native = native_state(runtime, query)
        actor = ActorRef(
            kind="handler", entity=CONFIG.client_id, incarnation=native["handler_persona"]["id"]
        )
        approved = request(
            host,
            path,
            operator,
            draft
            | {
                "account": ACCOUNT,
                "executor": actor.token,
                "options": {"reduced_socialization": ""},
            },
        )
        release(host, query, path, lead, pilot, approved)
        set_clock(runtime, 1620)
        ruling = wait_for_ruling(host, path, operator, "ready")
        assert request(host, path, pilot)["proposal"] == ruling["proposal"]
        request(host, path, lead, status=HTTPStatus.FORBIDDEN)
        assert request(host, ROUTE + query, lead) == {"rulings": []}
        assert not receipts(runtime, query, "punish", grant)
