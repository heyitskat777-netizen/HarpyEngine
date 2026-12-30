"""Select Foundation pytest targets from the same comparison as the static checks."""

from pathlib import Path

CORE = (
    "tests/test_ledger.py::test_m1_005_same_callsign_two_campaigns_and_user_are_isolated",
    "tests/test_ledger.py::test_m1_007_008_duplicate_restart_and_changed_payload_no_rng",
    "tests/test_ledger.py::test_failure_before_commit_rolls_back_everything",
    "tests/test_ledger.py::test_safety_pause_persists_self_clear_only_and_replay_works",
)
WORKFLOWS = {
    "src/girlframe/__init__.py": "tests/test_presence.py",
    "src/girlframe/engine/m3_missions.py": "tests/rules/test_missions.py",
    "src/girlframe/services/m3_missions.py": "tests/rules/test_mission_service.py",
    "src/girlframe/discord_adapter/m3_missions.py": "tests/rules/test_mission_ui.py",
    "src/girlframe/services/m3_dogrunner_dress.py": "tests/rules/test_handler_plays.py",
    "src/girlframe/services/m3_handler_plays.py": "tests/rules/test_handler_plays.py",
    "src/girlframe/discord_adapter/m3_handler_plays.py": "tests/rules/test_handler_play_routes.py",
    "tools/focused_foundation.py": "tests/test_focused_foundation.py",
    ".github/workflows/ci.yml": "tests/test_focused_foundation.py",
    "tools/check_repository.py": "tests/test_repository_check.py",
}
SHARED = {".python-version", "uv.lock", "pyproject.toml", "alembic.ini", ".github/ci-tests.txt"}


def select(paths, *, release=False, root=Path(".")):
    """Return targets and reasons. Keep the standing packet for releases and unknown risk."""
    targets = dict.fromkeys(CORE, "isolation, idempotency, rollback and safety")
    fallback = "main release" if release else ""
    if not paths and not release:
        fallback = "empty comparison"
    for path in paths:
        if "\n" in path or "\r" in path:
            raise ValueError("Line breaks in changed paths require manual review")
        file = root / path
        if path.startswith("tests/") and file.match("test_*.py") and file.is_file():
            targets[path] = "changed test"
        elif path in WORKFLOWS:
            targets.setdefault(WORKFLOWS[path], path)
        elif path in SHARED or path.startswith(("src/", "tests/", "migrations/", "rules/")):
            if path.startswith("src/girlframe/") and path.endswith(".py"):
                for folder in ("tests", "tests/rules"):
                    candidate = f"{folder}/test_{file.stem}.py"
                    if (root / candidate).is_file():
                        targets.setdefault(candidate, path)
            fallback = fallback or f"shared input or unmapped change: {path}"

    if fallback:
        packet = (root / ".github/ci-tests.txt").read_text().splitlines()
        entries = [line.strip() for line in packet if line.strip() and not line.startswith("#")]
        if not entries:
            raise ValueError("The standing Foundation packet is empty")
        for entry in entries:
            targets.setdefault(entry, fallback)

    # A changed file can already have individual nodes in the standing packet.
    selected = {}
    for target, reason in sorted(targets.items()):
        path, _, node = target.partition("::")
        if not path.startswith("tests/") or ".." in Path(path).parts or not (root / path).is_file():
            raise ValueError(f"Check the missing or invalid Foundation target: {target!r}")
        if not node or path not in targets:
            selected[target] = reason
    return selected
