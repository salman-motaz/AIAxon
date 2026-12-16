"""Inviting members (M-1.2): a member invites someone by email, sends them the link,
and the invited person joins the store with the same permissions (intent §3).

Real database (aiaxon_test). Alice is a member of store A, Bob of store B
(`two_stores` in conftest.py). Each person has their own TestClient, so each
has their own session cookie.
"""

import hashlib
import threading
import time
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db import get_engine, sqlalchemy_url
from app.main import app
from tests.test_store_isolation import app_connection

APP_URL = "http://app.example"
PASSWORD = "correct horse battery"


@pytest.fixture
def clients(test_db, two_stores, log_in):
    """clients(account_id=None): a new API client, logged in as that account if given."""
    settings = get_settings().model_copy(update={"app_env": "test", "app_base_url": APP_URL})
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    opened = []

    def make(account_id=None):
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        if account_id:
            log_in(client, account_id)
        return client

    yield make
    for client in opened:
        client.__exit__(None, None, None)
    app.dependency_overrides.clear()


@pytest.fixture
def alice(clients, two_stores):
    return clients(two_stores.alice)


@pytest.fixture
def bob(clients, two_stores):
    return clients(two_stores.bob)


def invite(client, store_id, email="carol@example.com"):
    return client.post(f"/stores/{store_id}/invites", json={"email": email})


def invite_value(link: str) -> str:
    """The "<store_id>.<token>" part of an invite link."""
    return parse_qs(urlsplit(link).query)["invite"][0]


