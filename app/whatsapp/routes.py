import hmac
from http import HTTPStatus
from time import monotonic

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import ValidationError

from app.config import Settings
from app.whatsapp.models import WebhookPayload
from app.whatsapp.processing import InboundMessageProcessor
from app.whatsapp.rate_limit import SenderRateLimiter
from app.whatsapp.security import verify_webhook_signature


def create_webhook_router(
    settings: Settings,
    processor: InboundMessageProcessor,
) -> APIRouter:
    router = APIRouter()
    rate_limiter = SenderRateLimiter(settings.webhook_rate_limit_per_minute, 60, monotonic)

    @router.get("/webhook")
    async def verify_webhook(
        mode: str = Query(alias="hub.mode"),
        challenge: str = Query(alias="hub.challenge"),
        verify_token: str = Query(alias="hub.verify_token"),
    ) -> Response:
        expected_token = settings.whatsapp_verify_token
        if (
            mode != "subscribe"
            or expected_token is None
            or not hmac.compare_digest(verify_token, expected_token.get_secret_value())
        ):
            raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Invalid verification")
        return PlainTextResponse(challenge)

    @router.post("/webhook")
    async def receive_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
    ) -> Response:
        content_length = request.headers.get("content-length")
        if content_length is not None and not content_length.isdigit():
            raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail="Invalid request size")
        if content_length is not None and int(content_length) > settings.webhook_max_bytes:
            raise HTTPException(status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)

        body = await request.body()
        if len(body) > settings.webhook_max_bytes:
            raise HTTPException(status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)

        app_secret = settings.whatsapp_app_secret
        signature = request.headers.get("X-Hub-Signature-256", "")
        if app_secret is None or not verify_webhook_signature(
            body, signature, app_secret.get_secret_value()
        ):
            raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Invalid signature")

        try:
            payload = WebhookPayload.model_validate_json(body)
            payload.validate_business_event()
        except (ValidationError, ValueError) as exc:
            raise HTTPException(
                status_code=HTTPStatus.BAD_REQUEST, detail="Invalid payload"
            ) from exc

        messages = payload.inbound_messages()
        for message in messages:
            if message.from_ != settings.allowed_whatsapp_number:
                raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail="Sender not allowed")
            if not rate_limiter.allow(message.from_):
                raise HTTPException(status_code=HTTPStatus.TOO_MANY_REQUESTS)
            if message.type == "text" and message.text is not None:
                background_tasks.add_task(processor.process, message)

        return Response(status_code=HTTPStatus.OK)

    return router
