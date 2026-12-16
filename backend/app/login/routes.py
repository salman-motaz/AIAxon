"""Login: sign up, log in, log out, who am I, and "Sign in with Google" (M-1.1).

Error details are codes (e.g. "invalid_credentials"), not sentences: the
website translates them (i18n), so no UI text is written here.
Passwords, tokens and cookies are never logged.

CSRF (another site making the owner's browser call us): the session cookie is
SameSite=Lax, so the browser does not send it with another site's POST. The
endpoints read JSON bodies, which a plain HTML form cannot send, and there is
no CORS middleware, so another site's scripts cannot send JSON with our cookie
either. So no extra CSRF token is needed.
"""

import secrets
from typing import Annotated
from uuid import UUID

import redis.asyncio as redis
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.auth import current_account_id
from app.cache import get_redis
from app.config import Settings, get_settings
from app.db import get_engine
from app.login.google import GoogleLogin, GoogleLoginError, GoogleUser, get_google_login
from app.login.passwords import hash_password, password_is_acceptable, verify_password
from app.login.sessions import (
    COOKIE_NAME,
    clear_session_cookie,
    create_session,
    delete_session,
    set_session_cookie,
)

router = APIRouter(prefix="/auth", tags=["login"])

Account = Annotated[UUID, Depends(current_account_id)]
Engine = Annotated[AsyncEngine, Depends(get_engine)]
Redis = Annotated[redis.Redis, Depends(get_redis)]
AppSettings = Annotated[Settings, Depends(get_settings)]
Google = Annotated[GoogleLogin | None, Depends(get_google_login)]
SessionToken = Annotated[str | None, Cookie(alias=COOKIE_NAME)]

# Too many wrong passwords for one email: stop checking for a while (slows down guessing).
MAX_FAILURES = 10
FAILURE_WINDOW_SECONDS = 15 * 60

# Google sign-in: state + PKCE verifier live in this short cookie between start and callback.
GOOGLE_COOKIE = "aiaxon_google_login"
GOOGLE_COOKIE_SECONDS = 10 * 60

ACCOUNT_COLUMNS = "id, email, display_name"


class Credentials(BaseModel):
    email: str
    password: str


def clean_email(raw: str) -> str:
    """Remove outer spaces and do a minimal check. Kept as typed; compared with lower()."""
    email = raw.strip()
    local, _, domain = email.partition("@")
    if len(email) > 254 or email.count("@") != 1 or not local or not domain:
        raise HTTPException(422, "invalid_email")
    if any(char.isspace() for char in email):
        raise HTTPException(422, "invalid_email")
    return email


@router.post("/signup")
async def sign_up(
    credentials: Credentials, response: Response, engine: Engine, settings: AppSettings
) -> dict:
    email = clean_email(credentials.email)
    if not password_is_acceptable(credentials.password):
        raise HTTPException(422, "weak_password")
    # In a worker thread: Argon2 is slow on purpose and would block other requests.
    password_hash = await run_in_threadpool(hash_password, credentials.password)
    async with engine.begin() as conn:  # account + session in one transaction
        # ON CONFLICT: the unique index on lower(email) decides, even if two sign-ups race.
        result = await conn.execute(
            text(
                "INSERT INTO core.accounts (email, password_hash) VALUES (:email, :hash)"
                f" ON CONFLICT ((lower(email))) DO NOTHING RETURNING {ACCOUNT_COLUMNS}"
            ),
            {"email": email, "hash": password_hash},
        )
        row = result.mappings().first()
        if row is None:
            raise HTTPException(409, "email_taken")
        token = await create_session(conn, row["id"])
    set_session_cookie(response, token, settings)
    return dict(row)


@router.post("/login")
async def log_in(
    credentials: Credentials,
    response: Response,
    engine: Engine,
    redis_client: Redis,
    settings: AppSettings,
) -> dict:
    email = credentials.email.strip()
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                f"SELECT {ACCOUNT_COLUMNS}, password_hash FROM core.accounts"
                " WHERE lower(email) = lower(:email)"
            ),
            {"email": email},
        )
        row = result.mappings().first()
        # Whose counter: the account when there is one, else the email lowercased by
        # PostgreSQL. Not Python's lower(): it differs for a few letters (e.g. "İ"), so other
        # spellings of the same email would each get their own 10 tries.
        if row:
            who = f"account:{row['id']}"
        else:
            lowered = await conn.scalar(
                text("SELECT lower(CAST(:email AS text))"), {"email": email}
            )
            who = f"email:{lowered}"
    failures_key = f"login_failures:{who}"

    # Count this attempt BEFORE checking the password, so parallel requests can't slip past
    # the limit. The pipeline runs both commands together (MULTI/EXEC): the key is created
    # with its 15-minute expiry (only if missing) and counted, so it never lives forever.
    # A success deletes the key, so in effect only failures are counted.
    async with redis_client.pipeline() as pipe:
        pipe.set(failures_key, 0, nx=True, ex=FAILURE_WINDOW_SECONDS)
        pipe.incr(failures_key)
        _, attempts = await pipe.execute()
    if attempts > MAX_FAILURES:
        raise HTTPException(429, "too_many_attempts")

    # Argon2 takes real time on purpose: run it in a worker thread, so the server keeps
    # answering other requests meanwhile.
    stored_hash = row["password_hash"] if row else None
    if not await run_in_threadpool(verify_password, stored_hash, credentials.password):
        # Unknown email, Google-only account (no hash) and wrong password: the same answer.
        raise HTTPException(401, "invalid_credentials")

    await redis_client.delete(failures_key)
    async with engine.begin() as conn:
        token = await create_session(conn, row["id"])
    set_session_cookie(response, token, settings)
    return {"id": row["id"], "email": row["email"], "display_name": row["display_name"]}


