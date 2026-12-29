"""The Promote screen's API (M-4.1..M-4.3). Stage 0 of intent §11: nothing here talks
to an ad platform, runs an ad or predicts its result.

GET    /stores/{id}/promote/products                  active products, for the forms
POST   /stores/{id}/promote/break-even                {product_id, budget} -> how many
                                                      extra sales pay for the budget
POST   /stores/{id}/promote/ad-text                   {product_id} -> checked ad text
GET    /stores/{id}/promote/ad-periods                the ads the owner marked
POST   /stores/{id}/promote/ad-periods                mark one {product_id, starts_on,
                                                      ends_on, budget?, note_code?}
DELETE /stores/{id}/promote/ad-periods/{period_id}
GET    /stores/{id}/promote/ad-periods/{period_id}/compare   sales before vs during,
                                                      and the ads' spend when
                                                      ADS_PROVIDER is set (S-6.2:
                                                      FAKE, is_fake on every row)

The candidates themselves are the pending promote decisions (GET /stores/{id}/decisions,
type 'promote'); approving one only records "ask the owner" (app/actions/plan.py).

Money comes in and goes out as decimal strings, never JSON numbers. Errors are codes
the website translates (`detail` is a string, e.g. "cost_missing"). Every answer about
the future says can_promise: false, and the screen shows "we cannot promise these
sales" every time (intent §10).

Store data is read only inside store_session(store_id) (Row-Level Security), after
member_store_or_404 checked that the logged-in account is a member. A product id from
another store is simply not found (RLS hides it): 404 product_not_found.
"""

import logging
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import text

from app.ads.load import load_ad_spend
from app.config import Settings, get_settings
from app.costs.costs import CostError, cost_text
from app.db import store_session
from app.llm.base import LLMError, LLMProvider
from app.llm.provider import get_llm
from app.money.vat import money, without_vat
from app.promote.ad_text import AdProduct, AdTextRefused, write_ad_text
from app.promote.break_even import break_even, parse_budget
from app.promote.compare import Side, before_during
from app.promote.load import load_product_days, load_product_prices
from app.promote.pick import unit_profit
from app.reorder.load import store_today
from app.stats.routes import Now, utc_text
from app.stores.routes import Account, Engine, member_store_or_404

log = logging.getLogger("aiaxon.promote")

router = APIRouter(prefix="/stores/{store_id}/promote", tags=["promote"])

# An ad period longer than a year is surely a typo (Claude's call).
MAX_AD_DAYS = 366
# No ad before this day (a typo like 0001-01-01 would break the date arithmetic).
FIRST_AD_DAY = date(2000, 1, 1)
CENT = Decimal("0.01")
NOTE_CODES = Literal["facebook", "instagram", "google", "tiktok", "other"]


def get_ad_llm(settings: Annotated[Settings, Depends(get_settings)]) -> LLMProvider:
    """The LLM for ad texts (a dependency, so tests can replace it)."""
    return get_llm(settings)


AdLLM = Annotated[LLMProvider, Depends(get_ad_llm)]


def budget_or_422(typed: str) -> Decimal:
    try:
        return parse_budget(typed)
    except CostError as error:
        raise HTTPException(422, f"budget_{error.code}") from None


@router.get("/products")
async def promote_products(store_id: UUID, account_id: Account, engine: Engine) -> list[dict]:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        rows = await conn.execute(
            text(
                "SELECT p.id, p.title, coalesce(jsonb_agg(jsonb_build_object("
                " 'variant_id', v.id, 'title', v.title,"
                " 'price', to_char(v.price, 'FM9999999999990.00'))"
                " ORDER BY v.id) FILTER (WHERE v.id IS NOT NULL), '[]') AS variants"
                " FROM core.products p LEFT JOIN core.variants v ON v.product_id = p.id"
                " WHERE p.status = 'ACTIVE' AND p.deleted_at IS NULL"
                " GROUP BY p.id, p.title ORDER BY p.title, p.id"
            )
        )
        # The variants (with their price) feed the break-even's variant picker.
        return [{"product_id": str(r.id), "title": r.title, "variants": r.variants} for r in rows]


# ---- break-even (M-4.2) -------------------------------------------------------------


class BreakEvenIn(BaseModel):
    product_id: UUID
    variant_id: UUID | None = None  # needed when the variants' prices or costs differ
    budget: StrictStr = Field(max_length=32)  # text, like a cost: "100" or "99,50"


