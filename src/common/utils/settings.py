# src.common.utils.settings
from typing import Annotated, Literal

import structlog
from pydantic import (
    BeforeValidator,
    EmailStr,
    Field,
    HttpUrl,
    PostgresDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = structlog.get_logger(__name__)


def strip_whitespace(v: str | None) -> str | None:
    if isinstance(v, str):
        return v.strip()
    return v


StrippedStr = Annotated[str, BeforeValidator(strip_whitespace)]
OptionalStrippedStr = Annotated[str | None, BeforeValidator(strip_whitespace)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    # Environment
    product_name: str = "fast-backend"
    environment: Literal["development", "staging", "production"]

    # Logs
    uvicorn_log_level: Literal["info", "debug", "warning"] = "debug"
    fastapi_log_level: Literal["info", "debug", "warning"] = "info"

    # Frontend
    frontend_base_url: HttpUrl
    frontend_oauth_success_path: str = "/auth/callback"
    frontend_oauth_error_path: str = "/auth/error"
    frontend_oauth_complete_registration_path: str = "/auth/complete-registration"

    # GCS
    uploads_gcs_bucket_name: str
    gcs_base_url: HttpUrl
    gcs_impersonate_service_account_email: EmailStr | None = None
    upload_url_expiration_minutes: int = 15
    download_url_expiration_minutes: int = 15
    max_image_size: int = 10 * 1024 * 1024

    # API
    api_base_url: HttpUrl
    origins: list[str]
    uvicorn_host: str = "0.0.0.0"
    port: int = 8080
    # Path prefix under which a reverse proxy exposes the API after stripping it
    # (e.g. "/api" behind the Vite dev proxy). Empty when served at the root.
    root_path: str = ""

    # Origin authentication
    # Shared secret the edge proxy (e.g. Cloudflare) injects as the
    # x-origin-auth header. The application refuses to start without it outside
    # development. In development, requests are not checked if it is unset.
    origin_auth: SecretStr | None = None
    # Secret being rotated out; accepted alongside origin_auth during a
    # rotation. Unset outside rotations.
    origin_auth_previous: SecretStr | None = None
    # Number of trusted proxies that append to X-Forwarded-For. With
    # Cloudflare -> Cloud Run the client IP is the second entry from the right.
    # Only used together with origin_auth: the header is ignored without it.
    forwarded_trusted_hops: int = Field(default=2, ge=1)

    # Postgres
    # Cloud SQL IAM database auth doesn't need host, password, and port
    # Required only for POSTGRES_CONNECTION_MODE=tcp (local development)
    # Staging/production use Cloud SQL IAM database authentication.
    postgres_user: str
    postgres_password: SecretStr | None = None
    postgres_db: str
    postgres_host: str | None = None
    postgres_port: int = 5432
    postgres_echo: bool = False
    postgres_connection_mode: Literal["tcp", "cloud_sql_connector"] = "tcp"
    cloud_sql_instance_connection_name: str | None = None
    cloud_sql_ip_type: Literal["public", "private"] = "public"

    # Google OAuth
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    # Apple OAuth
    apple_client_id: str | None = None
    apple_team_id: str | None = None
    apple_key_id: str | None = None
    apple_private_key: SecretStr | None = None

    google_redirect_uri_path: str = "/auth/oauth/google/callback"
    apple_redirect_uri_path: str = "/auth/oauth/apple/callback"

    # Administration
    admin_username: StrippedStr
    admin_email: EmailStr
    admin_password: SecretStr

    # Cryptography
    secret_key: SecretStr
    algorithm: str

    # Users
    # Shown to users whose account is blocked.
    support_email: EmailStr | None = None
    # Guest accounts one network may create within 24 hours.
    max_guests_per_network: int = Field(default=50, ge=1)
    # Days without a login or session renewal before a guest is deleted. At
    # least as long as a session lasts (refresh_token_expire_minutes).
    guest_account_cleanup_days: int = 30
    # Days a user can re-enable a self-disabled account before it is deleted.
    disabled_account_cleanup_days: int = 30

    # JWT
    access_token_expire_minutes: int = 60
    refresh_token_expire_minutes: int = 43200  # 30 days

    # Refresh Token Cookie
    refresh_token_cookie_name: str
    refresh_token_cookie_path: str = "/auth"
    refresh_token_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_token_cookie_secure: bool = True
    refresh_token_cookie_httponly: bool = True

    # Guest Cookie
    # Identifies a browser's guest account. It outlives the guest session, so
    # ending the session does not give the browser a new account.
    # Shares the path and flags of the refresh token cookie.
    guest_cookie_name: str = "guest_token"
    guest_cookie_expire_days: int = 365

    # OAuth State Cookie
    oauth_state_cookie_name: str
    oauth_state_expire_minutes: int = 60
    oauth_pending_registration_token_expire_minutes: int = 15
    oauth_state_cookie_secure: bool = True

    @field_validator("origin_auth", "origin_auth_previous")
    @classmethod
    def validate_origin_auth(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and not v.get_secret_value().strip():
            raise ValueError("origin authentication secrets must not be empty")
        return v

    @model_validator(mode="after")
    def require_origin_auth(self) -> "Settings":
        if self.origin_auth is not None:
            return self
        if self.environment != "development":
            raise ValueError("ORIGIN_AUTH is required outside development")
        if self.origin_auth_previous is not None:
            raise ValueError("ORIGIN_AUTH_PREVIOUS requires ORIGIN_AUTH")
        return self

    @field_validator("root_path")
    @classmethod
    def validate_root_path(cls, v: str) -> str:
        if v and (not v.startswith("/") or v.endswith("/")):
            raise ValueError(
                "ROOT_PATH must be empty or start with '/' and not end with '/'"
            )
        return v

    @property
    def gcs_asset_base_url(self):
        return f"{str(self.gcs_base_url).rstrip('/')}/{self.uploads_gcs_bucket_name}"

    @property
    def google_redirect_uri(self):
        return f"{str(self.api_base_url).rstrip('/')}{self.google_redirect_uri_path}"

    @property
    def apple_redirect_uri(self):
        return f"{str(self.api_base_url).rstrip('/')}{self.apple_redirect_uri_path}"

    @property
    def async_postgres_base_url(self):
        if self.postgres_host is None:
            raise ValueError(
                "POSTGRES_HOST is required when POSTGRES_CONNECTION_MODE=tcp"
            )
        if self.postgres_password is None:
            raise ValueError(
                "POSTGRES_PASSWORD is required when POSTGRES_CONNECTION_MODE=tcp"
            )

        return PostgresDsn(
            f"postgresql+asyncpg://{self.postgres_user}:"
            f"{self.postgres_password.get_secret_value()}@{self.postgres_host}:"
            f"{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def frontend_success_redirect_uri(self) -> str:
        return (
            str(self.frontend_base_url).rstrip("/") + self.frontend_oauth_success_path
        )

    @property
    def frontend_error_redirect_uri(self) -> str:
        return str(self.frontend_base_url).rstrip("/") + self.frontend_oauth_error_path

    @property
    def frontend_oauth_complete_registration_redirect_uri(self) -> str:
        return (
            str(self.frontend_base_url).rstrip("/")
            + self.frontend_oauth_complete_registration_path
        )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        if self.postgres_connection_mode == "tcp":
            if self.postgres_host is None:
                raise ValueError(
                    "POSTGRES_HOST is required when POSTGRES_CONNECTION_MODE=tcp"
                )

            if self.postgres_password is None:
                raise ValueError(
                    "POSTGRES_PASSWORD is required when POSTGRES_CONNECTION_MODE=tcp"
                )

        if (
            self.postgres_connection_mode == "cloud_sql_connector"
            and not self.cloud_sql_instance_connection_name
        ):
            raise ValueError(
                "CLOUD_SQL_INSTANCE_CONNECTION_NAME is required when "
                "POSTGRES_CONNECTION_MODE=cloud_sql_connector"
            )

        if self.google_client_id:
            logger.debug(
                f"Google OAuth configured, redirect URI: {self.google_redirect_uri}"
            )

        if self.apple_client_id:
            logger.debug(
                f"Apple OAuth configured, redirect URI: {self.apple_redirect_uri}"
            )

        if self.postgres_connection_mode == "tcp":
            logger.debug(
                "Postgres configured with TCP",
                host=self.postgres_host,
                port=self.postgres_port,
                database=self.postgres_db,
            )
        else:
            logger.debug(
                "Postgres configured with Cloud SQL IAM connector",
                instance_connection_name=self.cloud_sql_instance_connection_name,
                ip_type=self.cloud_sql_ip_type,
                database=self.postgres_db,
            )


settings = Settings()
