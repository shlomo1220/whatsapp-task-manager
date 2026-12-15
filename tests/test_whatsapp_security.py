import hashlib
import hmac

from app.whatsapp.security import verify_webhook_signature


def test_valid_webhook_signature_is_accepted() -> None:
    payload = b'{"object":"whatsapp_business_account"}'
    digest = hmac.new(b"test-secret", payload, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(payload, f"sha256={digest}", "test-secret") is True


def test_modified_payload_is_rejected() -> None:
    payload = b'{"object":"whatsapp_business_account"}'
    digest = hmac.new(b"test-secret", payload, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(payload + b" ", f"sha256={digest}", "test-secret") is False


def test_missing_signature_scheme_is_rejected() -> None:
    assert verify_webhook_signature(b"payload", "not-signed", "test-secret") is False
