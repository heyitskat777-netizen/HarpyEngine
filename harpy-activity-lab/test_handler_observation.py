"""Real native Observation grants and signed Activity decisions with offline transport."""

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http import HTTPStatus
from uuid import UUID, uuid4

import mission_lab
import pytest
from campaign_registry import CampaignRegistry
from handler_observation import NATIVE, RULE
from scene_plays import TestSceneGateway as OfflineGateway
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_discovery import control, native, prepare, sandbox
from test_handler_pilot_view import login
from test_m2_game import Dice, answer, state, tick
from test_ordinary_handler_reply import OPTIONS, enable_handler, set_clock, wait_for

from girlframe.delivery.m2_worker import GameWorker
from girlframe.engine.m2 import PlayInput
from girlframe.engine.m3_off_duty import Period
from girlframe.services.m3_frame_rewards import synchronize as synchronize_rewards
from girlframe.services.m3_observation import ObservationService, work_id
from girlframe.services.m3_play_support import periods
from girlframe.services.read_only_bot import GuildViewer

ROUTE = "/api/activity/handler-observation/"
SECRET = "PRIVATE_OBSERVATION_FACTUAL_ACCOUNT"
PILOT = int(CONFIG.invited_user_id)
HANDLER = int(CONFIG.client_id)
MEDICAL = "medical_probing"
HOSPITAL = "hospital_stay"
OBSERVER = "assigned_observer"


def scoped_policy(runtime, query, approved):
    path = sandbox(runtime, query) / "synthetic-policy.json"
    policy = json.loads(path.read_bytes())
    release = policy["m3_approval"]
    assert policy["sandbox"] == str(path.parent)
    assert release["reviewer"] == "synthetic fixture only"
    release.update(
        reviewer="Offline Void Observation test",
        reference="Exact synthetic grant",
        subsystems=sorted(set(release["subsystems"]) | {"plays", "missions", "world", "playbooks"}),
        activity_specialist_rules=[RULE] if approved else [],
    )
    path.write_text(json.dumps(policy), encoding="utf-8")


def offline_channel(home, room):
    for database in home.glob("*.sqlite3"):
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as c:
            has_table = c.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='room_channels'"
            ).fetchone()
            if has_table:
                channel = c.execute("SELECT channel FROM room_channels WHERE room=?", (room,))
                if row := channel.fetchone():
                    return int(row[0])
    raise AssertionError("The signed fixture needs its actual private room channel")


def add_known_observer(missions, handler, npc_controller):
    from test_world import initial

    from girlframe.engine.m3_world_state import Npc
    from girlframe.services.m2_state import load_state
    from girlframe.services.m3_npc_roles import NpcRoleService
    from girlframe.services.m3_world import WorldService

    game = missions.game
    missions.store.join(npc_controller, "separate-synthetic-npc-controller")
    with missions.store.transaction() as c:
        canon = load_state(c, missions.store.campaign_id)
        canon.world = initial()
        game.event(c, handler.user_id, "synthetic-observation-world", "synthetic.world", canon)
    roles = NpcRoleService(WorldService(missions))
    invite = roles.offer(
        handler,
        "native-observer-role-invite",
        state(game).revision,
        Npc(
            id="original-observer",
            name="Independent Observer",
            jobs=("guard",),
            detail="Private synthetic observer detail.",
            controller=npc_controller.user_id,
            cell=(0, 0),
            revealed=True,
        ),
    )
    roles.respond(
        npc_controller, "native-observer-role-answer", invite["id"], state(game).revision, "accept"
    )


