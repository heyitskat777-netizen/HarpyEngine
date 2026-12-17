"""Verify the stable private Pilot launch contract without importing release code."""

import argparse
import os
import re
import sqlite3
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import time
from uuid import UUID

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from activity_maintenance import RESTART_KIND, SHA, MaintenanceError
from activity_release import MANIFEST, manifest, verify_install
from guarded_storage import HEX, KEY, backup_dir, digest, direct, load, need

CONTRACT_PATH = "harpy-activity-lab/pilot-launch-contract.json"
CONTRACT = {
    "format": 1,
    "pilot_worker": "--pilot-worker",
    "enrollment": "harpy-live-pilot-enrollment-stable-v1",
    "environment": "harpy-live-sol-v2",
    "discord_admission": "authenticated-activity-lease-v1",
    "restart_quiet": "accepted-human-player-post-v1",
}
APP_FILES = frozenset(
    "harpy-activity-lab/" + name
    for name in (
        "mission_lab.py",
        "activity_live_sol.py",
        "activity_pilot_worker.py",
        "activity_background_pilots.py",
        "activity_pilot_period.py",
        "activity_pilot_battle.py",
        "activity_launch_admission.py",
        "activity_maintenance.py",
        "activity_participants.py",
        "discord_session.py",
        "index.html",
    )
)


def verify_contract(root, sha, policy, *, expected_manifest=None, full=False):
    need(isinstance(sha, str) and SHA.fullmatch(sha), "The build identity is invalid.")
    root = direct(Path(root), directory=True)
    files = policy["runtime_files"]
    need(
        root.name == sha
        and isinstance(files, dict)
        and APP_FILES <= files.keys()
        and isinstance(policy["contract_sha256"], str)
        and HEX.fullmatch(policy["contract_sha256"])
        and all(isinstance(value, str) and HEX.fullmatch(value) for value in files.values()),
        "The exact release or protected launcher contract policy is incompatible.",
    )
    raw = direct(root / MANIFEST).read_bytes()
    if expected_manifest is not None:
        need(sha256(raw).hexdigest() == expected_manifest, "The exact staged manifest changed.")
    rows = manifest(raw, sha)
    pin = policy["contract_sha256"]
    need(
        rows.get(CONTRACT_PATH) == pin
        and load(root / CONTRACT_PATH, expected_sha256=pin) == CONTRACT,
        "The release changed the approved Pilot interface.",
    )
    need(
        all(
            rows.get(name) == checksum and digest(root / name) == checksum
            for name, checksum in files.items()
        ),
        "The reviewed Pilot runtime boundary changed.",
    )
    if full:
        verify_install(root, sha)


def enrollment(control, policy):
    pin = policy["enrollment_sha256"]
    need(
        isinstance(pin, str) and HEX.fullmatch(pin),
        "The protected Pilot enrollment pin is invalid.",
    )
    row = load(control / "live-pilot-enrollment-stable.json", expected_sha256=pin)
    ids = row["pilots"]
    need(
        set(row) == {"format", "campaign", "project", "pilots"}
        and row["format"] == CONTRACT["enrollment"]
        and str(UUID(row["campaign"])) == row["campaign"]
        and isinstance(row["project"], str)
        and re.fullmatch(r"proj_[A-Za-z0-9_-]{1,100}", row["project"])
        and isinstance(ids, list)
        and len(ids) == 2
        and all(isinstance(user, str) and re.fullmatch(r"[1-9][0-9]{0,19}", user) for user in ids)
        and len(set(ids)) == 2,
        "The approved pair enrollment does not validate.",
    )
    return row


def authorized_manifest(control, sha, reservation, settings):
    path = direct(control / "maintenance.sqlite3")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        host = db.execute("SELECT sha,reservation FROM host WHERE id=1").fetchone()
        need(
            host is not None and host["reservation"] == reservation,
            "The launch reservation changed.",
        )
        if reservation is None:
            need(
                load(control / "active.json") == {"sha": sha} and host["sha"] in (None, sha),
                "Ordinary launch must use the exact committed release.",
            )
            return None
        need(KEY.fullmatch(reservation), "Malformed launch reservation.")
        journal = load(control / ("op-" + reservation) / "status.json")
        operation = {
            "starting-candidate": "run-candidate",
            "rollback-restored": "run-rollback",
        }.get(journal["phase"])
        need(operation is not None, "The held release is outside its launch phase.")
        entry = db.execute(
            """SELECT h.previous AS source, h.target AS candidate, h.backup_digest,
                      g.seal, g.expires
                 FROM operator_cutover h JOIN operator_task_grant g ON g.hold=h.token
                WHERE h.token=? AND h.phase='sealed' AND g.operation=? AND g.status='claimed'
                  AND g.previous=h.previous AND g.target=h.target
                  AND g.original_epoch=h.epoch AND g.original_pid=h.pid""",
            (reservation, operation),
        ).fetchone()
        selecting_candidate = operation == "run-candidate"
        need(
            entry is not None
            and time() < entry["expires"]
            and entry["backup_digest"] == entry["seal"] == journal["receipt"]
            and (entry["candidate"] if selecting_candidate else entry["source"]) == sha,
            "The native claimed release does not match the requested build.",
        )
    restart = journal.get("operation") == RESTART_KIND
    sealed = backup_dir(Path(settings["backups"]), reservation, restart=restart) / "sealed.json"
    meta = load(sealed, expected_sha256=entry["seal"])
    need(
        (meta["previous"], meta["target"]) == (entry["source"], entry["candidate"]),
        "The claimed rollback seal does not match the release identities.",
    )
    pin = meta["target_manifest" if selecting_candidate else "prior_manifest"]
    need(
        isinstance(pin, str) and HEX.fullmatch(pin),
        "The claimed release manifest pin is incomplete.",
    )
    return pin


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    control = direct(args.control, directory=True)
    cfg = load(control / "host.json")
    need(Path(cfg["releases"]) / args.sha == args.release, "The native launch root changed.")
    settings = cfg["guarded_updater"]
    pin = authorized_manifest(
        control, args.sha, os.environ.get("HARPY_ACTIVITY_RESERVATION"), settings
    )
    policy = settings["stable_pilot_launch"]
    verify_contract(args.release, args.sha, policy, expected_manifest=pin, full=True)
    enrollment(control, policy)


if __name__ == "__main__":
    try:
        main()
    except (
        MaintenanceError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        sqlite3.Error,
    ):
        print("Stable Pilot launch validation failed.", file=sys.stderr)
        raise SystemExit(2) from None
