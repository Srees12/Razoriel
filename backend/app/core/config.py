from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration, loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    demo_mode: bool = True

    database_url: str = "postgresql+psycopg://razoriel:razoriel@localhost:5432/razoriel"

    llm_provider: Literal["openai", "anthropic", "none"] = "none"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"

    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""

    cors_origins: str = "http://localhost:3000"

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def razorpay_configured(self) -> bool:
        return bool(self.razorpay_key_id and self.razorpay_key_secret)

    @property
    def llm_configured(self) -> bool:
        return self.llm_provider != "none" and bool(self.llm_api_key)

    @property
    def payment_mode(self) -> Literal["RAZORPAY_TEST", "LOCAL_SIMULATION"]:
        """Razoriel never claims a simulated payment is a real Razorpay payment."""
        return "RAZORPAY_TEST" if self.razorpay_configured else "LOCAL_SIMULATION"


@lru_cache
def get_settings() -> Settings:
    return Settings()
