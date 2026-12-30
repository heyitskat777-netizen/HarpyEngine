"""Ordinary signed-in Activity requests exercise a private reply through fake Discord."""

import sqlite3
from contextlib import closing
from http import HTTPStatus
from threading import Event
from time import monotonic

import pytest
from ordinary_handler_reply import CONSENT_FIELD
from test_activity_scene_work import WORK, resolve, select_campaign
from test_campaign_role_access import CONFIG, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login

POLICY = "/api/activity/handler-activity"
ASK = WORK + "/ask"
TEXT = "The inspection hatch is still open."
QUESTION = "Can the Foundation log stay open?"
ANSWER = "Foundation gets the open hatch on record. Leave your sign-off pending."
OPTIONS = {"bot_handler": True, "session_zero_setup": True}


def log_calls(runtime):
    log = runtime / "ordinary-reply-calls"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def ledger(runtime):
    [store] = [
        path
        for path in (runtime / "playtest-campaigns").glob("activity-*/activity-records.sqlite3")
        if has_ledger(path)
    ]
    with closing(sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)) as db:
        return tuple(
            db.execute(
                "SELECT work_id, status, entry FROM ordinary_handler_replies ORDER BY work_id"
            )
        )


def has_ledger(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return (
            db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='ordinary_handler_replies'"
            ).fetchone()
            is not None
        )


def wait_for(read, predicate):
    deadline = monotonic() + 8
    event = Event()
    while not predicate(value := read()):
        if monotonic() > deadline:
            pytest.fail(f"The ordinary Handler fixture did not reach its expected state: {value!r}")
        event.wait(0.05)
    return value


def set_clock(runtime, now):
    target = runtime / "ordinary-clock"
    update = runtime / "ordinary-clock-next"
    update.write_text(str(now), encoding="utf-8")
    update.replace(target)


def enable_handler(host, query):
    owner = login(host, "handler")
    policy = request(host, POLICY + query, owner)
    assert policy["facilitator"]
    if not policy["enabled"]:
        request(host, POLICY + query, owner, {"revision": policy["revision"], "enabled": True})
    return owner


def prepare(tmp_path):
    with role_activity(tmp_path, **OPTIONS) as host:
        lead, pilot, query = select_campaign(host)
        campaigns = request(host, "/api/campaigns", lead)["campaigns"]
        neighboring = next(c["id"] for c in campaigns if c["id"] != query.split("=", 1)[1])
        room = request(
            host,
            SETUP + "/room-create" + query,
            pilot,
            {"name": "Inspection station", "location": "Hangar Deck", "include_handler": True},
        )["room"]
        source = request(
            host,
            SETUP + "/room-post" + query,
            pilot,
            {"target": room, "text": TEXT},
        )["entry"]
        question = {"room": room, "source": source, "cue": "question", "text": QUESTION}
        first = request(host, ASK + query, pilot, question, key="ordinary-human-question")
        assert first == request(host, ASK + query, pilot, question, key="ordinary-human-question")
        denial = request(
            host,
            ASK + query,
            pilot,
            question | {CONSENT_FIELD: True},
            HTTPStatus.CONFLICT,
            key="ordinary-disabled",
        )
        assert "Handler activity is unavailable" in denial["error"]
        rows = request(host, WORK + query, pilot)["items"]
        assert [(r["id"], r["status"]) for r in rows] == [(first["work"], "pending")]
    runtime = tmp_path / "role-runtime"
    set_clock(runtime, 1500)
    return runtime, query, neighboring, question, first["work"]


def test_first_explicit_handler_stop_persists_without_creating_any_reply(tmp_path):
    runtime, query, _, question, _ = prepare(tmp_path)
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        lead = login(host, "handler")
        policy = request(host, POLICY + query, lead)
        assert policy["revision"] == 0 and policy["enabled"]
        request(host, POLICY + query, lead, {"revision": 0, "enabled": False})
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        lead, pilot = (login(host, role) for role in ("handler", "invited"))
        policy = request(host, POLICY + query, lead)
        assert policy == {"revision": 1, "enabled": False, "facilitator": True}
        request(host, POLICY + query, lead, {"revision": 0, "enabled": True}, HTTPStatus.CONFLICT)
        request(host, ASK + query, pilot, question | {CONSENT_FIELD: True}, HTTPStatus.CONFLICT)
        assert not log_calls(runtime)


