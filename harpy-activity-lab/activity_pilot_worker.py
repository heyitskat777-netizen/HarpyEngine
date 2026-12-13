"""Default-off Activity Pilot dispatcher. No model or network transport lives here."""

import json
import logging
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from threading import Event, Lock, Thread
from typing import Literal

import sqlalchemy as sa
from activity_pilot_open import (
    committed_room,
    open_intent,
    record_intent,
    records_path,
    room_request,
)
from ai_native_plays import ActivityNativePlays
from pydantic import Field

from girlframe.ai.contracts import Contract
from girlframe.ai.observation import SceneTurn
from girlframe.engine.m2 import QUESTIONS, ChoiceAnswer, PlayInput
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.activity_dialogue import current_turn
from girlframe.services.activity_human_floor import has_pending_point
from girlframe.services.activity_pilot_queue import Cue, PilotQueue, T
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_npc_delivery import NpcDeliveryService
from girlframe.services.director_observation import _digest
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import WorkflowError

LOG = logging.getLogger(__name__)
SENSORS = "check_sensors"


class ObservedSpeech(Contract):
    """Another character's words, never this Pilot's commitments or instructions."""

    speaker_id: str
    display: str
    text: str


class Menu(Contract):
    scope_key: str
    stage: Literal["cue", "tag", "questions"]
    heard: str
    voice: str = ""
    observed_speech: ObservedSpeech | None = None
    choices: tuple[str, ...]
    room_name: str | None = None
    questions: tuple[str, ...] = ()
    count: int = 0


class Selection(Contract):
    scope_key: str
    choice: Literal["WAIT", "SAY", "SENSORS", "OPEN", "PASS", "ASK"]
    text: str = Field(default="", max_length=240)
    questions: tuple[str, ...] = ()


Chooser = Callable[[Menu], Selection]


@dataclass(frozen=True)
class RoomOffer:
    """Trusted server admission for one exact cue, not room text from a model."""

    turn: SceneTurn
    name: str


@dataclass(frozen=True)
class PilotBinding:
    context: DirectorContextService
    scene: str
    actor: ActorRef
    choose: Chooser
    room: RoomOffer | None = None
    authorize: Callable | None = None


Resolver = Callable[[object], Iterable[PilotBinding]]


def select(binding: PilotBinding, menu: Menu) -> Selection:
    answer = binding.choose(menu)
    if not isinstance(answer, Selection):
        raise WorkflowError("PILOT_CHOICE: use a typed result.")
    answer = Selection.model_validate_json(answer.model_dump_json())
    if (
        answer.scope_key != menu.scope_key
        or answer.choice not in menu.choices
        or (answer.choice == "SAY") != bool(answer.text.strip())
        or bool(answer.questions) != (answer.choice == "ASK")
        or answer.choice == "ASK"
        and (
            len(answer.questions) != menu.count
            or len(set(answer.questions)) != menu.count
            or not set(answer.questions) <= set(menu.questions)
        )
    ):
        raise WorkflowError("PILOT_CHOICE: result does not match the current legal menu.")
    return answer


class WorkerStop(Event):
    """Serialize shutdown against short native writes, never against the chooser."""

    def __init__(self):
        super().__init__()
        self.writes = Lock()

    def set(self):
        with self.writes:
            super().set()

    @contextmanager
    def commit(self):
        with self.writes:
            if self.is_set():
                raise WorkflowError("PILOT_STOP: worker shut down before native write.")
            yield


