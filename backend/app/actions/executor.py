"""Carrying out an approved decision in the store, and undoing it (M-3.5, M-3.6).

The most dangerous code here (intent §5): a wrong change in a real store is worse
than a wrong recommendation. So:

- It runs only for a decision the owner approved. Every step that changes something
  starts with one conditional UPDATE that also checks the decision is 'approved'
  (like the approve route), so two clicks cannot run it twice and a pending decision
  can never be carried out.
- It runs only where it is allowed (executor_allowed): the demo store always, a
  Shopify store only if it is listed in EXECUTOR_STORES.
- Snapshot first: `before` is read from the platform itself at that moment, never
  from our copy. Then write, read back, save `after`. The store's currency is saved
  with them; a price in another currency is never changed or put back.
- A failure in the middle puts back what was already changed, and the action is
  'failed'. Every step goes to core.action_log, each in its own transaction, so the
  log survives a failure (details: prices and ids only, never a token).
- A write that failed may still have happened (a timeout after Shopify applied it).
  So after any failed write the variant is read back: new value = it was written, old
  value = it was not. If even that read fails, nothing is guessed: the action becomes
  'needs_check', the owner is told, and reconcile() reads the store again later.
- An action left 'planned' / 'running' for more than 10 minutes (the process died) is
  shown as 'needs_check' too, and reconcile() settles it the same way.
- Undo reads the store again: if anything differs from `after` (the owner or someone
  else changed it since), it refuses with 'changed_since' and writes nothing. Shopify
  has no "change only if still X", so an owner edit in the second between our check and
  our write could still be overwritten; the window is as small as one call.

After a successful change our own copy (core.variants + core.variant_prices) is
updated at once (Claude's call), so the Profit screen does not wait for the next sync.
A Shopify bundle is not copied: the next sync brings it in.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.actions.plan import DecisionFacts, ProductRef, VariantRef, action_for
from app.config import Settings, get_settings
from app.db import store_session
from app.platforms.base import BundleData, BundleRef, PriceData, StoreWriter
from app.usage.record import record_action_event

log = logging.getLogger("aiaxon.actions")

PRICE_KINDS = ("price_change", "discount")
UNDOABLE_KINDS = (*PRICE_KINDS, "bundle")

# 'planned' / 'running' untouched for this long: the run died. Shown as needs_check
# (by the database clock, so the list and reconcile agree).
STALE = "a.status IN ('planned', 'running') AND a.updated_at < now() - interval '10 minutes'"
SHOWN_STATUS = f"CASE WHEN {STALE} THEN 'needs_check' ELSE a.status END"
SHOWN_ERROR = f"CASE WHEN {STALE} THEN 'stuck' ELSE a.error END"


class ActionRefused(Exception):
    """The action cannot be run / undone / marked now. `code` is for the website (i18n)."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code, self.status = code, status


@dataclass(frozen=True)
class StoreRow:
    id: UUID
    platform: str
    platform_store_id: str
    currency: str = "ILS"


# Builds the writer for one store (app/actions/writers.py; tests pass their own).
WriterFor = Callable[[StoreRow, AsyncEngine], StoreWriter | None]


def executor_allowed(store: StoreRow, settings: Settings | None = None) -> bool:
    """The demo store (FAKE, our own rows) always; a Shopify store only if listed in
    EXECUTOR_STORES. Any other platform never."""
    if store.platform == "demo":
        return True
    if store.platform != "shopify":
        return False
    settings = settings or get_settings()
    return store.platform_store_id.lower() in settings.executor_store_ids()


def money_text(value: Decimal | None) -> str | None:
    """A price as an exact string: "117.00"; more decimals kept as they are (undo is exact)."""
    if value is None:
        return None
    cents = value.quantize(Decimal("0.01"))
    return str(cents) if cents == value else str(value.normalize())


def money_value(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def price_json(price: PriceData) -> dict:
    return {
        "price": money_text(price.price),
        "compare_at_price": money_text(price.compare_at_price),
    }


def same_price(price: PriceData | None, saved: dict) -> bool:
    return (
        price is not None
        and price.price == money_value(saved["price"])
        and price.compare_at_price == money_value(saved["compare_at_price"])
    )


def bundle_json(data: BundleData) -> dict:
    return {
        "title": data.title,
        "status": data.status,
        "prices": [money_text(p) for p in data.prices],
    }


def same_bundle(data: BundleData | None, saved: dict) -> bool:
    """Title, status, number of variants and their prices all as we left them."""
    return (
        data is not None
        and data.title == saved["title"]
        and data.status == saved["status"]
        and [money_value(p) for p in saved["prices"]] == list(data.prices)
    )


# ---- database helpers (each in the store's own session, so RLS applies) ----


async def load_store(store_id: UUID, engine: AsyncEngine) -> StoreRow:
    async with store_session(store_id, engine) as conn:
        row = (
            await conn.execute(
                text("SELECT id, platform, platform_store_id, currency FROM core.stores")
            )
        ).one()
    return StoreRow(row.id, row.platform, row.platform_store_id, row.currency.strip())


async def log_event(
    engine: AsyncEngine, store_id: UUID, action_id: UUID, event: str, now: datetime, **details
) -> None:
    """One step in core.action_log, committed at once. Details: prices and ids only."""
    async with store_session(store_id, engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO core.action_log (store_id, action_id, at, event, details)"
                " VALUES (:store, :action, :at, :event, CAST(:details AS jsonb))"
            ),
            {
                "store": store_id,
                "action": action_id,
                "at": now,
                "event": event,
                "details": json.dumps(details),
            },
        )


