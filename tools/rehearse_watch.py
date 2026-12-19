"""Exercise two synthetic Pilot voices through the disposable offline Activity host."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from director_rehearsal_trace import blind_excerpt
from test_artwork_activity import activate_recruit, offline_activity, request, setup_action, sign_in

ROOM = "/api/rooms/relay/transcript"
POST = "/api/player-setup/room-post"
NAMES = ("FALLOW", "PEER")
OPENING = (
    "The tram leaves at the second bell. I need relief at the rail.",
    "Keep my name off the public log. I can check the handover bell.",
)
CONTROL = (
    "Can you take the rail if the bell passes?",
    "I can check the clapper. Who has the key?",
    "The tram can go without me. I'll stay at the rail.",
    "",
)
REPORT = {
    "heard": "Both Pilots heard the handover bell during the check.",
    "silent": "Neither Pilot heard the handover bell during the check.",
}


def post(host, token, turn, text):
    data = {"target": "relay", "text": text}
    key = f"watch-line-{turn}"
    saved = request(host, POST, token, data, key=key)
    replay = request(host, POST, token, data, key=key)
    if saved != replay:
        raise ValueError("Retry changed the original room entry.")
    return saved["entry"], text


def verify(host, tokens, expected):
    for token in tokens:
        entries = request(host, ROOM, token)["entries"]
        rows = [(row["id"], row["callsign"], row["body"]) for row in entries]
        if rows != expected:
            raise ValueError("The two room histories must preserve every authored turn once.")


def run(directory, condition, manual):
    rows = []
    passes = []
    for phase in range(2):
        with offline_activity(directory, "--bound-roster", "--scene-tier", "mid") as host:
            tokens = [sign_in(host, role) for role in ("invited", "other")]
            if phase == 0:
                first, second = tokens
                setup_action(host, second, "profile", {"revision": 0, "callsign": NAMES[1]})
                activate_recruit(host, first, second)
                activate_recruit(host, second, first, keep_callsign=True)
                for token in tokens:
                    setup_action(host, token, "enter-scene", {"room": "relay"})
                for index, text in enumerate(OPENING):
                    entry, body = post(host, tokens[index], index, text)
                    rows.append((entry, NAMES[index], body))
                    print(NAMES[index], body)
            else:
                verify(host, tokens, rows)
                original = post(host, tokens[0], 0, OPENING[0])
                if original != (rows[0][0], rows[0][2]):
                    raise ValueError("Retry after restart lost the first room entry.")
                print("Reopened the same entries for both accounts.", REPORT[condition])
            for index, token in enumerate(tokens):
                turn = 2 * phase + index
                text = input(f"{NAMES[index]} > ").strip() if manual else CONTROL[turn]
                if text == "/stop":
                    print("Rehearsal stopped. Leave this run unscored.")
                    return
                if not text:
                    passes.append(turn + 1)
                    continue
                entry, body = post(host, token, turn + 2, text)
                rows.append((entry, NAMES[index], body))
            verify(host, tokens, rows)
    print("Room entry IDs", [row[0] for row in rows], "Silent opportunities", passes)
    print("Operator input, provenance requires review" if manual else "Scripted control, unscored")
    print("Reader copy begins")
    for index, (_, name, text) in enumerate(rows[2:], 1):
        print(index, blind_excerpt(f"{name} — {text}", NAMES))
    print("Reader copy ends")


if __name__ == "__main__":
    if os.environ.get("HARPY_ACTIVITY_LOOPBACK_ONLY") != "1":
        raise SystemExit("Use the isolated loopback setup in docs/WATCH_REHEARSAL.md.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("condition", choices=REPORT)
    parser.add_argument("--manual", action="store_true", help="Enter synthetic Pilot lines.")
    args = parser.parse_args()
    if args.manual:
        print("Synthetic lines only. Blank passes. /stop ends the run.")
    with TemporaryDirectory(prefix="synthetic-watch-") as directory:
        run(Path(directory), args.condition, args.manual)
