"""Three offline CLI scenarios with disposable unit processes."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from zipfile import ZipFile

import channel as c
from activity_maintenance import CampaignStorage
from activity_player_posts import arm
from activity_release import REQUIRED
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = Path(__file__).resolve()
OLD = "a" * 40
NEW = "b" * 40


def wait(predicate):
    for _ in range(500):
        if predicate():
            return
        time.sleep(0.02)
    raise TimeoutError


def adapter(action, sha, token):
    home = Path.cwd()
    gate = c.Gate(home / "maintenance.sqlite3")
    stop = home / "stop"
    alive = home / "alive"
    if action == "worker":
        root = home / "campaign"
        epoch = gate.start(
            sha, os.getpid(), token or None, storage=CampaignStorage(root, None, None)
        )
        arm(gate, epoch)
        if sha == NEW and Path("fault").exists():
            with sqlite3.connect(root / "missions.sqlite3") as db:
                db.execute("DELETE FROM save")
        gate.heartbeat(epoch)
        alive.touch()
        while not stop.exists():
            gate.heartbeat(epoch)
            time.sleep(0.1)
        gate.stop(epoch)
        alive.unlink()
        return
    if action.startswith("stop"):
        stop.touch()
        wait(lambda: not alive.exists())
    elif action == "ensure" and not alive.exists():
        stop.unlink(missing_ok=True)
        subprocess.Popen(
            [sys.executable, str(HERE), "worker", sha, token],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait(alive.exists)
    elif action == "health" and sha == NEW and Path("fault").exists():
        Path("interrupt").touch()
        wait(lambda: not Path("fault").exists())
        sys.exit(1)
    info = gate.status()
    print(
        json.dumps(
            dict(action=action, sha=sha, token=token, ok=True, pid=info["pid"], epoch=info["epoch"])
        )
    )


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_cli(self, h, *args, code=0):
        r = subprocess.run([sys.executable, c.__file__, h, *args], capture_output=True, timeout=25)
        self.assertEqual(r.returncode, code, (r.stdout, r.stderr))
        return json.loads(r.stdout or b"{}")

    def install(self, track):
        h = self.root / track
        h.mkdir()
        for directory in ("releases", "campaign", "feed", "accounting"):
            (h / directory).mkdir()
        (h / "accounting" / "attempts").write_text("spent unknown")
        with sqlite3.connect(h / "campaign/missions.sqlite3") as db:
            db.execute("CREATE TABLE save(value)")
            db.execute("INSERT INTO save VALUES(42)")
        key = Ed25519PrivateKey.generate()
        for sha in (OLD, NEW):
            package = h / (sha + ".zip")
            data = sha.encode()
            with ZipFile(package, "w") as z:
                for name in REQUIRED:
                    z.writestr(name, data)
                z.writestr(
                    c.MANIFEST,
                    c.encode(
                        dict(format=1, sha=sha, files={name: c.digest(data) for name in REQUIRED})
                    ),
                )
            if sha == OLD:
                root = c.stage(package, h / "releases", sha)
                initial = dict(sha=sha, manifest=c.digest((root / c.MANIFEST).read_bytes()))
            else:
                evidence = h / "qualified"
                evidence.write_bytes(
                    c.encode(
                        dict(
                            channel=track,
                            sequence=1,
                            run="offline",
                            result="qualified",
                            sha=sha,
                            package=c.digest(package.read_bytes()),
                            policy=c.TRACKS[track],
                        )
                    )
                )
                c.publish(h / "feed", package, evidence, key.sign)
        adapter_args = [sys.executable, str(HERE)]
        (h / "policy.json").write_bytes(
            c.encode(
                dict(
                    channel=track,
                    initial=initial,
                    policy=c.TRACKS[track],
                    feed=str(h / "feed"),
                    adapter=adapter_args,
                    required=["missions.sqlite3"],
                    publisher=key.public_key().public_bytes_raw().hex(),
                )
            )
        )
        subprocess.check_output([*adapter_args, "ensure", OLD, ""], cwd=h)
        self.addCleanup(subprocess.check_output, [*adapter_args, "stop-unit", OLD, ""], cwd=h)
        self.run_cli(h, "resume")
        c.Controller(h).coverage()
        return h

    def quiet(self, h, age=121):
        with c.Controller(h).gate.transaction() as db:
            db.execute("UPDATE coverage SET since=?", (time.time() - 121,))
            db.execute("UPDATE player_post_clock SET last=?", (time.monotonic() - age,))

    def test_delivery(self):
        a, b = self.install("MAIN"), self.install("BETA")
        for h, other in ((a, b), (b, a)):
            path = h / "feed" / (h.name + ".json")
            valid = path.read_bytes()
            path.write_bytes((other / "feed" / (other.name + ".json")).read_bytes())
            self.assertEqual(self.run_cli(h, "once", code=1)["status"], "InvalidSignature")
            path.write_bytes(valid)
            self.run_cli(h, "pause")
            self.assertEqual(self.run_cli(h, "once")["status"], "paused")
            self.run_cli(h, "pin", OLD)
            self.assertEqual(self.run_cli(h, "once")["status"], "pinned")
            self.run_cli(h, "resume")
            self.quiet(h)
            self.assertEqual(self.run_cli(h, "once")["active"]["sha"], NEW)

    def test_maintenance(self):
        h = self.install("MAIN")
        gate = c.Controller(h).gate
        self.quiet(h, 119)
        self.assertEqual(self.run_cli(h, "once", code=1)["status"], "recent-player-post")
        self.quiet(h, 120)
        with gate.transaction() as db:
            db.execute("UPDATE host SET ready=ready-30,legacy=1")
        gate.heartbeat(gate.status()["epoch"])
        self.assertEqual(self.run_cli(h, "once", code=1)["status"], "heartbeat-window")
        self.quiet(h, 120)
        writer = gate.begin_work()
        self.assertEqual(self.run_cli(h, "once", code=1)["status"], "waiting-for-drain-or-health")
        gate.finish_work(writer)
        self.assertEqual(self.run_cli(h, "once")["status"], "applied")

    def test_interruption(self):
        h = self.install("BETA")
        gate = c.Controller(h).gate
        before = gate.status()
        (h / "fault").touch()
        with subprocess.Popen([sys.executable, c.__file__, h, "once"]) as updater:
            try:
                wait((h / "interrupt").exists)
                self.assertEqual(gate.status()["sha"], NEW)
                with self.assertRaises(RuntimeError):
                    gate.begin_work()
            finally:
                updater.kill()
                updater.wait()
                (h / "fault").unlink()
        self.assertEqual(self.run_cli(h, "once")["status"], "rolled-back")
        after = gate.status()
        self.assertTrue(after["fresh"])
        self.assertIsNone(after["reservation"])
        self.assertNotEqual(after["epoch"], before["epoch"])
        self.assertEqual(after["sha"], OLD)
        with sqlite3.connect(h / "campaign/missions.sqlite3") as db:
            self.assertEqual(db.execute("SELECT value FROM save").fetchone()[0], 42)
        self.assertEqual((h / "accounting/attempts").read_text(), "spent unknown")
        gate.finish_work(gate.begin_work())


if __name__ == "__main__":
    if len(sys.argv) == 4:
        adapter(*sys.argv[1:])
    else:
        unittest.main()
