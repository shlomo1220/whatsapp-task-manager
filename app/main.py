from fastapi import FastAPI

from app.config import Settings, get_settings
from app.logging import CorrelationIdMiddleware, configure_logging, get_logger
from app.whatsapp.routes import create_webhook_router
from app.whatsapp.runtime import WhatsAppRuntime, build_whatsapp_runtime


def create_app(
    settings: Settings | None = None,
    whatsapp_runtime: WhatsAppRuntime | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings)

    application = FastAPI(
        title="WhatsApp AI Task Manager",
        version="0.1.0",
        docs_url=None if app_settings.env == "production" else "/docs",
        redoc_url=None,
    )
    application.add_middleware(CorrelationIdMiddleware)
    application.state.settings = app_settings

    runtime = whatsapp_runtime
    if runtime is None and app_settings.allowed_whatsapp_number is not None:
        runtime = build_whatsapp_runtime(app_settings)
    if runtime is not None:
        application.state.whatsapp_runtime = runtime
        application.include_router(create_webhook_router(app_settings, runtime.processor))

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": app_settings.service_name,
            "environment": app_settings.env,
        }

    logger = get_logger(__name__)
    logger.info("Application initialized")
    return application


app = create_app()
