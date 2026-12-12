"""Opt-in Chrome smoke test. Run pytest on this file with HARPY_ACTIVITY_TEST_CHROME set.

Uses the lab's playwright-core (or HARPY_ACTIVITY_TEST_PLAYWRIGHT). Each browser context
uses a fixed synthetic viewer. The AI choice is scripted and the transport is in memory.
"""

import json
import os
import subprocess
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from p2_scene import P2Scene
from test_activity_pilot_worker import await_effect, enrolled, finished, mount, reply
from test_ledger import OTHER, PLAYER
from test_ledger import ledger as ledger

from girlframe.database import tables as t
from girlframe.services.activity_human_floor import ANSWERED
from girlframe.services.director_session import DirectorSessionService
from girlframe.services.onboarding import WorkflowError


def browser_requests(child):
    """Bridge fetch from two isolated browser contexts without opening a listener."""
    for line in child.stdout:
        seat, path, key, data = json.loads(line)
        viewer = {"sender": OTHER, "owner": PLAYER}[seat]
        response = {}
        yield viewer, path, key, data, response
        child.stdin.write(json.dumps([response.get("status", 200), response["body"]]) + "\n")
        child.stdin.flush()
    assert child.wait(timeout=10) == 0


def test_reviewed_point_composer(ledger, monkeypatch):
    scene = enrolled(ledger)
    adapter = P2Scene(DirectorSessionService(scene.context))
    browser = Path(__file__).with_name("verify-soft-turns.cjs")
    asked = None
    refused = None
    stale = False
    with ExitStack() as stack:
        child = stack.enter_context(
            subprocess.Popen(
                ["node", str(browser), os.environ["HARPY_ACTIVITY_TEST_CHROME"]],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
        )
        stack.callback(child.kill)
        for viewer, path, key, data, response in browser_requests(child):
            if path == "/api/activity/review-scenes":
                response["body"] = adapter.trial_scenes(viewer)
                continue
            route = path.rsplit("/", 1)[-1]
            assert path == f"/api/director/{scene.scene}/{route}"
            if route in ("status", "timeline"):
                response["body"] = adapter.read(viewer, scene.scene, route)
                continue

            assert route == "input" and key
            if data.get("point_answer") and not refused:
                assert viewer == PLAYER and data["covers_turn"] == asked
                with pytest.raises(WorkflowError, match="PEER_TURN|HUMAN_DECISION_OWNER"):
                    adapter.write(OTHER, str(uuid4()), scene.scene, route, data)
            try:
                response["body"] = adapter.write(viewer, key, scene.scene, route, data)
            except WorkflowError as error:
                assert refused and "PEER_TURN_UNAVAILABLE" in str(error)
                stale = True
                response.update(status=409, body={"error": str(error)})
                continue

            saved = response["body"]["input"]
            if data.get("reserve_point_for") and not asked:
                asked = {"source_id": saved["source_id"], "revision": saved["source_revision"]}
                scene.idle()
                mount(
                    monkeypatch,
                    scene,
                    lambda *_: await_effect(lambda: len(finished(scene, "SAY")) == 1),
                    lambda menu: reply(menu, "SAY", text="I can keep the log."),
                )
            if data.get("point_answer"):
                assert data["point_answer"] == "refuse"
                refused = saved["source_id"]
                cold = scene.reopened()
                stack.callback(cold.store.engine.dispose)
                adapter = P2Scene(DirectorSessionService(cold.context))
            if data["fictional_channel"] == "private":
                assert stale
                cold.context.observations.set_consent(
                    PLAYER, str(uuid4()), scene.scene, 1, consent=False
                )

        assert asked and refused and stale
        with cold.store.engine.connect() as c:
            (raw,) = c.scalars(
                sa.select(t.events.c.payload_json).where(t.events.c.kind == ANSWERED)
            )
        answer = json.loads(raw)
        assert answer["answer"] == "refuse"
        assert answer["turn"] == asked
        assert answer["reply"]["source_id"] == refused
