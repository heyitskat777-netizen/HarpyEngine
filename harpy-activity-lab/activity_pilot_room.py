"""Consent-bound, ordinary Activity dialogue. No Director input, polling of chat, or transport."""

import logging
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict

from activity_pilot_worker import Menu, ObservedSpeech, select
from activity_records import RELAY
from player_setup import SCENE

from girlframe.ai.conversation import RULES_IN_PROSE
from girlframe.engine.ai_pilot_intake import is_ai_pilot_id
from girlframe.engine.m3_janus import can_speak
from girlframe.services.activity_pilot_queue import PilotQueue
from girlframe.services.director_observation import _digest
from girlframe.services.m2_state import load_state
from girlframe.services.m3_sentinel import require_communication
from girlframe.services.onboarding import WorkflowError

LOG = logging.getLogger(__name__)


def _channel(setup, c, db, room):
    setup.records.require_open(db, room)
    if room == RELAY["id"]:
        if not setup.relay_reserved_for_introduction(c):
            return SCENE
    elif not setup.records._is_introduction(db, room):
        row = db.execute("SELECT channel FROM room_channels WHERE room = ?", (room,)).fetchone()
        if row:
            return row[0]
    raise WorkflowError("PILOT_ROOM: ordinary open scene required.")


def _opportunity(setup, q, c, db, room, key):
    """Rebuild the same source, listener and audience at admission, claim and commit."""
    if (
        not q.observer.reviewed_activity_trial
        or setup.records.path != setup.store.policy.sandbox / "activity-records.sqlite3"
    ):
        raise WorkflowError("PILOT_ROOM: current Activity policy required.")
    scene, epoch, enrolled = q.scope(c)
    channel = _channel(setup, c, db, room)
    game, store = setup.game, setup.store
    lock = game.lock(c, channel)
    if (
        int(scene["channel_id"]) != channel
        or game.scene(c, channel)["id"] != q.scene
        or (lock and lock["state"] != "released")
    ):
        raise WorkflowError("PILOT_ROOM: the scene changed or is busy.")
    people = set(scene["participants"])
    audience = people.copy()
    if room != RELAY["id"]:
        audience = {
            p for (p,) in db.execute("SELECT actor FROM participants WHERE room=?", (room,))
        }
        handler = setup.handler.user_id
        if setup.records._handler_access(db, room, handler):
            audience.add(handler)
        if not audience <= people or people - audience - {handler}:
            raise WorkflowError("PILOT_ROOM: room and scene participation disagree.")
    source = db.execute(
        """SELECT rowid, actor, author_character, callsign, body, created FROM dialogue
           WHERE room=? AND request_key=? AND portrayal_json IS NULL""",
        (room, key),
    ).fetchone()
    if not source or int(q.actor.entity) not in audience or source[1] not in audience:
        raise WorkflowError("PILOT_ROOM: original speaker and Pilot required.")
    _, owner, character, callsign, text, _ = source
    views = q.knowledge._actor_views(c, scene)
    pilots = {v.controller: v.ref for v in views if v.ref.kind == "pilot"}
    author = pilots.get(owner)
    canon = load_state(c, store.campaign_id)
    if (
        not author
        or is_ai_pilot_id(owner)
        or owner == store.policy.application_id
        or author.entity != str(owner)
        or author.incarnation != character
        or canon.sheets[str(owner)].callsign != callsign
        or pilots.get(int(q.actor.entity)) != q.actor
        or not audience <= {v.controller for v in views}
    ):
        raise WorkflowError("PILOT_ROOM: current original cast required.")
    listeners = tuple(v.ref for v in views if v.controller in audience and v.ref != q.actor)
    try:
        can_speak(canon, author)
        can_speak(canon, q.actor)
    except ValueError as error:
        raise WorkflowError("PILOT_ROOM: communication unavailable.") from error
    require_communication(c, store.campaign_id, canon, author, (q.actor,))
    require_communication(c, store.campaign_id, canon, q.actor, listeners)
    state = q.observer._state(c, q.scene)
    stamp = _digest(
        (
            store.campaign_id,
            q.scene,
            room,
            key,
            tuple(source),
            sorted(audience),
            asdict(epoch),
            q.actor.token,
            q.observer._guard(c, scene, state),
        )
    )
    menu = Menu(
        scope_key="activity-pilot-room:" + stamp,
        stage="cue",
        choices=("WAIT", "SAY"),
        voice=enrolled.profile.voice,
        heard=text,
        observed_speech=ObservedSpeech(speaker_id=author.token, display=callsign, text=text),
    )
    return stamp, menu, canon.sheets[q.actor.entity], max(120, state.policy.quiet_seconds)


