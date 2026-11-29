"""Pair-only names; the counterpart's private creation body is never read."""

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from girlframe.database import tables as t
from girlframe.engine.bonds import starting_pair
from girlframe.engine.pair_assets import PairChoice, PairNames
from girlframe.services.bonds import BondService
from girlframe.services.onboarding import OnboardingStore, WorkflowError
from girlframe.services.read_only_bot import GuildViewer


class PairService:
    def __init__(self, store: OnboardingStore):
        self.store, self.bonds = store, BondService(store)

    def _choice(self, connection: Connection, bond: dict[str, Any], chooser: str) -> PairChoice:
        row = (
            connection.execute(
                sa.select(t.pair_asset_revisions)
                .join(t.events, t.events.c.id == t.pair_asset_revisions.c.event_id)
                .where(
                    t.pair_asset_revisions.c.campaign_id == self.store.campaign_id,
                    t.pair_asset_revisions.c.bond_id == bond["id"],
                    t.pair_asset_revisions.c.bond_revision == bond["revision"],
                    t.events.c.actor_id == chooser,
                )
                .order_by(t.pair_asset_revisions.c.revision.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        return PairChoice(
            bond["id"],
            bond["revision"],
            row["revision"] if row else 0,
            PairNames(names=tuple(json.loads(row["names_json"]))).names if row else (),
        )

    def _eligible(self, connection: Connection, bond: dict[str, Any], owner: str) -> bool:
        profile = self.bonds._profile(connection, owner)
        return bool(
            profile
            and json.loads(profile["public_json"])["girl_playbook"] == "BONDED"
            and bond["girl_playbook"] == "BONDED"
            and bond["state"] == "accepted"
            and not self.bonds._stale(connection, bond)
        )

    def _pair(
        self, connection: Connection, viewer: GuildViewer, identity: str
    ) -> tuple[dict[str, Any], str]:
        bond = self.bonds._party(connection, viewer, identity)
        owner = bond["target_id"] if bond["source_id"] == str(viewer.user_id) else bond["source_id"]
        if not self._eligible(connection, bond, owner):
            raise WorkflowError(
                "Only the current accepted Pair can select these starting Girl Assets."
            )
        return bond, owner

    def prepare(self, viewer: GuildViewer, identity: str) -> dict[str, Any]:
        with self.store.engine.connect() as connection:
            bond, owner = self._pair(connection, viewer, identity)
            choice = self._choice(connection, bond, str(viewer.user_id))
            return {
                "bond_id": bond["id"],
                "bond_revision": bond["revision"],
                "owner_id": int(owner),
                "revision": choice.revision,
                "names": choice.names,
            }

    def resolve(self, viewer: GuildViewer, owner: int) -> dict[str, Any]:
        with self.store.engine.connect() as connection:
            self.bonds._authorize(connection, viewer)
            for bond in self.bonds._latest(connection, str(viewer.user_id)):
                if str(owner) in (bond["source_id"], bond["target_id"]) and self._eligible(
                    connection, bond, str(owner)
                ):
                    self._pair(connection, viewer, bond["id"])
                    identity = bond["id"]
                    break
            else:
                raise WorkflowError("No current accepted Pair agreement with that Bonded player.")
        return self.prepare(viewer, identity)

    def for_owner(self, connection: Connection, viewer: GuildViewer) -> PairChoice | None:
        self.bonds._authorize(connection, viewer)
        return self._for_owner(connection, viewer.user_id)

    def _for_owner(
        self, connection: Connection, owner: int, chosen: str | None = None
    ) -> PairChoice | None:
        bonds = {
            bond["id"]: bond
            for bond in self.bonds._latest(connection, str(owner))
            if self._eligible(connection, bond, str(owner))
        }
        identity = starting_pair(
            tuple((key, bond["source_id"] == str(owner)) for key, bond in bonds.items()), chosen
        )
        if identity is None:
            return None
        bond = bonds[identity]
        chooser = bond["target_id"] if bond["source_id"] == str(owner) else bond["source_id"]
        return self._choice(connection, bond, chooser)

    def choose(
        self,
        viewer: GuildViewer,
        key: str,
        identity: str,
        bond_revision: int,
        expected: int,
        names: PairNames,
    ) -> dict[str, Any]:
        names = PairNames.model_validate_json(names.model_dump_json())

        def authorize(connection: Connection) -> None:
            self._pair(connection, viewer, identity)

        def operation(connection: Connection) -> dict[str, Any]:
            bond, _ = self._pair(connection, viewer, identity)
            previous = self._choice(connection, bond, str(viewer.user_id))
            if bond["revision"] != bond_revision or previous.revision != expected:
                raise WorkflowError("STALE_REVISION: reopen Pair Assets; saved choices preserved.")
            latest = connection.scalar(
                sa.select(sa.func.max(t.pair_asset_revisions.c.revision)).where(
                    t.pair_asset_revisions.c.campaign_id == self.store.campaign_id,
                    t.pair_asset_revisions.c.bond_id == bond["id"],
                )
            )
            result = {"bond_id": bond["id"], "revision": (latest or 0) + 1}
            event = self.store._audit(
                connection, viewer.user_id, key, "character.pair_assets_chosen", result
            )
            connection.execute(
                t.pair_asset_revisions.insert().values(
                    campaign_id=self.store.campaign_id,
                    **result,
                    bond_revision=bond_revision,
                    names_json=json.dumps(names.names),
                    event_id=event,
                )
            )
            return result

        return self.store._write(
            viewer,
            key,
            "character.pair_assets_chosen",
            {
                "bond_id": identity,
                "bond_revision": bond_revision,
                "expected": expected,
                "names": names.model_dump(mode="json"),
            },
            operation,
            auto_audit=False,
            authorize=authorize,
        )
