"""The stored ad results of a period, per campaign, for the Promote screen."""

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.money.vat import money


async def load_ad_spend(conn: AsyncConnection, first: date, last: date) -> dict | None:
    """All the store's campaigns in [first, last] (not only one product's: an ad
    platform does not know our products). None if there is nothing to show. Call it
    inside store_session(store_id): Row-Level Security shows only that store's rows."""
    rows = (
        await conn.execute(
            text(
                "SELECT campaign_id, max(campaign_name) AS campaign_name, sum(spend) AS spend,"
                " sum(impressions) AS impressions, sum(clicks) AS clicks,"
                " sum(results) AS results, bool_or(is_fake) AS is_fake"
                " FROM core.ad_campaign_stats WHERE day >= :first AND day <= :last"
                " GROUP BY campaign_id ORDER BY campaign_id"
            ),
            {"first": first, "last": last},
        )
    ).all()
    if not rows:
        return None
    days_with_data = await conn.scalar(
        text(
            "SELECT count(DISTINCT day) FROM core.ad_campaign_stats"
            " WHERE day >= :first AND day <= :last"
        ),
        {"first": first, "last": last},
    )
    return {
        "is_fake": any(r.is_fake for r in rows),
        "days": (last - first).days + 1,
        "days_with_data": days_with_data,
        "campaigns": [
            {
                "campaign_id": r.campaign_id,
                "campaign_name": r.campaign_name,
                "spend": str(money(r.spend)),
                "impressions": int(r.impressions),
                "clicks": int(r.clicks),
                "results": int(r.results),
                "is_fake": r.is_fake,
            }
            for r in rows
        ],
    }
