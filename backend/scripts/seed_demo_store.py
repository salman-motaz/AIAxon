"""A demo store with FAKE data, and types 1–3 run on it (S-3.6). DEVELOPMENT ONLY.

Run:
    make seed-demo                          # history ends yesterday, decisions for today
    make seed-demo ARGS="--as-of 2027-03-25"   # the end-of-winter case

What it does, in order:
1. Makes the store "חנות הדגמה (נתונים מזויפים)" on the platform 'demo' (FAKE,
   app/platforms/demo.py: the store is our own rows, never synced) for the dev
   account (setting `dev_account_email`, dev@aiaxon.local). Sign up on the website
   with that email first: this script does not create accounts. Running it again
   DELETES the previous demo store (only the one with platform 'demo' and the address
   DEMO_STORE below, never another store) and makes it again from scratch.
2. Writes 26 products (umbrella, summer shirt, charger, phone case, school bag ...),
   their stock, purchase costs (2 products without a cost, on purpose) and 400 days of
   orders, generated with a fixed seed (the same data every run for the same date),
   ending the day before the demo date (store-local). Sales follow the real calendar
   months: umbrellas and gloves sell November to March, summer shirts, swimsuits and
   fans May to September, school bags around August. Two products stopped selling
   (dead stock), one sells at a loss, one at a thin margin. One had its supplier price
   raised 10 days ago (the "cost rise" card), and one earns on the price but loses once
   delivery and payment fees count (the "stop selling" card: a delivery cost, and made-up
   fees on its orders only). Order ids are fake:
   "demo://order/N". Times are UTC, the store's time zone is Asia/Jerusalem, the VAT
   comes from core.vat_rates.
3. Runs the jobs the worker would run, in this process and in this order: daily sales
   -> forecast -> the store's own seasons (S-5.2: with 400 days there are 12 full
   months, so the Seasons screen shows "in this store, sales rise ×N in Nov–Mar")
   -> season suggestions (the FAKE DraftLLM) and the owner confirms every season but
   two (charger, towel) -> profit, reorder, dead-stock and promote decisions -> urgent
   alerts (FAKE outbox, nothing is sent). Every explanation is
   the DraftLLM's (no network). With ADS_PROVIDER=fake_meta also the FAKE ad results.
4. Makes three FAKE owner clicks (demo_clicks: approves one thin-margin and one
   promote decision, rejects another promote), so the Evidence screen is not empty.
   They are made by this script, not by an owner, and change no price.
5. Prints the decisions per type and reason, the emails in the outbox and the address
   to open: http://localhost:<WEB_PORT>/?store=<id>.

--as-of YYYY-MM-DD: the demo date. The history ends the day before it and the jobs
run with "now" = that day at 12:00 in the store. Without it the demo date is today.
Today (late December) is the middle of winter, so the umbrellas get a normal reorder.
With --as-of 2027-03-25 winter ends on 03-31, before a 7-day delivery could arrive,
so the umbrellas get NO order (intent §10: "120 umbrellas at the end of winter").
The statistics and profit screens always use the real date, so with a future
--as-of they show the real last 30 days of the generated history.

Data is written with the owner connection (ADMIN_DATABASE_URL): it creates a store
and a membership, which the API's role cannot do. The jobs run with the API's role
(DATABASE_URL), inside the store's session (Row-Level Security), like the worker.
tests/test_types_1_to_3_together.py runs the same code on a shorter history.
"""

import argparse
import asyncio
import os
import random
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import psycopg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.actions.executor import create_action
from app.ads.job import copy_ad_stats
from app.ads.provider import get_ads
from app.alerts.job import send_urgent_alerts
from app.config import get_settings
from app.db import sqlalchemy_url, store_session
from app.deadstock.decisions_job import refresh_dead_stock_decisions
from app.decisions.routes import decide
from app.email.outbox import get_email_sender
from app.forecast.job import rebuild_forecasts
from app.llm.fake import DraftLLM
from app.money.vat import VatRate, money, rate_on
from app.profit.decisions_job import refresh_profit_decisions
from app.promote.decisions_job import refresh_promote_decisions
from app.reorder.decisions_job import refresh_reorder_decisions
from app.sales.daily_job import DEMO_PLATFORM, VAT_COUNTRY, rebuild_daily_sales
from app.seasons.job import suggest_seasons
from app.seasons.learn_job import learn_store_seasons
from app.seasons.routes import SeasonIn, confirm_season

