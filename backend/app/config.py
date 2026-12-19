from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    auth_secret: SecretStr = Field(repr=False)
    embedding_model_dir: Path | None = None
    themis_openai_api_key: SecretStr | None = Field(default=None, repr=False)
    themis_openai_model: str = "gpt-4.1-mini"
    themis_github_webhook_secret: SecretStr | None = Field(default=None, repr=False)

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
