"""Regression coverage for the PR vs. release selection boundary."""

from pathlib import Path
from runpy import run_path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SELECTOR = run_path(str(ROOT / "tools/focused_foundation.py"))
select = SELECTOR["select"]


def test_changed_mission_tests_run_on_pr_and_service_only_changes():
    mission = "tests/rules/test_mission_service.py"
    service = "src/girlframe/services/m3_missions.py"
    assert select([service], root=ROOT)[mission] == service
    assert select([service, mission], root=ROOT)[mission] == "changed test"
    changed = select(["tests/test_ledger.py"], root=ROOT)
    assert "tests/test_ledger.py" in changed
    assert not any(node.startswith("tests/test_ledger.py::") for node in changed)


def test_updater_keeps_core_on_pr_and_standing_packet_on_release():
    paths = ["harpy-activity-lab/activity_updater.py"]
    assert set(select(paths, root=ROOT)) == set(SELECTOR["CORE"])
    release = select(paths, root=ROOT, release=True)
    packet = (ROOT / ".github/ci-tests.txt").read_text().splitlines()
    for line in packet:
        if line and not line.startswith("#"):
            assert line in release or line.partition("::")[0] in release


def test_removed_test_or_unmapped_engine_change_keeps_fallback():
    for path in ("tests/test_removed_example.py", "src/girlframe/unknown_shared.py"):
        reasons = select([path], root=ROOT)
        assert path not in reasons
        assert any(path in reason for reason in reasons.values())


def test_missing_mapped_coverage_fails_closed(tmp_path):
    with pytest.raises(ValueError, match="missing or invalid"):
        select(["src/girlframe/services/m3_missions.py"], root=tmp_path)
