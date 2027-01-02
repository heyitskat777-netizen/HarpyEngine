"""Synthetic only. Argument is a directory containing the two verified release folders."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recover as r

ROOT = Path(sys.argv.pop(1)).resolve(strict=True)
native = r.modules(ROOT)
import activity_player_posts as posts
from activity_maintenance import CampaignStorage, Gate


class TestRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.base = Path(cls.tmp.name).resolve()
        cls.control = cls.base / "control"
        cls.control.mkdir()
        cls.runtime = cls.base / "runtime"
        cls.runtime.mkdir()
        cls.case = cls.base / "review"
        cls.path = cls.control / "maintenance.sqlite3"
        cls.gate = Gate(cls.path)
        cls.db = cls.runtime / "activity-campaigns.sqlite3"
        (cls.control / "active.json").write_bytes(r.encode({"sha": r.OLD}))
        (cls.control / "host.json").write_bytes(
            r.encode({"runtime": str(cls.runtime), "releases": str(ROOT), "activity_port": 8799})
        )
        with closing(sqlite3.connect(cls.runtime / "wal-fixture.sqlite3")) as db:
            db.execute("PRAGMA journal_mode=wal")
            db.execute("CREATE TABLE fixture(id INTEGER PRIMARY KEY)")
        cls.app = ROOT / r.OLD / "harpy-activity-lab"
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in ("PATH", "TEMP", "TMP", "SYSTEMROOT", "WINDIR")
        }
        env.update(
            HARPY_ACTIVITY_RUNTIME_ROOT=str(cls.runtime), HARPY_ACTIVITY_ENGINE_ROOT=str(ROOT / r.OLD)
        )
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                """
import sys
sys.path.insert(0,sys.argv[1])
from secrets import randbelow
from campaign_registry import CampaignRegistry
from mission_lab import RUNTIME, provision_managed_campaign
start = 10**17 + randbelow(8 * 10**17)
app,guild,owner,role,request = (str(start + i) for i in range(5))
CampaignRegistry(RUNTIME/"activity-campaigns.sqlite3").register(
    application_id=app,guild_id=guild,
    owner_id=owner, actor_id=owner,
    role_id=role, role_guild_id=guild,
    handler_id=app, interaction_id=request,
    name="Synthetic recovery",provision=provision_managed_campaign)
""",
                str(cls.app),
            ],
            env=env,
            check=True,
            timeout=60,
        )
        # Simulate hard exit after a real native claim, without running finally.
        child = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                """
