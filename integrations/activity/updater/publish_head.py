"""Run on the independent publisher under its own read-only GitHub identity."""

import io
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from channel import TRACKS, Ed25519PublicKey, digest, encode, publish, queue_lock, require

REPO = "heyitskat777-netizen/HarpyEngine"


def publish_head(policy, api=None):
    from activity_updater import channel_evidence, gh

    api = gh if api is None else api
    track = policy["channel"]
    folder = Path(policy["feed"]).resolve(strict=True)
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(policy["publisher"]))
    with queue_lock(folder / ".publishing") as acquired, TemporaryDirectory() as tmp:
        require(acquired, "busy")
        sha, run, artifact = channel_evidence(REPO, track, api=api)
        require(
            run["repository"]["full_name"] == REPO
            and run["workflow_id"] == policy["workflow_id"]
            and run["id"] >= policy["first_run_id"],
            "workflow",
        )
        # Reject changed qualification workflows until the publisher owner reviews them.
        for path in (run["path"], ".github/workflows/ci.yml"):
            blob = json.loads(api(f"repos/{REPO}/contents/{path}?ref={sha}"))
            require(blob["sha"] == policy["workflows"][path], "workflow changed")
        head = folder / (track + ".json")
        seq = policy["first_sequence"]
        identity = [run["id"], run["run_attempt"]]
        if head.exists():
            prior = json.loads(head.read_bytes())
            row = prior["release"]
            key.verify(bytes.fromhex(prior["signature"]), encode(row))
            require(row["channel"] == track and identity >= row["run"], "older decision")
            if identity == row["run"]:
                require(sha == row["sha"] and artifact["id"] == row["artifact"], "conflict")
                return
            seq = row["sequence"] + 1
        data = api(f"repos/{REPO}/actions/artifacts/{artifact['id']}/zip")
        require(artifact["digest"] == "sha256:" + digest(data), "wrapper")
        name = f"harpy-activity-{sha}.zip"
        package = Path(tmp) / name
        with ZipFile(io.BytesIO(data)) as archive:
            require(archive.namelist() == [name], "contents")
            package.write_bytes(archive.read(name))
        with ZipFile(package) as bundle:
            contract = json.loads(bundle.read("harpy-activity-lab/standalone-contract.json"))
            require(contract == {"accounting": 1, "held_start": 1}, "incompatible Activity")
        evidence = Path(tmp) / "qualification.json"
        evidence.write_bytes(
            encode(
                dict(
                    channel=track,
                    sequence=seq,
                    sha=sha,
                    run=identity,
                    policy=TRACKS[track],
                    artifact=artifact["id"],
                    package=digest(package.read_bytes()),
                    result="qualified",
                )
            )
        )

        def sign(message):
            fresh, latest, asset = channel_evidence(REPO, track, api=api)
            require(
                fresh == sha
                and [latest["id"], latest["run_attempt"]] == identity
                and asset["id"] == artifact["id"]
                and asset["digest"] == artifact["digest"],
                "superseded",
            )
            # Owner service independently enforces the enrolled contract for this digest.
            signature = subprocess.check_output(policy["signer"], input=message, timeout=60)
            key.verify(signature, message)
            return signature

        publish(folder, package, evidence, sign)


if __name__ == "__main__":
    publish_head(json.loads(Path(sys.argv[1]).read_bytes()))