def capture(runtime, resolve, db, viewer, room, key):
    """Only the authenticated human POST gets here, inside the dialogue transaction."""
    setup = runtime.setup
    store = setup.store
    if runtime.retired or runtime.resetting or viewer.ai_pilot or is_ai_pilot_id(viewer.user_id):
        return
    try:
        with store.engine.connect() as c:
            c.exec_driver_sql("BEGIN")
            setup.game.authorize(c, viewer, game=False)
            scene = setup.game.scene(c, _channel(setup, c, db, room))["id"]
            bindings = {
                b.actor: b
                for b in resolve(runtime)
                if b.scene == scene
                and b.context.store is store
                and b.context.observations.game.store is store
            }
            # The composer has no addressee. Never guess between different Pilots.
            if len(bindings) != 1:
                return
            (binding,) = bindings.values()
            q = PilotQueue(binding.context, scene, binding.actor)
            stamp, *_ = _opportunity(setup, q, c, db, room, key)
            db.execute(
                """INSERT INTO pilot_room_cues
                   (source, campaign, scene, room, pilot, stamp, accepted, state)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')""",
                (key, store.campaign_id, scene, room, q.actor.token, stamp, store.clock()),
            )
    except WorkflowError:
        return
    except Exception:
        # Optional assistance must not drop ordinary dialogue or log speech/provider details.
        LOG.warning("Could not admit an ordinary Activity Pilot cue.")


@contextmanager
def _write(runner, viewer, room_lock):
    # Keep native authority stable until the Activity commit. The engine DB is read only here.
    with room_lock, runner.stop.commit(), runner.store.transaction() as c:
        runner.check_running()
        if runner.binding.authorize is not None:
            runner.binding.authorize(c)
        runner.game.authorize(c, viewer, game=False)
        with closing(sqlite3.connect(runner.setup.records.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield c, db


def _latest(db, room):
    return db.execute(
        "SELECT request_key FROM dialogue WHERE room=? ORDER BY rowid DESC LIMIT 1", (room,)
    ).fetchone()


def run_room(runner, viewer, room_lock):
    """One FIFO attempt per post. No chooser retry after a crash or unknown result."""
    q = runner.q
    scope = (q.store.campaign_id, q.scene, q.actor.token)
    pending = """SELECT source, room, stamp FROM pilot_room_cues
                 WHERE campaign=? AND scene=? AND pilot=? AND state='pending'
                 ORDER BY rowid LIMIT 1"""
    with closing(sqlite3.connect(runner.setup.records.path)) as db:
        if not db.execute(pending, scope).fetchone():
            return False
    with _write(runner, viewer, room_lock) as (c, db):
        head = db.execute(pending, scope).fetchone()
        if not head:
            return False
        key, room, stamp = head
        last = _latest(db, room)
        newest = db.execute(
            """SELECT accepted FROM pilot_room_cues WHERE campaign=? AND scene=? AND pilot=?
               AND source=? AND room=? AND state='pending'""",
            (*scope, last[0] if last else None, room),
        ).fetchone()
        try:
            current, menu, _, quiet = _opportunity(runner.setup, q, c, db, room, key)
        except WorkflowError:
            current = None
        if current != stamp or not newest:
            db.execute("UPDATE pilot_room_cues SET state='held' WHERE source=?", (key,))
            return True
        if q.store.clock() < newest[0] + quiet:
            return False
        # A claimed source holds the entire observed burst until WAIT, SAY or newer input.
        # This also fences a second worker while the first chooser is outside the lock.
        if db.execute(
            """SELECT 1 FROM pilot_room_cues WHERE campaign=? AND scene=? AND room=?
               AND state='claimed' AND through=?""",
            (scope[0], scope[1], room, last[0]),
        ).fetchone():
            return True
        db.execute(
            "UPDATE pilot_room_cues SET state='claimed', through=? WHERE source=?", (last[0], key)
        )

    runner.check_running()
    answer = select(runner.binding, menu)
    with _write(runner, viewer, room_lock) as (c, db):
        current, now, sheet, _ = _opportunity(runner.setup, q, c, db, room, key)
        if (
            current != stamp
            or now != menu
            or last != _latest(db, room)
            or not db.execute(
                "SELECT 1 FROM pilot_room_cues WHERE source=? AND stamp=? AND state='claimed'",
                (key, stamp),
            ).fetchone()
        ):
            raise WorkflowError("PILOT_STALE: the ordinary room changed.")
        entry = None
        if answer.choice == "SAY":
            if RULES_IN_PROSE.search(answer.text):
                raise WorkflowError("PILOT_RULES_IN_DIALOGUE: use the native controls.")
            entry = runner.setup.records._append_dialogue(
                db,
                viewer.user_id,
                menu.scope_key,
                sheet.callsign,
                room,
                answer.text.strip(),
                sheet.character_id,
                connection=c,
            )["entry"]
            # A single initiative per quiet burst. WAIT leaves the next source eligible.
            db.execute(
                """UPDATE pilot_room_cues SET state='covered'
                   WHERE campaign=? AND scene=? AND room=? AND state='pending'""",
                (scope[0], scope[1], room),
            )
        db.execute(
            "UPDATE pilot_room_cues SET state=?, reply=? WHERE source=?",
            (answer.choice, entry, key),
        )
    return True
