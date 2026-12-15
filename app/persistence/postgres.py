from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from app.tasks.models import Task, TaskPriority, TaskStatus

ConnectionType = Connection[dict[str, Any]]


class PostgresTaskRepository:
    def __init__(self, database_url: str) -> None:
        if not database_url:
            raise ValueError("database_url is required")
        self._database_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        self._active_connection: ContextVar[ConnectionType | None] = ContextVar(
            "task_repository_connection", default=None
        )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        active = self._active_connection.get()
        if active is not None:
            with active.transaction():
                yield
            return

        with psycopg.connect(self._database_url, row_factory=dict_row) as connection:
            token = self._active_connection.set(connection)
            try:
                with connection.transaction():
                    yield
            finally:
                self._active_connection.reset(token)

    @contextmanager
    def _connection(self) -> Iterator[ConnectionType]:
        active = self._active_connection.get()
        if active is not None:
            yield active
            return

        with self.transaction():
            connection = self._active_connection.get()
            if connection is None:
                raise RuntimeError("Transaction connection was not initialized")
            yield connection

    def allocate_id(self) -> int:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT nextval(pg_get_serial_sequence('tasks', 'id')) AS id"
            ).fetchone()
        if row is None:
            raise RuntimeError("PostgreSQL did not allocate a task ID")
        return int(row["id"])

    def add(self, task: Task) -> Task:
        with self._connection() as connection:
            row = connection.execute(
                """
                INSERT INTO tasks (
                    id, title, notes, status, priority, due_at, timezone,
                    source_message_id, created_at, updated_at, completed_at,
                    version, deleted_at, purge_after_at
                ) VALUES (
                    %(id)s, %(title)s, %(notes)s, %(status)s, %(priority)s,
                    %(due_at)s, %(timezone)s, %(source_message_id)s,
                    %(created_at)s, %(updated_at)s, %(completed_at)s,
                    %(version)s, %(deleted_at)s, %(purge_after_at)s
                )
                RETURNING *
                """,
                self._task_parameters(task),
            ).fetchone()
        if row is None:
            raise RuntimeError("PostgreSQL did not return the inserted task")
        return self._task_from_row(row)

    def get(self, task_id: int) -> Task | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = %(task_id)s",
                {"task_id": task_id},
            ).fetchone()
        return None if row is None else self._task_from_row(row)

    def save(self, task: Task) -> Task:
        current_version = task.version - 1
        parameters = self._task_parameters(task)
        parameters["current_version"] = current_version
        with self._connection() as connection:
            row = connection.execute(
                """
                UPDATE tasks SET
                    title = %(title)s,
                    notes = %(notes)s,
                    status = %(status)s,
                    priority = %(priority)s,
                    due_at = %(due_at)s,
                    timezone = %(timezone)s,
                    source_message_id = %(source_message_id)s,
                    updated_at = %(updated_at)s,
                    completed_at = %(completed_at)s,
                    version = %(version)s,
                    deleted_at = %(deleted_at)s,
                    purge_after_at = %(purge_after_at)s
                WHERE id = %(id)s AND version = %(current_version)s
                RETURNING *
                """,
                parameters,
            ).fetchone()
        if row is None:
            raise ValueError(f"Task {task.id} was modified by another operation")
        return self._task_from_row(row)

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]:
        ZoneInfo(timezone)
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE deleted_at IS NULL
                  AND due_at IS NOT NULL
                  AND (due_at AT TIME ZONE %(timezone)s)::date = %(local_date)s
                ORDER BY due_at, id
                """,
                {"timezone": timezone, "local_date": local_date},
            ).fetchall()
        return [self._task_from_row(row) for row in rows]

    @staticmethod
    def _task_parameters(task: Task) -> dict[str, Any]:
        values = task.model_dump()
        values["status"] = task.status.value
        values["priority"] = task.priority.value
        return values

    @staticmethod
    def _task_from_row(row: dict[str, Any]) -> Task:
        return Task(
            id=row["id"],
            title=row["title"],
            notes=row["notes"],
            status=TaskStatus(row["status"]),
            priority=TaskPriority(row["priority"]),
            due_at=row["due_at"],
            timezone=row["timezone"],
            source_message_id=row["source_message_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
            version=row["version"],
            deleted_at=row["deleted_at"],
            purge_after_at=row["purge_after_at"],
        )
