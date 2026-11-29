"""Regression selection follows affected workflows and fails broad."""

import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    scope = import_module("tools.ci_change_scope")
finally:
    sys.path.pop(0)


def scoped(*paths: str) -> scope.Plan:
    return scope.plan_for_paths(ROOT, scope.Plan("a" * 40, "b" * 40), set(paths))


def test_documentation_has_an_explicit_non_runtime_plan():
    plan = scoped("docs/DEVELOPMENT_WORKFLOW.md", "harpy-activity-lab/README.md")
    assert plan.mode == "documentation"
    assert not plan.suites and not plan.browser and plan.reasons


def test_activity_only_comms_change_measures_engine_and_both_activity_boundaries():
    plan = scoped("harpy-activity-lab/communications-ui.js")
    assert plan.mode == "changed"
    assert set(plan.suites) == set(scope.SUITES)
    assert "tests/test_bonds.py" in plan.suites["engine"]
    assert "harpy-activity-lab/test_member_communications.py" in plan.suites["activity"]
    assert (
        "integrations/activity/tests/test_managed_activity_recovery.py"
        in plan.suites["integration"]
    )
    assert plan.browser == [scope.DELIVERY]


@pytest.mark.parametrize(
    "path",
    [
        "src/girlframe/engine/bonds.py",
        "src/girlframe/services/session_zero.py",
        "src/girlframe/services/m3_janus.py",
        "src/girlframe/services/sheet_portrayal.py",
    ],
)
def test_engine_changes_map_to_dependent_activity_suites(path):
    plan = scoped(path)
    assert plan.mode == "changed"
    assert set(plan.suites) == set(scope.SUITES)
    assert scope.SMOKE in plan.browser


def test_renames_and_deletions_use_both_old_and_new_areas():
    raw = (
        b"R100\0harpy-activity-lab/communications-ui.js\0docs/old-comms.md\0"
        b"D\0src/girlframe/services/m3_janus.py\0"
    )
    plan = scoped(*scope.changed_paths(raw))
    assert plan.mode == "changed"
    assert {
        "private Inbox, Comms and reminders",
        "specialist Plays, Core ownership and recovery",
    } <= (plan.areas.keys())
    assert {"tests/rules/test_janus_core_service.py", "tests/test_bonds.py"} <= set(
        plan.suites["engine"]
    )
    assert {scope.SMOKE, scope.DELIVERY} <= set(plan.browser)


def test_unknown_runtime_or_empty_diff_broadens_rather_than_skips():
    for plan in (
        scoped("src/girlframe/services/future_runtime.py"),
        scoped("tests/test_removed.py"),
        scoped("src/girlframe/services/m2_game.py"),
        scoped(),
    ):
        assert plan.mode == "full"
        assert plan.suites == {suite: [target] for suite, target in scope.SUITES.items()}
        assert plan.browser and plan.reasons


def test_missing_and_ambiguous_base_and_real_renamed_diff(tmp_path):
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "--quiet")
    git("config", "user.name", "Scope test")
    git("config", "user.email", "scope@example.invalid")
    docs = tmp_path / "docs"
    docs.mkdir()
    old = docs / "old.md"
    old.write_text("Synthetic note\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("mv", "docs/old.md", "docs/new.md")
    git("commit", "-qm", "rename")
    head = git("rev-parse", "HEAD")
    assert scope.compare(tmp_path, base, head).mode == "documentation"
    assert scope.compare(tmp_path, "0" * 40, head).mode == "full"
    assert scope.compare(tmp_path, "5" * 40, head).mode == "full"
    assert scope.compare(tmp_path, head, head).mode == "full"
    git("checkout", "--quiet", "--detach", base)
    assert scope.compare(tmp_path, head, base).mode == "full"
    with pytest.raises(SystemExit, match="Candidate HEAD changed"):
        scope.compare(tmp_path, base, head)


@pytest.mark.parametrize("raw", [b"R100\0old.py\0", b"U\0bad.py\0", b"M\0../bad.py\0"])
def test_ambiguous_diff_never_maps_to_empty(raw):
    with pytest.raises(ValueError):
        scope.changed_paths(raw)


def test_every_named_area_has_existing_tests_and_a_real_browser_harness():
    assert (ROOT / scope.BROWSER_CMD).is_file()
    for area in scope.AREAS.values():
        for name in scope.SUITES:
            for pattern in getattr(area, name):
                assert scope.expand(ROOT, (pattern,)), pattern
