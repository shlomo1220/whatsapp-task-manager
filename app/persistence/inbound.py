from datetime import datetime
from typing import Protocol

import psycopg


class InboundMessageRepository(Protocol):
    def claim(self, message_id: str, received_at: datetime) -> bool: ...

    def mark_processed(self, message_id: str, processed_at: datetime) -> None: ...

    def mark_failed(self, message_id: str, error: str) -> None: ...


class PostgresInboundMessageRepository:
    def __init__(self, database_url: str) -> None:
        if not database_url:
            raise ValueError("database_url is required")
        self._database_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    def claim(self, message_id: str, received_at: datetime) -> bool:
        with psycopg.connect(self._database_url) as connection:
            row = connection.execute(
                """
                INSERT INTO inbound_messages (
                    message_id, received_at, processing_state
                ) VALUES (%(message_id)s, %(received_at)s, 'processing')
                ON CONFLICT (message_id) DO UPDATE
                SET processing_state = 'processing', last_error = NULL
                WHERE inbound_messages.processing_state IN ('received', 'failed')
                RETURNING message_id
                """,
                {"message_id": message_id, "received_at": received_at},
            ).fetchone()
        return row is not None

    def mark_processed(self, message_id: str, processed_at: datetime) -> None:
        with psycopg.connect(self._database_url) as connection:
            result = connection.execute(
                """
                UPDATE inbound_messages
                SET processing_state = 'processed',
                    processed_at = %(processed_at)s,
                    last_error = NULL
                WHERE message_id = %(message_id)s
                  AND processing_state = 'processing'
                """,
                {"message_id": message_id, "processed_at": processed_at},
            )
            if result.rowcount != 1:
                raise ValueError(f"Inbound message {message_id} is not processing")

    def mark_failed(self, message_id: str, error: str) -> None:
        if not error or len(error) > 2000:
            raise ValueError("error must contain between 1 and 2000 characters")
        with psycopg.connect(self._database_url) as connection:
            result = connection.execute(
                """
                UPDATE inbound_messages
                SET processing_state = 'failed', last_error = %(error)s
                WHERE message_id = %(message_id)s
                  AND processing_state = 'processing'
                """,
                {"message_id": message_id, "error": error},
            )
            if result.rowcount != 1:
                raise ValueError(f"Inbound message {message_id} is not processing")
