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
SUGGEST_SEASONS = "suggest_seasons_store"
REORDER_DECISIONS = "reorder_decisions_store"
DEAD_STOCK_DECISIONS = "dead_stock_decisions_store"
PROMOTE_DECISIONS = "promote_decisions_store"
LEARN_SEASONS = "learn_seasons_store"
ADS_STATS = "ads_stats_store"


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


async def queue_forecast(queue: JobQueue, store_id: UUID, then_decisions: bool = False) -> None:
    # Same job id rule as the catch-up: skipped only while one is waiting or running.
    # then_decisions (first sync only): the forecast job queues the reorder, dead-stock
    # and promote decisions (and the store's own seasons, S-5.2) when it is done, so
    # they never read a forecast that is not there yet.
    # The nightly run leaves it off: those decisions have their own crons.
    await queue.enqueue_job(
        FORECAST, str(store_id), then_decisions=then_decisions, _job_id=f"{FORECAST}:{store_id}"
    )


async def queue_profit_decisions(queue: JobQueue, store_id: UUID) -> None:
    # Same job id rule: the nightly run and the one after the first sync never overlap.
    await queue.enqueue_job(
        PROFIT_DECISIONS, str(store_id), _job_id=f"{PROFIT_DECISIONS}:{store_id}"
    )


async def queue_season_suggestions(queue: JobQueue, store_id: UUID) -> None:
    # Same job id rule: pressing the button twice runs it once.
    await queue.enqueue_job(SUGGEST_SEASONS, str(store_id), _job_id=f"{SUGGEST_SEASONS}:{store_id}")


async def queue_reorder_decisions(queue: JobQueue, store_id: UUID) -> None:
    # Same job id rule: the nightly run and the one after the first sync never overlap.
    await queue.enqueue_job(
        REORDER_DECISIONS, str(store_id), _job_id=f"{REORDER_DECISIONS}:{store_id}"
    )


async def queue_dead_stock_decisions(queue: JobQueue, store_id: UUID) -> None:
    await queue.enqueue_job(
        DEAD_STOCK_DECISIONS, str(store_id), _job_id=f"{DEAD_STOCK_DECISIONS}:{store_id}"
    )


async def queue_promote_decisions(queue: JobQueue, store_id: UUID) -> None:
    await queue.enqueue_job(
        PROMOTE_DECISIONS, str(store_id), _job_id=f"{PROMOTE_DECISIONS}:{store_id}"
    )


async def queue_learn_seasons(queue: JobQueue, store_id: UUID) -> None:
    # Same job id rule: the nightly run and the one after the first sync never overlap.
    await queue.enqueue_job(LEARN_SEASONS, str(store_id), _job_id=f"{LEARN_SEASONS}:{store_id}")


async def queue_ads_stats(queue: JobQueue, store_id: UUID) -> None:
    await queue.enqueue_job(ADS_STATS, str(store_id), _job_id=f"{ADS_STATS}:{store_id}")
