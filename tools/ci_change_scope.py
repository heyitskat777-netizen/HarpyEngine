"""Plan verifications from the exact base and the candidate integration tree."""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
SUITES = {
    "engine": "tests",
    "activity": "harpy-activity-lab",
    "integration": "integrations/activity/tests",
}
BROWSER_CMD = "harpy-activity-lab/verify-mission.cjs"
SMOKE = "--intake-recovery-check"
REOPEN = "--play-parity-check"
DELIVERY = "--dm-delivery-check"


@dataclass(frozen=True)
class Area:
    paths: tuple[str, ...]
    engine: tuple[str, ...] = ()
    activity: tuple[str, ...] = ()
    integration: tuple[str, ...] = ()
    browser: tuple[str, ...] = ()


# Map writers and their callers, not merely files whose tests happened to change.
# A path can contribute to several areas. Cross-cutting changes use the full gate.
AREAS = {
    "intake and Session Zero": Area(
        (
            "*/creation*.py",
            "*/session_zero.py",
            "*/activity_session_zero.py",
            "*/handler_setup.py",
            "*/shared_setup.py",
            "*/start_dashboard.py",
            "*/starting_status.py",
            "*/starting_requisitions.py",
            "harpy-activity-lab/*enrollment*",
            "harpy-activity-lab/*intake*",
            "harpy-activity-lab/player*setup*",
        ),
        (
            "tests/test_creation*.py",
            "tests/test_session_zero.py",
            "tests/test_handler_setup.py",
            "tests/rules/test_m3_*.py",
            "tests/rules/test_janus*.py",
            "tests/rules/test_requisit*.py",
        ),
        (
            "harpy-activity-lab/test_intake_work.py",
            "harpy-activity-lab/test_bot_enrollment.py",
            "harpy-activity-lab/test_handler_pilot_view.py",
            "harpy-activity-lab/test_campaign_role_access.py",
        ),
        (
            "integrations/activity/tests/test_managed_session_zero.py",
            "integrations/activity/tests/test_managed_campaign_opening.py",
        ),
        (SMOKE,),
    ),
    "Bonds and Mentors": Area(
        (
            "*/bonds.py",
            "*/live_bonds.py",
            "*/m3_actor_bonds.py",
            "*/m3_mentorship.py",
            "*/pair_assets.py",
            "harpy-activity-lab/enrollment_choices.py",
            "harpy-activity-lab/player*setup*",
        ),
        (
            "tests/test_bonds.py",
            "tests/test_creation_review.py",
            "tests/test_session_zero.py",
            "tests/test_pair_assets.py",
            "tests/test_inbox.py",
            "tests/rules/test_*mentor*.py",
            "tests/rules/test_*bond*.py",
            "tests/rules/test_*pair*.py",
        ),
        (
            "harpy-activity-lab/test_intake_work.py",
            "harpy-activity-lab/test_bot_enrollment.py",
            "harpy-activity-lab/test_campaign_inbox.py",
        ),
        ("integrations/activity/tests/test_managed_session_zero.py",),
        (SMOKE,),
    ),
    "specialist Plays, Core ownership and recovery": Area(
        (
            "src/girlframe/*/m3_janus*.py",
            "src/girlframe/*/m3_harpy*.py",
            "src/girlframe/*/m3_gorgon*.py",
            "src/girlframe/*/m3_requisition*.py",
            "src/girlframe/*/m3_leviathan*.py",
            "src/girlframe/*/m3_npc_flirt.py",
            "src/girlframe/services/m3_changeling.py",
            "src/girlframe/services/m3_consume.py",
            "src/girlframe/services/m3_privileges.py",
            "src/girlframe/services/m3_world.py",
            "src/girlframe/services/m3_wyvern.py",
            "harpy-activity-lab/*specialist*",
            "harpy-activity-lab/*battlefield*",
            "harpy-activity-lab/harpy_recovery.py",
            "harpy-activity-lab/gorgon_counter_work.py",
            "harpy-activity-lab/repossession_work.py",
            "harpy-activity-lab/scene_orders.py",
            "harpy-activity-lab/play_catalog.py",
        ),
        (
            "tests/test_director_play_review.py",
            "tests/test_m2_game.py",
            "tests/rules/test_janus*.py",
            "tests/rules/test_*harpy*.py",
            "tests/rules/test_*gorgon*.py",
            "tests/rules/test_*leviathan*.py",
            "tests/rules/test_*wyvern*.py",
            "tests/rules/test_*requisit*.py",
            "tests/rules/test_*world*.py",
            "tests/rules/test_*changeling*.py",
            "tests/rules/test_*consume*.py",
            "tests/rules/test_*npc_flirt*.py",
        ),
        (
            "harpy-activity-lab/test_specialist_work.py",
            "harpy-activity-lab/test_intake_work.py",
            "harpy-activity-lab/test_decision_reliability.py",
            "harpy-activity-lab/test_*battlefield*.py",
            "harpy-activity-lab/test_ai_native_plays.py",
            "harpy-activity-lab/test_alternate_*.py",
        ),
        (
            "integrations/activity/tests/test_managed_activity_recovery.py",
            "integrations/activity/tests/test_activity_signature_off_duty.py",
        ),
        (SMOKE, REOPEN),
    ),
    "Handler-reviewed portrayal": Area(
        (
            "src/girlframe/*/director_dossiers.py",
            "src/girlframe/*/model_adapters.py",
            "src/girlframe/*/sheet_portrayal.py",
            "harpy-activity-lab/facilitator*dossiers*",
            "harpy-activity-lab/p2-desk.js",
            "harpy-activity-lab/p2_scene.py",
        ),
        (
            "tests/test_*dossier*.py",
            "tests/test_m5_activity_batch.py",
            "tests/test_director_activity_scene.py",
            "tests/test_session_zero.py",
        ),
        (
            "harpy-activity-lab/test_facilitator_dossiers.py",
            "harpy-activity-lab/test_ai_native_plays.py",
            "harpy-activity-lab/test_alternate_cast.py",
        ),
        (
            "integrations/activity/tests/test_reviewed_ai_trial_activity.py",
            "integrations/activity/tests/test_managed_campaign_opening.py",
        ),
        (SMOKE, REOPEN),
    ),
    "private Inbox, Comms and reminders": Area(
        (
            "*/inbox.py",
            "harpy-activity-lab/activity_records.py",
            "harpy-activity-lab/campaign_inbox.py",
            "harpy-activity-lab/communications-ui.js",
            "harpy-activity-lab/mail-spool.js",
            "harpy-activity-lab/shift-handover.*",
        ),
        (
            "tests/test_bonds.py",
            "tests/test_inbox.py",
            "tests/test_session_zero.py",
            "tests/test_director_activity_scene.py",
        ),
        (
            "harpy-activity-lab/test_campaign_inbox.py",
            "harpy-activity-lab/test_member_communications.py",
            "harpy-activity-lab/test_campaign_role_access.py",
            "harpy-activity-lab/test_activity_scene_directory.py",
        ),
        (
            "integrations/activity/tests/test_managed_activity_recovery.py",
            "integrations/activity/tests/test_managed_campaign_archive.py",
        ),
        (DELIVERY,),
    ),
    "shared Activity boundary and browser shell": Area(
        (
            "harpy-activity-lab/mission_lab.py",
            "harpy-activity-lab/activity_paths.py",
            "harpy-activity-lab/discord_session.py",
            "harpy-activity-lab/discord_test_host.py",
            "harpy-activity-lab/campaign_registry.py",
            "harpy-activity-lab/index.html",
            "harpy-activity-lab/foundation*",
            "harpy-activity-lab/popup-ui.js",
            "harpy-activity-lab/verify-mission.cjs",
            "harpy-activity-lab/package*.json",
            "harpy-activity-lab/build-discord-sdk.cjs",
            "harpy-activity-lab/mission-desk.*",
        ),
        (
            "tests/test_session_zero.py",
            "tests/test_bonds.py",
            "tests/test_m2_game.py",
            "tests/test_director_activity_scene.py",
            "tests/test_release_recovery.py",
        ),
        ("harpy-activity-lab",),
        ("integrations/activity/tests",),
        (SMOKE, REOPEN, DELIVERY),
    ),
}
CROSS_CUTTING = (
    "src/girlframe/engine/m2.py",
    "src/girlframe/services/m2_game.py",
    "src/girlframe/services/m2_state.py",
    "src/girlframe/database/*",
    "src/girlframe/services/onboarding.py",
    "src/girlframe/services/ledger.py",
    "src/girlframe/__init__.py",
    "src/girlframe/config.py",
    "migrations/*",
    "rules/*",
    ".github/workflows/*",
    ".github/ci-tests.txt",
    "tools/ci_change_scope.py",
    "tools/offline_activity/*",
    "*/conftest.py",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
)


