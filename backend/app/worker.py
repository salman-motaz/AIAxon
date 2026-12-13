"""The background worker: runs jobs from the queue (see app/jobs.py).

Run with: arq app.worker.WorkerSettings  (the `worker` service in docker-compose.yml)
"""

import logging
from uuid import UUID

from arq.connections import RedisSettings
from sqlalchemy import text

from app.config import get_settings
from app.crypto import get_cipher
from app.db import get_engine, store_session
from app.jobs import SYNC_HISTORY
from app.platforms import get_platforms
from app.sync.history import SyncAlreadyRunning, sync_history

log = logging.getLogger("aiaxon.worker")


async def sync_store_history(ctx: dict, store_id: str) -> dict:
    store = UUID(store_id)
    settings = get_settings()
    engine = get_engine()
    async with store_session(store, engine) as conn:
        platform_name = await conn.scalar(
            text("SELECT platform FROM core.stores WHERE id = :id"), {"id": store}
        )
    if platform_name is None:
        log.warning("history sync: store %s not found", store)
        return {"skipped": "store_not_found"}
    platform = get_platforms(settings)[platform_name]
    try:
        counts = await sync_history(store, engine, get_cipher(settings), platform)
    except SyncAlreadyRunning:
        log.info("history sync: store %s is already syncing", store)
        return {"skipped": "already_running"}
    log.info("history sync: store %s done %s", store, counts)
    return counts


assert sync_store_history.__name__ == SYNC_HISTORY  # the API queues jobs by this name


class WorkerSettings:
    functions = [sync_store_history]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    job_timeout = 3 * 3600  # a big store's first sync can take a while
    max_tries = 1  # a failed sync is recorded in core.sync_runs; run it again by hand
