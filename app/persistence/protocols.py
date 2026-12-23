from contextlib import AbstractContextManager
from datetime import date, datetime
from typing import Protocol

from app.reminders.models import Reminder
from app.tasks.models import Task, TaskPriority, TaskStatus


class TaskRepository(Protocol):
    def transaction(self) -> AbstractContextManager[None]: ...

    def allocate_id(self) -> int: ...

    def add(self, task: Task) -> Task: ...

    def get(self, task_id: int) -> Task | None: ...

    def save(self, task: Task) -> Task: ...

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]: ...

    def list_tasks(
        self,
        search: str | None,
        status: TaskStatus | None,
        limit: int,
        offset: int,
        *,
        deleted: bool = False,
        priority: TaskPriority | None = None,
    ) -> tuple[list[Task], int]: ...


class ReminderRepository(Protocol):
    def transaction(self) -> AbstractContextManager[None]: ...

    def add_reminder(
        self, task_id: int, scheduled_at: datetime, expected_task_version: int | None = None
    ) -> Reminder: ...

    def get_reminder(self, reminder_id: int) -> Reminder | None: ...

    def list_reminders(self, limit: int) -> list[Reminder]: ...

    def reschedule_reminder(
        self, reminder_id: int, expected_at: datetime, scheduled_at: datetime
    ) -> Reminder: ...


class ApplicationRepository(TaskRepository, ReminderRepository, Protocol):
    pass
