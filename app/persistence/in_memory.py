from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from zoneinfo import ZoneInfo

from app.tasks.models import Task


class InMemoryTaskRepository:
    def __init__(self) -> None:
        self._tasks: dict[int, Task] = {}
        self._next_id = 1

    @contextmanager
    def transaction(self) -> Iterator[None]:
        snapshot = self._tasks.copy()
        next_id = self._next_id
        try:
            yield
        except BaseException:
            self._tasks = snapshot
            self._next_id = next_id
            raise

    def allocate_id(self) -> int:
        task_id = self._next_id
        self._next_id += 1
        return task_id

    def add(self, task: Task) -> Task:
        if task.id in self._tasks:
            raise ValueError(f"Task {task.id} already exists")
        self._tasks[task.id] = task
        return task

    def get(self, task_id: int) -> Task | None:
        return self._tasks.get(task_id)

    def save(self, task: Task) -> Task:
        current = self._tasks.get(task.id)
        if current is None:
            raise LookupError(f"Task {task.id} was not found")
        if task.version != current.version + 1:
            raise ValueError("Task was modified by another operation")
        self._tasks[task.id] = task
        return task

    def list_due_on(self, local_date: date, timezone: str) -> list[Task]:
        zone = ZoneInfo(timezone)
        tasks = (
            task
            for task in self._tasks.values()
            if task.deleted_at is None
            and task.due_at is not None
            and task.due_at.astimezone(zone).date() == local_date
        )
        return sorted(tasks, key=lambda task: (task.due_at, task.id))
