"""Synthetic installer evidence, never a Windows approval. Same inputs as test_legacy.py."""

import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_hold as h
import test_legacy as original

q, native, base = original.q, original.native, original.base
r = q.r
ARGS = ["--discord", "--bound-roster", "--multi-server", "--allow-dm", "--port", "8799"]


class Inbox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        original.Legacy.setUpClass()
        cls.addClassCleanup(original.Legacy.doClassCleanups)
        fix = base.TestRecovery
        cls.case = fix.base / "inbox"
        cls.launcher = fix.control / "synthetic.ps1"
        cls.launcher.write_bytes(b"# Synthetic fixture, never invoked")
        cls.controller = fix.control / "inbox_hold.py"
        cls.controller.write_bytes(Path(h.__file__).read_bytes())
        cfg = fix.control / "host.json"
        launcher = q.digest(cls.launcher.read_bytes())
        cfg.write_bytes(
            q.encode(
                dict(
                    q.load(q.read(cfg)),
                    private_launcher=str(cls.launcher),
                    private_launcher_sha256=launcher,
                )
            )
        )
        cls.store = fix.runtime / "activity-inbox-notices-fixture.sqlite3"
        with closing(sqlite3.connect(cls.store)) as db, db:
            db.execute("""CREATE TABLE notices(campaign,kind,record,recipient,created,next_attempt,
                finished,outcome,dm_channel,dm_message,cleanup_outcome,first_attempt,
                PRIMARY KEY(campaign,kind,record,recipient))""")
            for i in range(6):
                db.execute(
                    "INSERT INTO notices VALUES('a','mission',?,'b',0,0,1,'sent','test',?,NULL,0)",
                    (str(i), str(i)),
                )
        cls.args = (native, fix.control, cls.case, fix.op)
        plan, inventory = q.prepare(*cls.args, inbox=True)
        private = q.load(q.read(cls.case / "plan.json"))
        files = {str(cls.controller): q.digest(cls.controller.read_bytes())}
        installer = b"synthetic disconnected qualification only"
        (cls.case / "installer.proof").write_bytes(installer)
        startup = dict(
            operation=fix.op,
            plan=plan,
            inventory=inventory,
            launcher=launcher,
            host=private["inputs"]["host"],
            files=files,
            installer=q.digest(installer),
            routes={},
            all_launch_paths_enforced=True,
            fallback_without_hold_refused=True,
        )
        for route, sha in h.ROUTES.items():
            argv = h.arguments(sha, ARGS)
            before = q.digest(cls.store.read_bytes())
            raw = q.encode(
                dict(
                    route=route,
                    sha=sha,
                    launcher=launcher,
                    files=files,
                    argv=argv,
                    before=before,
                    after=before,
                    unresolved=6,
                    cleanup_claims=0,
                    evidence=q.digest(installer),
                )
            )
            (cls.case / (route + ".proof")).write_bytes(raw)
            startup["routes"][route] = q.digest(raw)
        (cls.case / "startup.json").write_bytes(q.encode(startup))
        review = original.Legacy.review | dict(
            plan=plan,
            inventory=inventory,
            startup_sha256=q.digest(q.encode(startup)),
        )
        for name in q.PROOFS:
            filename = name + ".proof"
            (cls.case / filename).write_bytes(q.read(original.Legacy.case / filename))
        (cls.case / "review.json").write_bytes(q.encode(review))
        cls.pin = q.migrate(*cls.args, inbox=True)
        consent = b"Synthetic approval for six only"
        (cls.case / "owner-authorization.txt").write_bytes(consent)
        (cls.case / "owner.json").write_bytes(
            q.encode(
                dict(
                    operation=fix.op,
                    decision=cls.pin,
                    action=h.ACTION,
                    source_sha256=q.digest(consent),
                )
            )
        )
        cls.saved = {
            p: p.read_bytes()
            for p in (*cls.case.iterdir(), cls.controller, cls.store, cls.launcher, fix.path)
            if p.is_file()
        }

    def setUp(self):
        for file, data in self.saved.items():
            file.write_bytes(data)

    def refuse(self, *, inbox=True):
        before = base.TestRecovery.path.read_bytes()
        with self.assertRaises((ValueError, sqlite3.Error)):
            q.migrate(*self.args, self.pin, inbox=inbox)
        self.assertEqual(before, base.TestRecovery.path.read_bytes())

    def test_inbox_only(self):
        self.refuse(inbox=False)
        fix = base.TestRecovery
        before = native.source_checksums(fix.runtime)
        self.assertEqual(q.migrate(*self.args, self.pin, inbox=True), self.pin)
        self.assertEqual(native.source_checksums(fix.runtime), before)
        with fix.gate.transaction() as db:
            identity, raw = db.execute(f"SELECT id,receipt FROM {r.TABLE}").fetchone()
            payload = q.load(raw)
            self.assertEqual(identity, fix.op)
            self.assertEqual(len(payload["inventory"]["cleanup"]), 6)
            self.assertIn("owner-review-unchanged", [k for k, _ in payload["inventory"]["holds"]])
            self.assertEqual(payload["action"], h.ACTION)
            self.assertFalse(payload["retry"])
            self.assertEqual(payload["review"]["outcome"], "unknown")
        self.refuse()

    def test_route_drift(self):
        for route in h.ROUTES:
            with self.subTest(route=route):
                path = self.case / (route + ".proof")
                old = self.saved[path]
                path.write_bytes(q.encode(q.load(old) | {"argv": ARGS}))
                self.refuse()
                path.write_bytes(old)

    def test_unsafe_argv(self):
        for arg in ("--inbox-dms", "--inb", "--", "--inbox-dms=true", "--no-inbox"):
            with self.assertRaises(ValueError):
                h.arguments(r.NEW, [*ARGS, arg])
        with self.assertRaises(ValueError):
            h.arguments("a" * 40, ARGS)

    def test_qualification(self):
        p = self.case / "startup.json"
        for change in (
            {"fallback_without_hold_refused": False},
            {"all_launch_paths_enforced": False},
            {"files": {}},
            {"inventory": "a" * 64},
        ):
            with self.subTest(change=change):
                p.write_bytes(q.encode(q.load(self.saved[p]) | change))
                self.refuse()

    def test_controller_changed(self):
        self.controller.write_bytes(b"drift")
        self.refuse()

    def test_rejected_fallback(self):
        fixture = base.TestRecovery
        control = fixture.control
        startup = q.load(self.saved[self.case / "startup.json"])
        plan = q.load(self.saved[self.case / "plan.json"])
        report = q.load(self.saved[self.case / "inventory.json"])
        for change in ({"argv": ARGS}, {"cleanup_claims": 1}, {"after": "0" * 64}, {"sha": r.OLD}):
            with self.subTest(change=change):
                p = self.case / "candidate.proof"
                p.write_bytes(q.encode(q.load(self.saved[p]) | change))
                startup["routes"]["candidate"] = q.digest(p.read_bytes())
                (self.case / "startup.json").write_bytes(q.encode(startup))
                with self.assertRaises(ValueError):
                    h.verify(r, control, self.case, plan, report)

    def test_launcher_changed(self):
        self.launcher.write_bytes(b"drift")
        self.refuse()

    def test_notice_changes(self):
        for sql in (
            "UPDATE notices SET next_attempt=9 WHERE record='0'",
            "DELETE FROM notices WHERE record='0'",
            "UPDATE notices SET cleanup_outcome='removed' WHERE record='0'",
            "INSERT INTO notices VALUES('a','mission','extra','b',0,0,1,'sent','test','7',NULL,0)",
        ):
            with self.subTest(sql=sql):
                self.store.write_bytes(self.saved[self.store])
                with closing(sqlite3.connect(self.store)) as db, db:
                    db.execute(sql)
                self.refuse()

    def test_late_policy_change(self):
        record = r.record

        def late(*args):
            record(*args)
            self.controller.write_bytes(b"late drift")

        with patch.object(r, "record", late):
            self.refuse()


if __name__ == "__main__":
    unittest.main(verbosity=2)
