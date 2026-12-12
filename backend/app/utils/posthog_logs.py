"""
PostHog log capture (OpenTelemetry OTLP export).

Only the dedicated ``proveo.posthog`` logger exports to PostHog Logs. The app's
existing loggers (structlog / root / temporalio) are NOT routed here.

To also export the app's existing logs, add one line after setup:
    logging.getLogger().addHandler(LoggingHandler(logger_provider=provider))
(LoggingHandler from opentelemetry.sdk._logs; provider is what setup_posthog_logs()
returns.)
"""

import logging
from typing import Optional

from app.config import settings

# Dedicated logger: the only logger attached to the PostHog exporter.
posthog_logger = logging.getLogger("proveo.posthog")
posthog_logger.setLevel(logging.INFO)

_logger_provider = None


def setup_posthog_logs() -> Optional[object]:
    """
    Attach an OTLP log exporter to the dedicated PostHog logger.

    Returns the LoggerProvider, or None when no token is configured or the
    OpenTelemetry packages are unavailable. Never raises and never blocks
    on network I/O (records are exported in a background batch thread).
    """
    global _logger_provider  # pylint: disable=global-statement

    if _logger_provider is not None:
        return _logger_provider

    token = (settings.posthog_project_token or "").strip()
    if not token:
        return None

    try:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import (
            OTLPLogExporter,
        )
        from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource

        provider = LoggerProvider(
            resource=Resource.create({"service.name": "proveo-api"})
        )
        exporter = OTLPLogExporter(
            endpoint=f"{settings.posthog_host.rstrip('/')}/i/v1/logs",
            headers={"Authorization": f"Bearer {token}"},
        )
        provider.add_log_record_processor(BatchLogRecordProcessor(exporter))

        posthog_logger.addHandler(
            LoggingHandler(level=logging.INFO, logger_provider=provider)
        )
        _logger_provider = provider
        return provider
    except Exception:  # pylint: disable=broad-exception-caught
        return None


def shutdown_posthog_logs() -> None:
    """Flush and stop the exporter. Call at shutdown only."""
    if _logger_provider is None:
        return
    try:
        _logger_provider.shutdown()
    except Exception:  # pylint: disable=broad-exception-caught
        pass
