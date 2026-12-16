"""Login (M-1.1): sign up, log in, log out, sessions, and "Sign in with Google".

Real database (aiaxon_test) and Redis (a separate Redis database, emptied after
each test). Google is faked: FakeGoogle below stands in for app/login/google.py.
"""

import hashlib
from urllib.parse import parse_qs, urlsplit, urlunsplit

import httpx2
import psycopg
import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db import get_engine, sqlalchemy_url
from app.login.google import GoogleLogin, GoogleLoginError, GoogleUser, get_google_login
from app.login.passwords import hash_password
from app.login.sessions import COOKIE_NAME
from app.main import app

PASSWORD = "correct horse battery"
APP_URL = "http://app.example"


class FakeGoogle:
    """Stands in for GoogleLogin: returns `user`, or fails when `user` is None."""

    def __init__(self, user: GoogleUser | None):
        self.user_to_return = user
        self.calls = []

    def authorize_url(self, state, code_challenge, redirect_uri):
        query = {"state": state, "code_challenge": code_challenge, "redirect_uri": redirect_uri}
        return "https://accounts.google.test/auth?" + "&".join(f"{k}={v}" for k, v in query.items())

    async def user(self, code, code_verifier, redirect_uri):
        self.calls.append((code, code_verifier, redirect_uri))
        if self.user_to_return is None:
            raise GoogleLoginError("refused")
        return self.user_to_return


def redis_db_15(url: str) -> str:
    """Same Redis server, database 15: the counters of these tests never mix with dev data."""
    return urlunsplit(urlsplit(url)._replace(path="/15"))


@pytest.fixture
def google():
    return FakeGoogle(GoogleUser(sub="google-123", email="Gina@Example.com", email_verified=True))


@pytest.fixture
def client(test_db, google):
    settings = get_settings().model_copy(
        update={
            "app_env": "test",
            "app_base_url": APP_URL,
            "redis_url": redis_db_15(get_settings().redis_url),
        }
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_google_login] = lambda: google
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    redis.Redis.from_url(settings.redis_url).flushdb()
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("TRUNCATE core.stores, core.accounts CASCADE")


def sign_up(client, email="owner@example.com", password=PASSWORD):
    return client.post("/auth/signup", json={"email": email, "password": password})


def log_in(client, email="owner@example.com", password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def account_row(test_db, email):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT id, password_hash, google_sub FROM core.accounts"
            " WHERE lower(email) = lower(%s)",
            (email,),
        ).fetchone()


# --- sign up ---


def test_sign_up_creates_the_account_and_logs_in(client):
    response = sign_up(client, email="  Owner@Example.com ")

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "Owner@Example.com"  # kept as typed, without spaces
    assert response.json()["display_name"] is None
    assert client.get("/auth/me").json() == response.json()


def test_session_cookie_is_http_only_and_same_site_lax(client):
    cookie = sign_up(client).headers["set-cookie"].lower()

    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    assert "secure" not in cookie  # only in production (the test server is plain http)


def test_email_taken_ignores_upper_and_lower_case(client):
    sign_up(client, email="owner@example.com")
    response = sign_up(client, email="OWNER@example.COM")
    assert response.status_code == 409 and response.json()["detail"] == "email_taken"


@pytest.mark.parametrize("password", ["short", "x" * 257])
def test_weak_password_is_refused(client, password):
    response = sign_up(client, password=password)
    assert response.status_code == 422 and response.json()["detail"] == "weak_password"


def test_password_of_8_characters_is_enough(client):
    assert sign_up(client, password="12345678").status_code == 200  # no other rules (NIST)


@pytest.mark.parametrize(
    "email", ["no-at-sign", "two@@example.com", "with space@example.com", "@example.com", ""]
)
def test_invalid_email_is_refused(client, email):
    response = sign_up(client, email=email)
    assert response.status_code == 422 and response.json()["detail"] == "invalid_email"


