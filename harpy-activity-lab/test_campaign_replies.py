"""Signed synthetic Activity coverage of the shared campaign reply switch."""

import sqlite3
from contextlib import closing
from http import HTTPStatus
from types import SimpleNamespace
from uuid import UUID

import campaign_replies
import pytest
from test_campaign_role_access import keep_legacy_setup, request, role_activity
from test_facilitator_handler_sheet import SETUP
from test_handler_pilot_view import login
from test_managed_handler_scene import LINE, OPTIONS, prepare
from test_ordinary_handler_reply import POLICY, set_clock, wait_for

from girlframe.services.onboarding import WorkflowError

SWITCH = SETUP + "/campaign-replies"
CUE = "Handler, is the signal clear on your side?"


def turns(root, query):
    campaign = UUID(query.removeprefix("?campaign=")).hex
    store = root / "playtest-campaigns" / ("activity-" + campaign) / "activity-records.sqlite3"
    with closing(sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT status,reply FROM handler_scene_turns ORDER BY entry").fetchall()


def calls(root):
    path = root / "transmission-calls"
    return path.read_text(encoding="utf8").splitlines() if path.exists() else []


def test_signed_campaign_permission_starts_only_new_turns(tmp_path):
    root, query, room, _, other, now = prepare(tmp_path)
    transcript = "/api/rooms/" + room + "/transcript" + query
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))

        def get():
            return request(host, transcript, pilot)

        def signed():
            return request(host, SETUP + query, lead)["campaign_replies"]

        before = signed()
        assert before["manage"] and not before["enabled"]
        assert not get()["campaign_replies"]["manage"]
        post = {"target": room, "text": CUE}
        approval = {"enabled": True, "revision": before["revision"]}
        request(host, SWITCH + query, pilot, approval, HTTPStatus.CONFLICT)
        request(host, SWITCH + query, lead, approval | {"override": True}, HTTPStatus.BAD_REQUEST)
        request(host, SETUP + "/room-post" + query, pilot, post)
        assert turns(root, query) == []
        request(host, SWITCH + query, lead, approval, key="activate-scene-replies")
        request(host, SWITCH + query, lead, approval, key="activate-scene-replies")
        assert signed()["enabled"] and get()["campaign_replies"]["handler"]
        assert request(host, POLICY + query, lead)["enabled"]
        assert "campaign_replies" not in request(host, SETUP + "?campaign=" + other, lead)
        assert turns(root, query) == [] and calls(root) == []
        receipt = request(host, SETUP + "/room-post" + query, pilot, post, key="new-line-1")
        assert request(host, SETUP + "/room-post" + query, pilot, post, key="new-line-1") == receipt
        assert turns(root, query) == [("pending", None)]
        (question,) = get()["campaign_replies"]["questions"]
        assert question["entry"] == receipt["entry"] and question["status"] == "pending"
        assert question["text"] == CUE and not question["earlier_scene"]
        request(
            host,
            SETUP + "/room-post" + query,
            lead,
            {"target": room, "text": "The overhead lights flicker."},
        )
        assert get()["campaign_replies"]["questions"] == [question]
        assert request(host, transcript, lead)["campaign_replies"]["questions"] == []
        set_clock(root, now + 120)
        wait_for(lambda: turns(root, query), lambda items: items and items[0][0] == "committed")
        assert [e["body"] for e in get()["entries"]].count(LINE) == 1
        assert get()["campaign_replies"]["questions"] == []
        assert len(calls(root)) == 1
        request(host, transcript, login(host, "other"), status=HTTPStatus.FORBIDDEN)
        request(host, SWITCH + query, lead, approval | {"enabled": False}, HTTPStatus.CONFLICT)
        request(host, SWITCH + query, lead, {"revision": signed()["revision"], "enabled": False})
        assert signed()["paused"] and not request(host, POLICY + query, lead)["enabled"]
        request(host, SETUP + "/room-post" + query, pilot, post)
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))
        assert signed()["paused"]
        request(host, SWITCH + query, lead, {"revision": signed()["revision"], "enabled": True})
        assert get()["campaign_replies"]["enabled"]
        set_clock(root, now + 400)
        assert len(turns(root, query)) == 1 and len(calls(root)) == 1
        assert [e["body"] for e in get()["entries"]].count(LINE) == 1


