"""Fake decisions for building the decisions screen (F-0.7). DEVELOPMENT ONLY.

Run: make seed-decisions

It makes the dev account (dev@aiaxon.local, setting `dev_account_email`) a
member of a demo store, then gives that store 3 pending fake decisions.
Sign up on the website with that email first: this script does not create
accounts, because an account without a password could never log in.

Running it again REPLACES the demo store's pending decisions with the same 3,
so there are always exactly 3 pending ones. Decisions already approved or
rejected are kept.

The numbers are fixed demo numbers typed here, NOT computed by an engine
(the profit engine is M-2.1). They are decimal strings, never floats.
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
        "confidence": "high",
        # 117 / 1.18 = 99.1525... -> 99.15 (half-up, 2 places); 99.15 - 85.00 = 14.15
        "numbers": [
            number("price_with_vat", "117.00", "ILS"),
            number("price_without_vat", "99.15", "ILS"),
            number("cost", "85.00", "ILS"),
            number("profit_per_unit", "14.15", "ILS"),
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

        # Replace the pending ones; approved / rejected decisions stay.
        removed = conn.execute(
            "DELETE FROM core.decisions WHERE store_id = %s AND status = 'pending'",
            (store_id,),
        ).rowcount
        # One minute apart, so the list (newest first) is always profit, reorder, dead_stock.
        for minutes_ago, decision in enumerate(FAKE_DECISIONS):
            conn.execute(
                "INSERT INTO core.decisions (store_id, type, numbers, confidence, created_at)"
                " VALUES (%s, %s, %s, %s, now() - make_interval(mins => %s))",
                (
                    store_id,
                    decision["type"],
                    json.dumps(decision["numbers"]),  # a list: keeps the reading order
                    decision["confidence"],
                    minutes_ago,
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