def test_password_is_stored_only_as_an_argon2_hash(client, test_db):
    sign_up(client)
    _, password_hash, _ = account_row(test_db, "owner@example.com")
    assert password_hash.startswith("$argon2id$")
    assert PASSWORD not in password_hash


def test_database_keeps_only_the_hash_of_the_session_token(client, test_db):
    sign_up(client)
    token = client.cookies[COOKIE_NAME]
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute("SELECT token_hash FROM core.sessions").fetchall()
    assert [bytes(row[0]) for row in rows] == [hashlib.sha256(token.encode()).digest()]
    assert token.encode() not in bytes(rows[0][0])


# --- log in ---


def test_log_in_with_the_right_password(client):
    sign_up(client)
    client.cookies.clear()

    response = log_in(client, email="OWNER@example.com")

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "owner@example.com"
    assert client.get("/auth/me").status_code == 200


def test_wrong_password_and_unknown_email_get_the_same_answer(client):
    sign_up(client)
    client.cookies.clear()

    wrong = log_in(client, password="not the password")
    unknown = log_in(client, email="nobody@example.com")

    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json() == {"detail": "invalid_credentials"}
    assert COOKIE_NAME not in client.cookies


def test_google_only_account_cannot_log_in_with_a_password(client, test_db):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("INSERT INTO core.accounts (email, google_sub) VALUES ('g@example.com', 's1')")
    response = log_in(client, email="g@example.com")
    assert response.status_code == 401 and response.json()["detail"] == "invalid_credentials"


def test_ten_failures_block_the_email_even_with_the_right_password(client):
    sign_up(client)
    client.cookies.clear()

    for _ in range(10):
        assert log_in(client, password="wrong password").status_code == 401
    blocked = log_in(client)

    assert blocked.status_code == 429 and blocked.json()["detail"] == "too_many_attempts"


def test_nine_failures_do_not_block_and_a_success_resets_the_count(client):
    sign_up(client)
    client.cookies.clear()

    for _ in range(9):
        log_in(client, password="wrong password")
    assert log_in(client).status_code == 200
    for _ in range(9):  # the count started again from zero
        log_in(client, password="wrong password")
    assert log_in(client).status_code == 200


def test_other_spellings_of_the_email_share_the_same_counter(client):
    """Python lowercases "İ" to "i" + a dot, PostgreSQL to "i": both find the same account,
    so the counter must not be keyed on Python's spelling, or each spelling gets 10 tries."""
    sign_up(client, email="ii@example.com")
    client.cookies.clear()

    for _ in range(10):
        log_in(client, email="ii@example.com", password="wrong password")
    other_spelling = log_in(client, email="İi@example.com")

    assert other_spelling.status_code == 429


def test_the_failure_counter_always_expires(client):
    sign_up(client)
    client.cookies.clear()
    log_in(client, password="wrong password")
    counters = redis.Redis.from_url(redis_db_15(get_settings().redis_url))
    keys = counters.keys("login_failures:*")
    assert len(keys) == 1 and 0 < counters.ttl(keys[0]) <= 15 * 60


# --- log out, me, expiry ---


def test_log_out_ends_the_session(client, test_db):
    sign_up(client)
    token = client.cookies[COOKIE_NAME]

    response = client.post("/auth/logout")

    assert response.status_code == 204
    assert COOKIE_NAME not in client.cookies  # the browser is told to forget it
    client.cookies.set(COOKIE_NAME, token)  # even if someone kept the old token
    assert client.get("/auth/me").json() == {"detail": "not_logged_in"}
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT count(*) FROM core.sessions").fetchone()[0] == 0


def test_log_out_when_not_logged_in_is_fine(client):
    assert client.post("/auth/logout").status_code == 204


def test_me_without_a_session_is_401(client):
    response = client.get("/auth/me")
    assert response.status_code == 401 and response.json()["detail"] == "not_logged_in"


def test_unknown_token_is_401(client):
    client.cookies.set(COOKIE_NAME, "made-up-token")
    assert client.get("/auth/me").status_code == 401


