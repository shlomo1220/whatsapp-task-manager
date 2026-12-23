import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.about.knowledge import load_knowledge
from app.about.routes import create_about_router
from app.about.service import AboutProvider, AboutService
from app.ai.handler import AIHandler
from app.ai.provider import OpenAIProvider, Provider
from app.ai.usage import UsageTracker
from app.chat import create_chat_router
from app.commands.deterministic import DeterministicCommandHandler
from app.config import Settings, get_settings
from app.logging import (
    CorrelationIdMiddleware,
    RequestLoggingMiddleware,
    SecurityHeadersMiddleware,
    configure_logging,
    get_correlation_id,
    get_logger,
)
from app.persistence.in_memory import InMemoryTaskRepository
from app.persistence.postgres import PostgresTaskRepository
from app.persistence.protocols import ApplicationRepository
from app.reminders.service import ReminderService
from app.tasks.service import TaskService

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _build_services(
    settings: Settings, clock: Clock
) -> tuple[ApplicationRepository, TaskService, ReminderService]:
    repository: ApplicationRepository
    if settings.storage_backend == "postgres":
        if settings.database_url is None:
            raise ValueError("APP_DATABASE_URL is required when APP_STORAGE_BACKEND=postgres")
        repository = PostgresTaskRepository(settings.database_url.get_secret_value())
    else:
        repository = InMemoryTaskRepository()

    tasks = TaskService(repository, clock)
    return repository, tasks, ReminderService(repository, tasks, clock)


def create_app(settings: Settings | None = None, clock: Clock = _utc_now) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings)

    repository, task_service, reminder_service = _build_services(app_settings, clock)
    command_handler = DeterministicCommandHandler(task_service, clock, app_settings.timezone)
    provider: Provider | None = None
    about_provider: AboutProvider | None = None
    openai_provider: OpenAIProvider | None = None
    usage: UsageTracker | None = None
    if app_settings.ai_enabled and app_settings.ai_allow_live_requests:
        if app_settings.openai_api_key is None:
            raise RuntimeError("AI API key is missing")
        for logger_name in ("openai", "httpx2", "httpcore2"):
            logging.getLogger(logger_name).setLevel(logging.WARNING)
        openai_provider = OpenAIProvider(
            app_settings.openai_api_key.get_secret_value(),
            clock,
            app_settings.timezone,
            model=app_settings.ai_model,
            timeout_seconds=app_settings.ai_timeout_seconds,
        )
        provider = openai_provider
        about_provider = openai_provider
        usage = UsageTracker(
            app_settings.ai_usage_db_path,
            limit=app_settings.ai_daily_limit,
            timezone=app_settings.timezone,
        )
    elif app_settings.ai_enabled:
        get_logger(__name__).warning("AI is disabled until live requests are explicitly allowed")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if openai_provider is not None:
                openai_provider.close()

    application = FastAPI(
        title="Personal Task Manager",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.add_middleware(RequestLoggingMiddleware)
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(CorrelationIdMiddleware)
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(app_settings.allowed_hosts),
    )
    application.state.settings = app_settings

    @application.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, "correlation_id": get_correlation_id()},
            headers=exc.headers,
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        get_logger(__name__).exception("Unhandled application error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "correlation_id": get_correlation_id()},
        )

    ai_handler = AIHandler(
        provider, usage, task_service, clock, reminder_service, app_settings.timezone
    )
    application.include_router(create_chat_router(command_handler, task_service, ai_handler))
    application.include_router(
        create_about_router(AboutService(load_knowledge(), about_provider, usage, clock))
    )

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": app_settings.service_name,
            "environment": app_settings.env,
        }

    @application.get("/ready")
    def ready() -> JSONResponse:
        if isinstance(repository, PostgresTaskRepository):
            try:
                repository.ping()
            except Exception:
                get_logger(__name__).warning("Readiness check failed for postgres backend")
                return JSONResponse(
                    status_code=503,
                    content={"status": "unavailable", "storage": "postgres"},
                )
        return JSONResponse(
            status_code=200,
            content={"status": "ready", "storage": app_settings.storage_backend},
        )

    logger = get_logger(__name__)
    logger.info("Application initialized")
    return application


app = create_app()
