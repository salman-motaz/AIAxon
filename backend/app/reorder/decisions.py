"""Reorder decisions (S-3.4, intent §6 type 1): "order N units of this variant now".

Pure code: no database, network or clock. The input is app/reorder/load.py's data;
the plan and every guard are app/reorder/plan.py's (S-3.2 + S-3.3), so a decision
can only be as large as the guarded plan.

  plan, not capped -> reason 'reorder'
  plan, capped     -> reason 'reorder_capped' (season ending, or a falling trend)
  no plan          -> no decision: enough stock, rate unknown (no forecast, or 0),
                      out of season, the season over before the delivery arrives...

Season inputs (phase-3 review C-1): only a season the OWNER confirmed is known.
  confirmed tag      -> the guard with that season ('all_year': no season cap).
  suggested tag      -> a seasonal suggestion still drives the guard (it can only
                        make the order smaller or stop it); a suggested 'all_year' is
                        no season at all.
  no tag             -> season None: in season, no season end.
  not confirmed (the last two) -> season_unknown, confidence 'low' (never higher), and
                        the plan's short-cover cap (season_confirmed=False: at most
                        L + REVIEW_DAYS days of demand, cap 'season_unconfirmed'). The
                        card and the explanation say the season is not confirmed.
                        ("Rain boots" the LLM called all_year: 78, not 116.)

The store's own season (S-5.2, type 5; app/seasons/learn.py, mart.store_seasons):
controller's final ruling (final review I-1/I-2): the learned season may only make an
order SMALLER, never larger, and never blocks one by itself. season_with_learned:
  in_season  -> from the general calendar only (outside the learned months nothing changes)
  season_end -> the calendar's end, replaced by the learned end only when ALL hold:
                the owner confirmed a SEASONAL code (not all_year), the learned run is
                >= 2 months (usable_for_guard), today is inside the learned months, and
                the learned end is EARLIER than the calendar's end.
Confirmed winter umbrellas, learned Jan–May, 2027-03-25: the learned 05-31 is later
than 03-31 -> the calendar blocks the 04-01 delivery (never the intent's 121). Learned
Dec–Feb, 2027-02-20: season_end 02-28 (capped earlier than 03-31). Learned Dec–Feb,
2027-03-10: outside the learned months -> the calendar's 03-31.
Claude's call ("never blocks by itself"): a learned end before the delivery day
(today + lead time) is not used either, as it alone would stop the order
(season_over_before_delivery); the calendar's end applies then. The learned season
never turns an unconfirmed product into a known one (no tag or only a suggestion: the
calendar, as above).

Claude's calls:
- Confidence (intent §5: levels): high with at least 56 usable days of history and a
  known trend, medium with at least 28 usable days, else low. A capped decision is at
  most medium: the cap rests on general season dates or on a short recent window.
- Shown numbers are rounded for reading only (rate 0.01, cover 0.1); the plan uses the
  exact values. days_of_cover is rounded DOWN to 0.1: then "shown cover < lead time"
  (the urgent-alert rule, app/alerts/urgent.py) is true exactly when the exact cover
  is under the whole-day lead time (6.96 -> "6.9" < 7; 7.00 -> "7.0", not urgent).
- The falling guard only uses a recent rate that is lower than the forecast also as
  shown (0.01): otherwise the card would say "recent 2.00, less than the forecast 2.00".
"""

from datetime import date, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.decisions.found import FoundDecision, explanation_prompt
from app.profit.decisions import DecisionNumber
from app.reorder.guard import ALL_YEAR
from app.reorder.load import ReorderData, VariantStock
from app.reorder.plan import REVIEW_DAYS, ReorderInput, ReorderPlan, reorder_plan
from app.reorder.trend import trend_of
from app.seasons.calendar import in_season, season_end_after
from app.seasons.learn import LearnedSeason, learned_inputs, usable_for_guard

RECENT_DAYS = 7
HIGH_USABLE_DAYS = 56
MEDIUM_USABLE_DAYS = 28


def season_inputs(season: str | None, today: date) -> tuple[date | None, bool]:
    """(season_end, in_season) for the guard. No season -> (None, True): no cap."""
    if season is None:
        return None, True
    return season_end_after(season, today), in_season(season, today)


def season_with_learned(
    season: str | None, own: LearnedSeason | None, today: date, lead_time_days: int
) -> tuple[date | None, bool]:
    """(season_end, in_season) for a CONFIRMED season code, shortened by the store's own
    learned season when that can only make the order smaller (module docstring).
    The backtest (scripts/backtest_decisions.py) uses this same function."""
    calendar_end, inside = season_inputs(season, today)
    if season in (None, ALL_YEAR) or own is None or not usable_for_guard(own) or not inside:
        return calendar_end, inside
    learned_end, in_learned = learned_inputs(own.start_month, own.end_month, today)
    if not in_learned or learned_end is None or calendar_end is None:
        return calendar_end, inside  # outside the learned months / no calendar end to shorten
    if learned_end >= calendar_end:
        return calendar_end, inside  # it would make the season longer: never
    if learned_end < today + timedelta(days=lead_time_days):
        return calendar_end, inside  # it alone would block the order: never by itself
    return learned_end, inside


def recent_rate(v: VariantStock) -> Decimal | None:
    """Usable-day mean of the last 7 days; None when none of them was usable."""
    days = [u for u, ok in zip(v.units[-RECENT_DAYS:], v.usable[-RECENT_DAYS:], strict=True) if ok]
    return Decimal(sum(days)) / len(days) if days else None


