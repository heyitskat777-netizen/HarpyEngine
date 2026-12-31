"""Match a committed native room to an authorized Pilot opening. Never create on recovery."""

import re
import secrets
import sqlite3
from contextlib import closing
from dataclasses import asdict

from girlframe.services.activity_pilot_queue import Cue, PilotQueue
from girlframe.services.director_observation import _digest
from girlframe.services.onboarding import WorkflowError


def room_request(name):
    return {"name": name, "recipients": [], "include_handler": False}


def open_intent(q: PilotQueue, ident: str, cue: Cue, claim, name: str, nonce: str):
    # The public selection scope alone proves neither OPEN nor the approved payload.
    # The claim includes the actor, source revision and original comms burst. Later
    # independent input must neither inherit this request nor spend its own burst.
    key = _digest(
        (
            "pilot-room-v1",
            nonce,
            q.store.campaign_id,
            q.scene,
            ident,
            claim,
            asdict(cue.epoch),
            cue.sequence,
            cue.direct,
            cue.author.model_dump(mode="json"),
            room_request(name),
        )
    )
    return {
        "record_type": "activity_pilot_open_intent",
        "nonce": nonce,
        "request_key": "pilot-room:" + key,
    }


def record_intent(c, q, ident, cue, claim, name):
    intent = open_intent(q, ident, cue, claim, name, secrets.token_hex(16))
    q.save(c, ident + ":open-intent", intent)
    return intent["request_key"]


def records_path(setup):
    expected = setup.store.policy.sandbox.resolve(strict=True) / "activity-records.sqlite3"
    if not setup.records or setup.records.path.resolve(strict=True) != expected:
        raise WorkflowError("PILOT_SCOPE: wrong native room store.")
    return expected


def committed_room(setup, request, owner, name):
    # Read a single native snapshot. Even an idempotent create would write a
    # new room when a receipt is missing, which is forbidden on this path.
    uri = records_path(setup).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        rows = db.execute(
            """SELECT id FROM rooms AS r
               WHERE request_key=? AND owner=? AND name=? AND location=''
                 AND EXISTS (SELECT 1 FROM participants WHERE room=r.id AND actor=r.owner)
                 AND NOT EXISTS (SELECT 1 FROM participants WHERE room=r.id AND actor<>r.owner)
                 AND NOT EXISTS (SELECT 1 FROM room_handlers WHERE room=r.id)
                 AND NOT EXISTS (SELECT 1 FROM scene_invites WHERE room=r.id)
                 AND NOT EXISTS (SELECT 1 FROM invitations WHERE room=r.id)
                 AND NOT EXISTS (SELECT 1 FROM introduction_rooms WHERE room=r.id)""",
            (request, owner, name),
        ).fetchmany(2)
    if len(rows) != 1 or not re.fullmatch("[0-9a-f]{16}", rows[0][0]):
        return None
    return rows[0][0]