# Something else to write in the same transaction as a change of the action.
Also = Callable[[AsyncConnection], Awaitable[None]]


async def update_action(
    engine: AsyncEngine, store_id: UUID, action_id: UUID, also: Also | None = None, **values
) -> None:
    """Set columns of the action in its own transaction (also updated_at, the stale clock)."""
    sets = ", ".join(
        f"{name} = CAST(:{name} AS jsonb)" if name in ("before", "after") else f"{name} = :{name}"
        for name in values
    )
    params = {
        name: json.dumps(value) if name in ("before", "after") else value
        for name, value in values.items()
    }
    async with store_session(store_id, engine) as conn:
        await conn.execute(
            text(f"UPDATE core.actions SET {sets}, updated_at = now() WHERE id = :id"),
            {**params, "id": action_id},
        )
        if also:
            await also(conn)


async def save_local_price(
    conn: AsyncConnection,
    store_id: UUID,
    variant_id: UUID,
    price: Decimal,
    compare_at: Decimal | None,
    now: datetime,
) -> None:
    """Our copy follows the store: core.variants and its price history (as app/sync/save.py)."""
    values = {"store": store_id, "variant": variant_id, "price": price, "compare_at": compare_at}
    values["now"] = now
    await conn.execute(
        text(
            "UPDATE core.variants SET price = :price, compare_at_price = :compare_at"
            " WHERE id = :variant"
        ),
        values,
    )
    # A price opened at this same moment is corrected in place (the key is the start time).
    await conn.execute(
        text("""
            UPDATE core.variant_prices SET price = :price, compare_at_price = :compare_at
            WHERE variant_id = :variant AND valid_to IS NULL AND valid_from = :now
        """),
        values,
    )
    await conn.execute(
        text("""
            UPDATE core.variant_prices SET valid_to = :now
            WHERE variant_id = :variant AND valid_to IS NULL AND valid_from < :now
              AND (price <> :price OR compare_at_price IS DISTINCT FROM :compare_at)
        """),
        values,
    )
    await conn.execute(
        text("""
            INSERT INTO core.variant_prices (store_id, variant_id, price, compare_at_price,
                valid_from)
            SELECT :store, :variant, :price, :compare_at, :now
            WHERE NOT EXISTS (SELECT 1 FROM core.variant_prices
                              WHERE variant_id = :variant AND valid_to IS NULL)
        """),
        values,
    )


async def save_local_prices(
    engine: AsyncEngine, store_id: UUID, variants: list[dict], now: datetime
) -> None:
    async with store_session(store_id, engine) as conn:
        for v in variants:
            await save_local_price(
                conn,
                store_id,
                UUID(v["variant_id"]),
                Decimal(v["price"]),
                money_value(v["compare_at_price"]),
                now,
            )


SUMMARY_SQL = f"""
    SELECT a.id, a.decision_id, a.kind, {SHOWN_STATUS} AS status, {SHOWN_ERROR} AS error,
           a.planned, a.before, a.after,
           a.platform_ref, a.created_at, a.done_at, a.undone_at,
           d.type AS decision_type, d.reason AS decision_reason, p.title AS product_title,
           COALESCE((SELECT jsonb_agg(jsonb_build_object('event', l.event, 'at', l.at,
                                                         'details', l.details) ORDER BY l.id)
                     FROM core.action_log l WHERE l.action_id = a.id), '[]') AS events
    FROM core.actions a
    LEFT JOIN core.decisions d ON d.id = a.decision_id
    LEFT JOIN core.products p ON p.id = d.product_id
"""


def summary(row: dict) -> dict:
    """The action for the website, with a short before/after the screens can show."""
    out = dict(row)
    planned, before, after = row["planned"] or {}, row["before"] or {}, row["after"] or {}
    first_before = (before.get("variants") or [{}])[0]
    first_after = (after.get("variants") or [{}])[0]
    out["summary"] = {
        "variants": len(planned.get("variants") or []),
        "price_before": first_before.get("price"),
        "compare_at_before": first_before.get("compare_at_price"),
        "price_after": first_after.get("price", planned.get("price")),
        "compare_at_after": first_after.get("compare_at_price", planned.get("compare_at_price")),
        "bundle_title": planned.get("title"),
    }
    if row["kind"] == "bundle":
        out["summary"]["price_after"] = (after.get("prices") or [planned.get("price")])[0]
        out["summary"]["compare_at_after"] = None
    return out


