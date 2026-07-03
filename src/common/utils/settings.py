# src.common.utils.settings
import structlog
from typing import Annotated, Literal
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import BeforeValidator, EmailStr, HttpUrl, PostgresDsn, SecretStr

logger = structlog.get_logger(__name__)


def strip_whitespace(v: str | None) -> str | None:
    if isinstance(v, str):
        return v.strip()
    return v


StrippedStr = Annotated[str, BeforeValidator(strip_whitespace)]
OptionalStrippedStr = Annotated[str | None, BeforeValidator(strip_whitespace)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    # Logs
    uvicorn_log_level: Literal["info", "debug", "warning"] = "debug"
    fastapi_log_level: Literal["info", "debug", "warning"] = "info"

    # Frontend
    frontend_base_url: HttpUrl = HttpUrl("http://localhost:5173")
    frontend_oauth_success_path: str = "/auth/callback"
    frontend_oauth_error_path: str = "/auth/error"
    frontend_oauth_complete_registration_path: str = "/auth/complete-registration"

    # GCS
    uploads_gcs_bucket_name: str = "fastbackend-dev-uploads"
    gcs_base_url: HttpUrl = HttpUrl("https://storage.googleapis.com")
    upload_url_expiration_minutes: int = 15
    max_image_size: int = 10 * 1024 * 1024

    # API
    api_base_url: HttpUrl = HttpUrl("http://localhost:8080")
    origins: list[str] = [
        "http://localhost:5173"
    ]  # ex: ORIGINS='["http://localhost:5173", "https://supercoolapp.com"]'
    uvicorn_host: str = "0.0.0.0"
    port: int = 8080

    # Postgres
    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str
    postgres_port: int
    postgres_echo: bool = False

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
    algorithm: SecretStr

    # Users
    guest_account_cleanup_days: int = 15
    disabled_account_cleanup_days: int = 30
    inactive_registered_account_cleanup_days: int = 365

    # JWT
    access_token_expire_minutes: int = 60
    refresh_token_expire_minutes: int = 43200  # 30 days

    # Refresh Token Cookie
    refresh_token_cookie_name: str = "fastbackend_refresh_token"
    refresh_token_cookie_path: str = "/auth"
    refresh_token_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_token_cookie_secure: bool = (
        True  # Should be False in .env for local HTTP dev
    )
    refresh_token_cookie_httponly: bool = True

    # OAuth State Cookie
    oauth_state_cookie_name: str = "fastbackend_oauth_state"
    oauth_state_expire_minutes: int = 60
    oauth_pending_registration_token_expire_minutes: int = 15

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
        if self.google_client_id:
            logger.debug(
                f"Google OAuth configured, redirect URI: {self.google_redirect_uri}"
            )
        if self.apple_client_id:
            logger.debug(
                f"Apple OAuth configured, redirect URI: {self.apple_redirect_uri}"
            )
        logger.debug(
            "Postgres configured",
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings()
