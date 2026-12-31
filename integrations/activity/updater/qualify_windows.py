"""Use only in a fresh, owner-provisioned offline Windows VM."""

import json
import subprocess
import sys
from pathlib import Path

import channel as c


def main(home):
    cfg = json.loads((home / "policy.json").read_bytes())
    c.require(
        sys.platform == "win32"
        and cfg["channel"] == "BETA"
        and cfg["windows"]["service"] == "HarpyDisposableQualification"
        and cfg["windows"]["args"] == ["--campaign", "qualification"]
        and Path(cfg["feed"]) == home / "feed"
        and not (home / "controller.sqlite3").exists()
        and not any((home / "campaign").iterdir()),
        "fresh qualification only",
    )

    def cli(command):
        return subprocess.check_output([sys.executable, c.__file__, home, command], timeout=300)

    # First cycle starts the enrolled prior worker with automatic selection paused.
    c.require(json.loads(cli("once"))["status"] == "paused", "initial")
    controller = c.Controller(home)
    before = controller.gate.status()
    expected = controller.latest()
    c.require(expected["sha"] != before["sha"], "distinct candidate")
    cli("resume")
    try:
        result = json.loads(cli("once"))
        after = controller.gate.status()
        c.require(
            result["status"] == "applied"
            and after["fresh"]
            and not after["reservation"]
            and after["sha"] == expected["sha"]
            and after["epoch"] != before["epoch"],
            "replacement health",
        )
        print("Qualified private service replacement", after["sha"])
    finally:
        cli("pause")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
