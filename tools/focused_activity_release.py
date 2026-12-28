"""Select and run the minor release Activity checks for a PR or main push."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ACTIVITY = "harpy-activity-lab/"
INTEGRATION = "integrations/activity/tests/"
INTRO_TEST = ACTIVITY + "test_activity_introduction.py"
SIGNED_LIFECYCLE = INTRO_TEST + "::test_single_intro_closes_once_and_gates_native_first_offer"
EXPECTATION_TEST = ACTIVITY + "test_deferred_handler_expectation.py"
SIGNED_APPROVAL = EXPECTATION_TEST + "::test_signed_expectation_is_an_exact_revocable_handoff[None]"
HANDLER_APPROVAL_FILES = {
    ACTIVITY + "campaign_replies.py",
    ACTIVITY + "deferred_handler_play.py",
    ACTIVITY + "handler_control.py",
    ACTIVITY + "ordinary_handler_reply.py",
}
# Shared UI/HTTP paths need a workflow smoke in addition to matched specific checks.
WORKSPACE = {
    ACTIVITY + "test_handler_pilot_view.py",
    ACTIVITY + "test_campaign_role_access.py",
    ACTIVITY + "test_bot_enrollment.py",
}
UPDATER = {
    ACTIVITY + "test_activity_updater.py",
    ACTIVITY + "test_stage_verified_main.py",
}


def select(paths, *, signed_lifecycle=False):
    tests = set()
    js = False
    for path in paths:
        name = Path(path).name
        if (
            path.startswith((ACTIVITY, INTEGRATION))
            and name.startswith("test_")
            and name.endswith(".py")
        ):
            if Path(path).is_file():
                tests.add(path)
        elif path.startswith(ACTIVITY) and name in (
            "activity_updater.py",
            "activity_maintenance.py",
            "activity_release.py",
            "stage_verified_main.py",
        ):
            tests.update(UPDATER)
        elif path.startswith(ACTIVITY) and name.endswith((".js", ".cjs", ".css", ".html")):
            js = True
            tests.update(WORKSPACE)
        elif path.startswith((ACTIVITY, "src/girlframe/", "integrations/activity/")):
            tests.update(WORKSPACE)
            related = ACTIVITY + "test_" + Path(path).stem + ".py"
            if Path(related).is_file():
                tests.add(related)
        elif path in (
            ".github/workflows/activity-release.yml",
            ".github/workflows/ci.yml",
            "tools/focused_activity_release.py",
        ):
            tests.update(UPDATER)
    if signed_lifecycle and INTRO_TEST not in tests:
        tests.add(SIGNED_LIFECYCLE)
    if EXPECTATION_TEST not in tests and HANDLER_APPROVAL_FILES.intersection(paths):
        tests.add(SIGNED_APPROVAL)
    return sorted(tests), js


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signed-lifecycle", action="store_true")
    args = parser.parse_args()
    base = os.environ["COMPARE_BASE"]
    if len(base) != 40 or not set(base) <= set("0123456789abcdef") or not int(base, 16):
        raise SystemExit("An exact comparison base SHA is required for focused Activity checks.")
    paths = (
        subprocess.check_output(
            ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD"],
        )
        .decode()
        .split("\0")
    )
    tests, js = select(paths, signed_lifecycle=args.signed_lifecycle)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    print(
        f"Activity scope for {head} from {base}: {tests or 'no affected Activity paths'}",
        flush=True,
    )
    if tests:
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *tests, "--junitxml=var/activity-focused.xml"],
            check=True,
        )
    if js:
        for path in paths:
            if path.startswith(ACTIVITY) and Path(path).is_file():
                if path.endswith(".js"):
                    subprocess.run(
                        ["node", "--input-type=module", "--check"],
                        input=Path(path).read_bytes(),
                        check=True,
                    )
                elif path.endswith(".cjs"):
                    subprocess.run(["node", "--check", path], check=True)


if __name__ == "__main__":
    main()
