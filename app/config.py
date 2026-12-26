import os
from ipaddress import ip_network
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    public_url: str | None = None
    trusted_proxy_cidrs: str = ""
    secret_key: SecretStr | None = Field(default=None, min_length=32)
    bedrock_model: str | None = None
    bedrock_regions: str = "ap-south-1"
    gemini_model: str | None = None
    gemini_api_key: SecretStr | None = None
    google_genai_use_vertexai: bool = False
    google_cloud_project: str | None = None
    google_cloud_location: str = "global"
    model_timeout_seconds: float = Field(default=15, gt=0, le=30)
    daily_model_call_limit: int = Field(default=1000, ge=0)
    daily_model_calls_per_user: int = Field(default=60, ge=0)
    daily_model_calls_per_address: int = Field(default=300, ge=0)
    chat_messages_per_minute: int = Field(default=10, ge=1)
    requests_per_minute: int = Field(default=600, ge=1)
    # Fifteen automated tests at once, twice in a minute, come from one address. They must not meet a limit.
    requests_per_minute_per_address: int = Field(default=3600, ge=1)
    searches_per_minute: int = Field(default=120, ge=1)
    searches_per_minute_per_address: int = Field(default=1800, ge=1)
    input_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_usd_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    database_url: str = "sqlite:///twiggy.db"
    sim_speed: float = Field(default=1, gt=0, allow_inf_nan=False)
    kitchen_speed: float = Field(default=1, gt=0, allow_inf_nan=False)
    enforce_open_hours: bool = False
    mcp_allowed_hosts: str = "localhost,localhost:*,127.0.0.1,127.0.0.1:*,[::1],[::1]:*"
    mcp_allowed_origins: str = "http://localhost:*,http://127.0.0.1:*,http://[::1]:*"

    @field_validator("public_url")
    @classmethod
    def origin(cls, value: str) -> str:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("PUBLIC_URL must be an HTTP or HTTPS origin")
        return f"{url.scheme}://{url.netloc}"

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def validate_proxies(cls, value: str) -> str:
        for entry in value.split(","):
            if entry.strip():
                ip_network(entry.strip())
        return value

    @classmethod
    def from_env(cls) -> "Settings":
        return cls.model_validate({
            name: os.environ[name.upper()]
            for name in cls.model_fields
            if os.getenv(name.upper())
        })


settings = Settings.from_env()
