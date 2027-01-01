"""Project-scoped synthetic rehearsal. Run from a HarpyEngine checkout. No provider by default."""

# ruff: noqa: E402
# Resolve this BETA tree before loading any engine modules.
import argparse
import json
import os
import re
import subprocess
import sys
import time
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))

from activity_campaign_bible import INSTRUCTIONS
from activity_introduction import INTRO_BRIEF, HandlerText
from rehearsal_rooms import Rooms
from rehearsal_watch import Run, Seat, watch_file

from girlframe import __version__
from girlframe.ai.director_planning import DirectorPlanningPacket
from girlframe.ai.mission_direction import OPENING, editorial_memory, pattern
from girlframe.ai.model_adapters import ModelDirectorPlanning
from girlframe.ai.model_transport import OpenAIResponses, ProjectModelLimits
from girlframe.services.campaign_bible import BibleProposal
from girlframe.services.director_planning import DirectorPlanningService


def emit(**info):
    print(json.dumps(info, ensure_ascii=False), flush=True)


def account(usage, prices):
    if not usage.get("input_tokens_calls") or not usage.get("output_tokens_calls"):
        return None
    if prices is None:
        return None
    # Standard per-million rates. Never count cached or reasoning tokens twice.
    inp, cached, out, short, long = prices
    hits = usage.get("cached_tokens", 0)
    if not usage.get("cached_tokens_calls") and cached != inp:
        return None
    written = usage.get("cache_write_tokens", 0)
    a, b = usage.get("ttl_30m_tokens", 0), usage.get("ttl_12h_tokens", 0)
    if a + b != written or written + hits > usage["input_tokens"]:
        return None
    if not usage.get("cache_write_tokens_calls") and (short != inp or long != inp):
        return None
    return str(
        (
            (usage["input_tokens"] - hits - written) * inp
            + a * short
            + b * long
            + hits * cached
            + usage["output_tokens"] * out
        )
        / 1_000_000
    )


class RehearsalClient(OpenAIResponses):
    """Also usable wherever a native synthetic harness accepts an OpenAIResponses instance."""

    def __init__(self, role, model, project, key, prices=None, **options):
        super().__init__(
            model=model,
            api_key=key,
            project=project,
            require_exact_model=True,
            limits=ProjectModelLimits(output_tokens=8000, timeout_seconds=60),
            **options,
        )
        self.role = role
        self.prices = prices
        self.costs = []

    def generate(self, instructions, packet, result_type, **kwargs):
        before = self.token_usage()
        try:
            return super().generate(
                instructions, packet, result_type, **(kwargs | {"usage_role": self.role})
            )
        finally:
            after = self.token_usage()
            if after["attempts"] > before["attempts"]:
                delta = {k: v - before.get(k, 0) for k, v in after.items()}
                cost = account(delta, self.prices)
                self.costs.append(cost)
                if hasattr(self, "record"):
                    self.record.item.calls += 1
                    self.record.save()
                emit(
                    event="attempt",
                    role=self.role,
                    model=self.model,
                    task=result_type.__name__,
                    status=self.status()["last_status"],
                    usage=delta,
                    estimated_usd=cost,
                )


def rates(value):
    values = tuple(Decimal(x) for x in value.split(","))
    if len(values) != 5 or not all(x.is_finite() and x >= 0 for x in values):
        raise ValueError("Use input,hit,output,30m,12h USD per million")
    return values


def checkout(require_latest):
    """Check the real GitHub release ref before paid use. Never select a stale checkout."""
    if "b" not in __version__:
        raise ValueError("Rehearsals use BETA only.")
    manifest = ROOT / "activity-release.json"

    def git(*args):
        return subprocess.check_output(
            ["git", *args],
            cwd=ROOT,
            text=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            timeout=30,
        ).strip()

    revision = "unverified local source"
    if manifest.is_file():
        from activity_release import verify_install

        revision = json.loads(manifest.read_bytes())["sha"]
        verify_install(ROOT, revision)
    elif (ROOT / ".git").exists():
        revision = git("rev-parse", "HEAD")
        if git("status", "--porcelain", "--", "src", "harpy-activity-lab"):
            revision = "modified source"
    if require_latest:
        if not re.fullmatch("[0-9a-f]{40}", revision):
            raise ValueError("A clean BETA checkout or verified BETA package is required")
        remote = git(
            "ls-remote",
            "--exit-code",
            "https://github.com/heyitskat777-netizen/HarpyEngine.git",
            "refs/heads/beta/releases",
        ).split()
        if remote != [revision, "refs/heads/beta/releases"]:
            raise ValueError("Update to the current beta/releases before starting a run.")
    return f"BETA {__version__} · {revision}"


class Replay:
    costs = ()

    def __init__(self, rows):
        self.rows = iter(rows)

    def generate(self, instructions, packet, result_type, **kwargs):
        return result_type.model_validate_json(json.dumps(next(self.rows)))


