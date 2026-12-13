"""Opt-in offline browser rehearsal for the actual ordinary Activity composer."""

import json
import os
import subprocess
from pathlib import Path

from test_activity_pilot_room import POST, cues, host
from test_activity_pilot_worker import await_effect, enrolled, reply
from test_ledger import ledger as ledger


def test_browser_room_post(ledger, monkeypatch):
    scene = enrolled(ledger)
    calls = []

    def choose(menu):
        calls.append(menu)
        return reply(menu, "SAY", text="I can check the time.")

    def check(request, ticks):
        browser = Path(__file__).with_name("verify-pilot-room.cjs")
        with subprocess.Popen(
            ["node", str(browser)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=os.environ,
        ) as child:
            try:
                for line in child.stdout:
                    path, body, key = json.loads(line)
                    assert path in (POST, "/api/player-setup", "/api/rooms/relay/transcript")
                    response = request(path, body, key=key)
                    if path == POST:
                        assert key and cues(scene) == [("pending", None)]
                        scene.idle()
                        await_effect(lambda: cues(scene)[0][0] == "SAY")
                    child.stdin.write(json.dumps(response) + "\n")
                    child.stdin.flush()
                assert child.wait(timeout=10) == 0
            finally:
                child.kill()
        assert len(calls) == 1

    host(monkeypatch, scene, choose, check)