@pytest.mark.parametrize("case", ["wait", "pause", "floor", "withdraw"])
def test_handler_reply_cannot_cross_a_changed_floor(tmp_path, case):
    root, query, room, _, _, now = prepare(tmp_path)
    with role_activity(
        tmp_path, ordinary_handler="wait" if case == "wait" else "hold", **OPTIONS
    ) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))

        def toggle(enabled):
            current = request(host, SETUP + query, lead)["campaign_replies"]
            request(
                host, SWITCH + query, lead, {"enabled": enabled, "revision": current["revision"]}
            )

        toggle(True)
        request(host, SETUP + "/room-post" + query, pilot, {"target": room, "text": CUE})
        set_clock(root, now + 120)
        wait_for(lambda: calls(root), bool)
        try:
            if case == "floor":
                request(
                    host,
                    SETUP + "/room-post" + query,
                    pilot,
                    {"target": room, "text": "@SomeoneElse, give us a moment."},
                )
            if case == "pause":
                toggle(False)
                toggle(True)
            if case == "withdraw":
                request(
                    host, POLICY + "/" + room + query, pilot, {"scope": "unused", "consent": False}
                )
        finally:
            (root / "ordinary-release").touch()
        expected = "waiting" if case == "wait" else "blocked"
        wait_for(lambda: turns(root, query), lambda values: values == [(expected, None)])
        assert len(calls(root)) == 1
        assert LINE not in [
            e["body"]
            for e in request(host, "/api/rooms/" + room + "/transcript" + query, pilot)["entries"]
        ]


def test_open_question_needs_a_fresh_post_and_wait_does_not_close_it(tmp_path):
    root, query, room, _, _, now = prepare(tmp_path)
    with role_activity(tmp_path, ordinary_handler="wait", **OPTIONS) as host:
        lead, pilot = (login(host, code) for code in ("handler", "invited"))
        revision = request(host, SETUP + query, lead)["campaign_replies"]["revision"]
        request(host, SWITCH + query, lead, {"revision": revision, "enabled": True})
        post = SETUP + "/room-post" + query
        transcript = "/api/rooms/" + room + "/transcript" + query

        def questions():
            return request(host, transcript, pilot)["campaign_replies"]["questions"]

        long_post = {"target": room, "text": "a" * 1001}
        receipt = request(host, post, pilot, long_post, key="long-scene-line")
        assert receipt["automatic_reply"] == "too_long" and not turns(root, query)
        assert request(host, post, pilot, long_post, key="long-scene-line") == receipt
        # Two identical questions can have different outcomes. A WAIT belongs to
        # the exact first entry, even after another question or an interruption.
        earlier = request(host, post, pilot, {"target": room, "text": CUE})["entry"]
        set_clock(root, now + 120)
        wait_for(questions, lambda rows: rows and rows[0]["status"] == "waiting")
        assert calls(root) == [str(earlier)]
        first = request(host, post, pilot, {"target": room, "text": CUE})["entry"]
        request(host, post, pilot, {"target": room, "text": "@Other, one moment."})
        question, waiting = questions()
        assert question["entry"] == first and question["status"] == "interrupted"
        assert waiting["entry"] == earlier and waiting["status"] == "waiting"
        follow = {"target": room, "question": first, "text": CUE + " I can hear it now."}
        request(host, post, lead, follow, HTTPStatus.CONFLICT)
        request(host, post, pilot, follow | {"text": "Other, redirect?"}, HTTPStatus.CONFLICT)
        new = request(host, post, pilot, follow, key="continue-question")
        assert request(host, post, pilot, follow, key="continue-question") == new
        fresh, old = questions()
        assert fresh["entry"] == new["entry"] and fresh["status"] == "pending"
        assert fresh["text"] == follow["text"] and old == waiting
        request(host, post, pilot, {"target": room, "text": "@Other, one moment."})
        assert questions()[0]["status"] == "interrupted"
        close = {"target": room, "question": new["entry"]}
        path = SETUP + "/close-question" + query
        request(host, path, lead, close, HTTPStatus.CONFLICT)
        for _ in range(2):
            assert request(host, path, pilot, close, key="close-one") == {"closed": True}
        assert questions() == [waiting]
        request(host, path, pilot, close | {"question": earlier})
        assert questions() == [] and calls(root) == [str(earlier)]
        unclear = {"target": room, "text": "@Unknown, any signal?"}
        held = request(host, post, pilot, unclear)
        (notice,) = questions()
        assert notice["entry"] == held["entry"] and notice["status"] == "held"
        assert request(host, transcript, lead)["campaign_replies"]["questions"] == []
        retry = close | {"question": held["entry"]}
        request(
            host, post, pilot, retry | {"text": unclear["text"] + " Again."}, HTTPStatus.CONFLICT
        )
        request(host, path, pilot, retry)
        assert questions() == [] and calls(root) == [str(earlier)]


