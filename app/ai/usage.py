import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


class DailyLimitReached(Exception):
    pass


class UsageTracker:
    def __init__(self, path: Path, limit: int, timezone: str) -> None:
        self._path = path
        self._limit = limit
        self._timezone = ZoneInfo(timezone)
        with sqlite3.connect(path) as connection:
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

    def start(self, now: datetime) -> int:
        if now.utcoffset() is None:
            raise ValueError("Clock must include a timezone")
        day = now.astimezone(self._timezone).date().isoformat()
        with sqlite3.connect(self._path) as connection:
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
                (day, "started"),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("Could not record AI attempt")
            return cursor.lastrowid

    def finish(
        self, attempt_id: int, outcome: str, input_tokens: int | None, output_tokens: int | None
    ) -> None:
        with sqlite3.connect(self._path) as connection:
            connection.execute(
                """
                UPDATE ai_attempts
                SET outcome = ?, input_tokens = ?, output_tokens = ?
                WHERE id = ?
                """,
                (outcome, input_tokens, output_tokens, attempt_id),
            )
