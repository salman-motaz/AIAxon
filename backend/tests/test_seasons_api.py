"""The Seasons screen's API (S-3.1): list, suggest, confirm, lead time per product,
and RLS on core.product_seasons and core.product_lead_times."""

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url, store_session
from app.jobs import SUGGEST_SEASONS, get_job_queue
from app.main import app
from app.settings.store_settings import load_lead_times
from app.worker import JOBS
from tests.test_costs_api import add_variant, clients  # noqa: F401  (a fixture used by name)
from tests.test_store_isolation import app_connection, ids


class Queue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, function, *args, **kwargs):
        self.jobs.append((function, args[0], kwargs.get("_job_id")))


@pytest.fixture
def queue():
    queue = Queue()
    app.dependency_overrides[get_job_queue] = lambda: queue
    yield queue  # `clients` clears all overrides at the end


def url(store_id, rest=""):
    return f"/stores/{store_id}/seasons{rest}"


def lead_url(store_id, product_id):
    return f"/stores/{store_id}/products/{product_id}/lead-time"


def suggest_row(test_db, store_id, product_id, season):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.product_seasons"
            " (store_id, product_id, season, source, status, suggested_season)"
            " VALUES (%s, %s, %s, 'llm', 'suggested', %s)",
            (store_id, product_id, season, season),
        )


def test_every_product_with_its_season_or_none(clients, two_stores, test_db):  # noqa: F811
    umbrella, _ = add_variant(test_db, two_stores.store_a, "Umbrella")
    charger, _ = add_variant(test_db, two_stores.store_a, "Charger")
    add_variant(test_db, two_stores.store_a, "Gone", deleted=True)
    add_variant(test_db, two_stores.store_b, "Other store")
    suggest_row(test_db, two_stores.store_a, umbrella, "winter")

    body = clients(two_stores.alice).get(url(two_stores.store_a)).json()

    nothing = {"season": None, "status": None, "source": None, "suggested_season": None}
    assert body == {
        "default_lead_time_days": 7,
        "unconfirmed_count": 2,  # the umbrella is only suggested, the charger has none
        "products": [
            {
                "product_id": str(charger),
                "title": "Charger",
                "product_type": "",
                **nothing,
                "lead_time_days": None,
                "learned": None,
            },
            {
                "product_id": str(umbrella),
                "title": "Umbrella",
                "product_type": "",
                "season": "winter",
                "status": "suggested",
                "source": "llm",
                "suggested_season": "winter",
                "lead_time_days": None,
                "learned": None,
            },
        ],
    }


def test_a_product_shows_its_season_learned_in_this_store(clients, two_stores, test_db):  # noqa: F811
    """S-5.2: "in this store, sales rise ×1.80 in Nov–Feb": the months and the uplift
    come from mart.store_seasons; another store's row is never shown."""
    umbrella, _ = add_variant(test_db, two_stores.store_a, "Umbrella")
    other, _ = add_variant(test_db, two_stores.store_b, "Umbrella B")
    with psycopg.connect(test_db.admin) as conn:
        for store, product in ((two_stores.store_a, umbrella), (two_stores.store_b, other)):
            conn.execute(
                "INSERT INTO mart.store_seasons (store_id, product_id, season_start_month,"
                " season_end_month, uplift, months_of_history, made_on)"
                " VALUES (%s, %s, 11, 2, 1.80, 14, '2027-03-05')",
                (store, product),
            )
    body = clients(two_stores.alice).get(url(two_stores.store_a)).json()
    (product,) = body["products"]
    assert product["learned"] == {
        "start_month": 11,
        "end_month": 2,
        "uplift": "1.80",
        "months_of_history": 14,
    }


def test_the_owner_confirms_or_corrects(clients, two_stores, test_db):  # noqa: F811
    umbrella, _ = add_variant(test_db, two_stores.store_a, "Umbrella")
    charger, _ = add_variant(test_db, two_stores.store_a, "Charger")
    suggest_row(test_db, two_stores.store_a, umbrella, "winter")
    alice = clients(two_stores.alice)

    corrected = alice.put(url(two_stores.store_a, f"/{umbrella}"), json={"season": "all_year"})
    assert corrected.status_code == 200
    assert corrected.json() == {
        "product_id": str(umbrella),
        "season": "all_year",
        "status": "confirmed",
        "source": "owner",
        "suggested_season": "winter",  # what the LLM said stays on record
    }
    # A product with no suggestion can be tagged by hand too.
    tagged = alice.put(url(two_stores.store_a, f"/{charger}"), json={"season": "summer"})
    assert (tagged.json()["status"], tagged.json()["suggested_season"]) == ("confirmed", None)


def test_an_unknown_season_or_product_is_refused(clients, two_stores, test_db):  # noqa: F811
    umbrella, _ = add_variant(test_db, two_stores.store_a, "Umbrella")
    theirs, _ = add_variant(test_db, two_stores.store_b, "Umbrella B")
    alice = clients(two_stores.alice)
    bad = alice.put(url(two_stores.store_a, f"/{umbrella}"), json={"season": "spring"})
    assert (bad.status_code, bad.json()) == (422, {"detail": "invalid_season"})
    # Store B's product id under store A: not found, and nothing is written.
    other = alice.put(url(two_stores.store_a, f"/{theirs}"), json={"season": "winter"})
    assert (other.status_code, other.json()) == (404, {"detail": "product_not_found"})
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT count(*) FROM core.product_seasons").fetchone() == (0,)


