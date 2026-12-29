"""The Settings screen's API (S-3.1).

GET /stores/{store_id}/settings   the store's settings (the defaults until saved)
PUT /stores/{store_id}/settings   save all of them; answers like GET

Percents go in and out as decimal strings ("12.5"), never JSON numbers. A value out of
range is refused with 422 and the code "invalid_<field>", which the website translates.
The ranges are Claude's calls; the upper limits on days keep typos ("700") harmless.
"""

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr

from app.costs.costs import NUMBER, normalize_cost
from app.db import store_session
from app.settings.store_settings import StoreSettings, load_settings, save_settings
from app.stats.routes import Now
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["settings"])

# field -> (lowest, highest), both allowed.
DAY_RANGES = {
    "default_lead_time_days": (1, 365),
    "cover_target_days": (1, 365),
    "dead_stock_days": (1, 3650),
}
PERCENT_RANGES = {
    "min_margin_percent": (Decimal(0), Decimal(90)),
    "max_discount_percent": (Decimal(1), Decimal(90)),
}


class SettingsIn(BaseModel):
    default_lead_time_days: StrictInt
    cover_target_days: StrictInt
    min_margin_percent: StrictStr
    dead_stock_days: StrictInt
    max_discount_percent: StrictStr
    alerts_enabled: StrictBool


def parse_percent(typed: str) -> Decimal | None:
    """ "12,5" -> Decimal("12.5"); None if it is not a number with at most 2 decimals."""
    typed = normalize_cost(typed)  # local digits and "," as the point, like a cost
    match = NUMBER.fullmatch(typed)
    if not match or len(typed) > 6 or len(match.group(1) or "") > 3:  # ".dd"
        return None
    return Decimal(typed)


def checked(body: SettingsIn) -> StoreSettings:
    values = body.model_dump()
    for name, (lowest, highest) in DAY_RANGES.items():
        if not lowest <= values[name] <= highest:
            raise HTTPException(422, f"invalid_{name}")
    for name, (lowest, highest) in PERCENT_RANGES.items():
        number = parse_percent(values[name])
        if number is None or not lowest <= number <= highest:
            raise HTTPException(422, f"invalid_{name}")
        values[name] = number
    return StoreSettings(**values)


def answer(settings: StoreSettings) -> dict:
    values = {name: getattr(settings, name) for name in SettingsIn.model_fields}
    for name in PERCENT_RANGES:
        values[name] = f"{values[name].normalize():f}"  # 15.00 -> "15", 90 -> "90"
    return values


@router.get("/stores/{store_id}/settings")
async def get_store_settings(store_id: UUID, account_id: Account, engine: Engine) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        return answer(await load_settings(conn))


@router.put("/stores/{store_id}/settings")
async def put_store_settings(
    store_id: UUID, body: SettingsIn, account_id: Account, engine: Engine, now: Now
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    settings = checked(body)
    async with store_session(store_id, engine) as conn:
        await save_settings(conn, store_id, settings, account_id, now)
        return answer(await load_settings(conn))
