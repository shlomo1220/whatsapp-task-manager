from datetime import UTC, datetime

from app.commands.deterministic import DeterministicCommandHandler
from app.persistence.in_memory import InMemoryTaskRepository
from app.persistence.inbound_memory import InMemoryInboundMessageRepository
from app.tasks.service import TaskService
from app.whatsapp.models import WebhookMessage
from app.whatsapp.outbound import InMemoryWhatsAppOutboundClient
from app.whatsapp.processing import InboundMessageProcessor


def make_processor() -> tuple[
    InboundMessageProcessor,
    InMemoryTaskRepository,
    InMemoryWhatsAppOutboundClient,
]:
    fixed_now = datetime(2026, 1, 10, 8, tzinfo=UTC)
    task_repository = InMemoryTaskRepository()
    task_service = TaskService(task_repository, lambda: fixed_now)
    command_handler = DeterministicCommandHandler(task_service, lambda: fixed_now, "Asia/Jerusalem")
    outbound = InMemoryWhatsAppOutboundClient()
    processor = InboundMessageProcessor(
        InMemoryInboundMessageRepository(),
        command_handler,
        outbound,
        "972501234567",
        lambda: fixed_now,
    )
    return processor, task_repository, outbound


def message(body: str, message_id: str = "wamid.1") -> WebhookMessage:
    return WebhookMessage.model_validate(
        {
            "from": "972501234567",
            "id": message_id,
            "timestamp": "1736500000",
            "type": "text",
            "text": {"body": body},
        }
    )


def test_allowed_text_message_creates_one_task_and_reply() -> None:
    processor, tasks, outbound = make_processor()

    processor.process(message("צור משימה: לשלם שכירות"))

    stored_task = tasks.get(1)
    assert stored_task is not None
    assert stored_task.source_message_id == "wamid.1"
    assert outbound.messages == [("972501234567", "נוספה משימה 1: לשלם שכירות")]


def test_duplicate_message_is_processed_once() -> None:
    processor, tasks, outbound = make_processor()
    duplicate = message("צור משימה: להתקשר לרופא")

    processor.process(duplicate)
    processor.process(duplicate)

    assert tasks.get(1) is not None
    assert tasks.get(2) is None
    assert len(outbound.messages) == 1


def test_unallowed_sender_cannot_mutate_or_receive_reply() -> None:
    processor, tasks, outbound = make_processor()
    unallowed = message("צור משימה: פעולה אסורה").model_copy(update={"from_": "972509999999"})

    processor.process(unallowed)

    assert tasks.get(1) is None
    assert outbound.messages == []


def test_unsupported_message_type_is_ignored() -> None:
    processor, tasks, outbound = make_processor()
    unsupported = message("ignored").model_copy(update={"type": "image", "text": None})

    processor.process(unsupported)

    assert tasks.get(1) is None
    assert outbound.messages == []