def test_expired_session_is_401(client, test_db):
    sign_up(client)
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.sessions SET expires_at = now() - interval '1 second'")
    assert client.get("/auth/me").status_code == 401


def test_other_pages_need_a_login_too(client):
    assert client.get("/stores").status_code == 401


# --- Google ---


def start_google(client):
    response = client.get("/auth/google/start", follow_redirects=False)
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query)


def google_callback(client, state, code="one-time-code"):
    return client.get(
        "/auth/google/callback", params={"code": code, "state": state}, follow_redirects=False
    )


def test_providers_says_whether_google_is_on(client, google):
    assert client.get("/auth/providers").json() == {"google": True}
    app.dependency_overrides[get_google_login] = lambda: None
    assert client.get("/auth/providers").json() == {"google": False}


def test_google_not_configured_is_404(client):
    app.dependency_overrides[get_google_login] = lambda: None
    response = client.get("/auth/google/start", follow_redirects=False)
    assert response.status_code == 404 and response.json()["detail"] == "google_not_configured"


def test_google_start_uses_pkce_and_our_callback_through_the_website(client):
    query = start_google(client)
    assert query["redirect_uri"] == [f"{APP_URL}/api/auth/google/callback"]
    assert len(query["state"][0]) >= 32 and len(query["code_challenge"][0]) == 43


def test_google_sign_in_creates_a_new_account(client, google, test_db):
    query = start_google(client)

    response = google_callback(client, query["state"][0])

    assert response.status_code == 302 and response.headers["location"] == f"{APP_URL}/"
    assert client.get("/auth/me").json()["email"] == "Gina@Example.com"
    _, password_hash, google_sub = account_row(test_db, "gina@example.com")
    assert (password_hash, google_sub) == (None, "google-123")
    # PKCE: Google gets the verifier whose SHA-256 is the challenge sent at the start.
    code, verifier, redirect_uri = google.calls[0]
    assert code == "one-time-code" and redirect_uri == f"{APP_URL}/api/auth/google/callback"
    assert GoogleLogin.code_challenge(verifier) == query["code_challenge"][0]


def test_google_sign_in_links_an_account_with_the_same_email(client, test_db):
    sign_up(client, email="gina@example.com")
    account_id = account_row(test_db, "gina@example.com")[0]
    client.cookies.clear()

    google_callback(client, start_google(client)["state"][0])

    assert client.get("/auth/me").json()["id"] == str(account_id)
    assert account_row(test_db, "gina@example.com")[2] == "google-123"
    # Signing in again finds the account by Google's id.
    client.cookies.clear()
    google_callback(client, start_google(client)["state"][0])
    assert client.get("/auth/me").json()["id"] == str(account_id)


def test_linking_google_removes_a_password_and_sessions_set_before(client, test_db):
    """Sign-up never proves the email: someone else may have set that password."""
    sign_up(client, email="gina@example.com")  # maybe not Gina herself
    old_token = client.cookies[COOKIE_NAME]
    client.cookies.clear()

    google_callback(client, start_google(client)["state"][0])  # Gina proves the email

    assert client.get("/auth/me").status_code == 200  # the new Google session works
    assert account_row(test_db, "gina@example.com")[1] is None  # no password any more
    client.cookies.clear()
    refused = log_in(client, email="gina@example.com")
    assert refused.status_code == 401 and refused.json()["detail"] == "invalid_credentials"
    client.cookies.set(COOKIE_NAME, old_token)
    assert client.get("/auth/me").status_code == 401  # the old session is gone


