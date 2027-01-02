"""One attended #70 legacy admission quarantine. No completion, replay or launch."""

import argparse
import hashlib
import os
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from types import SimpleNamespace

HELPER = "2c459f9c44a4c4f7a4ef05cfcd1e667bfa7bab8613c2f08ace9024195ef3f20a"
ACTION = "quarantine-one-unknown-legacy-admission-never-replay"
PROOFS = ("isolation", "effects", "nonreplay")


INBOX = "cc76ae9cad94b996396685574c8ec7fee89afa2756f3030b0bf487a88f23403c"


def hold_policy():
    file = Path(__file__).resolve().with_name("inbox_hold.py")
    raw = read(file)
    need(digest(raw) == INBOX, "inbox policy changed")
    policy = type(sys)("inbox_hold")
    policy.__file__ = str(file)
    exec(compile(raw, str(file), "exec"), policy.__dict__)  # noqa: S102 - pinned kit bytes
    return policy


def helper():
    path = Path(__file__).resolve().with_name("recover.py")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != HELPER:
        raise ValueError("reviewed helper changed")
    mod = type(sys)("recovery")
    mod.__file__ = str(path)
    exec(compile(raw, mod.__file__, "exec"), mod.__dict__)  # noqa: S102 - pinned source bytes only
    return mod


r = helper()
need, digest, encode, load, read = r.require, r.sha, r.encode, r.load, r.read


