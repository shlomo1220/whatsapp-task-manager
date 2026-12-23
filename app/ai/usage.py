import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo


class AttemptOutcome(StrEnum):
    STARTED = "started"


class DailyLimitReached(Exception):
    pass


class UsageTracker:
    def __init__(self, path: Path, limit: int, timezone: str) -> None:
        self._path = path
        self._limit = limit
        self._timezone = ZoneInfo(timezone)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_attempts (
                    id INTEGER PRIMARY KEY,
                    local_day TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    input_tokens INTEGER,
                    output_tokens INTEGER
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_ai_attempts_local_day ON ai_attempts (local_day)"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=5.0)) as connection:
            connection.execute("PRAGMA busy_timeout=5000")
            with connection:
                yield connection

    def start(self, now: datetime) -> int:
        if now.utcoffset() is None:
            raise ValueError("Clock must include a timezone")
        day = now.astimezone(self._timezone).date().isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM ai_attempts WHERE local_day = ?", (day,)
            ).fetchone()
            if count is None:
                raise RuntimeError("Could not count AI attempts")
            if count[0] >= self._limit:
                raise DailyLimitReached
            cursor = connection.execute(
                "INSERT INTO ai_attempts (local_day, outcome) VALUES (?, ?)",
                (day, AttemptOutcome.STARTED.value),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("Could not record AI attempt")
            return cursor.lastrowid

    def finish(
        self, attempt_id: int, outcome: str, input_tokens: int | None, output_tokens: int | None
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE ai_attempts
                SET outcome = ?, input_tokens = ?, output_tokens = ?
                WHERE id = ?
                """,
                (outcome, input_tokens, output_tokens, attempt_id),
            )
