import os

from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    database_url: str = "sqlite:///twiggy.db"
    sim_speed: float = Field(default=1, gt=0, allow_inf_nan=False)
    enforce_open_hours: bool = False
    mcp_allowed_hosts: str = "localhost,localhost:*,127.0.0.1,127.0.0.1:*,[::1],[::1]:*"
    mcp_allowed_origins: str = "http://localhost:*,http://127.0.0.1:*,http://[::1]:*"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls.model_validate({
            name: os.environ[name.upper()]
            for name in cls.model_fields
            if os.getenv(name.upper())
        })


settings = Settings.from_env()
