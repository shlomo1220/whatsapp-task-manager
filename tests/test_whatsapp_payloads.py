import pytest
from pydantic import ValidationError

from app.whatsapp.models import WebhookPayload


def text_payload(message_type: str = "text") -> dict[str, object]:
    message: dict[str, object] = {
        "from": "972501234567",
        "id": "wamid.123",
        "timestamp": "1736500000",
        "type": message_type,
    }
    if message_type == "text":
        message["text"] = {"body": "צור משימה: להתקשר לרופא"}
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-id",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "phone-id"},
                            "messages": [message],
                        },
                    }
                ],
            }
        ],
    }


def test_text_message_is_extracted() -> None:
    payload = WebhookPayload.model_validate(text_payload())

    messages = payload.inbound_messages()

    assert len(messages) == 1
    assert messages[0].from_ == "972501234567"
    assert messages[0].text is not None
    assert messages[0].text.body == "צור משימה: להתקשר לרופא"


def test_oversized_text_is_rejected() -> None:
    data = text_payload()
    entry = data["entry"]
    assert isinstance(entry, list)
    changes = entry[0]["changes"]
    changes[0]["value"]["messages"][0]["text"]["body"] = "א" * 4097

    with pytest.raises(ValidationError):
        WebhookPayload.model_validate(data)


def test_status_event_is_not_an_inbound_message() -> None:
    payload = WebhookPayload.model_validate(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba-id",
                    "changes": [{"field": "messages", "value": {"statuses": [{"id": "wamid.1"}]}}],
                }
            ],
        }
    )

    assert payload.has_status_events_only is True
    assert payload.inbound_messages() == []