@router.post("/break-even")
async def post_break_even(
    store_id: UUID, body: BreakEvenIn, account_id: Account, engine: Engine, now: Now
) -> dict:
    """Profit per unit of ONE variant: its price without VAT (today's rate) minus its
    own cost (today's) - never one size's price with another size's cost (fix round 1).
    Without variant_id the variants must all have the same price and cost, else 409
    choose_variant (the screen then shows a variant picker).

    The profit is rounded DOWN to agorot before the division (40.005 -> 40.00): shown
    digits the owner can check by hand, and never one sale fewer than really needed."""
    await member_store_or_404(account_id, store_id, engine)
    budget = budget_or_422(body.budget)
    async with store_session(store_id, engine) as conn:
        product = await load_product_prices(conn, body.product_id, now)
    if product is None:
        raise HTTPException(404, "product_not_found")
    if body.variant_id is not None:
        if body.variant_id not in product.variant_ids:
            raise HTTPException(404, "variant_not_found")
        index = product.variant_ids.index(body.variant_id)
    elif len(set(zip(product.prices, product.costs, strict=True))) == 1:
        index = 0  # every variant the same: any one of them
    else:
        raise HTTPException(409, "choose_variant")
    price, cost = product.prices[index], product.costs[index]
    if cost is None:
        raise HTTPException(409, "cost_missing")  # no cost -> no guess (intent §7)
    profit = unit_profit(price, cost, product.vat_rate)[0].quantize(CENT, rounding=ROUND_DOWN)
    result = break_even(budget, profit)
    if result is None:
        # Nothing earned per sale: no number of sales pays for an ad (never "infinite").
        raise HTTPException(409, "no_profit_per_unit")
    return {
        "product_id": str(body.product_id),
        "variant_id": str(product.variant_ids[index]),
        "variant_title": product.variant_titles[index],
        "budget": str(money(budget)),
        "price_with_vat": str(money(price)),
        "price_without_vat": str(money(without_vat(price, product.vat_rate))),
        "cost": cost_text(cost),
        "profit_per_unit": str(profit),
        "units_needed": result.units_needed,
        "exact_ratio": str(result.exact_ratio),
        "profit_starts_at_unit": result.profit_starts_at_unit,
        "can_promise": False,
    }


# ---- ad text (M-4.2) ----------------------------------------------------------------


class AdTextIn(BaseModel):
    product_id: UUID


