from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from KNORIA_* environment variables.

    Authentication defaults to Cognito. The fixed development user is only
    available when KNORIA_AUTH_MODE=dev is set explicitly, so a deployment that
    is missing configuration fails at startup instead of opening up.
    """

    model_config = SettingsConfigDict(env_prefix="KNORIA_")

    auth_mode: Literal["cognito", "dev"] = "cognito"
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_client_id: str = ""
    # Empty means in-memory storage, for local development and tests.
    table_name: str = ""
    artifact_bucket: str = ""

    @model_validator(mode="after")
    def _cognito_is_configured(self) -> Settings:
        missing = [
            name
            for name in ("cognito_region", "cognito_user_pool_id", "cognito_client_id")
            if self.auth_mode == "cognito" and not getattr(self, name)
        ]
        if missing:
            raise ValueError(f"Cognito auth requires {', '.join(missing)}")
        return self

    @property
    def cognito_issuer(self) -> str:
        return (
            f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