async def action_summary(engine: AsyncEngine, store_id: UUID, action_id: UUID) -> dict:
    async with store_session(store_id, engine) as conn:
        row = (
            (await conn.execute(text(f"{SUMMARY_SQL} WHERE a.id = :id"), {"id": action_id}))
            .mappings()
            .one()
        )
    return summary(row)


async def list_actions(engine: AsyncEngine, store_id: UUID) -> list[dict]:
    async with store_session(store_id, engine) as conn:
        rows = await conn.execute(text(f"{SUMMARY_SQL} ORDER BY a.created_at DESC, a.id"))
        return [summary(row) for row in rows.mappings()]


async def refusal_for(
    engine: AsyncEngine, store_id: UUID, action_id: UUID, wanted: str
) -> ActionRefused:
    """Why a claim found nothing: unknown action, decision not approved, or wrong state."""
    async with store_session(store_id, engine) as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT a.kind, a.status, d.status AS decision_status FROM core.actions a"
                    " LEFT JOIN core.decisions d ON d.id = a.decision_id WHERE a.id = :id"
                ),
                {"id": action_id},
            )
        ).first()
    if row is None:
        return ActionRefused("action_not_found", 404)
    if row.decision_status != "approved":
        return ActionRefused("decision_not_approved", 409)
    if wanted == "undo" and row.kind not in UNDOABLE_KINDS:
        return ActionRefused("action_not_undoable", 409)
    if wanted == "done" and row.kind != "ask_owner":
        return ActionRefused("action_not_waiting", 409)
    codes = {
        "execute": "action_not_planned",
        "undo": "action_not_done",
        "done": "action_not_waiting",
        "reconcile": "action_not_needs_check",
    }
    return ActionRefused(codes[wanted], 409)


async def claim(
    engine: AsyncEngine,
    store_id: UUID,
    action_id: UUID,
    wanted: str,
    sets: str,
    where: str,
    params: dict | None = None,
    also: Also | None = None,
) -> dict:
    """One conditional UPDATE: only an action in the right state, of an approved decision.

    Two requests at the same time cannot both get it: the second finds nothing to update.
    """
    async with store_session(store_id, engine) as conn:
        row = (
            (
                await conn.execute(
                    text(
                        f"UPDATE core.actions a SET {sets}, updated_at = now()"
                        " FROM core.decisions d"
                        " WHERE a.id = :id AND d.id = a.decision_id AND d.status = 'approved'"
                        f" AND {where}"
                        " RETURNING a.kind, a.planned, a.before, a.after, a.platform_ref,"
                        " a.done_at"
                    ),
                    {"id": action_id, **(params or {})},
                )
            )
            .mappings()
            .first()
        )
        if row is not None and also:
            await also(conn)
    if row is None:
        raise await refusal_for(engine, store_id, action_id, wanted)
    return dict(row)


# ---- creating the action of an approved decision ----


async def product_ref(conn: AsyncConnection, product_id: UUID | None) -> ProductRef | None:
    if product_id is None:
        return None
    rows = (
        await conn.execute(
            text("""
                SELECT p.id, p.platform_id, p.title, v.id AS variant_id,
                       v.platform_id AS variant_platform_id, v.price, v.compare_at_price
                FROM core.products p
                LEFT JOIN core.variants v ON v.product_id = p.id
                WHERE p.id = :id AND p.deleted_at IS NULL
                ORDER BY v.platform_id
            """),
            {"id": product_id},
        )
    ).all()
    if not rows:
        return None
    variants = tuple(
        VariantRef(r.variant_id, r.variant_platform_id, r.price, r.compare_at_price)
        for r in rows
        if r.variant_id is not None
    )
    return ProductRef(rows[0].id, rows[0].platform_id, rows[0].title, variants)


async def decision_facts(conn: AsyncConnection, decision_id: UUID) -> DecisionFacts | None:
    row = (
        await conn.execute(
            text(
                "SELECT id, type, reason, numbers, product_id, related_product_id"
                " FROM core.decisions WHERE id = :id AND status = 'approved'"
            ),
            {"id": decision_id},
        )
    ).first()
    if row is None:
        return None
    numbers = {n["name"]: Decimal(n["value"]) for n in row.numbers}
    return DecisionFacts(
        row.id,
        row.type,
        row.reason,
        numbers,
        await product_ref(conn, row.product_id),
        await product_ref(conn, row.related_product_id),
    )


