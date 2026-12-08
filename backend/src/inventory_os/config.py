from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_MARKERS = ("replace-with", "changeme", "change-me")

ACCESS_TOKEN_TTL_SECONDS = 900
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 3600
INVITATION_TTL_SECONDS = 7 * 24 * 3600


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["development", "production"] = "development"

    db_host: str = "127.0.0.1"
    db_port: int = 5434
    db_name: str = "inventoryos"

    app_db_user: str = "inventoryos_app"
    app_db_password: str = ""

    migration_db_user: str = "inventoryos_migrate"
    migration_db_password: str = ""

    secret_key: str = ""

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    access_token_ttl_seconds: int = ACCESS_TOKEN_TTL_SECONDS
    refresh_token_ttl_seconds: int = REFRESH_TOKEN_TTL_SECONDS
    invitation_ttl_seconds: int = INVITATION_TTL_SECONDS

    login_rate_limit_per_minute: int = 10
    register_rate_limit_per_hour: int = 20
    invitation_rate_limit_per_hour: int = 20

    default_page_size: int = 20
    max_page_size: int = 100

    max_import_bytes: int = 5 * 1024 * 1024
    max_import_rows: int = 5000
    max_body_bytes: int = 2 * 1024 * 1024

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def cookie_secure(self) -> bool:
        """Auth cookies carry the Secure attribute only in production (HTTPS).

        Local development serves plain HTTP; the Secure attribute would make
        browsers (and test clients) refuse to send the cookies at all.
        """
        return self.env == "production"

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.app_db_user}:{self.app_db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def migration_database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.migration_db_user}:{self.migration_db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @field_validator("app_db_password", "migration_db_password", "secret_key")
    @classmethod
    def reject_placeholder_secrets(cls, value: str) -> str:
        if not value:
            raise ValueError("secret is missing; set it in .env")
        lowered = value.lower()
        for marker in PLACEHOLDER_MARKERS:
            if marker in lowered:
                raise ValueError(f"secret contains placeholder marker '{marker}'; generate a real value")
        return value

    @model_validator(mode="after")
    def validate_secret_key_strength(self) -> "Settings":
        if len(self.secret_key.encode()) < 32:
            raise ValueError("SECRET_KEY must be at least 32 bytes")
        if self.env == "production" and "*" in self.cors_origins:
            raise ValueError("wildcard CORS origins are not allowed in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()