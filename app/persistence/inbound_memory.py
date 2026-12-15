from datetime import datetime


class InMemoryInboundMessageRepository:
    def __init__(self) -> None:
        self._states: dict[str, str] = {}
        self._received_at: dict[str, datetime] = {}
        self._processed_at: dict[str, datetime] = {}
        self._errors: dict[str, str] = {}

    def claim(self, message_id: str, received_at: datetime) -> bool:
        state = self._states.get(message_id)
        if state in {"processing", "processed"}:
            return False
        self._states[message_id] = "processing"
        self._received_at[message_id] = received_at
        self._errors.pop(message_id, None)
        return True

    def mark_processed(self, message_id: str, processed_at: datetime) -> None:
        if self._states.get(message_id) != "processing":
            raise ValueError(f"Inbound message {message_id} is not processing")
        self._states[message_id] = "processed"
        self._processed_at[message_id] = processed_at

    def mark_failed(self, message_id: str, error: str) -> None:
        if self._states.get(message_id) != "processing":
            raise ValueError(f"Inbound message {message_id} is not processing")
        self._states[message_id] = "failed"
        self._errors[message_id] = error