def execute(data, handler, director, record, interactive=False, delay=0):
    scenario = deepcopy(data["01"])
    transcript = scenario["finalized_intro"]
    voice = data["h1"]["handler"]["portrayal"]["voice"]
    rooms = Rooms(scenario["characters"], voice, handler, record)

    def say(scene, name, script, level=0, ask=False):
        record.turn(scene, name, level)
        if ask and interactive:
            line = input(name + " · " + scene + " (public, blank to pass) > ").strip()
        else:
            if delay:
                time.sleep(delay)
            line = script
        if line:
            record.shared(line)
        return line

    record.turn("Introduction", "Anwen")
    intro = handler.generate(INTRO_BRIEF, data["h1"], HandlerText)
    record.shared(intro.text)
    transcript[0]["statement"] = intro.text
    for n in (1, 3, 5, 7, 8):
        item = transcript[n]
        pilot = item["speaker"]
        line = say("Introduction", pilot, item["statement"], ask=True)
        item["statement"] = line
        if n < 7 and line:
            transcript[n + 1]["statement"] = rooms.answer("Introduction", pilot, line)
    scenario["finalized_intro"] = [x for x in transcript if x["statement"]]
    record.turn("Bible review", "Director")
    bible = director.generate(INSTRUCTIONS + OPENING, scenario, BibleProposal)
    sources = {s["ref"]: s for s in scenario["character_sources"]}
    if not bible.uses_sources(
        {x["ref"] for x in scenario["characters"]},
        {x["ref"] for x in scenario["finalized_intro"]},
        set(sources),
    ):
        raise ValueError("Bible citations")
    emit(event="private_bible", decision=bible.model_dump(mode="json"))
    history = []
    patterns = [pattern(bible.direction)] if bible.direction else []
    suggestion = bible.first_mission.objective
    offers = data["table"]
    for index, key in enumerate(("02", "03", "04")):
        raw = deepcopy(data[key])
        level = patterns[0].intensity if interactive and patterns else (5, 7, 9)[index]
        mission = f"Mission {index + 1}"
        if interactive:
            if not suggestion:
                break
            print("For Handler review only:", suggestion)
        brief = say(mission, "Table", offers[index]["brief"], level, True)
        if not brief:
            break
        for pilot in rooms.people:
            say(mission, pilot, offers[index][pilot], level, True)
        if interactive:
            outcome = say("Reviewed closeout", "Table", "", level, True)
            front = input("Current Front facts only, no next emergency > ").strip()
            if not outcome or not front:
                raise ValueError("Require reviewed closeout and Front")
            raw["references"][0]["text"] = "Reported claim: " + outcome
            raw["fronts"][0]["front"].update(title="Current Foundation pressure", situation=front)
            raw["opening"].update(
                intro="Quiet break after the confirmed closeout.", location="Mess"
            )
            raw["source"]["label"] = "Reviewed synthetic closeout"
        else:
            say(mission, "Table", raw["references"][0]["text"], level)
        room = raw["opening"]["location"] + " · " + str(index + 1)
        quiet = raw["rhythm"]["quiet_beat"]
        say(room, "Table", "Off-Duty", quiet)
        opening = rooms.quiet(room, quiet)
        if opening:
            name, line = opening
            emit(event="opening", recipient=name, line=line)
            if interactive:
                answer = say(room, name, "", quiet, True)
                if answer:
                    print(rooms.answer(room, name, answer, quiet))
            elif name == "EMBER" and "notebook" in line.casefold():
                answer = say(room, name, "Anwen, yes, please.", quiet)
                handover = rooms.answer(room, name, answer, quiet)
                if (
                    re.search(r"\bhere(?:['’]s| is| you (?:are|go))\b", handover, re.I)
                    and "notebook" in handover.casefold()
                ):
                    receipt = say(
                        room, name, "Anwen, I got my blue notebook back. Thank you.", quiet
                    )
                    rooms.answer(room, name, receipt, quiet)
        raw["character_hooks"] = [
            {
                "hook": h.model_dump(mode="json"),
                "cast": sources[h.source]["cast"],
                "source_text": json.dumps(
                    {k: v for k, v in sources[h.source].items() if k not in ("ref", "cast")}
                ),
                "last_suggested": bool(history and h.source in history[0]),
            }
            for h in bible.hooks
        ]
        packet = DirectorPlanningPacket.model_validate_json(json.dumps(raw))
        packet = packet.model_copy(
            update={"editorial_memory": editorial_memory(packet.character_hooks, history, patterns)}
        )
        record.turn(room, "Director", quiet)
        decision = ModelDirectorPlanning(director).propose(packet)
        checked, corrections = DirectorPlanningService._reviewable_ids(packet, decision)
        DirectorPlanningService._validate(None, packet, checked)
        emit(
            event="private_plan",
            checkpoint=key,
            corrections=corrections,
            decision=checked.model_dump(mode="json"),
        )
        arc = checked.arc_revision
        if (
            interactive
            and input("Approve private guidance for this simulation? [y/N] ").lower() != "y"
        ):
            break
        history.insert(0, list(arc.hook_refs) if arc else [])
        suggestion = ""
        if arc and arc.next_job:
            patterns.insert(0, pattern(arc.next_job))
            suggestion = arc.next_job.objective
        if interactive:
            for pilot in rooms.people:
                say(room, pilot, "", quiet, True)
    emit(
        event="promises",
        statuses=[
            row[0] for row in rooms.db.execute("SELECT status FROM handler_promises ORDER BY reply")
        ],
    )
    rooms.db.close()


