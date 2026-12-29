"""The Promote screen's API (M-4.1..M-4.3) on a real database (aiaxon_test, the API's
role). Alice is a member of store A, Bob of store B.

NOW = 2026-12-29 10:00 UTC, today 2026-12-29 in Jerusalem. VAT 18%.

Hand numbers:
  lamp 118.00 incl. VAT -> 118 x 0.18 / 1.18 = 18.00 VAT -> 100.00; cost 60 -> 40.00 a unit.
    budget 100 -> 100 / 40 = 2.5 -> 3 extra sales, profit from the 4th (intent §6).
    budget 120 -> 3.00 exactly -> 3, profit from the 4th.
  earbuds 59.00 -> 50.00 - cost 55 = -5.00: no break-even, never "infinite sales".
  ad on the lamp 12-11..12-20; before 12-01..12-10 at 2 a day (net 40.00 a day),
    during 3 a day (net 60.00) except 3 stock-out days (12-18..12-20, 0 sold):
    during = 21 / 7 usable days = 3.00 a day -> +1.00, +50.0%.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_engine, sqlalchemy_url
from app.llm.base import LLMError
from app.llm.fake import FakeLLM
from app.main import app
from app.promote.routes import get_ad_llm
from app.stats.routes import get_now
from tests.test_dead_stock_decisions_job import Catalogue
from tests.test_store_isolation import app_connection

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 29)


@pytest.fixture
def shop(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        a = Catalogue(conn, two_stores.store_a)
        two_stores.lamp = a.product("מנורת שולחן")
        two_stores.lamp_v = a.variant(two_stores.lamp, "118.00", "60", 50)
        two_stores.earbuds = a.product("אוזניות")
        a.variant(two_stores.earbuds, "59.00", "55", 40)
        two_stores.vase = a.product("אגרטל")
        a.variant(two_stores.vase, "200.00", None, 5)
        two_stores.pack = a.product("מארז 3 כוסות")
        a.variant(two_stores.pack, "49.00", "10", 30)
        # Two sizes: 117.00 / cost 60 and 99.00 / cost 50 (fix round 1, I1).
        two_stores.shirt = a.product("חולצה")
        two_stores.shirt_l = a.variant(two_stores.shirt, "117.00", "60", 10)
        two_stores.shirt_s = a.variant(two_stores.shirt, "99.00", "50", 10)
        # Two sizes with the same price and cost: no need to choose.
        two_stores.cap = a.product("כובע")
        two_stores.cap_a = a.variant(two_stores.cap, "118.00", "60", 5)
        a.variant(two_stores.cap, "118.00", "60", 5)
        b = Catalogue(conn, two_stores.store_b)
        two_stores.b_lamp = b.product("B lamp")
        b.variant(two_stores.b_lamp, "118.00", "60", 50)
    return two_stores


@pytest.fixture
def client(test_db, shop, log_in):
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as test_client:
        log_in(test_client, shop.alice)
        yield test_client
    app.dependency_overrides.clear()


def url(shop, path, store=None):
    return f"/stores/{store or shop.store_a}/promote/{path}"


# ---- break-even ---------------------------------------------------------------------


def test_the_intent_example_100_at_40(client, shop):
    answer = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.lamp), "budget": "100"}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "product_id": str(shop.lamp),
        "variant_id": str(shop.lamp_v),
        "variant_title": "Default Title",
        "budget": "100.00",
        "price_with_vat": "118.00",
        "price_without_vat": "100.00",
        "cost": "60.00",
        "profit_per_unit": "40.00",
        "units_needed": 3,
        "exact_ratio": "2.50",
        "profit_starts_at_unit": 4,
        "can_promise": False,
    }


def test_120_at_40_is_exactly_3_and_a_comma_budget_works(client, shop):
    body = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.lamp), "budget": "120,00"}
    ).json()
    assert (body["units_needed"], body["exact_ratio"], body["profit_starts_at_unit"]) == (
        3,
        "3.00",
        4,
    )


@pytest.mark.parametrize(
    ("budget", "code"),
    [
        ("0", "budget_not_positive"),
        ("-5", "budget_negative"),
        ("1000000", "budget_too_large"),
        ("abc", "budget_invalid"),
        ("10.555", "budget_too_many_decimals"),
    ],
)
def test_a_bad_budget_is_refused_with_a_code(client, shop, budget, code):
    answer = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.lamp), "budget": budget}
    )
    assert (answer.status_code, answer.json()["detail"]) == (422, code)


def test_a_json_number_budget_is_refused(client, shop):
    answer = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.lamp), "budget": 100}
    )
    assert answer.status_code == 422


def test_no_profit_per_unit_means_no_break_even(client, shop):
    answer = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.earbuds), "budget": "100"}
    )
    assert (answer.status_code, answer.json()["detail"]) == (409, "no_profit_per_unit")


def test_no_cost_means_no_break_even(client, shop):
    answer = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.vase), "budget": "100"}
    )
    assert (answer.status_code, answer.json()["detail"]) == (409, "cost_missing")


def test_another_stores_product_or_store_is_not_found(client, shop):
    body = {"product_id": str(shop.b_lamp), "budget": "100"}
    answer = client.post(url(shop, "break-even"), json=body)
    assert (answer.status_code, answer.json()["detail"]) == (404, "product_not_found")
    answer = client.post(url(shop, "break-even", store=shop.store_b), json=body)
    assert (answer.status_code, answer.json()["detail"]) == (404, "store_not_found")


def test_variants_with_different_prices_or_costs_must_be_chosen(client, shop):
    """Fix round 1 (I1): never pair one size's price with another size's cost."""
    body = {"product_id": str(shop.shirt), "budget": "100"}
    answer = client.post(url(shop, "break-even"), json=body)
    assert (answer.status_code, answer.json()["detail"]) == (409, "choose_variant")


def test_the_chosen_variant_uses_its_own_price_and_cost(client, shop):
    # L: 117.00 - 17.85 VAT = 99.15 - 60 = 39.15 -> 100 / 39.15 = 2.554 -> 2.55, 3 sales, 4th
    body = {"product_id": str(shop.shirt), "variant_id": str(shop.shirt_l), "budget": "100"}
    big = client.post(url(shop, "break-even"), json=body).json()
    assert (big["price_with_vat"], big["cost"], big["profit_per_unit"]) == (
        "117.00",
        "60.00",
        "39.15",
    )
    assert (big["units_needed"], big["exact_ratio"], big["profit_starts_at_unit"]) == (3, "2.55", 4)
    assert big["variant_id"] == str(shop.shirt_l)
    # S: 99.00 - 15.10 VAT = 83.90 - 50 = 33.90 -> 100 / 33.90 = 2.95 -> 3 sales, 4th
    body["variant_id"] = str(shop.shirt_s)
    small = client.post(url(shop, "break-even"), json=body).json()
    assert (small["price_with_vat"], small["cost"], small["profit_per_unit"]) == (
        "99.00",
        "50.00",
        "33.90",
    )
    assert (small["units_needed"], small["exact_ratio"]) == (3, "2.95")


def test_variants_with_the_same_price_and_cost_need_no_choice(client, shop):
    answer = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.cap), "budget": "100"}
    )
    assert answer.status_code == 200, answer.text
    assert (answer.json()["profit_per_unit"], answer.json()["units_needed"]) == ("40.00", 3)


def test_a_variant_of_another_product_is_not_found(client, shop):
    body = {"product_id": str(shop.shirt), "variant_id": str(shop.lamp_v), "budget": "100"}
    answer = client.post(url(shop, "break-even"), json=body)
    assert (answer.status_code, answer.json()["detail"]) == (404, "variant_not_found")


def test_the_profit_is_rounded_down_before_the_break_even(client, shop, test_db):
    """Net 100.00, cost 59.995 -> 40.005 -> 40.00 (down): budget 40.01 needs 2 sales, not 1."""
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.variant_costs SET cost = 59.995 WHERE variant_id = %s", (shop.lamp_v,)
        )
    body = client.post(
        url(shop, "break-even"), json={"product_id": str(shop.lamp), "budget": "40.01"}
    ).json()
    assert (body["profit_per_unit"], body["units_needed"]) == ("40.00", 2)


def test_the_products_list_names_the_variants(client, shop):
    shirt = next(p for p in client.get(url(shop, "products")).json() if p["title"] == "חולצה")
    assert {(v["variant_id"], v["price"]) for v in shirt["variants"]} == {
        (str(shop.shirt_l), "117.00"),
        (str(shop.shirt_s), "99.00"),
    }


# ---- ad text ------------------------------------------------------------------------


def test_the_draft_ad_text_names_the_product_and_its_price(client, shop):
    answer = client.post(url(shop, "ad-text"), json={"product_id": str(shop.lamp)})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert "מנורת שולחן" in body["text"] and "118.00" in body["text"]
    assert (body["missing"], body["can_promise"]) == (["photos"], False)


def test_digits_in_the_title_are_allowed(client, shop):
    answer = client.post(url(shop, "ad-text"), json={"product_id": str(shop.pack)})
    assert answer.status_code == 200, answer.text
    assert "מארז 3 כוסות" in answer.json()["text"]


@pytest.mark.parametrize(
    "reply",
    [
        "מנורה ב-118.00 ₪, שביעות רצון מובטחת!",  # a promise
        "This lamp will earn you money at 118.00",  # a promise
        "מנורה ב-99 ₪ בלבד",  # 99 is not the code's number
    ],
)
def test_a_text_with_a_promise_or_an_invented_number_is_refused(client, shop, reply):
    llm = FakeLLM(reply)
    app.dependency_overrides[get_ad_llm] = lambda: llm
    answer = client.post(url(shop, "ad-text"), json={"product_id": str(shop.lamp)})
    assert (answer.status_code, answer.json()["detail"]) == (422, "ad_text_refused")
    # The title went in its own field, marked as untrusted.
    (prompt,) = llm.prompts
    assert '"untrusted_product_title": "מנורת שולחן"' in prompt


def test_an_llm_failure_is_a_502_without_its_message(client, shop):
    class Broken:
        async def complete(self, prompt):
            raise LLMError("secret-ish message")

    app.dependency_overrides[get_ad_llm] = lambda: Broken()
    answer = client.post(url(shop, "ad-text"), json={"product_id": str(shop.lamp)})
    assert (answer.status_code, answer.json()["detail"]) == (502, "llm_failed")


def test_ad_text_for_another_stores_product_is_not_found(client, shop):
    answer = client.post(url(shop, "ad-text"), json={"product_id": str(shop.b_lamp)})
    assert answer.status_code == 404


# ---- ad periods and before / during -------------------------------------------------


def add_days(test_db, shop, first, count, units, status="in_stock"):
    with psycopg.connect(test_db.admin) as conn:
        for n in range(count):
            conn.execute(
                "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day,"
                " units_sold, orders, net_sales, units_returned, returns_value,"
                " stock_status, store_closed) VALUES (%s, %s, %s, %s, %s, %s, %s, 0, 0, %s, false)",
                (
                    shop.store_a,
                    shop.lamp_v,
                    shop.lamp,
                    first + timedelta(days=n),
                    units,
                    units,
                    units * 20,
                    status,
                ),
            )


def mark(client, shop, **changes):
    body = {"product_id": str(shop.lamp), "starts_on": "2026-12-11", "ends_on": "2026-12-20"}
    body.update(changes)
    return client.post(url(shop, "ad-periods"), json=body)


def test_mark_list_compare_and_delete_an_ad(client, shop, test_db):
    add_days(test_db, shop, date(2026, 12, 1), 10, 2)
    add_days(test_db, shop, date(2026, 12, 11), 7, 3)
    add_days(test_db, shop, date(2026, 12, 18), 3, 0, status="out_of_stock")

    made = mark(client, shop, budget="150", note_code="instagram")
    assert made.status_code == 201, made.text
    period = made.json()
    assert (period["product_title"], period["budget"], period["note_code"]) == (
        "מנורת שולחן",
        "150.00",
        "instagram",
    )
    assert period["still_running"] is False
    assert [p["id"] for p in client.get(url(shop, "ad-periods")).json()] == [period["id"]]

    compared = client.get(url(shop, f"ad-periods/{period['id']}/compare"))
    assert compared.status_code == 200, compared.text
    c = compared.json()
    assert c["before"] == {
        "first": "2026-12-01",
        "last": "2026-12-10",
        "days": 10,
        "usable_days": 10,
        "unusable_days": 0,
        "units_per_day": "2.00",
        "net_sales_per_day": "40.00",
    }
    assert c["during"] == {
        "first": "2026-12-11",
        "last": "2026-12-20",
        "days": 10,
        "usable_days": 7,  # the 3 stock-out days are left out, and said
        "unusable_days": 3,
        "units_per_day": "3.00",
        "net_sales_per_day": "60.00",
    }
    assert c["difference"] == {
        "units_per_day": "1.00",
        "units_percent": "50.0",
        "net_sales_per_day": "20.00",
        "net_sales_percent": "50.0",
    }
    assert c["can_promise"] is False

    assert client.delete(url(shop, f"ad-periods/{period['id']}")).status_code == 204
    again = client.delete(url(shop, f"ad-periods/{period['id']}"))
    assert (again.status_code, again.json()["detail"]) == (404, "ad_period_not_found")
    assert client.get(url(shop, "ad-periods")).json() == []


def test_an_ad_still_running_is_compared_up_to_yesterday(client, shop, test_db):
    add_days(test_db, shop, date(2026, 12, 18), 11, 2)  # 12-18 .. 12-28
    period = mark(client, shop, starts_on="2026-12-24", ends_on="2027-01-10").json()
    assert period["still_running"] is True
    c = client.get(url(shop, f"ad-periods/{period['id']}/compare")).json()
    # during 12-24..12-28 (5 days, yesterday is 12-28); before 12-19..12-23
    assert (c["during"]["first"], c["during"]["last"], c["during"]["days"]) == (
        "2026-12-24",
        "2026-12-28",
        5,
    )
    assert (c["before"]["first"], c["before"]["last"]) == ("2026-12-19", "2026-12-23")
    assert c["difference"]["units_percent"] == "0.0"


def test_an_ad_that_starts_today_has_nothing_to_compare_yet(client, shop):
    period = mark(client, shop, starts_on="2026-12-29", ends_on="2026-12-31").json()
    c = client.get(url(shop, f"ad-periods/{period['id']}/compare")).json()
    assert (c["before"]["days"], c["during"]["days"]) == (0, 0)
    assert c["difference"]["units_per_day"] is None


def test_a_variant_out_of_stock_makes_the_products_day_unusable(client, shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        variant = conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, %s, 'L', 118, true) RETURNING id",
            (shop.store_a, shop.lamp, f"v-{uuid4()}"),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day, units_sold,"
            " orders, net_sales, units_returned, returns_value, stock_status, store_closed)"
            " VALUES (%s, %s, %s, '2026-12-15', 0, 0, 0, 0, 0, 'likely_out', false)",
            (shop.store_a, variant, shop.lamp),
        )
    add_days(test_db, shop, date(2026, 12, 1), 20, 2)
    period = mark(client, shop).json()
    c = client.get(url(shop, f"ad-periods/{period['id']}/compare")).json()
    assert (c["during"]["usable_days"], c["during"]["unusable_days"]) == (9, 1)


@pytest.mark.parametrize(
    ("changes", "status", "code"),
    [
        ({"starts_on": "2026-12-30", "ends_on": "2027-01-05"}, 422, "starts_in_future"),
        ({"starts_on": "2026-12-20", "ends_on": "2026-12-11"}, 422, "ends_before_starts"),
        ({"starts_on": "2025-12-01", "ends_on": "2026-12-20"}, 422, "too_long"),
        ({"starts_on": "0001-01-01", "ends_on": "0001-01-01"}, 422, "starts_too_early"),
        ({"budget": "0"}, 422, "budget_not_positive"),
        ({"budget": "abc"}, 422, "budget_invalid"),
    ],
)
def test_a_wrong_ad_period_is_refused(client, shop, changes, status, code):
    answer = mark(client, shop, **changes)
    assert (answer.status_code, answer.json()["detail"]) == (status, code)


def test_a_note_is_a_code_never_free_text(client, shop):
    assert mark(client, shop, note_code="my secret campaign").status_code == 422


def test_an_ad_period_for_another_stores_product_is_refused(client, shop):
    answer = mark(client, shop, product_id=str(shop.b_lamp))
    assert (answer.status_code, answer.json()["detail"]) == (404, "product_not_found")


def test_store_b_cannot_read_change_or_delete_store_as_ad_periods(client, shop, test_db):
    period = mark(client, shop).json()
    with app_connection(test_db, store_id=shop.store_b) as conn:
        assert conn.execute("SELECT count(*) FROM core.ad_periods").fetchone()[0] == 0
        deleted = conn.execute("DELETE FROM core.ad_periods WHERE id = %s", (period["id"],))
        assert deleted.rowcount == 0
    with app_connection(test_db, store_id=shop.store_b) as conn:
        with pytest.raises(psycopg.Error):  # RLS: a row for store A is refused
            conn.execute(
                "INSERT INTO core.ad_periods (store_id, product_id, starts_on, ends_on)"
                " VALUES (%s, %s, '2026-12-01', '2026-12-02')",
                (shop.store_a, shop.lamp),
            )
    with app_connection(test_db, store_id=shop.store_a) as conn:
        with pytest.raises(InsufficientPrivilege):  # no UPDATE for the API: delete + mark
            conn.execute("UPDATE core.ad_periods SET budget = 1")
    # Bob (store B) asking for store A's periods: the store is not his.
    client.cookies.clear()
    assert client.get(url(shop, "ad-periods")).status_code in (401, 404)


def test_a_compare_of_another_stores_period_is_not_found(client, shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        b_period = conn.execute(
            "INSERT INTO core.ad_periods (store_id, product_id, starts_on, ends_on)"
            " VALUES (%s, %s, '2026-12-01', '2026-12-02') RETURNING id",
            (shop.store_b, shop.b_lamp),
        ).fetchone()[0]
    answer = client.get(url(shop, f"ad-periods/{b_period}/compare"))
    assert (answer.status_code, answer.json()["detail"]) == (404, "ad_period_not_found")


def test_the_products_list_is_this_stores_active_products(client, shop):
    titles = {p["title"] for p in client.get(url(shop, "products")).json()}
    assert titles == {"מנורת שולחן", "אוזניות", "אגרטל", "מארז 3 כוסות", "חולצה", "כובע"}


# ---- the database rules -------------------------------------------------------------


def test_number_names_may_hold_digits_after_the_first_character(test_db, shop):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, reason, numbers, confidence)"
            " VALUES (%s, 'promote', %s, 'promote',"
            ' \'[{"name": "units_sold_30d", "value": "60", "unit": "units"}]\', \'medium\')',
            (shop.store_a, shop.lamp),
        )
    with psycopg.connect(test_db.admin) as conn, pytest.raises(CheckViolation):
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, reason, numbers, confidence)"
            " VALUES (%s, 'promote', %s, 'promote',"
            ' \'[{"name": "30d", "value": "60", "unit": "units"}]\', \'medium\')',
            (shop.store_a, shop.earbuds),
        )


def test_approving_a_promote_decision_only_asks_the_owner(client, shop, test_db):
    """Intent §11 stage 0: the system never runs an ad; approve = "ask the owner"."""
    with psycopg.connect(test_db.admin) as conn:
        decision = conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, reason, numbers, confidence)"
            " VALUES (%s, 'promote', %s, 'promote', '[]', 'medium') RETURNING id",
            (shop.store_a, shop.lamp),
        ).fetchone()[0]
    answer = client.post(f"/stores/{shop.store_a}/decisions/{decision}/approve")
    assert answer.status_code == 200, answer.text
    action = answer.json()["action"]
    assert (action["kind"], action["status"]) == ("ask_owner", "waiting_owner")
    with psycopg.connect(test_db.admin) as conn:
        price = conn.execute(
            "SELECT price FROM core.variants WHERE id = %s", (shop.lamp_v,)
        ).fetchone()[0]
    assert str(price) == "118.0000"  # nothing in the store changed