def screen(db, store, report):
    """Fail closed on replayable work. Index existing native holds without changing them."""
    r.integrity(db)
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}

    def hold(kind, identity):
        report["holds"].append([kind, digest(encode([store, identity]))])

    if Path(store).name == "missions.sqlite3":
        need(
            {
                "commands_inbox",
                "events",
                "external_effects",
                "delivery_outbox",
                "director_runs",
                "director_shadow",
            }
            <= tables,
            "incomplete campaign schema",
        )
        report["campaigns"] += 1
    for table in ("delivery_outbox", "external_effects", "director_runs"):
        if table in tables:
            need(
                not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone(),
                f"review {table} separately",
            )
    if "commands_inbox" in tables:
        for key, result in db.execute("SELECT interaction_key,outcome_json FROM commands_inbox"):
            need(key and load(result) is not None, "missing command receipt")
            report["receipts"] += 1
    if "events" in tables:
        # #70 may retry automatic Bond work. An unknown or unavailable dispatch cannot pass.
        for campaign, kind, key, body, index in db.execute("""
            SELECT campaign_id,kind,command_key,payload_json,event_index FROM events
            WHERE kind IN ('activity.ai_pilot_bond_work','character.live_bond_ai_response')
            OR kind GLOB 'activity.handler_*_chosen' OR kind GLOB 'activity.handler_*_released'
            OR kind GLOB 'activity.handler_*_disclosed' OR kind GLOB 'activity.handler_*_claimed'
        """):
            if kind.startswith("activity.handler_"):
                prefix, _, grant = key.partition(":")
                need(prefix == kind and grant, "unknown Handler work")
                base = kind.rsplit("_", 1)[0]
                name = base.removeprefix("activity.handler_")
                command = {
                    "discovery": "handler-discovery:",
                    "observation": "handler-observation:",
                    "flirt_brief": "handler-high-flirt-brief:",
                }.get(name, "handler-deferred-" + name + ":") + grant
                need(
                    db.execute(
                        "SELECT 1 FROM events WHERE campaign_id=? AND kind=? AND command_key=?",
                        (campaign, base + "_closed", base + "_closed:" + grant),
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM commands_inbox WHERE campaign_id=? AND interaction_key=?",
                        (campaign, command),
                    ).fetchone(),
                    "unsettled deferred Handler dispatch",
                )
            else:
                if index == 1:
                    need(
                        db.execute(
                            "SELECT 1 FROM events WHERE campaign_id=? AND kind=? "
                            "AND command_key=? AND event_index=0",
                            (campaign, kind, key),
                        ).fetchone(),
                        "unpaired Bond outcome",
                    )
                    continue
                pair = list(
                    db.execute(
                        "SELECT payload_json FROM events WHERE campaign_id=? AND kind=? "
                        "AND command_key=? AND event_index=1",
                        (campaign, kind, key),
                    )
                )
                need(index == 0 and len(pair) == 1, "unresolved Bond attempt")
                claim, done = load(body), load(pair[0][0])
                need(
                    claim.get("status") == "drafting"
                    and claim.get("attempt") == key
                    and done.get("status") == "ready"
                    and all(done.get(k) == v for k, v in claim.items() if k != "status"),
                    "retryable Bond attempt",
                )
                if kind == "activity.ai_pilot_bond_work":
                    choice = done["result"]
                    if choice.get("stance") == "wait" or (
                        "option" in choice and choice["option"] is None
                    ):
                        continue
                    receipt = claim["work"] + ":apply"
                else:
                    if not claim["automatic"] or done["reply"]["stance"] == "wait":
                        continue
                    receipt = "ai-bond-response:" + claim["request"]
                need(
                    db.execute(
                        "SELECT 1 FROM commands_inbox WHERE campaign_id=? AND interaction_key=?",
                        (campaign, receipt),
                    ).fetchone(),
                    "unfiled automated Bond choice",
                )
    if "director_shadow" in tables:
        for campaign, scene, identity, raw in db.execute(
            "SELECT campaign_id,scene_id,id,body_json FROM director_shadow"
        ):
            item = load(raw)
            if item.get("record_type") == "activity_pilot_choice_attempt":
                hold("pilot-once", identity)
            if item.get("record_type") == "activity_pilot_wake" and item.get("state") == "claimed":
                outcome = db.execute(
                    "SELECT body_json FROM director_shadow "
                    "WHERE campaign_id=? AND scene_id=? AND id=?",
                    (campaign, scene, identity + ":outcome"),
                ).fetchone()
                if not outcome:
                    hold("pilot-claimed", identity)
                else:
                    need(load(outcome[0]).get("state") == "done", "contradictory Pilot outcome")
    if "notices" in tables:
        for rec, finished, outcome, kind, channel, msg, cleanup in db.execute(
            "SELECT rowid,finished,outcome,kind,dm_channel,dm_message,cleanup_outcome FROM notices"
        ):
            need(finished == 1, "queued or retryable notice")
            need(
                (channel is None) == (msg is None) and (msg is None or outcome == "sent"),
                "conflicting notification evidence",
            )
            need(
                outcome in (None, "sent", "skipped", "unconfirmed", "unavailable"),
                "unknown notice state",
            )
            persistent = kind in (
                "communication",
                "daily_digest",
                "scene_update",
                "scene_activity",
                "scene_reminder",
            )
            if outcome == "sent" and msg is not None and channel is not None and not persistent:
                if cleanup is None and "cleanup" in report:
                    need(
                        Path(store).match("activity-inbox-notices-*.sqlite3"),
                        "unexpected notice store",
                    )
                    row = db.execute(
                        "SELECT campaign,kind,record,recipient,created,next_attempt,"
                        "finished,outcome,dm_channel,dm_message,cleanup_outcome,"
                        "first_attempt FROM notices WHERE rowid=?",
                        (rec,),
                    ).fetchone()
                    need(all(row[:4]) and channel and msg, "incomplete cleanup identity")
                    report["cleanup"].append(
                        [digest(encode([store, *row[:4]])), digest(encode([store, *row]))]
                    )
                    hold("inbox-cleanup-unknown", list(row[:4]))
                else:
                    need(cleanup in ("removed", "unavailable"), "notice cleanup can retry")
            if outcome in (None, "unconfirmed", "unavailable") or cleanup == "unavailable":
                hold("notice-finished-uncertain", rec)
            report["finished_notices"] += 1
    if "ai_daily_attempts" in tables:
        for day, campaign, count in db.execute(
            "SELECT day,campaign,attempts FROM ai_daily_attempts"
        ):
            need(type(count) is int and count >= 0, "invalid provider accounting")
            if count:
                hold("accounting-only", [day, campaign, count])
    if "ai_provider_attempts" in tables:
        need(
            not db.execute("SELECT 1 FROM ai_provider_attempts").fetchone(),
            "unexpected provider journal",
        )
    for table in ("handler_scene_turns", "handler_opening_replies", "ordinary_handler_replies"):
        if table in tables:
            for rowid, status in db.execute(f"SELECT rowid,status FROM {table}"):
                need(
                    status
                    in (
                        "blocked",
                        "waiting",
                        "invalid",
                        "committed",
                        "clarified",
                        "aside",
                        "held",
                        "unconfirmed",
                    ),
                    "pending, claimed or unclassified Handler work",
                )
                if status in ("held", "unconfirmed", "blocked", "invalid"):
                    hold(table, rowid)
    if "scene_work" in tables:
        for identity, kind, revision, payload, key, status, draft in db.execute(
            """SELECT id,kind,revision,payload,generation_key,generation_status,draft
                   FROM scene_work WHERE result IS NULL"""
        ):
            data = load(payload)
            need(
                kind in ("opening", "reply")
                and revision == 0
                and key is None
                and status is None
                and draft is None
                and not data.get("allow_private_handler_reply")
                and not data.get("allow_handler_escalation"),
                "unresolved automated or changed scene work",
            )
            if "ordinary_handler_replies" in tables:
                need(
                    not db.execute(
                        "SELECT 1 FROM ordinary_handler_replies WHERE work_id=?", (identity,)
                    ).fetchone(),
                    "separate Handler claim",
                )
            if "dialogue" in tables:
                need(
                    not db.execute(
                        "SELECT 1 FROM dialogue WHERE request_key IN (?,?)",
                        ("scene-work:" + identity + ":gm", "scene-work:" + identity + ":handler"),
                    ).fetchone(),
                    "scene filing contradiction",
                )
            if "private_messages" in tables:
                need(
                    not db.execute(
                        "SELECT 1 FROM private_messages WHERE request_key=?",
                        ("ordinary-handler:" + identity,),
                    ).fetchone(),
                    "private receipt conflict",
                )
            need(
                not any(k == "owner-review-unchanged" for k, _ in report["holds"]),
                "additional unresolved scene",
            )
            hold("owner-review-unchanged", identity)


