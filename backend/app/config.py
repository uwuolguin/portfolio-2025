"""
Application Configuration

Centralized settings management using pydantic-settings.
All sensitive values should be loaded from environment variables.

SECURITY NOTE: Never commit .env files with real credentials!
"""

from typing import List, Dict, Optional
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------------
    database_url: str
    database_url_primary: str
    database_url_replica: str
    alembic_database_url: str

    db_pool_min_size: int = 5
    db_pool_max_size: int = 20
    db_pool_max_queries: int = 50_000
    db_pool_max_inactive: float = 300.0
    db_timeout: int = 30
    db_command_timeout: int = 60
    db_server_timeout: int = 60
    db_ssl_mode: str = "require"

    # ------------------------------------------------------------------------
    # Redis / Cache
    # ------------------------------------------------------------------------
    redis_url: str
    redis_timeout: int = 5
    cache_ttl: int = 3600
    redis_ssl: bool = False

    # ------------------------------------------------------------------------
    # JWT / Auth
    # ------------------------------------------------------------------------
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 120

    # ------------------------------------------------------------------------
    # File uploads / Image processing
    # ------------------------------------------------------------------------
    content_type_map: Dict[str, str] = Field(
        default_factory=lambda: {
            "image/jpeg": ".jpg",
            "image/png": ".png",
        }
    )
    max_file_size: int = 10_000_000  # 10MB

    # ------------------------------------------------------------------------
    # Image Service / HTTP client
    # ------------------------------------------------------------------------
    image_service_url: str = "http://image-service:8080"
    request_timeout: float = 30.0
    connection_timeout: float = 5.0
    max_retries: int = 3
    max_connections: int = 100
    max_keepalive_connections: int = 20

    # ------------------------------------------------------------------------
    # Translation — self-hosted LibreTranslate
    # Internal cluster DNS. Override via LIBRETRANSLATE_URL env var if pointing
    # at an external instance.
    # ------------------------------------------------------------------------
    libretranslate_url: str = "http://libretranslate:5000"

    # ------------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------------
    api_v1_prefix: str = "/api/v1"
    project_name: str = "Proveo API"
    debug: bool = True
    allowed_origins: List[str] = Field(
        default_factory=lambda: ["http://localhost", "http://localhost:80"]
    )

    # ------------------------------------------------------------------------
    # Input Validation
    # ------------------------------------------------------------------------
    max_name_length: int = 100
    max_email_length: int = 100
    max_description_length: int = 500
    max_address_length: int = 200
    max_phone_length: int = 20
    min_password_length: int = 8
    max_password_length: int = 100

    # ------------------------------------------------------------------------
    # Database monitoring / Retry
    # ------------------------------------------------------------------------
    db_health_check_interval: int = 30
    db_slow_query_threshold: float = 1.0
    db_retry_attempts: int = 3
    db_retry_wait_multiplier: float = 0.5
    db_retry_max_wait: float = 5.0

    # ------------------------------------------------------------------------
    # Email / Admin
    # ------------------------------------------------------------------------
    verification_token_email_time: int = 30
    admin_email: str
    resend_api_key: str
    email_from: str = "onboarding@resend.dev"
    api_base_url: str = "http://localhost"

    # ------------------------------------------------------------------------
    # Kafka / Redpanda
    # ------------------------------------------------------------------------
    bootstrap_servers: str = "redpanda:9092"
    # comma-separated for multiple brokers: "b1:9092,b2:9092,b3:9092"

    # ------------------------------------------------------------------------
    # Temporal
    # ------------------------------------------------------------------------
    temporal_host: str = "temporal:7233"

    # ------------------------------------------------------------------------
    # PostHog (optional - analytics is skipped when the token is unset)
    # ------------------------------------------------------------------------
    posthog_project_token: Optional[str] = None
    posthog_host: str = "https://us.i.posthog.com"


settings = Settings()
