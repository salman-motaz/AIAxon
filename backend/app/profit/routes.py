"""The profit screen (M-2.2): profit per product, with loss and thin-margin flags.

GET /stores/{store_id}/profit?days=30

The period is the same as on the statistics screen (app/stats/routes.py): the last
N full days in the store's time zone, test orders left out.

Every number is computed by code: app/profit/profit.py (the M-2.1 engine) gives
each line's revenue, cost and profit, and app/profit/summary.py adds them up per
product and sets the flags (both pure, tested by hand). app/profit/load.py loads the
rows and runs both (shared with the profit decisions job, M-2.3); this file only
formats the answer (app/profit/text.py). Each number comes with its source: the costs' sources
('store' / 'manual' / 'csv' / 'invoice') per product, and the VAT rates of the period.

Profit here = price paid without VAT, after discounts − purchase cost. Returns,
shipping and fees are NOT in it. Beside it, each product and the totals have a
"contribution" (full contribution margin, M-2.4, app/profit/contribution.py):

  amount = revenue − cost − returns + restocked_cost + shipping − payment_fees

"returns" and "payment_fees" are positive amounts that are subtracted; "shipping" is
the net shipping share (charged − delivery cost) and may be negative. "missing" lists
what is NOT in the amount: "cost" / "restock" / "refunds" (then amount is null:
no cost, restock not known, or money refunded that no returned line or refunded
shipping explains), "shipping_cost" / "payment_fees" (that part is left out, not
guessed; refunded shipping also leaves the order's shipping out). Returns count in the period of
the sale. "shipping_cost" (top level) is the owner's current delivery cost.

Money goes out as decimal strings rounded to 0.01 ("14.15") and margins as percent
strings with one decimal ("14.3"), never as floats. Rounding is only for showing:
the flags are decided on the exact numbers.

Store data is read only inside store_session(store_id) (Row-Level Security),
after member_store_or_404 checked that the logged-in account is a member.
"""

from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from app.db import store_session
from app.profit.contribution import Contribution
from app.profit.load import load_profit
from app.profit.summary import THIN_MARGIN, rates_in_period
from app.profit.text import margin_text, money_or_none, percent_text
from app.stats.routes import Days, Now, money_text, utc_text
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["profit"])


def contribution_json(contribution: Contribution) -> dict:
    """One product's (or all products') contribution margin, money as 0.01 strings."""
    return {
        "returns": money_or_none(contribution.returns),
        "returned_units": contribution.returned_units,
        "restocked_cost": money_or_none(contribution.restocked_cost),
        "shipping": money_or_none(contribution.shipping),
        "payment_fees": money_or_none(contribution.payment_fees),
        "amount": money_or_none(contribution.amount),
        "margin": margin_text(contribution.margin),
        "missing": list(contribution.missing),
    }


@router.get("/stores/{store_id}/profit")
async def store_profit(
    store_id: UUID,
    account_id: Account,
    engine: Engine,
    now: Now,
    days: Days = Days.month,
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:  # one transaction: one consistent view
        data = await load_profit(conn, now, days)
    first, last, totals = data.first, data.last, data.totals
    zone = ZoneInfo(data.timezone)
    shipping_cost = data.shipping_cost or (None, None)
    all_contribution = data.contribution_totals

    return {
        "currency": data.currency,
        "timezone": data.timezone,
        "from": first.isoformat(),
        "to": last.isoformat(),
        # As on the stats screen: compare moments, the history starts mid-day.
        "complete": data.history_since is not None and data.start >= data.history_since,
        "history_from": None
        if data.history_since is None
        else data.history_since.astimezone(zone).date().isoformat(),
        "synced_at": utc_text(data.synced_at),
        "thin_margin": percent_text(THIN_MARGIN),  # so the screen can say "under 10%"
        # The source of "without VAT": the rates in force in the period.
        "vat": [
            {"valid_from": rate.valid_from.isoformat(), "rate": percent_text(rate.rate)}
            for rate in rates_in_period(first, last, data.rates)
        ],
        # What one delivery costs the owner now (entered on the Costs screen); null = not set.
        "shipping_cost": {
            "cost": money_or_none(shipping_cost[0]),
            "since": utc_text(shipping_cost[1]),  # null = from the start (or not set)
        },
        "totals": {
            "revenue": money_text(totals.revenue),
            "cost": money_or_none(totals.cost),
            "profit": money_or_none(totals.profit),
            "margin": margin_text(totals.margin),
            "flag": totals.flag,
            "products": totals.products,
            "products_without_cost": totals.products_without_cost,
            "products_needing_cost": totals.products_needing_cost,
            "contribution": {
                **contribution_json(all_contribution.sums),
                "orders": all_contribution.orders,
                "orders_without_fees": all_contribution.orders_without_fees,
                "orders_without_shipping": all_contribution.orders_without_shipping,
            },
        },
        "products": [
            {
                "product_id": None if row.product_id is None else str(row.product_id),
                "title": row.title,
                "deleted": row.deleted,
                "units": row.units,
                "revenue": money_text(row.revenue),
                "cost": money_or_none(row.cost),
                "profit": money_or_none(row.profit),
                "margin": margin_text(row.margin),
                "flag": row.flag,
                "units_without_cost": row.units_without_cost,
                "cost_sources": list(row.cost_sources),
                # The variants to ask a cost for: the screen links them to the Costs tab.
                "missing_variants": [str(variant) for variant in row.missing_variants],
                "contribution": contribution_json(data.contributions[row.key]),
            }
            for row in data.rows
        ],
    }
