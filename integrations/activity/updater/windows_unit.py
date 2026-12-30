"""Windows SCM adapter for one pre-enrolled WinSW unit. Never installs a service."""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep

import psutil
from channel import Controller, queue_lock, require


def wait(probe):
    end = monotonic() + 40
    while monotonic() < end:
        if probe():
            return
        sleep(0.25)
    raise TimeoutError("unit timeout")


def check_restore(c, folder):
    for db in Path(folder).rglob("missions.sqlite3"):
        policy = json.loads(db.with_name("synthetic-policy.json").read_bytes())
        require(Path(policy["sandbox"]) == c.data / db.parent.relative_to(folder), "sandbox")
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            rows = conn.execute("SELECT id,guild_id FROM campaigns").fetchall()
            require(
                [(str(a), str(b)) for a, b in rows]
                == [(str(policy["campaign_id"]), str(policy["guild_id"]))],
                "campaign identity",
            )


def unit(c, action, sha, token):
    import winreg

    config = c.cfg["windows"]
    name = config["service"]
    service = psutil.win_service_get(name)
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, "SYSTEM\\CurrentControlSet\\Services\\" + name
    ) as key:
        image = winreg.QueryValueEx(key, "ImagePath")[0].strip('"')
    require(Path(image).resolve(strict=True) == Path(config["wrapper"]), "service identity")
    state = c.state()
    tx = state["transaction"]
    gate = c.gate.status()
    require(token == (gate["reservation"] or "") == (tx["token"] if tx else ""), "token")
    expected = state["active"]
    if tx and tx["phase"] == "switching" and action in ("ensure", "health"):
        expected = tx["candidate"]
    require(expected["sha"] == sha, "selection")
    c.verify(expected)

    def command(verb):
        subprocess.run(
            [Path(os.environ["SystemRoot"]) / "System32/sc.exe", verb, name],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=8,
        )

    def listener():
        return [
            s
            for s in psutil.net_connections(kind="tcp")
            if s.status == psutil.CONN_LISTEN and s.laddr.port == config["port"]
        ]

    def worker(info):
        parent = psutil.Process(service.pid())
        require(Path(parent.exe()) == Path(config["wrapper"]), "wrapper")
        return any(child.pid == info["pid"] for child in parent.children(recursive=True))

    if action in ("stop", "stop-unit"):
        require(tx and tx["phase"] == "switching" and not gate["inflight"], "drain")
        if service.status() in ("start_pending", "stop_pending"):
            wait(lambda: service.status() in ("running", "stopped"))
        processes = []
        if action == "stop":
            require(worker(gate) and gate["sha"] == sha, "owner")
            with c.gate.transaction() as db:
                require(c.eligible(db, expected, token) == tx["origin"], "generation")
        if service.status() == "running":
            parent = psutil.Process(service.pid())
            processes = [parent, *parent.children(recursive=True)]
            command("stop")
        wait(lambda: service.status() == "stopped" and all(not p.is_running() for p in processes))
        require(not listener() and not psutil.pid_exists(gate["pid"]), "unproved stop")
        return {}

    require(action in ("ensure", "health"), "action")
    if c.track == "MAIN":
        path = c.home / "accounting/activity-ai-usage.sqlite3"
        require(path.resolve(strict=True) == path and path.stat().st_nlink == 1, "accounting")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("SELECT day,campaign,attempts FROM ai_daily_attempts LIMIT 0")
    if action == "ensure" and service.status() == "stopped":
        wait(lambda: not c.gate.status()["fresh"])
        # Only the controller writes instructions. The app never reads the control DB.
        plan = c.home / "launch.json"
        tmp = plan.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sha=sha, token=token, manifest=expected["manifest"])))
        tmp.replace(plan)
        command("start")

    def ready():
        info = c.gate.status()
        return (
            service.status() == "running"
            and info["fresh"]
            and info["sha"] == sha
            and info["reservation"] == (token or None)
            and worker(info)
            and [(s.pid, s.laddr.ip) for s in listener()] == [(info["pid"], "127.0.0.1")]
        )

    wait(ready)
    info = c.gate.status()
    require(c.gate.campaign_storage(info["epoch"]).root == c.data, "campaign")
    return dict(epoch=info["epoch"], pid=info["pid"])


if __name__ == "__main__":
    action, sha, token = sys.argv[1:]
    with queue_lock(Path("unit.lock")) as acquired:
        require(acquired, "adapter busy")
        result = unit(Controller(Path.cwd()), action, sha, token)
        print(json.dumps(dict(ok=True, action=action, sha=sha, token=token, **result)))
