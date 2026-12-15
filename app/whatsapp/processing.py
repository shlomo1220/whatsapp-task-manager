from collections.abc import Callable
from datetime import UTC, datetime

from app.commands.deterministic import DeterministicCommandHandler
from app.persistence.inbound import InboundMessageRepository
from app.whatsapp.models import WebhookMessage
from app.whatsapp.outbound import WhatsAppOutboundClient

Clock = Callable[[], datetime]


class InboundMessageProcessor:
    def __init__(
        self,
        inbound_repository: InboundMessageRepository,
        command_handler: DeterministicCommandHandler,
        outbound_client: WhatsAppOutboundClient,
        allowed_phone_number: str,
        clock: Clock,
    ) -> None:
        self._inbound_repository = inbound_repository
        self._command_handler = command_handler
        self._outbound_client = outbound_client
        self._allowed_phone_number = allowed_phone_number
        self._clock = clock

    def process(self, message: WebhookMessage) -> None:
        if message.from_ != self._allowed_phone_number:
            return
        if message.type != "text" or message.text is None:
            return

        now = self._utc_now()
        if not self._inbound_repository.claim(message.id, now):
            return

        try:
            result = self._command_handler.handle(message.text.body, message.id)
            reply = (
                result.text
                if result is not None
                else "לא זיהיתי פקודה חד-משמעית. נא לנסח את הפעולה מחדש."
            )
            self._outbound_client.send_text(message.from_, reply)
            self._inbound_repository.mark_processed(message.id, self._utc_now())
        except Exception as exc:
            error_type = type(exc).__name__
            self._inbound_repository.mark_failed(message.id, f"{error_type}: processing failed")
            raise

    def _utc_now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            raise ValueError("The injected clock must return an aware datetime")
        return value.astimezone(UTC)
