"""Which product is worth promoting, and why (M-4.1, intent §6 type 4).

Pure code: no database, network or clock. The input is app/promote/load.py's data.
"Don't promote a product that is about to run out or has a tiny margin; do promote one
with good margin and plenty of stock" (intent §6), from numbers we know: margin, stock,
trend, season.

A product is a candidate only when ALL of these hold (why_not() names the first that
fails, so a test or a log can say why):

  no_cost           a purchase cost for every variant (intent §7: no cost, no guess)
  low_margin        margin >= max(the owner's minimum margin, 20%) (Claude's call:
                    an ad costs money, so a product needs room above the minimum)
  cover_unknown     stock and forecast known, and a forecast above 0
  about_to_run_out  days_of_cover >= 30: plenty of stock; an ad must never sell out
                    the shelf (more sales of a product about to run out = lost sales)
  falling           the trend is not falling (per variant, summed: product_trend;
                    unknown is fine, and the explanation never claims "not falling")
  season_unknown    a season the OWNER confirmed (all_year included): an untagged
                    umbrella, or one the LLM only guessed, must not be promoted in
                    summer (phase-3 review C-1)
  out_of_season     in its season today (all_year always is)
  season_ending     its season does not end within 28 days (Claude's call: no ad for
                    gloves 6 days before the end of winter; the forecast horizon)
  dead_stock        not dead stock (that is type 3's discount or bundle)

Rank: profit_per_unit x min(stock, units forecast for 28 days), the profit the shelf
can really bring at the expected pace; the top 3 (ties: by product id, so the order
never changes between runs).

Numbers of a decision: profit_per_unit, margin, units_in_stock, days_of_cover,
units_sold_30d. Profit and margin are the lowest over the variants, each variant with
its own price and cost (fix round 1), so "at least this profit" holds for every
variant: the price without VAT at today's rate minus today's cost
(app/profit/profit.py's rule).

Confidence (Claude's call): never high, an ad's result is unknown; medium with a known
trend (flat or rising), low when the trend is unknown (too little history).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from uuid import UUID

from app.deadstock.detect import DeadStockInput, is_dead
from app.decisions.found import FoundDecision, allowed_numbers, explanation_prompt
from app.money.vat import money, without_vat
from app.profit.decisions import DecisionNumber
from app.promote.load import PromoteData, PromoteProduct, VariantSales
from app.reorder.cover import days_of_cover
from app.reorder.trend import (
    FALLING_RATIO,
    MIN_PREVIOUS_UNITS,
    RISING_RATIO,
    WINDOW_DAYS,
)
from app.seasons.calendar import in_season, season_end_after
from app.settings.store_settings import StoreSettings

MIN_PROMOTE_MARGIN = Decimal("20")  # percent
MIN_COVER_DAYS = Decimal("30")
SEASON_LEFT_DAYS = 28
FORECAST_DAYS = 28
TOP = 3


@dataclass(frozen=True)
class PromoteRow:
    product_id: UUID
    profit_per_unit: Decimal | None  # None: no cost
    margin_percent: Decimal | None  # exact, "25" = 25%; None: no cost or no price
    stock: int | None
    daily_rate: Decimal | None
    days_of_cover: Decimal | None
    trend: str  # 'rising' | 'falling' | 'flat' | 'unknown'
    season: str | None
    in_season: bool
    days_to_season_end: int | None  # None: never ends (all_year) or unknown
    is_dead: bool
    units_sold_30d: int
    usable_days: int


def unit_profit(price: Decimal, cost: Decimal, vat_rate: Decimal) -> tuple[Decimal, Decimal | None]:
    """(profit per unit, margin percent) at a price incl. VAT: 117.00, cost 60, 18% ->
    99.15 - 60 = 39.15, 39.15 / 99.15 = 39.49%. No price -> no margin."""
    net = without_vat(price, vat_rate)
    profit = net - cost
    return profit, (profit / net * 100 if net > 0 else None)


def worst_variant_profit(
    p: PromoteProduct, vat_rate: Decimal
) -> tuple[Decimal | None, Decimal | None]:
    """(the lowest profit per unit, the lowest margin) over the variants, each from its
    OWN price and cost (fix round 1: never one size's price with another's cost), so
    "at least X a unit, at least Y%" holds for every variant. Any variant without a
    cost -> (None, None): no cost, no guess."""
    if not p.costs or any(cost is None for cost in p.costs):
        return None, None
    pairs = [
        unit_profit(price, cost, vat_rate) for price, cost in zip(p.prices, p.costs, strict=True)
    ]
    margins = [margin for _, margin in pairs]
    return min(profit for profit, _ in pairs), (None if None in margins else min(margins))


def is_sold_out_for_good(v: VariantSales) -> bool:
    """No stock now and no sale in the last 28 days: a size the store no longer sells.
    Its days say nothing about demand, so it is left out of the product's trend."""
    return v.stock is not None and v.stock <= 0 and sum(v.units[-WINDOW_DAYS:]) == 0


def _rate(units: Sequence[int], usable: Sequence[bool]) -> tuple[Decimal | None, int]:
    days = [u for u, ok in zip(units, usable, strict=True) if ok]
    return (Decimal(sum(days)) / len(days), sum(days)) if days else (None, 0)


