"""Background jobs (ARQ + Redis, ADR-0001).

A job is work that takes too long for a web request, such as copying 12 months
of a store's history. The API only puts a small message ("sync store X") in a
queue in Redis; a separate process, the worker (`docker compose` service
`worker`), takes it and runs it. If the API restarts meanwhile, the job is not lost.

Start the worker: `make up` (it is a compose service). Its logs: `make logs-worker`.
"""

from collections.abc import AsyncIterator
from typing import Protocol
from uuid import UUID

from arq import create_pool
from arq.connections import RedisSettings

from app.config import get_settings

# A job's name = the name of the worker function that runs it (app/worker.py).
SYNC_HISTORY = "sync_store_history"
HANDLE_WEBHOOK = "handle_webhook"
CATCH_UP = "catch_up_store"
FORECAST = "forecast_store"
PROFIT_DECISIONS = "profit_decisions_store"


class JobQueue(Protocol):
    async def enqueue_job(self, function: str, *args, **kwargs): ...


async def get_job_queue() -> AsyncIterator[JobQueue]:
    """FastAPI dependency: a connection to the job queue for one request."""
    pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    try:
        yield pool
    finally:
        await pool.aclose()


async def queue_history_sync(queue: JobQueue, store_id: UUID) -> None:
    await queue.enqueue_job(SYNC_HISTORY, str(store_id))


async def queue_webhook(queue: JobQueue, store_id: UUID, event_id: UUID) -> None:
    await queue.enqueue_job(HANDLE_WEBHOOK, str(store_id), str(event_id))


async def queue_catch_up(queue: JobQueue, store_id: UUID) -> None:
    # The job id makes ARQ skip it while this store's catch-up is waiting or running.
    # The worker keeps no result for it (app/worker.py); a kept result would also block the id.
    await queue.enqueue_job(CATCH_UP, str(store_id), _job_id=f"{CATCH_UP}:{store_id}")


async def queue_forecast(queue: JobQueue, store_id: UUID) -> None:
    # Same job id rule as the catch-up: skipped only while one is waiting or running.
    await queue.enqueue_job(FORECAST, str(store_id), _job_id=f"{FORECAST}:{store_id}")


async def queue_profit_decisions(queue: JobQueue, store_id: UUID) -> None:
    # Same job id rule: the nightly run and the one after the first sync never overlap.
    await queue.enqueue_job(
        PROFIT_DECISIONS, str(store_id), _job_id=f"{PROFIT_DECISIONS}:{store_id}"
    )