def test_google_sign_in_of_a_linked_account_changes_nothing(client, test_db):
    google_callback(client, start_google(client)["state"][0])  # creates and links
    first_token = client.cookies[COOKIE_NAME]
    with psycopg.connect(test_db.admin) as conn:  # e.g. a password set later in some way
        conn.execute("UPDATE core.accounts SET password_hash = 'kept' WHERE google_sub IS NOT NULL")
    client.cookies.clear()

    google_callback(client, start_google(client)["state"][0])  # found by google_sub

    assert account_row(test_db, "gina@example.com")[1] == "kept"
    client.cookies.set(COOKIE_NAME, first_token)
    assert client.get("/auth/me").status_code == 200  # the earlier session still works


def test_two_google_sign_ins_racing_do_not_crash(client, test_db, monkeypatch):
    """Two first sign-ins at the same moment both find no account and both INSERT it;
    the unique index refuses the second. Here we make that second INSERT happen."""
    from app.login import routes

    original = routes.account_for_google_user

    async def racing_request(conn, user):
        account_id = await original(conn, user)
        await conn.exec_driver_sql(  # what the other request would insert: the same email
            "INSERT INTO core.accounts (email) VALUES ('gina@example.com')"
        )
        return account_id

    monkeypatch.setattr(routes, "account_for_google_user", racing_request)

    response = google_callback(client, start_google(client)["state"][0])

    assert response.headers["location"] == f"{APP_URL}/?login_error=google_failed"
    assert account_row(test_db, "gina@example.com") is None  # nothing half-saved


def test_google_callback_with_a_wrong_state_is_refused(client, google):
    start_google(client)

    response = google_callback(client, "not-the-state-we-sent")

    assert response.headers["location"] == f"{APP_URL}/?login_error=google_failed"
    assert google.calls == []  # the code was never sent to Google
    assert client.get("/auth/me").status_code == 401


def test_google_callback_without_the_state_cookie_is_refused(client):
    state = start_google(client)["state"][0]
    client.cookies.clear()
    response = google_callback(client, state)
    assert response.headers["location"] == f"{APP_URL}/?login_error=google_failed"


def test_google_email_that_is_not_verified_is_refused(client, google, test_db):
    google.user_to_return = GoogleUser(sub="g-2", email="new@example.com", email_verified=False)

    response = google_callback(client, start_google(client)["state"][0])

    assert response.headers["location"] == f"{APP_URL}/?login_error=google_failed"
    assert account_row(test_db, "new@example.com") is None


def test_google_refusing_the_code_is_refused(client, google):
    google.user_to_return = None
    response = google_callback(client, start_google(client)["state"][0])
    assert response.headers["location"] == f"{APP_URL}/?login_error=google_failed"


# --- the Google adapter itself, against a fake Google server ---


@pytest.mark.anyio
async def test_google_adapter_exchanges_the_code_then_reads_the_user():
    requests = []

    def fake_google(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.url.path == "/token":
            return httpx2.Response(200, json={"access_token": "ya29.secret", "id_token": "x"})
        return httpx2.Response(
            200, json={"sub": "42", "email": "a@example.com", "email_verified": True}
        )

    adapter = GoogleLogin("client-id", "client-secret", httpx2.MockTransport(fake_google))
    user = await adapter.user("the-code", "the-verifier", "http://app/cb")

    assert user == GoogleUser(sub="42", email="a@example.com", email_verified=True)
    token_form = parse_qs(requests[0].content.decode())
    assert token_form["code_verifier"] == ["the-verifier"]
    assert token_form["client_secret"] == ["client-secret"]
    assert token_form["grant_type"] == ["authorization_code"]
    assert requests[1].headers["authorization"] == "Bearer ya29.secret"


@pytest.mark.anyio
async def test_google_adapter_raises_when_google_refuses():
    adapter = GoogleLogin(
        "id", "secret", httpx2.MockTransport(lambda r: httpx2.Response(400, json={}))
    )
    with pytest.raises(GoogleLoginError):
        await adapter.user("bad-code", "v", "http://app/cb")


def test_hashes_differ_for_the_same_password():
    """Argon2 adds a random salt, so equal passwords do not give equal hashes."""
    assert hash_password(PASSWORD) != hash_password(PASSWORD)
