import hashlib
import hmac


def verify_webhook_signature(payload: bytes, signature: str, app_secret: str) -> bool:
    if not app_secret or not signature.startswith("sha256="):
        return False

    supplied_digest = signature.removeprefix("sha256=")
    expected_digest = hmac.new(app_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(supplied_digest, expected_digest)