async def create_action(
    store_id: UUID, decision_id: UUID, account_id: UUID, engine: AsyncEngine, now: datetime
) -> UUID | None:
    """The action of an approved decision ('planned', or 'waiting_owner' for ask_owner).

    None when the decision is not approved, already has its action, or needs nothing
    done in the store. The INSERT itself checks the decision is approved and the
    unique decision_id refuses a second one.
    """
    async with store_session(store_id, engine) as conn:
        facts = await decision_facts(conn, decision_id)
        planned = action_for(facts) if facts else None
        if planned is None:
            return None
        status = "waiting_owner" if planned.kind == "ask_owner" else "planned"
        action_id = await conn.scalar(
            text("""
                INSERT INTO core.actions (store_id, decision_id, kind, status, planned,
                    created_at, created_by)
                SELECT :store, d.id, :kind, :status, CAST(:planned AS jsonb), :now, :account
                FROM core.decisions d WHERE d.id = :decision AND d.status = 'approved'
                ON CONFLICT (decision_id) DO NOTHING
                RETURNING id
            """),
            {
                "store": store_id,
                "decision": decision_id,
                "kind": planned.kind,
                "status": status,
                "planned": json.dumps(planned.planned),
                "now": now,
                "account": account_id,
            },
        )
    if action_id is not None:
        await log_event(engine, store_id, action_id, "created", now, kind=planned.kind)
    return action_id


async def carry_out(
    store_id: UUID,
    decision_id: UUID,
    account_id: UUID,
    engine: AsyncEngine,
    writer_for: WriterFor,
    now: datetime,
    settings: Settings | None = None,
) -> dict | None:
    """After the approve UPDATE succeeded: create the action and, if it changes the store, run it.

    Returns the action (for the approve response), or None when there is nothing to do.
    """
    action_id = await create_action(store_id, decision_id, account_id, engine, now)
    if action_id is None:
        return None
    async with store_session(store_id, engine) as conn:
        kind = await conn.scalar(
            text("SELECT kind FROM core.actions WHERE id = :id"), {"id": action_id}
        )
    if kind != "ask_owner":
        store = await load_store(store_id, engine)
        writer = None
        if executor_allowed(store, settings):
            try:
                writer = writer_for(store, engine)
            except Exception as error:  # e.g. no encryption key: the action fails, logged
                log.warning("executor: no writer for store %s (%s)", store_id, type(error).__name__)
        await execute(store_id, action_id, engine, writer, now, settings)
    return await action_summary(engine, store_id, action_id)


# ---- running it ----


async def fail(
    engine: AsyncEngine, store_id: UUID, action_id: UUID, code: str, now: datetime, **details
) -> dict:
    await update_action(engine, store_id, action_id, status="failed", error=code)
    await log_event(engine, store_id, action_id, "failed", now, error=code, **details)
    log.warning("action %s of store %s failed: %s", action_id, store_id, code)
    return await action_summary(engine, store_id, action_id)


async def needs_check(
    engine: AsyncEngine, store_id: UUID, action_id: UUID, code: str, now: datetime, **details
) -> dict:
    """We cannot tell what the store has now: say so, never guess (reconcile settles it)."""
    await update_action(engine, store_id, action_id, status="needs_check", error=code)
    await log_event(engine, store_id, action_id, "needs_check", now, error=code, **details)
    log.warning("action %s of store %s needs a check: %s", action_id, store_id, code)
    return await action_summary(engine, store_id, action_id)


async def probe(writer: StoreWriter, platform_id: str, wanted: dict, old: dict) -> str:
    """After a failed write: does the variant show the value we wanted, the old one, or
    can we not tell? ('wanted' | 'old' | 'unknown')"""
    try:
        got = await writer.read_variant_price(platform_id)
    except Exception:
        return "unknown"
    if same_price(got, wanted):
        return "wanted"
    if same_price(got, old):
        return "old"
    return "unknown"


async def put_prices(
    engine: AsyncEngine,
    store_id: UUID,
    action_id: UUID,
    writer: StoreWriter,
    product: str,
    items: list[tuple[dict, dict]],
    now: datetime,
    event: str = "restored",
) -> bool:
    """Set each variant to `target` (it now shows `current`). A failed call is checked by
    reading the variant back. False if one variant may not have the target."""
    ok = True
    for target, current in items:
        values = {k: target[k] for k in ("platform_id", "price", "compare_at_price")}
        try:
            await writer.set_variant_price(
                product,
                target["platform_id"],
                Decimal(target["price"]),
                money_value(target["compare_at_price"]),
            )
        except Exception as error:
            if await probe(writer, target["platform_id"], target, current) == "wanted":
                await log_event(engine, store_id, action_id, event, now, confirmed=True, **values)
                continue
            ok = False
            await log_event(
                engine,
                store_id,
                action_id,
                f"{event}_failed",
                now,
                platform_id=target["platform_id"],
                error=type(error).__name__,
            )
            continue
        await log_event(engine, store_id, action_id, event, now, **values)
    return ok


