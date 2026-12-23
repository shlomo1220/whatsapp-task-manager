from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from threading import RLock
from zoneinfo import ZoneInfo

from app.reminders.models import Reminder
from app.tasks.models import Task, TaskPriority, TaskStatus


class InMemoryTaskRepository:
    def __init__(self) -> None:
        self._tasks: dict[int, Task] = {}
        self._lock = RLock()
        self._next_id = 1
        self._reminders: dict[int, Reminder] = {}
        self._next_reminder_id = 1

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            snapshot = self._tasks.copy()
            next_id = self._next_id
            reminders_snapshot = self._reminders.copy()
            next_reminder_id = self._next_reminder_id
            try:
                yield
            except BaseException:
                self._tasks = snapshot
                self._next_id = next_id
                self._reminders = reminders_snapshot
                self._next_reminder_id = next_reminder_id
                raise

    def allocate_id(self) -> int:
        with self._lock:
            task_id = self._next_id
            self._next_id += 1
            return task_id

    def add(self, task: Task) -> Task:
        with self._lock:
            if task.id in self._tasks:
                raise ValueError(f"Task {task.id} already exists")
            self._tasks[task.id] = task
            return task

    def get(self, task_id: int) -> Task | None:
        with self._lock:
            return self._tasks.get(task_id)

    def save(self, task: Task) -> Task:
        with self._lock:
            current = self._tasks.get(task.id)
            if current is None:
                raise LookupError(f"Task {task.id} was not found")
            if task.version != current.version + 1:
                raise ValueError("Task was modified by another operation")
            self._tasks[task.id] = task
            return task

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]:
        zone = ZoneInfo(timezone)
        with self._lock:
            tasks = (
                task
                for task in self._tasks.values()
                if task.deleted_at is None
                and task.due_at is not None
                and task.due_at.astimezone(zone).date() == local_date
            )
            return sorted(tasks, key=lambda task: (task.due_at, task.id))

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
        query = search.casefold() if search is not None else None
        with self._lock:
            matching = [
                task
                for task in self._tasks.values()
                if (task.deleted_at is not None) == deleted
                and (status is None or task.status is status)
                and (priority is None or task.priority is priority)
                and (
                    query is None
                    or query in task.title.casefold()
                    or query in task.notes.casefold()
                )
            ]
        matching.sort(key=lambda task: (task.created_at, task.id), reverse=True)
        total = len(matching)
        return matching[offset : offset + limit], total

    def add_reminder(
        self, task_id: int, scheduled_at: datetime, expected_task_version: int | None = None
    ) -> Reminder:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task.deleted_at is not None:
                raise LookupError("Task is not active")
            if expected_task_version is not None and task.version != expected_task_version:
                raise ValueError("Task was modified")
            reminder = Reminder(self._next_reminder_id, task_id, scheduled_at)
            self._next_reminder_id += 1
            self._reminders[reminder.id] = reminder
            return reminder

    def get_reminder(self, reminder_id: int) -> Reminder | None:
        with self._lock:
            reminder = self._reminders.get(reminder_id)
            if reminder is None:
                return None
            task = self._tasks.get(reminder.task_id)
            return reminder if task is not None and task.deleted_at is None else None

    def list_reminders(self, limit: int) -> list[Reminder]:
        with self._lock:
            reminders = (
                reminder
                for reminder in self._reminders.values()
                if self.get_reminder(reminder.id) is not None
            )
            return sorted(reminders, key=lambda reminder: (reminder.scheduled_at, reminder.id))[
                :limit
            ]

    def reschedule_reminder(
        self, reminder_id: int, expected_at: datetime, scheduled_at: datetime
    ) -> Reminder:
        with self._lock:
            reminder = self.get_reminder(reminder_id)
            if reminder is None or reminder.scheduled_at != expected_at:
                raise ValueError("Reminder was modified or is not active")
            updated = Reminder(reminder.id, reminder.task_id, scheduled_at)
            self._reminders[reminder.id] = updated
            return updated