def blank(*, inbox=False):
    return {
        **({"cleanup": []} if inbox else {}),
        "campaigns": 0,
        "receipts": 0,
        "finished_notices": 0,
        "holds": [],
    }


def finalize(report):
    report["holds"].sort()
    if "cleanup" in report:
        report["cleanup"].sort()
        need(
            len(report["cleanup"]) == len({k for k, _ in report["cleanup"]}) == 6,
            "expected six distinct unknown cleanups",
        )
        need(
            sum(k == "owner-review-unchanged" for k, _ in report["holds"]) == 1,
            "owner review item changed or missing",
        )


def inventory(directory, stores, *, inbox=False):
    report = blank(inbox=inbox)
    for store, entry in sorted(stores.items()):
        if entry["kind"] == "sqlite":
            file = r.direct(directory / "stores" / store)
            with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                screen(db, store, report)
    need(report["campaigns"], "no campaign stores")
    finalize(report)
    return report


def decision(case, plan, report):
    proofs = {name: read(case / (name + ".proof")) for name in PROOFS}
    need(
        all(x.strip() for x in proofs.values()) and len(set(proofs.values())) == len(PROOFS),
        "distinct maintenance and effect evidence required",
    )
    index = {
        "operation": plan["operation"],
        "plan": digest(encode(plan)),
        "inventory": digest(encode(report)),
        "origin": "unknown",
        "outcome": "unknown",
        "writers": "absent-and-startup-inhibited",
        "replayable_uncertainties": 0,
        "residual_effects": "held-no-replay",
        "proofs": {k: digest(v) for k, v in proofs.items()},
    }
    action = ACTION
    startup = {}
    if "cleanup" in report:
        policy = hold_policy()
        action = policy.ACTION
        result = policy.verify(r, Path(plan["control"]), case, plan, report)
        index["startup_sha256"] = result["installation"]
        startup["startup"] = result
        need(
            not set(index["proofs"].values()).intersection(result["evidence"].values()),
            "duplicate independent evidence",
        )
    need(encode(load(read(case / "review.json"))) == encode(index), "review incomplete or changed")
    return {
        **startup,
        "action": action,
        "plan": plan,
        "inventory": report,
        "review": index,
        "status": "quarantined",
        "retry": False,
        "tool": digest(read(Path(__file__).resolve())),
    }


def authorization(case, op, pin, action):
    source = read(case / "owner-authorization.txt")
    binding = {"decision": pin, "operation": op, "action": action, "source_sha256": digest(source)}
    need(
        source.strip() and load(read(case / "owner.json")) == binding,
        "specific quarantine approval required",
    )
    return binding