async def execute(
    store_id: UUID,
    action_id: UUID,
    engine: AsyncEngine,
    writer: StoreWriter | None,
    now: datetime,
    settings: Settings | None = None,
) -> dict:
    """Run a 'planned' action of an approved decision once. Returns the action.

    ActionRefused if the decision is not approved or the action is not 'planned'
    (already run). Every other problem ends as 'failed' or 'needs_check' with a code.
    """
    claimed = await claim(
        engine, store_id, action_id, "execute", "status = 'running'", "a.status = 'planned'"
    )
    store = await load_store(store_id, engine)
    if not executor_allowed(store, settings):
        return await fail(engine, store_id, action_id, "executor_disabled", now)
    if writer is None:
        return await fail(engine, store_id, action_id, "platform_unavailable", now)
    if claimed["kind"] == "bundle":
        return await run_bundle(engine, store, action_id, writer, claimed["planned"], now)
    return await run_price(engine, store, action_id, writer, claimed["planned"], now)


async def run_price(
    engine: AsyncEngine,
    store: StoreRow,
    action_id: UUID,
    writer: StoreWriter,
    planned: dict[str, Any],
    now: datetime,
) -> dict:
    store_id = store.id
    product = planned["product_platform_id"]
    expected = Decimal(planned["expected_price"])
    target = {"price": planned["price"], "compare_at_price": planned["compare_at_price"]}
    price, compare_at = Decimal(target["price"]), money_value(target["compare_at_price"])

    # 1. Snapshot: the platform's own values now (not our copy). Nothing written yet.
    before = []
    for v in planned["variants"]:
        pid = v["platform_id"]
        try:
            now_price = await writer.read_variant_price(pid)
        except Exception as error:
            return await fail(
                engine,
                store_id,
                action_id,
                "read_failed",
                now,
                platform_id=pid,
                cause=type(error).__name__,
            )
        if now_price is None:
            return await fail(engine, store_id, action_id, "variant_missing", now, platform_id=pid)
        if now_price.currency is not None and now_price.currency != store.currency:
            # Our numbers are in the store's currency; never put them on another one.
            return await fail(
                engine,
                store_id,
                action_id,
                "currency_mismatch",
                now,
                platform_id=pid,
                currency=now_price.currency,
            )
        if now_price.price != expected:
            # The price is no longer the one the decision was computed on: no guessing.
            return await fail(
                engine,
                store_id,
                action_id,
                "price_changed",
                now,
                platform_id=pid,
                **price_json(now_price),
            )
        before.append({**v, **price_json(now_price)})
    snapshot = {"currency": store.currency, "variants": before}
    await update_action(engine, store_id, action_id, before=snapshot)
    await log_event(engine, store_id, action_id, "snapshot", now, **snapshot)

    # 2. Write, one variant at a time. A failed call may still have been applied: read
    # the variant back to know. Then put back the ones changed (or say we cannot tell).
    changed: list[dict] = []
    for saved in before:
        pid = saved["platform_id"]
        try:
            await writer.set_variant_price(product, pid, price, compare_at)
        except Exception as error:
            await log_event(
                engine,
                store_id,
                action_id,
                "write_failed",
                now,
                platform_id=pid,
                error=type(error).__name__,
            )
            state = await probe(writer, pid, target, saved)
            if state == "wanted":  # it was written after all: carry on
                changed.append(saved)
                await log_event(
                    engine,
                    store_id,
                    action_id,
                    "write",
                    now,
                    platform_id=pid,
                    confirmed=True,
                    **target,
                )
                continue
            if state == "unknown":
                return await needs_check(
                    engine, store_id, action_id, "unclear_write", now, platform_id=pid
                )
            items = [(c, {**c, **target}) for c in changed]
            if not await put_prices(engine, store_id, action_id, writer, product, items, now):
                return await needs_check(engine, store_id, action_id, "restore_failed", now)
            return await fail(engine, store_id, action_id, "write_failed", now)
        changed.append(saved)
        await log_event(engine, store_id, action_id, "write", now, platform_id=pid, **target)

    # 3. Read back: the store must now have exactly what we set.
    after = []
    for saved in before:
        try:
            got = await writer.read_variant_price(saved["platform_id"])
        except Exception:
            got = None
        if not same_price(got, target):
            await log_event(
                engine,
                store_id,
                action_id,
                "read_back_mismatch",
                now,
                platform_id=saved["platform_id"],
            )
            items = [(c, {**c, **target}) for c in changed]
            if not await put_prices(engine, store_id, action_id, writer, product, items, now):
                return await needs_check(engine, store_id, action_id, "restore_failed", now)
            return await fail(engine, store_id, action_id, "read_back_mismatch", now)
        after.append({**{k: saved[k] for k in ("variant_id", "platform_id")}, **price_json(got)})
    await log_event(engine, store_id, action_id, "read_back", now, variants=after)

    await save_local_prices(engine, store_id, after, now)
    await update_action(
        engine,
        store_id,
        action_id,
        status="done",
        done_at=now,
        after={"currency": store.currency, "variants": after},
    )
    await log_event(engine, store_id, action_id, "done", now)
    return await action_summary(engine, store_id, action_id)


class BundleMismatch(Exception):
    """The bundle in the store is not what we just made."""


