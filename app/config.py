import os
import logging

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("app.config")

MIN_SECRET_KEY_LENGTH = 32


class Config(BaseSettings):
    DB_USER: str
    DB_PASSWORD: str
    DB_HOST: str
    DB_PORT: int
    DB_NAME: str
    PASSWORD_SALT: str
    BOT_API_KEY: str = ""
    # Auth settings
    SECRET_KEY: str
    AUTH_ENABLED: bool = True
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    # Comma-separated origins allowed to call the API from a browser.
    # Empty: no CORS (the web UI is same-origin; the GUI uses plain HTTP).
    CORS_ORIGINS: str = ""
    # Web UI: mark the session cookie Secure when served over HTTPS
    WEB_COOKIE_SECURE: bool = False
    # File logging
    LOG_DIR: str = "logs"
    LOG_LEVEL: str = "INFO"
    LOG_RETENTION_DAYS: int = 14
    LOG_SLOW_MS: int = 500
    # Create missing tables on startup. Keep true for local development and
    # smoke tests; production is managed by Alembic and sets this to false.
    AUTO_CREATE_TABLES: bool = True
    # Trust X-Forwarded-For (only enable behind nginx/Caddy)
    TRUST_PROXY: bool = False
    # Uploaded photos (kept outside the database; back up this folder too)
    DATA_DIR: str = "data"
    PHOTO_MAX_MB: int = 5
    PHOTO_MAX_PER_ITEM: int = 12
    # First-run invite file. Docker sets this to a persistent volume.
    INVITE_FILE: str = ""

    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    )

    @field_validator("SECRET_KEY")
    @classmethod
    def _secret_key_strong(cls, value: str) -> str:
        if len(value) < MIN_SECRET_KEY_LENGTH or value.startswith("dev-secret"):
            raise ValueError(
                f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} random "
                "characters; generate one with: python -c \"import secrets; "
                "print(secrets.token_urlsafe(48))\""
            )
        return value

    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    def get_db_url(self):
        s = f"mysql+pymysql://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        return s

    def get_salt(self):
        return self.PASSWORD_SALT

    def get_bot_api(self):
        if not self.BOT_API_KEY:
            logger.warning("BOT_API_KEY is not set in .env")
            return None
        return self.BOT_API_KEY

config = Config()