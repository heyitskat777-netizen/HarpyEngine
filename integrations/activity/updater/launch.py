"""Dedicated WinSW child, executed with -I -B from a fixed trusted tree."""

import json
import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harpy-activity-lab"))
from activity_maintenance import SHA, Gate
from activity_release import MANIFEST, digest, verify_install


def launch(home):
    policy = json.loads((home / "policy.json").read_bytes())
    plan = json.loads((home / "launch.json").read_bytes())
    sha = plan["sha"]
    gate = home / "gate/maintenance.sqlite3"
    info = Gate(gate).status()
    if not SHA.fullmatch(sha) or (info["reservation"] or "") != plan["token"]:
        raise ValueError("stale launch")
    root = home / "releases" / sha
    if root.resolve() != root or digest((root / MANIFEST).read_bytes()) != plan["manifest"]:
        raise ValueError("release identity")
    verify_install(root, sha)
    contract = root / "harpy-activity-lab/standalone-contract.json"
    if json.loads(contract.read_bytes()) != {"accounting": 1, "held_start": 1}:
        raise ValueError("incompatible Activity")
    args = policy["windows"]["args"]
    if policy["channel"] == "BETA":
        if len(args) != 2 or args[0] != "--campaign" or args[1].startswith("-"):
            raise ValueError("private local campaign required")
        for name in list(os.environ):
            if name.upper() not in {"SYSTEMROOT", "TEMP", "TMP", "WINDIR", "SYSTEMDRIVE"}:
                del os.environ[name]
    elif policy["channel"] != "MAIN" or not {"--discord", "--bound-roster"} <= set(args):
        raise ValueError("managed Activity required")
    os.environ.pop("HARPY_ACTIVITY_RESERVATION", None)
    if plan["token"]:
        os.environ["HARPY_ACTIVITY_RESERVATION"] = plan["token"]
    os.environ.update(
        HARPY_ACTIVITY_GATE=str(gate),
        HARPY_ACTIVITY_BUILD_SHA=sha,
        HARPY_ACTIVITY_ENGINE_ROOT=str(root),
        HARPY_ACTIVITY_RELEASE_ROOT=str(root),
        HARPY_ACTIVITY_RUNTIME_ROOT=str(home / "campaign"),
        HARPY_ACTIVITY_ACCOUNTING_ROOT=str(home / "accounting"),
    )
    # Use release modules only after verification. Do not mix controller helper versions.
    for name in ("activity_maintenance", "activity_release"):
        sys.modules.pop(name, None)
    app = root / "harpy-activity-lab"
    sys.path[0] = str(app)
    sys.argv = [str(app / "mission_lab.py"), *args, "--port", str(policy["windows"]["port"])]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    launch(Path(sys.argv[1]).resolve(strict=True))
