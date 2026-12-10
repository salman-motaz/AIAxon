"""Tests for /health. They run inside Docker (`make test`) against the real
database and Redis from docker-compose.yml."""

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app

client = TestClient(app)

# Port 1 on localhost: nothing listens there, so the connection fails at once.
UNREACHABLE_DATABASE = "postgresql://nobody:nothing@localhost:1/none"
UNREACHABLE_REDIS = "redis://localhost:1/0"


def use_settings(**overrides: str) -> None:
    real = get_settings()
    app.dependency_overrides[get_settings] = lambda: Settings(
        database_url=overrides.get("database_url", real.database_url),
        redis_url=overrides.get("redis_url", real.redis_url),
    )


def teardown_function() -> None:
    app.dependency_overrides.clear()


def test_health_ok_when_database_and_redis_are_up():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "redis": "ok"}


def test_health_503_when_database_is_down():
    use_settings(database_url=UNREACHABLE_DATABASE)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "error", "redis": "ok"}


def test_health_503_when_redis_is_down():
    use_settings(redis_url=UNREACHABLE_REDIS)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "ok", "redis": "error"}


def test_health_does_not_leak_the_database_password():
    use_settings(database_url=UNREACHABLE_DATABASE)

    response = client.get("/health")

    assert "nothing" not in response.text
