"""Trusted stage-only Windows entry point; never starts or stops the Activity."""

import argparse
import json
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from activity_updater import EvidencePending, gh, release_evidence, stage_main

REPOSITORY = "heyitskat777-netizen/HarpyEngine"
PREFIX = f"repos/{REPOSITORY}/"


class ArtifactAccessPending(RuntimeError):
    pass


def windows_credential(git: Path) -> str:
    # Never put the secret on a command line, in logs, or in the scheduled task.
    try:
        return _read_credential(git)
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        raise ArtifactAccessPending from None


def _read_credential(git: Path) -> str:
    result = subprocess.run(
        [str(git), "credential", "fill"],
        cwd=git.parent,
        input=f"protocol=https\nhost=github.com\npath={REPOSITORY}.git\n\n".encode(),
        env=os.environ | {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
        capture_output=True,
        timeout=25,
        check=False,
    )
    secret = next(
        (row[9:] for row in result.stdout.splitlines() if row.startswith(b"password=")), b""
    )
    if result.returncode or not secret:
        raise ArtifactAccessPending
    return secret.decode("ascii")


def github(path: str, *, git: Path | None = None) -> bytes:
    if not path.startswith(PREFIX):
        raise ValueError("Unexpected GitHub repository")
    request = Request(
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "HarpyEngine-StageOnly"},
    )
    artifact = path.startswith(PREFIX + "actions/artifacts/") and path.endswith("/zip")
    if artifact:
        if git is None:
            return gh(path)
        # urllib does not forward unredirected headers to the download URL.
        request.add_unredirected_header("Authorization", f"Bearer {windows_credential(git)}")
    try:
        with urlopen(request, timeout=100 if artifact else 25) as response:
            return response.read()
    except HTTPError as error:
        if artifact and error.code in (401, 403, 404):
            # Do not report password-bearing headers or a signed redirect URL.
            raise ArtifactAccessPending from None
        raise RuntimeError(f"GitHub release lookup failed with HTTP {error.code}") from None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--git", type=Path)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--releases", type=Path, required=True)
    args = parser.parse_args()
    sha = None

    def api(path):
        nonlocal sha
        raw = github(path, git=args.git)
        if path == PREFIX + "git/ref/heads/main" and sha is None:
            sha = json.loads(raw)["object"]["sha"]
        return raw

    try:
        if args.check_only:
            sha, _, _ = release_evidence(REPOSITORY, api=api)
            state = "eligible-dry-run"
        else:
            sha, _ = stage_main(REPOSITORY, args.releases, api=api)
            state = "staged-not-applied"
    except EvidencePending as error:
        sha, state = error.sha, "waiting-for-exact-release-ci"
    except ArtifactAccessPending:
        state = "waiting-for-artifact-access"
    print(json.dumps({"main_sha": sha, "state": state}))


if __name__ == "__main__":
    main()
