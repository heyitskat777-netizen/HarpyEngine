"""Bot-owned routing metadata. Character sheets and game state remain in HarpyEngine."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from time import time
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

if TYPE_CHECKING:
    from girlframe.services.activity_handler_transfer import HandlerTransfer

SNOWFLAKE = re.compile(r"[1-9][0-9]{16,19}")
DEFAULT_CAMPAIGN = "default"
RUNTIME = Path(__file__).resolve().parent.parent / ".sites-runtime" / "harpyengine-mission-lab"


class CampaignBindingError(ValueError):
    pass


@dataclass(frozen=True)
class CampaignBinding:
    id: str
    application_id: str
    guild_id: str
    role_id: str
    handler_id: str
    name: str
    channel_id: str | None = None
    facilitator_id: str | None = None


@dataclass(frozen=True)
class HandlerTransferPrompt:
    binding: CampaignBinding
    ticket: str
    review: "HandlerTransfer"
    blockers: tuple[str, ...] = ()
    recovering: bool = False


COLUMNS = "id, application_id, guild_id, role_id, handler_id, name"


class CampaignRegistry:
    def __init__(self, path, *, rebind=None, review_handler=None):
        self.path = Path(path)
        self.rebind = rebind
        self.review_handler = review_handler

    def owns_bot_managed_campaign(self, campaign_id, application_id, guild_id, owner_id):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return (
                db.execute(
                    """SELECT 1 FROM bindings
                   WHERE id=? AND application_id=? AND guild_id=? AND owner_id=?
                     AND handler_id=application_id""",
                    (campaign_id, application_id, guild_id, owner_id),
                ).fetchone()
                is not None
            )

    def owner(self, campaign_id, application_id, guild_id):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT owner_id FROM bindings WHERE id=? AND application_id=? AND guild_id=?",
                (campaign_id, application_id, guild_id),
            ).fetchone()
        return int(row[0]) if row else None

    def bindings(self, application_id, guild_id=None):
        """List active bindings for this application, optionally within one guild."""
        if not self.path.is_file():
            return []
        # Open read-only. Activity sessions never create or edit role bindings.
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='bindings'"
            ).fetchone():
                return []
            columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
            channel = "channel_id" if "channel_id" in columns else "NULL"
            facilitator = "facilitator_id" if "facilitator_id" in columns else "NULL"
            active = " AND replaced_by IS NULL" if "replaced_by" in columns else ""
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='binding_updates'"
            ).fetchone():
                active += (
                    " AND NOT EXISTS (SELECT 1 FROM binding_updates "
                    "WHERE campaign_id=bindings.id AND completed=0)"
                )
            guild = " AND guild_id=?" if guild_id is not None else ""
            rows = db.execute(
                f"SELECT {COLUMNS}, {channel}, {facilitator} FROM bindings "
                f"WHERE application_id=?{guild}{active} ORDER BY name_key, guild_id",
                (application_id, guild_id) if guild else (application_id,),
            ).fetchall()
        return [CampaignBinding(*row) for row in rows]

    def latest(self, origin):
        """Follow only successors filed by the same-campaign reset transaction."""
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if "replaced_by" not in {row[1] for row in db.execute("PRAGMA table_info(bindings)")}:
                return origin
            row = db.execute(
                """WITH RECURSIVE chain(id) AS (
                       VALUES (?) UNION SELECT b.replaced_by FROM bindings b JOIN chain c
                         ON b.id=c.id
                       WHERE b.replaced_by IS NOT NULL
                   )
                   SELECT b.id FROM bindings b JOIN chain c ON b.id=c.id WHERE
                     b.replaced_by IS NULL""",
                (origin,),
            ).fetchone()
            return row[0] if row else None

    def replace_campaign(
        self,
        campaign_id,
        *,
        application_id,
        guild_id,
        owner_id,
        confirmation,
        name,
        key,
        checkpoint,
        provision,
    ):
        name = name.strip() if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80 or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise CampaignBindingError("Enter a campaign name of 1–80 characters on one line.")
        # Keep the established UUID derivation so archived replacements can be imported.
        action = uuid5(NAMESPACE_URL, f"harpyengine:reset:{application_id}:{campaign_id}:{key}")
        interaction_id = str(10**17 + action.int % (9 * 10**18))
        identity = uuid5(
            NAMESPACE_URL, f"harpyengine:activity:{application_id}:{interaction_id}"
        ).hex
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='binding_updates'"
                ).fetchone()
                and db.execute(
                    "SELECT 1 FROM binding_updates WHERE campaign_id=? AND completed=0",
                    (campaign_id,),
                ).fetchone()
            ):
                raise CampaignBindingError("Finish the pending campaign binding update first.")
            columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
            if "replaced_by" not in columns:
                db.execute("ALTER TABLE bindings ADD COLUMN replaced_by TEXT")
                db.execute("ALTER TABLE bindings ADD COLUMN archived_at INTEGER")
            row = db.execute(
                """SELECT role_id, handler_id, name, channel_id, replaced_by FROM bindings
                   WHERE id=? AND application_id=? AND guild_id=? AND owner_id=?
                     AND handler_id=application_id""",
                (campaign_id, application_id, guild_id, owner_id),
            ).fetchone()
            if row is None or row[4] is not None:
                raise CampaignBindingError("This campaign is no longer available to reset.")
            role, handler, original, channel, _ = row
            if original != confirmation or original.casefold() == name.casefold():
                raise CampaignBindingError(
                    "Enter the exact current campaign name and choose a new name."
                )
            if db.execute(
                (
                    "SELECT 1 FROM bindings WHERE application_id=? AND (id=? OR "
                    "interaction_id=? OR (guild_id=? AND name_key=?))"
                ),
                (application_id, identity, interaction_id, guild_id, name.casefold()),
            ).fetchone():
                raise CampaignBindingError("A campaign with that name already exists.")
            next_campaign = CampaignBinding(
                identity, application_id, guild_id, role, handler, name, channel
            )
            checkpoint()
            provision(next_campaign)
            db.execute(
                """UPDATE bindings SET replaced_by=?, archived_at=?, channel_id=NULL, name_key=?
                   WHERE id=?""",
                (identity, int(time()), "archive:" + campaign_id, campaign_id),
            )
            db.execute(
                """INSERT INTO bindings
                   (id,application_id,guild_id,role_id,handler_id,name,channel_id,name_key,owner_id,interaction_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    identity,
                    application_id,
                    guild_id,
                    role,
                    handler,
                    name,
                    channel,
                    name.casefold(),
                    owner_id,
                    interaction_id,
                ),
            )
        return next_campaign

    def confirm_handler_transfer(self, prompt, owner):
        if prompt.blockers or prompt.review.blockers:
            raise CampaignBindingError("Resolve the blockers and run the command again.")
        prior = prompt.binding
        return self.register(
            application_id=prior.application_id,
            guild_id=prior.guild_id,
            owner_id=str(owner),
            actor_id=str(owner),
            role_id=prior.role_id,
            role_guild_id=prior.guild_id,
            handler_id=str(prompt.review.nominee),
            interaction_id=prompt.ticket,
            name=prior.name,
            channel_id=prior.channel_id,
            channel_guild_id=prior.guild_id,
            update_existing=True,
            transfer=prompt,
        )

    def register(
        self,
        *,
        application_id,
        guild_id,
        owner_id,
        actor_id,
        role_id,
        role_guild_id,
        handler_id,
        interaction_id,
        name,
        channel_id=None,
        channel_guild_id=None,
        provision=None,
        facilitator_id=None,
        update_existing=False,
        handler_selected=True,
        review_handler=False,
        transfer=None,
    ):
        # The bot supplies these values from a verified guild interaction.
        if actor_id != owner_id:
            raise CampaignBindingError("Only the Discord server owner can create a campaign.")
        if any(
            not isinstance(value, str) or not SNOWFLAKE.fullmatch(value)
            for value in (
                application_id,
                guild_id,
                owner_id,
                role_id,
                handler_id,
                interaction_id,
            )
        ):
            raise CampaignBindingError("Choose a server role and Handler from this Discord server.")
        if role_guild_id != guild_id or role_id == guild_id:
            raise CampaignBindingError("Choose a role from this server other than @everyone.")
        if facilitator_id is not None and (
            not isinstance(facilitator_id, str)
            or not SNOWFLAKE.fullmatch(facilitator_id)
            or facilitator_id == application_id
        ):
            raise CampaignBindingError("Choose a human Facilitator in this Discord server.")
        if channel_id is not None and (
            not isinstance(channel_id, str)
            or not SNOWFLAKE.fullmatch(channel_id)
            or channel_guild_id != guild_id
        ):
            raise CampaignBindingError("Choose a channel in this Discord server.")
        name = name.strip() if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80 or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise CampaignBindingError("Enter a campaign name of 1–80 characters on one line.")

        self.path.parent.mkdir(parents=True, exist_ok=True)
        parameters = (
            application_id,
            guild_id,
            role_id,
            handler_id,
            name,
            channel_id,
            facilitator_id,
        )
        with closing(sqlite3.connect(self.path, timeout=100)) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS bindings (
                    id TEXT PRIMARY KEY, application_id TEXT NOT NULL, guild_id TEXT NOT NULL,
                    role_id TEXT NOT NULL, handler_id TEXT NOT NULL, name TEXT NOT NULL,
                      channel_id TEXT,
                    name_key TEXT NOT NULL, owner_id TEXT NOT NULL, interaction_id TEXT NOT NULL,
                    UNIQUE(application_id, guild_id, name_key),
                    UNIQUE(application_id, interaction_id)
                )"""
            )
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
            if "channel_id" not in columns:
                db.execute("ALTER TABLE bindings ADD COLUMN channel_id TEXT")
            if "facilitator_id" not in columns:
                db.execute("ALTER TABLE bindings ADD COLUMN facilitator_id TEXT")
            db.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS bound_campaign_channel
                   ON bindings (application_id, guild_id, channel_id) WHERE channel_id IS
                     NOT NULL"""
            )
            previous = db.execute(
                f"SELECT {COLUMNS}, channel_id, facilitator_id, owner_id FROM bindings "
                "WHERE application_id=? AND interaction_id=?",
                (application_id, interaction_id),
            ).fetchone()
            if previous:
                if previous[1:] != (*parameters, owner_id):
                    raise CampaignBindingError(
                        "This Discord interaction already has a different binding."
                    )
                return CampaignBinding(*previous[:-1])
            if update_existing:
                result = self._update_named(
                    db,
                    parameters,
                    owner_id,
                    interaction_id,
                    columns,
                    handler_selected=handler_selected,
                    review_handler=review_handler,
                    transfer=transfer,
                )
                if result is not None:
                    return result
            if transfer is not None:
                raise CampaignBindingError("The reviewed campaign binding changed.")
            identity = uuid5(
                NAMESPACE_URL, f"harpyengine:activity:{application_id}:{interaction_id}"
            ).hex
            try:
                db.execute(
                    """INSERT INTO bindings (id,application_id,guild_id,role_id,handler_id,
                              name,channel_id,facilitator_id,name_key,owner_id,interaction_id)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (identity, *parameters, name.casefold(), owner_id, interaction_id),
                )
            except sqlite3.IntegrityError:
                raise CampaignBindingError(
                    "A campaign with that name or channel already exists on this server."
                ) from None
            binding = CampaignBinding(identity, *parameters)
            if provision:
                provision(binding)
        return binding

    def _update_named(
        self,
        db,
        parameters,
        owner,
        interaction,
        columns,
        *,
        handler_selected,
        review_handler=False,
        transfer=None,
    ):
        app, guild, role, handler, name, channel, facilitator = parameters
        active = " AND replaced_by IS NULL" if "replaced_by" in columns else ""
        row = db.execute(
            f"SELECT {COLUMNS},channel_id,facilitator_id,owner_id FROM bindings "
            f"WHERE application_id=? AND guild_id=? AND name_key=?{active}",
            (app, guild, name.casefold()),
        ).fetchone()
        if row is None:
            if (
                db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='binding_updates'"
                ).fetchone()
                and db.execute(
                    "SELECT 1 FROM binding_updates WHERE application_id=? AND interaction_id=?",
                    (app, interaction),
                ).fetchone()
            ):
                raise CampaignBindingError(
                    "This Discord interaction already has a different binding."
                )
            return None
        if row[-1] != owner:
            raise CampaignBindingError("Only the recorded campaign owner can update this binding.")
        prior = CampaignBinding(*row[:-1])
        if channel != prior.channel_id:
            raise CampaignBindingError("Choose this campaign's existing bound channel.")
        if self.rebind is None:
            raise CampaignBindingError("In-place updates are unavailable on this Activity host.")
        if review_handler and handler_selected and self.review_handler is not None:
            prompt = self._review_handler(db, prior, owner, interaction, role, handler, facilitator)
            if prompt is not None:
                return prompt
        new = CampaignBinding(
            prior.id,
            app,
            guild,
            role,
            handler if handler_selected else prior.handler_id,
            prior.name,
            channel,
            facilitator or prior.facilitator_id,
        )
        intent = [prior.id, role, handler if handler_selected else None, facilitator]
        if transfer is not None:
            intent.append(asdict(transfer.review))
        request = json.dumps(intent, sort_keys=True)
        db.execute(
            """CREATE TABLE IF NOT EXISTS binding_updates (
                 campaign_id TEXT NOT NULL, application_id TEXT NOT NULL,
                 interaction_id TEXT NOT NULL,
                 request TEXT NOT NULL, completed INTEGER NOT NULL, result TEXT,
                 PRIMARY KEY(application_id, interaction_id)
               )"""
        )
        db.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS one_pending_binding_update
               ON binding_updates(campaign_id) WHERE completed=0"""
        )
        replay = db.execute(
            """SELECT request,completed,result FROM binding_updates
               WHERE application_id=? AND interaction_id=?""",
            (app, interaction),
        ).fetchone()
        if replay:
            if replay[0] != request:
                raise CampaignBindingError(
                    "This Discord interaction already has a different binding."
                )
            if replay[1]:
                return CampaignBinding(*json.loads(replay[2]))
        if transfer is not None and transfer.binding != prior:
            raise CampaignBindingError("The campaign binding changed. Review the transfer again.")
        pending = db.execute(
            "SELECT interaction_id,request FROM binding_updates "
            "WHERE campaign_id=? AND completed=0",
            (prior.id,),
        ).fetchone()
        if pending is not None:
            if pending[1] != request:
                raise CampaignBindingError(
                    "Retry the previous binding update before making a new one."
                )
            ticket = pending[0]
        else:
            ticket = interaction
            db.execute(
                "INSERT INTO binding_updates VALUES (?,?,?,?,0,NULL)",
                (prior.id, app, ticket, request),
            )
        db.commit()  # Fence the Activity before touching the campaign database.
        try:
            self.rebind(
                prior,
                new,
                int(owner),
                ticket,
                handler_selected=handler_selected,
                facilitator_selected=facilitator is not None,
                **({"transfer": transfer.review} if transfer is not None else {}),
            )
        except CampaignBindingError:
            # Declined transactions have no campaign-side effects.
            db.execute(
                "DELETE FROM binding_updates "
                "WHERE application_id=? AND interaction_id=? AND completed=0",
                (app, ticket),
            )
            db.commit()
            raise
        db.execute("BEGIN IMMEDIATE")
        completed = db.execute(
            "SELECT completed,result FROM binding_updates "
            "WHERE application_id=? AND interaction_id=?",
            (app, ticket),
        ).fetchone()
        if completed is None:
            raise CampaignBindingError("The binding update could not be verified.")
        if completed[0]:
            return CampaignBinding(*json.loads(completed[1]))
        db.execute(
            "UPDATE bindings SET role_id=?,handler_id=?,facilitator_id=? WHERE id=?",
            (new.role_id, new.handler_id, new.facilitator_id, new.id),
        )
        outcome = json.dumps(
            [new.id, app, guild, new.role_id, new.handler_id, new.name, channel, new.facilitator_id]
        )
        db.execute(
            "UPDATE binding_updates SET completed=1,result=? "
            "WHERE application_id=? AND interaction_id=?",
            (outcome, app, ticket),
        )
        if ticket != interaction:
            db.execute(
                "INSERT OR IGNORE INTO binding_updates VALUES (?,?,?,?,1,?)",
                (prior.id, app, interaction, request, outcome),
            )
        return new

    def _review_handler(self, db, prior, owner, ticket, role, nominee, facilitator):
        pending = (
            db.execute(
                "SELECT interaction_id,request FROM binding_updates "
                "WHERE campaign_id=? AND completed=0",
                (prior.id,),
            ).fetchone()
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='binding_updates'"
            ).fetchone()
            else None
        )
        if pending:
            intended = json.loads(pending[1])
            if len(intended) == 4:
                # Keep the established recovery path for ordinary binding updates.
                return None
            if len(intended) != 5 or intended[:4] != [prior.id, role, nominee, None] or facilitator:
                raise CampaignBindingError(
                    "Retry the previous binding update before changing campaign settings."
                )
            from girlframe.services.activity_handler_transfer import HandlerTransfer

            fields = intended[4]
            fields["resets"] = tuple(fields["resets"])
            fields["blockers"] = tuple(fields["blockers"])
            return HandlerTransferPrompt(
                prior, pending[0], HandlerTransfer(**fields), recovering=True
            )
        reviewed = self.review_handler(prior, int(owner), int(nominee))
        if reviewed.previous == int(nominee):
            return None
        blockers = ()
        if role != prior.role_id or (
            facilitator is not None and facilitator != str(reviewed.facilitator)
        ):
            blockers = (
                "Use the current access role and leave Facilitator unchanged for this transfer.",
            )
        return HandlerTransferPrompt(prior, ticket, reviewed, blockers)