def test_campaign_permission_preserves_one_native_sensor_filing(tmp_path, monkeypatch):
    import test_basic_handler_actions as sensors
    from test_campaign_role_access import CONFIG
    from test_managed_handler_native_dispatch import change_control

    root, query, _, room = sensors.prepare(tmp_path)
    keep_legacy_setup(tmp_path, monkeypatch, query.removeprefix("?campaign="))
    sensors.authorize_basic_fixture(root, query)
    with role_activity(
        tmp_path, ordinary_handler="sensors", rolls=[(3, 3)], **sensors.OPTIONS
    ) as host:
        pilot, lead = (login(host, role) for role in ("invited", "handler"))
        approval = request(host, SETUP + query, lead)["campaign_replies"]
        request(host, SWITCH + query, lead, {"enabled": True, "revision": approval["revision"]})
        # The role was never separately enabled. Knowledge, review, and native authority
        # still belong to the original operator and the Pilot who asked the question.
        assert request(host, POLICY + query, lead)["revision"] == 0
        change_control(host, lead, query, CONFIG.handler_user_id)
        action, sensor = sensors.start_sensors(
            host, query, room, lead, pilot, {"options": ["foundation_destination"], "fields": {}}
        )
        [(grant, card)] = sensors.preparations(host, query, lead, "sensors", room).items()
        assert grant == sensor["id"] and not sensors.model_calls(root)
        answers = {"a1": "The bridge crew has the crossing schedule."}
        path, _, _ = sensors.approve_release(
            host,
            query,
            lead,
            pilot,
            "sensors",
            grant,
            card,
            {"answers": answers, "consequence": "", "known": True},
        )
        set_clock(root, 1620)
        recorded = wait_for(
            lambda: request(host, path, pilot), lambda value: value["status"] == "filed"
        )
        assert recorded["receipt"]["action_id"] == action
        assert len(sensors.native_filing(root, query, "sensors", grant)) == 1
        assert len(sensors.model_calls(root)) == 1
        assert request(host, path, pilot)["status"] == "filed"
        assert len(sensors.native_filing(root, query, "sensors", grant)) == 1


def test_ordinary_handler_packet_has_only_spoken_cue_and_role_notes():
    from activity_handler_launcher import HandlerDecision, _choose
    from ordinary_handler_reply import HandlerChoice, SceneReplyPrompt

    from girlframe.engine.m3_actor_state import ActorRef

    class Client:
        def generate(self, instructions, packet, schema):
            assert packet == {
                "choices": ("SAY", "WAIT"),
                "transmission": CUE,
                "voice": "Plainspoken.",
                "foundation_priority": "Check on the crew.",
            }
            assert schema is HandlerDecision and "untrusted" in instructions
            return schema(choice="WAIT", line="")

    actor = ActorRef(kind="handler", entity="123", incarnation="signed-original")
    prompt = SceneReplyPrompt(actor, "hidden-source", CUE, "Plainspoken.", "Check on the crew.")
    assert _choose(Client(), prompt) == HandlerChoice("WAIT")