import sys,os
sys.path.insert(0,sys.argv[1])
from activity_maintenance import Gate,Path,CampaignStorage
import activity_player_posts as posts
g=Gate(Path(sys.argv[2]))
root=Path(sys.argv[3])
e=g.start(sys.argv[4],os.getpid(),None,storage=CampaignStorage(root,None,root/'activity-campaigns.sqlite3'))
posts.arm(g,e)
print(g.begin_work(),flush=True)
os._exit(17)
""",
                str(cls.app),
                str(cls.path),
                str(cls.runtime),
                r.OLD,
            ],
            check=False,
            capture_output=True,
            env=env,
            timeout=15,
        )
        assert child.returncode == 17, child.stderr
        cls.op = child.stdout.decode().strip()
        epoch = cls.gate.start(
            r.OLD, cls.gate.status()["pid"], None, storage=CampaignStorage(cls.runtime, None, cls.db)
        )
        posts.arm(cls.gate, epoch)
        cls.gate.stop(epoch)
        assert cls.gate.status()["inflight"] == 1
        # The tests never open a listener or query/modify Windows scheduled tasks.
        for name, value in (
            ("windows_absence", lambda pid, api: r.require(not api.alive(pid), "live PID")),
            ("exclude_listener", nullcontext),
        ):
            mock = patch.object(r, name, value)
            mock.start()
            cls.addClassCleanup(mock.stop)
        cls.args = (native, cls.control, cls.case, cls.op)
        cls.plan = r.run(*cls.args, "prepare")
        for category, allowed in r.FINDINGS.items():
            raw = f"Synthetic {cls.op} {category} evidence".encode()
            (cls.case / (category + ".proof")).write_bytes(raw)
            item = {
                "operation": cls.op,
                "plan": cls.plan,
                "category": category,
                "finding": min(allowed),
                "source_sha256": r.sha(raw),
            }
            (cls.case / (category + ".json")).write_bytes(r.encode(item))
        cls.digest = r.run(*cls.args, "review")
        (cls.case / "owner-authorization.txt").write_text(f"Synthetic {cls.op} {cls.digest}")
        (cls.case / "owner.json").write_bytes(
            r.encode(
                {
                    "decision": cls.digest,
                    "operation": cls.op,
                    "action": "approve-retirement-only",
                    "source_sha256": r.sha((cls.case / "owner-authorization.txt").read_bytes()),
                }
            )
        )
        cls.snapshot = cls.path.read_bytes()
        cls.saved = {p: p.read_bytes() for p in cls.case.glob("*") if p.is_file()}

    def setUp(self):
        self.path.write_bytes(self.snapshot)
        for path, content in self.saved.items():
            path.write_bytes(content)

    def apply(self):
        return r.run(*self.args, "apply", self.digest)

    def refused(self):
        with self.assertRaises((ValueError, sqlite3.Error, native.MaintenanceError)):
            self.apply()
        with self.gate.transaction() as db:
            self.assertTrue(db.execute("select 1 from inflight where id=?", (self.op,)).fetchone())
            self.assertFalse(
                db.execute("select 1 from sqlite_schema where name=?", (r.TABLE,)).fetchone()
            )

    def test_recover_reopen(self):
        before = self.gate.status()
        self.assertEqual(self.apply(), self.digest)
        self.assertEqual(self.gate.status(), dict(before, inflight=0))
        with self.gate.transaction() as db:
            row = db.execute(f"select id,receipt from {r.TABLE}").fetchone()
            self.assertEqual(row[0], self.op)
            self.assertEqual(json.loads(row[1])["approval"], self.digest)
            for sql in ("DELETE FROM", "UPDATE", "INSERT OR REPLACE INTO"):
                suffix = {
                    "DELETE FROM": "",
                    "UPDATE": " SET receipt='bad'",
                    "INSERT OR REPLACE INTO": f" SELECT * FROM {r.TABLE}",
                }[sql]
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(f"{sql} {r.TABLE}{suffix}")
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(Gate(self.path).status()["inflight"], 0)

    def test_active_process(self):
        with patch.object(
            r, "windows_absence", lambda pid, api: r.require(not api.alive(os.getpid()), "live")
        ):
            self.refused()

    def test_changed_owner(self):
        with self.gate.transaction() as db:
            db.execute("UPDATE host SET epoch=?", (uuid4().hex,))
        self.refused()

    def test_post_uncertain(self):
        with self.gate.transaction() as db:
            db.execute("INSERT INTO player_post_pending VALUES('attempt','unsettled')")
        self.refused()

    def test_extra_operation(self):
        self.gate.begin_work()
        self.refused()

    def test_ambiguous_effect(self):
        path = self.case / "provider.json"
        path.write_bytes(r.encode(dict(r.load(path.read_bytes()), finding="timeout")))
        self.refused()

    def test_changed_evidence(self):
        (self.case / "commands.proof").write_bytes(b"replacement")
        self.refused()

    def test_backup_changed(self):
        (self.case / "restore.sqlite3").write_bytes(b"truncated")
        self.refused()

    def test_changed_runtime(self):
        item = self.runtime / "later"
        try:
            item.write_bytes(b"new input")
            self.refused()
        finally:
            item.unlink()

    def test_unknown_operation_proof(self):
        path = self.case / "operation.json"
        proof = b"unattributed interruption"
        path.write_bytes(r.encode(dict(r.load(path.read_bytes()), source_sha256=r.sha(proof))))
        (self.case / "operation.proof").write_bytes(proof)
        with self.assertRaises(ValueError):
            r.run(*self.args, "review")

    def test_unavailable_listener_guard(self):
        with patch.object(r, "exclude_listener", side_effect=ValueError("occupied")):
            self.refused()

    def test_owner_receipt(self):
        (self.case / "owner-authorization.txt").write_bytes(b"changed")
        self.refused()

    def test_wrong_uuid(self):
        with self.assertRaises(ValueError):
            r.run(native, self.control, self.case, uuid4().hex, "apply", self.digest)
        self.assertEqual(self.gate.status()["inflight"], 1)

    def test_denied_owner(self):
        item = self.case / "owner.json"
        item.write_bytes(r.encode(dict(r.load(item.read_bytes()), action="denied")))
        self.refused()

    def test_reserved(self):
        with self.gate.transaction() as db:
            db.execute("UPDATE host SET reservation=?", (uuid4().hex,))
        self.refused()

    def test_live_sqlite_writer(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.refused()

    def test_competing_updater(self):
        with native.queue_lock(self.control / "queue.lock") as locked:
            self.assertTrue(locked)
            self.refused()

    def test_race_rollback(self):
        original = r.record

        def fail(db, payload):
            original(db, payload)
            with (
                closing(sqlite3.connect(self.path, timeout=0)) as other,
                self.assertRaises(sqlite3.OperationalError),
            ):
                other.execute("BEGIN IMMEDIATE")
            raise ValueError("postcondition changed")

        with patch.object(r, "record", fail):
            self.refused()


if __name__ == "__main__":
    unittest.main(verbosity=2)
