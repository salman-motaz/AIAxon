"""The delivery cost setting (M-2.4), on the Costs screen.

GET /stores/{store_id}/shipping-cost   the current value and its history
PUT /stores/{store_id}/shipping-cost   save a new value: {"cost": "25.00"}

Like purchase costs (app/costs/routes.py): money goes out and comes in as decimal
strings, never JSON numbers; a bad value is refused with an error code the website
translates ({"detail": {"errors": [{"code": "negative"}]}}), the same shape as typed
costs. PUT answers like GET, with the new value in it.

Store data is read only inside store_session(store_id) (Row-Level Security), after
member_store_or_404 checked that the logged-in account is a member.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostError, cost_text, parse_cost
from app.costs.shipping import set_shipping_cost, shipping_cost_history
from app.db import store_session
from app.stats.routes import Now, utc_text
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["costs"])


async def shipping_cost_answer(conn: AsyncConnection) -> dict:
    store = (
        (await conn.execute(text("SELECT currency, timezone FROM core.stores"))).mappings().one()
    )
    history = await shipping_cost_history(conn)
    current = next((row for row in history if row.valid_to is None), None)
    return {
        "currency": store["currency"],
        "timezone": store["timezone"],  # the screen shows dates in the store's time zone
        # None = not entered: shipping is left out of the contribution margin (never 0).
        "cost": None if current is None else cost_text(current.cost),
        "since": None if current is None else utc_text(current.valid_from),  # None = start
        "history": [
            {
                "cost": cost_text(row.cost),
                "valid_from": utc_text(row.valid_from),
                "valid_to": utc_text(row.valid_to),
                "entered_at": utc_text(row.created_at),
            }
            for row in history
        ],
    }


@router.get("/stores/{store_id}/shipping-cost")
async def get_shipping_cost(store_id: UUID, account_id: Account, engine: Engine) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        return await shipping_cost_answer(conn)


class ShippingCostIn(BaseModel):
    # Text only: a JSON number (25.5) is refused with 422. A real cost is short.
    cost: StrictStr = Field(max_length=32)


@router.put("/stores/{store_id}/shipping-cost")
async def put_shipping_cost(
    store_id: UUID, body: ShippingCostIn, account_id: Account, engine: Engine, now: Now
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    try:
        cost = parse_cost(body.cost)  # same rules as a purchase cost: >= 0, 2 decimals
    except CostError as error:
        raise HTTPException(422, {"errors": [{"code": error.code}]}) from None
    async with store_session(store_id, engine) as conn:
        await set_shipping_cost(conn, store_id, cost, account_id, now)
        return await shipping_cost_answer(conn)
