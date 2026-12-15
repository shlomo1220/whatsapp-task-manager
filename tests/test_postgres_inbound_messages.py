import os
from datetime import UTC, datetime

import psycopg
import pytest

from app.persistence.inbound import PostgresInboundMessageRepository

DATABASE_URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(DATABASE_URL is None, reason="DATABASE_URL is not configured")


@pytest.fixture
def repository() -> PostgresInboundMessageRepository:
    if DATABASE_URL is None:
        raise RuntimeError("DATABASE_URL is required")
    psycopg_url = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(psycopg_url) as connection:
        connection.execute("TRUNCATE inbound_messages RESTART IDENTITY")
    return PostgresInboundMessageRepository(DATABASE_URL)


def test_duplicate_message_cannot_be_claimed_twice(
    repository: PostgresInboundMessageRepository,
) -> None:
    received_at = datetime(2026, 1, 10, 8, tzinfo=UTC)

    assert repository.claim("wamid.once", received_at) is True
    assert repository.claim("wamid.once", received_at) is False


def test_failed_message_can_be_retried_once(
    repository: PostgresInboundMessageRepository,
) -> None:
    received_at = datetime(2026, 1, 10, 8, tzinfo=UTC)
    assert repository.claim("wamid.retry", received_at) is True

    repository.mark_failed("wamid.retry", "transient failure")

    assert repository.claim("wamid.retry", received_at) is True
    assert repository.claim("wamid.retry", received_at) is False


def test_processed_message_is_not_claimed_again(
    repository: PostgresInboundMessageRepository,
) -> None:
    received_at = datetime(2026, 1, 10, 8, tzinfo=UTC)
    assert repository.claim("wamid.processed", received_at) is True
    repository.mark_processed("wamid.processed", datetime(2026, 1, 10, 8, 1, tzinfo=UTC))

    assert repository.claim("wamid.processed", received_at) is False
