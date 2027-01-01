"""Host-private attempt accounting shared by every campaign and model."""

import logging
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from girlframe.ai.model_transport import ModelBudgetExhausted, ModelUnavailable, TokenUsage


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

            connection.execute(
                """CREATE TABLE IF NOT EXISTS ai_provider_attempts (
                    id TEXT PRIMARY KEY, day TEXT NOT NULL, campaign TEXT NOT NULL,
                    role TEXT NOT NULL, task TEXT NOT NULL, model TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'reserved',
                    input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER,
                    cache_write_tokens INTEGER, ttl_30m_tokens INTEGER, ttl_12h_tokens INTEGER,
                    reasoning_tokens INTEGER
                )"""
            )
            connection.execute(
                """CREATE INDEX IF NOT EXISTS ai_provider_day
                   ON ai_provider_attempts (day, campaign)"""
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

    def reserve(
        self,
        campaign: str,
        limit: int,
        *,
        role: str = "unassigned",
        task: str = "unknown",
        model: str = "unknown",
    ) -> str | None:
        identity = uuid4().hex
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
                # Owner-enrolled ledgers and the separate sealed Pilot use only the existing cap.
                if self.enrolled or role == "unassigned":
                    return None
                connection.execute(
                    """INSERT INTO ai_provider_attempts (id, day, campaign, role, task, model)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (identity, day, campaign, role, task, model),
                )
                return identity
        except sqlite3.Error:
            raise ModelUnavailable("The Activity AI usage ledger is unavailable.") from None

    def finish(self, identity: str | None, status: str, usage: TokenUsage | None) -> None:
        # A lost accounting write must never make the caller retry a paid response.
        if self.enrolled or identity is None:
            return
        fields = (
            "input_tokens",
            "output_tokens",
            "cached_tokens",
            "cache_write_tokens",
            "ttl_30m_tokens",
            "ttl_12h_tokens",
            "reasoning_tokens",
        )
        counts = tuple(getattr(usage, name, None) for name in fields)
        try:
            with closing(self._connect()) as connection:
                connection.execute(
                    """UPDATE ai_provider_attempts SET status=?, input_tokens=?, output_tokens=?,
                       cached_tokens=?, cache_write_tokens=?, ttl_30m_tokens=?, ttl_12h_tokens=?,
                       reasoning_tokens=? WHERE id=? AND status='reserved'""",
                    (status, *counts, identity),
                )
        except sqlite3.Error:
            logging.getLogger(__name__).warning("Activity AI usage could not be finalized.")

    def tokens_today(self, campaign: str) -> dict[str, int | None] | None:
        """Sum reported values only. Keep coverage visible even after restart or upgrade."""
        if self.enrolled:
            return None
        try:
            with closing(self._connect()) as connection:
                connection.row_factory = sqlite3.Row
                row = connection.execute(
                    """SELECT COUNT(*) AS tracked_attempts,
                              COUNT(input_tokens) AS reported_usage_calls,
                              SUM(input_tokens) AS input_tokens,
                              SUM(output_tokens) AS output_tokens,
                              COUNT(cached_tokens) AS cached_calls,
                              SUM(cached_tokens) AS cached_tokens,
                              COUNT(cache_write_tokens) AS write_calls,
                              SUM(cache_write_tokens) AS cache_write_tokens,
                              COUNT(ttl_30m_tokens) AS split_calls,
                              SUM(ttl_30m_tokens) AS ttl_30m_tokens,
                              SUM(ttl_12h_tokens) AS ttl_12h_tokens,
                              COUNT(reasoning_tokens) AS reasoning_calls,
                              SUM(reasoning_tokens) AS reasoning_tokens
                       FROM ai_provider_attempts WHERE day=? AND campaign=?""",
                    (self._day(), campaign),
                ).fetchone()
                return dict(row)
        except sqlite3.Error:
            return None