DEMO_STORE = "demo-store.local"  # platform_store_id: the one store this script replaces
DEMO_NAME = "חנות הדגמה (נתונים מזויפים)"
TIMEZONE = "Asia/Jerusalem"
HISTORY_DAYS = 400
SEED = 2026
LOCATION = ("demo://location/1", "מחסן")
# For the "stop selling" card: what one delivery costs the owner, and the payment
# fees of an order holding a product with fees_known (both FAKE).
DELIVERY_COST = Decimal("20.00")
ORDER_FEES = Decimal("1.50")
COST_CHANGED_DAYS_AGO = 10  # for the "cost rise" card

# Sales weight per calendar month (1 = January); a month not listed sells nothing.
ALL_YEAR = dict.fromkeys(range(1, 13), 1.0)
WINTER = {11: 0.7, 12: 1.0, 1: 1.0, 2: 1.0, 3: 0.8}  # season window 11-01..03-31
SUMMER = {5: 0.7, 6: 1.0, 7: 1.0, 8: 1.0, 9: 0.7}  # 05-01..09-30
BACK_TO_SCHOOL = {7: 0.3, 8: 1.0, 9: 0.4}  # 08-01..09-15 (July: early buyers)


@dataclass(frozen=True)
class DemoProduct:
    handle: str  # part of the fake platform ids
    title: str
    product_type: str
    rate: float  # orders a day at month weight 1
    price: str  # incl. VAT, one price for every variant
    cost: str | None  # without VAT; None = not entered (the Costs screen asks)
    stock: int  # per variant, now
    months: dict = field(default_factory=lambda: ALL_YEAR)
    season: str | None = None  # the owner confirms this season (None: not seasonal)
    variants: tuple[str, ...] = ("Default Title",)
    stopped_days: int = 0  # no sale in the last N days of the history (dead stock)
    # False: the owner has NOT confirmed this product's season yet (the Decisions banner
    # counts it; a reorder for it is low confidence, "season not confirmed").
    confirmed: bool = True
    # The cost before the current one, raised COST_CHANGED_DAYS_AGO days before the demo date.
    old_cost: str | None = None
    # Its orders say what delivery and payment cost, so its full contribution is known.
    fees_known: bool = False
    # Added after the other demo products: its sales come from its own random numbers,
    # in orders of its own, so the others' history (and their tests) stays the same.
    own_orders: bool = False
    case: str = ""


