import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI

from app.about.knowledge import load_knowledge
from app.about.routes import create_about_router
from app.about.service import AboutProvider, AboutService
from app.ai.handler import AIHandler
from app.ai.provider import OpenAIProvider, Provider
from app.ai.usage import UsageTracker
from app.chat import create_chat_router
from app.commands.deterministic import DeterministicCommandHandler
from app.config import Settings, get_settings
from app.logging import CorrelationIdMiddleware, configure_logging, get_logger
from app.persistence.in_memory import InMemoryTaskRepository
from app.persistence.postgres import PostgresTaskRepository
from app.persistence.protocols import ApplicationRepository
from app.reminders.service import ReminderService
from app.tasks.service import TaskService

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _build_services(settings: Settings, clock: Clock) -> tuple[TaskService, ReminderService]:
    repository: ApplicationRepository
    if settings.storage_backend == "postgres":
        if settings.database_url is None:
            raise ValueError("DATABASE_URL is required when APP_STORAGE_BACKEND=postgres")
        repository = PostgresTaskRepository(settings.database_url.get_secret_value())
    else:
        repository = InMemoryTaskRepository()

    tasks = TaskService(repository, clock)
    return tasks, ReminderService(repository, tasks, clock)


def create_app(settings: Settings | None = None, clock: Clock = _utc_now) -> FastAPI:
    app_settings = settings or get_settings()
    configure_logging(app_settings)

    if app_settings.env == "production":
        raise RuntimeError("The web chat is local-only until authentication is implemented")

    application = FastAPI(
        title="Personal Task Manager",
        version="0.1.0",
    )
    application.add_middleware(CorrelationIdMiddleware)
    application.state.settings = app_settings
    task_service, reminder_service = _build_services(app_settings, clock)
    command_handler = DeterministicCommandHandler(task_service, clock, app_settings.timezone)
    provider: Provider | None = None
    about_provider: AboutProvider | None = None
    usage: UsageTracker | None = None
    if app_settings.ai_enabled and app_settings.ai_allow_live_requests:
        if app_settings.openai_api_key is None:
            raise RuntimeError("AI API key is missing")
        for logger_name in ("openai", "httpx2", "httpcore2"):
            logging.getLogger(logger_name).setLevel(logging.WARNING)
        usage_path = Path(__file__).resolve().parent.parent / ".ai_usage.sqlite3"
        openai_provider = OpenAIProvider(
            app_settings.openai_api_key.get_secret_value(), clock, app_settings.timezone
        )
        provider = openai_provider
        about_provider = openai_provider
        usage = UsageTracker(usage_path, limit=100, timezone=app_settings.timezone)
    elif app_settings.ai_enabled:
        get_logger(__name__).warning("AI is disabled until live requests are explicitly allowed")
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

    logger = get_logger(__name__)
    logger.info("Application initialized")
    return application


app = create_app()