@dataclass
class Plan:
    base: str
    head: str
    mode: str = "changed"
    areas: dict[str, list[str]] = field(default_factory=dict)
    suites: dict[str, list[str]] = field(default_factory=dict)
    browser: list[str] = field(default_factory=list)
    python: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def full(self, reason: str) -> None:
        self.mode = "full"
        self.reasons.append(reason)
        self.suites = {name: [path] for name, path in SUITES.items()}
        self.browser = [SMOKE, REOPEN, DELIVERY]


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE)


def changed_paths(raw: bytes) -> set[str]:
    tokens = iter(raw.decode().split("\0"))
    paths: set[str] = set()
    for status in tokens:
        if status == "":
            if next(tokens, None) is not None:
                raise ValueError("trailing diff data")
            return paths
        if not re.fullmatch(r"(?:[ACMR][0-9]*|D|T)", status):
            raise ValueError("unsupported diff status")
        for _ in range(2 if status.startswith(("R", "C")) else 1):
            path = next(tokens, "")
            if not path or Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError("invalid diff path")
            paths.add(path)
    raise ValueError("incomplete diff")


def documentation(path: str) -> bool:
    return path in {"AGENTS.md", "README.md", "harpy-activity-lab/README.md"} or (
        path.startswith(("docs/", "reports/")) and path.endswith(".md")
    )