P = DemoProduct
PRODUCTS: tuple[DemoProduct, ...] = (
    # Winter
    P("umbrella", "מטריה מתקפלת", "מטריות", 3, "89.90", "30.00", 8, WINTER, "winter",
      case="winter: a normal reorder in December, none at the end of March"),
    P("gloves", "כפפות חורף", "ביגוד", 1, "49.90", "18.00", 60, WINTER, "winter"),
    # Summer
    P("summer-shirt", "חולצת קיץ", "ביגוד", 2.5, "69.90", "25.00", 45, SUMMER, "summer",
      variants=("M", "L"), case="out of season in winter: no order, not dead stock"),
    P("swimsuit", "בגד ים", "ביגוד", 1.5, "129.00", "50.00", 30, SUMMER, "summer"),
    P("fan", "מאוורר שולחני", "בית", 1, "149.00", "70.00", 15, SUMMER, "summer"),
    # Back to school
    P("school-bag", "תיק בית ספר", "תיקים", 3, "179.00", "75.00", 20, BACK_TO_SCHOOL,
      "back_to_school"),
    P("pencil-case", "קלמר", "כלי כתיבה", 2, "39.90", "12.00", 50, BACK_TO_SCHOOL,
      "back_to_school"),
    # All year, phone accessories
    P("charger", "מטען מהיר USB-C", "אביזרים לטלפון", 2, "99.00", "40.00", 9,
      confirmed=False,
      case="about to run out: reorder + urgent email; season NOT confirmed -> a low-"
           "confidence 'season not confirmed' order and the Decisions banner"),
    P("phone-case", "כיסוי לטלפון", "אביזרים לטלפון", 4, "49.00", "15.00", 120,
      case="the best seller of its type: the bundle partner"),
    P("screen-protector", "מגן מסך", "אביזרים לטלפון", 2, "39.00", "8.00", 150),
    P("earbuds", "אוזניות אלחוטיות", "אוזניות", 1, "59.00", "55.00", 40,
      case="sold at a loss: 59.00 / 1.18 = 50.00 < cost 55.00"),
    P("usb-cable", "כבל USB", "אביזרים לטלפון", 2, "29.00", "22.50", 200,
      case="thin margin: 29.00 / 1.18 = 24.58, profit 2.08 = 8.5%"),
    P("power-bank", "סוללה ניידת", "אביזרים לטלפון", 1.2, "129.00", "55.00", 35),
    P("tablet-stand", "מעמד לטאבלט", "אביזרים לטלפון", 0.6, "49.00", "34.00", 30,
      stopped_days=100,
      case="dead, no useful discount (floor 48 vs 49): a bundle with the phone case"),
    # All year, other
    P("night-light", "פנס לילה LED", "תאורה", 0.5, "117.00", "60.00", 25, stopped_days=120,
      case="dead: discount 117.00 -> 84.00 (28.2%)"),
    P("notebook", "מחברת A4", "כלי כתיבה", 2, "12.90", None, 300,
      case="no cost: no profit decision"),
    P("pen", "עט כדורי", "כלי כתיבה", 1, "9.90", None, 150, stopped_days=90,
      case="no cost and not selling: no dead-stock decision (the Costs screen asks)"),
    P("water-bottle", "בקבוק מים", "מטבח", 1.5, "59.00", "20.00", 70),
    P("mug", "ספל קרמיקה", "מטבח", 1, "35.00", "12.00", 80),
    P("wall-clock", "שעון קיר", "בית", 0.5, "99.00", "40.00", 20),
    P("candle", "נר ריחני", "בית", 1, "45.00", "15.00", 60),
    P("yoga-mat", "מחצלת יוגה", "ספורט", 0.7, "119.00", "45.00", 25),
    P("cushion", "כרית נוי", "בית", 0.8, "69.00", "25.00", 40),
    P("towel", "מגבת", "בית", 1, "39.00", "14.00", 50, confirmed=False,
      case="season not confirmed: counted in the Decisions banner"),
    P("lunch-box", "קופסת אוכל", "מטבח", 0.5, "49.00", "33.00", 40, old_cost="30.00",
      own_orders=True,
      case="supplier price rise 30.00 -> 33.00 (10%): a cost-rise card"),
    P("desk-organizer", "מארגן שולחן", "משרד", 0.4, "35.40", "24.00", 30, fees_known=True,
      own_orders=True,
      case="30.00 - 24.00 earns, but delivery 20.00 and fees 1.50 lose: stop selling"),
)  # fmt: skip


@dataclass(frozen=True)
class DemoLine:
    product: DemoProduct
    variant: int  # index into product.variants
    quantity: int


@dataclass(frozen=True)
class DemoOrder:
    number: int
    processed_at: datetime  # UTC
    lines: tuple[DemoLine, ...]


