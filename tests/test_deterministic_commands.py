from datetime import UTC, datetime

from app.commands.deterministic import DeterministicCommandHandler
from app.persistence.in_memory import InMemoryTaskRepository
from app.tasks.models import TaskDraft, TaskStatus
from app.tasks.service import TaskService


def make_handler() -> tuple[DeterministicCommandHandler, InMemoryTaskRepository]:
    repository = InMemoryTaskRepository()
    fixed_now = datetime(2026, 1, 10, 8, tzinfo=UTC)
    service = TaskService(repository, lambda: fixed_now)
    return DeterministicCommandHandler(service, lambda: fixed_now, "Asia/Jerusalem"), repository


def test_create_command_returns_task_number() -> None:
    handler, repository = make_handler()

    result = handler.handle("צור משימה: לשלם שכירות")

    assert result is not None
    assert result.mutated is True
    assert result.text == "נוספה משימה 1: לשלם שכירות"
    assert repository.get(1) is not None


def test_complete_command_marks_existing_task_done() -> None:
    handler, repository = make_handler()
    service = TaskService(repository, lambda: datetime(2026, 1, 10, 8, tzinfo=UTC))
    created = service.create(TaskDraft(title="להתקשר לרופא"))

    result = handler.handle(f"סיימתי את משימה {created.id}")

    assert result is not None
    completed = repository.get(created.id)
    assert completed is not None
    assert completed.status is TaskStatus.DONE


def test_list_today_is_deterministic_and_does_not_mutate() -> None:
    handler, _ = make_handler()

    result = handler.handle("מה יש לי היום")

    assert result is not None
    assert result.mutated is False
    assert result.text == "אין משימות מתוזמנות להיום."


def test_ambiguous_input_does_not_mutate() -> None:
    handler, repository = make_handler()

    result = handler.handle("מחר משהו לגבי המשימה אולי תזכיר לי")

    assert result is None
    assert repository.get(1) is None
