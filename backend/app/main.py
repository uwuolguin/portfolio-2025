"""
Proveo API - Main Application Entry Point

FastAPI application with:
- Database connection pooling
- Redis caching with graceful degradation
- Structured logging with correlation IDs
- Comprehensive error handling
- Security middleware
- Scheduled maintenance jobs
"""

import atexit
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from posthog import Posthog
from posthog.integrations.asgi import PosthogASGIMiddleware
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings
from app.database.connection import init_db_pools, close_db_pools
from app.redis.redis_client import redis_client
from app.redis.rate_limit import enforce_rate_limit
from app.middleware.cors import setup_cors
from app.middleware.logging import LoggingMiddleware, setup_logging
from app.middleware.security import (
    SecurityHeadersMiddleware,
    HTTPSRedirectMiddleware,
)
from app.routers import users, products, communes, companies, health
from app.utils.exceptions import register_exception_handlers
from app.utils.posthog_logs import (
    posthog_logger,
    setup_posthog_logs,
    shutdown_posthog_logs,
)
from app.kafka.producer import kafka_producer
from scripts.maintenance.cleanup_orphan_images import cleanup_orphan_images

setup_logging()

logger = structlog.get_logger(__name__)


async def scheduled_cleanup():
    """Run orphan image cleanup job"""
    logger.info("scheduled_cleanup_started")
    try:
        await cleanup_orphan_images()
        logger.info("scheduled_cleanup_completed")
        posthog_logger.info("Orphan image cleanup job completed")
    except Exception as e:  # pylint: disable=broad-exception-caught
        logger.error("scheduled_cleanup_failed", error=str(e), exc_info=True)
        posthog_logger.error(
            "Orphan image cleanup job failed", extra={"error_type": type(e).__name__}
        )


def create_app() -> FastAPI:
    """Factory function to create a FastAPI app instance with fresh scheduler"""

    scheduler = AsyncIOScheduler()

    # Build the PostHog client at app build time (middleware cannot be added once the
    # app starts). Left as None when no token is configured, so the app still boots.
    posthog_token = (settings.posthog_project_token or "").strip()
    posthog_client = None
    if posthog_token:
        posthog_client = Posthog(
            posthog_token,
            host=settings.posthog_host,
            enable_exception_autocapture=True,
            debug=settings.debug,
        )
        atexit.register(posthog_client.shutdown)
    elif settings.debug:
        logger.warning(
            "posthog_not_configured",
            message=(
                "POSTHOG_PROJECT_TOKEN variable required by PostHog is missing or "
                "un-configured, this causes events to be silently missed. This error "
                "stops appearing once POSTHOG_PROJECT_TOKEN is configured"
            ),
        )

    # PostHog log capture: only the dedicated posthog_logger is exported (no-op without token)
    setup_posthog_logs()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        """Application lifespan context with scheduled jobs"""
        logger.info("application_startup_begin")

        try:
            await init_db_pools()
            logger.info("database_pools_initialized")

            await redis_client.connect()
            logger.info("redis_connected")

            await kafka_producer.start()
            logger.info("kafka_producer_initialized")

            scheduler.add_job(
                scheduled_cleanup,
                CronTrigger(hour="*", minute="*/15"),
                id="cleanup_orphan_images",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            scheduler.start()
            logger.info(
                "scheduler_started",
                jobs=[
                    {
                        "id": job.id,
                        "next_run": (
                            job.next_run_time.isoformat() if job.next_run_time else None
                        ),
                    }
                    for job in scheduler.get_jobs()
                ],
            )

            logger.info("application_startup_complete")
            posthog_logger.info(
                "Proveo API started", extra={"scheduler_jobs": len(scheduler.get_jobs())}
            )

        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.critical("application_startup_failed", error=str(e), exc_info=True)
            raise

        yield

        logger.info("application_shutdown_begin")

        try:
            scheduler.shutdown(wait=False)
            logger.info("scheduler_stopped")

            await close_db_pools()
            logger.info("database_pools_closed")

            await redis_client.disconnect()
            logger.info("redis_disconnected")

            await kafka_producer.stop()
            logger.info("kafka_producer_stopped")

            logger.info("application_shutdown_complete")

        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.error("application_shutdown_error", error=str(e), exc_info=True)

        posthog_logger.info("Proveo API shutting down")
        shutdown_posthog_logs()

        # Flush queued PostHog events without failing shutdown on network errors
        if posthog_client is not None:
            try:
                posthog_client.flush()
            except Exception:  # pylint: disable=broad-exception-caught
                pass

    fastapi_app = FastAPI(
        title=settings.project_name,
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
    )

    # Call sites reach the shared client via request.app.state.posthog (None if unconfigured)
    fastapi_app.state.posthog = posthog_client

    # Register custom exception handlers
    register_exception_handlers(fastapi_app)

    # Add middleware (order matters - first added = last executed)
    fastapi_app.add_middleware(HTTPSRedirectMiddleware)
    fastapi_app.add_middleware(SecurityHeadersMiddleware)
    setup_cors(fastapi_app)
    fastapi_app.add_middleware(LoggingMiddleware)

    @fastapi_app.middleware("http")
    async def global_rate_limit_middleware(request: Request, call_next):
        """Apply global rate limiting to API endpoints"""
        if request.url.path in ["/health", "/", "/docs", "/redoc", "/openapi.json"]:
            return await call_next(request)

        if request.url.path.startswith("/files/"):
            return await call_next(request)

        if request.url.path.startswith("/api/"):
            try:
                await enforce_rate_limit(
                    request=request,
                    route_name="global",
                    ip_limit=20,
                    global_limit=20,
                    window_seconds=1,
                )
            except Exception as e:  # pylint: disable=broad-exception-caught
                logger.warning("rate_limit_check_failed", error=str(e))

        return await call_next(request)

    if posthog_client is not None:
        fastapi_app.add_middleware(PosthogASGIMiddleware, client=posthog_client)

    # Include routers
    fastapi_app.include_router(users.router, prefix=settings.api_v1_prefix)
    fastapi_app.include_router(products.router, prefix=settings.api_v1_prefix)
    fastapi_app.include_router(communes.router, prefix=settings.api_v1_prefix)
    fastapi_app.include_router(companies.router, prefix=settings.api_v1_prefix)
    fastapi_app.include_router(health.router, prefix=settings.api_v1_prefix)

    return fastapi_app


app = create_app()