def generate_orders(
    products: tuple[DemoProduct, ...], first_day: date, last_day: date, seed: int = SEED
) -> list[DemoOrder]:
    """Every order from first_day to last_day (store-local days, both included). Pure.

    Per product and day: rate × month weight × a random 75%..125% is added to the
    product's running total, and each whole unit of it is one sale (of 1 unit; 2 units
    one time in seven), none in the last `stopped_days` days. A running total and not
    a free random count: a demo product's sales then stay even from week to week, so
    the falling-trend guard does not fire on noise (a real store's job). A day's sales
    are then put into orders of one or two lines, at random times between 09:00 and
    21:59 in the store. A product with own_orders has its own random numbers and its
    own one-line orders, made after all the others.
    """
    own = tuple(p for p in products if p.own_orders)
    products = tuple(p for p in products if not p.own_orders)
    rng = random.Random(seed)
    due = dict.fromkeys((p.handle for p in products), 0.0)
    zone = ZoneInfo(TIMEZONE)
    orders: list[DemoOrder] = []
    day = first_day
    while day <= last_day:
        sales = []
        for product in products:
            if (last_day - day).days < product.stopped_days:
                continue
            weight = product.months.get(day.month, 0.0)
            due[product.handle] += product.rate * weight * rng.uniform(0.75, 1.25)
            count = int(due[product.handle])
            due[product.handle] -= count
            for _ in range(count):
                quantity = 2 if rng.random() < 1 / 7 else 1
                sales.append(DemoLine(product, rng.randrange(len(product.variants)), quantity))
        rng.shuffle(sales)
        groups: list[list[DemoLine]] = []
        for sale in sales:
            same = groups and any(line.product == sale.product for line in groups[-1])
            if groups and len(groups[-1]) == 1 and not same and rng.random() < 0.3:
                groups[-1].append(sale)
            else:
                groups.append([sale])
        for lines in groups:
            local = datetime.combine(day, time(rng.randrange(9, 22), rng.randrange(60)), zone)
            orders.append(DemoOrder(len(orders) + 1, local.astimezone(UTC), tuple(lines)))
        day += timedelta(days=1)
    for product in own:
        rng = random.Random(f"{seed}:{product.handle}")
        owed, day = 0.0, first_day
        while day <= last_day:
            owed += product.rate * product.months.get(day.month, 0.0) * rng.uniform(0.75, 1.25)
            while owed >= 1:
                owed -= 1
                at = time(rng.randrange(9, 22), rng.randrange(60))
                local = datetime.combine(day, at, zone)
                line = DemoLine(product, rng.randrange(len(product.variants)), 1)
                orders.append(DemoOrder(len(orders) + 1, local.astimezone(UTC), (line,)))
            day += timedelta(days=1)
    orders.sort(key=lambda o: (o.processed_at, o.number))
    return orders


def demo_now(as_of: date) -> datetime:
    """The moment the jobs run: 12:00 in the store on the demo date, in UTC."""
    return datetime.combine(as_of, time(12), ZoneInfo(TIMEZONE)).astimezone(UTC)


def product_ref(product: DemoProduct) -> str:
    return f"demo://product/{product.handle}"


def variant_ref(product: DemoProduct, index: int) -> str:
    return f"demo://variant/{product.handle}/{index + 1}"


