import json
import sys
from functools import lru_cache
from typing import Literal

from fastapi import Header, HTTPException
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from secrets import compare_digest


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    internal_token: SecretStr = Field(min_length=24)
    database_url: SecretStr | None = None
    target_url: str = "http://target:8080"
    agent_url: str = "http://agent:8080"
    prometheus_url: str = "http://prometheus:9090"
    metrics_provider: Literal["local", "gmp"] = "local"
    llm_provider: Literal["offline", "openai", "vertex"] = "offline"
    llm_model: str = ""
    llm_api_key: SecretStr | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    gcp_project: str = ""
    gcp_location: str = "us-central1"
    enable_chaos: bool = False
    warmup_seconds: int = Field(6, ge=5, le=90)
    max_rounds: int = Field(2, ge=1, le=4)

    @property
    def dsn(self) -> str:
        if not self.database_url:
            raise RuntimeError("DATABASE_URL required")
        return self.database_url.get_secret_value()


@lru_cache
def settings() -> Settings:
    return Settings()


def authorize(x_internal_token: str = Header(default="")) -> None:
    if not compare_digest(x_internal_token.encode(), settings().internal_token.get_secret_value().encode()):
        raise HTTPException(403, "Invalid service token")


def service_headers(url: str) -> dict[str, str]:
    headers = {"X-Internal-Token": settings().internal_token.get_secret_value()}
    if url.startswith("https://") and url.endswith(".run.app"):
        from google.auth.transport.requests import Request
        from google.oauth2.id_token import fetch_id_token
        headers["Authorization"] = f"Bearer {fetch_id_token(Request(), url)}"
    return headers


def access_token() -> str:
    import google.auth
    from google.auth.transport.requests import Request
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(Request())
    return str(creds.token)


def event(message: str, severity: str = "INFO", **fields: object) -> None:
    print(json.dumps(dict(message=message, severity=severity, **fields), default=str),
          file=sys.stdout, flush=True)
