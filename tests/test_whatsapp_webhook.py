import hashlib
import hmac
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import cast

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app
from app.whatsapp.outbound import InMemoryWhatsAppOutboundClient
from app.whatsapp.runtime import build_whatsapp_runtime


@pytest.fixture
def webhook_settings() -> Settings:
    return Settings(
        env="test",
        database_url=None,
        whatsapp_verify_token=SecretStr("verify-token"),
        whatsapp_app_secret=SecretStr("app-secret"),
        allowed_whatsapp_number="972501234567",
    )


@pytest.fixture
def outbound() -> InMemoryWhatsAppOutboundClient:
    return InMemoryWhatsAppOutboundClient()


@pytest.fixture
def webhook_client(
    webhook_settings: Settings,
    outbound: InMemoryWhatsAppOutboundClient,
) -> Iterator[TestClient]:
    runtime = build_whatsapp_runtime(
        webhook_settings,
        clock=lambda: datetime(2026, 1, 10, 8, tzinfo=UTC),
        outbound_client=outbound,
    )
    with TestClient(create_app(webhook_settings, runtime)) as test_client:
        yield test_client


def webhook_body(
    sender: str = "972501234567",
    message_type: str = "text",
    text: str = "צור משימה: לשלם שכירות",
    message_id: str = "wamid.http.1",
) -> bytes:
    message: dict[str, object] = {
        "from": sender,
        "id": message_id,
        "timestamp": "1736500000",
        "type": message_type,
    }
    if message_type == "text":
        message["text"] = {"body": text}
    return json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba-id",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {"messages": [message]},
                        }
                    ],
                }
            ],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()


def signature(body: bytes) -> str:
    digest = hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def post_webhook(client: TestClient, body: bytes) -> Response:
    return cast(
        Response,
        client.post(
            "/webhook",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": signature(body),
            },
        ),
    )


def test_verification_challenge_succeeds(webhook_client: TestClient) -> None:
    response = webhook_client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-token",
            "hub.challenge": "1234",
        },
    )

    assert response.status_code == 200
    assert response.text == "1234"


def test_verification_rejects_wrong_token(webhook_client: TestClient) -> None:
    response = webhook_client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "1234",
        },
    )

    assert response.status_code == 403


def test_valid_webhook_acks_and_processes_once(
    webhook_client: TestClient,
    outbound: InMemoryWhatsAppOutboundClient,
) -> None:
    response = post_webhook(webhook_client, webhook_body())

    assert response.status_code == 200
    assert outbound.messages == [("972501234567", "נוספה משימה 1: לשלם שכירות")]


def test_duplicate_webhook_sends_one_reply(
    webhook_client: TestClient,
    outbound: InMemoryWhatsAppOutboundClient,
) -> None:
    body = webhook_body()

    first = post_webhook(webhook_client, body)
    duplicate = post_webhook(webhook_client, body)

    assert first.status_code == 200
    assert duplicate.status_code == 200
    assert len(outbound.messages) == 1


def test_invalid_signature_is_rejected(webhook_client: TestClient) -> None:
    body = webhook_body()

    response = webhook_client.post(
        "/webhook",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=wrong"},
    )

    assert response.status_code == 403


def test_malformed_payload_is_rejected(webhook_client: TestClient) -> None:
    body = b"not-json"

    response = post_webhook(webhook_client, body)

    assert response.status_code == 400


def test_unallowed_sender_is_rejected(webhook_client: TestClient) -> None:
    body = webhook_body(sender="972509999999")

    response = post_webhook(webhook_client, body)

    assert response.status_code == 403


def test_unsupported_message_type_is_acked_without_reply(
    webhook_client: TestClient,
    outbound: InMemoryWhatsAppOutboundClient,
) -> None:
    body = webhook_body(message_type="image")

    response = post_webhook(webhook_client, body)

    assert response.status_code == 200
    assert outbound.messages == []


def test_oversized_payload_is_rejected(webhook_settings: Settings) -> None:
    strict_settings = webhook_settings.model_copy(update={"webhook_max_bytes": 1024})
    runtime = build_whatsapp_runtime(strict_settings)
    with TestClient(create_app(strict_settings, runtime)) as client:
        body = b"{" + b" " * 1024 + b"}"
        response = post_webhook(client, body)

    assert response.status_code == 413


def test_rate_limit_rejects_second_message(
    webhook_settings: Settings,
    outbound: InMemoryWhatsAppOutboundClient,
) -> None:
    limited_settings = webhook_settings.model_copy(update={"webhook_rate_limit_per_minute": 1})
    runtime = build_whatsapp_runtime(limited_settings, outbound_client=outbound)
    with TestClient(create_app(limited_settings, runtime)) as client:
        first = post_webhook(client, webhook_body(message_id="wamid.rate.1"))
        second = post_webhook(client, webhook_body(message_id="wamid.rate.2"))

    assert first.status_code == 200
    assert second.status_code == 429
    assert len(outbound.messages) == 1
