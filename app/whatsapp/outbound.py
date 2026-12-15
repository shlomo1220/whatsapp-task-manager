from typing import Protocol

import httpx


class WhatsAppOutboundClient(Protocol):
    def send_text(self, recipient: str, text: str) -> None: ...


class InMemoryWhatsAppOutboundClient:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send_text(self, recipient: str, text: str) -> None:
        self.messages.append((recipient, text))


class MetaCloudWhatsAppClient:
    def __init__(
        self,
        access_token: str,
        phone_number_id: str,
        api_version: str = "v22.0",
        timeout_seconds: float = 10.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not access_token:
            raise ValueError("WhatsApp access token is required")
        if not phone_number_id:
            raise ValueError("WhatsApp phone number ID is required")
        if not api_version.startswith("v"):
            raise ValueError("Graph API version must start with 'v'")
        self._access_token = access_token
        self._phone_number_id = phone_number_id
        self._api_version = api_version
        self._timeout_seconds = timeout_seconds
        self._http_client = http_client

    def send_text(self, recipient: str, text: str) -> None:
        if not recipient.isdigit() or len(recipient) < 8 or len(recipient) > 15:
            raise ValueError("WhatsApp recipient must contain 8-15 digits")
        if not text or len(text) > 4096:
            raise ValueError("WhatsApp text must contain 1-4096 characters")

        request = httpx.Request(
            "POST",
            f"https://graph.facebook.com/{self._api_version}/{self._phone_number_id}/messages",
            headers={
                "Authorization": f"Bearer {self._access_token}",
                "Content-Type": "application/json",
            },
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "text",
                "text": {"preview_url": False, "body": text},
            },
        )
        if self._http_client is not None:
            response = self._http_client.send(request)
        else:
            with httpx.Client(timeout=self._timeout_seconds) as client:
                response = client.send(request)
        response.raise_for_status()