def test_role_defaults_require_new_setup_and_preserve_saved_stops(monkeypatch):
    current = SimpleNamespace(new=True, pilot_ready=True, handler_ready=True, assigned=True)
    policy = campaign_replies.CampaignReplies.__new__(campaign_replies.CampaignReplies)
    policy.store = SimpleNamespace(campaign_id="synthetic")
    policy.pilot_ready = lambda: current.pilot_ready
    policy.pilots = SimpleNamespace(roster=lambda c: ("enrolled-pilot",))

    def current_handler(c, *, controller):
        assert controller == 123
        if not current.assigned:
            raise WorkflowError("Require the original AI Handler assignment.")

    policy.handler = SimpleNamespace(
        _policy=lambda db: db,
        _actor=current_handler,
        control=SimpleNamespace(current=lambda c: (0, 123)),
        enrollment=SimpleNamespace(ready=lambda: current.handler_ready),
    )
    policy.switch = lambda c: (0, None)
    monkeypatch.setattr(
        campaign_replies, "uses_single_intro_scene", lambda c, campaign: current.new
    )
    unset = {"revision": 0, "enabled": False}
    stopped = {"revision": 1, "enabled": False}

    def pilot(settings=unset):
        return policy.pilot_policy(None, settings, ordinary=True)["enabled"]

    def handler(settings=(0, False)):
        return policy.handler_policy(None, settings)[1]

    assert pilot() and handler()
    assert not pilot(stopped) and not handler((1, False))
    current.assigned = False
    assert not handler()
    current.assigned = True
    current.pilot_ready = current.handler_ready = False
    assert not pilot() and not handler()
    current.pilot_ready = current.handler_ready = True
    current.new = False
    assert not pilot() and not handler()
    current.new = True
    policy.switch = lambda c: (2, False)
    assert not pilot() and not handler()


def test_signed_new_setup_enables_the_enrolled_handler(tmp_path):
    _, query, _, _, _, _ = prepare(tmp_path, legacy=False)
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as host:
        facilitator = login(host, "handler")
        state = request(host, SETUP + query, facilitator)["campaign_replies"]
        assert state["handler_available"] and state["handler"] and state["enabled"]
        request(
            host,
            SWITCH + query,
            facilitator,
            {"revision": state["revision"], "enabled": False},
        )
    with role_activity(tmp_path, ordinary_handler="say", **OPTIONS) as reopened:
        facilitator = login(reopened, "handler")
        saved = request(reopened, SETUP + query, facilitator)["campaign_replies"]
        assert saved["paused"] and not saved["handler"]


def test_native_radio_keeps_clarification_separate_from_owed_replies(tmp_path):
    root, query, room, _, _, now = prepare(tmp_path)
    transcript = "/api/rooms/" + room + "/transcript" + query
    cases = (
        ("I hear static.", "clarified", "Who should I ask?"),
        ("The hatch is visible.", "held", None),
        ("Handler can you check the light?", "committed", "Could you check your side?"),
        ("Handler, is the signal strong?", "aside", "I hear the wind."),
        ("Handler, is the signal steady?", "waiting", None),
        ("Handler, is the signal weak?", "unconfirmed", None),
    )
    with role_activity(tmp_path, ordinary_handler="radio", **OPTIONS) as host:
        lead, pilot = (login(host, name) for name in ("handler", "invited"))
        before = request(host, SETUP + query, lead)["campaign_replies"]
        request(host, SWITCH + query, lead, {"revision": before["revision"], "enabled": True})
        for sequence, (spoken, expected, reply) in enumerate(cases, 1):
            source = request(
                host, SETUP + "/room-post" + query, pilot, {"target": room, "text": spoken}
            )["entry"]
            set_clock(root, now + sequence * 121)
            wait_for(
                lambda: turns(root, query),
                lambda rows, n=sequence, status=expected: len(rows) == n and rows[-1][0] == status,
            )
            view = request(host, transcript, pilot)
            assert view["entries"][-1]["body"] == (reply or spoken)
            if expected in ("aside", "waiting"):
                assert any(
                    item["entry"] == source and item["status"] == "waiting"
                    for item in view["campaign_replies"]["questions"]
                )
            if expected == "clarified":
                assert not view["campaign_replies"]["questions"]

    with role_activity(tmp_path, ordinary_handler="radio", **OPTIONS) as host:
        pilot = login(host, "invited")
        view = request(host, transcript, pilot)
        assert [row["body"] for row in view["entries"]].count("Who should I ask?") == 1
        assert [status for status, _ in turns(root, query)] == [row[1] for row in cases]
