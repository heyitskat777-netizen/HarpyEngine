"""The current pilot direction and its owner-approved Handler update."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal, cast

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy import Connection
from sqlalchemy.sql.elements import ColumnElement

from girlframe.database import tables as t
from girlframe.engine.m2 import GameState, Model
from girlframe.engine.m3_actor_state import ActorRef
from girlframe.engine.session_zero import (
    CHARACTER_NOTES_LIMIT,
    CharacterNote,
    CharacterNotes,
    HandlerUpdate,
)
from girlframe.services.m2_state import load_state
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer

PRIVATE_KEY = "character_direction"


class CharacterDirection(Model):
    character: str
    notes: CharacterNotes = Field(default_factory=CharacterNotes)
    draft_update: CharacterNote = ""
    shared_update: HandlerUpdate | None = None

    @property
    def revision(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class DirectionEdit(Model):
    character: str = Field(min_length=1, max_length=100)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    notes: CharacterNotes
    draft_update: CharacterNote
    sharing: Literal["keep", "share", "clear"]


DIRECTION_EDIT_LIMIT = (len(CharacterNotes.model_fields) + 1) * CHARACTER_NOTES_LIMIT * 12 + 1024


class CharacterDirectionService:
    def __init__(self, store: OnboardingStore):
        self.store = store

    def _profile_filter(self, owner: str) -> tuple[ColumnElement[bool], ...]:
        return (
            t.characters.c.campaign_id == self.store.campaign_id,
            t.characters.c.user_id == owner,
        )

    def _private(self, c: Connection, owner: str) -> dict[str, Any] | None:
        raw = c.scalar(sa.select(t.characters.c.private_json).where(*self._profile_filter(owner)))
        return cast(dict[str, Any], json.loads(raw)) if raw is not None else None

    @staticmethod
    def _lookup(private: dict[str, Any], character: str) -> CharacterDirection | None:
        saved = private.get(PRIVATE_KEY)
        if saved is None or saved["character"] != character:
            return None
        return CharacterDirection.model_validate(saved)

    def stored(self, c: Connection, owner: str, character: str) -> CharacterDirection | None:
        return self._lookup(self._private(c, owner) or {}, character)

    def _current(
        self, c: Connection, owner: str, character: str, private: dict[str, Any]
    ) -> CharacterDirection:
        if saved := self._lookup(private, character):
            return saved
        from girlframe.services.session_zero import SessionZeroService

        legacy = SessionZeroService(self.store)._latest(c).submissions.get(owner)
        notes = legacy.notes if legacy and legacy.sheet.character == character else CharacterNotes()
        return CharacterDirection(character=character, notes=notes)

    def owner_view(
        self, c: Connection, viewer: GuildViewer, state: GameState
    ) -> dict[str, Any] | None:
        self.store.guild_member(viewer)
        self.store._membership(c, viewer)
        owner = str(viewer.user_id)
        sheet = state.sheets.get(owner)
        private = self._private(c, owner)
        if not sheet or not sheet.character_id or private is None:
            return None
        record = self._current(c, owner, sheet.character_id, private)
        return record.model_dump(mode="json") | {
            "revision": record.revision,
            "limit": CHARACTER_NOTES_LIMIT,
        }

    def save(self, viewer: GuildViewer, key: str, edit: DirectionEdit) -> dict[str, Any]:
        owner = str(viewer.user_id)
        if edit.sharing == "share" and not edit.draft_update.strip():
            raise WorkflowError("Enter the update you want to share with the Handler.")

        def authorize(c: Connection) -> None:
            self.store._membership(c, viewer)
            sheet = load_state(c, self.store.campaign_id).sheets.get(owner)
            if not sheet or sheet.character_id != edit.character:
                raise WorkflowError("File direction from your own current Pilot Profile.")

        def apply(c: Connection) -> dict[str, Any]:
            private = self._private(c, owner)
            if private is None:
                raise WorkflowError("This pilot's personnel record is unavailable.")
            current = self._current(c, owner, edit.character, private)
            if edit.revision != current.revision:
                raise WorkflowError("Character direction changed. Reopen it for the latest record.")
            shared = current.shared_update
            if edit.sharing == "clear":
                shared = None
            elif edit.sharing == "share" and (shared is None or shared.text != edit.draft_update):
                shared = HandlerUpdate(
                    text=edit.draft_update, filed_at=datetime.now(UTC).isoformat()
                )
            record = CharacterDirection(
                character=edit.character,
                notes=edit.notes,
                draft_update=edit.draft_update,
                shared_update=shared,
            )
            private[PRIVATE_KEY] = record.model_dump(mode="json")
            c.execute(
                t.characters.update()
                .where(*self._profile_filter(owner))
                .values(private_json=json.dumps(private))
            )
            return {"saved": True}

        return self.store._write(
            viewer,
            key,
            "character.direction_saved",
            edit.model_dump(mode="json"),
            apply,
            authorize=authorize,
            auto_audit=False,
        )

    def handler_update(
        self, c: Connection, state: GameState, actor: ActorRef
    ) -> HandlerUpdate | None:
        """Read the current scene pilot's update for an already-authorized Handler request."""
        sheet = state.sheets.get(actor.entity)
        if (
            actor.kind == "pilot"
            and actor.incarnation
            and sheet
            and sheet.character_id == actor.incarnation
        ):
            record = self.stored(c, actor.entity, actor.incarnation)
            return record.shared_update if record else None
        return None