def roll_through_signed_activity(tmp_path, runtime, query, room, faces):
    with role_activity(tmp_path, ordinary_handler="observation", rolls=[faces], **OPTIONS) as host:
        lead, pilot = (login(host, actor) for actor in ("handler", "invited"))
        control(host, query, lead, CONFIG.handler_user_id)
        desk = query + "&perspective=handler"
        scene = query + "&scene=" + room

        def pilot_record():
            return request(host, SETUP + scene, pilot)

        available = pilot_record()["active_scene"]["options"]["void_observation"]
        assert available["can_start"]
        created = request(
            host,
            SETUP + "/scene-start" + query,
            pilot,
            {
                "room": room,
                "play": "void_observation",
                "context": "Attend the synthetic Observation appointment.",
                "confirmed": True,
                "trigger_reason": "The original Handler recorded this Observation.",
                "period": available["period"],
                "character_revision": available["character_revision"],
                "target": None,
            },
        )["action_id"]

        def pending():
            record = pilot_record()
            return next(
                (
                    row
                    for row in record["active_scene"]["options"]["void_observation"]["choices"]
                    if row["kind"] == "tag_window"
                ),
                None,
            )

        def handler_tag():
            return next(
                (
                    row["choice"]
                    for row in request(host, SETUP + desk, lead)["handler_choices"]
                    if row["room"] == room and row["choice"]["kind"] == "tag_window"
                ),
                None,
            )

        for token, target, role, read in (
            (pilot, query, "pilot", pending),
            (lead, desk, "handler", handler_tag),
        ):
            card = wait_for(read, bool)
            request(
                host,
                SETUP + "/scene-choice" + target,
                token,
                {
                    "room": room,
                    "role": role,
                    "id": card["id"],
                    "revision": card["revision"],
                    "answer": {"options": ["pass"]},
                },
            )

        def completed():
            [(action,)] = native(
                runtime, query, "SELECT state FROM m2_actions WHERE id=?", (created,)
            )
            [(lock,)] = native(
                runtime, query, "SELECT state FROM m2_locks WHERE action_id=?", (created,)
            )
            return action, lock

        wait_for(completed, lambda result: result == ("complete", "released"))
        control(host, query, lead, CONFIG.client_id)


def seed_observation(
    tmp_path,
    monkeypatch,
    *,
    faces=(4, 5),
    hiding=False,
    approved=True,
    observer=False,
    signed_roll=False,
):
    runtime, query, other, room = prepare(tmp_path)
    scoped_policy(runtime, query, approved)
    catalog = CampaignRegistry(
        runtime / "playtest-campaigns" / "discord-offline-single-role" / "managed-fixture.sqlite3"
    )
    binding = next(
        row
        for row in catalog.bindings(CONFIG.client_id, CONFIG.guild_id)
        if UUID(row.id) == UUID(query.removeprefix("?campaign="))
    )
    guild = int(CONFIG.guild_id)
    handler, pilot = (GuildViewer(actor, guild, True, False) for actor in (HANDLER, PILOT))
    channel = offline_channel(sandbox(runtime, query), room)
    with monkeypatch.context() as patch:
        patch.setattr(mission_lab, "RUNTIME", runtime)
        missions = mission_lab.open_managed_campaign(binding, initialize=False)
        assert missions.store.policy.sandbox == sandbox(runtime, query)
        game = missions.game
        if observer:
            add_known_observer(
                missions, handler, GuildViewer(int(CONFIG.other_user_id), guild, True, False)
            )
        service = periods(game)
        period_id = str(uuid4())
        with missions.store.transaction() as c:
            canon = state(game)
            period = Period(
                id=period_id,
                handler=HANDLER,
                pilots=canon.order,
                phase="active",
                character_ids={
                    str(uid): game.character_binding(c, canon, uid, require_current_profile=False)
                    for uid in canon.order
                },
            )
            event = game.event(
                c,
                HANDLER,
                "synthetic-completed-off-duty-preparation",
                "synthetic.off_duty_prepared",
                period_id=period.id,
            )
            service._save(c, period, event)
            synchronize_rewards(c, missions.store, canon, period, event)
        observation = ObservationService(service)
        observation.order(
            handler,
            "native-observation-order",
            period.id,
            1,
            state(game).revision,
            PILOT,
            hiding,
            SECRET,
        )
        if not signed_roll:
            game.dice = Dice(faces)
            action = game.begin(
                pilot,
                "actual-observation-roll",
                channel,
                state(game).sheets[str(PILOT)].revision,
                PlayInput(
                    play="void_observation",
                    off_duty_id=period.id,
                    heat=0,
                    context="Synthetic Observation appointment",
                    trigger_confirmed=True,
                ),
            )["action_id"]
            worker = GameWorker(game)
            gateway = OfflineGateway(
                tmp_path / "obs-gateway.sqlite3", channel, handler, pilot, HANDLER
            )
            tick(worker, gateway, 4)
            for viewer in (pilot, handler):
                answer(game, viewer, "tag_window", options=("pass",))
            tick(worker, gateway, 8)
            with missions.store.engine.connect() as c:
                origin = service._get(c, period.id).progress[str(PILOT)]
                assert origin.roll.stage == "choices"
                assert game.action(c, action)["state"] == "complete"
        missions.store.engine.dispose()
    set_clock(runtime, 1500)
    if signed_roll:
        roll_through_signed_activity(tmp_path, runtime, query, room, faces)
    return runtime, query, other, period_id