@router.post("/logout", status_code=204)
async def log_out(
    response: Response, engine: Engine, settings: AppSettings, token: SessionToken = None
) -> None:
    """Delete the session and the cookie. Fine to call when not logged in."""
    if token:
        async with engine.begin() as conn:
            await delete_session(conn, token)
    clear_session_cookie(response, settings)


@router.get("/me")
async def me(account_id: Account, engine: Engine) -> dict:
    async with engine.connect() as conn:
        result = await conn.execute(
            text(f"SELECT {ACCOUNT_COLUMNS} FROM core.accounts WHERE id = :id"),
            {"id": account_id},
        )
        row = result.mappings().one()
    return dict(row)


@router.get("/providers")
async def providers(google: Google) -> dict:
    """Which sign-in buttons the website shows."""
    return {"google": google is not None}


# ---- Sign in with Google ----


def google_redirect_uri(settings: Settings) -> str:
    # Through the website's /api (Vite proxy), so the session cookie belongs to the website.
    return f"{settings.app_base_url.rstrip('/')}/api/auth/google/callback"


def back_to_app(settings: Settings, error: str | None = None) -> RedirectResponse:
    url = f"{settings.app_base_url.rstrip('/')}/"
    if error:
        url += f"?login_error={error}"
    response = RedirectResponse(url, status_code=302)
    # The state cookie is used once, whatever the result.
    response.delete_cookie(GOOGLE_COOKIE, path="/", httponly=True, samesite="lax")
    return response


@router.get("/google/start")
async def google_start(google: Google, settings: AppSettings) -> RedirectResponse:
    if google is None:
        raise HTTPException(404, "google_not_configured")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)  # PKCE: 86 characters (43..128 allowed)
    url = google.authorize_url(
        state, GoogleLogin.code_challenge(verifier), google_redirect_uri(settings)
    )
    response = RedirectResponse(url, status_code=302)
    # Both values only in this browser, so only the person who started can finish.
    # token_urlsafe never contains ".", so it safely separates the two.
    response.set_cookie(
        GOOGLE_COOKIE,
        f"{state}.{verifier}",
        max_age=GOOGLE_COOKIE_SECONDS,
        path="/",
        httponly=True,
        samesite="lax",  # Lax still sends it when Google redirects back (a top-level GET)
        secure=settings.app_env == "production",
    )
    return response


@router.get("/google/callback")
async def google_callback(
    engine: Engine,
    settings: AppSettings,
    google: Google,
    code: str = "",
    state: str = "",
    saved: Annotated[str | None, Cookie(alias=GOOGLE_COOKIE)] = None,
) -> RedirectResponse:
    """Google sends the owner back here. Any problem -> the app with ?login_error=google_failed."""
    saved_state, _, verifier = (saved or "").partition(".")
    if google is None or not (code and state and saved_state and verifier):
        return back_to_app(settings, "google_failed")
    # compare_digest takes the same time whatever matches, so the state can't be guessed.
    if not secrets.compare_digest(saved_state.encode(), state.encode()):
        return back_to_app(settings, "google_failed")
    try:
        user = await google.user(code, verifier, google_redirect_uri(settings))
    except GoogleLoginError:
        return back_to_app(settings, "google_failed")
    if not user.email_verified:  # Google has not checked that the email is theirs
        return back_to_app(settings, "google_failed")

    try:
        async with engine.begin() as conn:
            account_id = await account_for_google_user(conn, user)
            if account_id is None:
                return back_to_app(settings, "google_failed")
            token = await create_session(conn, account_id)
    except IntegrityError:
        # Two first sign-ins at the same moment: the unique index refused the second
        # account, and the whole transaction was undone. Signing in again works.
        return back_to_app(settings, "google_failed")
    response = back_to_app(settings)
    set_session_cookie(response, token, settings)
    return response


async def account_for_google_user(conn: AsyncConnection, user: GoogleUser) -> UUID | None:
    """Find the account by Google id, else link the account with the same email, else create one.

    Linking removes the account's password and sessions (see below).

    None when the email belongs to an account already linked to another Google id.
    """
    account_id = await conn.scalar(
        text("SELECT id FROM core.accounts WHERE google_sub = :sub"), {"sub": user.sub}
    )
    if account_id:
        return account_id
    result = await conn.execute(
        text("SELECT id, google_sub FROM core.accounts WHERE lower(email) = lower(:email)"),
        {"email": user.email},
    )
    row = result.first()
    if row is None:  # new person: an account without a password (password_hash NULL)
        return await conn.scalar(
            text(
                "INSERT INTO core.accounts (email, google_sub) VALUES (:email, :sub) RETURNING id"
            ),
            {"email": user.email, "sub": user.sub},
        )
    if row.google_sub is not None:
        return None
    # Linking an account first made with a password. Sign-up never proves that the person
    # owns the email, so that password (and its sessions) may belong to someone else. Now
    # that the real owner has proved the email through Google, they must not survive.
    await conn.execute(
        text("UPDATE core.accounts SET google_sub = :sub, password_hash = NULL WHERE id = :id"),
        {"sub": user.sub, "id": row.id},
    )
    await conn.execute(text("DELETE FROM core.sessions WHERE account_id = :id"), {"id": row.id})
    return row.id