async def remove_bundle(
    engine: AsyncEngine,
    store_id: UUID,
    action_id: UUID,
    writer: StoreWriter,
    ref: BundleRef,
    now: datetime,
) -> bool:
    """Delete a bundle we made. True when it is gone (also when the delete call failed
    but the product no longer exists); False when it may still be in the store."""
    try:
        await writer.delete_bundle(ref)
    except Exception as error:
        await log_event(
            engine, store_id, action_id, "delete_failed", now, error=type(error).__name__
        )
        try:
            gone = await writer.read_bundle(ref) is None
        except Exception:
            gone = False
        if not gone:
            return False
    await log_event(engine, store_id, action_id, "restored", now, product_ref=ref.product_ref)
    return True


async def run_bundle(
    engine: AsyncEngine,
    store: StoreRow,
    action_id: UUID,
    writer: StoreWriter,
    planned: dict[str, Any],
    now: datetime,
) -> dict:
    """Create as a DRAFT -> save its id -> price -> publish -> read back.

    The id is saved in its own transaction before any other call, so a bundle we made is
    always on record. Any failure after that deletes it again; if even the delete fails,
    the action is 'failed' with error cleanup_failed and the id kept, so the owner sees
    exactly which product to remove.
    """
    store_id = store.id
    price = Decimal(planned["price"])
    snapshot = {"bundle": None, "currency": store.currency}  # nothing existed before
    await update_action(engine, store_id, action_id, before=snapshot)
    await log_event(engine, store_id, action_id, "snapshot", now, **snapshot)
    try:
        ref = await writer.create_bundle(
            planned["title"], planned["product_platform_ids"], planned["product_titles"]
        )
    except Exception as error:
        await log_event(
            engine, store_id, action_id, "write_failed", now, error=type(error).__name__
        )
        return await fail(engine, store_id, action_id, "write_failed", now)
    await update_action(engine, store_id, action_id, platform_ref=ref.product_ref)
    await log_event(
        engine,
        store_id,
        action_id,
        "bundle_created",
        now,
        product_ref=ref.product_ref,
        variant_ref=ref.variant_ref,
        status="DRAFT",
    )
    wanted = {"title": planned["title"], "status": "ACTIVE", "prices": [money_text(price)]}
    try:
        await writer.set_bundle_price(ref, price)
        await log_event(engine, store_id, action_id, "write", now, price=money_text(price))
        await writer.publish_bundle(ref)
        await log_event(engine, store_id, action_id, "published", now)
        got = await writer.read_bundle(ref)
        if not same_bundle(got, wanted):
            raise BundleMismatch
    except Exception as error:
        code = "read_back_mismatch" if isinstance(error, BundleMismatch) else "write_failed"
        await log_event(engine, store_id, action_id, code, now, error=type(error).__name__)
        if not await remove_bundle(engine, store_id, action_id, writer, ref, now):
            await log_event(
                engine, store_id, action_id, "cleanup_failed", now, product_ref=ref.product_ref
            )
            return await fail(engine, store_id, action_id, "cleanup_failed", now)
        return await fail(engine, store_id, action_id, code, now)
    after = {
        "product_ref": ref.product_ref,
        "variant_ref": ref.variant_ref,
        "currency": store.currency,
        **bundle_json(got),
    }
    await update_action(engine, store_id, action_id, status="done", done_at=now, after=after)
    await log_event(engine, store_id, action_id, "done", now)
    return await action_summary(engine, store_id, action_id)


# ---- undo ----


