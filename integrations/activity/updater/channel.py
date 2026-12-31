"""Standalone controller. Run from a protected installation outside release trees."""

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harpy-activity-lab"))
from activity_maintenance import MAX_HEARTBEAT_AGE, SHA, Gate
from activity_player_posts import snapshot
from activity_release import MANIFEST, digest, stage, verify_install
from activity_updater import backup, queue_lock, restore, runtime_files


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")).encode()


TRACKS = {"MAIN": "accepted-human-player-post-v1", "BETA": "offline-drain-v1"}


def publish(folder, package, evidence, sign):
    """Protected publisher only. Sign callback stays outside the build and downloader."""
    row = json.loads(evidence.read_bytes())
    data = package.read_bytes()
    require(row["result"] == "qualified" and row["package"] == digest(data), "qualification")
    require(row["policy"] == TRACKS[row["channel"]] and row["run"], "run")
    with TemporaryDirectory() as tmp:
        root = stage(package, Path(tmp), row["sha"])
        row["manifest"] = digest((root / MANIFEST).read_bytes())
    blob = folder / (row["package"] + ".zip")
    if not blob.exists():
        with blob.open("xb") as f:
            f.write(data)
    require(digest(blob.read_bytes()) == row["package"], "artifact")
    tmp = folder / uuid4().hex
    tmp.write_bytes(encode(dict(release=row, signature=sign(encode(row)).hex())))
    tmp.replace(folder / (row["channel"] + ".json"))


def fetch(base, name):
    if base.startswith("https://"):
        with urlopen(base.rstrip("/") + "/" + name, timeout=30) as response:
            require(response.url.startswith("https://"), "redirect")
            return response.read()
    require(Path(base).is_absolute(), "feed")
    return (Path(base) / name).read_bytes()