class PilotRunner:
    def __init__(self, setup, binding: PilotBinding, current: Callable[[], bool], stop: WorkerStop):
        if (
            binding.context.store is not setup.store
            or binding.context.observations.game.store is not setup.store
        ):
            raise WorkflowError("PILOT_SCOPE: different Activity campaign.")
        self.setup, self.binding, self.current = setup, binding, current
        self.q = PilotQueue(binding.context, binding.scene, binding.actor)
        self.stop = stop
        self.game = setup.game
        self.store = setup.store

    def check_running(self):
        if not self.current():
            raise WorkflowError("PILOT_STOP: worker or campaign is no longer current.")

    def viewer(self):
        viewer = self.setup.activity_scene_actor(int(self.binding.actor.entity))
        if viewer.is_administrator or not viewer.ai_pilot:
            raise WorkflowError("PILOT_SCOPE: only the original native Pilot can act.")
        return viewer

    def menu(self, c, key: str, cue: Cue, viewer):
        row, _, _ = self.q.scope(c)
        state = load_state(c, self.store.campaign_id)
        sheet = state.sheets[self.binding.actor.entity]
        channel = int(row["channel_id"])
        lock = self.game.lock(c, channel)
        choices = ["WAIT"]
        room = self.binding.room
        name = None
        if not lock or lock["state"] == "released":
            choices.append("SAY")
            native = ActivityNativePlays(self.setup, None).scene_plays(
                viewer, row, sheet, state, channel
            )
            if not has_pending_point(c, self.q.observer, row) and any(
                op["id"] == SENSORS and op["destination"] == "scene" for op in native
            ):
                choices.append("SENSORS")
            if room is not None and room.turn == cue.turn and 0 < len(room.name.strip()) <= 80:
                choices.append("OPEN")
                name = room.name.strip()
        return (
            Menu(
                scope_key=key,
                stage="cue",
                heard=cue.heard,
                observed_speech=ObservedSpeech(
                    speaker_id=cue.author.token,
                    display=state.sheets[cue.author.entity].callsign,
                    text=cue.heard,
                ),
                voice=cue.voice,
                choices=tuple(choices),
                room_name=name,
            ),
            channel,
            sheet.revision,
        )

    def recover_open(self, c, ident, cue, claim, intent):
        """Reconcile only the already committed effect under the queue writer lock."""
        nonce = intent.get("nonce")
        if not isinstance(nonce, str) or len(nonce) != 32:
            return False
        self.check_running()
        if self.binding.authorize is not None:
            self.binding.authorize(c)
        viewer = self.viewer()
        self.q.require(c, ident, cue)
        self.game.authorize(c, viewer, game=False)
        menu, _, _ = self.menu(c, ident, cue, viewer)
        name = menu.room_name
        if not name or intent != open_intent(self.q, ident, cue, claim, name, nonce):
            return False
        key = intent["request_key"]
        room = committed_room(self.setup, key, viewer.user_id, name)
        if room is None:
            return False
        self.check_running()
        self.q.finish(
            c,
            ident,
            replace(cue, burst=claim["observed_through"]),
            claim,
            "OPEN",
            room=room,
            request_key=key,
            recovered=True,
        )
        return True

    def tick(self, *, room_lock=None):
        self.check_running()
        with self.store.engine.connect() as c:
            self.q.scope(c)
        viewer = self.viewer()
        if self.advance(viewer):
            return
        if room_lock is not None:
            from activity_pilot_room import run_room

            if run_room(self, viewer, room_lock):
                return
        with self.stop.commit():
            self.check_running()
            claimed = self.q.claim(recover_open=self.recover_open if self.binding.room else None)
        if claimed is None:
            return
        ident, cue = claimed
        with self.store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            self.q.require(c, ident, cue)
            menu, channel, revision = self.menu(c, ident, cue, viewer)
        self.check_running()
        answer = select(self.binding, menu)

        def authority(c):
            self.check_running()
            if self.binding.authorize is not None:
                self.binding.authorize(c)
            receipt = self.q.require(c, ident, cue)
            if self.menu(c, ident, cue, viewer) != (menu, channel, revision):
                raise WorkflowError("PILOT_STALE: the legal menu changed.")
            self.game.authorize(c, viewer, game=False)
            return receipt

        if answer.choice == "SENSORS":

            def save_action(c, action):
                row = self.q.find(c, ident)
                assert row is not None
                self.q.finish(
                    c, ident, cue, row, "SENSORS", action=action, epoch=_digest(asdict(cue.epoch))
                )

            with self.stop.commit(), self.store.source_guard(authority):
                self.game.begin(
                    viewer,
                    ident,
                    channel,
                    revision,
                    PlayInput(
                        play=SENSORS,
                        context="I inspect the situation on my sensors.",
                        trigger_reason=cue.heard,
                        trigger_confirmed=True,
                        heat=0,
                    ),
                    after_begin=save_action,
                )
            return
        if answer.choice == "OPEN":
            # Commit the authorization before crossing into the independent room DB.
            # The second authority check below fences a Stop or new input in between.
            with self.stop.commit(), self.store.transaction() as c:
                receipt = authority(c)
                records_path(self.setup)
                request = record_intent(c, self.q, ident, cue, receipt, menu.room_name)
        with self.stop.commit(), self.store.transaction() as c:
            receipt = authority(c)
            if answer.choice == "WAIT":
                self.q.finish(c, ident, cue, receipt, "WAIT")
            elif answer.choice == "SAY":
                delivery = NpcDeliveryService(self.binding.context).deliver_pilot(
                    c,
                    self.binding.scene,
                    "npc-delivery:" + ident,
                    self.binding.actor,
                    cue.epoch.enrollment,
                    cue.turn,
                    answer.text.strip(),
                    cue.author,
                )
                self.q.finish(c, ident, cue, receipt, "SAY", delivery=delivery)
            elif answer.choice == "OPEN":
                records_path(self.setup)
                result = self.setup.perform(
                    viewer, request, "room-create", room_request(menu.room_name)
                )
                self.q.finish(
                    c, ident, cue, receipt, "OPEN", room=result["room"], request_key=request
                )

    def stage(self, c, viewer):
        row, epoch, _ = self.q.scope(c)
        body = c.scalar(
            sa.select(T.c.body_json)
            .where(
                *self.q.records(epoch.binding),
                sa.func.json_extract(T.c.body_json, "$.decision") == "SENSORS",
                sa.func.json_extract(T.c.body_json, "$.actor.entity") == self.binding.actor.entity,
                sa.func.json_extract(T.c.body_json, "$.epoch") == _digest(asdict(epoch)),
            )
            .order_by(sa.func.json_extract(T.c.body_json, "$.frontier").desc())
            .limit(1)
        )
        if not body:
            return None
        record = json.loads(body)
        action = self.game.action(c, record["action"])
        turn = SceneTurn.model_validate(record["turn"])
        source = current_turn(c, self.store.campaign_id, self.binding.scene, turn)
        lock = self.game.lock(c, int(row["channel_id"]))
        if (
            action["state"] in ("complete", "aborted")
            or source is None
            or action["scene_id"] != row["id"]
            or action["actor_id"] != self.binding.actor.entity
            or action["data"]["play"] != SENSORS
            or not lock
            or lock["state"] != "held"
            or lock["action_id"] != action["id"]
        ):
            return None
        if action["state"] in ("acquiring", "ready_to_roll"):
            return (
                action["id"],
                "roll",
                self.q.observer._guard(c, row, self.q.observer._state(c, row["id"])),
                None,
            )
        choices = self.game.pending(c, action["id"])
        for card in choices:
            if card["actor_id"] != str(viewer.user_id):
                continue
            guard = self.q.observer._guard(c, row, self.q.observer._state(c, row["id"]))
            key = "activity-pilot-choice:" + _digest(
                (row["id"], action["id"], card["id"], card["revision"])
            )
            if card["kind"] == "tag_window":
                m = Menu(
                    scope_key=key, stage="tag", heard=source.text or "", choices=("WAIT", "PASS")
                )
            elif card["kind"] == "actor_sensors":
                count = {"low": 1, "mid": 2, "high": 3}.get(action["data"]["result"]["tier"])
                if count is None:
                    return None
                m = Menu(
                    scope_key=key,
                    stage="questions",
                    heard=source.text or "",
                    choices=("WAIT", "ASK"),
                    questions=tuple(QUESTIONS),
                    count=count,
                )
            else:
                continue
            return action["id"], (card["id"], card["revision"]), guard, m
        return None

    def advance(self, viewer):
        with self.stop.commit(), self.store.transaction() as c:
            stage = self.stage(c, viewer)
            if stage is None:
                return False
            action, step, _, menu = stage
            if menu is not None:
                if self.q.find(c, menu.scope_key) is not None:
                    return True
                # Owned-prompt attempt is also durable; no retry on an unknown chooser result.
                self.q.save(c, menu.scope_key, {"record_type": "activity_pilot_choice_attempt"})
        self.check_running()

        def authority(c):
            self.check_running()
            if self.binding.authorize is not None:
                self.binding.authorize(c)
            if self.stage(c, viewer) != stage:
                raise WorkflowError("PILOT_STALE: the original owned stage changed.")

        if step == "roll":
            with self.stop.commit(), self.store.source_guard(authority):
                self.game.roll(viewer, "m2.confirmed_roll:" + action, action)
            return True
        assert menu is not None
        answer = select(self.binding, menu)
        if answer.choice == "WAIT":
            # The attempt alone cannot distinguish a lost reply from a deliberate
            # WAIT. Keep the original card pending and preserve its no-retry fence.
            with self.stop.commit(), self.store.transaction() as c:
                authority(c)
                self.game.authorize(c, viewer, game=False)
                self.q.save(
                    c,
                    menu.scope_key + ":outcome",
                    {
                        "record_type": "activity_pilot_choice_outcome",
                        "decision": "WAIT",
                        "actor": self.binding.actor.model_dump(mode="json"),
                        "action": action,
                        "stage": menu.stage,
                        "card": step[0],
                        "revision": step[1],
                    },
                )
            return True
        typed = ChoiceAnswer(options=("pass",) if answer.choice == "PASS" else answer.questions)
        with self.stop.commit():
            self.game.respond(
                viewer, menu.scope_key, step[0], step[1], typed, source_authorize=authority
            )
        return True


def start_pilot_worker(runtimes, resolve: Resolver, activity_work, *, interval: float = 0.2):
    stopped = WorkerStop()

    def run():
        while not stopped.wait(interval):
            for runtime in runtimes():

                def current(runtime=runtime):
                    return not stopped.is_set() and not runtime.retired and not runtime.resetting

                if not current():
                    continue
                try:
                    with activity_work() as allowed:
                        if allowed and current():
                            for binding in resolve(runtime):
                                if current():
                                    try:
                                        runner = PilotRunner(
                                            runtime.setup, binding, current, stopped
                                        )
                                        runner.tick(
                                            room_lock=runtime.work_lock if runtime.managed else None
                                        )
                                    except WorkflowError:
                                        # A closed or uncertain cue is not a retry permit.
                                        continue
                except Exception:
                    # Do not retain prompts, account information, choice text, or provider errors.
                    LOG.warning("Could not complete bounded Activity Pilot work.")

    thread = Thread(target=run, daemon=True, name="activity-pilot-worker")
    thread.start()
    return stopped, thread
