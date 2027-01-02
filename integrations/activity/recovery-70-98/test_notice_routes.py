"""Offline CLI probe. Fake bot, substitute worker counted via real native cleanup claims."""

import asyncio
import contextlib
import hashlib
import io
import os
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from secrets import randbelow

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_hold as hold

if len(sys.argv) == 2:
    for role, sha in list(hold.ROUTES.items()) + [("default", hold.OLD), ("default", hold.NEW)]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH")
        }
        subprocess.run(
            [sys.executable, "-I", "-B", __file__, str(Path(sys.argv[1]) / sha), role],
            check=True,
            env=env,
            timeout=120,
        )
    raise SystemExit(0)


def block(event, args):
    if event == "socket.gethostbyaddr" and args[0] == "127.0.0.1":
        return
    if event in (
        "socket.connect",
        "socket.sendto",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "subprocess.Popen",
        "os.system",
    ):
        raise AssertionError("external access forbidden")


sys.addaudithook(block)
root = Path(sys.argv[1]).resolve()
mode = sys.argv[2]
app = root / "harpy-activity-lab"
sys.path[:0] = [str(app), str(root / "src"), str(root / "tests"), str(root / "tests" / "rules")]
with tempfile.TemporaryDirectory() as tmp:
    runtime = Path(tmp) / "runtime"
    runtime.mkdir()
    cid = str(10**17 + randbelow(10**17))

    os.environ.update(
        HARPY_ACTIVITY_ENGINE_ROOT=str(root),
        HARPY_ACTIVITY_RUNTIME_ROOT=str(runtime),
        HARPY_ACTIVITY_BUILD_SHA=root.name,
        HARPY_ACTIVITY_GATE=str(Path(tmp) / "maintenance.sqlite3"),
        GIRLFRAME_ACTIVITY_DISCORD_CLIENT_ID=cid,
        GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET="fixture",
        GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN="fixture",
    )
    import activity_participants as ap
    import campaign_bot as cb
    import campaign_inbox as ci

    journal = runtime / f"activity-inbox-notices-{cid}-multi-server.sqlite3"
    store = ci.InboxNotices(journal)
    with contextlib.closing(sqlite3.connect(journal)) as db, db:
        for i in range(6):
            db.execute(
                "INSERT INTO notices(campaign,kind,record,recipient,created,next_attempt,"
                "finished,outcome,dm_channel,dm_message) "
                "VALUES('fixture','mission',?,'sample',0,0,1,'sent','sample',?)",
                (str(i), str(i)),
            )

    def digest():
        return hashlib.sha256(journal.read_bytes()).hexdigest()

    before = digest()
    ready = threading.Event()
    seen = []

    class FakeBot:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def start(self, *a):
            seen.append("gateway")
            await asyncio.sleep(0.15)
            ready.set()
            await asyncio.Event().wait()

    cb.SetupBot = FakeBot
    ap.start_observer = lambda *a: threading.Event()

    async def scan(*a, **kw):
        seen.append("scan")

    async def deliver(bot, registry, notices, *a, **kw):
        for _ in range(6):
            item = notices.claim_cleanup()
            assert item
            seen.append("claim")
        assert notices.claim_cleanup() is None

    ci.scan_notices = scan
    ci.deliver_notices = deliver

    class Sink:
        @property
        def buffer(self):
            return self

        def read(self):
            ready.wait(4)
            return b""

    sys.stdin = Sink()
    args = [
        "--discord",
        "--bound-roster",
        "--multi-server",
        "--allow-dm",
        "--port",
        "0",
        "--stop-on-input-close",
    ]
    if mode != "default":
        assert root.name == hold.ROUTES[mode]
        args = hold.arguments(root.name, args)
    sys.argv = [str(app / "mission_lab.py"), *args]
    with contextlib.redirect_stdout(io.StringIO()):
        runpy.run_path(sys.argv[0], run_name="__main__")
    assert ready.is_set() and seen.count("gateway") == 1, seen
    if mode != "default":
        assert seen == ["gateway"] and digest() == before, seen
    else:
        assert seen.count("scan") == 1 and seen.count("claim") == 6 and digest() != before, seen
    print(
        root.name,
        mode,
        "gateway",
        seen.count("gateway"),
        "scan",
        seen.count("scan"),
        "cleanup claims",
        seen.count("claim"),
        "notice DB unchanged",
        digest() == before,
    )
