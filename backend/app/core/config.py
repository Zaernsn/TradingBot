import os
from functools import lru_cache
from pydantic_settings import BaseSettings
from pydantic import field_validator


class Settings(BaseSettings):
    APP_NAME: str = "AI Trading Bot"
    SECRET_KEY: str = "change-me-to-a-long-random-string-min-32-chars"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    DATABASE_URL: str = "postgresql://trader:traderpass@localhost:5432/tradingbot"

    ENABLE_LIVE_TRADING: bool = False
    APP_PUBLIC_URL: str = "http://localhost:3000"
    RESEND_API_KEY: str = ""
    RESEND_FROM: str = ""

    # Google sign-in (OAuth). Leave empty to hide the "Sign in with Google" button.
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    # Defaults to APP_PUBLIC_URL + /api/v1/auth/oauth/google/callback
    GOOGLE_REDIRECT_URI: str = ""

    # Sign in with Apple. APPLE_CLIENT_ID is the Services ID; the private key is
    # the .p8 file content (a literal \n between lines is allowed). Apple requires HTTPS.
    APPLE_CLIENT_ID: str = ""
    APPLE_TEAM_ID: str = ""
    APPLE_KEY_ID: str = ""
    APPLE_PRIVATE_KEY: str = ""
    # Defaults to APP_PUBLIC_URL + /api/v1/auth/oauth/apple/callback
    APPLE_REDIRECT_URI: str = ""

    KRAKEN_API_KEY: str = ""
    KRAKEN_API_SECRET: str = ""
    KRAKEN_ENCRYPTION_KEY: str = ""

    DEFAULT_PAPER_BALANCE_EUR: float = 500.0
    DEFAULT_TRADING_PAIR: str = "BTC/EUR"
    DEFAULT_MAX_POSITION_PCT: float = 0.20
    DEFAULT_STOP_LOSS_PCT: float = 0.03
    DEFAULT_TAKE_PROFIT_PCT: float = 0.06
    DEFAULT_FEE_PCT: float = 0.0026

    # Maker entries: BUY orders rest as post-only limits at the best bid and
    # expire on Kraken after MAKER_ENTRY_WAIT_SECONDS. Exits always stay IOC.
    MAKER_ENTRIES_ENABLED: bool = False
    MAKER_ENTRY_WAIT_SECONDS: int = 20
    MAKER_ENTRY_POLL_SECONDS: float = 2.0

    @field_validator("SECRET_KEY")
    @classmethod
    def secret_key_min_length(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        return v

    class Config:
        env_file = ".env"
        extra = "ignore"


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
