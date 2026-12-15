from datetime import UTC, datetime

import pytest

from app.persistence.in_memory import InMemoryTaskRepository
from app.tasks.models import TaskDraft, TaskStatus
from app.tasks.service import TaskService


@pytest.fixture
def repository() -> InMemoryTaskRepository:
    return InMemoryTaskRepository()


@pytest.fixture
def service(repository: InMemoryTaskRepository) -> TaskService:
    return TaskService(repository, lambda: datetime(2026, 1, 10, 12, 0, tzinfo=UTC))


def test_create_task_assigns_number_and_utc_timestamp(service: TaskService) -> None:
    task = service.create(TaskDraft(title="לשלם שכירות"))

    assert task.id == 1
    assert task.status is TaskStatus.TODO
    assert task.created_at == datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


def test_complete_task_records_completion_and_increments_version(service: TaskService) -> None:
    created = service.create(TaskDraft(title="להתקשר לרופא"))

    completed = service.complete(created.id)

    assert completed.status is TaskStatus.DONE
    assert completed.completed_at == datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    assert completed.version == created.version + 1


def test_invalid_transition_does_not_save_partial_change(
    service: TaskService,
    repository: InMemoryTaskRepository,
) -> None:
    created = service.create(TaskDraft(title="משימה חדשה"))
    completed = service.complete(created.id)

    with pytest.raises(ValueError, match="Invalid task transition"):
        completed.transition_to(TaskStatus.DONE, datetime(2026, 1, 11, tzinfo=UTC))

    assert repository.get(created.id) == completed


def test_transaction_rolls_back_in_memory_changes(
    repository: InMemoryTaskRepository,
    service: TaskService,
) -> None:
    with pytest.raises(RuntimeError, match="forced rollback"):
        with repository.transaction():
            created = service.create(TaskDraft(title="לא אמורה להישמר"))
            assert repository.get(created.id) is not None
            raise RuntimeError("forced rollback")

    assert repository.get(1) is None