def product_trend(variants: Sequence[VariantSales]) -> str:
    """The product's trend from its variants (fix round 1, review I2).

    Each variant's rate per window is the mean over ITS usable days (a stock-out of
    size S is not a fall of size M); the product's rate is the sum over the variants
    that have a rate in both windows, leaving out the sizes sold out for good. Then the
    thresholds of app/reorder/trend.py (fewer than 10 units in the previous window, or
    no variant with data -> 'unknown')."""
    recent_sum, previous_sum, previous_units, counted = Decimal(0), Decimal(0), 0, 0
    for v in variants:
        if is_sold_out_for_good(v):
            continue
        end = max(len(v.units) - WINDOW_DAYS, 0)
        start = max(end - WINDOW_DAYS, 0)
        recent, _ = _rate(v.units[-WINDOW_DAYS:], v.usable[-WINDOW_DAYS:])
        previous, units = _rate(v.units[start:end], v.usable[start:end])
        if recent is None or previous is None:
            continue
        recent_sum, previous_sum = recent_sum + recent, previous_sum + previous
        previous_units += units
        counted += 1
    if counted == 0 or previous_units < MIN_PREVIOUS_UNITS:
        return "unknown"
    if recent_sum <= FALLING_RATIO * previous_sum:
        return "falling"
    if recent_sum >= RISING_RATIO * previous_sum:
        return "rising"
    return "flat"


def row_of(p: PromoteProduct, data: PromoteData) -> PromoteRow:
    profit, margin = worst_variant_profit(p, data.vat_rate)
    cover = None
    if p.stock is not None and p.daily_rate is not None:
        cover = days_of_cover(p.stock, p.daily_rate)
    season_end = season_end_after(p.season, data.today) if p.season else None
    dead = p.first_seen_day is not None and is_dead(
        DeadStockInput(
            product_id=p.product_id,
            stock=p.stock or 0,
            last_sale_day=p.last_sale_day,
            first_seen_day=p.first_seen_day,
            today=data.today,
            dead_days=data.settings.dead_stock_days,
        )
    )
    return PromoteRow(
        product_id=p.product_id,
        profit_per_unit=profit,
        margin_percent=margin,
        stock=p.stock,
        daily_rate=p.daily_rate,
        days_of_cover=cover,
        trend=product_trend(p.variants),
        season=p.season,
        in_season=bool(p.season) and in_season(p.season, data.today),
        days_to_season_end=None if season_end is None else (season_end - data.today).days,
        is_dead=dead,
        units_sold_30d=p.units_30d,
        usable_days=max((sum(v.usable) for v in p.variants), default=0),
    )


def rows_of(data: PromoteData) -> list[PromoteRow]:
    return [row_of(p, data) for p in data.products if p.prices]


def why_not(row: PromoteRow, settings: StoreSettings) -> str | None:
    """The first rule the product fails, or None when it is a candidate."""
    if row.profit_per_unit is None:
        return "no_cost"
    least = max(settings.min_margin_percent, MIN_PROMOTE_MARGIN)
    if row.margin_percent is None or row.margin_percent < least:
        return "low_margin"
    if row.days_of_cover is None:
        return "cover_unknown"
    if row.days_of_cover < MIN_COVER_DAYS:
        return "about_to_run_out"
    if row.trend == "falling":
        return "falling"
    if row.season is None:
        return "season_unknown"
    if not row.in_season:
        return "out_of_season"
    if row.days_to_season_end is not None and row.days_to_season_end < SEASON_LEFT_DAYS:
        return "season_ending"
    if row.is_dead:
        return "dead_stock"
    return None


def score(row: PromoteRow) -> Decimal:
    """profit per unit x the units that can really sell in 28 days."""
    can_sell = min(Decimal(row.stock or 0), (row.daily_rate or Decimal(0)) * FORECAST_DAYS)
    return (row.profit_per_unit or Decimal(0)) * can_sell


def promote_candidates(rows: Sequence[PromoteRow], settings: StoreSettings) -> list[PromoteRow]:
    eligible = [r for r in rows if why_not(r, settings) is None]
    eligible.sort(key=lambda r: (-score(r), str(r.product_id)))
    return eligible[:TOP]


def confidence_of(row: PromoteRow) -> str:
    return "medium" if row.trend in ("flat", "rising") else "low"


def numbers_of(row: PromoteRow) -> tuple[DecisionNumber, ...]:
    # Rounded for reading only; the rules used the exact values. Cover rounded DOWN, like
    # the reorder decisions (29.96 never shows as "30.0").
    cover = row.days_of_cover.quantize(Decimal("0.1"), rounding=ROUND_FLOOR)
    margin = row.margin_percent.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return (
        DecisionNumber("profit_per_unit", str(money(row.profit_per_unit)), "ILS"),
        DecisionNumber("margin", str(margin), "percent"),
        DecisionNumber("units_in_stock", str(row.stock), "units"),
        DecisionNumber("days_of_cover", str(cover), "days"),
        DecisionNumber("units_sold_30d", str(row.units_sold_30d), "units"),
    )


def promote_decisions(data: PromoteData) -> list[FoundDecision]:
    return [
        FoundDecision(
            "promote",
            row.product_id,
            None,
            None,
            "promote",
            numbers_of(row),
            confidence_of(row),
        )
        for row in promote_candidates(rows_of(data), data.settings)
    ]


# ---- for the LLM ------------------------------------------------------------------

WHAT_IT_MEANS = (
    "The product has a good margin and plenty of stock, and no fall in its sales was"
    " seen:"
    " if the owner wants to promote a product, it is a good candidate."
    " Never promise sales or profit from an ad: nobody can know them."
)


def prompt_of(decision: FoundDecision) -> str:
    return explanation_prompt(decision, WHAT_IT_MEANS)


def allowed_numbers_of(decision: FoundDecision) -> list[Decimal]:
    return allowed_numbers(decision)
