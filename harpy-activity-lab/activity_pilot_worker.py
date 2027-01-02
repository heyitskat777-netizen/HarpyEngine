"""Default-off Activity Pilot dispatcher. No model or network transport lives here."""

import json
import logging
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from threading import Event, Lock, Thread
from typing import Any, Literal

import sqlalchemy as sa
from activity_pilot_battle import (
    battle_answer,
    battle_context,
    battle_menu,
    native_action,
    native_turn,
)
from activity_pilot_forms import (
    battlefield_owned_form,
    flirt_prompt,
    only_tag_pass,
    owned_form,
    project,
    response,
)
from activity_pilot_open import (
    committed_room,
    open_intent,
    record_intent,
    records_path,
    room_request,
)
from activity_pilot_period import period_answer, period_offer
from ai_native_plays import ActivityNativePlays
from battlefield_frame_work import available_heat
from mockingbird_play import PERSON, person_start
from oldgen_play import OLDGEN_ADVICE
from pydantic import Field
from scene_plays import BENEATH, DIVE, FOLLOW_THROUGH, OFF_DUTY_PLAYS, REJECT_TAG
from scene_questions import reply_matches
from snoop_play import SNOOP

from girlframe.ai.addressee import personal_follow_up
from girlframe.ai.contracts import RP_TEXT, Contract
from girlframe.ai.director import KnowledgeReference
from girlframe.ai.observation import Observation, SceneTurn, SpeakerAnchor
from girlframe.ai.pilot_initiative import pilot_lenses
from girlframe.ai.pilot_voice import sheet_voice
from girlframe.ai.scene_recall import earlier_replies
from girlframe.database import tables as t
from girlframe.engine import m3_oldgen
from girlframe.engine.m2 import QUESTIONS, ChoiceAnswer, PlayInput, sensor_question_text
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.services.activity_dialogue import current_turn
from girlframe.services.activity_human_floor import has_pending_point
from girlframe.services.activity_pilot_queue import BACKGROUND_SOURCE, Cue, PilotQueue, T
from girlframe.services.director_context import DirectorContextService
from girlframe.services.director_initiative import DirectorInitiative
from girlframe.services.director_npc_delivery import NpcDeliveryService
from girlframe.services.director_observation import _digest
from girlframe.services.m2_state import load_state
from girlframe.services.m3_beneath import authorize as authorize_beneath
from girlframe.services.m3_oldgen import _access as authorize_advice
from girlframe.services.m3_oldgen import prove_advice
from girlframe.services.onboarding import WorkflowError

LOG = logging.getLogger(__name__)
SENSORS = "check_sensors"
STARTS = {"SENSORS": SENSORS, "KEEP": "keep_your_head", "ENGAGE": "engage", "FLIRT": "flirt"}
ORDINARY_STARTS = {
    "BENEATH": BENEATH,
    "DIVE": DIVE,
    "DEFEAT": "defeat",
    "FOLLOW_THROUGH": FOLLOW_THROUGH,
    "REJECT_TAG": REJECT_TAG,
    "OFF_DUTY": OFF_DUTY_PLAYS[0],
    "VOID_OBSERVE": OFF_DUTY_PLAYS[1],
    "CONVERSE": PERSON,
    "ADVISE": OLDGEN_ADVICE,
}
HEAT_STARTS = ("SENSORS", "KEEP", "ENGAGE", "FLIRT", "BENEATH", "DIVE", "ADVISE")
DECLARATIONS = ("KEEP", "ENGAGE", "FLIRT", *ORDINARY_STARTS)
ACTIONS = STARTS | ORDINARY_STARTS
Choice = Literal[
    "WAIT",
    "SAY",
    "SENSORS",
    "OPEN",
    "PASS",
    "ASK",
    "KEEP",
    "ENGAGE",
    "FLIRT",
    "ANSWER",
    "BENEATH",
    "DIVE",
    "DEFEAT",
    "FOLLOW_THROUGH",
    "REJECT_TAG",
    "OFF_DUTY",
    "VOID_OBSERVE",
    "CONVERSE",
    "ADVISE",
    "ATTACK",
    "END_TURN",
]
FormField = tuple[str, str, int, int, bool, tuple[str, ...]]
FormValue = str | tuple[str, ...]
RECEIVE = "receive_orders"
REFUSE = "disobey_orders"


class ObservedSpeech(Contract):
    """Another character's words, never this Pilot's commitments or instructions."""

    speaker_id: str
    display: str
    text: str


class Menu(Contract):
    scope_key: str
    stage: Literal["cue", "tag", "questions", "owned"]
    heard: str
    voice: str = ""
    portrayal: dict[str, str] = Field(default_factory=dict)
    observed_speech: ObservedSpeech | None = None
    # Transient cast projection for local selection and freshness checks only.
    reply_to: SpeakerAnchor | None = Field(default=None, exclude=True)
    witnessed: tuple[KnowledgeReference, ...] = Field(default=(), exclude=True)
    situation: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    choices: tuple[str, ...]
    room_name: str | None = None
    background: bool = False
    questions: tuple[str, ...] = ()
    count: int = 0
    play: str | None = None
    fields: tuple[FormField, ...] = ()
    heat_options: tuple[int, ...] = ()
    options: tuple[str, ...] = ()