def import_archive(directory, source):
    """Local, explicit migration of synthetic report excerpts only. Never update a live ID."""
    import sqlite3
    from contextlib import closing

    from rehearsal_watch import Projection

    if source.stat().st_size > 2_000_000:
        raise ValueError("Archive exceeds two megabytes")
    rows = [Projection.model_validate(row) for row in json.loads(source.read_bytes())]
    if not rows or any(
        row.status != "Archive"
        or not row.mode.startswith("Archive · ")
        or row.active
        or any(event.actor not in {s.name for s in row.seats} for event in row.timeline)
        for row in rows
    ):
        raise ValueError("Expected only archived rehearsal excerpts")
    directory.mkdir(mode=0o700, exist_ok=True, parents=True)
    with closing(sqlite3.connect(directory / "rehearsals.sqlite3")) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS spectator_runs("
            "id TEXT PRIMARY KEY, started TEXT NOT NULL, body TEXT NOT NULL)"
        )
        for row in reversed(rows):
            old = db.execute("SELECT body FROM spectator_runs WHERE id=?", (row.id,)).fetchone()
            if old and old[0] != row.model_dump_json():
                raise ValueError("Conflicting run ID")
            if not old:
                db.execute(
                    "INSERT INTO spectator_runs VALUES(?,?,?)",
                    (row.id, row.started, row.model_dump_json()),
                )
    return watch_file(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--simulate", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--import-archive", type=Path)
    mode.add_argument("--watch", action="store_true")
    parser.add_argument(
        "--interactive", action="store_true", help="Facilitated API session with table input"
    )
    parser.add_argument("--delay", type=float, default=2.0)
    parser.add_argument("--history", type=Path, default=Path.home() / "Harpy Rehearsals")
    parser.add_argument("--director", default="gpt-6.3-astra")
    parser.add_argument("--handler", default="gpt-6.2-sol")
    for role in ("director", "handler"):
        parser.add_argument("--" + role + "-rates", type=rates, metavar="INPUT,HIT,OUTPUT,30M,12H")
    args = parser.parse_args()
    if args.history.resolve().is_relative_to(ROOT):
        parser.error("Keep rehearsal history outside the source or release tree.")
    if args.import_archive:
        print(import_archive(args.history, args.import_archive))
        return
    if args.watch:
        import webbrowser

        args.history.mkdir(exist_ok=True, parents=True)
        webbrowser.open(watch_file(args.history).resolve().as_uri())
        return
    if args.interactive and not args.live:
        parser.error("Interactive review requires --live")
    data = json.loads((HERE / "rehearsal-rime.json").read_bytes())
    for n in ("02", "03", "04"):
        DirectorPlanningPacket.model_validate_json(json.dumps(data[n]))
    build = checkout(args.live or args.simulate)
    if not (args.live or args.simulate):
        emit(event="preflight", build=build, calls=0)
        return
    if args.live:
        key = os.environ.get("HARPY_REHEARSAL_API_KEY", "")
        project = os.environ.get("HARPY_REHEARSAL_PROJECT", "")
        if not key or not re.fullmatch(r"proj_[a-zA-Z0-9_-]{1,100}", project):
            parser.error(
                "Supply the dedicated rehearsal project and key via the operator environment."
            )
        h = RehearsalClient("handler", args.handler, project, key, args.handler_rates)
        d = RehearsalClient("director", args.director, project, key, args.director_rates)
    else:
        h, d = (Replay(data["simulated"][r]) for r in ("handler", "director"))
    pilots = [
        Seat(
            name=p["callsign"],
            role=p["girl_playbook"] + " / " + p["frame_playbook"],
            control="Table input" if args.interactive else "Scripted pilot",
        )
        for p in data["01"]["characters"]
    ]
    seats = pilots + [
        Seat(name="Anwen", role="Handler", control=args.handler if args.live else "Fixture"),
        Seat(
            name="Director",
            role="Private planning",
            control=args.director if args.live else "Fixture",
        ),
        Seat(
            name="Table",
            role="Public record",
            control="Facilitated" if args.interactive else "Fixture",
        ),
    ]
    run = Run(
        args.history,
        "Rime House · " + ("Open table" if args.interactive else "Comparison"),
        "API" if args.live else "Simulation",
        build,
        seats,
    )
    h.record = d.record = run
    emit(event="run", id=run.item.id, build=build)
    status = "Held"
    try:
        execute(data, h, d, run, args.interactive, args.delay)
        status = "Complete"
    except Exception as exc:
        emit(event="held", failure=type(exc).__name__)
        raise SystemExit(1) from None
    finally:
        costs = h.costs + d.costs
        total = format(sum(map(Decimal, costs)), "f") if costs and None not in costs else None
        run.finish(status, len(costs), total if args.live else "0")
        emit(
            event="summary", attempts=len(costs), estimated_usd=run.item.usd or None, status=status
        )


if __name__ == "__main__":
    main()
