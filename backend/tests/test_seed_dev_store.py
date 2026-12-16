"""S-1.2 seed data: money is exact, VAT is dated, seasons and demo cases are real."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from scripts.seed_dev_store.catalog import PRODUCTS
from scripts.seed_dev_store.orders import (
    HISTORY_END,
    STORE_TZ,
    plan_orders,
    vat_included_in,
    vat_rate_on,
)
from scripts.seed_dev_store.shopify_inputs import order_input, product_input

ORDERS = plan_orders(PRODUCTS, 250)
BY_HANDLE = {p.handle: p for p in PRODUCTS}


def units(handle, months):
    return sum(
        line.quantity
        for order in ORDERS
        if order.processed_at.astimezone(STORE_TZ).month in months
        for line in order.lines
        if line.product.handle == handle
    )


# --- money and VAT, checked against hand calculations ---


def test_vat_rate_is_dated():
    assert vat_rate_on(date(2024, 12, 31)) == Decimal("0.17")
    assert vat_rate_on(date(2025, 1, 1)) == Decimal("0.18")


def test_vat_inside_intent_example_price():
    # intent §6: 117₪ incl. 18% VAT -> 99.15₪ without VAT, so VAT = 17.85₪
    assert vat_included_in(Decimal("117.00"), Decimal("0.18")) == Decimal("17.85")


def test_every_amount_is_exact_decimal_with_two_places():
    for order in ORDERS:
        for value in (order.subtotal, order.shipping, order.total):
            assert isinstance(value, Decimal)
            assert value == value.quantize(Decimal("0.01"))
        assert order.total == order.subtotal + order.shipping


def test_shipping_is_free_from_199():
    for order in ORDERS:
        expected = Decimal("0.00") if order.subtotal >= Decimal("199.00") else Decimal("29.90")
        assert order.shipping == expected


def test_order_input_amounts_add_up():
    order = ORDERS[0]
    variant_ids = {p.handle: f"gid://shopify/ProductVariant/{i}" for i, p in enumerate(PRODUCTS)}
    sent = order_input(order, variant_ids)
    lines = sum(
        Decimal(line["priceSet"]["shopMoney"]["amount"]) * line["quantity"]
        for line in sent["lineItems"]
    )
    shipping = Decimal(sent["shippingLines"][0]["priceSet"]["shopMoney"]["amount"])
    paid = Decimal(sent["transactions"][0]["amountSet"]["shopMoney"]["amount"])
    assert lines + shipping == paid == order.total
    assert sent["taxesIncluded"] is True
    assert sent["processedAt"].endswith("Z")  # UTC


def test_no_customer_personal_data_is_sent():
    variant_ids = {p.handle: "gid://x" for p in PRODUCTS}
    for order in ORDERS:
        sent = order_input(order, variant_ids)
        assert not {"customer", "email", "phone", "shippingAddress", "billingAddress"} & set(sent)


def test_product_without_cost_sends_no_cost():
    no_cost = next(p for p in PRODUCTS if p.cost is None)
    variant = product_input(no_cost, "gid://loc")["variants"][0]
    assert "cost" not in variant["inventoryItem"]


# --- the plan ---


def test_plan_is_the_same_every_run():
    again = plan_orders(PRODUCTS, 250)
    assert [(o.processed_at, o.lines) for o in again] == [(o.processed_at, o.lines) for o in ORDERS]


def test_orders_are_numbered_in_time_order_within_the_last_year():
    assert [o.number for o in ORDERS] == list(range(1, 251))
    assert ORDERS == sorted(ORDERS, key=lambda o: o.processed_at)
    first_day = HISTORY_END - timedelta(days=364)
    for order in ORDERS:
        assert first_day <= order.processed_at.astimezone(STORE_TZ).date() <= HISTORY_END


def test_umbrellas_sell_in_winter_shirts_in_summer():
    winter, summer = {12, 1, 2}, {6, 7, 8}
    assert units("umbrella-folding", winter) > 3 * units("umbrella-folding", summer)
    assert units("tshirt-cotton", summer) > 3 * units("tshirt-cotton", winter)


def test_dead_stock_products_have_no_recent_sales():
    for product in PRODUCTS:
        if not product.stopped_selling_days:
            continue
        cutoff = HISTORY_END - timedelta(days=product.stopped_selling_days)
        recent = [
            o
            for o in ORDERS
            if o.processed_at.astimezone(STORE_TZ).date() > cutoff
            and any(line.product is product for line in o.lines)
        ]
        assert recent == [], product.handle
        assert product.stock > 0


def test_rising_product_sells_more_in_the_last_quarter_than_the_first():
    sold = Counter()
    for order in ORDERS:
        day = order.processed_at.astimezone(STORE_TZ).date()
        quarter = (
            "last"
            if day > HISTORY_END - timedelta(days=91)
            else ("first" if day <= HISTORY_END - timedelta(days=273) else "middle")
        )
        for line in order.lines:
            if line.product.handle == "wireless-earbuds":
                sold[quarter] += line.quantity
    assert sold["last"] > sold["first"]


# --- the catalog ---


def test_catalog_has_unique_handles_and_sane_numbers():
    assert len({p.handle for p in PRODUCTS}) == len(PRODUCTS)
    for product in PRODUCTS:
        assert product.price > 0 and product.stock >= 0
        assert product.price == product.price.quantize(Decimal("0.01"))


def test_catalog_contains_the_demo_cases():
    def profit(p):  # per unit, without VAT
        return (p.price / Decimal("1.18")).quantize(Decimal("0.01")) - p.cost

    assert profit(BY_HANDLE["bluetooth-speaker"]) == Decimal("14.15")
    assert profit(BY_HANDLE["wireless-mouse"]) < 0
    assert Decimal("0") < profit(BY_HANDLE["car-phone-holder"]) < Decimal("3")
    assert BY_HANDLE["charger-usb-c-25w"].stock <= 5
    assert sum(p.cost is None for p in PRODUCTS) >= 3
