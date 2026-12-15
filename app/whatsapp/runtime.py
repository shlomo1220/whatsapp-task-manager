from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.commands.deterministic import DeterministicCommandHandler
from app.config import Settings
from app.persistence.in_memory import InMemoryTaskRepository
from app.persistence.inbound import (
    InboundMessageRepository,
    PostgresInboundMessageRepository,
)
from app.persistence.inbound_memory import InMemoryInboundMessageRepository
from app.persistence.postgres import PostgresTaskRepository
from app.persistence.protocols import TaskRepository
from app.tasks.service import TaskService
from app.whatsapp.outbound import (
    InMemoryWhatsAppOutboundClient,
    MetaCloudWhatsAppClient,
    WhatsAppOutboundClient,
)
from app.whatsapp.processing import InboundMessageProcessor

Clock = Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class WhatsAppRuntime:
    processor: InboundMessageProcessor
    outbound_client: WhatsAppOutboundClient


def _utc_now() -> datetime:
    return datetime.now(UTC)


def build_whatsapp_runtime(
    settings: Settings,
    clock: Clock = _utc_now,
    outbound_client: WhatsAppOutboundClient | None = None,
) -> WhatsAppRuntime:
    if settings.allowed_whatsapp_number is None:
        raise ValueError("ALLOWED_WHATSAPP_NUMBER is required for WhatsApp runtime")

    task_repository: TaskRepository
    inbound_repository: InboundMessageRepository
    if settings.database_url is None:
        task_repository = InMemoryTaskRepository()
        inbound_repository = InMemoryInboundMessageRepository()
    else:
        database_url = settings.database_url.get_secret_value()
        task_repository = PostgresTaskRepository(database_url)
        inbound_repository = PostgresInboundMessageRepository(database_url)

    task_service = TaskService(task_repository, clock)
    command_handler = DeterministicCommandHandler(task_service, clock, settings.timezone)
    if outbound_client is not None:
        outbound = outbound_client
    elif settings.whatsapp_live_enabled:
        if (
            settings.whatsapp_access_token is None
            or settings.whatsapp_phone_number_id is None
            or settings.whatsapp_graph_api_version is None
        ):
            raise ValueError("Live WhatsApp mode is missing required outbound settings")
        outbound = MetaCloudWhatsAppClient(
            access_token=settings.whatsapp_access_token.get_secret_value(),
            phone_number_id=settings.whatsapp_phone_number_id,
            api_version=settings.whatsapp_graph_api_version,
            timeout_seconds=settings.whatsapp_outbound_timeout_seconds,
        )
    else:
        outbound = InMemoryWhatsAppOutboundClient()
    processor = InboundMessageProcessor(
        inbound_repository=inbound_repository,
        command_handler=command_handler,
        outbound_client=outbound,
        allowed_phone_number=settings.allowed_whatsapp_number,
        clock=clock,
    )
    return WhatsAppRuntime(processor=processor, outbound_client=outbound)