def sign_up(clients, email="carol@example.com"):
    """A new person signs up for real (POST /auth/signup) and stays logged in."""
    client = clients()
    response = client.post("/auth/signup", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200
    return client


def accept(client, value):
    return client.post("/invites/accept", json={"invite": value})


def preview(client, value):
    return client.post("/invites/preview", json={"invite": value})


@contextmanager
def admin(test_db):
    with psycopg.connect(test_db.admin) as conn:  # owner: sees every store, for checks only
        yield conn


# ---- Creating, listing, cancelling ----


def test_invite_returns_a_link_and_stores_only_the_hash(alice, two_stores, test_db):
    response = invite(alice, two_stores.store_a)

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "carol@example.com"
    assert body["link"].startswith(f"{APP_URL}/?invite=")
    store_part, _, token = invite_value(body["link"]).partition(".")
    assert store_part == str(two_stores.store_a)
    assert len(token) >= 40  # 32 random bytes
    with admin(test_db) as conn:
        row = conn.execute(
            "SELECT store_id, email, token_hash, invited_by, expires_at - created_at"
            " FROM core.store_invites"
        ).fetchone()
        everything = str(conn.execute("SELECT * FROM core.store_invites").fetchall())
    assert row[:2] == (two_stores.store_a, "carol@example.com")
    assert bytes(row[2]) == hashlib.sha256(token.encode()).digest()
    assert row[3] == two_stores.alice
    assert row[4].days == 7
    assert token not in everything  # the token itself is never saved


def test_invite_checks_the_email(alice, two_stores):
    response = invite(alice, two_stores.store_a, "not an email")
    assert (response.status_code, response.json()["detail"]) == (422, "invalid_email")


def test_inviting_a_member_is_refused(alice, two_stores):
    response = invite(alice, two_stores.store_a, "  ALICE@example.com ")
    assert (response.status_code, response.json()["detail"]) == (409, "already_member")


def test_list_shows_pending_invites_without_token(alice, two_stores, test_db):
    created = invite(alice, two_stores.store_a).json()
    invite(alice, two_stores.store_a, "dan@example.com")
    with admin(test_db) as conn:  # an expired invite is not listed
        conn.execute(
            "UPDATE core.store_invites SET expires_at = now() - interval '1 minute'"
            " WHERE email = 'dan@example.com'"
        )

    listed = alice.get(f"/stores/{two_stores.store_a}/invites").json()

    assert [i["email"] for i in listed] == ["carol@example.com"]
    assert set(listed[0]) == {"id", "email", "created_at", "expires_at"}
    assert listed[0]["id"] == created["id"]


def test_cancel_a_pending_invite(alice, two_stores, clients):
    created = invite(alice, two_stores.store_a).json()

    response = alice.delete(f"/stores/{two_stores.store_a}/invites/{created['id']}")

    assert response.status_code == 204
    assert alice.get(f"/stores/{two_stores.store_a}/invites").json() == []
    carol = sign_up(clients)
    assert accept(carol, invite_value(created["link"])).json()["detail"] == "invalid_invite"


def test_cancel_unknown_invite_is_404(alice, two_stores):
    response = alice.delete(
        f"/stores/{two_stores.store_a}/invites/00000000-0000-0000-0000-000000000000"
    )
    assert (response.status_code, response.json()["detail"]) == (404, "invite_not_found")


def test_members_lists_every_member_with_email(alice, two_stores):
    members = alice.get(f"/stores/{two_stores.store_a}/members").json()
    assert [(m["id"], m["email"]) for m in members] == [
        (str(two_stores.alice), "alice@example.com")
    ]
    assert "created_at" in members[0]


def test_inviting_again_replaces_the_old_link(alice, two_stores, clients):
    old = invite(alice, two_stores.store_a).json()
    new = invite(alice, two_stores.store_a, "Carol@Example.com").json()

    listed = alice.get(f"/stores/{two_stores.store_a}/invites").json()
    assert [i["id"] for i in listed] == [new["id"]]
    carol = sign_up(clients)
    assert accept(carol, invite_value(old["link"])).status_code == 400
    assert accept(carol, invite_value(new["link"])).status_code == 200


# ---- Only members, only their own store ----


def test_non_member_gets_404_on_every_store_route(bob, alice, two_stores):
    created = invite(alice, two_stores.store_a).json()
    store_a = two_stores.store_a
    responses = [
        bob.get(f"/stores/{store_a}/members"),
        bob.get(f"/stores/{store_a}/invites"),
        invite(bob, store_a, "eve@example.com"),
        bob.delete(f"/stores/{store_a}/invites/{created['id']}"),
    ]
    assert [(r.status_code, r.json()["detail"]) for r in responses] == [
        (404, "store_not_found")
    ] * 4
    assert len(alice.get(f"/stores/{store_a}/invites").json()) == 1  # still there


def test_not_logged_in_gets_401(clients, two_stores):
    anonymous = clients()
    responses = [
        anonymous.get(f"/stores/{two_stores.store_a}/members"),
        anonymous.get(f"/stores/{two_stores.store_a}/invites"),
        invite(anonymous, two_stores.store_a),
        accept(anonymous, f"{two_stores.store_a}.whatever"),
        preview(anonymous, f"{two_stores.store_a}.whatever"),
    ]
    assert [r.status_code for r in responses] == [401] * 5


def test_store_a_member_cannot_touch_store_b_invites(alice, bob, two_stores):
    b_invite = invite(bob, two_stores.store_b, "frank@example.com").json()
    _, _, b_token = invite_value(b_invite["link"]).partition(".")

    # Store B's invite id through store A: RLS hides it.
    cancel = alice.delete(f"/stores/{two_stores.store_a}/invites/{b_invite['id']}")
    assert (cancel.status_code, cancel.json()["detail"]) == (404, "invite_not_found")
    # Store B's token with store A's id: looked up inside store A's session, not found.
    joined = accept(alice, f"{two_stores.store_a}.{b_token}")
    assert (joined.status_code, joined.json()["detail"]) == (400, "invalid_invite")
    assert len(bob.get(f"/stores/{two_stores.store_b}/invites").json()) == 1


def test_rls_store_b_cannot_read_or_write_store_a_invites(test_db, two_stores):
    with admin(test_db) as conn:
        for store, email in ((two_stores.store_a, "a@x.com"), (two_stores.store_b, "b@x.com")):
            conn.execute(
                "INSERT INTO core.store_invites (store_id, email, token_hash, expires_at)"
                " VALUES (%s, %s, %s, now() + interval '7 days')",
                (store, email, hashlib.sha256(email.encode()).digest()),
            )
    with app_connection(test_db, store_id=two_stores.store_b) as conn:
        rows = conn.execute("SELECT store_id, email FROM core.store_invites").fetchall()
        assert rows == [(two_stores.store_b, "b@x.com")]
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.store_invites (store_id, email, token_hash, expires_at)"
                " VALUES (%s, 'evil@x.com', 'x', now() + interval '7 days')",
                (two_stores.store_a,),
            )
        conn.rollback()
    with app_connection(test_db) as conn:  # no store set -> no rows
        assert conn.execute("SELECT 1 FROM core.store_invites").fetchall() == []