def model_calls(runtime):
    log = runtime / "observation-calls"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def managed_receipts(runtime, query, period):
    return native(
        runtime,
        query,
        "SELECT id, actor_id, visibility FROM events WHERE kind='m3.observation_choices_saved' "
        "AND command_key=?",
        (NATIVE + work_id(period, PILOT, HANDLER),),
    )


def period_observation(runtime, query, period):
    ((body,),) = native(runtime, query, "SELECT body_json FROM m3_off_duty WHERE id=?", (period,))
    return json.loads(body)["progress"][str(PILOT)]["observation"]


def release(host, path, pilot, key="pilot-authorizes-observation"):
    source = request(host, path, pilot)
    return request(host, path, pilot, {"action": "release", "scope": source["scope"]}, key=key)


@pytest.mark.parametrize(("faces", "count"), [((4, 5), 1), ((5, 6), 2)], ids=["mid", "high"])
def test_signed_original_handler_selects_and_creates_only_pending_work(
    tmp_path, monkeypatch, faces, count
):
    runtime, query, other, period = seed_observation(tmp_path, monkeypatch, faces=faces)
    path = ROUTE + period + query
    with role_activity(tmp_path, ordinary_handler="observation", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, outsider = (login(host, role) for role in ("invited", "other"))
        view = request(host, path, pilot)
        assert view["count"] == count and view["status"] == "available"
        assert SECRET not in str(view)
        assert request(host, SETUP + query, pilot)["handler_observations"] == [view]
        assert request(host, SETUP + query, outsider)["handler_observations"] == []
        assert SECRET not in str(request(host, SETUP + query, outsider))
        request(host, path, outsider, status=HTTPStatus.FORBIDDEN)
        request(host, path, lead, status=HTTPStatus.FORBIDDEN)
        request(host, ROUTE + period + "?campaign=" + other, pilot, status=HTTPStatus.NOT_FOUND)
        body = {"action": "release", "scope": view["scope"]}
        request(host, path, outsider, body, HTTPStatus.CONFLICT)
        request(host, path, lead, body, HTTPStatus.CONFLICT)
        request(host, path, pilot, body | {"scope": "old"}, HTTPStatus.CONFLICT)
        assert not model_calls(runtime)
        signed = request(host, path, pilot, body, key="pilot-authorizes-observation")
        assert request(host, path, pilot, body, key="pilot-authorizes-observation") == signed
        request(host, path, pilot, body, HTTPStatus.CONFLICT, key="competing-release")
        set_clock(runtime, 1620)
        filed = wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
        assert filed["native"] == period
        assert request(host, path, pilot, body, key="pilot-authorizes-observation") == signed
        [packet] = model_calls(runtime)
        assert packet["count"] == count and SECRET not in str(packet)
        saved = period_observation(runtime, query, period)
        assert len(set(saved["handler_choices"])) == count and saved["actor_choices"] is None
        assert set(saved["handler_choices"]) <= {MEDICAL, HOSPITAL}
        assert all(not row["resolved"] and row["chooser"] == HANDLER for row in saved["outcomes"])
        for outcome in saved["outcomes"]:
            (effect,) = native(
                runtime,
                query,
                "SELECT kind, owner_id, subject_id, state FROM m3_required_work WHERE id=?",
                (outcome["id"],),
            )
            assert effect == ("observation_effect", str(HANDLER), str(PILOT), "pending")
        [(_, actor, visibility)] = managed_receipts(runtime, query, period)
        assert actor == str(HANDLER) and visibility == "private"


@pytest.mark.skipif(
    os.getenv("HARPY_ACTIVITY_HANDLER_BROWSER") != "1", reason="Run signed Chromium explicitly."
)
@pytest.mark.parametrize(("faces", "count"), [((4, 5), 1), ((5, 6), 2)], ids=["mid", "high"])
def test_browser_signs_observation_in_off_duty(tmp_path, monkeypatch, faces, count):
    import subprocess
    from pathlib import Path

    runtime, query, _, period = seed_observation(
        tmp_path, monkeypatch, faces=faces, signed_roll=True
    )
    with role_activity(tmp_path, ordinary_handler="observation", **OPTIONS) as host:
        enable_handler(host, query)
        fixture = tmp_path / "observation-browser.json"
        fixture.write_text(
            json.dumps(
                host
                | {
                    "runtime": str(runtime),
                    "campaign": query.removeprefix("?campaign="),
                    "guild": CONFIG.guild_id,
                    "application": CONFIG.client_id,
                    "period": period,
                    "users": {"invited": CONFIG.invited_user_id, "other": CONFIG.other_user_id},
                    "privateContext": SECRET,
                    "count": count,
                    "time": 1500,
                }
            ),
            encoding="utf-8",
        )
        script = Path(__file__).with_name("verify-handler-activity.cjs")
        result = subprocess.run(
            ["node", str(script), str(fixture), "observation"],
            capture_output=True,
            text=True,
            timeout=65,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert len(managed_receipts(runtime, query, period)) == 1
        saved = period_observation(runtime, query, period)
        assert len(set(saved["handler_choices"])) == count
        assert all(not row["resolved"] for row in saved["outcomes"])


@pytest.mark.parametrize("mode", ["low", "hiding", "policy"])
def test_unapproved_low_or_hiding_never_shares_a_handler_grant(tmp_path, monkeypatch, mode):
    runtime, query, _, period = seed_observation(
        tmp_path,
        monkeypatch,
        faces=(1, 2) if mode == "low" else (5, 6),
        hiding=mode == "hiding",
        approved=mode != "policy",
    )
    path = ROUTE + period + query
    with role_activity(tmp_path, ordinary_handler="observation", **OPTIONS) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        request(host, path, pilot, status=HTTPStatus.FORBIDDEN)
        rejected = request(
            host, path, pilot, {"action": "release", "scope": "old"}, HTTPStatus.CONFLICT
        )
        assert SECRET not in str(rejected)
        setup = request(host, SETUP + query, pilot)
        assert setup["handler_observations"] == []
        assert any(work["kind"] == "observation_choice" for work in setup["off_duty"]["work"])
        if mode == "low":
            (count,) = native(
                runtime,
                query,
                "SELECT count(*) FROM m3_required_work WHERE id=?",
                (work_id(period, PILOT, HANDLER),),
            )
            assert count == (0,)
        set_clock(runtime, 1750)
        assert not model_calls(runtime) and not managed_receipts(runtime, query, period)
        assert period_observation(runtime, query, period)["handler_choices"] is None


def manual_pilot_choice(host, query, pilot):
    review = request(host, SETUP + query, pilot)["off_duty"]
    request(
        host,
        SETUP + "/off-duty-followup" + query,
        pilot,
        {k: review[k] for k in ("period", "revision", "game_revision")}
        | {"action": "choose_observation", "answer": {"subject": str(PILOT), "choices": [MEDICAL]}},
    )


@pytest.mark.parametrize("mode", ["stop", "withdraw", "stale", "control"])
def test_selected_observation_rechecks_stop_withdrawal_and_current_grant(
    tmp_path, monkeypatch, mode
):
    runtime, query, _, period = seed_observation(tmp_path, monkeypatch)
    path = ROUTE + period + query
    with role_activity(tmp_path, ordinary_handler="observation-hold", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot = login(host, "invited")
        permission = release(host, path, pilot)
        set_clock(runtime, 1620)
        wait_for(lambda: model_calls(runtime), bool)
        if mode == "stop":
            safety = "/api/activity/safety" + query
            for pause in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": pause, "revision": revision})
        elif mode == "withdraw":
            assert request(
                host, path, pilot, {"action": "withdraw", "disclosure": permission["disclosure"]}
            ) == {"status": "withdrawn"}
        elif mode == "control":
            control(host, query, lead, CONFIG.handler_user_id)
            control(host, query, lead, CONFIG.client_id)
        else:
            manual_pilot_choice(host, query, pilot)
        (runtime / "ordinary-release").touch()
        wait_for(
            lambda: request(host, path, pilot),
            lambda row: row["status"] == ("withdrawn" if mode == "withdraw" else "blocked"),
        )
        assert not managed_receipts(runtime, query, period)
        current = period_observation(runtime, query, period)
        assert current["handler_choices"] is None
        assert (current["actor_choices"] == [MEDICAL]) == (mode == "stale")
        assert len(model_calls(runtime)) == 1


@pytest.mark.parametrize("mode", ["duplicate", "wait"])
def test_model_can_leave_the_original_high_choice_open_without_an_effect(
    tmp_path, monkeypatch, mode
):
    runtime, query, _, period = seed_observation(tmp_path, monkeypatch, faces=(5, 6))
    path = ROUTE + period + query
    with role_activity(tmp_path, ordinary_handler="observation-" + mode, **OPTIONS) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        release(host, path, pilot)
        set_clock(runtime, 1620)
        wait_for(
            lambda: request(host, path, pilot),
            lambda row: row["status"] == ("waiting" if mode == "wait" else "unavailable"),
        )
        assert not managed_receipts(runtime, query, period)
        assert period_observation(runtime, query, period)["handler_choices"] is None
        assert len(model_calls(runtime)) == 1


def test_cold_reopen_reuses_the_chosen_high_ballot_once(tmp_path, monkeypatch):
    runtime, query, _, period = seed_observation(tmp_path, monkeypatch, faces=(5, 6))
    path = ROUTE + period + query
    with role_activity(tmp_path, ordinary_handler="observation-crash", **OPTIONS) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        scope = request(host, path, pilot)["scope"]
        body = {"action": "release", "scope": scope}

        def competing(index):
            return request(host, path, pilot, body, status=None, key=f"pilot-release-{index}")

        with ThreadPoolExecutor(2) as clients:
            assert sorted(status for status, _ in clients.map(competing, (1, 2))) == [200, 409]
        set_clock(runtime, 1620)
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "chosen")
        assert not managed_receipts(runtime, query, period)
    with role_activity(tmp_path, ordinary_handler="observation-wait", **OPTIONS) as host:
        pilot = login(host, "invited")
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
        assert len(managed_receipts(runtime, query, period)) == 1
        assert len(model_calls(runtime)) == 1
        assert len(set(period_observation(runtime, query, period)["handler_choices"])) == 2


def test_selected_observer_does_not_invite_or_accept_for_the_actual_controller(
    tmp_path, monkeypatch
):
    runtime, query, _, period = seed_observation(tmp_path, monkeypatch, observer=True)
    path = ROUTE + period + query
    with role_activity(tmp_path, ordinary_handler="observation", **OPTIONS) as host:
        lead = enable_handler(host, query)
        pilot, controller = (login(host, actor) for actor in ("invited", "other"))
        assert len(request(host, path, pilot)["options"]) == 3
        release(host, path, pilot)
        set_clock(runtime, 1620)
        wait_for(lambda: request(host, path, pilot), lambda row: row["status"] == "filed")
        assert model_calls(runtime) == [{"count": 1, "choices": [OBSERVER, MEDICAL, HOSPITAL]}]
        [selected] = period_observation(runtime, query, period)["outcomes"]
        assert selected["kind"] == OBSERVER and not selected["resolved"]
        [(owner, body)] = native(
            runtime,
            query,
            "SELECT owner_id, body_json FROM m3_required_work WHERE id=?",
            (selected["id"],),
        )
        assert owner == str(HANDLER) and "proposal" not in json.loads(body)
        request(host, path, controller, status=HTTPStatus.FORBIDDEN)
        assert request(host, SETUP + query, controller)["handler_observations"] == []
        control(host, query, lead, CONFIG.handler_user_id)
        desk = query + "&perspective=handler"
        review = request(host, SETUP + desk, lead)["off_duty"]
        work = next(row for row in review["work"] if row["id"] == selected["id"])
        details = {"npc": "original-observer", "account": "Private exact observer request."}
        request(
            host,
            SETUP + "/off-duty-followup" + desk,
            lead,
            {k: review[k] for k in ("period", "revision", "game_revision")}
            | {
                "action": "apply_observation",
                "answer": {
                    "id": work["id"],
                    "work_revision": work["revision"],
                    "details": details,
                },
            },
        )
        [(owner, revision, body)] = native(
            runtime,
            query,
            "SELECT owner_id, revision, body_json FROM m3_required_work WHERE id=? "
            "ORDER BY revision DESC LIMIT 1",
            (selected["id"],),
        )
        assert owner == CONFIG.other_user_id and json.loads(body)["mode"] == "npc_response"
        assert not period_observation(runtime, query, period)["outcomes"][0]["resolved"]
        review = request(host, SETUP + desk, lead)["off_duty"]
        response = {k: review[k] for k in ("period", "revision", "game_revision")} | {
            "action": "answer_observation",
            "answer": {"id": work["id"], "work_revision": revision, "accepted": True},
        }
        request(host, SETUP + "/off-duty-followup" + query, pilot, response, HTTPStatus.CONFLICT)
        request(host, SETUP + "/off-duty-followup" + query, controller, response)
        assert period_observation(runtime, query, period)["outcomes"][0]["resolved"]
        assert len(managed_receipts(runtime, query, period)) == 1