def expand(root: Path, paths: tuple[str, ...]) -> list[str]:
    selected = {str(file.relative_to(root)) for pattern in paths for file in root.glob(pattern)}
    return sorted(selected)


def plan_for_paths(root: Path, plan: Plan, paths: set[str]) -> Plan:
    if not paths:
        plan.full("No verifiable file changes; an empty or ambiguous diff cannot qualify.")
        return plan
    plan.python = sorted(p for p in paths if p.endswith(".py") and (root / p).is_file())
    if all(documentation(p) for p in paths):
        plan.mode = "documentation"
        plan.reasons.append(
            "Only documentation changed; runtime suites and browser smoke not selected."
        )
        return plan
    for path in sorted(paths):
        if documentation(path):
            continue
        if any(fnmatchcase(path, glob) for glob in CROSS_CUTTING):
            plan.full(f"Shared runtime, rules, fixtures, or verification policy changed: {path}")
            continue
        matches = [
            name
            for name, area in AREAS.items()
            if any(fnmatchcase(path, glob) for glob in area.paths)
        ]
        for name in matches:
            plan.areas.setdefault(name, []).append(path)
        direct = next(
            (
                name
                for name, prefix in SUITES.items()
                if path.startswith(prefix + "/")
                and Path(path).name.startswith("test_")
                and path.endswith(".py")
            ),
            None,
        )
        if direct and (root / path).is_file():
            if plan.mode != "full":
                plan.suites.setdefault(direct, []).append(path)
            if direct != "engine":
                # Activity test fixtures can also be used by the other Activity suite.
                for name in ("activity", "integration"):
                    plan.suites.setdefault(name, []).append(SUITES[name])
        elif not matches:
            plan.full(f"Unmapped or removed runtime/test path: {path}")
    if plan.mode == "full":
        return plan
    for name in plan.areas:
        area = AREAS[name]
        for suite in SUITES:
            selectors = getattr(area, suite)
            selection = expand(root, selectors)
            if selectors and not selection:
                plan.full(f"Mapped suite {suite!r} for {name!r} no longer resolves.")
                return plan
            if selection:
                plan.suites.setdefault(suite, []).extend(selection)
        plan.browser.extend(area.browser)
    for name, selection in plan.suites.items():
        plan.suites[name] = [SUITES[name]] if SUITES[name] in selection else sorted(set(selection))
    plan.browser = sorted(set(plan.browser))
    if not plan.suites and not plan.browser:
        plan.full("No runtime tests could be mapped.")
    return plan


