"""Writing one usage event (S-4.3).

Every function takes an open store_session connection. The caller records a click in
the SAME transaction as the change it describes, so there is never an event for a
change that was rolled back, nor a change without its event.

Only ids and fixed codes are stored: the store, the account, the kind and, for a
decision, its id and type. The INSERT reads them from the store's own rows under
Row-Level Security. Logins are not recorded: a login has no store.
"""

from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def record_decision_click(
    conn: AsyncConnection,
    account_id: UUID,
    decision_id: UUID,
    kind: Literal["decision_approved", "decision_rejected"],
) -> None:
    await conn.execute(
        text(
            "INSERT INTO core.usage_events (store_id, account_id, kind, decision_id,"
            " decision_type)"
            " SELECT store_id, :account, :kind, id, type FROM core.decisions WHERE id = :id"
        ),
        {"account": account_id, "kind": kind, "id": decision_id},
    )


async def record_action_event(
    conn: AsyncConnection,
    account_id: UUID,
    action_id: UUID,
    kind: Literal["action_undone", "action_owner_done"],
) -> None:
    # LEFT JOIN: an undo whose decision is gone (product deleted) is still recorded.
    await conn.execute(
        text(
            "INSERT INTO core.usage_events (store_id, account_id, kind, decision_id,"
            " decision_type)"
            " SELECT a.store_id, :account, :kind, d.id, d.type FROM core.actions a"
            " LEFT JOIN core.decisions d ON d.id = a.decision_id WHERE a.id = :id"
        ),
        {"account": account_id, "kind": kind, "id": action_id},
    )


async def record_screen_opened(conn: AsyncConnection, store_id: UUID, account_id: UUID) -> bool:
    """'The Decisions screen was opened', at most once per account per store per hour.

    The lock (held until the transaction ends) makes two requests at the same moment
    wait for each other, so the second one sees the first one's row. True if recorded.
    """
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"usage:{store_id}:{account_id}"},
    )
    result = await conn.execute(
        text(
            "INSERT INTO core.usage_events (store_id, account_id, kind)"
            " SELECT :store, :account, 'screen_opened' WHERE NOT EXISTS ("
            "   SELECT 1 FROM core.usage_events WHERE kind = 'screen_opened'"
            "   AND account_id = :account AND at > now() - interval '1 hour')"
        ),
        {"store": store_id, "account": account_id},
    )
    return result.rowcount == 1
