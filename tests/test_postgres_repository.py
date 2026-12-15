import os
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg.errors import UniqueViolation

from app.persistence.postgres import PostgresTaskRepository
from app.tasks.models import TaskDraft, TaskStatus
from app.tasks.service import TaskService

DATABASE_URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(DATABASE_URL is None, reason="DATABASE_URL is not configured")


@pytest.fixture
def repository() -> PostgresTaskRepository:
    if DATABASE_URL is None:
        raise RuntimeError("DATABASE_URL is required")
    psycopg_url = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(psycopg_url) as connection:
        connection.execute("TRUNCATE inbound_messages, reminders, tasks RESTART IDENTITY")
    return PostgresTaskRepository(DATABASE_URL)


@pytest.fixture
def service(repository: PostgresTaskRepository) -> TaskService:
    fixed_now = datetime(2026, 1, 10, 8, tzinfo=UTC)
    return TaskService(repository, lambda: fixed_now)


def test_repository_round_trips_task(
    repository: PostgresTaskRepository,
    service: TaskService,
) -> None:
    created = service.create(
        TaskDraft(
            title="לשלם שכירות",
            notes="בדיקה מקומית",
            due_at=datetime(2026, 1, 10, 16, 30, tzinfo=UTC),
            source_message_id="wamid.001",
        )
    )

    loaded = repository.get(created.id)

    assert loaded == created
    assert loaded is not None
    assert loaded.due_at == datetime(2026, 1, 10, 16, 30, tzinfo=UTC)


def test_duplicate_source_message_rolls_back_insert(
    repository: PostgresTaskRepository,
    service: TaskService,
) -> None:
    service.create(TaskDraft(title="ראשונה", source_message_id="wamid.duplicate"))

    with pytest.raises(UniqueViolation):
        service.create(TaskDraft(title="כפולה", source_message_id="wamid.duplicate"))

    assert repository.get(2) is None


def test_transaction_rolls_back_task_creation(
    repository: PostgresTaskRepository,
    service: TaskService,
) -> None:
    with pytest.raises(RuntimeError, match="forced rollback"):
        with repository.transaction():
            created = service.create(TaskDraft(title="לא אמורה להישמר"))
            assert repository.get(created.id) is not None
            raise RuntimeError("forced rollback")

    assert repository.get(1) is None


def test_optimistic_lock_rejects_stale_update(
    repository: PostgresTaskRepository,
    service: TaskService,
) -> None:
    created = service.create(TaskDraft(title="מצב מקביל"))
    first_reader = repository.get(created.id)
    stale_reader = repository.get(created.id)
    assert first_reader is not None
    assert stale_reader is not None

    first_update = first_reader.transition_to(
        TaskStatus.IN_PROGRESS, datetime(2026, 1, 10, 9, tzinfo=UTC)
    )
    repository.save(first_update)
    stale_update = stale_reader.transition_to(
        TaskStatus.DONE, datetime(2026, 1, 10, 10, tzinfo=UTC)
    )

    with pytest.raises(ValueError, match="modified by another operation"):
        repository.save(stale_update)


def test_parameterized_sql_keeps_injection_string_as_data(
    repository: PostgresTaskRepository,
    service: TaskService,
) -> None:
    payload = "משימה'); DROP TABLE tasks; --"
    created = service.create(TaskDraft(title=payload))

    loaded = repository.get(created.id)

    assert loaded is not None
    assert loaded.title == payload
    assert repository.get(created.id) is not None


def test_list_due_on_uses_requested_timezone(
    repository: PostgresTaskRepository,
    service: TaskService,
) -> None:
    matching = service.create(
        TaskDraft(
            title="היום",
            due_at=datetime(2026, 1, 10, 21, 30, tzinfo=UTC),
        )
    )
    service.create(
        TaskDraft(
            title="מחר",
            due_at=datetime(2026, 1, 10, 22, 30, tzinfo=UTC),
        )
    )

    tasks = service.list_due_on(datetime(2026, 1, 10).date(), "Asia/Jerusalem")

    assert [task.id for task in tasks] == [matching.id]