async def undo(
    store_id: UUID,
    action_id: UUID,
    account_id: UUID,
    engine: AsyncEngine,
    writer: StoreWriter | None,
    now: datetime,
    settings: Settings | None = None,
) -> dict:
    """Put the snapshot back exactly, only if the store still has exactly `after`.

    ActionRefused: changed_since / currency_changed (nothing written), action_not_done
    (e.g. already undone), action_not_undoable (ask_owner), decision_not_approved,
    executor_disabled, undo_failed (a write was refused; what was put back is set to
    `after` again), needs_check (we cannot tell what the store has: reconcile).
    """
    claimed = await claim(
        engine,
        store_id,
        action_id,
        "undo",
        "status = 'running'",
        "a.status = 'done' AND a.kind IN ('price_change', 'discount', 'bundle')",
    )

    async def back_to_done(code: str, status: int = 409, **details) -> ActionRefused:
        await update_action(engine, store_id, action_id, status="done")
        await log_event(engine, store_id, action_id, "undo_refused", now, error=code, **details)
        return ActionRefused(code, status)

    async def unclear(code: str, **details) -> ActionRefused:
        await needs_check(engine, store_id, action_id, code, now, **details)
        return ActionRefused("needs_check", 502)

    store = await load_store(store_id, engine)
    if not executor_allowed(store, settings):
        raise await back_to_done("executor_disabled", 403)
    if writer is None:
        raise await back_to_done("platform_unavailable", 503)
    after = claimed["after"]
    if after.get("currency", store.currency) != store.currency:
        raise await back_to_done("currency_changed")

    if claimed["kind"] == "bundle":
        ref = BundleRef(after["product_ref"], after["variant_ref"])
        try:
            got = await writer.read_bundle(ref)
        except Exception:
            raise await back_to_done("read_failed", 502) from None
        if not same_bundle(got, after):
            # Renamed, re-priced, unpublished, a variant added ... by someone: keep it.
            current = bundle_json(got) if got else {"gone": True}
            raise await back_to_done("changed_since", **current)
        await log_event(engine, store_id, action_id, "undo_check", now)
        try:
            await writer.delete_bundle(ref)
        except Exception as error:
            await log_event(
                engine, store_id, action_id, "undo_write_failed", now, error=type(error).__name__
            )
            try:
                still_there = await writer.read_bundle(ref) is not None
            except Exception:
                raise await unclear("unclear_undo") from None
            if still_there:
                raise await back_to_done("undo_failed", 502) from None
        await log_event(engine, store_id, action_id, "undo_write", now, product_ref=ref.product_ref)
    else:
        product = claimed["planned"]["product_platform_id"]
        after_of = {a["platform_id"]: a for a in after["variants"]}
        # 1. Check: every variant still has exactly what we set, in the same currency.
        for saved in after["variants"]:
            try:
                got = await writer.read_variant_price(saved["platform_id"])
            except Exception:
                raise await back_to_done("read_failed", 502) from None
            if got is not None and got.currency is not None and got.currency != store.currency:
                raise await back_to_done("currency_changed", platform_id=saved["platform_id"])
            if not same_price(got, saved):
                current = price_json(got) if got else {"price": None, "compare_at_price": None}
                raise await back_to_done(
                    "changed_since", platform_id=saved["platform_id"], **current
                )
        await log_event(engine, store_id, action_id, "undo_check", now)
        # 2. Write the snapshot back. A failed call is read back: already the old value =
        # done; still ours = refused (the ones put back are set to `after` again).
        restored: list[dict] = []
        for saved in claimed["before"]["variants"]:
            pid = saved["platform_id"]
            try:
                await writer.set_variant_price(
                    product, pid, Decimal(saved["price"]), money_value(saved["compare_at_price"])
                )
            except Exception as error:
                await log_event(
                    engine,
                    store_id,
                    action_id,
                    "undo_write_failed",
                    now,
                    platform_id=pid,
                    error=type(error).__name__,
                )
                state = await probe(writer, pid, saved, after_of[pid])
                if state == "wanted":
                    restored.append(saved)
                    await log_event(
                        engine, store_id, action_id, "undo_write", now, confirmed=True, **saved
                    )
                    continue
                if state == "unknown":
                    raise await unclear("unclear_undo", platform_id=pid) from None
                items = [(after_of[r["platform_id"]], r) for r in restored]
                if not await put_prices(
                    engine, store_id, action_id, writer, product, items, now, event="redone"
                ):
                    raise await unclear("undo_incomplete") from None
                raise await back_to_done("undo_failed", 502) from None
            restored.append(saved)
            await log_event(engine, store_id, action_id, "undo_write", now, **saved)
        await save_local_prices(engine, store_id, claimed["before"]["variants"], now)

    return await finish_undo(engine, store_id, action_id, account_id, now)


async def finish_undo(
    engine: AsyncEngine, store_id: UUID, action_id: UUID, account_id: UUID, now: datetime
) -> dict:
    await update_action(
        engine,
        store_id,
        action_id,
        also=lambda conn: record_action_event(conn, account_id, action_id, "action_undone"),
        status="undone",
        error=None,
        undone_at=now,
        undone_by=account_id,
    )
    await log_event(engine, store_id, action_id, "undone", now)
    return await action_summary(engine, store_id, action_id)


# ---- reconcile: settle a needs_check (or stuck) action by reading the store ----