class Selection(Contract):
    scope_key: str
    choice: Choice
    recipient: Literal["speaker"] | None = None
    text: str = Field(default="", max_length=RP_TEXT)
    questions: tuple[str, ...] = ()
    values: dict[str, FormValue] = Field(default_factory=dict, max_length=12)
    heat: int | None = None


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
    basic_plays: bool = False
    chooser_ready: Callable[[], bool] = lambda: True
    background: Callable[[sa.Connection, dict[str, Any], Observation], bool] | None = None
    floor: Callable[[], AbstractContextManager[object]] = nullcontext
    room_head: Callable[[], str | None] | None = None
    battlefield: Any = None
    authorize: Callable | None = None


Resolver = Callable[[object], Iterable[PilotBinding]]


def select(binding: PilotBinding, menu: Menu) -> Selection:
    # A forced silent turn has no creative choice. Keep the usual scope, validation,
    # reauthorization and durable WAIT receipt, including the original frontier.
    answer = (
        Selection(scope_key=menu.scope_key, choice="WAIT")
        if menu.choices == ("WAIT",) and binding.authorize is None
        else binding.choose(menu)
    )
    if not isinstance(answer, Selection):
        raise WorkflowError("PILOT_CHOICE: use a typed result.")
    answer = Selection.model_validate_json(answer.model_dump_json())
    if answer.choice == "WAIT" and answer.text:
        raise WorkflowError("PILOT_WAIT_TEXT: WAIT requires an empty line.")
    can_spend = answer.choice in HEAT_STARTS or (
        answer.choice == "ANSWER" and menu.play == REFUSE and bool(menu.heat_options)
    )
    if (
        answer.scope_key != menu.scope_key
        or (answer.choice != "SAY" and len(answer.text) > 240)
        or answer.choice not in menu.choices
        or answer.recipient is not None
        and (
            answer.choice != "SAY"
            or menu.stage != "cue"
            or menu.reply_to is None
            or menu.reply_to.listener_id != binding.actor.token
            or menu.reply_to.speaker_id == binding.actor.token
            or "?" not in answer.text
        )
        or (answer.choice in ("SAY", "ATTACK", *DECLARATIONS)) != bool(answer.text.strip())
        or (answer.choice not in ("ANSWER", "ATTACK") and bool(answer.values))
        or (answer.heat is not None and not can_spend)
        or (can_spend and (answer.heat or 0) not in menu.heat_options)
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
        self.q = PilotQueue(
            binding.context,
            binding.scene,
            binding.actor,
            background=binding.background,
            source_filter=self.battle_source if binding.battlefield else None,
        )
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

    def battle_source(self, c, row, source):
        receipt = self.q.find(c, "battle-cue:" + source.source_id)
        if receipt is None or receipt["actor"] != self.binding.actor.token:
            return False
        _, epoch, _ = self.q.scope(c)
        return receipt["epoch"] == _digest(asdict(epoch)) and receipt["turn"] == native_turn(
            self.binding.battlefield,
            c,
            row,
            load_state(c, self.store.campaign_id),
            self.binding.actor,
        )

    def order_offer(self, c, row, lock, cue, viewer):
        if (
            not self.binding.basic_plays
            or not lock
            or lock["state"] != "held"
            or has_pending_point(c, self.q.observer, row)
        ):
            return None
        action = self.game.action(c, lock["action_id"])
        data = action["data"]
        if (
            data["play"] != RECEIVE
            or action["scene_id"] != row["id"]
            or action["actor_id"] != self.binding.actor.entity
            or data.get("order_text") != cue.heard
        ):
            return None
        orders = t.m2["m2_orders"]
        filed = c.execute(
            sa.select(orders.c.issuer_id, orders.c.body_json).where(
                orders.c.campaign_id == self.store.campaign_id,
                orders.c.id == data["order_id"],
                orders.c.target_id == self.binding.actor.entity,
                orders.c.channel_id == str(row["channel_id"]),
                orders.c.state == "awaiting_response",
            )
        ).first()
        # The author must have deliberately sent the same ordinary order as a consented cue.
        if (
            not filed
            or filed.issuer_id != cue.author.entity
            or json.loads(filed.body_json) != {"text": cue.heard}
        ):
            return None
        for card in self.game.pending(c, action["id"]):
            if card["actor_id"] == str(viewer.user_id) and card["kind"] == "order_response":
                form = owned_form(self.game, viewer, card, RECEIVE)
                if form:
                    return action["id"], card["id"], card["revision"], form
        return None

    def _situation(self, c, row, epoch, source, *, asking=False):
        """Rebuild for the authorized seat on each menu AND its commit check."""
        actor, scene = self.binding.actor, self.binding.scene
        initiative = DirectorInitiative(self.binding.context)
        dossier = initiative.dossiers._role_packet(c, scene, actor, activity_pilot=True)
        # ASK can only return IDs. A free-text turn must be safe for the cast.
        audience = {actor.token} if asking else set(dict(epoch.cast))
        if actor.token not in audience:
            raise WorkflowError("PILOT_STALE: the cast changed.")
        refs = [
            ref for ref in self.binding.context._current(c, scene) if audience <= set(ref.known_by)
        ]
        # Never pass source metadata, private audience lists or outside links
        # to the chooser. Only ordinary free-text cues may use these excerpts.
        visible = {ref.id for ref in refs}
        witnessed = (
            ()
            if asking
            else tuple(
                ref.model_copy(
                    update={
                        "known_by": (),
                        "reported_by": None,
                        "origin_reference": None,
                        "origin_scene": None,
                        "source_id": "",
                        "dependencies": tuple(k for k in ref.dependencies if k in visible),
                        "relations": tuple(
                            link for link in ref.relations if link.reference_id in visible
                        ),
                    }
                )
                for ref in refs
            )
        )
        shared = {key for ref in refs for key in (ref.id, ref.origin_reference) if key}
        view = {}
        for ref in reversed(refs):
            if ref.topic in ("objective", "completion", "scope") and ref.source_id.startswith(
                "mission:"
            ):
                view.setdefault(ref.topic, ref.text)
            elif ref.classification in ("approved_outcome", "established_world"):
                view.setdefault(ref.classification, ref.text)
            elif ref.classification == "reported_claim" and ref.reported_by:
                view.setdefault("reported_claim", ref.text)
        if memory := dossier.state:
            for name in (
                "terms",
                "relationships",
                "continuity",
                "pressures",
                "promises",
                "obligations",
            ):
                for entry in reversed(getattr(memory, name)):
                    if getattr(entry, "subject", None) not in (None, source.actor):
                        continue
                    if not set(entry.knowledge_refs) <= shared:
                        continue
                    if (plan := getattr(entry, "pressure", None)) and plan.status != "open":
                        continue
                    label = f"{entry.term}: " if name == "terms" else ""
                    view[name] = label + entry.text
                    break
        actors = self.q.knowledge._actor_views(c, row)
        names = {a.ref: a.label for a in actors}
        for line in initiative._recent_comms(c, row, actors):
            if (
                line.sequence < source.sequence
                and line.text
                and line.actor in names
                and line.source_id.startswith(BACKGROUND_SOURCE)
                == source.source_id.startswith(BACKGROUND_SOURCE)
            ):
                view["previous_comms"] = f"{names[line.actor]}: {line.text}"
                break

        # Retain complete excerpts. Leave room for the actual owned decision.
        remaining = 1800
        for name, text in list(view.items()):
            if not asking and name in ("objective", "completion", "scope", "terms"):
                continue
            if len(text) > remaining:
                del view[name]
            else:
                remaining -= len(text)

        # Only the original Pilot may inspect a scan. Free-text turns see
        # topics alone. Even a second Pilot in the same room needs disclosure.
        body = T.c.body_json
        previous = c.scalar(
            sa.select(sa.func.json_extract(body, "$.action"))
            .where(
                *self.q.records(epoch.binding),
                sa.func.json_extract(body, "$.epoch") == _digest(asdict(epoch)),
                sa.func.json_extract(body, "$.actor.entity") == actor.entity,
                sa.func.json_extract(body, "$.decision") == "SENSORS",
                sa.func.json_extract(body, "$.frontier") < source.sequence,
            )
            .order_by(sa.func.json_extract(body, "$.frontier").desc())
            .limit(1)
        )
        if previous:
            try:
                _, _, action, _, _, owner = self.q.observer._prove_committed_play(
                    c, scene, previous
                )
            except WorkflowError:
                return view, witnessed
            if owner == actor and action["data"]["play"] == SENSORS:
                result = action["data"]["result"]
                for i, question in enumerate(result["questions"], 1):
                    text = sensor_question_text(question)
                    if asking:
                        text += " — " + result["answers"][f"a{i}"]
                    view[f"last_scan_{i}"] = text
        return view, witnessed

    def menu(self, c, key: str, cue: Cue, viewer):
        row, _, enrolled = self.q.scope(c)
        state = load_state(c, self.store.campaign_id)
        sheet = state.sheets[self.binding.actor.entity]
        channel = int(row["channel_id"])
        lock = self.game.lock(c, channel)
        if arena := self.binding.battlefield:
            options, can_end = battle_menu(arena, c, row, state, viewer, self.binding.actor)
            offered = (
                ("WAIT",) + (("ATTACK",) if options else ()) + (("END_TURN",) if can_end else ())
            )
            return (
                Menu(
                    scope_key=key,
                    stage="cue",
                    heard=cue.heard,
                    voice=cue.voice,
                    choices=offered,
                    options=tuple(f"{i + 1}. {opt.label}" for i, opt in enumerate(options)),
                ),
                channel,
                sheet.revision,
                None,
                options,
            )
        order = self.order_offer(c, row, lock, cue, viewer)
        if order:
            return (
                Menu(
                    scope_key=key,
                    stage="owned",
                    heard=cue.heard,
                    choices=("WAIT", "ANSWER"),
                    play=RECEIVE,
                    fields=project(order[3]),
                ),
                channel,
                sheet.revision,
                order,
                {},
            )
        traits = enrolled.profile.pilot_portrayal
        # The separate BETA owner exchange is approved only for attributed speech.
        # Preserve its original projection and decision key.
        situation, portrayal, witnessed = {}, {}, ()
        reply_to = None
        if self.binding.authorize is None:
            source = current_turn(c, self.store.campaign_id, self.binding.scene, cue.turn)
            if source is None:
                raise WorkflowError("PILOT_STALE: the original cue changed.")
            if (
                source.actor == cue.author
                and source.text == cue.heard
                and source.audience_ids == tuple(sorted(str(uid) for uid in row["participants"]))
            ):
                reply_to = SpeakerAnchor(
                    turn=cue.turn,
                    speaker_id=source.actor.token,
                    listener_id=self.binding.actor.token,
                )
            situation, witnessed = self._situation(c, row, cue.epoch, source)
            portrayal = {
                "callsign": sheet.callsign,
                "speaker": state.sheets[cue.author.entity].callsign,
            }
            if traits:
                if style := sheet_voice(traits):
                    portrayal["writing_style"] = style
                for name in ("archetype", "goal", "initiative", "pressure"):
                    if value := getattr(traits, name):
                        portrayal["archetype_name" if name == "archetype" else name] = value
        inferred = False
        if self.binding.background:
            # Native registration is authoritative for this worker. Use only its
            # approved portrayal and the actor's own shared, source-proved words.
            speaker = state.sheets[cue.author.entity]
            if speaker.character_id != cue.author.incarnation:
                raise WorkflowError("PILOT_STALE: the original speaker changed.")
            lenses = pilot_lenses(traits, girl=sheet.girl, frame=sheet.frame)
            for label, value in lenses.model_dump(exclude_none=True).items():
                if value and value != cue.voice and value not in portrayal.values():
                    portrayal[label] = value
            actor = self.binding.actor
            shared = [
                ref.text
                for ref in self.binding.context._current(c, self.binding.scene)
                if ref.reported_by == actor
                and ref.source_id.startswith("npc-delivery:activity-pilot:")
                and actor.token in ref.known_by
                and cue.author.token in ref.known_by
            ]
            if shared:
                prior = earlier_replies(cue.heard, shared[:-1], latest=shared[-1], limit=1)
                if len(prior) > 1:
                    portrayal["earlier_reply_to_speaker"] = prior[0]
                portrayal["last_reply_to_speaker"] = prior[-1]
            inferred = bool((self.q.find(c, cue.turn.source_id) or {}).get("inferred"))
        choices = ["WAIT"]
        heat = ()
        room = self.binding.room
        name = None
        starts = {}
        if not lock or lock["state"] == "released":
            choices.append("SAY")
            if inferred:
                return (
                    Menu(
                        scope_key=key,
                        stage="cue",
                        heard=cue.heard,
                        voice=cue.voice,
                        choices=tuple(choices),
                        portrayal=portrayal,
                        situation=situation,
                        witnessed=witnessed,
                        background=True,
                        reply_to=reply_to,
                    ),
                    channel,
                    sheet.revision,
                    None,
                    {},
                )
            native = ActivityNativePlays(self.setup, None).scene_plays(
                viewer, row, sheet, state, channel, with_starts=self.binding.background is not None
            )
            if not has_pending_point(c, self.q.observer, row):
                available = {op["id"]: op for op in native if op["destination"] == "scene"}
                if SENSORS in available or self.binding.basic_plays:
                    heat = tuple(available_heat(sheet))
                if SENSORS in available and heat:
                    choices.append("SENSORS")
                if self.binding.basic_plays:
                    # With M3 Plays active, Engage requires an explicit Battlefield opponent.
                    # An ordinary room cue cannot supply one.
                    approval = self.store.policy.m3_approval
                    if approval is not None and "plays" in approval.subsystems:
                        available.pop("engage", None)
                    choices.extend(
                        choice
                        for choice in ("KEEP", "ENGAGE", "FLIRT")
                        if heat
                        and STARTS[choice] in available
                        and (
                            choice != "FLIRT"
                            or (
                                cue.author.kind == "pilot"
                                and cue.author.entity in state.sheets
                                and int(cue.author.entity) in row["participants"]
                                and cue.author != self.binding.actor
                            )
                        )
                    )
                    if self.binding.background is not None:
                        for choice, play in ORDINARY_STARTS.items():
                            start = available.get(play, {}).get("start")
                            if start is None or (choice in HEAT_STARTS and not heat):
                                continue
                            targets = start["targets"]
                            if play == PERSON:
                                if cue.author.token not in targets:
                                    continue
                                target = [cue.author.token]
                            elif play == OLDGEN_ADVICE:
                                target = start["advice_targets"].get(cue.author.token)
                                if target is None:
                                    continue
                            elif play == BENEATH:
                                if cue.author.kind != "pilot" or cue.author.entity not in targets:
                                    continue
                                try:
                                    authorize_beneath(self.game, c, viewer)
                                except WorkflowError:
                                    continue
                                target = cue.author.entity
                            elif play == FOLLOW_THROUGH:
                                owned = {
                                    item.id
                                    for item in state.obligations
                                    if str(item.target) == cue.author.entity
                                }
                                eligible = [identity for identity in targets if identity in owned]
                                if len(eligible) != 1:
                                    continue
                                target = eligible[0]
                            elif play in ("defeat", REJECT_TAG):
                                if len(targets) != 1:
                                    continue
                                target = targets[0]
                            else:
                                target = None
                            starts[choice] = (target, start["period"])
                            choices.append(choice)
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
                )
                if cue.author.kind == "pilot" and cue.author.entity in state.sheets
                else None,
                voice=cue.voice,
                background=self.binding.background is not None,
                reply_to=reply_to,
                portrayal=portrayal,
                situation=situation,
                witnessed=witnessed,
                choices=tuple(choices),
                room_name=name,
                heat_options=heat if any(choice in HEAT_STARTS for choice in choices) else (),
            ),
            channel,
            sheet.revision,
            None,
            starts,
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
        menu = self.menu(c, ident, cue, viewer)[0]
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
        if self.advance(viewer) or not self.binding.chooser_ready():
            return
        if room_lock is not None and self.binding.background is None:
            from activity_pilot_room import run_room

            if run_room(self, viewer, room_lock):
                return
        with self.binding.floor():
            with self.stop.commit():
                self.check_running()
                claimed = self.q.claim(
                    recover_open=self.recover_open if self.binding.room else None
                )
            if claimed is None:
                return
            ident, cue = claimed
            with self.store.engine.connect() as c:
                c.exec_driver_sql("BEGIN")
                self.q.require(c, ident, cue)
                menu, channel, revision, order, starts = self.menu(c, ident, cue, viewer)
        self.check_running()
        answer = select(self.binding, menu)

        def authority(c):
            self.check_running()
            if self.binding.authorize is not None:
                self.binding.authorize(c)
            receipt = self.q.require(c, ident, cue)
            if self.menu(c, ident, cue, viewer) != (menu, channel, revision, order, starts):
                raise WorkflowError("PILOT_STALE: the legal menu changed.")
            self.game.authorize(c, viewer, game=False)
            return receipt

        if order and answer.choice == "ANSWER":
            action_id, card_id, card_revision, form = order

            def order_authority(c):
                receipt = authority(c)
                self.q.finish(
                    c,
                    ident,
                    cue,
                    receipt,
                    "RECEIVE",
                    action=action_id,
                    epoch=_digest(asdict(cue.epoch)),
                )

            with self.binding.floor(), self.stop.commit():
                self.game.respond(
                    viewer,
                    ident,
                    card_id,
                    card_revision,
                    response(form, answer.values),
                    source_authorize=order_authority,
                )
            return

        if answer.choice == "END_TURN":
            arena = self.binding.battlefield
            with self.store.engine.connect() as c:
                game_revision = load_state(c, self.store.campaign_id).revision

            def end(c):
                receipt = authority(c)
                self.q.finish(c, ident, cue, receipt, "END_TURN")

            with self.stop.commit(), self.store.source_guard(end):
                arena.perform(viewer, ident, "end-turn", {"revision": game_revision})
            return

        if answer.choice == "ATTACK":
            arena = self.binding.battlefield
            option = battle_answer(starts, answer.values)

            def declare(c):
                receipt = authority(c)
                self.q.finish(
                    c,
                    ident,
                    cue,
                    receipt,
                    "ATTACK",
                    command=ident,
                    turn_token=option.turn,
                    epoch=_digest(asdict(cue.epoch)),
                )

            with self.stop.commit(), self.store.source_guard(declare):
                arena.perform(
                    viewer,
                    ident,
                    option.prefix + "-declare",
                    option.body(answer.text.strip()),
                )
            return

        if answer.choice in ACTIONS:
            play = ACTIONS[answer.choice]

            def save_start(c, identity):
                row = self.q.find(c, ident)
                assert row is not None
                # The native Oldgen declaration can materialize the ordinary cast. Bind
                # its continuation to the resulting scope inside the same transaction.
                epoch = self.q.scope(c)[1] if play == OLDGEN_ADVICE else cue.epoch
                self.q.finish(
                    c,
                    ident,
                    cue,
                    row,
                    answer.choice,
                    **({"trigger": identity} if play == PERSON else {"action": identity}),
                    epoch=_digest(asdict(epoch)),
                )

            with self.binding.floor(), self.stop.commit(), self.store.source_guard(authority):
                if answer.choice in starts:
                    target, period = starts[answer.choice]
                    data = {
                        "play": play,
                        "target": target,
                        "context": answer.text.strip(),
                        "confirmed": True,
                        "character_revision": revision,
                    }
                    if play not in ("defeat", FOLLOW_THROUGH, PERSON, REJECT_TAG):
                        data["trigger_reason"] = answer.text.strip()
                    if answer.choice in HEAT_STARTS:
                        data["heat"] = answer.heat or 0
                    if period is not None:
                        data["period"] = period
                    self.setup.scene_plays.for_channel(channel).start_scene_play(
                        viewer, ident, data, after_begin=save_start, after_propose=save_start
                    )
                    return
                self.game.begin(
                    viewer,
                    ident,
                    channel,
                    revision,
                    PlayInput(
                        play=play,
                        context="I inspect the situation on my sensors."
                        if play == SENSORS
                        else answer.text.strip(),
                        trigger_reason=cue.heard if play == SENSORS else answer.text.strip(),
                        trigger_confirmed=True,
                        heat=answer.heat or 0,
                        target=int(cue.author.entity) if play == "flirt" else None,
                    ),
                    after_begin=save_start,
                )
            return
        if answer.choice == "OPEN":
            # Commit the authorization before crossing into the independent room DB.
            # The second authority check below fences a Stop or new input in between.
            with self.binding.floor(), self.stop.commit(), self.store.transaction() as c:
                receipt = authority(c)
                records_path(self.setup)
                request = record_intent(c, self.q, ident, cue, receipt, menu.room_name)
        with self.binding.floor(), self.stop.commit(), self.store.transaction() as c:
            receipt = authority(c)
            if answer.choice == "WAIT":
                self.q.finish(c, ident, cue, receipt, "WAIT")
            elif answer.choice == "SAY":
                if (self.binding.background or answer.recipient) and not reply_matches(
                    answer.text, load_state(c, self.store.campaign_id), cue.author.entity
                ):
                    # Keep the single native claim. Do not publish or try another actor.
                    raise WorkflowError("PILOT_RECIPIENT: reply is addressed to someone else.")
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
                # Keep the already-scoped delivery private. No new input or wake.
                details = {}
                if answer.recipient and menu.reply_to and personal_follow_up(answer.text):
                    details["reply_to"] = menu.reply_to.model_dump(mode="json")
                self.q.finish(c, ident, cue, receipt, "SAY", delivery=delivery, **details)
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
        if (
            self.binding.basic_plays
            and self.binding.background is not None
            and self.binding.battlefield is None
        ):
            if assigned := self.scene_assignment(c, viewer, row):
                return assigned
        body = c.scalar(
            sa.select(T.c.body_json)
            .where(
                *self.q.records(epoch.binding),
                sa.func.json_extract(T.c.body_json, "$.decision").in_(
                    (*ACTIONS, "RECEIVE", "ATTACK") if self.binding.basic_plays else ("SENSORS",)
                ),
                sa.func.json_extract(T.c.body_json, "$.actor.entity") == self.binding.actor.entity,
                sa.func.json_extract(T.c.body_json, "$.epoch") == _digest(asdict(epoch)),
            )
            .order_by(sa.func.json_extract(T.c.body_json, "$.frontier").desc())
            .limit(1)
        )
        if not body:
            return None
        record = json.loads(body)
        turn = SceneTurn.model_validate(record["turn"])
        source = current_turn(c, self.store.campaign_id, self.binding.scene, turn)
        if source is None:
            return None
        expected = ACTIONS.get(record["decision"])
        if expected == PERSON:
            step_key = record["trigger"] + ":activity-pilot-conversation"
            saved = self.q.find(c, step_key)
            if saved is None:
                channel = int(row["channel_id"])
                state = load_state(c, self.store.campaign_id)
                lock = self.game.lock(c, channel)
                if (
                    lock
                    and lock["state"] != "released"
                    or has_pending_point(c, self.q.observer, row)
                    or self.binding.room_head
                    and self.binding.room_head() != source.source_id
                ):
                    return None
                option = person_start(self.game, viewer, state, channel)
                trigger = next(
                    (item for item in option.get("sources", ()) if item["id"] == record["trigger"]),
                    None,
                )
                if trigger is None:
                    return None
                step = (
                    "person_start",
                    step_key,
                    channel,
                    state.sheets[self.binding.actor.entity].revision,
                    trigger["id"],
                    trigger["label"],
                )
                guard = self.q.observer._guard(c, row, self.q.observer._state(c, row["id"]))
                return trigger["id"], step, guard, None, ()
            action_id = saved["action"]
        elif record["decision"] == "ATTACK":
            arena = self.binding.battlefield
            state = load_state(c, self.store.campaign_id)
            turn_token = native_turn(arena, c, row, state, self.binding.actor)
            if turn_token is None or turn_token != record["turn_token"]:
                return None
            context = battle_context(c, self.store.campaign_id, state, record["command"])
            if context is None or context.declaration.actor != self.binding.actor:
                return None
            step_key = record["command"] + ":roll"
            saved = self.q.find(c, step_key)
            if saved is None:
                if context.state != "confirmed":
                    return None
                lock = self.game.lock(c, int(row["channel_id"]))
                if lock and lock["state"] != "released":
                    return None
                sheet = state.sheets[self.binding.actor.entity]
                prefix = "assault" if context.declaration.play == "all_out_assault" else "core"
                step = ("battle_start", step_key, prefix, context.id, sheet.revision, turn_token)
                return (
                    context.id,
                    step,
                    self.q.observer._guard(c, row, self.q.observer._state(c, row["id"])),
                    None,
                    (),
                )
            action_id = native_action(c, self.store.campaign_id, step_key)
            if action_id is None:
                return None
            expected = context.declaration.play
        else:
            action_id = record["action"]
        root = self.game.action(c, action_id)
        action = root
        if record["decision"] == "RECEIVE":
            expected = RECEIVE
            child = self.q.find(c, root["id"] + ":pilot-refusal")
            if child:
                action = self.game.action(c, child["action"])
                if action["parent_id"] != root["id"]:
                    return None
                expected = REFUSE
        lock = self.game.lock(c, int(row["channel_id"]))
        if action["state"] in ("complete", "aborted") and self.binding.basic_plays:
            return self.period_stage(c, viewer, row, epoch)
        if (
            action["state"] in ("complete", "aborted")
            or source is None
            or action["scene_id"] != row["id"]
            or action["actor_id"] != self.binding.actor.entity
            or action["data"]["play"] != expected
            or not lock
            or lock["state"] != "held"
            or lock["action_id"] != root["id"]
        ):
            return None
        if action["state"] in ("acquiring", "ready_to_roll"):
            return (
                action["id"],
                "roll",
                self.q.observer._guard(c, row, self.q.observer._state(c, row["id"])),
                None,
                (),
            )
        choices = self.game.pending(c, action["id"])
        if self.binding.room_head and (
            self.binding.room_head() != source.source_id
            or has_pending_point(c, self.q.observer, row)
        ):
            return None
        for card in choices:
            if card["actor_id"] != str(viewer.user_id):
                continue
            guard = self.q.observer._guard(c, row, self.q.observer._state(c, row["id"]))
            key = "activity-pilot-choice:" + _digest(
                (row["id"], action["id"], card["id"], card["revision"])
            )
            form = ()
            if card["kind"] == "order_disobey" and expected == RECEIVE:
                form = owned_form(self.game, viewer, card, RECEIVE)
                m = Menu(
                    scope_key=key,
                    stage="owned",
                    heard="",
                    choices=("WAIT", "ANSWER"),
                    play=REFUSE,
                    fields=project(form),
                    heat_options=tuple(
                        available_heat(
                            load_state(c, self.store.campaign_id).sheets[self.binding.actor.entity]
                        )
                    ),
                )
                step = ("refuse", action["data"]["order_id"], card["revision"])
                return action["id"], step, guard, m, form
            if card["kind"] == "tag_window":
                if self.binding.basic_plays and only_tag_pass(self.game, viewer, card):
                    step = ("pass_tag", card["id"], card["revision"], key)
                    return action["id"], step, guard, None, ()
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
                    situation=self._situation(c, row, epoch, source, asking=True)[0],
                    heard=source.text or "",
                    choices=("WAIT", "ASK"),
                    questions=tuple(QUESTIONS),
                    count=count,
                )
            elif self.binding.basic_plays:
                play = action["data"]["play"]
                heard = ""
                if card["kind"] == "target_flirt":
                    # Target answers require the independently scoped scene assignment below.
                    continue
                if card["kind"] == "actor_flirt_answer":
                    heard = flirt_prompt(
                        action, card["kind"], self.binding.actor, row["participants"]
                    )
                    if heard is None:
                        continue
                elif card["kind"] in ("beneath_select", "dive_select", "dive_effect"):
                    lines = self.q.knowledge.heard(
                        c, row["id"], source.source_id, self.binding.actor
                    )
                    if len(lines) != 1:
                        continue
                    heard = lines[0]
                form = (
                    battlefield_owned_form(self.game, viewer, card)
                    if self.binding.battlefield
                    else owned_form(self.game, viewer, card, play)
                )
                if not form:
                    continue
                m = Menu(
                    scope_key=key,
                    stage="owned",
                    heard=heard,
                    choices=("WAIT", "ANSWER"),
                    play=play,
                    fields=project(form),
                )
            else:
                continue
            return action["id"], (card["id"], card["revision"]), guard, m, form
        return None

    def scene_assignment(self, c, viewer, row):
        """Answer narrowly supported choices on another Pilot's original Play."""
        lock = self.game.lock(c, int(row["channel_id"]))
        if not lock or lock["state"] != "held" or has_pending_point(c, self.q.observer, row):
            return None
        root = self.game.action(c, lock["action_id"])
        policy = getattr(self.q.observer, "reply_policy", None)
        if policy is not None and not policy.new_play(c, row["id"], root["id"]):
            return None
        if root["scene_id"] != row["id"]:
            return None
        data = root["data"]
        play = data["play"]
        actor = self.binding.actor
        heard = ""
        if play == PERSON:
            kind = "mockingbird_person_tag"
        elif play == "flirt":
            kind = "target_flirt"
            heard = flirt_prompt(root, kind, actor, row["participants"])
            if heard is None:
                return None
        elif play == OLDGEN_ADVICE and not root["parent_id"]:
            oldgen = data["oldgen"]
            if (
                oldgen.get("princess_direction")
                or oldgen["target"] != actor.model_dump(mode="json")
                or oldgen["counterpart"] != viewer.user_id
            ):
                return None
            authorize_advice(self.game, c, viewer, m3_oldgen.ADVICE)
            if oldgen["phase"] == "listening":
                state = load_state(c, self.store.campaign_id)
                advice = prove_advice(self.game, c, state, root["id"])
                heard = m3_oldgen.get(state, advice.maxim).text
                kind = "oldgen_listen"
            else:
                # At Low the original recipient supplies a maxim about this advice.
                heard = data["prepared"]["context"]
                kind = "oldgen_low_maxim"
        elif play == SNOOP and not root["parent_id"]:
            snoop = data["snoop"]
            if (
                snoop["actor"] != actor.model_dump(mode="json")
                or snoop["actor_controller"] != viewer.user_id
            ):
                return None
            kind = "snoop_select"
        elif (
            play == FOLLOW_THROUGH
            and data.get("character_ids", {}).get(actor.entity) == actor.incarnation
        ):
            kind = "followthrough_confirm"
            state = load_state(c, self.store.campaign_id)
            obligation = next(
                (
                    item
                    for item in state.obligations
                    if item.id == data["obligation_id"]
                    and item.kind == FOLLOW_THROUGH
                    and item.state == "pending"
                    and item.target == viewer.user_id
                    and str(item.owner) == root["actor_id"]
                ),
                None,
            )
            if obligation is None:
                return None
            source = self.game.action(c, obligation.action)
            result = source["data"]["result"]
            if (
                source["state"] != "complete"
                or source["data"]["play"] != "flirt"
                or source["data"].get("character_ids", {}).get(actor.entity) != actor.incarnation
                or "intimacy" in (result.get("question"), result.get("return_question"))
            ):
                return None
            heard = (
                f"Original request: {obligation.details.get('wanted', '')}\n"
                f"Follow-through: {data['context']}"
            )
        else:
            return None
        for card in self.game.pending(c, root["id"]):
            if (
                card["state"] != "pending"
                or card["actor_id"] != str(viewer.user_id)
                or card["kind"] != kind
                or play == PERSON
                and json.loads(card["body_json"]).get("giver") != actor.model_dump(mode="json")
            ):
                continue
            form = owned_form(self.game, viewer, card, play)
            if not form:
                return None
            key = "activity-pilot-choice:" + _digest(
                (row["id"], root["id"], card["id"], card["revision"])
            )
            guard = self.q.observer._guard(c, row, self.q.observer._state(c, row["id"]))
            menu = Menu(
                scope_key=key,
                stage="owned",
                heard=heard,
                choices=("WAIT", "ANSWER"),
                play=play,
                fields=project(form),
            )
            return root["id"], (card["id"], card["revision"]), guard, menu, form
        return None

    def period_stage(self, c, viewer, row, epoch):
        raw = c.scalar(
            sa.select(T.c.body_json)
            .where(
                *self.q.records(epoch.binding),
                sa.func.json_extract(T.c.body_json, "$.decision").in_(("OFF_DUTY", "VOID_OBSERVE")),
                sa.func.json_extract(T.c.body_json, "$.actor.entity") == self.binding.actor.entity,
                sa.func.json_extract(T.c.body_json, "$.epoch") == _digest(asdict(epoch)),
            )
            .order_by(sa.func.json_extract(T.c.body_json, "$.frontier").desc())
            .limit(1)
        )
        if raw is None or has_pending_point(c, self.q.observer, row):
            return None
        record = json.loads(raw)
        turn = SceneTurn.model_validate(record["turn"])
        source = current_turn(c, self.store.campaign_id, self.binding.scene, turn)
        action = self.game.action(c, record["action"])
        if (
            source is None
            or action["actor_id"] != self.binding.actor.entity
            or action["scene_id"] != row["id"]
            or action["state"] != "complete"
        ):
            return None
        offer = period_offer(self.setup.off_duty, c, action, viewer, source.actor)
        if offer is None:
            return None
        tag, body, form = offer
        key = "activity-pilot-period:" + _digest(
            (row["id"], action["id"], body["period"], tag, body.get("work"))
        )
        menu = Menu(
            scope_key=key,
            stage="owned",
            heard="",
            play=tag,
            choices=("WAIT", "ANSWER"),
            fields=project(form),
        )
        guard = self.q.observer._guard(c, row, self.q.observer._state(c, row["id"]))
        return action["id"], ("period", tag, body), guard, menu, form

    def advance(self, viewer):
        with self.binding.floor(), self.stop.commit(), self.store.transaction() as c:
            stage = self.stage(c, viewer)
            if stage is None:
                return False
            action, step, _, menu, form = stage
            if menu is not None:
                if self.q.find(c, menu.scope_key) is not None or not self.binding.chooser_ready():
                    return step[0] != "period"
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
            with self.binding.floor(), self.stop.commit(), self.store.source_guard(authority):
                self.game.roll(viewer, "m2.confirmed_roll:" + action, action)
            return True
        if step[0] == "pass_tag":
            _, choice_id, revision, key = step
            with self.binding.floor(), self.stop.commit():
                self.game.respond(
                    viewer,
                    key,
                    choice_id,
                    revision,
                    ChoiceAnswer(options=("pass",)),
                    source_authorize=authority,
                )
            return True
        if step[0] == "battle_start":
            _, key, prefix, identity, revision, turn_token = step

            def begin(c):
                authority(c)
                self.q.save(c, key, {"record_type": "activity_pilot_battle_begin"})

            with self.stop.commit(), self.store.source_guard(begin):
                self.binding.battlefield.perform(
                    viewer,
                    key,
                    prefix + "-roll",
                    {"id": identity, "sheet_revision": revision, "turn": turn_token, "heat": 0},
                )
            return True
        if step[0] == "person_start":
            _, key, channel, revision, trigger, account = step

            def bind_roll(c, action_id):
                self.q.save(c, key, {"action": action_id})

            with self.binding.floor(), self.stop.commit(), self.store.source_guard(authority):
                self.setup.scene_plays.for_channel(channel).start_scene_play(
                    viewer,
                    key,
                    {
                        "play": PERSON,
                        "character_revision": revision,
                        "confirmed": True,
                        "target": trigger,
                        "context": account,
                        "heat": 0,
                    },
                    after_begin=bind_roll,
                )
            return True
        assert menu is not None
        answer = select(self.binding, menu)
        if answer.choice == "WAIT":
            # A verified pass is distinct from a lost answer. Neither resolves the card.
            with self.binding.floor(), self.stop.commit(), self.store.transaction() as c:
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
                        **(
                            {"card": step[0], "revision": step[1]}
                            if len(step) == 2 and isinstance(step[1], int)
                            else {}
                        ),
                    },
                )
            return True
        if step[0] == "period":
            _, operation, body = step
            payload = period_answer(operation, body, form, answer.values)
            with self.binding.floor(), self.stop.commit(), self.store.source_guard(authority):
                self.setup.off_duty.perform(viewer, menu.scope_key, payload)
            return True
        typed = (
            response(form, answer.values)
            if answer.choice == "ANSWER"
            else ChoiceAnswer(options=("pass",) if answer.choice == "PASS" else answer.questions)
        )
        if step[0] == "refuse":
            with self.store.engine.connect() as c:
                parent = self.game.action(c, action)
                revision = (
                    load_state(c, self.store.campaign_id).sheets[self.binding.actor.entity].revision
                )

            def confirm(c):
                authority(c)
                parent_now = self.game.action(c, action)
                if parent_now["revision"] != parent["revision"]:
                    raise WorkflowError("PILOT_STALE: the original order changed.")

            def bind_child(c, child_id):
                self.q.save(c, action + ":pilot-refusal", {"action": child_id})

            with self.binding.floor(), self.stop.commit(), self.store.source_guard(confirm):
                self.game.begin(
                    viewer,
                    menu.scope_key,
                    int(parent["channel_id"]),
                    revision,
                    PlayInput(
                        play=REFUSE,
                        context=typed.text,
                        trigger_confirmed=True,
                        heat=answer.heat or 0,
                        parent=action,
                        order_id=step[1],
                    ),
                    after_begin=bind_child,
                )
        else:
            with self.binding.floor(), self.stop.commit():
                self.game.respond(
                    viewer, menu.scope_key, step[0], step[1], typed, source_authorize=authority
                )
        return True


def start_pilot_worker(
    runtimes, resolve: Resolver, activity_work, *, interval: float = 0.2, ordinary_rooms=False
):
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
                                        # Existing Sol and battlefield workers own different cues.
                                        # The admitting route alone owns ordinary posts.
                                        runner.tick(
                                            room_lock=runtime.work_lock
                                            if ordinary_rooms and runtime.managed
                                            else None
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
