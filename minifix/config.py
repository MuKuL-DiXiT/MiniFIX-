"""Application configuration loaded from environment variables."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Dict

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(
        default="postgresql+psycopg://mukuldixit@localhost:5432/minifix",
        alias="DATABASE_URL",
    )
    test_database_url: str = Field(
        default="postgresql+psycopg://mukuldixit@localhost:5432/minifix_test",
        alias="TEST_DATABASE_URL",
    )

    fix_sender_comp_id: str = Field(default="CLIENT_A", alias="FIX_SENDER_COMP_ID")
    fix_target_comp_id: str = Field(default="EXCHANGE", alias="FIX_TARGET_COMP_ID")
    fix_host: str = Field(default="127.0.0.1", alias="FIX_HOST")
    fix_port: int = Field(default=9876, alias="FIX_PORT")
    fix_initiator_cfg: Path = Field(
        default=Path("config/initiator.cfg"), alias="FIX_INITIATOR_CFG"
    )
    fix_acceptor_cfg: Path = Field(
        default=Path("config/acceptor.cfg"), alias="FIX_ACCEPTOR_CFG"
    )
    fix_store_dir: Path = Field(default=Path("var/fix_store"), alias="FIX_STORE_DIR")
    fix_log_dir: Path = Field(default=Path("var/fix_log"), alias="FIX_LOG_DIR")

    exchange_liquidity: Dict[str, int] = Field(
        default_factory=lambda: {
            "RELIANCE": 500,
            "TCS": 300,
            "INFY": 1000,
            "HDFCBANK": 400,
            "AAPL": 250,
        },
        alias="EXCHANGE_LIQUIDITY",
    )
    exchange_market_prices: Dict[str, float] = Field(
        default_factory=lambda: {
            "RELIANCE": 1250.0,
            "TCS": 3800.0,
            "INFY": 1500.0,
            "HDFCBANK": 1650.0,
            "AAPL": 190.0,
        },
        alias="EXCHANGE_MARKET_PRICES",
    )

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @field_validator("exchange_liquidity", "exchange_market_prices", mode="before")
    @classmethod
    def _parse_json_dict(cls, v: object) -> object:
        if isinstance(v, str):
            return json.loads(v)
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