def migrate(native, control, case, op, approval=None, *, inbox=False):
    """No approved digest means verify only. Recheck all evidence inside the write fence."""
    r.direct(control)
    r.direct(case)
    path = r.direct(control / "maintenance.sqlite3")
    stat = path.stat()
    settings = read(control / "host.json")
    cfg = load(settings)
    runtime, releases = [r.direct(Path(cfg[k])) for k in ("runtime", "releases")]
    need(
        cfg["activity_port"] == 8799
        and all(
            not case.is_relative_to(p) and not p.is_relative_to(case)
            for p in (runtime, control, releases)
        ),
        "unexpected paths or port",
    )
    with ExitStack() as locks:
        for name in ("watch.lock", "queue.lock"):
            need(locks.enter_context(native.queue_lock(r.direct(control / name))), "updater busy")
        locks.enter_context(r.exclude_listener())
        with native.Gate.transaction(SimpleNamespace(path=path)) as db:
            host, storage = r.validate(db, op, runtime, native)
            gate = r.gate_snapshot(db, path, case, False, native)
            backup, stores = r.backup_runtime(control, cfg, native, storage, case, False)
            (directory,) = case.glob("backup-*")
            checked = blank(inbox=inbox)
            expected = {
                name
                for name in native.source_checksums(runtime)
                if not name.lower().endswith(native.SIDECARS)
            }
            need(expected == stores.keys(), "store inventory changed")
            # The outer stack keeps the database writer exclusions through the gate commit.
            for name, entry in sorted(stores.items()):
                if entry["kind"] == "sqlite":
                    file = r.direct(runtime / name)
                    connection = locks.enter_context(
                        closing(
                            sqlite3.connect(
                                file.as_uri() + "?mode=rw",
                                uri=True,
                                timeout=0,
                                isolation_level=None,
                            )
                        )
                    )
                    connection.execute("BEGIN IMMEDIATE")
                    screen(connection, name, checked)
            finalize(checked)

            def current():
                need(
                    os.path.samestat(stat, path.stat()) and read(control / "host.json") == settings,
                    "control changed",
                )
                active = read(control / "active.json")
                need(load(active) == {"sha": r.OLD}, "active changed")
                for build, pin in r.PINS.items():
                    need(
                        digest(read(releases / build / "activity-release.json")) == pin,
                        "release pin",
                    )
                    native.verify_install(releases / build, build)
                inputs = {
                    "host": digest(settings),
                    "active": digest(active),
                    "runtime": digest(encode(native.source_checksums(runtime))),
                    "tool": HELPER,
                }
                plan = {
                    "operation": op,
                    "releases": r.PINS,
                    "control": str(control),
                    "case": str(case),
                    "pid": host["pid"],
                    "epoch": host["epoch"],
                    "gate": gate,
                    "backup": backup,
                    "inputs": inputs,
                }
                need(read(case / "plan.json") == encode(plan), "gate, runtime or backup changed")
                need(
                    digest(read(case / "maintenance.sqlite3"))
                    == gate
                    == digest(read(case / "restore.sqlite3"))
                    and r.backup_runtime(control, cfg, native, storage, case, False)[0] == backup,
                    "backup drift",
                )
                report = inventory(directory, stores, inbox=inbox)
                need(
                    checked == report and read(case / "inventory.json") == encode(report),
                    "inventory changed",
                )
                return decision(case, plan, report)

            payload = current()
            pin = digest(encode(payload))
            if approval is not None:
                need(pin == approval, "wrong quarantine decision")
                consent = authorization(case, op, pin, payload["action"])
                # Preserve the original UUID and unknown disposition in the immutable transaction.
                r.record(db, dict(payload, approval=pin, owner_receipt=consent))
                need(
                    current() == payload
                    and authorization(case, op, pin, payload["action"]) == consent,
                    "postcondition drift",
                )
            r.windows_absence(host["pid"], native)
    if approval is not None:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            r.integrity(db)
            (row,) = db.execute(f"SELECT id,receipt FROM {r.TABLE}")
            need(
                row[0] == op
                and load(row[1]) == dict(payload, approval=pin, owner_receipt=consent)
                and not db.execute("SELECT 1 FROM inflight").fetchone(),
                "committed state unknown",
            )
    return pin


def prepare(native, control, case, op, *, inbox=False):
    pin = r.run(native, control, case, op, "prepare")
    (directory,) = case.glob("backup-*")
    manifest = native.verified_manifest(directory, load(read(case / "plan.json"))["backup"])
    report = inventory(directory, manifest["stores"], inbox=inbox)
    with (case / "inventory.json").open("xb") as file:
        file.write(encode(report))
        file.flush()
        os.fsync(file.fileno())
    return pin, digest(encode(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "review", "apply"))
    parser.add_argument("control", type=Path)
    parser.add_argument("case", type=Path)
    parser.add_argument("operation")
    parser.add_argument("--approved-digest")
    parser.add_argument("--inbox-hold", action="store_true")
    a = parser.parse_args()
    need(
        sys.platform == "win32"
        and sys.flags.isolated
        and sys.dont_write_bytecode
        and sys.version_info >= (3, 12, 4),
        "use isolated pinned Windows controller Python",
    )
    need((a.mode == "apply") == (a.approved_digest is not None), "approval scope")
    cfg = load(read(r.direct(a.control) / "host.json"))
    need(Path(cfg["python"]) == Path(sys.executable), "controller interpreter mismatch")
    native = r.modules(Path(cfg["releases"]))
    args = (native, a.control, a.case, a.operation)
    if a.mode == "prepare":
        print("plan, inventory", *prepare(*args, inbox=a.inbox_hold))
    else:
        print(a.mode, migrate(*args, a.approved_digest, inbox=a.inbox_hold))


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        TypeError,
        OSError,
        KeyError,
        RuntimeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as exc:
        print(
            "HOLD. Verify the gate before any further action.",
            type(exc).__name__,
            str(exc) if type(exc) is ValueError else "",
            file=sys.stderr,
        )
        sys.exit(2)
