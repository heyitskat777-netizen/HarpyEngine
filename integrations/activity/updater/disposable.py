"""GitHub-hosted Windows only. One fresh VM per case, no real publisher or app identities."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

import channel as c
import qualify_windows
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = "fd443cb403866e23086a858598487f6acd483c80"
HERE = Path(__file__).resolve().parent
LAB = Path("C:/HarpyQualification")
HOME = LAB / "home"
UNIT = "HarpyDisposableQualification"
PORT = 18799
STORE = "playtest-campaigns/qualification/missions.sqlite3"


def prepare(head):
    from activity_release import build

    root = HERE.parents[2]
    trusted = LAB / "trusted"
    app = trusted / "harpy-activity-lab"
    app.mkdir(parents=True)
    for file in ("activity_release", "activity_maintenance"):
        shutil.copyfile(root / app.name / (file + ".py"), app / (file + ".py"))
    launcher = trusted / "integrations/activity/updater/launch.py"
    launcher.parent.mkdir(parents=True)
    shutil.copyfile(HERE / "launch.py", launcher)
    HOME.mkdir()
    for folder in ("releases", "gate", "accounting", "campaign", "logs", "feed"):
        (HOME / folder).mkdir()
    sdk = LAB / "build/discord-sdk/embedded-app.js"
    for sha in (BASE, head):
        print("Packaging", sha, flush=True)
        build(root, sha, sdk, LAB / (sha + ".zip"))
    old = c.stage(LAB / (BASE + ".zip"), HOME / "releases", BASE)
    package = LAB / (head + ".zip")
    evidence = LAB / "fixture.json"
    evidence.write_bytes(
        c.encode(
            dict(
                channel="BETA",
                sequence=1,
                run="disposable-only",
                sha=head,
                package=c.digest(package.read_bytes()),
                policy=c.TRACKS["BETA"],
                result="qualified",
            )
        )
    )
    key = Ed25519PrivateKey.generate()
    c.publish(HOME / "feed", package, evidence, key.sign)
    policy = dict(
        channel="BETA",
        policy=c.TRACKS["BETA"],
        feed=str(HOME / "feed"),
        publisher=key.public_key().public_bytes_raw().hex(),
        adapter=[sys.executable, "-B", str(HERE / "windows_unit.py")],
        initial=dict(sha=BASE, manifest=c.digest((old / c.MANIFEST).read_bytes())),
        required=[STORE],
        windows=dict(
            service=UNIT,
            wrapper=str(LAB / "Unit.exe"),
            port=PORT,
            args=["--campaign", "qualification"],
        ),
    )
    (HOME / "policy.json").write_bytes(c.encode(policy))
    (LAB / "Unit.xml").write_text(
        f"""<service>
      <id>{UNIT}</id><name>{UNIT}</name><description>Disposable BETA</description>
      <executable>{sys.executable}</executable>
      <arguments>-I -B "{launcher}" "{HOME}"</arguments>
      <workingdirectory>{HOME}</workingdirectory>
      <logpath>{HOME / "logs"}</logpath><log mode="append"/>
      <startmode>Manual</startmode>
    </service>""",
        encoding="utf-8",
    )


def cycle():
    result = subprocess.run(
        [sys.executable, "-B", c.__file__, HOME, "once"], capture_output=True, timeout=300
    )
    if result.returncode:
        print(result.stdout.decode(errors="replace")[-1500:])
        result.check_returncode()
    return json.loads(result.stdout)


def check_open(controller, sha):
    info = controller.gate.status()
    c.require(info["sha"] == sha and info["fresh"] and not info["reservation"], "gate")
    c.require(controller.state()["active"]["sha"] == sha, "pointer")
    with closing(HTTPConnection("127.0.0.1", PORT, timeout=15)) as client:
        client.request("GET", "/")
        reply = client.getresponse()
        c.require(reply.status == 200 and b"<html" in reply.read().lower(), "Activity HTTP")
    controller.gate.finish_work(controller.gate.begin_work())
    with closing(
        sqlite3.connect((HOME / "campaign" / STORE).as_uri() + "?mode=ro", uri=True)
    ) as db:
        c.require(db.execute("PRAGMA quick_check").fetchone() == ("ok",), "store")
        return db.execute("SELECT id FROM campaigns").fetchone()[0]


def interruption(head):
    c.require(cycle()["status"] == "paused", "initial service")
    controller = c.Controller(HOME)
    original = controller.gate.status()
    identity = check_open(controller, BASE)
    ledger = HOME / "accounting/attempts"
    ledger.write_text("spent,unknown")
    marker = HOME / "campaign/restore-marker"
    marker.write_text("original")
    controller.state(paused=False)
    # Pause at the candidate's real held health check in this test process only.
    with subprocess.Popen([sys.executable, "-B", __file__, "hold"]) as updater:
        try:
            deadline = time.monotonic() + 240
            while not (LAB / "held").exists():
                c.require(updater.poll() is None and time.monotonic() < deadline, "held start")
                time.sleep(0.25)
            held = controller.gate.status()
            c.require(held["sha"] == head and held["reservation"] and held["fresh"], "candidate")
            marker.write_text("candidate")
            ledger.write_text("spent,unknown,pending")
        finally:
            if updater.poll() is None:
                updater.terminate()
                updater.wait(timeout=10)
    result = cycle()
    c.require(result["status"] == "rolled-back" and head in result["failed"], "rollback")
    c.require(controller.gate.status()["epoch"] != original["epoch"], "new process")
    c.require(check_open(controller, BASE) == identity, "campaign identity")
    c.require(marker.read_text() == "original", "restored campaign")
    c.require(ledger.read_text() == "spent,unknown,pending", "accounting")
    print(
        "PASS interrupted updater, previous service reopened, HTTP 200, campaign restored, "
        "accounting retained",
        BASE,
    )


def hold(head):
    from unittest.mock import patch

    healthy = c.Controller.healthy

    def barrier(controller, release, tx):
        epoch = healthy(controller, release, tx)
        if release["sha"] == head:
            (LAB / "held").touch()
            time.sleep(300)
        return epoch

    with patch.object(c.Controller, "healthy", barrier):
        sys.argv = [c.__file__, str(HOME), "once"]
        c.main()


if __name__ == "__main__":
    c.require(
        sys.platform == "win32"
        and os.getenv("GITHUB_ACTIONS") == "true"
        and os.getenv("HOSTED_KIND") == "github-hosted",
        "disposable VM required",
    )
    head = os.environ["EXPECTED_HEAD"]
    c.require(c.SHA.fullmatch(head) and head != BASE, "checkout")
    mode = sys.argv[1]
    if mode == "prepare":
        prepare(head)
    elif mode == "replace":
        qualify_windows.main(HOME)
        check_open(c.Controller(HOME), head)
        print("PASS real service replacement, HTTP 200, SQLite and write gate", head)
    elif mode == "interrupt":
        interruption(head)
    elif mode == "hold":
        hold(head)
    else:
        raise SystemExit(2)