def compare(root: Path, base: str, head: str, *, force_full: bool = False) -> Plan:
    plan = Plan(base, head)
    if not SHA.fullmatch(head) or git(root, "rev-parse", "HEAD").decode().strip() != head:
        raise SystemExit("Candidate HEAD changed or was not pinned to a commit.")
    if force_full:
        plan.full("Full independent verification was requested.")
        return plan
    if not SHA.fullmatch(base) or base == "0" * 40:
        plan.full("Missing or invalid comparison base.")
        return plan
    try:
        git(root, "merge-base", "--is-ancestor", base, head)
        raw = git(root, "diff", "--name-status", "-z", "--find-renames", base, head, "--")
        paths = changed_paths(raw)
    except (subprocess.CalledProcessError, ValueError):
        plan.full("Comparison base is not a usable ancestor or diff could not be read.")
        return plan
    return plan_for_paths(root, plan, paths)


def report(plan: Plan, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / "ci-change-plan.json").write_text(json.dumps(vars(plan), indent=2) + "\n")
    lines = [f"Commit: {plan.head}", f"Base: {plan.base or '(missing)'}", f"Scope: {plan.mode}"]
    lines += [f"Reason: {reason}" for reason in plan.reasons]
    lines += [f"Area {name}: {', '.join(files)}" for name, files in plan.areas.items()]
    for name in SUITES:
        lines.append(f"{name}: {', '.join(plan.suites.get(name, [])) or 'not selected'}")
    lines.append(f"Browser: {', '.join(plan.browser) or 'not selected'}")
    (output / "ci-scope.txt").write_text("\n".join(lines) + "\n")


def run_suite(plan: Plan, root: Path, suite: str, report_dir: Path) -> None:
    if git(root, "rev-parse", "HEAD").decode().strip() != plan.head:
        raise SystemExit("Verification checkout does not match the plan.")
    if suite == "static":
        if plan.mode == "full":
            commands = [["ruff", "check", "."], ["ruff", "format", "--check", "."], ["mypy"]]
        elif plan.python:
            commands = [
                ["ruff", "check", *plan.python],
                ["ruff", "format", "--check", *plan.python],
            ]
            typed = [path for path in plan.python if path.startswith("src/girlframe/")]
            if typed:
                commands.append(["mypy", *typed])
        else:
            commands = []
        for args in commands:
            subprocess.run([str(Path(sys.executable).with_name(args[0])), *args[1:]], check=True)
    elif suite == "browser" and plan.browser:
        results = {
            check: subprocess.run(["node", BROWSER_CMD, check], check=False).returncode
            for check in plan.browser
        }
        (report_dir / "browser-results.json").write_text(json.dumps(results, indent=2) + "\n")
        if any(results.values()):
            raise SystemExit(
                "One or more selected browser checks failed. See browser-results.json."
            )
    elif selection := plan.suites.get(suite):
        target = report_dir / f"{suite}.xml"
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *selection, f"--junitxml={target}"], check=True
        )
    else:
        raise SystemExit(f"Attempted to run a suite not selected by this plan: {suite}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("var"))
    parser.add_argument("--run", choices=(*SUITES, "browser", "static"))
    args = parser.parse_args()
    root = Path.cwd()
    if args.run:
        plan = Plan(**json.loads((args.output / "ci-change-plan.json").read_text()))
        run_suite(plan, root, args.run, args.output)
    else:
        report(compare(root, args.base, args.head, force_full=args.full), args.output)


if __name__ == "__main__":
    main()
