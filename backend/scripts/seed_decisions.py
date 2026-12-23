"""Fake decisions for building the decisions screen (F-0.7). DEVELOPMENT ONLY.

Run: make seed-decisions

It makes the dev account (dev@aiaxon.local, setting `dev_account_email`) a
member of a demo store, then gives that store 3 pending fake decisions.
Sign up on the website with that email first: this script does not create
accounts, because an account without a password could never log in.

Running it again REPLACES the demo store's pending decisions with the same 3,
so there are always exactly 3 pending ones. Decisions already approved or
rejected are kept.

The numbers are fixed demo numbers typed here, NOT computed by an engine.
They are decimal strings, never floats. A profit decision must name a product and
a reason (migration 0011), so the script also makes one demo product, "Demo lamp".
It uses the owner connection (ADMIN_DATABASE_URL): it creates a store and a
membership, which the API's role cannot do outside a store session.
"""

import json
import os
import sys

import psycopg

from app.config import get_settings

DEMO_PLATFORM = "shopify"
DEMO_STORE = "demo-decisions.local"
DEMO_NAME = "Demo store"


def number(name: str, value: str, unit: str) -> dict:
    return {"name": name, "value": value, "unit": unit}


FAKE_DECISIONS = [
    {
        "type": "profit",
        "reason": "loss",
        "confidence": "medium",
        # The shape of app/profit/decisions.py: 167.80 − 180.00 = −12.20; −12.20 / 167.80 -> −7.3%
        "numbers": [
            number("units_sold", "2", "units"),
            number("revenue", "167.80", "ILS"),
            number("total_cost", "180.00", "ILS"),
            number("profit", "-12.20", "ILS"),
            number("margin", "-7.3", "percent"),
            number("period_days", "30", "days"),
        ],
    },
    {
        "type": "reorder",
        "confidence": "medium",
        "numbers": [
            number("days_of_cover", "4", "days"),
            number("supplier_lead_time", "7", "days"),
            number("order_quantity", "66", "units"),
        ],
    },
    {
        "type": "dead_stock",
        "confidence": "low",
        "numbers": [
            number("days_without_sale", "60", "days"),
            number("units_in_stock", "25", "units"),
            number("lowest_sensible_price", "49.00", "ILS"),
        ],
    },
]


def seed() -> None:
    settings = get_settings()
    if settings.app_env != "development":
        sys.exit("seed-decisions runs only when APP_ENV=development.")

    with psycopg.connect(os.environ["ADMIN_DATABASE_URL"]) as conn:  # one transaction
        row = conn.execute(
            "SELECT id FROM core.accounts WHERE lower(email) = lower(%s)",
            (settings.dev_account_email,),
        ).fetchone()
        if row is None:
            sys.exit(
                f"No account {settings.dev_account_email} yet. Sign up with this email"
                " on the website first (make web), then run this again."
            )
        account_id = row[0]

        # The demo store (created once, found on the next runs).
        store_id = conn.execute(
            "INSERT INTO core.stores (platform, platform_store_id, name) VALUES (%s, %s, %s)"
            " ON CONFLICT (platform, platform_store_id) DO UPDATE SET name = EXCLUDED.name"
            " RETURNING id",
            (DEMO_PLATFORM, DEMO_STORE, DEMO_NAME),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO core.store_members (store_id, account_id) VALUES (%s, %s)"
            " ON CONFLICT DO NOTHING",
            (store_id, account_id),
        )

        # The product of the profit decision (created once, found on the next runs).
        product_id = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, 'demo-lamp', 'Demo lamp', 'ACTIVE')"
            " ON CONFLICT (store_id, platform_id) DO UPDATE SET title = EXCLUDED.title"
            " RETURNING id",
            (store_id,),
        ).fetchone()[0]

        # Replace the pending ones; approved / rejected decisions stay.
        removed = conn.execute(
            "DELETE FROM core.decisions WHERE store_id = %s AND status = 'pending'",
            (store_id,),
        ).rowcount
        # One minute apart, so the list (newest first) is always profit, reorder, dead_stock.
        for minutes_ago, decision in enumerate(FAKE_DECISIONS):
            is_profit = decision["type"] == "profit"  # only it is about one product
            conn.execute(
                "INSERT INTO core.decisions (store_id, type, numbers, confidence, created_at,"
                " product_id, reason)"
                " VALUES (%s, %s, %s, %s, now() - make_interval(mins => %s), %s, %s)",
                (
                    store_id,
                    decision["type"],
                    json.dumps(decision["numbers"]),  # a list: keeps the reading order
                    decision["confidence"],
                    minutes_ago,
                    product_id if is_profit else None,
                    decision.get("reason"),
                ),
            )

    print(f"Demo store: {DEMO_NAME} ({DEMO_STORE}), member: {settings.dev_account_email}")
    print(f"Replaced {removed} pending decision(s) with {len(FAKE_DECISIONS)} fake pending ones.")
    print(f"Store id: {store_id}")
    print(f"List them: curl http://localhost:<API_PORT>/stores/{store_id}/decisions")
    # ?store= makes the website show this store even if the dev account has other stores.
    web_port = os.environ.get("WEB_PORT") or "5173"
    print(f"Open the website (make web): http://localhost:{web_port}/?store={store_id}")


if __name__ == "__main__":
    seed()
