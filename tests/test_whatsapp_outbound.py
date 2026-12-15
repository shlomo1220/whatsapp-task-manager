import json

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.whatsapp.outbound import InMemoryWhatsAppOutboundClient, MetaCloudWhatsAppClient
from app.whatsapp.runtime import build_whatsapp_runtime


def test_send_text_uses_graph_api_and_bearer_token() -> None:
    captured: httpx.Request | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured
        captured = request
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = MetaCloudWhatsAppClient(
            access_token="test-token",  # noqa: S106
            phone_number_id="123456789",
            api_version="v22.0",
            http_client=http_client,
        )
        client.send_text("972501234567", "נוספה משימה 1")

    assert captured is not None
    assert str(captured.url) == "https://graph.facebook.com/v22.0/123456789/messages"
    assert captured.headers["Authorization"] == "Bearer test-token"
    assert json.loads(captured.content) == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": "972501234567",
        "type": "text",
        "text": {"preview_url": False, "body": "נוספה משימה 1"},
    }


def test_send_text_rejects_invalid_recipient() -> None:
    client = MetaCloudWhatsAppClient("token", "phone-id")

    with pytest.raises(ValueError, match="8-15 digits"):
        client.send_text("not-a-number", "message")


def test_send_text_rejects_oversized_message() -> None:
    client = MetaCloudWhatsAppClient("token", "phone-id")

    with pytest.raises(ValueError, match="1-4096"):
        client.send_text("972501234567", "א" * 4097)


def test_send_text_raises_for_meta_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            request=request,
            json={"error": {"message": "Invalid recipient"}},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = MetaCloudWhatsAppClient("token", "phone-id", http_client=http_client)
        with pytest.raises(httpx.HTTPStatusError):
            client.send_text("972501234567", "message")


def test_runtime_uses_in_memory_outbound_unless_live_is_enabled() -> None:
    settings = Settings(
        env="test",
        database_url=None,
        allowed_whatsapp_number="972501234567",
        whatsapp_verify_token=SecretStr("verify-token"),
        whatsapp_app_secret=SecretStr("app-secret"),
    )

    runtime = build_whatsapp_runtime(settings)

    assert isinstance(runtime.outbound_client, InMemoryWhatsAppOutboundClient)


def test_runtime_uses_meta_client_when_live_is_enabled() -> None:
    settings = Settings(
        env="test",
        database_url=None,
        allowed_whatsapp_number="972501234567",
        whatsapp_verify_token=SecretStr("verify-token"),
        whatsapp_app_secret=SecretStr("app-secret"),
        whatsapp_live_enabled=True,
        whatsapp_access_token=SecretStr("test-token"),
        whatsapp_phone_number_id="123456789",
        whatsapp_graph_api_version="v22.0",
    )

    runtime = build_whatsapp_runtime(settings)

    assert isinstance(runtime.outbound_client, MetaCloudWhatsAppClient)
