"""Scoped no-provider tests of the actual Activity worker lifecycle and native writers."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from threading import Event, Thread
from threading import enumerate as threads
from time import monotonic
from uuid import uuid4

import pytest
import sqlalchemy as sa
from activity_pilot_worker import Menu, PilotBinding, RoomOffer, Selection, select
from alembic import command as alembic
from alembic.config import Config
from mission_lab import serve
from p2_scene import P2Scene
from scene_plays import ScenePlays
from test_director_observation import Clock
from test_ledger import ADMIN, OTHER, PLAYER, ROOT, FixedDice
from test_ledger import ledger as ledger
from test_m2_game import setup_game, state
from test_session_zero import approve, group

from girlframe.ai.observation import ObservationPolicy, SceneTurn
from girlframe.config import Settings
from girlframe.database import tables as t
from girlframe.database.connection import create_database_engine
from girlframe.engine.ai_pilot_intake import ai_pilot_id
from girlframe.engine.bonds import BondProposal
from girlframe.engine.campaign_opening import CampaignSeats, PlannedAIPilot
from girlframe.engine.handler_setup import PilotRef
from girlframe.engine.m2 import ChoiceAnswer
from girlframe.engine.m3_actor_bonds import current_ref
from girlframe.engine.pilot_portrayal import PilotPortrayal
from girlframe.services.activity_human_floor import ANSWERED, REQUESTED
from girlframe.services.ai_pilot_intake import AIPilotIntake
from girlframe.services.bonds import BondService
from girlframe.services.creation import CreationService
from girlframe.services.creation_review import CreationReviewService
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_observation import DirectorObservationService
from girlframe.services.director_session import DirectorSessionService
from girlframe.services.handler_setup import HandlerService
from girlframe.services.ledger import CampaignLedger
from girlframe.services.m3_missions import MissionService
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.scene_safety import SceneSafety
from girlframe.services.session_zero import SessionZeroService


@dataclass
class Scene:
    context: DirectorContextService
    actor: object
    clock: Clock
    scene: str
    dice: object

    @property
    def game(self):
        return self.context.observations.game

    @property
    def store(self):
        return self.context.store

    def post(self, key, text, who=OTHER, **extra):
        with self.store.engine.connect() as c:
            rev = self.game.scene(c, 900)["revision"]
        value = P2Scene(DirectorSessionService(self.context)).write(
            who,
            key,
            self.scene,
            "input",
            {
                "expected_scene_revision": rev,
                "speaker": "pilot",
                "fictional_channel": "comms",
                "text": text,
            }
            | extra,
        )["input"]
        return SceneTurn(source_id=value["source_id"], revision=value["source_revision"])

    def idle(self, seconds=120):
        self.clock.now += seconds

    def reopened(self):
        engine = create_database_engine(Settings(database_url=str(self.store.engine.url)))
        store = OnboardingStore(engine, self.store.policy, self.clock, managed_activity=True)
        obs = DirectorObservationService(store, activity_shadow=True, reviewed_activity_trial=True)
        return Scene(DirectorContextService(obs), self.actor, self.clock, self.scene, self.dice)


@pytest.fixture
def native(ledger):
    return enrolled(ledger)


def activate_fixture_pilot(game, zero, callsign, suffix):
    store = game.store
    uid = ai_pilot_id(store.campaign_id, callsign)
    intake = AIPilotIntake(zero)
    intake.register(ADMIN, ("pilot-test-register" + suffix), uid)
    handler = HandlerService(store)
    with store.engine.connect() as c:
        pilot = intake.actor(c, ADMIN, uid, enrolling=True)
        revision, _ = handler.current(c)
        profile = handler._roster(c)[uid]
    handler.assign_late_wing(
        ADMIN,
        ("pilot-test-wing" + suffix),
        revision,
        PilotRef(user_id=uid, character_revision=profile["revision"]),
    )
    bonds = BondService(store, enrollment=True)
    proposer = OTHER if suffix else PLAYER
    invitation = bonds.prepare(proposer, uid)
    promise = bonds.propose(
        proposer,
        ("pilot-test-bond" + suffix),
        invitation["source_revision"],
        invitation["target_revision"],
        BondProposal(target_id=uid, prompt=0, context="A synthetic shared watch."),
    )
    bonds.decide(pilot, ("pilot-test-accept" + suffix), promise["id"], 1, "accept")
    review = CreationReviewService(store)
    draft = CreationService(store).get(pilot)
    review.select_bond(
        pilot,
        ("pilot-test-select" + suffix),
        draft.revision,
        draft.character_revision,
        draft.draft,
        promise["id"],
    )
    owned = review.get(pilot)
    assert owned.sheet.ready_for_rules_review
    review.save(pilot, ("pilot-test-reviews" + suffix), owned.saved_revision, owned.fingerprint)
    game.activate(pilot, ("pilot-test-activate" + suffix), owned.fingerprint)
    game.join_scene(pilot, ("pilot-test-join" + suffix), 900)
    return uid, pilot


def enrolled(
    ledger,
    *,
    observe=True,
    extra_callsigns=(),
    activate_extras=(),
    archetype="",
    voice_mode="",
    girl="MOCKINGBIRD",
    frame="JANUS",
):
    game, _, _, dice = setup_game(ledger)
    store = game.store
    zero = SessionZeroService(store)
    approve(zero, group(zero))
    store.managed_activity = True
    for person in (PLAYER, OTHER):
        zero.attach(person, f"pilot-test-attach-{person.user_id}", zero.view(person)["revision"])
    with store.engine.connect() as c:
        players = zero._latest(c).human_players
    seat = PlannedAIPilot(
        callsign="TALLY",
        portrayal=PilotPortrayal(
            archetype=archetype,
            girl_playbook=girl,
            frame_playbook=frame,
            voice="Short factual reports.",
            voice_mode=voice_mode,
        ),
    )
    seats = (
        seat,
        *(
            seat.model_copy(update={"callsign": name})
            for name in (*extra_callsigns, *activate_extras)
        ),
    )
    zero.goals(
        ADMIN,
        "pilot-test-plan",
        zero.view(ADMIN)["revision"],
        "Keep the watch.",
        "normal",
        CampaignSeats(player_count=players, ai_pilots=seats),
        facilitator=ADMIN.user_id,
    )
    zero.decide_plan(
        ADMIN, "pilot-test-plan-approve", zero.view(ADMIN)["plan_proposal"], approve=True
    )
    uid, pilot = activate_fixture_pilot(game, zero, seat.callsign, "")
    for callsign in activate_extras:
        activate_fixture_pilot(game, zero, callsign, "-" + callsign)
    with store.engine.connect() as c:
        scene = game.scene(c, 900)["id"]
    clock = Clock()
    store.clock = clock
    obs = DirectorObservationService(
        store,
        activity_shadow=True,
        reviewed_activity_trial=True,
        facilitator_id=ADMIN.user_id,
    )
    obs.game = game
    if observe:
        obs.configure_activity(ADMIN, "pilot-test-enable", 0, True)
        obs.configure_scene(ADMIN, "pilot-test-policy", scene, 0, ObservationPolicy(mode="shadow"))
        for who in (ADMIN, PLAYER, OTHER, pilot):
            obs.set_consent(who, f"pilot-test-consent-{who.user_id}", scene, 1, consent=True)
    return Scene(DirectorContextService(obs), current_ref(state(game), uid), clock, scene, dice)


def await_effect(predicate):
    end = monotonic() + 12
    while monotonic() < end:
        if predicate():
            return
        Event().wait(0.025)
    raise AssertionError("Native worker outcome did not arrive")


def background():
    return [w for w in threads() if w.name == "activity-pilot-worker"]


def mount(
    monkeypatch, scene, observe, selector=None, room=None, *, enabled=True, bind=None, shutdown=None
):
    """The test doubles the listener only, not server startup or the native writer."""
    draws = []
    setups = []

    def resolve(runtime):
        draws.append(True)
        setups.append(runtime.setup)
        binding = PilotBinding(scene.context, scene.scene, scene.actor, selector, room)
        return (binding,) if bind is None else bind(binding)

    class Listener:
        server_port = 12345

        def __init__(self, address, handler):
            assert address == ("127.0.0.1", 0)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def serve_forever(self):
            assert len(background()) == int(enabled and selector is not None)
            observe(draws, setups)

    stock = ScenePlays

    def real_roles(*args, **kwargs):
        # The local preview historically proxies Handler; do not let this test use that shortcut.
        return stock(*args, **(kwargs | {"handler_proxy": False}))

    with monkeypatch.context() as m:
        if shutdown is not None:
            from activity_pilot_worker import start_pilot_worker

            def observe_start(*args, **kwargs):
                worker = start_pilot_worker(*args, **kwargs)
                shutdown(worker[0])
                return worker

            m.setattr("activity_pilot_worker.start_pilot_worker", observe_start)
        m.setattr("mission_lab.ActivityHTTPServer", Listener)
        m.setattr("player_setup.ScenePlays", real_roles)
        serve(
            MissionService(scene.store),
            0,
            False,
            scene_dice=scene.dice,
            p2_fixture=True,
            p2_shadow_readiness=True,
            pilot_worker_enabled=enabled,
            pilot_worker_resolver=resolve if selector else None,
        )
    assert not background()


def stored(scene, record_type="activity_pilot_wake"):
    table = t.director_context["shadow"]
    with scene.store.engine.connect() as c:
        rows = [
            json.loads(body)
            for body in c.scalars(
                sa.select(table.c.body_json).where(
                    table.c.campaign_id == scene.store.campaign_id,
                    table.c.scene_id == scene.scene,
                    sa.func.json_extract(table.c.body_json, "$.record_type") == record_type,
                )
            )
        ]
    # One logical disposition per source, while the append-only claim remains recoverable.
    per_turn = {}
    for row in rows:
        key = row["turn"]["source_id"]
        if key not in per_turn or row["state"] != "claimed":
            per_turn[key] = row
    return list(per_turn.values())


def finished(scene, decision):
    return [r for r in stored(scene) if r.get("decision") == decision]


def reply(menu, choice, **data):
    assert choice in menu.choices
    return Selection(scope_key=menu.scope_key, choice=choice, **data)


def forbidden(_):
    pytest.fail("No chooser permitted for this stale or consumed opportunity")


@pytest.mark.parametrize("enabled,configured", [(False, True), (True, False)])
def test_default_off_and_no_qualified_chooser(monkeypatch, native, enabled, configured):
    native.post("pilot-test-off", "The watch is quiet.")
    native.idle()
    mount(
        monkeypatch,
        native,
        lambda calls, _: not calls or pytest.fail("Worker bound unexpectedly"),
        forbidden if configured else None,
        enabled=enabled,
    )
    assert not stored(native)


def test_native_voice_uses_filed_setting_without_sharing_review(monkeypatch, ledger):
    from girlframe.ai.pilot_voice import sheet_voice

    native = enrolled(ledger, voice_mode="sheet-v1")
    before = state(native.game).sheets
    native.post("voice-ask", "Can you stay with me?")
    native.idle()
    menus = []

    def decide(menu):
        menus.append(menu)
        return reply(menu, "WAIT")

    def observe(*_):
        await_effect(lambda: bool(finished(native, "WAIT")))

    mount(monkeypatch, native, observe, decide)
    (menu,) = menus
    expected = sheet_voice(PilotPortrayal(voice="Short factual reports.", voice_mode="sheet-v1"))
    assert menu.portrayal["writing_style"] == expected
    assert "synthetic shared watch" not in menu.model_dump_json()
    assert menu.choices == ("WAIT", "SAY", "SENSORS")
    assert state(native.game).sheets == before


def test_pilot_wait_requires_an_empty_result(native):
    menu = Menu(scope_key="wait", stage="cue", heard="Hold here.", choices=("WAIT", "SAY"))
    binding = PilotBinding(
        native.context, native.scene, native.actor, lambda cue: reply(cue, "WAIT", text=" \t")
    )
    with pytest.raises(WorkflowError, match="PILOT_WAIT_TEXT"):
        select(binding, menu)
    for choice, text in (("WAIT", ""), ("SAY", "Can you hear?")):
        invalid = reply(menu, choice, text=text, recipient="speaker")
        with pytest.raises(WorkflowError, match="PILOT_CHOICE"):
            select(replace(binding, choose=lambda _, answer=invalid: answer), menu)


def test_soft_turn_fifo_and_restart(monkeypatch, native):
    human = current_ref(state(native.game), PLAYER.user_id)
    asked = native.post(
        "pilot-test-addressed", "Do you want to take this watch?", reserve_point_for=human
    )
    observed = []

    def say(menu):
        assert menu.choices == ("WAIT", "SAY")
        observed.append(menu.heard)
        return reply(menu, "SAY", text="I can record the time of the shift.")

    def ready(ticks, _):
        native.idle(119)
        target = len(ticks) + 2
        await_effect(lambda: len(ticks) >= target)
        assert not observed
        native.idle(1)
        await_effect(lambda: len(finished(native, "SAY")) == 1)

    mount(monkeypatch, native, ready, say)
    record = finished(native, "SAY")[0]
    timeline = DirectorSessionService(native.context)
    assert any(
        e["id"] == record["delivery"] for e in timeline.timeline(OTHER, native.scene)["entries"]
    )
    assert not any(
        e["id"] == record["delivery"] for e in timeline.timeline(PLAYER, native.scene)["entries"]
    )
    with native.store.engine.connect() as c:
        kinds = [
            kind for kind in c.scalars(sa.select(t.events.c.kind)) if kind in (REQUESTED, ANSWERED)
        ]
        assert kinds == [REQUESTED]
    human_view = P2Scene(timeline).timeline(PLAYER, native.scene)
    point = next(e for e in human_view["entries"] if e["id"] == asked.source_id)
    assert point["may_answer_point"]
    with pytest.raises(WorkflowError, match="HUMAN_DECISION_OWNER|PEER_TURN_UNAVAILABLE"):
        native.post(
            "pilot-test-wrong-point-owner",
            "Not my choice.",
            covers_turn=asked,
            point_answer="refuse",
        )
    cold = native.reopened()
    try:
        refusal = cold.post(
            "pilot-test-refusal",
            "No, I need to finish my own work.",
            who=PLAYER,
            covers_turn=asked,
            point_answer="refuse",
        )
        later = cold.post("pilot-test-later", "I can take the next watch myself.")
        cold.idle()
        offered = []

        def wait(menu):
            offered.append(menu.heard)
            return reply(menu, "WAIT")

        mount(
            monkeypatch,
            cold,
            lambda *_: await_effect(lambda: len(finished(cold, "WAIT")) == 2),
            wait,
        )
        assert offered == ["No, I need to finish my own work.", "I can take the next watch myself."]
        assert {r["turn"]["source_id"] for r in finished(cold, "WAIT")} == {
            refusal.source_id,
            later.source_id,
        }
        assert len(finished(cold, "SAY")) == 1
        with cold.store.engine.connect() as c:
            assert list(
                c.scalars(sa.select(t.events.c.kind).where(t.events.c.kind == ANSWERED))
            ) == [ANSWERED]
            obs = cold.context.observations
            assert obs._state(c, cold.scene).reviewed_sequence == 0
        reopened = cold.reopened()
        try:
            with reopened.store.engine.connect() as c:
                (answer,) = c.scalars(
                    sa.select(t.events.c.payload_json).where(t.events.c.kind == ANSWERED)
                )
                decision = json.loads(answer)
                assert decision["answer"] == "refuse"
                assert decision["reply"] == refusal.model_dump(mode="json")
            assert len(finished(reopened, "SAY")) == 1
            assert len(finished(reopened, "WAIT")) == 2
            mount(
                monkeypatch,
                reopened,
                lambda ticks, _: await_effect(lambda: len(ticks) >= 2),
                forbidden,
            )
        finally:
            reopened.store.engine.dispose()
    finally:
        cold.store.engine.dispose()


def test_owned_wait_is_a_receipt_not_an_answer(monkeypatch, native):
    native.post("owned-wait-cue", "There is an unclear signal.")
    native.idle()
    seen = []

    def choose(menu):
        seen.append(menu.stage)
        return reply(menu, "SENSORS" if menu.stage == "cue" else "WAIT")

    def outcome(scene):
        table = t.director_context["shadow"]
        with scene.store.engine.connect() as c:
            return c.scalar(
                sa.select(table.c.body_json).where(
                    table.c.scene_id == scene.scene,
                    sa.func.json_extract(table.c.body_json, "$.record_type")
                    == "activity_pilot_choice_outcome",
                )
            )

    mount(monkeypatch, native, lambda *_: await_effect(lambda: outcome(native)), choose)
    saved = json.loads(outcome(native))
    assert seen == ["cue", "tag"] and saved["decision"] == "WAIT"
    cold = native.reopened()
    try:
        mount(monkeypatch, cold, lambda draws, _: await_effect(lambda: len(draws) > 1), forbidden)
        with cold.store.engine.connect() as c:
            assert any(
                card["actor_id"] == native.actor.entity
                for card in cold.game.pending(c, saved["action"])
            )
        assert json.loads(outcome(cold)) == saved
    finally:
        cold.store.engine.dispose()


def seed_sensor_heat(scene, amount):
    with scene.store.transaction() as c:
        current = state(scene.game)
        current.sheets[scene.actor.entity].heat = amount
        scene.game.event(
            c, ADMIN.user_id, f"sensor-heat-{amount}", "synthetic.sensor_heat", current
        )


@pytest.mark.parametrize("decision", ["WAIT", "missing", "zero", "excess", "stale"])
def test_sensor_only_heat_requires_a_fresh_legal_spend(native, decision):
    from activity_pilot_worker import PilotRunner, WorkerStop
    from player_setup import PlayerSetup

    seed_sensor_heat(native, 7)
    setup = PlayerSetup(native.store, ADMIN, PLAYER, OTHER, bound_roster=True)
    setup.enable_activity_records()
    setup.enable_scene_plays(native.dice, extra_channels=(900,))
    native.post("sensor-cue", "The signal has changed.")
    native.idle()
    seen = []

    def choose(menu):
        seen.append(menu)
        if decision == "WAIT":
            return reply(menu, "WAIT")
        if decision == "stale":
            seed_sensor_heat(native, 6)
            return reply(menu, "SENSORS", heat=7)
        fields = {"missing": {}, "zero": {"heat": 0}, "excess": {"heat": 8}}
        return reply(menu, "SENSORS", **fields[decision])

    binding = PilotBinding(native.context, native.scene, native.actor, choose)
    runner = PilotRunner(setup, binding, lambda: True, WorkerStop())
    if decision == "WAIT":
        runner.tick()
        assert len(finished(native, "WAIT")) == 1
    else:
        with pytest.raises(
            WorkflowError, match="PILOT_STALE" if decision == "stale" else "PILOT_CHOICE"
        ):
            runner.tick()
    (menu,) = seen
    assert menu.choices == ("WAIT", "SAY", "SENSORS") and menu.heat_options == (7,)
    for choice, extra in (("WAIT", {}), ("SAY", {"text": "No scan."})):
        invalid = reply(menu, choice, heat=7, **extra)
        with pytest.raises(WorkflowError, match="PILOT_CHOICE"):
            select(replace(binding, choose=lambda _, result=invalid: result), menu)
    assert not finished(native, "SENSORS") and not native.dice.calls
    assert state(native.game).sheets[native.actor.entity].heat == (6 if decision == "stale" else 7)
    with native.store.engine.connect() as c:
        assert not native.game.pending_actions(c)


@pytest.mark.parametrize("heat", [0, 4, 5])
def test_owned_sensors_handoff_after_reopen(monkeypatch, native, heat):
    spend = 2 if heat == 4 else heat
    if heat:
        seed_sensor_heat(native, heat)
    native.post("pilot-test-sensor-cue", "There is an unclear signal in the training room.")
    native.idle()
    calls = []

    def choose(menu):
        calls.append(menu.stage)
        if menu.stage == "cue":
            assert menu.choices == ("WAIT", "SAY", "SENSORS")
            assert menu.heat_options == (tuple(range(5)) if heat == 4 else (heat,))
            return reply(menu, "SENSORS", **({"heat": spend} if spend else {}))
        assert not menu.heat_options
        if menu.stage == "tag":
            return reply(menu, "PASS")
        return reply(menu, "ASK", questions=menu.questions[: menu.count])

    def waiting(*_):
        def pilot_tag():
            if not finished(native, "SENSORS"):
                return False
            action = finished(native, "SENSORS")[0]["action"]
            with native.store.engine.connect() as c:
                pending = native.game.pending(c, action)
                own = [p for p in pending if p["actor_id"] == native.actor.entity]
                return len(pending) == 3 and not own and native.dice.calls == 1

        await_effect(pilot_tag)

    mount(monkeypatch, native, waiting, choose)
    action = finished(native, "SENSORS")[0]["action"]
    cold = native.reopened()
    try:
        for person in (ADMIN, PLAYER, OTHER):
            (card,) = [
                c
                for c in cold.game.choices(person)
                if c["action_id"] == action and c["kind"] == "tag_window"
            ]
            cold.game.respond(
                person,
                f"pilot-test-peer-tag-{person.user_id}",
                card["id"],
                card["revision"],
                ChoiceAnswer(options=("pass",)),
            )

        def handoff(*_):
            await_effect(
                lambda: any(
                    c["action_id"] == action and c["kind"] == "handler_sensors"
                    for c in cold.game.choices(ADMIN)
                )
            )

        mount(monkeypatch, cold, handoff, choose)
        assert state(cold.game).sheets[cold.actor.entity].heat == heat - spend
        assert calls == ["cue", "tag", "questions"]
        assert cold.dice.calls == 1 and len(finished(cold, "SENSORS")) == 1
        with cold.store.engine.connect() as c:
            (pending,) = cold.game.pending(c, action)
            assert (
                pending["actor_id"] == str(ADMIN.user_id) and pending["kind"] == "handler_sensors"
            )
        for who in (PLAYER, OTHER):
            assert not any(c["kind"] == "handler_sensors" for c in cold.game.choices(who))
            with pytest.raises(WorkflowError):
                cold.game.respond(
                    who,
                    f"pilot-test-denied-answer-{who.user_id}",
                    pending["id"],
                    pending["revision"],
                    ChoiceAnswer(options=("not-their-answer",)),
                )
    finally:
        cold.store.engine.dispose()


def test_ordinary_pilot_room_and_stop(monkeypatch, native):
    turn = native.post("pilot-test-room-cue", "There is time for a quiet watch room.")
    native.idle()
    writes = []

    def open_room(menu):
        assert menu.room_name == "Relay watch"
        writes.append("OPEN")
        return reply(menu, "OPEN")

    def opened(_, setups):
        await_effect(lambda: bool(setups) and len(finished(native, "OPEN")) == 1)
        room = finished(native, "OPEN")[0]["room"]
        setup = setups[-1]
        actor = setup.activity_scene_actor(int(native.actor.entity))
        assert [r["id"] for r in setup.records.directory(actor, {}) if r["joined"]] == [room]
        assert all(not r["joined"] for r in setup.records.directory(PLAYER, {}) if r["id"] == room)
        with closing(sqlite3.connect(setup.records.path)) as db:
            assert db.execute("SELECT room, actor FROM participants").fetchall() == [
                (room, actor.user_id)
            ]
            assert db.execute("SELECT count(*) FROM scene_invites").fetchone() == (0,)

    rule = RoomOffer(turn, "Relay watch")
    mount(monkeypatch, native, opened, open_room, room=rule)

    cold = native.reopened()
    try:
        mount(monkeypatch, cold, opened, forbidden, room=rule)
        cold_turn = cold.post("pilot-test-stopped-room", "The next shift could use a room too.")
        cold.idle()
        stopped = Event()

        def stop_at_choice(menu):
            SceneSafety(cold.store).change(OTHER, "pilot-test-stop", 900, cold.scene, pause=True)
            stopped.set()
            return reply(menu, "OPEN")

        def after_stop(ticks, setups):
            assert_event(stopped)
            boundary = len(ticks)
            await_effect(lambda: len(ticks) >= boundary + 2)
            with closing(sqlite3.connect(setups[-1].records.path)) as db:
                assert db.execute("SELECT name FROM rooms").fetchall() == [("Relay watch",)]

        mount(
            monkeypatch,
            cold,
            after_stop,
            stop_at_choice,
            room=RoomOffer(cold_turn, "Second room"),
        )
        assert writes == ["OPEN"]
        assert len(finished(cold, "OPEN")) == 1 and cold.dice.calls == 0
        assert len(stored(cold)) == 2
    finally:
        cold.store.engine.dispose()


def assert_event(event):
    assert event.wait(12), "Native worker barrier did not arrive"


def test_shutdown_during_choice_preserves_only_precommitted_effect(monkeypatch, native):
    native.post("pilot-test-pre-shutdown", "There is a spare ledger here.")
    native.idle()
    mount(
        monkeypatch,
        native,
        lambda *_: await_effect(lambda: len(finished(native, "SAY")) == 1),
        lambda m: reply(m, "SAY", text="I will set the ledger on the shelf."),
    )
    original = finished(native, "SAY")[0]["delivery"]
    native.post("pilot-test-shutdown-race", "There is another entry now.")
    native.idle()
    entered, released, saw_shutdown = Event(), Event(), Event()
    helpers = []

    def holding(menu):
        entered.set()
        assert_event(released)
        return reply(menu, "SAY", text="This must never be written.")

    def shutdown(stop):
        def release_only_after_shutdown():
            if stop.wait(12):
                saw_shutdown.set()
            released.set()

        helper = Thread(target=release_only_after_shutdown)
        helpers.append(helper)
        helper.start()

    def before_shutdown(*_):
        assert_event(entered)
        assert len(finished(native, "SAY")) == 1
        assert len([r for r in stored(native) if r["state"] == "claimed"]) == 1
        assert not released.is_set()

    mount(monkeypatch, native, before_shutdown, holding, shutdown=shutdown)
    for helper in helpers:
        helper.join(timeout=12)
    assert saw_shutdown.is_set()
    cold = native.reopened()
    try:

        def no_late_success(ticks, _):
            await_effect(lambda: len(ticks) >= 2)

        mount(monkeypatch, cold, no_late_success, forbidden)
        assert [r["delivery"] for r in finished(cold, "SAY")] == [original]
        assert len([r for r in stored(cold) if r["state"] == "claimed"]) == 1
        entries = DirectorSessionService(cold.context).timeline(OTHER, cold.scene)["entries"]
        assert sum(e["id"] == original for e in entries) == 1
        assert "This must never be written." not in json.dumps(entries)
    finally:
        cold.store.engine.dispose()


@pytest.mark.parametrize("change", ("off", "consent", "fresh_input"))
def test_changed_authority_after_chooser(monkeypatch, native, change):
    native.post("pilot-test-fenced-cue", "The watch needs a note.")
    native.idle()
    changed = Event()

    def block_late(menu):
        if change == "off":
            native.context.observations.configure_activity(ADMIN, "pilot-test-off-now", 1, False)
        elif change == "consent":
            native.context.observations.set_consent(
                OTHER, "pilot-test-withdraw", native.scene, 1, consent=False
            )
        else:
            native.post("pilot-test-fresh-floor", "Wait, I am still speaking.")
        changed.set()
        return reply(menu, "SAY", text="Can you hear this stale question?", recipient="speaker")

    def after_change(ticks, _):
        assert_event(changed)
        boundary = len(ticks)
        await_effect(lambda: len(ticks) >= boundary + 2)

    mount(monkeypatch, native, after_change, block_late)
    assert len(stored(native)) == 1 and stored(native)[0]["state"] == "claimed"
    cold = native.reopened()
    try:
        mount(monkeypatch, cold, lambda ticks, _: await_effect(lambda: len(ticks) >= 2), forbidden)
        assert not finished(cold, "SAY") and cold.dice.calls == 0
    finally:
        cold.store.engine.dispose()


def test_foreign_store_and_human_pilot_have_no_opportunity(monkeypatch, native, tmp_path):
    native.post("pilot-test-denied-cue", "This is a campaign A signal.")
    native.idle()
    isolated = tmp_path / "unrelated"
    isolated.mkdir()
    url = f"sqlite:///{isolated / 'native.db'}"
    with monkeypatch.context() as fixture:
        fixture.setenv("GIRLFRAME_DATABASE_URL", url)
        alembic.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    policy = native.store.policy.model_copy(update={"campaign_id": uuid4(), "sandbox": isolated})
    engine = create_database_engine(Settings(database_url=url))
    foreign = enrolled(CampaignLedger(OnboardingStore(engine, policy), dice=FixedDice()))
    assert foreign.actor != native.actor and foreign.store.campaign_id != native.store.campaign_id
    foreign.post("pilot-test-denied-cue", "This is a campaign B signal.")
    foreign.idle()
    try:
        human = current_ref(state(native.game), PLAYER.user_id)

        def invalid(binding):
            return (
                replace(binding, context=foreign.context),
                replace(binding, actor=human),
                replace(binding, actor=foreign.actor),
                replace(binding, scene=foreign.scene),
            )

        probes = []

        def no_chooser(menu):
            probes.append(menu)
            return reply(menu, "WAIT")

        mount(
            monkeypatch,
            native,
            lambda ticks, _: await_effect(lambda: len(ticks) >= 2),
            no_chooser,
            bind=invalid,
        )
        assert probes == [] and stored(native) == stored(foreign) == []

        def wait_b(menu):
            assert menu.heard == "This is a campaign B signal."
            return reply(menu, "WAIT")

        mount(
            monkeypatch,
            foreign,
            lambda *_: await_effect(lambda: len(finished(foreign, "WAIT")) == 1),
            wait_b,
        )
        assert stored(native) == [] and foreign.dice.calls == native.dice.calls == 0
    finally:
        foreign.store.engine.dispose()
