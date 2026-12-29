"""Dead-stock decisions (M-3.4, intent §6 type 3): a discount, else a bundle.

Pure code: no database, network or clock. The input is app/deadstock/load.py's data;
detection, the discount and the bundle are app/deadstock/{detect,discount,bundle}.py
(M-3.1..M-3.3), so the price floor (cost + the owner's minimum margin) always holds.

Per product (every variant together):
  not dead (detect.is_dead)                          -> nothing
  seasonal and out of its season today               -> nothing (Task 3.7: summer shirts
                                                        do not sell in December; a
                                                        discount then goes against the
                                                        season, intent §6 "across all
                                                        types". In its season, 60 days
                                                        without a sale is dead.)
  no purchase cost for any one variant               -> nothing (intent §7: no cost, no
                                                        guessing; the Costs screen asks)
  all variants share one price, and a useful discount keeps the margin
                                                     -> reason 'discount'
  else a partner that sells (bundle.pick_partner) and a bundle under the two prices
       that keeps the margin                         -> reason 'bundle'
  else                                               -> nothing

Claude's calls:
- Variants with different prices: no discount (one new price for every variant would
  not be "the same discount", and a price per variant is a different decision). A
  bundle may still be suggested, priced from the LOWEST variant price (so the
  customer's saving is true for every variant) and the HIGHEST variant cost (so the
  floor holds for every variant). A partner is priced and costed the same way.
- First seen unknown (no platform date and no daily sales): never dead (we cannot
  tell a new product from an old one).
- Confidence: high when the product has gone without a sale for at least twice the
  owner's dead-stock days, else medium.
- The partner is never sent to the LLM; the card shows its title.
"""

from decimal import Decimal

from app.costs.costs import cost_text
from app.deadstock.bundle import BundleItem, PartnerCandidate, pick_partner, suggest_bundle
from app.deadstock.detect import DeadStockInput, days_without_sale, is_dead
from app.deadstock.discount import suggest_discount
from app.deadstock.load import DeadStockData, ProductStock
from app.decisions.found import FoundDecision, explanation_prompt, plain
from app.profit.decisions import DecisionNumber
from app.seasons.calendar import in_season

HUNDRED = Decimal(100)


def product_cost(p: ProductStock) -> Decimal | None:
    """The highest variant cost; None if any variant has no cost."""
    if not p.costs or any(cost is None for cost in p.costs):
        return None
    return max(p.costs)


def single_price(p: ProductStock) -> Decimal | None:
    """The price when every variant has the same one, else None."""
    return p.prices[0] if len(set(p.prices)) == 1 else None


def dead_input(p: ProductStock, data: DeadStockData) -> DeadStockInput | None:
    if p.first_seen_day is None:
        return None
    return DeadStockInput(
        product_id=p.product_id,
        stock=p.stock,
        last_sale_day=p.last_sale_day,
        first_seen_day=p.first_seen_day,
        today=data.today,
        dead_days=data.settings.dead_stock_days,
    )


def out_of_season(p: ProductStock, data: DeadStockData) -> bool:
    """A seasonal product outside its season: quiet by nature, not dead (all_year and
    no tag are always in season)."""
    return p.season is not None and not in_season(p.season, data.today)


def confidence_of(days: int, dead_days: int) -> str:
    return "high" if days >= 2 * dead_days else "medium"


def dead_stock_decisions(data: DeadStockData) -> list[FoundDecision]:
    settings = data.settings
    min_margin = settings.min_margin_percent / HUNDRED
    max_discount = settings.max_discount_percent / HUNDRED
    margin_number = DecisionNumber("min_margin", plain(settings.min_margin_percent), "percent")

    inputs = {p.product_id: dead_input(p, data) for p in data.products}
    dead = {
        p.product_id: inputs[p.product_id] is not None
        and is_dead(inputs[p.product_id])
        and not out_of_season(p, data)
        for p in data.products
    }
    candidates = [
        PartnerCandidate(
            product_id=p.product_id,
            product_type=p.product_type or None,
            cost=product_cost(p),
            price=min(p.prices),
            stock=p.stock,
            units_30d=p.units_30d,
            is_dead=dead[p.product_id],
        )
        for p in data.products
        if min(p.prices) > 0
    ]

    decisions = []
    for p in data.products:
        i = inputs[p.product_id]
        cost = product_cost(p)
        if i is None or not dead[p.product_id] or cost is None:
            continue
        days = days_without_sale(i)
        common = [
            DecisionNumber("days_without_sale", str(days), "days"),
            DecisionNumber("units_in_stock", str(p.stock), "units"),
        ]
        confidence = confidence_of(days, settings.dead_stock_days)

        price = single_price(p)
        if price is not None and price > 0:
            offer = suggest_discount(price, cost, data.vat_rate, min_margin, max_discount)
            if offer is not None:
                numbers = common + [
                    DecisionNumber("current_price", str(price.quantize(Decimal("0.01"))), "ILS"),
                    DecisionNumber("cost", cost_text(cost), "ILS"),
                    DecisionNumber("lowest_sensible_price", str(offer.floor), "ILS"),
                    DecisionNumber("suggested_price", str(offer.new_price), "ILS"),
                    DecisionNumber("discount_percent", str(offer.discount_percent), "percent"),
                    margin_number,
                ]
                decisions.append(
                    FoundDecision(
                        "dead_stock",
                        p.product_id,
                        None,
                        None,
                        "discount",
                        tuple(numbers),
                        confidence,
                    )
                )
                continue

        lowest = min(p.prices)
        if lowest <= 0:
            continue
        partner = pick_partner(p.product_id, candidates, p.product_type or None)
        if partner is None or partner.cost is None:
            continue
        bundle = suggest_bundle(
            BundleItem(p.product_id, lowest, cost),
            BundleItem(partner.product_id, partner.price, partner.cost),
            data.vat_rate,
            min_margin,
        )
        if bundle is None:
            continue
        numbers = common + [
            DecisionNumber("bundle_cost", str(bundle.bundle_cost), "ILS"),
            DecisionNumber("lowest_sensible_price", str(bundle.floor), "ILS"),
            DecisionNumber("bundle_price", str(bundle.offer_price), "ILS"),
            DecisionNumber("separate_price", str(bundle.separate_price), "ILS"),
            margin_number,
        ]
        decisions.append(
            FoundDecision(
                "dead_stock",
                p.product_id,
                None,
                partner.product_id,
                "bundle",
                tuple(numbers),
                confidence,
            )
        )
    return decisions


# ---- for the LLM ------------------------------------------------------------------

WHAT_IT_MEANS = {
    "discount": "The product has not sold for a long time and is still in stock."
    " Suggest lowering its price to suggested_price, which still keeps the owner's"
    " minimum margin.",
    "bundle": "The product has not sold for a long time and is still in stock."
    " Suggest selling it in a bundle with a product that sells well, at bundle_price"
    " instead of separate_price, which still keeps the owner's minimum margin.",
}


def prompt_of(decision: FoundDecision) -> str:
    return explanation_prompt(decision, WHAT_IT_MEANS[decision.reason])