class Controller:
    def __init__(self, home):
        self.home = home.resolve(strict=True)
        self.cfg = json.loads((self.home / "policy.json").read_bytes())
        self.track = self.cfg["channel"]
        require(self.cfg["policy"] == TRACKS[self.track], "policy")
        self.data = self.home / "campaign"
        self.releases = self.home / "releases"
        self.db = self.home / "controller.sqlite3"
        gate_root = self.home / "gate" if "windows" in self.cfg else self.home
        self.gate = Gate(gate_root / "maintenance.sqlite3")

    def state(self, **changes):
        with closing(sqlite3.connect(self.db, isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS pointer(id INTEGER PRIMARY KEY, body TEXT)")
            saved = db.execute("SELECT body FROM pointer WHERE id=1").fetchone()
            s = (
                json.loads(saved[0])
                if saved
                else dict(
                    active=self.cfg["initial"],
                    high=0,
                    channel=self.track,
                    paused=True,
                    pin=None,
                    transaction=None,
                    failed=[],
                )
            )
            require(s["channel"] == self.track, "wrong-installation")
            s.update(changes)
            db.execute("REPLACE INTO pointer VALUES(1,?)", (json.dumps(s),))
            db.commit()
            return s

    def verify(self, release):
        sha = release["sha"]
        require(SHA.fullmatch(sha), "revision")
        root = self.releases / sha
        require(
            root.resolve() == root
            and digest((root / MANIFEST).read_bytes()) == release["manifest"],
            "manifest",
        )
        verify_install(root, sha)
        if "windows" in self.cfg:
            contract = root / "harpy-activity-lab/standalone-contract.json"
            require(
                json.loads(contract.read_bytes()) == {"accounting": 1, "held_start": 1},
                "incompatible Activity",
            )

    def latest(self):
        envelope = json.loads(fetch(self.cfg["feed"], self.track + ".json"))
        row = envelope["release"]
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.cfg["publisher"]))
        key.verify(bytes.fromhex(envelope["signature"]), encode(row))
        require(
            row["channel"] == self.track
            and row["result"] == "qualified"
            and row["policy"] == TRACKS[self.track]
            and row["run"]
            and SHA.fullmatch(row["sha"])
            and type(row["sequence"]) is int
            and len(bytes.fromhex(row["package"])) == 32,
            "unqualified",
        )
        return row

    def service(self, action, release, token):
        # Owner-installed service adapter serializes operations even across caller death.
        output = subprocess.check_output(
            [*self.cfg["adapter"], action, release["sha"], token],
            cwd=self.home,
            timeout=60,
            stderr=subprocess.DEVNULL,
        )
        result = json.loads(output)
        require(
            result["action"] == action
            and result["token"] == token
            and result["sha"] == release["sha"]
            and result["ok"] is True,
            "service",
        )
        return result

    def check(self, db, release, token):
        info = self.gate._status(db)
        require(
            info["reservation"] == token
            and info["sha"] == release["sha"]
            and info["fresh"]
            and not info["inflight"],
            "waiting-for-drain-or-health",
        )
        storage = db.execute("SELECT root FROM storage WHERE epoch=?", (info["epoch"],)).fetchone()
        require(storage and storage[0] == str(self.data), "storage")
        return info

    def eligible(self, db, old, token):
        info = self.check(db, old, token)
        identity = [info["epoch"], info["pid"]]
        if self.track == "MAIN":
            reason, revision = snapshot(self.gate, db, info)
            require(not reason, reason)
            coverage = db.execute("SELECT since FROM coverage").fetchone()[0]
            require(
                coverage is not None and self.gate.clock() - coverage >= 120, "heartbeat-window"
            )
            identity.extend([revision[-1], coverage])
        return identity

    def coverage(self):
        # Only a new, explicitly enrolled gate. View changes never count as posts.
        with self.gate.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS coverage(since REAL)")
            if not db.execute("SELECT 1 FROM coverage").fetchone():
                db.execute("INSERT INTO coverage VALUES (?)", (self.gate.clock(),))
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS reset_coverage AFTER UPDATE OF ready
                ON host WHEN NEW.ready IS NULL OR OLD.ready IS NULL OR NEW.ready < OLD.ready
                OR NEW.ready - OLD.ready > {MAX_HEARTBEAT_AGE}
                BEGIN UPDATE coverage SET since=NEW.ready; END""")

    def healthy(self, release, tx):
        token = tx["token"]
        result = self.service("health", release, token)
        with self.gate.transaction() as db:
            info = self.check(db, release, token)
            require(
                info["epoch"] != tx["origin"][0]
                and result["epoch"] == info["epoch"]
                and result["pid"] == info["pid"],
                "process",
            )
            return info["epoch"]

    def finish(self, tx):
        active = self.state()["active"]
        token = tx["token"]
        if self.gate.status()["reservation"] == token:
            self.verify(active)
            self.service("ensure", active, token)
            epoch = self.healthy(active, tx)
            with self.gate.transaction() as db:
                require(self.check(db, active, token)["epoch"] == epoch, "generation")
                db.execute("UPDATE host SET reservation=NULL")
        else:
            require(self.gate.status()["reservation"] is None, "foreign-reservation")
        return self.state(transaction=None, status=tx["phase"], staged=None)

    def recover(self, tx):
        token = tx["token"]
        if tx["phase"] == "preparing":
            with self.gate.transaction() as db:
                if self.gate._status(db)["reservation"] == token:
                    db.execute("UPDATE host SET reservation=NULL")
            return self.state(transaction=None, status="deferred")
        if tx["phase"] == "applied" and self.gate.status()["reservation"] == token:
            # A committed pointer with the gate still closed is provisional.
            try:
                return self.finish(tx)
            except Exception:
                if self.gate.status()["reservation"] != token:
                    raise
                tx["phase"] = "switching"
                self.state(active=tx["previous"], transaction=tx)
        if tx["phase"] != "switching":
            return self.finish(tx)
        require(self.gate.status()["reservation"] == token, "foreign-reservation")
        old = self.state()["active"]
        self.verify(old)
        # Stop the whole enrolled unit, including an unreported candidate or partial restore.
        self.service("stop-unit", old, token)
        self.gate.record_stopped(token, self.gate.status()["pid"])
        restore(self.data, self.home / token, self.home / uuid4().hex, manifest_sha=tx["seal"])
        tx["phase"] = "rolled-back"
        self.state(transaction=tx, failed=self.state()["failed"] + [tx["candidate"]["sha"]])
        return self.finish(tx)

    def apply(self, old, row):
        token = uuid4().hex
        tx = dict(token=token, phase="preparing", candidate=row, previous=old)
        self.state(transaction=tx)
        try:
            with self.gate.transaction() as db:
                tx["origin"] = self.eligible(db, old, None)
                db.execute("UPDATE host SET reservation=?", (token,))
            files = runtime_files(self.data)
            require(
                not any(Path(f).name == "activity-ai-usage.sqlite3" for f in files),
                "separate-accounting-required",
            )
            tx["seal"] = backup(
                self.data,
                self.home / token,
                previous=old["sha"],
                candidate=row["sha"],
                required=self.cfg["required"],
            )
            with TemporaryDirectory(dir=self.home) as tmp:
                restore(Path(tmp), self.home / token, Path(tmp) / "unused", manifest_sha=tx["seal"])
                if "windows" in self.cfg:
                    # Check restored campaign identities against their original policies.
                    from windows_unit import check_restore

                    check_restore(self, tmp)
            self.verify(old)
            self.verify(row)
            require(self.latest() == row, "superseded")
            with self.gate.transaction() as db:
                require(tx["origin"] == self.eligible(db, old, token), "changed")
            tx["phase"] = "switching"
            self.state(transaction=tx)
            self.service("stop", old, token)
            self.gate.record_stopped(token, tx["origin"][1])
            self.service("ensure", row, token)
            self.healthy(row, tx)
            tx["phase"] = "applied"
            self.state(active=row, transaction=tx)
        except Exception:
            current = self.state()["transaction"]
            if current:
                result = self.recover(current)
                if result["status"] == "rolled-back":
                    return result
            raise
        return self.recover(tx)

    def tick(self):
        s = self.state()
        if s["transaction"]:
            return self.recover(s["transaction"])
        if "windows" in self.cfg and (
            not self.gate.status()["fresh"] or not getattr(self, "started", False)
        ):
            self.verify(s["active"])
            self.service("ensure", s["active"], "")
            self.started = True
        if s["paused"]:
            return self.state(status="paused")
        self.coverage()
        self.state(checked=int(time.time()))
        row = self.latest()
        require(
            row["sequence"] > s["high"] or (row["sequence"] == s["high"] and row == s.get("seen")),
            "stale",
        )
        self.state(high=row["sequence"], seen=row)
        if s["pin"] and row["sha"] != s["pin"]:
            return self.state(status="pinned")
        require(row["sha"] not in s["failed"], "quarantined")
        self.verify(s["active"])
        if row["sha"] == s["active"]["sha"]:
            require(row["manifest"] == s["active"]["manifest"], "revision-conflict")
            return self.state(status="current", staged=None)
        if s.get("staged") != row:
            data = fetch(self.cfg["feed"], row["package"] + ".zip")
            require(digest(data) == row["package"], "download")
            with TemporaryDirectory(dir=self.home) as tmp:
                package = Path(tmp) / "release.zip"
                package.write_bytes(data)
                target = self.releases / row["sha"]
                if "windows" in self.cfg and not target.exists():
                    # Temp directories can be controller-private on Windows. Copy the
                    # verified tree into a new child inheriting the release root ACL.
                    staged = stage(package, Path(tmp), row["sha"])
                    pending = self.releases / uuid4().hex
                    shutil.copytree(staged, pending, copy_function=shutil.copyfile)
                    verify_install(pending, row["sha"])
                    pending.rename(target)
                else:
                    stage(package, self.releases, row["sha"])
            self.verify(row)
            self.state(staged=row)
        return self.apply(s["active"], row)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("home", type=Path)
    parser.add_argument("command", choices=["once", "watch", "pause", "resume", "pin", "status"])
    parser.add_argument("sha", nargs="?")
    args = parser.parse_args()
    c = Controller(args.home)
    while True:
        with queue_lock(c.home / "controller.lock") as locked:
            if not locked:
                if args.command != "watch":
                    raise SystemExit("controller busy")
            elif args.command == "status":
                s = c.state()
                info = c.gate.status()
                print(
                    json.dumps(
                        dict(
                            channel=c.track,
                            active=s["active"]["sha"],
                            running=info["sha"] if info["fresh"] else None,
                            paused=s["paused"],
                            pin=s["pin"],
                            checked=s.get("checked"),
                            staged=(s.get("staged") or {}).get("sha"),
                            phase=(s["transaction"] or {}).get("phase"),
                            status=s.get("status"),
                            quarantined=s["failed"],
                        )
                    )
                )
            elif args.command in ("pause", "resume", "pin"):
                if args.command == "pin":
                    require(args.sha and SHA.fullmatch(args.sha), "pin")
                c.state(
                    paused=args.command == "pause", pin=args.sha if args.command == "pin" else None
                )
            else:
                try:
                    print(
                        c.tick()["status"] if args.command == "watch" else json.dumps(c.tick()),
                        flush=True,
                    )
                except Exception as error:
                    reason = (
                        str(error)
                        if type(error) is ValueError and len(str(error)) < 40
                        else type(error).__name__
                    )
                    state = c.state(status=reason)
                    print(reason if args.command == "watch" else json.dumps(state), flush=True)
                    if args.command == "once":
                        raise SystemExit(1) from None
        if args.command != "watch":
            break
        time.sleep(15 if c.state()["transaction"] else 900)


if __name__ == "__main__":
    main()
