"""Job queue rules: a job id skips a job only while the same one is waiting or running.

ARQ also refuses a job id while the job's *result* is kept in Redis (1 hour by default),
which silently skipped every second hourly catch-up. So the worker keeps no results.
The Redis tests use their own queue name: the dev worker reads the default queue.
"""

import asyncio
from uuid import uuid4

import pytest
from arq import create_pool
from arq.connections import RedisSettings
from arq.worker import Worker, func

from app.config import get_settings
from app.jobs import CATCH_UP, FORECAST, queue_catch_up
from app.worker import WorkerSettings

# arq 0.28's Worker.close() calls redis' deprecated close(); not our code.
pytestmark = pytest.mark.filterwarnings("ignore:Call to deprecated close:DeprecationWarning")


def test_worker_keeps_no_results():
    assert WorkerSettings.keep_result == 0
    names = [f.__name__ for f in WorkerSettings.functions]
    assert CATCH_UP in names and FORECAST in names


class OwnQueue:
    """Sends queue calls to a test-only queue (queue_catch_up has no queue parameter)
    and remembers what ARQ answered: a Job when accepted, None when skipped."""

    def __init__(self, pool, queue_name: str):
        self.pool = pool
        self.queue_name = queue_name
        self.answers = []

    async def enqueue_job(self, function: str, *args, **kwargs):
        job = await self.pool.enqueue_job(function, *args, _queue_name=self.queue_name, **kwargs)
        self.answers.append(job)
        return job


async def run_scenario(result_kept_s: int, while_running: bool = False) -> list:
    """Queue a catch-up twice, run the worker, queue it again. Returns ARQ's three answers.
    With while_running, the third queue call happens while the job is still running."""
    settings = RedisSettings.from_dsn(get_settings().redis_url)
    queue_name = f"arq:test-queue:{uuid4()}"
    store = uuid4()
    started, release = asyncio.Event(), asyncio.Event()
    pool = await create_pool(settings)
    worker = None
    queue = OwnQueue(pool, queue_name)

    async def dummy(ctx, store_id: str):
        started.set()
        if while_running:
            await release.wait()
        return "done"

    try:
        worker = Worker(
            functions=[func(dummy, name=CATCH_UP)],
            redis_settings=settings,
            queue_name=queue_name,
            keep_result=result_kept_s,
            burst=True,
            handle_signals=False,
        )
        await queue_catch_up(queue, store)
        await queue_catch_up(queue, store)  # still waiting: skipped
        run = asyncio.create_task(worker.async_run())  # runs the job once, then stops (burst)
        if while_running:
            await asyncio.wait_for(started.wait(), 5)
            await queue_catch_up(queue, store)  # the job is running now: skipped
            release.set()
            await asyncio.wait_for(run, 10)
        else:
            await run
            await queue_catch_up(queue, store)  # next hour
        assert started.is_set()  # the dummy job really ran
        return queue.answers
    finally:
        if worker:
            await worker.close()
        # Delete only what this test made: its queue and the keys of its random store id.
        keys = [k async for k in pool.scan_iter(f"arq:*{store}*")]
        await pool.delete(queue_name, *keys)
        await pool.aclose()


def test_catch_up_is_skipped_only_while_waiting():
    first, second, third = asyncio.run(run_scenario(WorkerSettings.keep_result))
    assert first is not None
    assert second is None  # same job already waiting
    assert third is not None  # finished, no result kept: accepted again


def test_catch_up_is_skipped_while_running():
    first, second, third = asyncio.run(run_scenario(WorkerSettings.keep_result, while_running=True))
    assert first is not None
    assert second is None
    assert third is None  # the first one is still running


def test_a_kept_result_would_skip_the_next_catch_up():
    """Proves the cause: with ARQ's default 1 hour result, the third enqueue is refused."""
    first, second, third = asyncio.run(run_scenario(3600))
    assert first is not None
    assert second is None
    assert third is None
