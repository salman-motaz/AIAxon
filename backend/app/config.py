"""App settings, read from environment variables.

Values come from docker-compose.yml in development. There are no defaults on
purpose: if a setting is missing, the app fails at start instead of silently
connecting to the wrong place.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str  # env: DATABASE_URL — contains a password, never log it
    redis_url: str  # env: REDIS_URL


@lru_cache
def get_settings() -> Settings:
    return Settings()
