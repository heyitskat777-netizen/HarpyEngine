"""Stage and start one exact Activity package with a fresh loopback-only fixture."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "harpy-activity-lab"))

from activity_release import MANIFEST, build, stage, verify_install  # noqa: E402


def run(sha: str, sdk: Path) -> None:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    if head != sha:
        raise ValueError("Checkout does not match the requested PR head.")
    with TemporaryDirectory(prefix="activity-package-") as directory:
        scratch = Path(directory).resolve()
        package = scratch / "activity.zip"
        releases = scratch / "releases"
        releases.mkdir()
        build(REPO, sha, sdk, package)
        installed = stage(package, releases, sha)
        verify_install(installed, sha)

        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR"}
        }
        env.update(
            HOME=str(scratch),
            USERPROFILE=str(scratch),
            TEMP=str(scratch),
            TMP=str(scratch),
            HARPY_ACTIVITY_ENGINE_ROOT=str(installed),
            HARPY_ACTIVITY_RUNTIME_ROOT=str(scratch / "runtime"),
            HARPY_ACTIVITY_LOOPBACK_ONLY="1",
        )
        log = scratch / "startup.log"
        with (
            log.open("wb") as output,
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(installed / "harpy-activity-lab" / "mission_lab.py"),
                    "--campaign",
                    "package-startup-smoke",
                    "--port",
                    "0",
                    "--stop-on-input-close",
                ],
                cwd=scratch,
                env=env,
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.STDOUT,
            ) as process,
        ):
            try:
                deadline = monotonic() + 45
                while monotonic() < deadline:
                    text = log.read_text(encoding="utf-8", errors="replace")
                    line = next(
                        (line for line in text.splitlines() if line.startswith('{"origin"')), None
                    )
                    if line:
                        origin = json.loads(line)["origin"]
                        if not origin.startswith("http://127.0.0.1:"):
                            raise RuntimeError("Expected an isolated loopback listener.")
                        with build_opener(ProxyHandler({})).open(origin + "/", timeout=5) as page:
                            if page.status != 200 or b"<html" not in page.read().lower():
                                raise RuntimeError("The installed Activity did not serve its page.")
                        break
                    if process.poll() is not None:
                        raise RuntimeError(f"Packaged Activity exited during startup.\n{text}")
                    sleep(0.2)
                else:
                    raise RuntimeError(f"Timed out waiting for packaged Activity startup.\n{text}")
            finally:
                if process.stdin:
                    process.stdin.close()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise
            if process.returncode:
                raise RuntimeError("Packaged Activity failed to stop cleanly.")
        print(f"Verified Activity startup for {sha} ({package.stat().st_size:,} ZIP bytes).")
        print(f"Manifest SHA-256 {hashlib.sha256((installed / MANIFEST).read_bytes()).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    args = parser.parse_args()
    run(args.sha, args.sdk)
