"""Host-private attempt accounting shared by every campaign and model."""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from girlframe.ai.model_transport import ModelBudgetExhausted, ModelUnavailable


class ActivityAIBudget:
    def __init__(self, path: Path, host_attempts: int):
        self.path = path
        self.host_attempts = host_attempts
        self.enrolled = "HARPY_ACTIVITY_ACCOUNTING_ROOT" in os.environ
        with closing(self._connect()) as connection:
            if self.enrolled:
                connection.execute("SELECT day, campaign, attempts FROM ai_daily_attempts LIMIT 0")
                return
            connection.execute(
                """CREATE TABLE IF NOT EXISTS ai_daily_attempts (
                    day TEXT NOT NULL,
                    campaign TEXT NOT NULL,
                    attempts INTEGER NOT NULL,
                    PRIMARY KEY (day, campaign)
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        if self.enrolled:
            return sqlite3.connect(
                self.path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None
            )
        return sqlite3.connect(self.path, timeout=5, isolation_level=None)

    @staticmethod
    def _day() -> str:
        return datetime.now(UTC).date().isoformat()

    @staticmethod
    def _count(connection: sqlite3.Connection, day: str, campaign: str) -> int:
        row = connection.execute(
            "SELECT attempts FROM ai_daily_attempts WHERE day = ? AND campaign = ?",
            (day, campaign),
        ).fetchone()
        return int(row[0]) if row else 0

    def used(self, campaign: str) -> int | None:
        try:
            with closing(self._connect()) as connection:
                return self._count(connection, self._day(), campaign)
        except sqlite3.Error:
            # A missing count is unknown, not an empty budget.
            return None

    def reserve(self, campaign: str, limit: int) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                day = self._day()
                if self._count(connection, day, campaign) >= limit:
                    raise ModelBudgetExhausted(
                        "This campaign has reached its daily AI attempt limit.", scope="campaign"
                    )
                total = connection.execute(
                    "SELECT COALESCE(SUM(attempts), 0) FROM ai_daily_attempts WHERE day = ?",
                    (day,),
                ).fetchone()[0]
                if total >= self.host_attempts:
                    raise ModelBudgetExhausted(
                        "The Activity host has reached its daily AI attempt limit.", scope="host"
                    )
                connection.execute(
                    """INSERT INTO ai_daily_attempts (day, campaign, attempts) VALUES (?, ?, 1)
                       ON CONFLICT (day, campaign) DO UPDATE SET attempts = attempts + 1""",
                    (day, campaign),
                )
        except sqlite3.Error:
            raise ModelUnavailable("The Activity AI usage ledger is unavailable.") from None