def write_demo_store(
    admin_url: str,
    account_email: str,
    as_of: date,
    days: int = HISTORY_DAYS,
    seed: int = SEED,
    products: tuple[DemoProduct, ...] = PRODUCTS,
) -> tuple[UUID, UUID]:
    """Replace the demo store and fill it, as the owner, in one transaction.

    Returns (store id, account id). Raises LookupError if the account does not exist.
    """
    last_day = as_of - timedelta(days=1)
    first_day = last_day - timedelta(days=days - 1)
    zone = ZoneInfo(TIMEZONE)
    created_at = datetime.combine(first_day - timedelta(days=30), time(9), zone)
    orders = generate_orders(products, first_day, last_day, seed)

    with psycopg.connect(admin_url) as conn:  # one transaction
        row = conn.execute(
            "SELECT id FROM core.accounts WHERE lower(email) = lower(%s)", (account_email,)
        ).fetchone()
        if row is None:
            raise LookupError(account_email)
        account_id = row[0]

        # Only the demo store itself: platform 'demo' and its own address.
        conn.execute(
            "DELETE FROM core.stores WHERE platform = %s AND platform_store_id = %s",
            (DEMO_PLATFORM, DEMO_STORE),
        )
        store_id = conn.execute(
            "INSERT INTO core.stores (platform, platform_store_id, name, currency, timezone)"
            " VALUES (%s, %s, %s, 'ILS', %s) RETURNING id",
            (DEMO_PLATFORM, DEMO_STORE, DEMO_NAME, TIMEZONE),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO core.store_members (store_id, account_id) VALUES (%s, %s)",
            (store_id, account_id),
        )
        rates = [
            VatRate(r[0], r[1])
            for r in conn.execute(
                "SELECT valid_from, rate FROM core.vat_rates WHERE country = %s", (VAT_COUNTRY,)
            )
        ]

        conn.execute(
            "INSERT INTO core.shipping_costs (store_id, cost, entered_by) VALUES (%s, %s, %s)",
            (store_id, DELIVERY_COST, account_id),
        )
        cost_changed = demo_now(as_of) - timedelta(days=COST_CHANGED_DAYS_AGO)

        variant_ids: dict[tuple[str, int], UUID] = {}
        for product in products:
            product_id = conn.execute(
                "INSERT INTO core.products (store_id, platform_id, title, product_type, status,"
                " platform_created_at, platform_updated_at)"
                " VALUES (%s, %s, %s, %s, 'ACTIVE', %s, %s) RETURNING id",
                (
                    store_id,
                    product_ref(product),
                    product.title,
                    product.product_type,
                    created_at,
                    created_at,
                ),
            ).fetchone()[0]
            for index, title in enumerate(product.variants):
                variant_id = conn.execute(
                    "INSERT INTO core.variants (store_id, product_id, platform_id, title, price,"
                    " tracked) VALUES (%s, %s, %s, %s, %s, true) RETURNING id",
                    (store_id, product_id, variant_ref(product, index), title, product.price),
                ).fetchone()[0]
                variant_ids[product.handle, index] = variant_id
                conn.execute(
                    "INSERT INTO core.variant_prices (store_id, variant_id, price, valid_from)"
                    " VALUES (%s, %s, %s, %s)",
                    (store_id, variant_id, product.price, created_at),
                )
                conn.execute(
                    "INSERT INTO core.stock_levels (store_id, variant_id, location_platform_id,"
                    " location_name, available, on_hand) VALUES (%s, %s, %s, %s, %s, %s)",
                    (store_id, variant_id, *LOCATION, product.stock, product.stock),
                )
                if product.cost is None:
                    continue
                # valid_from NULL: the first cost, also for every earlier sale. With an
                # old cost, that one ends and today's starts COST_CHANGED_DAYS_AGO ago.
                history = [(product.cost, None, None)]
                if product.old_cost is not None:
                    history = [
                        (product.old_cost, None, cost_changed),
                        (product.cost, cost_changed, None),
                    ]
                for cost, valid_from, valid_to in history:
                    conn.execute(
                        "INSERT INTO core.variant_costs (store_id, variant_id, cost, source,"
                        " valid_from, valid_to, entered_by)"
                        " VALUES (%s, %s, %s, 'manual', %s, %s, %s)",
                        (store_id, variant_id, cost, valid_from, valid_to, account_id),
                    )

        order_rows, line_rows = [], []
        for order in orders:
            order_id = uuid4()
            rate = rate_on(order.processed_at.astimezone(zone).date(), rates)
            subtotal = tax_total = Decimal("0")
            for n, line in enumerate(order.lines, start=1):
                amount = Decimal(line.product.price) * line.quantity
                tax = money(amount - amount / (1 + rate))  # prices include VAT
                subtotal += amount
                tax_total += tax
                line_rows.append(
                    (
                        store_id,
                        order_id,
                        f"demo://order/{order.number}/line/{n}",
                        variant_ids[line.product.handle, line.variant],
                        variant_ref(line.product, line.variant),
                        product_ref(line.product),
                        line.product.title,
                        line.quantity,
                        line.product.price,
                        tax,
                    )
                )
            # Only these orders say how they were delivered and paid; for every other
            # order it stays unknown (NULL), as for a store that does not report it.
            known = any(line.product.fees_known for line in order.lines)
            order_rows.append(
                (
                    order_id,
                    store_id,
                    f"demo://order/{order.number}",
                    f"#{1000 + order.number}",
                    order.processed_at,
                    order.processed_at,
                    order.processed_at,
                    subtotal,
                    tax_total,
                    subtotal,
                    1 if known else None,  # shipping lines: one delivery
                    ORDER_FEES if known else None,
                    0 if known else None,  # shipping refunded: none
                )
            )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.orders (id, store_id, platform_id, name, processed_at,"
                " platform_created_at, platform_updated_at, currency, taxes_included, is_test,"
                " financial_status, subtotal, total_discounts, shipping, shipping_tax,"
                " total_tax, total_price, total_refunded, shipping_lines, payment_fees,"
                " shipping_refunded)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, 'ILS', true, false, 'paid', %s, 0, 0, 0,"
                " %s, %s, 0, %s, %s, %s)",
                order_rows,
            )
            cur.executemany(
                "INSERT INTO core.order_lines (store_id, order_id, platform_id, variant_id,"
                " variant_platform_id, product_platform_id, title, quantity, unit_price,"
                " discount, tax) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s)",
                line_rows,
            )
    return store_id, account_id


