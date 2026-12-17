"""Generation-bound Discord gameplay admission on the native maintenance gate."""

from hashlib import sha256
from http import HTTPStatus

from activity_maintenance import DISCORD_INSTANCE, INSTANCE, MAX_HEARTBEAT_AGE, MaintenanceError
from discord_session import SignInError

# The durable row binds the native view to the OAuth session issued in this
# process. Expired rows cannot authorize a write, even if the bearer still works.
TABLE = """CREATE TABLE IF NOT EXISTS activity_launch_lease_v1 (
    document TEXT PRIMARY KEY, epoch TEXT NOT NULL, principal TEXT NOT NULL,
    instance TEXT NOT NULL, bearer_digest TEXT NOT NULL, checked REAL NOT NULL
)"""


class ActivityAdmissions:
    def __init__(self, gate, membership):
        self.gate, self.membership = gate, membership
        with gate.transaction() as db:
            db.execute(TABLE)

    @staticmethod
    def denied():
        return SignInError(
            HTTPStatus.UNAUTHORIZED, "Sign in again to verify the current Discord launch."
        )

    def admit(self, document, principal, instance, user, bearer, *, sign_in=False):
        if not (
            isinstance(document, str)
            and INSTANCE.fullmatch(document)
            and isinstance(instance, str)
            and DISCORD_INSTANCE.fullmatch(instance)
            and isinstance(bearer, str)
            and bearer
        ):
            raise self.denied()
        binding = (principal, instance, sha256(bearer.encode("utf-8")).hexdigest())

        with self.gate.transaction() as db:
            epoch, now = self.current(db)
            if sign_in:
                view = db.execute(
                    "SELECT principal,retired FROM views WHERE id=?", (document,)
                ).fetchone()
                if view is not None and (
                    view["retired"] or view["principal"] not in (None, principal)
                ):
                    raise SignInError(
                        HTTPStatus.CONFLICT, "This Activity view has ended. Close and reopen it."
                    )
            else:
                checked = self.active(db, document, epoch, now, binding)
                if now - checked < MAX_HEARTBEAT_AGE:
                    self.gate._enter(db, document, principal, instance)
                    return

        # The request still owns an in-flight token. Network I/O never holds the
        # SQLite transaction. Admission and lease publication recheck the fence.
        if self.membership(instance, user) is not True:
            raise SignInError(
                HTTPStatus.SERVICE_UNAVAILABLE, "Discord could not verify this Activity launch."
            )

        with self.gate.transaction() as db:
            current, now = self.current(db)
            if current != epoch:
                raise self.denied()
            if not sign_in:
                self.active(db, document, epoch, now, binding)
            self.gate._enter(db, document, principal, instance)
            db.execute(
                "INSERT OR REPLACE INTO activity_launch_lease_v1 VALUES (?,?,?,?,?,?)",
                (document, epoch, *binding, now),
            )

    def current(self, db):
        self.gate._open(db)
        state = self.gate._status(db)
        if not state["fresh"] or not state["epoch"] or not state["inflight"]:
            raise MaintenanceError("The current Activity admission fence is unverified.")
        return state["epoch"], self.gate.clock()

    def active(self, db, document, epoch, now, binding):
        row = db.execute(
            """SELECT l.epoch,l.principal,l.instance,l.bearer_digest,l.checked,v.heard,v.retired
                 FROM activity_launch_lease_v1 l JOIN views v ON v.id=l.document
                WHERE l.document=?""",
            (document,),
        ).fetchone()
        if (
            row is None
            or tuple(row[:4]) != (epoch, *binding)
            or row["retired"]
            or not 0 <= now - row["heard"] < MAX_HEARTBEAT_AGE
            or not 0 <= now - row["checked"]
        ):
            raise self.denied()
        return row["checked"]
