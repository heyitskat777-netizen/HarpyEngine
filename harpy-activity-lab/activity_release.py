"""Build and verify the integrated Activity runtime, never a GitHub source ZIP."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)

MANIFEST = "activity-release.json"
SDK = "harpy-activity-lab/release-sdk.js"
ROOTS = ("harpy-activity-lab/", "src/girlframe/", "migrations/", "rules/", "tests/", "tools/")
FILES = {"alembic.ini", "pyproject.toml", "uv.lock", "README.md", ".python-version"}
REQUIRED = {
    "harpy-activity-lab/mission_lab.py",
    "harpy-activity-lab/index.html",
    SDK,
    "src/girlframe/__init__.py",
    "rules/registry.json",
    "alembic.ini",
    "uv.lock",
}
# Standalone fixture and trial entry points import these modules from the source
# tree, including their transitive helpers. Keep those modes available in a
# verified install while leaving the rest of verification in the CI checkout.
RUNTIME_HELPERS = {
    "tests/historical_database.py",
    "tests/rules/m3_policy_scenario.py",
    "tests/rules/test_actors.py",
    "tests/rules/test_battle_service.py",
    "tests/rules/test_beneath_service.py",
    "tests/rules/test_mission_service.py",
    "tests/rules/test_physical_operations.py",
    "tests/rules/test_world.py",
    "tests/test_creation.py",
    "tests/test_creation_review.py",
    "tests/test_director_observation.py",
    "tests/test_handler_setup.py",
    "tests/test_inbox.py",
    "tests/test_ledger.py",
    "tests/test_m2_game.py",
    "tests/test_pair_assets.py",
    "tests/test_shared_setup.py",
    "tools/p2_trial_runtime.py",
}
ACTIVITY_VERIFICATION = {
    "build-discord-sdk.cjs",
    "package-lock.json",
    "package.json",
    "verify-character-files.cjs",
    "verify-handler-activity.cjs",
    "verify-mission.cjs",
    "verify-pilot-room.cjs",
    "verify-play-continuity.mjs",
    "verify-soft-turns.cjs",
    "verify_pilot_room.py",
    "verify_soft_turns.py",
    "windows/Test-WindowsActivityTask.ps1",
    "windows/offline-network.py",
    "windows/rehearsal-task.ps1",
    "windows/rehearse_activity.py",
    "windows/verify-presence.cjs",
}
SAFE = re.compile(r"[A-Za-z0-9_.-]+", re.ASCII)
DEVICES = {
    "con",
    "nul",
    "prn",
    "aux",
    *(f"{root}{n}" for root in ("com", "lpt") for n in range(10)),
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def runtime_path(name: str) -> bool:
    parts = name.split("/")
    return (
        (name in FILES or name.startswith(ROOTS))
        and all(
            SAFE.fullmatch(p)
            and p != ".."
            and not p.endswith(".")
            and p.split(".")[0].casefold() not in DEVICES
            for p in parts
        )
        and not any(p in ("__pycache__", "node_modules") for p in parts)
        and Path(name).suffix.lower() not in {".zip", ".db", ".sqlite", ".sqlite3", ".pdf"}
        and not any(p.lower().startswith(".env") for p in parts)
    )


def manifest(raw: bytes, sha: str) -> dict:
    record = json.loads(raw)
    if (
        not SHA.fullmatch(sha)
        or record.get("format") != 1
        or record.get("sha") != sha
        or not isinstance(record.get("files"), dict)
        or not REQUIRED <= record["files"].keys()
        or not all(runtime_path(name) for name in record["files"])
        or len({name.casefold() for name in record["files"]}) != len(record["files"])
    ):
        raise ValueError("Unexpected release format, files or source revision.")
    return record["files"]


def package_path(name: str) -> bool:
    """Select new package contents without narrowing verification of old releases."""
    if not runtime_path(name):
        return False
    if name.startswith(("tests/", "tools/")):
        return name in RUNTIME_HELPERS
    if name.startswith("harpy-activity-lab/"):
        relative = name.removeprefix("harpy-activity-lab/")
        return relative not in ACTIVITY_VERIFICATION and not relative.startswith("test_")
    return True


def verify_install(root: Path, sha: str) -> None:
    root = root.resolve()
    rows = manifest((root / MANIFEST).read_bytes(), sha)
    for name, checksum in rows.items():
        file = root / name
        if file.resolve() != file or digest(file.read_bytes()) != checksum:
            raise ValueError(f"Release content mismatch for {name}.")
    # Extra executable files could shadow code imported by launcher/sys.path.
    actual = {
        file.relative_to(root).as_posix()
        for prefix in ROOTS
        for file in (root / prefix).rglob("*")
        if file.is_file() and "__pycache__" not in file.parts
    }
    if actual != (set(rows) - FILES):
        raise ValueError("The installed release has unexpected runtime files.")


def build(root: Path, sha: str, sdk: Path, output: Path) -> None:
    if not SHA.fullmatch(sha):
        raise ValueError("Build the release from an exact commit SHA.")
    # Archive the exact committed bytes, not Windows line endings or modified local overlays.
    names = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", sha], cwd=root)
    tracked = [name for name in names.decode().split("\0") if package_path(name)]
    data = {
        name: subprocess.check_output(["git", "show", f"{sha}:{name}"], cwd=root)
        for name in tracked
    }
    data[SDK] = sdk.read_bytes()
    raw = json.dumps(
        {"format": 1, "sha": sha, "files": {name: digest(body) for name, body in data.items()}},
        sort_keys=True,
    ).encode()
    manifest(raw, sha)
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, raw)
        for name, body in data.items():
            archive.writestr(name, body)


def stage(package: Path, releases: Path, sha: str) -> Path:
    destination = releases / sha
    with ZipFile(package) as archive, TemporaryDirectory(dir=releases) as temp:
        names = archive.namelist()
        raw = archive.read(MANIFEST)
        rows = manifest(raw, sha)
        if len(names) != len(set(names)) or set(names) != set(rows) | {MANIFEST}:
            raise ValueError("Package contents differ from its manifest.")
        if destination.exists():
            verify_install(destination, sha)
            if (destination / MANIFEST).read_bytes() != raw:
                raise ValueError("Staged local content differs from the verified artifact.")
            return destination
        root = Path(temp) / sha
        root.mkdir()
        (root / MANIFEST).write_bytes(raw)
        for name, checksum in rows.items():
            body = archive.read(name)
            if digest(body) != checksum:
                raise ValueError(f"Package checksum mismatch for {name}.")
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body)
        verify_install(root, sha)
        root.rename(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(Path(__file__).resolve().parents[1], args.sha, args.sdk, args.output)
