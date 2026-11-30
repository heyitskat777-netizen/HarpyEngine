"""Shard the normal Foundation collection by test file and verify exact coverage."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

SHARDS = 8


def bucket(node: str) -> int:
    path = node.split("::", 1)[0]
    return int.from_bytes(hashlib.sha256(path.encode()).digest()[:8]) % SHARDS


def verify(directory: Path, sha: str) -> None:
    inventory = None
    for shard in range(SHARDS):
        row = json.loads((directory / f"shard-{shard}.json").read_text(encoding="utf-8"))
        current = row["inventory"]
        if (
            row["sha"] != sha
            or row["shard"] != shard
            or current != sorted(set(current))
            or (inventory is not None and current != inventory)
        ):
            raise ValueError(f"Shard {shard} reported inconsistent collection or provenance.")
        inventory = current
        expected = [node for node in current if bucket(node) == shard]
        if not expected or row["selected"] != expected:
            raise ValueError(f"Shard {shard} did not cover its exact assignment.")
        report = ElementTree.parse(directory / f"shard-{shard}.xml").getroot()
        suite = report.find("testsuite")
        if (
            suite is None
            or int(suite.attrib["tests"]) != len(expected)
            or any(int(suite.attrib[key]) for key in ("failures", "errors"))
        ):
            raise ValueError(f"Shard {shard} did not finish its exact assignment successfully.")
    print(f"Verified all {len(inventory or [])} collected Foundation tests across {SHARDS} shards.")


def run(shard: int, directory: Path) -> int:
    import pytest

    if shard not in range(SHARDS):
        raise ValueError("Unexpected Foundation shard.")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()

    class Partition:
        @pytest.hookimpl(trylast=True)
        def pytest_collection_modifyitems(self, config, items):
            inventory = sorted(item.nodeid for item in items)
            selected = [item for item in items if bucket(item.nodeid) == shard]
            deselected = [item for item in items if bucket(item.nodeid) != shard]
            config.hook.pytest_deselected(items=deselected)
            items[:] = selected
            record = {
                "sha": sha,
                "shard": shard,
                "inventory": inventory,
                "selected": sorted(item.nodeid for item in selected),
            }
            (directory / f"shard-{shard}.json").write_text(json.dumps(record), encoding="utf-8")

    return pytest.main(
        ["-q", f"--junitxml={directory / f'shard-{shard}.xml'}"],
        plugins=[Partition()],
    )


if __name__ == "__main__":
    action, first, second = sys.argv[1:]
    if action == "run":
        sys.exit(run(int(first), Path(second)))
    if action != "verify" or not re.fullmatch(r"[0-9a-f]{40}", second):
        raise SystemExit("Expected run SHARD OUTPUT or verify REPORTS SHA.")
    verify(Path(first), second)
