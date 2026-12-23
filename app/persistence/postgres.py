from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from app.reminders.models import Reminder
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

    def ping(self) -> None:
        with self._connection() as connection:
            connection.execute("SELECT 1")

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
                    created_at, updated_at, completed_at,
                    version, deleted_at, purge_after_at
                ) VALUES (
                    %(id)s, %(title)s, %(notes)s, %(status)s, %(priority)s,
                    %(due_at)s, %(timezone)s,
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

    def list_tasks(
        self,
        search: str | None,
        status: TaskStatus | None,
        limit: int,
        offset: int,
        *,
        deleted: bool = False,
        priority: TaskPriority | None = None,
    ) -> tuple[list[Task], int]:
        escaped_search = (
            search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            if search is not None
            else None
        )
        parameters = {
            "status": status.value if status is not None else None,
            "priority": priority.value if priority is not None else None,
            "search": f"%{escaped_search}%" if escaped_search is not None else None,
            "limit": limit,
            "offset": offset,
            "deleted": deleted,
        }

        with self._connection() as connection:
            count_row = connection.execute(
                """
                SELECT COUNT(*) AS total FROM tasks
                WHERE ((%(deleted)s AND deleted_at IS NOT NULL)
                       OR (NOT %(deleted)s AND deleted_at IS NULL))
                  AND (%(status)s::text IS NULL OR status = %(status)s)
                  AND (%(priority)s::text IS NULL OR priority = %(priority)s)
                  AND (
                    %(search)s::text IS NULL
                    OR title ILIKE %(search)s ESCAPE E'\\\\'
                    OR notes ILIKE %(search)s ESCAPE E'\\\\'
                  )
                """,
                parameters,
            ).fetchone()
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE ((%(deleted)s AND deleted_at IS NOT NULL)
                       OR (NOT %(deleted)s AND deleted_at IS NULL))
                  AND (%(status)s::text IS NULL OR status = %(status)s)
                  AND (%(priority)s::text IS NULL OR priority = %(priority)s)
                  AND (
                    %(search)s::text IS NULL
                    OR title ILIKE %(search)s ESCAPE E'\\\\'
                    OR notes ILIKE %(search)s ESCAPE E'\\\\'
                  )
                ORDER BY created_at DESC, id DESC
                LIMIT %(limit)s OFFSET %(offset)s
                """,
                parameters,
            ).fetchall()

        if count_row is None:
            raise RuntimeError("PostgreSQL did not return a task count")
        return [self._task_from_row(row) for row in rows], int(count_row["total"])

    def add_reminder(
        self, task_id: int, scheduled_at: datetime, expected_task_version: int | None = None
    ) -> Reminder:
        with self._connection() as connection:
            active_task = connection.execute(
                """
                SELECT id FROM tasks
                WHERE id = %(task_id)s AND deleted_at IS NULL
                  AND (%(version)s::bigint IS NULL OR version = %(version)s)
                FOR UPDATE
                """,
                {"task_id": task_id, "version": expected_task_version},
            ).fetchone()
            if active_task is None:
                raise ValueError("Task was modified or is not active")
            row = connection.execute(
                """
                INSERT INTO reminders (task_id, scheduled_at, status)
                VALUES (%(task_id)s, %(scheduled_at)s, 'pending')
                RETURNING id, task_id, scheduled_at
                """,
                {"task_id": task_id, "scheduled_at": scheduled_at},
            ).fetchone()
        if row is None:
            raise RuntimeError("PostgreSQL did not return the inserted reminder")
        return Reminder(row["id"], row["task_id"], row["scheduled_at"])

    def get_reminder(self, reminder_id: int) -> Reminder | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT r.id, r.task_id, r.scheduled_at FROM reminders r
                JOIN tasks t ON t.id = r.task_id
                WHERE r.id = %(id)s AND r.status = 'pending' AND t.deleted_at IS NULL
                """,
                {"id": reminder_id},
            ).fetchone()
        return None if row is None else Reminder(row["id"], row["task_id"], row["scheduled_at"])

    def list_reminders(self, limit: int) -> list[Reminder]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT r.id, r.task_id, r.scheduled_at FROM reminders r
                JOIN tasks t ON t.id = r.task_id
                WHERE r.status = 'pending' AND t.deleted_at IS NULL
                ORDER BY r.scheduled_at, r.id LIMIT %(limit)s
                """,
                {"limit": limit},
            ).fetchall()
        return [Reminder(row["id"], row["task_id"], row["scheduled_at"]) for row in rows]

    def reschedule_reminder(
        self, reminder_id: int, expected_at: datetime, scheduled_at: datetime
    ) -> Reminder:
        with self._connection() as connection:
            row = connection.execute(
                """
                UPDATE reminders r SET scheduled_at = %(scheduled_at)s
                WHERE r.id = %(id)s AND r.status = 'pending'
                  AND r.scheduled_at = %(expected_at)s
                  AND EXISTS (
                      SELECT 1 FROM tasks t WHERE t.id = r.task_id AND t.deleted_at IS NULL
                  )
                RETURNING r.id, r.task_id, r.scheduled_at
                """,
                {"id": reminder_id, "expected_at": expected_at, "scheduled_at": scheduled_at},
            ).fetchone()
        if row is None:
            raise ValueError("Reminder was modified or is not active")
        return Reminder(row["id"], row["task_id"], row["scheduled_at"])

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
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
            version=row["version"],
            deleted_at=row["deleted_at"],
            purge_after_at=row["purge_after_at"],
        )
