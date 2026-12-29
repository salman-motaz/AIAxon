"""Read the season tags (inside a store session: Row-Level Security).

Only a season the OWNER confirmed is "known" (phase-3 review C-1). An LLM suggestion
may be wrong (a heater called "all_year", a title written to steer the model), so:
  - reorder (app/reorder/decisions.py): a suggested seasonal tag still applies the
    season guard (it can only make an order smaller), but every unconfirmed product is
    marked season_unknown, low confidence, and capped to a short cover;
  - dead stock and promote use the confirmed season only: an unconfirmed tag never
    hides a product from dead stock, and never lets one be promoted.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.seasons.learn import LearnedSeason


@dataclass(frozen=True)
class SeasonTag:
    season: str  # the confirmed season, or the LLM's suggestion
    confirmed: bool  # status 'confirmed': the owner said so


async def load_season_tags(conn: AsyncConnection) -> dict[UUID, SeasonTag]:
    """product id -> its tag, confirmed or only suggested. No row -> not in the dict."""
    # season NULL = the LLM was asked and could not answer (0018): no tag.
    rows = await conn.execute(
        text("SELECT product_id, season, status FROM core.product_seasons WHERE season IS NOT NULL")
    )
    return {row.product_id: SeasonTag(row.season, row.status == "confirmed") for row in rows}


async def load_confirmed_seasons(conn: AsyncConnection) -> dict[UUID, str]:
    """product id -> the season the owner confirmed (suggestions left out)."""
    return {
        product: tag.season
        for product, tag in (await load_season_tags(conn)).items()
        if tag.confirmed
    }


async def load_product_seasons(conn: AsyncConnection) -> dict[UUID, str]:
    """product id -> season, confirmed or suggested (`season` holds whichever the row
    is in). For the Seasons screen's needs only: decisions use the two above."""
    rows = await conn.execute(
        text("SELECT product_id, season FROM core.product_seasons WHERE season IS NOT NULL")
    )
    return {row.product_id: row.season for row in rows}


async def load_learned_seasons(conn: AsyncConnection) -> dict[UUID, LearnedSeason]:
    """product id -> the store's own season (mart.store_seasons, S-5.2). No row: none."""
    rows = await conn.execute(
        text(
            "SELECT product_id, season_start_month, season_end_month, uplift,"
            " months_of_history FROM mart.store_seasons"
        )
    )
    return {
        row.product_id: LearnedSeason(
            row.season_start_month, row.season_end_month, row.uplift, row.months_of_history
        )
        for row in rows
    }