def test_suggest_queues_the_job(clients, two_stores, queue):  # noqa: F811
    response = clients(two_stores.alice).post(url(two_stores.store_a, "/suggest"))
    assert (response.status_code, response.json()) == (202, {"queued": True})
    store = str(two_stores.store_a)
    assert queue.jobs == [(SUGGEST_SEASONS, store, f"{SUGGEST_SEASONS}:{store}")]
    assert SUGGEST_SEASONS in [job.__name__ for job in JOBS]


def test_non_member_gets_404(clients, two_stores, test_db, queue):  # noqa: F811
    umbrella, _ = add_variant(test_db, two_stores.store_a, "Umbrella")
    bob = clients(two_stores.bob)
    store = two_stores.store_a
    assert bob.get(url(store)).status_code == 404
    assert bob.post(url(store, "/suggest")).status_code == 404
    assert bob.put(url(store, f"/{umbrella}"), json={"season": "winter"}).status_code == 404
    assert bob.put(lead_url(store, umbrella), json={"lead_time_days": 3}).status_code == 404
    assert bob.delete(lead_url(store, umbrella)).status_code == 404
    assert queue.jobs == []


@pytest.mark.anyio
async def test_lead_time_per_product(clients, two_stores, test_db):  # noqa: F811
    umbrella, _ = add_variant(test_db, two_stores.store_a, "Umbrella")
    theirs, _ = add_variant(test_db, two_stores.store_b, "Umbrella B")
    alice = clients(two_stores.alice)
    store = two_stores.store_a

    assert alice.put(lead_url(store, umbrella), json={"lead_time_days": 21}).status_code == 204
    assert alice.put(lead_url(store, umbrella), json={"lead_time_days": 3}).status_code == 204
    assert alice.get(url(store)).json()["products"][0]["lead_time_days"] == 3
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    async with store_session(store, engine) as conn:
        assert await load_lead_times(conn) == {umbrella: 3}
    await engine.dispose()

    for bad in (0, 366):
        refused = alice.put(lead_url(store, umbrella), json={"lead_time_days": bad})
        assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_lead_time_days"})
    assert alice.put(lead_url(store, theirs), json={"lead_time_days": 3}).status_code == 404

    assert alice.delete(lead_url(store, umbrella)).status_code == 204
    assert alice.get(url(store)).json()["products"][0]["lead_time_days"] is None
    assert alice.delete(lead_url(store, umbrella)).status_code == 204  # already gone: fine


@pytest.mark.parametrize(
    ("table", "columns", "values"),
    [
        ("core.product_seasons", "season, source, status", "'winter', 'owner', 'confirmed'"),
        ("core.product_lead_times", "lead_time_days", "5"),
    ],
)
def test_store_a_cannot_read_or_write_store_b_rows(test_db, two_stores, table, columns, values):
    """Row-Level Security on the two product tables, as the API's own database role."""
    products = {}
    for store, name in ((two_stores.store_a, "a"), (two_stores.store_b, "b")):
        products[name], _ = add_variant(test_db, store, f"Umbrella {name}")
        with psycopg.connect(test_db.admin) as conn:
            conn.execute(
                f"INSERT INTO {table} (store_id, product_id, {columns}) VALUES (%s, %s, {values})",
                (store, products[name]),
            )
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, f"SELECT store_id FROM {table}") == {two_stores.store_a}
        deleted = conn.execute(f"DELETE FROM {table} WHERE store_id = %s", (two_stores.store_b,))
        assert deleted.rowcount == 0
        conn.execute(f"DELETE FROM {table}")  # its own row only
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                f"INSERT INTO {table} (store_id, product_id, {columns}) VALUES (%s, %s, {values})",
                (two_stores.store_b, products["b"]),
            )
        conn.rollback()


def test_unconfirmed_count_for_the_decisions_banner(clients, two_stores, test_db):  # noqa: F811
    """Phase-3 review I-1: the products whose season the owner has not confirmed, among
    those the reorder decisions read (ACTIVE, in the store, not our own bundles)."""
    a = two_stores.store_a
    umbrella, _ = add_variant(test_db, a, "Umbrella")  # suggested only: counts
    charger, _ = add_variant(test_db, a, "Charger")  # confirmed: does not count
    mystery, _ = add_variant(test_db, a, "Mystery")  # asked, no answer: counts
    add_variant(test_db, a, "Plain")  # no row: counts
    add_variant(test_db, a, "Gone", deleted=True)  # deleted: not counted
    add_variant(test_db, two_stores.store_b, "Other store")  # store B: never
    suggest_row(test_db, a, umbrella, "winter")
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.product_seasons (store_id, product_id, season, source, status)"
            " VALUES (%s, %s, 'all_year', 'owner', 'confirmed')",
            (a, charger),
        )
        conn.execute(
            "INSERT INTO core.product_seasons (store_id, product_id, season, source, status,"
            " suggest_attempted_at) VALUES (%s, %s, NULL, 'llm', 'suggested', now())",
            (a, mystery),
        )
        bundle = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status, tags)"
            " VALUES (%s, 'p-bundle', 'Bundle', 'ACTIVE', ARRAY['aiaxon-bundle'])"
            " RETURNING id",
            (a,),
        ).fetchone()[0]
        draft = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, 'p-draft', 'Draft', 'DRAFT') RETURNING id",
            (a,),
        ).fetchone()[0]
    body = clients(two_stores.alice).get(url(a)).json()
    assert body["unconfirmed_count"] == 3
    rows = {p["product_id"]: p for p in body["products"]}
    # The "no answer" row reads as no tag at all.
    assert {k: rows[str(mystery)][k] for k in ("season", "status", "source")} == {
        "season": None,
        "status": None,
        "source": None,
    }
    assert str(bundle) in rows and str(draft) in rows  # listed, but not counted
