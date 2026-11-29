from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOCENG_",
        env_file=".env",
        extra="ignore",
    )

    data_root: Path = Path("./var/doceng")
    input_root: Path = Path("./var/doceng/input")
    max_document_size_bytes: int = Field(default=1 * 1024 * 1024, gt=0)
    max_request_size_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    max_documents: int = Field(default=100, gt=0)
    max_queue_capacity: int = Field(default=100, gt=0)
    rate_limit_requests: int = Field(default=5, gt=0)
    rate_limit_window_seconds: int = Field(default=60, gt=0)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