# ---- Accepting ----


def test_invited_member_sees_the_same_store(alice, two_stores, clients, test_db):
    """Done-when of M-1.2: an invited member sees the same store."""
    link = invite(alice, two_stores.store_a).json()["link"]
    carol = sign_up(clients)
    assert carol.get("/stores").json() == []

    response = accept(carol, invite_value(link))

    assert response.status_code == 200
    assert response.json() == {"store_id": str(two_stores.store_a), "name": "Store A"}
    assert [s["id"] for s in carol.get("/stores").json()] == [str(two_stores.store_a)]
    assert carol.get(f"/stores/{two_stores.store_a}/decisions").status_code == 200
    members = alice.get(f"/stores/{two_stores.store_a}/members").json()
    assert sorted(m["email"] for m in members) == ["alice@example.com", "carol@example.com"]
    assert alice.get(f"/stores/{two_stores.store_a}/invites").json() == []  # used
    with admin(test_db) as conn:
        accepted_by = conn.execute("SELECT accepted_by FROM core.store_invites").fetchone()[0]
    assert str(accepted_by) == carol.get("/auth/me").json()["id"]


def test_invite_for_another_email_is_refused_and_stays_usable(alice, two_stores, clients):
    value = invite_value(invite(alice, two_stores.store_a).json()["link"])
    mallory = sign_up(clients, "mallory@example.com")

    refused = accept(mallory, value)

    assert (refused.status_code, refused.json()["detail"]) == (403, "invite_for_other_email")
    assert mallory.get("/stores").json() == []
    carol = sign_up(clients, "CAROL@example.com")  # same email, other letter case
    assert accept(carol, value).status_code == 200


def test_used_invite_cannot_be_used_again(alice, two_stores, clients):
    value = invite_value(invite(alice, two_stores.store_a).json()["link"])
    carol = sign_up(clients)
    assert accept(carol, value).status_code == 200

    again = accept(carol, value)

    assert (again.status_code, again.json()["detail"]) == (400, "invalid_invite")


def test_expired_invite_is_refused(alice, two_stores, clients, test_db):
    value = invite_value(invite(alice, two_stores.store_a).json()["link"])
    with admin(test_db) as conn:
        conn.execute("UPDATE core.store_invites SET expires_at = now() - interval '1 second'")
    carol = sign_up(clients)

    response = accept(carol, value)

    assert (response.status_code, response.json()["detail"]) == (400, "invalid_invite")
    assert carol.get("/stores").json() == []


@pytest.mark.parametrize(
    "value",
    [
        "garbage",
        "not-a-uuid.sometoken",
        "",
        "00000000-0000-0000-0000-000000000000.",
        "00000000-0000-0000-0000-000000000000.sometoken",
    ],
)
def test_malformed_or_unknown_invite_is_refused(alice, value):
    response = accept(alice, value)
    assert (response.status_code, response.json()["detail"]) == (400, "invalid_invite")


def test_wrong_token_with_the_right_store_is_refused(alice, two_stores, clients):
    invite(alice, two_stores.store_a)
    carol = sign_up(clients)

    response = accept(carol, f"{two_stores.store_a}.wrongtoken")

    assert (response.status_code, response.json()["detail"]) == (400, "invalid_invite")