async def run_jobs(
    store_id: UUID,
    engine: AsyncEngine,
    account_id: UUID,
    now: datetime,
    products: tuple[DemoProduct, ...] = PRODUCTS,
) -> dict:
    """The worker's jobs for one store, in order, in this process (engine: the API's role)."""
    llm = DraftLLM()  # FAKE: no network, no key
    counts: dict = {"daily_sales_rows": await rebuild_daily_sales(store_id, engine, now)}
    counts["forecast_rows"] = await rebuild_forecasts(store_id, engine)
    # Type 5: the store's own seasons (none with less than 12 full months of history).
    # The demo's learned months match the calendar's (umbrellas Nov–Mar), so the
    # decisions stay the same; back-to-school learns Jul–Sep.
    counts["store_seasons"] = await learn_store_seasons(store_id, engine, now)
    counts["seasons"] = await suggest_seasons(store_id, engine, llm, now)
    # The owner checks the Seasons screen and confirms every product's season but two
    # (the same code as the screen's button: PUT /stores/{id}/seasons/{product}); a
    # product that is not seasonal is confirmed all_year. Only a confirmed season counts
    # as known (phase-3 review C-1). The charger and the towel (confirmed=False) are
    # left for the demo: the Decisions banner shows 2, and the charger's order is a
    # low-confidence "season not confirmed" card.
    refs = {product_ref(p): p for p in products if p.confirmed}
    async with store_session(store_id, engine) as conn:
        rows = (
            await conn.execute(
                text("SELECT id, platform_id FROM core.products WHERE platform_id = ANY(:refs)"),
                {"refs": list(refs)},
            )
        ).all()
    for row in rows:
        await confirm_season(
            store_id,
            row.id,
            SeasonIn(season=refs[row.platform_id].season or "all_year"),
            account_id,
            engine,
            now,
        )
    counts["seasons_confirmed"] = len(rows)
    counts["profit"] = await refresh_profit_decisions(store_id, engine, llm, now)
    counts["reorder"] = await refresh_reorder_decisions(store_id, engine, llm, now)
    counts["dead_stock"] = await refresh_dead_stock_decisions(store_id, engine, llm, now)
    counts["promote"] = await refresh_promote_decisions(store_id, engine, llm, now)
    sender = get_email_sender(get_settings(), store_id, engine)
    counts["alerts"] = await send_urgent_alerts(store_id, engine, sender, now)
    ads = get_ads(get_settings())  # FAKE, and off unless ADS_PROVIDER is set
    if ads is not None:
        counts["ad_rows"] = await copy_ad_stats(store_id, engine, ads, now)
    return counts


