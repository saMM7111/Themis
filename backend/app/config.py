from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.github_source import repository_slug


class GitHubBinding(BaseModel):
    workspace_id: UUID
    repository: str
    installation_id: PositiveInt = Field(le=2**63 - 1)
    repository_id: PositiveInt = Field(le=2**63 - 1)

    @field_validator("repository")
    @classmethod
    def normalize_slug(cls, value: str) -> str:
        return repository_slug(value)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)

    app_env: Literal["development", "test", "production"] = "development"
    app_commit: str = Field(default="unknown", pattern=r"^(unknown|[a-f0-9]{40})$")
    database_url: str = Field(repr=False)
    auth_secret: SecretStr = Field(repr=False)
    themis_open_registration: bool = True
    embedding_model_dir: Path | None = None
    themis_openai_api_key: SecretStr | None = Field(default=None, repr=False)
    themis_openai_model: str = "gpt-4.1-mini"
    themis_github_webhook_secret: SecretStr | None = Field(default=None, repr=False)
    themis_github_app_issuer: str | None = None
    themis_github_app_key_file: Path | None = None
    themis_github_bindings: list[GitHubBinding] = Field(default_factory=list, repr=False)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        try:
            url = make_url(value)
        except ArgumentError:
            raise ValueError("DATABASE_URL must be a PostgreSQL URL using psycopg") from None
        if url.drivername != "postgresql+psycopg" or not url.database:
            raise ValueError("DATABASE_URL must be a PostgreSQL URL using psycopg")
        return value

    @field_validator("themis_github_bindings")
    @classmethod
    def unique_bindings(cls, bindings: list[GitHubBinding]) -> list[GitHubBinding]:
        identities = {(item.workspace_id, item.repository) for item in bindings}
        if len(identities) != len(bindings):
            raise ValueError("GitHub bindings must be unique per workspace and repository")
        return bindings

    @field_validator("auth_secret")
    @classmethod
    def validate_auth_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("AUTH_SECRET must be at least 32 bytes")
        return value

    @field_validator("themis_github_webhook_secret")
    @classmethod
    def validate_webhook_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value():
            return None
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("THEMIS_GITHUB_WEBHOOK_SECRET must be at least 32 bytes")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
