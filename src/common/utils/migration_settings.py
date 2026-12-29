# src.common.utils.migration_settings
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class MigrationSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )

    postgres_user: str
    postgres_runtime_user: str | None = None
    postgres_db: str

    postgres_connection_mode: Literal[
        "tcp",
        "cloud_sql_connector",
    ] = "tcp"

    postgres_host: str | None = None
    postgres_port: int = 5432
    postgres_password: str | None = None

    cloud_sql_instance_connection_name: str | None = None
    cloud_sql_ip_type: Literal["public", "private"] = "public"

    @property
    def async_postgres_base_url(self) -> str:
        if not self.postgres_host or not self.postgres_password:
            raise ValueError(
                "POSTGRES_HOST and POSTGRES_PASSWORD are required "
                "when POSTGRES_CONNECTION_MODE=tcp."
            )

        return (
            f"postgresql+asyncpg://{self.postgres_user}:"
            f"{self.postgres_password}@{self.postgres_host}:"
            f"{self.postgres_port}/{self.postgres_db}"
        )


migration_settings = MigrationSettings()