async def demo_clicks(
    store_id: UUID, engine: AsyncEngine, account_id: UUID, now: datetime
) -> list[tuple[str, str, str]]:
    """FAKE owner clicks, only on the demo store, so the Evidence screen has numbers.

    The same code as the buttons (decide() records the usage event), and only on
    ask-the-owner decisions (profit, promote), so nothing in the store changes.
    Returns (status, type, product title) per click. ValueError on any other store.
    """
    async with store_session(store_id, engine) as conn:
        store = (
            await conn.execute(text("SELECT platform, platform_store_id FROM core.stores"))
        ).one()
        if (store.platform, store.platform_store_id) != (DEMO_PLATFORM, DEMO_STORE):
            raise ValueError("demo clicks are only for the demo store")
        rows = (
            await conn.execute(
                text(
                    "SELECT d.id, d.type, d.reason, p.title FROM core.decisions d"
                    " JOIN core.products p ON p.id = d.product_id"
                    " WHERE d.status = 'pending' ORDER BY p.title"
                )
            )
        ).all()
    thin = [r for r in rows if (r.type, r.reason) == ("profit", "thin_margin")][:1]
    promote = [r for r in rows if r.type == "promote"][:2]
    chosen = [(row, "approved") for row in thin + promote[:1]]
    chosen += [(row, "rejected") for row in promote[1:]]
    for row, status in chosen:
        await decide(store_id, row.id, status, account_id, engine)
        if status == "approved":  # as the approve button: "do it yourself" is noted
            await create_action(store_id, row.id, account_id, engine, now)
    return [(status, row.type, row.title) for row, status in chosen]


def summary(admin_url: str, store_id: UUID) -> tuple[list[tuple[str, str, str]], int]:
    """(pending decisions as (type, reason, product title), emails in the outbox)."""
    with psycopg.connect(admin_url) as conn:
        decisions = conn.execute(
            "SELECT d.type, coalesce(d.reason, ''), coalesce(p.title, '')"
            " FROM core.decisions d LEFT JOIN core.products p ON p.id = d.product_id"
            " WHERE d.store_id = %s AND d.status = 'pending' ORDER BY 1, 2, 3",
            (store_id,),
        ).fetchall()
        emails = conn.execute(
            "SELECT count(*) FROM core.email_outbox WHERE store_id = %s", (store_id,)
        ).fetchone()[0]
    return [tuple(row) for row in decisions], emails


async def seed(as_of: date) -> None:
    settings = get_settings()
    admin_url = os.environ["ADMIN_DATABASE_URL"]
    try:
        store_id, account_id = write_demo_store(admin_url, settings.dev_account_email, as_of)
    except LookupError:
        sys.exit(
            f"No account {settings.dev_account_email} yet. Sign up with this email"
            " on the website first (make web), then run this again."
        )
    print(f"Demo store: {DEMO_NAME} ({DEMO_STORE}), member: {settings.dev_account_email}")
    print(f"History: {HISTORY_DAYS} days ending {as_of - timedelta(days=1)}; demo date {as_of}")

    engine = create_async_engine(sqlalchemy_url(settings.database_url))
    try:
        counts = await run_jobs(store_id, engine, account_id, demo_now(as_of))
        clicks = await demo_clicks(store_id, engine, account_id, demo_now(as_of))
    finally:
        await engine.dispose()
    print(f"Jobs: {counts}")
    print("Demo clicks (FAKE, made by this script, not by an owner):")
    for status, kind, title in clicks:
        print(f"  {status}: {kind} - {title}")

    decisions, emails = summary(admin_url, store_id)
    per_kind: dict[tuple[str, str], list[str]] = {}
    for kind, reason, title in decisions:
        per_kind.setdefault((kind, reason), []).append(title)
    print(f"Pending decisions: {len(decisions)}")
    for (kind, reason), titles in sorted(per_kind.items()):
        print(f"  {kind} / {reason}: {len(titles)}  ({', '.join(titles)})")
    print(f"Emails in the outbox (FAKE, nothing sent): {emails}  (make mailbox)")
    print(f"Store id: {store_id}")
    web_port = os.environ.get("WEB_PORT") or "5173"
    print(f"Open the website (make web): http://localhost:{web_port}/?store={store_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the demo store (FAKE data).")
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        help="demo date YYYY-MM-DD: history ends the day before (default: today in the store)",
    )
    args = parser.parse_args()
    if get_settings().app_env != "development":
        sys.exit("seed-demo runs only when APP_ENV=development.")
    as_of = args.as_of or datetime.now(UTC).astimezone(ZoneInfo(TIMEZONE)).date()
    asyncio.run(seed(as_of))


if __name__ == "__main__":
    main()