def confidence_of(usable_days: int, trend: str, capped: bool) -> str:
    if usable_days >= HIGH_USABLE_DAYS and trend != "unknown":
        level = "high"
    elif usable_days >= MEDIUM_USABLE_DAYS:
        level = "medium"
    else:
        level = "low"
    return "medium" if capped and level == "high" else level


def _round(value: Decimal, places: str, rounding: str = ROUND_HALF_UP) -> str:
    return str(value.quantize(Decimal(places), rounding=rounding))


def rate_text(rate: Decimal) -> str:
    return _round(rate, "0.01")


def numbers_of(i: ReorderInput, plan: ReorderPlan) -> tuple[DecisionNumber, ...]:
    numbers = [
        DecisionNumber("units_in_stock", str(i.stock), "units"),
        DecisionNumber("daily_forecast", rate_text(i.daily_rate), "units"),
    ]
    if plan.daily_rate_used < i.daily_rate:  # the falling-trend guard used the recent rate
        numbers.append(
            DecisionNumber("recent_daily_rate", rate_text(plan.daily_rate_used), "units")
        )
    numbers += [
        DecisionNumber("days_of_cover", _round(plan.days_of_cover, "0.1", ROUND_FLOOR), "days"),
        DecisionNumber("supplier_lead_time", str(i.lead_time_days), "days"),
        DecisionNumber("cover_target", str(i.cover_target_days), "days"),
    ]
    if plan.cap_reason == "season_unconfirmed":
        short = i.lead_time_days + REVIEW_DAYS
        numbers.append(DecisionNumber("short_cover_days", str(short), "days"))
    if plan.cap_reason == "season_ending" and plan.season_end is not None:
        days_left = (plan.season_end - i.today).days
        numbers.append(DecisionNumber("days_to_season_end", str(days_left), "days"))
    numbers.append(DecisionNumber("order_quantity", str(plan.order_quantity), "units"))
    return tuple(numbers)


def reorder_input(data: ReorderData, v: VariantStock) -> ReorderInput | None:
    """The plan's input for one variant; None when its rate is unknown (no decision)."""
    if v.daily_rate is None or v.daily_rate <= 0:
        return None  # unknown when it runs out: never "infinite cover"
    tag = data.seasons.get(v.product_id)
    confirmed = tag is not None and tag.confirmed
    # A suggested all_year is the LLM's "no idea" as often as a fact: no season.
    season = None if tag is None or (not confirmed and tag.season == "all_year") else tag.season
    lead = data.lead_times.get(v.product_id, data.settings.default_lead_time_days)
    if confirmed:
        own = data.learned.get(v.product_id)
        season_end, inside = season_with_learned(season, own, data.today, lead)
    else:
        season_end, inside = season_inputs(season, data.today)
    recent = recent_rate(v)
    if recent is not None and Decimal(rate_text(recent)) >= Decimal(rate_text(v.daily_rate)):
        recent = v.daily_rate  # not slower as shown: the falling guard does not apply
    return ReorderInput(
        stock=v.stock,
        daily_rate=v.daily_rate,
        lead_time_days=lead,
        cover_target_days=data.settings.cover_target_days,
        season=season,
        today=data.today,
        trend=trend_of(v.units, v.usable),
        recent_rate=recent,
        season_end=season_end,
        in_season=inside,
        season_confirmed=confirmed,
    )


def reorder_decisions(data: ReorderData) -> list[FoundDecision]:
    decisions = []
    for v in data.variants:
        i = reorder_input(data, v)
        plan = None if i is None else reorder_plan(i)
        if i is None or plan is None:
            continue
        unknown = not i.season_confirmed  # no tag, or only the LLM's suggestion
        decisions.append(
            FoundDecision(
                type="reorder",
                product_id=v.product_id,
                variant_id=v.variant_id,
                related_product_id=None,
                reason="reorder_capped" if plan.capped else "reorder",
                numbers=numbers_of(i, plan),
                confidence="low" if unknown else confidence_of(sum(v.usable), i.trend, plan.capped),
                cap=plan.cap_reason,
                season_unknown=unknown,
            )
        )
    return decisions


# ---- for the LLM ------------------------------------------------------------------

WHAT_IT_MEANS = {
    None: "The product's stock will run out before a new delivery could arrive."
    " Suggest ordering order_quantity units now.",
    "season_ending": "The product's season ends soon, so the suggested order is smaller:"
    " only enough until the end of the season. Suggest ordering order_quantity units.",
    "falling": "The product's sales are falling, so the suggested order is smaller,"
    " planned with the recent daily sales. Suggest ordering order_quantity units.",
    "season_unconfirmed": "The owner has not confirmed the product's season, so the"
    " suggested order is smaller: only enough for short_cover_days days."
    " Suggest ordering order_quantity units.",
}


SEASON_UNKNOWN = (
    " The product's season is not confirmed by the owner (season_unknown): say that"
    " the owner should confirm the season on the Seasons screen before ordering."
)


def prompt_of(decision: FoundDecision) -> str:
    meaning = WHAT_IT_MEANS[decision.cap]
    if decision.season_unknown:
        meaning += SEASON_UNKNOWN
    return explanation_prompt(decision, meaning)