@pytest.mark.parametrize("choice", ["say", "wait"])
def test_ordinary_handler_consent_only_reaches_its_signed_in_pilot(tmp_path, choice):
    runtime, query, neighboring, question, manual = prepare(tmp_path)
    consented = question | {CONSENT_FIELD: True}
    with role_activity(tmp_path, ordinary_handler=choice, **OPTIONS) as host:
        enable_handler(host, query)
        pilot, other = (login(host, person) for person in ("invited", "other"))
        deny = request(
            host,
            ASK + f"?campaign={neighboring}",
            pilot,
            consented,
            HTTPStatus.CONFLICT,
            key="foreign-campaign",
        )
        assert "Handler activity is unavailable" in deny["error"]
        wrong = request(
            host,
            ASK + query,
            pilot,
            consented | {"source": question["source"] + 1},
            HTTPStatus.CONFLICT,
            key="forged-source",
        )
        assert "your own transmissions" in wrong["error"]
        assert ledger(runtime) == ()
        # Replaying the existing conventional request cannot create an AI consent record.
        request(
            host,
            ASK + query,
            pilot,
            consented,
            HTTPStatus.CONFLICT,
            key="ordinary-human-question",
        )
        asked = request(host, ASK + query, pilot, consented, key="explicit-private-consent")
        identity = asked["work"]
        assert request(host, ASK + query, pilot, consented, key="explicit-private-consent") == asked
        set_clock(runtime, 1619)
        assert ledger(runtime) == ((identity, "pending", None),) and log_calls(runtime) == []
        set_clock(runtime, 1620)
        expected = "committed" if choice == "say" else "waiting"
        [(work, status, entry)] = wait_for(
            lambda: ledger(runtime), lambda rows: bool(rows) and rows[0][1] == expected
        )
        assert (work, status) == (identity, expected)
        assert log_calls(runtime) == [identity]
        route = f"/api/communications/handler-{CONFIG.client_id}"
        receive = request(host, route + query, pilot)["entries"]
        if choice == "say":
            assert [(x["id"], x["body"], x["author_id"]) for x in receive] == [
                (entry, ANSWER, f"handler-{CONFIG.client_id}")
            ]
        else:
            assert entry is None and receive == []
        # Neither private dialogue nor a generated Handler line enters the scene transcript.
        transcript = f"/api/rooms/{question['room']}/transcript" + query
        assert [line["body"] for line in request(host, transcript, pilot)["entries"]] == [TEXT]
        request(host, SETUP + query, other)
        assert request(host, route + query, other)["entries"] == []
        items = {row["id"]: row["status"] for row in request(host, WORK + query, pilot)["items"]}
        assert items == {identity: ("filed" if choice == "say" else "pending"), manual: "pending"}
    with role_activity(tmp_path, ordinary_handler=choice, **OPTIONS) as host:
        pilot = login(host, "invited")
        assert request(host, ASK + query, pilot, consented, key="explicit-private-consent") == asked
        assert request(host, route + query, pilot)["entries"] == receive
        assert ledger(runtime) == ((identity, expected, entry),) and log_calls(runtime) == [
            identity
        ]


@pytest.mark.parametrize("interrupt", ["withdraw", "human_floor", "stop_resume"])
def test_after_claim_ordinary_handler_yields_to_existing_human_writes(tmp_path, interrupt):
    runtime, query, _, question, _ = prepare(tmp_path)
    with role_activity(tmp_path, ordinary_handler="hold", **OPTIONS) as host:
        enable_handler(host, query)
        pilot = login(host, "invited")
        item = request(
            host,
            ASK + query,
            pilot,
            question | {CONSENT_FIELD: True},
            key="interruptible-request",
        )["work"]
        set_clock(runtime, 1620)
        wait_for(lambda: log_calls(runtime), lambda calls: calls == [item])
        assert ledger(runtime) == ((item, "claimed", None),)
        if interrupt == "withdraw":
            result = request(
                host,
                WORK + "/resolve" + query,
                pilot,
                resolve(item, 0, {}, "withdraw"),
            )
            assert result["status"] == "closed"
        elif interrupt == "stop_resume":
            safety = "/api/activity/safety" + query
            for value in (True, False):
                revision = request(host, safety, pilot)["revision"]
                request(host, safety, pilot, {"pause": value, "revision": revision})
        else:
            request(
                host,
                SETUP + "/room-post" + query,
                pilot,
                {"target": question["room"], "text": "Hold the request. I'm speaking now."},
            )
        (runtime / "ordinary-release").touch()
        wait_for(lambda: ledger(runtime), lambda rows: rows == ((item, "blocked", None),))
        path = f"/api/communications/handler-{CONFIG.client_id}" + query
        assert request(host, path, pilot)["entries"] == []
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        pilot = login(host, "invited")
        assert request(host, path, pilot)["entries"] == []
        assert ledger(runtime) == ((item, "blocked", None),) and log_calls(runtime) == [item]


def test_handler_opt_in_cannot_be_reused_for_another_enrollment(tmp_path):
    runtime, query, _, _, _ = prepare(tmp_path)
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        owner = login(host, "handler")
        request(host, POLICY + query, owner, {"revision": 0, "enabled": True})
        assert request(host, POLICY + query, owner)["enabled"]
    with role_activity(tmp_path, ordinary_handler="wrong-enrollment", **OPTIONS) as host:
        owner = login(host, "handler")
        policy = request(host, POLICY + query, owner)
        assert policy == {"revision": 1, "enabled": False, "facilitator": True}
        request(
            host,
            POLICY + query,
            owner,
            {"revision": policy["revision"], "enabled": True},
            HTTPStatus.CONFLICT,
        )
    assert log_calls(runtime) == []


def test_unavailable_handler_holds_only_the_claimed_turn():
    from contextlib import nullcontext
    from threading import RLock
    from types import SimpleNamespace

    from ordinary_handler_reply import start_handler_activity_worker

    from girlframe.ai.model_transport import ModelTimeout

    pending = iter([("a", "first"), ("b", "second")])
    applied, called, done = [], [], Event()

    def choose(packet):
        called.append(packet)
        if packet == "first":
            raise ModelTimeout("Lost transport")
        return "WAIT"

    def apply(identity, packet, choice):
        applied.append((identity, packet, choice))
        done.set()

    active = SimpleNamespace(
        retired=False,
        resetting=False,
        work_lock=RLock(),
        deferred_plays={},
        ordinary_handler=SimpleNamespace(
            enrollment=SimpleNamespace(ready=lambda: True, choose=choose),
            claim=lambda: next(pending, None),
            apply=apply,
        ),
        shared_handler=SimpleNamespace(claim=lambda: None),
        scene_replies=None,
        handler_discovery=None,
        handler_observation=None,
        handler_flirt_brief=None,
    )
    stop, worker = start_handler_activity_worker(
        lambda: active, lambda: nullcontext(True), interval=0.01
    )
    try:
        assert done.wait(3)
        assert called == ["first", "second"]
        assert applied == [("b", "second", "WAIT")]
    finally:
        stop.set()
        worker.join(3)