@router.post("/ad-text")
async def post_ad_text(
    store_id: UUID, body: AdTextIn, account_id: Account, engine: Engine, now: Now, llm: AdLLM
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        product = await load_product_prices(conn, body.product_id, now)
    if product is None:
        raise HTTPException(404, "product_not_found")
    price = min(product.prices)
    if price <= 0:
        raise HTTPException(409, "no_price")
    # The store's "was" price only when every variant shows the same one.
    was = set(product.compare_at)
    ad = AdProduct(
        title=product.title,
        price=price,
        compare_at=was.pop() if len(was) == 1 and len(set(product.prices)) == 1 else None,
        prices_differ=len(set(product.prices)) > 1,
    )
    # Outside the store session: an LLM call can take seconds.
    try:
        ad_text = await write_ad_text(llm, ad)
    except AdTextRefused as error:
        log.warning("ad text refused (%s)", error.why)
        raise HTTPException(422, "ad_text_refused") from None
    except LLMError as error:
        log.warning("ad text: LLM failed (%s)", type(error).__name__)  # never the message
        raise HTTPException(502, "llm_failed") from None
    return {
        "product_id": str(body.product_id),
        "text": ad_text,
        "missing": ["photos"],  # no image sync yet: the owner adds his own photos
        "can_promise": False,
    }


# ---- ad periods + before/during (M-4.3) ---------------------------------------------


class AdPeriodIn(BaseModel):
    product_id: UUID
    starts_on: date
    ends_on: date
    budget: StrictStr | None = Field(default=None, max_length=32)
    note_code: NOTE_CODES | None = None


def period_answer(row, today: date) -> dict:
    return {
        "id": str(row.id),
        "product_id": str(row.product_id),
        "product_title": row.title,
        "starts_on": row.starts_on.isoformat(),
        "ends_on": row.ends_on.isoformat(),
        "budget": None if row.budget is None else cost_text(row.budget),
        "note_code": row.note_code,
        "still_running": row.ends_on >= today,
        "created_at": utc_text(row.created_at),
    }


PERIOD_SELECT = (
    "SELECT a.id, a.product_id, p.title, a.starts_on, a.ends_on, a.budget, a.note_code,"
    " a.created_at FROM core.ad_periods a JOIN core.products p ON p.id = a.product_id"
)


@router.get("/ad-periods")
async def list_ad_periods(
    store_id: UUID, account_id: Account, engine: Engine, now: Now
) -> list[dict]:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        today = await store_today(conn, now)
        rows = await conn.execute(
            text(f"{PERIOD_SELECT} ORDER BY a.starts_on DESC, a.created_at DESC")
        )
        return [period_answer(r, today) for r in rows]


@router.post("/ad-periods", status_code=201)
async def create_ad_period(
    store_id: UUID, body: AdPeriodIn, account_id: Account, engine: Engine, now: Now
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    budget = None if body.budget is None else budget_or_422(body.budget)
    if body.ends_on < body.starts_on:
        raise HTTPException(422, "ends_before_starts")
    if body.starts_on < FIRST_AD_DAY:
        raise HTTPException(422, "starts_too_early")
    if (body.ends_on - body.starts_on).days >= MAX_AD_DAYS:
        raise HTTPException(422, "too_long")
    async with store_session(store_id, engine) as conn:
        today = await store_today(conn, now)
        if body.starts_on > today:
            raise HTTPException(422, "starts_in_future")  # mark it when it starts
        found = await conn.scalar(
            text("SELECT 1 FROM core.products WHERE id = :id AND deleted_at IS NULL"),
            {"id": body.product_id},
        )
        if found is None:
            raise HTTPException(404, "product_not_found")
        new_id = await conn.scalar(
            text(
                "INSERT INTO core.ad_periods (store_id, product_id, starts_on, ends_on,"
                " budget, note_code, created_by) VALUES (:store, :product, :starts, :ends,"
                " :budget, :note, :account) RETURNING id"
            ),
            {
                "store": store_id,
                "product": body.product_id,
                "starts": body.starts_on,
                "ends": body.ends_on,
                "budget": budget,
                "note": body.note_code,
                "account": account_id,
            },
        )
        row = (await conn.execute(text(f"{PERIOD_SELECT} WHERE a.id = :id"), {"id": new_id})).one()
        return period_answer(row, today)


@router.delete("/ad-periods/{period_id}", status_code=204)
async def delete_ad_period(
    store_id: UUID, period_id: UUID, account_id: Account, engine: Engine
) -> Response:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        result = await conn.execute(
            text("DELETE FROM core.ad_periods WHERE id = :id"), {"id": period_id}
        )
    if result.rowcount == 0:
        raise HTTPException(404, "ad_period_not_found")
    return Response(status_code=204)


def per_day(value: Decimal | None, places: str = "0.01") -> str | None:
    return None if value is None else str(value.quantize(Decimal(places), ROUND_HALF_UP))


def side_answer(s: Side) -> dict:
    return {
        "first": s.first.isoformat(),
        "last": s.last.isoformat(),
        "days": s.days,
        "usable_days": s.usable_days,
        # Days left out: stock-outs, closed days, days with no data (review focus 4).
        "unusable_days": s.days - s.usable_days,
        "units_per_day": per_day(s.units_per_day),
        "net_sales_per_day": per_day(s.net_sales_per_day),
    }


@router.get("/ad-periods/{period_id}/compare")
async def compare_ad_period(
    store_id: UUID,
    period_id: UUID,
    account_id: Account,
    engine: Engine,
    now: Now,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    """While the ad still runs, "during" stops at yesterday (today is not over)."""
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        today = await store_today(conn, now)
        row = (
            await conn.execute(text(f"{PERIOD_SELECT} WHERE a.id = :id"), {"id": period_id})
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "ad_period_not_found")
        during_end = min(row.ends_on, today - timedelta(days=1))
        count = max((during_end - row.starts_on).days + 1, 0)
        days = await load_product_days(
            conn, row.product_id, row.starts_on - timedelta(days=count), during_end
        )
        # Ads off -> nothing, even if rows were copied while they were on.
        ads = (
            await load_ad_spend(conn, row.starts_on, during_end) if settings.ads_provider else None
        )
    c = before_during(days, row.starts_on, during_end)
    return {
        "ad_period": period_answer(row, today),
        "before": side_answer(c.before),
        "during": side_answer(c.during),
        "difference": {
            "units_per_day": per_day(c.units_difference),
            "units_percent": per_day(c.units_percent, "0.1"),
            "net_sales_per_day": per_day(c.net_sales_difference),
            "net_sales_percent": per_day(c.net_sales_percent, "0.1"),
        },
        "ads": ads,
        "can_promise": False,
    }
