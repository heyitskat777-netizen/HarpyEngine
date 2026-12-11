"""Private membership stream evidence produced by the exact guarded app process."""

import os
from uuid import uuid4

import pytest
from activity_maintenance import Gate
from discord_session import DiscordConfig, DiscordSessions

PRIOR = "1" * 40
TARGET = "2" * 40
SEAL = "3" * 64
GUILDS = frozenset({"fixture-guild-one", "fixture-guild-two"})
TABLE = "operator_member_gateway_v1"


def no_network(*_args, **_kwargs):
    pytest.fail("A local membership readiness report must not call the provider.")


class HeldLaunch:
    def __init__(self, tmp_path):
        self.now = 100.0
        self.gate = Gate(tmp_path / "maintenance.sqlite3", clock=lambda: self.now)
        self.token = uuid4().hex
        self.nonce = uuid4().hex
        # The shipped app reads these controller-owned proofs. It does not
        # install the updater schema or authorize the actual cutover.
        with self.gate.transaction() as db:
            db.execute(
                """CREATE TABLE operator_cutover(
                    token TEXT PRIMARY KEY, target TEXT, phase TEXT, backup_digest TEXT
                )"""
            )
            db.execute(
                """CREATE TABLE operator_reopen_check(
                    token TEXT PRIMARY KEY, sha TEXT, epoch TEXT, pid INTEGER, result TEXT
                )"""
            )
            db.execute(
                "UPDATE host SET epoch=?,sha=?,pid=?,reservation=?,ready=NULL WHERE id=1",
                (uuid4().hex, PRIOR, 88, self.token),
            )
            db.execute(
                "INSERT INTO operator_cutover VALUES(?,?,'sealed',?)",
                (self.token, TARGET, SEAL),
            )
        self.epoch = self.gate.start(TARGET, os.getpid(), self.token)
        self.gate.heartbeat(self.epoch)

    def arm(self):
        # Only the operator creates this table and grants the short-lived request.
        with self.gate.transaction() as db:
            db.execute(
                f"""CREATE TABLE {TABLE}(
                  token TEXT PRIMARY KEY, nonce TEXT NOT NULL, seal TEXT NOT NULL,
                  sha TEXT NOT NULL, armed_at REAL NOT NULL, expires_at REAL NOT NULL,
                  sample_nonce TEXT, sample_pid INTEGER, sample_epoch TEXT, sampled_at REAL,
                  sample_phase TEXT, configured INTEGER, ready INTEGER
                )"""
            )
            db.execute(
                f"INSERT INTO {TABLE}(token,nonce,seal,sha,armed_at,expires_at) "
                "VALUES(?,?,?,?,?,?)",
                (self.token, self.nonce, SEAL, TARGET, self.now, self.now + 90),
            )

    def report(self, sessions, *, nonce=None):
        sessions.report_member_gateway(
            self.gate,
            token=self.token,
            nonce=self.nonce if nonce is None else nonce,
            epoch=self.epoch,
            guarded_guilds=GUILDS,
        )

    def sample(self):
        with self.gate.transaction() as db:
            return dict(db.execute(f"SELECT * FROM {TABLE}").fetchone())


@pytest.fixture
def launch(tmp_path):
    return HeldLaunch(tmp_path)


def membership_sessions(*, requested=True):
    config = DiscordConfig(
        "fixture-application", "", "", multi_server=True, member_events=requested
    )
    return DiscordSessions(config, request=no_network)


def test_unarmed_gateway_reports_leave_ordinary_health_and_schema_unchanged(launch):
    subscriptions = membership_sessions()
    subscriptions.membership_gateway_ready(GUILDS)
    launch.report(subscriptions)
    assert launch.gate.status()["fresh"]
    with launch.gate.transaction() as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (TABLE,)).fetchone() is None


@pytest.mark.parametrize(
    ("requested", "covered", "ready"),
    [(False, GUILDS, 0), (True, (), 0), (True, ("fixture-guild-one",), 0), (True, GUILDS, 1)],
    ids=["not-requested", "fallback", "partial-coverage", "accepted"],
)
def test_report_uses_the_membership_cache_coverage(launch, requested, covered, ready):
    launch.arm()
    subscriptions = membership_sessions(requested=requested)
    subscriptions.membership_gateway_ready(covered)
    launch.report(subscriptions)
    row = launch.sample()
    assert (row["configured"], row["ready"]) == (int(requested), ready)
    assert (row["sample_nonce"], row["sample_pid"], row["sample_epoch"]) == (
        launch.nonce,
        os.getpid(),
        launch.epoch,
    )
    assert (row["sampled_at"], row["sample_phase"]) == (launch.now, "held")


def test_wrong_or_expired_launch_cannot_refresh_a_gateway_receipt(launch):
    launch.arm()
    subscriptions = membership_sessions()
    subscriptions.membership_gateway_ready(GUILDS)
    launch.report(subscriptions, nonce=uuid4().hex)
    assert launch.sample()["sample_nonce"] is None

    with launch.gate.transaction() as db:
        db.execute("UPDATE host SET pid=? WHERE id=1", (os.getpid() + 1,))
    launch.report(subscriptions)
    assert launch.sample()["sample_nonce"] is None

    with launch.gate.transaction() as db:
        db.execute("UPDATE host SET pid=? WHERE id=1", (os.getpid(),))
    launch.report(subscriptions)
    assert launch.sample()["sampled_at"] == launch.now

    # Even the same PID cannot replay this nonce across native process epochs.
    before = launch.sample()
    launch.now += 1
    launch.epoch = uuid4().hex
    with launch.gate.transaction() as db:
        db.execute("UPDATE host SET epoch=?,ready=? WHERE id=1", (launch.epoch, launch.now))
    launch.report(subscriptions)
    assert launch.sample() == before

    launch.epoch = before["sample_epoch"]
    launch.now = before["expires_at"] + 1
    with launch.gate.transaction() as db:
        db.execute("UPDATE host SET epoch=?,ready=? WHERE id=1", (launch.epoch, launch.now))
    launch.report(subscriptions)
    assert launch.sample() == before


def test_reopened_gateway_proof_is_sampled_again_and_cleared_on_disconnect(launch):
    launch.arm()
    subscriptions = membership_sessions()
    subscriptions.membership_gateway_ready(GUILDS)
    launch.report(subscriptions)
    held = launch.sample()
    assert (held["sample_phase"], held["ready"]) == ("held", 1)

    # Model an open admission state without a matching receipt from the
    # host-owned controller. It must not promote or refresh the held sample.
    with launch.gate.transaction() as db:
        db.execute("UPDATE host SET reservation=NULL WHERE id=1")
        db.execute("UPDATE operator_cutover SET phase='applied' WHERE token=?", (launch.token,))
    launch.now += 1
    launch.gate.heartbeat(launch.epoch)
    launch.report(subscriptions)
    assert launch.sample() == held

    with launch.gate.transaction() as db:
        db.execute(
            "INSERT INTO operator_reopen_check VALUES(?,?,?,?,'pending')",
            (launch.token, TARGET, launch.epoch, os.getpid()),
        )
    launch.report(subscriptions)
    assert (launch.sample()["sample_phase"], launch.sample()["sampled_at"]) == ("open", launch.now)
    assert launch.sample()["ready"] == 1

    subscriptions.membership_gateway_ready(())
    launch.now += 1
    launch.gate.heartbeat(launch.epoch)
    launch.report(subscriptions)
    assert (launch.sample()["sample_phase"], launch.sample()["ready"]) == ("open", 0)