def test_store_b_id_with_store_a_token_is_refused(alice, two_stores, clients, test_db):
    """The token is looked up only inside the store named in the link: it cannot open another."""
    _, _, a_token = invite_value(invite(alice, two_stores.store_a).json()["link"]).partition(".")
    carol = sign_up(clients)

    response = accept(carol, f"{two_stores.store_b}.{a_token}")

    assert (response.status_code, response.json()["detail"]) == (400, "invalid_invite")
    with admin(test_db) as conn:
        members = conn.execute(
            "SELECT m.store_id FROM core.store_members m"
            " JOIN core.accounts a ON a.id = m.account_id WHERE a.email = 'carol@example.com'"
        ).fetchall()
        used = conn.execute(
            "SELECT count(*) FROM core.store_invites WHERE accepted_at IS NOT NULL"
        ).fetchone()[0]
    assert (members, used) == ([], 0)


# ---- Preview: what the "Join store X?" question shows. Changes nothing. ----


def snapshot(test_db):
    with admin(test_db) as conn:
        return (
            conn.execute("SELECT * FROM core.store_invites ORDER BY id").fetchall(),
            conn.execute("SELECT * FROM core.store_members ORDER BY 1, 2").fetchall(),
        )


def test_preview_names_the_store_and_changes_nothing(alice, two_stores, clients, test_db):
    value = invite_value(invite(alice, two_stores.store_a).json()["link"])
    carol = sign_up(clients)
    before = snapshot(test_db)

    response = preview(carol, value)

    assert response.status_code == 200
    assert response.json() == {"store_id": str(two_stores.store_a), "name": "Store A"}
    assert snapshot(test_db) == before
    assert carol.get("/stores").json() == []
    assert accept(carol, value).status_code == 200  # still usable


def test_preview_for_another_email_is_refused(alice, two_stores, clients):
    value = invite_value(invite(alice, two_stores.store_a).json()["link"])
    mallory = sign_up(clients, "mallory@example.com")

    response = preview(mallory, value)

    assert (response.status_code, response.json()["detail"]) == (403, "invite_for_other_email")


@pytest.mark.parametrize("kind", ["garbage", "wrong_token", "used", "expired"])
def test_preview_of_an_invalid_invite_is_refused(alice, two_stores, clients, test_db, kind):
    value = invite_value(invite(alice, two_stores.store_a).json()["link"])
    carol = sign_up(clients)
    if kind == "garbage":
        value = "garbage"
    elif kind == "wrong_token":
        value = f"{two_stores.store_a}.wrongtoken"
    elif kind == "used":
        assert accept(carol, value).status_code == 200
    else:
        with admin(test_db) as conn:
            conn.execute("UPDATE core.store_invites SET expires_at = now() - interval '1 second'")

    response = preview(carol, value)

    assert (response.status_code, response.json()["detail"]) == (400, "invalid_invite")


# ---- Two invites for the same email at the same moment ----


def test_inviting_the_same_email_at_the_same_moment_is_409_not_500(alice, two_stores, test_db):
    """Another transaction inserts a pending invite for the same email and has not committed:
    the API's DELETE cannot see it, so its INSERT waits on the unique index. When the other
    transaction commits, the INSERT fails, and the API must answer 409 invite_conflict."""
    other = psycopg.connect(test_db.admin)
    other.execute(
        "INSERT INTO core.store_invites (store_id, email, token_hash, expires_at)"
        " VALUES (%s, 'carol@example.com', 'other', now() + interval '7 days')",
        (two_stores.store_a,),
    )
    result = {}
    request = threading.Thread(target=lambda: result.update(r=invite(alice, two_stores.store_a)))
    request.start()
    try:
        # Wait until the API's INSERT is really waiting for our transaction. Autocommit:
        # inside one transaction PostgreSQL would show the same pg_stat_activity each time.
        with psycopg.connect(test_db.admin, autocommit=True) as watcher:
            for _ in range(100):
                waiting = watcher.execute(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE wait_event_type = 'Lock'"
                    " AND query LIKE 'INSERT INTO core.store_invites%'"
                ).fetchone()[0]
                if waiting:
                    break
                time.sleep(0.05)
        assert waiting, "the API request never waited on the index"
        other.commit()
    finally:
        request.join(timeout=10)
        other.close()

    response = result["r"]
    assert (response.status_code, response.json()["detail"]) == (409, "invite_conflict")