async def reconcile(
    store_id: UUID,
    action_id: UUID,
    account_id: UUID,
    engine: AsyncEngine,
    writer: StoreWriter | None,
    now: datetime,
    settings: Settings | None = None,
) -> dict:
    """Read the store again and move the action to what the store really shows.

    Prices, compared with `before` / `after` (or the planned target when `after` was
    never saved):
      every variant as we set it  -> 'done'
      every variant as before     -> 'undone' (if it was being undone) else 'failed'
      some of each                -> finish what was started safely: an undo is finished
                                     ('undone'), a change is rolled back ('failed')
      anything else               -> stays 'needs_check', 409 changed_since (the owner
                                     looks in the store; we never overwrite their change)
    A bundle: gone -> 'undone' / 'failed'; as we left it -> 'done'; half made (no
    `after`) -> deleted, 'failed'; changed by someone -> stays, 409 changed_since.
    Store unreadable -> stays 'needs_check', 502 read_failed.
    """
    claimed = await claim(
        engine,
        store_id,
        action_id,
        "reconcile",
        "status = 'running'",
        f"a.kind <> 'ask_owner' AND (a.status = 'needs_check' OR ({STALE}))",
    )

    async def stay(code: str, status: int) -> ActionRefused:
        await update_action(engine, store_id, action_id, status="needs_check", error=code)
        await log_event(engine, store_id, action_id, "reconcile_failed", now, error=code)
        return ActionRefused(code, status)

    async def settled(status: str, **values) -> dict:
        await update_action(engine, store_id, action_id, status=status, error=None, **values)
        await log_event(engine, store_id, action_id, "reconciled", now, result=status)
        return await action_summary(engine, store_id, action_id)

    store = await load_store(store_id, engine)
    if not executor_allowed(store, settings):
        raise await stay("executor_disabled", 403)
    if writer is None:
        raise await stay("platform_unavailable", 503)
    undoing = claimed["done_at"] is not None  # done once: this was an undo
    await log_event(engine, store_id, action_id, "reconcile_check", now)

    if claimed["kind"] == "bundle":
        return await reconcile_bundle(
            engine, store_id, action_id, account_id, writer, claimed, undoing, now, stay, settled
        )

    before = claimed["before"]
    if before is None:
        # The snapshot is saved before the first write: nothing was written.
        return await fail(engine, store_id, action_id, "interrupted", now)
    planned = claimed["planned"]
    target = {"price": planned["price"], "compare_at_price": planned["compare_at_price"]}
    saved_after = {a["platform_id"]: a for a in (claimed["after"] or {}).get("variants", [])}
    product = planned["product_platform_id"]

    states, now_prices = [], []
    for b in before["variants"]:
        ours = saved_after.get(b["platform_id"], {**b, **target})
        try:
            got = await writer.read_variant_price(b["platform_id"])
        except Exception:
            got = None
        if got is None:
            raise await stay("read_failed", 502)
        if same_price(got, ours):
            states.append("after")
        elif same_price(got, b):
            states.append("before")
        else:
            raise await stay("changed_since", 409)
        now_prices.append(
            {"variant_id": b["variant_id"], "platform_id": b["platform_id"], **price_json(got)}
        )

    if all(s == "after" for s in states):
        await save_local_prices(engine, store_id, now_prices, now)
        values = {"after": {"currency": store.currency, "variants": now_prices}}
        return await settled("done", done_at=claimed["done_at"] or now, **values)
    # The ones still at our value go back to `before` (finishing an undo, or rolling back).
    items = [
        (b, saved_after.get(b["platform_id"], {**b, **target}))
        for b, s in zip(before["variants"], states, strict=True)
        if s == "after"
    ]
    if undoing:
        if not await put_prices(engine, store_id, action_id, writer, product, items, now):
            raise await stay("undo_incomplete", 502)
        await save_local_prices(engine, store_id, before["variants"], now)
        await log_event(engine, store_id, action_id, "reconciled", now, result="undone")
        return await finish_undo(engine, store_id, action_id, account_id, now)
    # A change that never finished: roll back the ones that were changed.
    if not await put_prices(engine, store_id, action_id, writer, product, items, now):
        raise await stay("restore_failed", 502)
    return await fail(engine, store_id, action_id, "interrupted", now)


async def reconcile_bundle(
    engine, store_id, action_id, account_id, writer, claimed, undoing, now, stay, settled
) -> dict:
    if claimed["platform_ref"] is None:
        # No id saved: the create call never answered (see the report's weak points).
        return await fail(engine, store_id, action_id, "interrupted", now)
    after = claimed["after"]
    ref = BundleRef(claimed["platform_ref"], (after or {}).get("variant_ref", ""))
    try:
        got = await writer.read_bundle(ref)
    except Exception:
        raise await stay("read_failed", 502) from None
    if got is None:
        if undoing:
            await log_event(engine, store_id, action_id, "reconciled", now, result="undone")
            return await finish_undo(engine, store_id, action_id, account_id, now)
        return await fail(engine, store_id, action_id, "interrupted", now)
    if after is not None and same_bundle(got, after):
        return await settled("done")
    if after is None:  # made, never finished: take it out of the store again
        if not await remove_bundle(engine, store_id, action_id, writer, ref, now):
            await log_event(
                engine, store_id, action_id, "cleanup_failed", now, product_ref=ref.product_ref
            )
            return await fail(engine, store_id, action_id, "cleanup_failed", now)
        return await fail(engine, store_id, action_id, "interrupted", now)
    raise await stay("changed_since", 409)


# ---- ask the owner ----


async def mark_done(
    store_id: UUID, action_id: UUID, account_id: UUID, engine: AsyncEngine, now: datetime
) -> dict:
    """The owner did it themselves ("I did it"): who and when are recorded. No undo."""
    await claim(
        engine,
        store_id,
        action_id,
        "done",
        "status = 'owner_done', done_at = :now, done_by = :account",
        "a.kind = 'ask_owner' AND a.status = 'waiting_owner'",
        {"now": now, "account": account_id},
        also=lambda conn: record_action_event(conn, account_id, action_id, "action_owner_done"),
    )
    await log_event(engine, store_id, action_id, "owner_done", now)
    return await action_summary(engine, store_id, action_id)
