"""Offline only. Use the synthetic crash fixture from the unchanged exact-origin kit."""

import os
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import legacy_quarantine as q
import test_recovery as base

native = base.native
r = q.r


class Legacy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.TestRecovery.setUpClass()
        cls.addClassCleanup(base.TestRecovery.doClassCleanups)
        fixture = base.TestRecovery
        for field in ("control", "path", "runtime", "gate", "op", "snapshot"):
            setattr(cls, field, getattr(fixture, field))
        for field in ("exclude_listener", "windows_absence"):
            ctx = patch.object(q.r, field, getattr(base.r, field))
            ctx.start()
            cls.addClassCleanup(ctx.stop)
        cls.case = fixture.base / "unknown"
        cls.side = cls.runtime / "recovery-test.sqlite3"
        with closing(sqlite3.connect(cls.side)) as db, db:
            db.executescript("""
                CREATE TABLE scene_work(id TEXT,kind TEXT,revision INTEGER,payload TEXT,
                    generation_key TEXT,generation_status TEXT,draft TEXT,result TEXT);
                INSERT INTO scene_work VALUES('sample','reply',0,'{}',NULL,NULL,NULL,NULL);
                CREATE TABLE notices(finished INTEGER,outcome TEXT,kind TEXT,dm_channel TEXT,
                                     dm_message TEXT,cleanup_outcome TEXT);
                INSERT INTO notices VALUES(1,'unconfirmed','message',NULL,NULL,NULL);
                CREATE TABLE ai_daily_attempts(day TEXT,campaign TEXT,attempts INTEGER);
                INSERT INTO ai_daily_attempts VALUES('sample','synthetic',3);
            """)
        cls.args = (native, cls.control, cls.case, cls.op)
        plan, inventory = q.prepare(*cls.args)
        proof = {}
        for name in q.PROOFS:
            raw = ("Synthetic reviewed " + name).encode()
            (cls.case / (name + ".proof")).write_bytes(raw)
            proof[name] = q.digest(raw)
        cls.review = {
            "operation": cls.op,
            "plan": plan,
            "inventory": inventory,
            "origin": "unknown",
            "outcome": "unknown",
            "writers": "absent-and-startup-inhibited",
            "replayable_uncertainties": 0,
            "residual_effects": "held-no-replay",
            "proofs": proof,
        }
        (cls.case / "review.json").write_bytes(q.encode(cls.review))
        cls.pin = q.migrate(*cls.args)
        consent = b"Synthetic owner, one quarantine only"
        (cls.case / "owner-authorization.txt").write_bytes(consent)
        (cls.case / "owner.json").write_bytes(
            q.encode(
                {
                    "decision": cls.pin,
                    "operation": cls.op,
                    "action": q.ACTION,
                    "source_sha256": q.digest(consent),
                }
            )
        )
        cls.saved = {p: p.read_bytes() for p in cls.case.glob("*") if p.is_file()}

    def setUp(self):
        self.path.write_bytes(self.snapshot)
        for file, raw in self.saved.items():
            file.write_bytes(raw)

    def refuse(self, pin=None):
        state = self.path.read_bytes()
        with self.assertRaises((ValueError, sqlite3.Error, native.MaintenanceError)):
            q.migrate(*self.args, pin or self.pin)
        self.assertEqual(state, self.path.read_bytes())

    def test_handoff(self):
        for file in ("activity_maintenance.py", "activity_player_posts.py"):
            self.assertEqual(
                (base.ROOT / r.OLD / "harpy-activity-lab" / file).read_bytes(),
                (base.ROOT / r.NEW / "harpy-activity-lab" / file).read_bytes(),
            )
        before = native.source_checksums(self.runtime)
        self.assertEqual(q.migrate(*self.args, self.pin), self.pin)
        self.assertEqual(before, native.source_checksums(self.runtime))
        self.refuse()
        now = [500.0]
        gate = native.Gate(self.path, clock=lambda: now[0])
        gate.post_clock = gate.clock
        with gate.transaction() as db:
            (item,) = db.execute(f"SELECT id,receipt FROM {r.TABLE}")
            doc = q.load(item["receipt"])
            self.assertEqual(item["id"], self.op)
            self.assertEqual(
                (doc["status"], doc["review"]["outcome"], doc["retry"]),
                ("quarantined", "unknown", False),
            )
            self.assertEqual(len(doc["inventory"]["holds"]), 3)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f"DELETE FROM {r.TABLE}")
        # Exercise exact native startup, post clock, ordinary gate and candidate reservation.
        epoch = gate.start(r.OLD, os.getpid(), None)
        base.posts.arm(gate, epoch)
        gate.heartbeat(epoch)
        gate.confirm_empty()
        with gate.transaction() as db:
            self.assertEqual(
                base.posts.snapshot(gate, db, gate._status(db))[0], "recent-player-post"
            )
        for _ in range(6):
            now[0] += 20
            gate.heartbeat(epoch)
        with gate.transaction() as db:
            self.assertIsNone(base.posts.snapshot(gate, db, gate._status(db))[0])
        with gate.work(), self.assertRaises(native.WaitingForActivity):
            gate.reserve(r.NEW, 120, current=r.OLD)
        hold = gate.reserve(r.NEW, 120, current=r.OLD)
        gate.recheck(hold.key, sha=r.OLD, epoch=epoch)
        with self.assertRaises(native.MaintenanceError):
            gate.begin_work()
        gate.stop(epoch)
        epoch = gate.start(r.NEW, os.getpid(), hold.key)
        base.posts.arm(gate, epoch)
        gate.heartbeat(epoch)
        gate.reopen(hold.key, sha=r.NEW, epoch=epoch)
        self.assertEqual(gate.status()["sha"], r.NEW)
        with gate.transaction() as db:
            self.assertEqual(db.execute(f"SELECT id FROM {r.TABLE}").fetchone()[0], self.op)

    def test_different_operation(self):
        with self.gate.transaction() as db:
            db.execute("UPDATE inflight SET id=?", (uuid4().hex,))
        self.refuse()

    def test_extra(self):
        self.gate.begin_work()
        self.refuse()

    def test_busy(self):
        with closing(sqlite3.connect(self.side)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.refuse()

    def test_missing_owner(self):
        (self.case / "owner.json").write_bytes(b"{}")
        self.refuse()

    def test_wrong_approval(self):
        self.refuse("0" * 64)

    def test_disputed_effect(self):
        (self.case / "review.json").write_bytes(
            q.encode(dict(self.review, replayable_uncertainties=1))
        )
        self.refuse()

    def test_drift(self):
        (self.case / "effects.proof").write_bytes(b"changed")
        self.refuse()

    def test_shutdown_unproved(self):
        with patch.object(r, "windows_absence", side_effect=ValueError("active")):
            self.refuse()

    def test_startup_race(self):
        with patch.object(r, "windows_absence", side_effect=[None, ValueError("late writer")]):
            self.refuse()

    def test_backup(self):
        (self.case / "restore.sqlite3").write_bytes(b"wrong")
        self.refuse()

    def test_unsettled_post(self):
        with self.gate.transaction() as db:
            db.execute("INSERT INTO player_post_pending VALUES('pending','unresolved')")
        self.refuse()

    def test_controller_lock(self):
        with native.queue_lock(self.control / "watch.lock") as held:
            self.assertTrue(held)
            self.refuse()

    def test_exact_mode_still_rejects(self):
        with self.assertRaises(OSError):
            base.r.run(*self.args, "review")

    def test_native_hold(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE director_shadow(campaign_id,scene_id,id,body_json)")
            db.execute(
                "INSERT INTO director_shadow VALUES('a','b','cue',?)",
                ('{"record_type":"activity_pilot_wake","state":"claimed"}',),
            )
            report = q.blank()
            q.screen(db, "fixture", report)
            self.assertEqual(report["holds"][0][0], "pilot-claimed")
            self.assertEqual(db.execute("SELECT count(*) FROM director_shadow").fetchone()[0], 1)

    def test_replayable_handler(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE events(campaign_id,kind,command_key,payload_json,event_index)")
            db.execute("CREATE TABLE commands_inbox(campaign_id,interaction_key,outcome_json)")
            db.execute(
                "INSERT INTO events VALUES('c','activity.handler_discovery_chosen',"
                "'activity.handler_discovery_chosen:x','{}',0)"
            )
            with self.assertRaises(ValueError):
                q.screen(db, "fixture", q.blank())
            db.execute("INSERT INTO commands_inbox VALUES('c','handler-discovery:x','{}')")
            q.screen(db, "fixture", q.blank())

    def test_bond_without_receipt(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE events(campaign_id,kind,command_key,payload_json,event_index)")
            db.execute("CREATE TABLE commands_inbox(campaign_id,interaction_key,outcome_json)")
            claim = dict(attempt="x", status="drafting", work="bond")
            for i, doc in enumerate((claim, dict(claim, status="ready", result={"option": 0}))):
                db.execute(
                    "INSERT INTO events VALUES('c','activity.ai_pilot_bond_work','x',?,?)",
                    (q.encode(doc), i),
                )
            with self.assertRaises(ValueError):
                q.screen(db, "fixture", q.blank())
            db.execute("INSERT INTO commands_inbox VALUES('c','bond:apply','{}')")
            q.screen(db, "fixture", q.blank())
            db.execute("DELETE FROM events WHERE event_index=0")
            with self.assertRaises(ValueError):
                q.screen(db, "fixture", q.blank())

    def test_protected_consumers(self):
        for statement in (
            "INSERT INTO scene_work SELECT * FROM scene_work",
            "UPDATE notices SET finished=0",
            "UPDATE notices SET outcome='sent',dm_channel='x',dm_message='y'",
            "UPDATE scene_work SET generation_status='requested'",
            "UPDATE scene_work SET payload=JSON_OBJECT('allow_private_handler_reply',1)",
            "CREATE TABLE ordinary_handler_replies AS SELECT 'sample' work_id,'claimed' status",
            "CREATE TABLE delivery_outbox AS SELECT 1",
            "CREATE TABLE external_effects AS SELECT 1",
            "CREATE TABLE director_runs AS SELECT 1",
            "CREATE TABLE commands_inbox AS SELECT 'broken' interaction_key,'null' outcome_json",
            "CREATE TABLE events AS SELECT 'campaign' campaign_id,'activity.ai_pilot_bond_work' "
            "kind,'x' command_key,'{}' payload_json,0 event_index",
            "CREATE TABLE private_messages AS SELECT 'ordinary-handler:sample' request_key",
        ):
            with self.subTest(statement=statement), closing(sqlite3.connect(":memory:")) as db:
                with closing(sqlite3.connect(self.side)) as source:
                    source.backup(db)
                db.execute(statement)
                with self.assertRaises(ValueError):
                    q.screen(
                        db, "fake.sqlite3", {"holds": [], "finished_notices": 0, "receipts": 0}
                    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
