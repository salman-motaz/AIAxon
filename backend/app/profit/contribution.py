"""Full contribution margin (M-2.4, intent §6 type 2), the pure part: no database,
network or clock (intent §14 rule 3), so every rule is tested with hand-calculated
numbers (tests/test_contribution.py).

The simple profit (M-2.1) is revenue − purchase cost. The contribution also counts
what happens around the sale, where it is known:

  contribution = revenue − cost − returns + restocked cost + shipping − payment fees

- returns:        money given back for returned units, without VAT. Returns count in
                  the period of the SALE ("of what I sold, what came back"), whatever
                  the return date.
- restocked cost: a returned unit that went back to stock can be sold again, so its
                  purchase cost comes back: returned units × the unit cost used for
                  the sale. A unit not restocked (damaged, lost) gives nothing back.
- shipping:       what the customer paid for shipping, without VAT, minus what one
                  delivery costs the owner (his own dated setting) when the order was
                  shipped. May be negative.
- payment fees:   what the payment provider kept (known only for some providers).

Rules for what is not known (never guessed, intent §7):
- cost missing, or a return whose restock is unknown -> no contribution (None).
- shipping or fees not known for an order -> that whole component is left out of the
  product's contribution and listed in `missing`, so the screen says what is not in it.
- shipping that was refunded (or whose refund is not known) -> left out too: a
  cancelled order had no courier, a returned one may have been sent back at the
  owner's or the customer's cost; we can't tell which, so we don't guess.
- money refunded that neither the returned lines nor the refunded shipping explain
  (e.g. an "order adjustment" we don't read) -> no contribution ("refunds"): it would
  look known while missing a refund.

Shipping and fees belong to a whole order, not one product: they are split over the
order's lines by revenue share (by units if the order earned nothing), in agorot,
so the parts always add up to the order's amount (split_by_share).

Money is Decimal, never float. Nothing is rounded except the split into agorot.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.profit.profit import LineProfit
from app.profit.summary import margin_of
from app.stats.summary import ProductRef, product_key

ZERO = Decimal("0")
AGORA = Decimal("0.01")

# What can be missing from a contribution: short codes the website translates (i18n).
COST, RESTOCK, SHIPPING, FEES = "cost", "restock", "shipping_cost", "payment_fees"
REFUNDS = "refunds"


def split_by_share(amount: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """Split `amount` into parts in agorot, in proportion to `weights` (largest remainder).

    5.42 over 100 : 50 -> 361.33 and 180.67 agorot. Each part first gets the whole
    agorot (361, 180 = 541); the agorot left over (1) go one each to the parts with
    the largest remainder (0.67 -> the second): 3.61 + 1.81 = 5.42 exactly.
    Equal remainders: the first part first. All weights 0: equal parts.
    A negative weight has no meaning as a share: refused (ValueError).
    """
    if not weights:
        return []
    if any(weight < 0 for weight in weights):
        raise ValueError("a share can not be negative")
    if sum(weights, ZERO) <= 0:
        weights = [Decimal(1)] * len(weights)
    total_weight = sum(weights, ZERO)
    # Work in whole agorot and on the size only; the sign is put back at the end,
    # so a negative amount splits exactly like a positive one.
    sign = -1 if amount < 0 else 1
    # Order amounts are in agorot already; one with more decimals is rounded like a receipt.
    agorot = int((abs(amount) / AGORA).to_integral_value(rounding=ROUND_HALF_UP))

    exact = [agorot * weight / total_weight for weight in weights]
    parts = [int(share.to_integral_value(rounding=ROUND_FLOOR)) for share in exact]
    left = agorot - sum(parts)
    # Largest remainder first; sorted() keeps the original order for equal remainders.
    by_remainder = sorted(range(len(parts)), key=lambda i: exact[i] - parts[i], reverse=True)
    for i in by_remainder[:left]:
        parts[i] += 1
    return [sign * part * AGORA for part in parts]


# ---- Input: one order with its lines and their returns ------------------------------


@dataclass(frozen=True)
class ReturnedItem:
    """Units of one order line that came back (one refund line)."""

    quantity: int
    subtotal: Decimal  # money given back for the units (VAT inside if taxes_included)
    tax: Decimal
    restocked: bool | None  # back in stock? None = not known (synced before M-2.4)


@dataclass(frozen=True)
class ContributionLine:
    product: ProductRef  # which product the line belongs to (see app.stats.summary)
    line: LineProfit  # the M-2.1 engine's result: revenue, unit cost, cost
    returns: tuple[ReturnedItem, ...]  # this line's returns, whatever their date


@dataclass(frozen=True)
class ContributionOrder:
    taxes_included: bool
    shipping: Decimal  # shipping charged to the customer (VAT inside if taxes_included)
    shipping_tax: Decimal
    shipping_lines: int | None  # how many shipping lines; None = not known (old order)
    payment_fees: Decimal | None  # what the payment provider kept; None = not known
    delivery_cost: Decimal | None  # the owner's cost of one delivery at the sale; None = not set
    lines: tuple[ContributionLine, ...]
    cancelled: bool  # cancelled orders are never sent: no delivery to pay
    shipping_refunded: Decimal | None  # shipping given back (VAT inside); None = not known
    total_refunded: Decimal  # all money given back for the order (to find unplaced refunds)


def shipping_net(order: ContributionOrder) -> Decimal | None:
    """Shipping charged without VAT − the cost of one delivery. None if not known.

    30.00 charged incl. VAT 4.58 -> 25.42; one delivery costs 20 -> 5.42.
    An order with no shipping line (picked up), or cancelled, has no delivery to pay.
    Shipping refunded (or its refund not known) -> None: see the module's rules.
    """
    if order.delivery_cost is None or order.shipping_lines is None:
        return None
    if order.shipping_refunded is None or order.shipping_refunded > 0:
        return None
    charged = order.shipping - (order.shipping_tax if order.taxes_included else ZERO)
    shipped = order.shipping_lines > 0 and not order.cancelled
    return charged - (order.delivery_cost if shipped else ZERO)


def unplaced_refund(order: ContributionOrder) -> bool:
    """True if more money was refunded than the returned lines and the refunded
    shipping explain (by more than 1 agora of rounding).

    Explained = each returned line's money as the customer got it (VAT inside, or the
    subtotal + its VAT when VAT is on top) + the refunded shipping (0 if not known: then
    any shipping refund counts as unplaced too).
    """
    explained = order.shipping_refunded or ZERO
    for sold in order.lines:
        for item in sold.returns:
            explained += item.subtotal + (ZERO if order.taxes_included else item.tax)
    return order.total_refunded > explained + AGORA


# ---- Output: one line, then one product or the totals --------------------------------


@dataclass(frozen=True)
class LineContribution:
    product: ProductRef
    revenue: Decimal
    cost: Decimal | None  # None = no purchase cost known
    returns: Decimal  # money given back, without VAT (subtracted)
    returned_units: int
    restocked_cost: Decimal | None  # cost back for restocked units; None = not known
    shipping: Decimal | None  # this line's share of the order's net shipping; None = not known
    payment_fees: Decimal | None  # this line's share of the fees (subtracted); None = not known
    amount: Decimal | None  # the contribution; None if cost, restock or refunds not known
    missing: tuple[str, ...]  # what is not in `amount`, sorted


def _amount(revenue, cost, returns, restocked, shipping, fees, missing) -> Decimal | None:
    """The contribution from its parts. Unknown shipping or fees are left out (they
    are in `missing`); unknown cost, restock or refunds means there is no contribution."""
    if COST in missing or RESTOCK in missing or REFUNDS in missing:
        return None
    amount = revenue - cost - returns + restocked
    if shipping is not None:
        amount += shipping
    if fees is not None:
        amount -= fees
    return amount


def line_contributions(order: ContributionOrder) -> list[LineContribution]:
    """The contribution of each line of one order, in the same order as its lines."""
    lines = order.lines
    revenues = [sold.line.revenue for sold in lines]
    # Revenue share; if the order earned nothing (free items), share by units.
    if sum(revenues, ZERO) > 0 and all(revenue >= 0 for revenue in revenues):
        weights = revenues
    else:
        weights = [Decimal(sold.line.quantity) for sold in lines]

    net_shipping = shipping_net(order)
    shipping_parts = (
        [None] * len(lines) if net_shipping is None else split_by_share(net_shipping, weights)
    )
    fee_parts = (
        [None] * len(lines)
        if order.payment_fees is None
        else split_by_share(order.payment_fees, weights)
    )

    refunds_unplaced = unplaced_refund(order)
    result = []
    for sold, shipping, fees in zip(lines, shipping_parts, fee_parts, strict=True):
        line = sold.line
        returns, returned_units, restocked_units = ZERO, 0, 0
        restock_unknown = False
        for item in sold.returns:
            returns += item.subtotal - (item.tax if order.taxes_included else ZERO)
            returned_units += item.quantity
            if item.restocked is None:
                restock_unknown = True
            elif item.restocked:
                restocked_units += item.quantity

        if restock_unknown:
            restocked_cost = None
        elif restocked_units == 0:
            restocked_cost = ZERO  # nothing back in stock: nothing to give back
        elif line.unit_cost is None:
            restocked_cost = None  # back in stock, but at what cost? Not known.
        else:
            restocked_cost = restocked_units * line.unit_cost

        missing = set()
        if line.cost is None:
            missing.add(COST)
        if restock_unknown:
            missing.add(RESTOCK)
        if refunds_unplaced:
            missing.add(REFUNDS)
        if shipping is None:
            missing.add(SHIPPING)
        if fees is None:
            missing.add(FEES)
        missing = tuple(sorted(missing))
        result.append(
            LineContribution(
                product=sold.product,
                revenue=line.revenue,
                cost=line.cost,
                returns=returns,
                returned_units=returned_units,
                restocked_cost=restocked_cost,
                shipping=shipping,
                payment_fees=fees,
                amount=_amount(
                    line.revenue, line.cost, returns, restocked_cost, shipping, fees, missing
                ),
                missing=missing,
            )
        )
    return result


@dataclass(frozen=True)
class Contribution:
    """The contribution of one product, or of all products together."""

    revenue: Decimal
    cost: Decimal | None
    returns: Decimal
    returned_units: int
    restocked_cost: Decimal | None
    shipping: Decimal | None  # None if it is not known for every order
    payment_fees: Decimal | None  # None if they are not known for every order
    amount: Decimal | None  # None if cost, restock or refunds are missing anywhere
    margin: Decimal | None  # amount / revenue
    missing: tuple[str, ...]  # what is not in `amount`, sorted


def add_up(parts: Iterable) -> Contribution:
    """Lines (or products) added up. A component unknown in any part is unknown for
    the whole: a sum of the known parts only would look like the whole amount."""
    parts = list(parts)

    def total(name: str) -> Decimal | None:
        values = [getattr(part, name) for part in parts]
        return None if any(value is None for value in values) else sum(values, ZERO)

    revenue = sum((part.revenue for part in parts), ZERO)
    cost, restocked = total("cost"), total("restocked_cost")
    shipping, fees = total("shipping"), total("payment_fees")
    returns = sum((part.returns for part in parts), ZERO)
    missing = tuple(sorted({code for part in parts for code in part.missing}))
    amount = _amount(revenue, cost, returns, restocked, shipping, fees, missing)
    return Contribution(
        revenue=revenue,
        cost=cost,
        returns=returns,
        returned_units=sum(part.returned_units for part in parts),
        restocked_cost=restocked,
        shipping=shipping,
        payment_fees=fees,
        amount=amount,
        margin=margin_of(revenue, amount),
        missing=missing,
    )


def product_contributions(orders: Iterable[ContributionOrder]) -> dict[tuple, Contribution]:
    """The contribution of each product sold, keyed like the profit screen's products
    (app.stats.summary.product_key)."""
    by_product: dict[tuple, list[LineContribution]] = {}
    for order in orders:
        for line in line_contributions(order):
            by_product.setdefault(product_key(line.product), []).append(line)
    return {key: add_up(lines) for key, lines in by_product.items()}


@dataclass(frozen=True)
class ContributionTotals:
    sums: Contribution  # all products together
    orders: int  # orders with at least one line in the period
    orders_without_fees: int  # of those, orders whose payment fees are not known
    orders_without_shipping: int  # of those, orders whose shipping is not known


def contribution_totals(
    rows: Iterable[Contribution], orders: Iterable[ContributionOrder]
) -> ContributionTotals:
    """All products together, and how many orders lack fees or shipping (so the screen
    can say "fees known for 3 of 10 orders")."""
    with_lines = [order for order in orders if order.lines]
    return ContributionTotals(
        sums=add_up(rows),
        orders=len(with_lines),
        orders_without_fees=sum(1 for order in with_lines if order.payment_fees is None),
        orders_without_shipping=sum(1 for order in with_lines if shipping_net(order) is None),
    )
