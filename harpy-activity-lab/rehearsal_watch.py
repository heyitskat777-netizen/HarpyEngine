"""One-way spectator projection for synthetic BETA runs. Never open campaign databases."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class Seat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=48)
    role: str = Field(max_length=52)
    control: str = Field(max_length=52)


class Beat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scene: str = Field(max_length=96)
    actor: str = Field(max_length=48)
    public: str = Field(max_length=2000)
    intensity: int = Field(ge=0, le=10)
    at: str = Field(max_length=40)


class Projection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern="^[a-f0-9]{32}$")
    title: str = Field(min_length=1, max_length=100)
    mode: str = Field(pattern="^(Simulation|API|Archive · simulation|Archive · API)$")
    build: str = Field(max_length=120)
    started: str = Field(max_length=40)
    updated: str = Field(max_length=40)
    status: str = Field(pattern="^(Running|Complete|Held|Archive)$")
    active: str = Field(max_length=48, default="")
    scene: str = Field(max_length=96, default="")
    intensity: int = Field(ge=0, le=10, default=0)
    seats: list[Seat] = Field(min_length=1, max_length=12)
    timeline: list[Beat] = Field(default_factory=list, max_length=500)
    calls: int = Field(default=0, ge=0)
    usd: str = Field(default="", pattern=r"^(?:[0-9]{1,10}(?:\.[0-9]{1,12})?)?$")


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def read_runs(directory):
    """Fail closed on unknown fields or bad storage. No requests, no writes."""
    path = Path(directory) / "rehearsals.sqlite3"
    if not path.is_file() or path.is_symlink():
        return []
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        return [
            Projection.model_validate_json(data).model_dump()
            for (data,) in db.execute(
                "SELECT body FROM spectator_runs ORDER BY started DESC, rowid DESC"
            )
        ]


def watch_file(directory):
    directory = Path(directory)
    target = directory / "Private Rehearsal.html"
    runs = json.dumps(read_runs(directory), ensure_ascii=True).replace("<", "\\u003c")
    script = Path(__file__).with_name("rehearsal-watch.js").read_text(encoding="utf-8")
    page = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Private rehearsal · GIRL FRAME</title>
<body style="margin:0;background:#101e23;color:#f4efdf">
<main id="runs" style="max-width:980px;margin:auto;padding:3vw"></main><script>"""
    page += script + "\nconst refresh = mountRehearsals(document.querySelector('#runs'),true);"
    page += "refresh(" + runs + ");setTimeout(()=>location.reload(),3500);</script></body></html>"
    temp = directory / (uuid4().hex + ".tmp")
    temp.write_text(page, encoding="utf-8")
    os.replace(temp, target)
    return target


class Run:
    """Publish only explicit shared-room lines and turn metadata. No raw provider objects."""

    def __init__(self, directory, title, mode, build, seats, *, identity=None):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.item = Projection(
            id=identity or uuid4().hex,
            title=title,
            mode=mode,
            build=build,
            started=now(),
            updated=now(),
            status="Running",
            seats=seats,
        )
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS spectator_runs("
                "id TEXT PRIMARY KEY, started TEXT NOT NULL, body TEXT NOT NULL)"
            )
            db.execute(
                "INSERT INTO spectator_runs VALUES(?,?,?)",
                (self.item.id, self.item.started, self.item.model_dump_json()),
            )
        self.save()

    def connect(self):
        return sqlite3.connect(self.directory / "rehearsals.sqlite3", timeout=3)

    def save(self):
        self.item.updated = now()
        body = Projection.model_validate(self.item.model_dump()).model_dump_json()
        with closing(self.connect()) as db, db:
            db.execute("UPDATE spectator_runs SET body=? WHERE id=?", (body, self.item.id))
        try:
            watch_file(self.directory)
        except OSError:
            # The Windows viewer may briefly lock the HTML copy. SQLite is authoritative.
            pass

    def turn(self, scene, actor, intensity=0):
        if self.item.status != "Running" or actor not in {s.name for s in self.item.seats}:
            raise ValueError("Unknown or closed rehearsal seat")
        self.item.scene, self.item.active, self.item.intensity = scene, actor, intensity
        self.save()

    def shared(self, line):
        if not self.item.active:
            raise ValueError("Select a current seat before recording a line.")
        self.item.timeline.append(
            Beat(
                scene=self.item.scene,
                actor=self.item.active,
                public=line,
                intensity=self.item.intensity,
                at=now(),
            )
        )
        self.item.active = ""
        self.save()

    def finish(self, status, calls, usd):
        if self.item.status != "Running" or status not in ("Complete", "Held", "Archive"):
            raise ValueError("Run already closed or invalid state")
        self.item.active = ""
        self.item.calls, self.item.usd, self.item.status = calls, usd or "", status
        self.save()
