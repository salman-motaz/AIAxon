"""Store members and invitations (M-1.2).

A member invites someone by email. The API answers with a link holding a long
random token; the member copies it and sends it themselves (WhatsApp, email...),
because there is no email service yet (intent §15). The invited person opens the
link, logs in or signs up with that email, is asked "Join store X?" and joins.
The link is the secret (see the note above preview_invite).

Everyone has the same permissions (intent §3): any member can invite, cancel
an invite and see the members.

Every store query runs inside store_session(store_id) (Row-Level Security),
after member_store_or_404 checked that the logged-in account is a member.
Error details are codes, not sentences: the website translates them (i18n).
The raw token is in one response only (the link) and is never saved or logged.
"""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.db import store_session
from app.login.routes import AppSettings, clean_email
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["members"])

INVITE_LIFETIME = timedelta(days=7)
# The unique index "one pending invite per store + email" (migration 0009).
PENDING_EMAIL_INDEX = "store_invites_pending_email_key"


def hash_token(token: str) -> bytes:
    # A plain SHA-256 is enough: the token is 256 random bits, it cannot be guessed.
    return hashlib.sha256(token.encode()).digest()


@router.get("/stores/{store_id}/members")
async def list_members(store_id: UUID, account_id: Account, engine: Engine) -> list[dict]:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        # RLS keeps only this store's memberships; core.accounts has no store policy.
        rows = await conn.execute(
            text(
                "SELECT a.id, a.email, m.created_at"
                " FROM core.store_members m JOIN core.accounts a ON a.id = m.account_id"
                " ORDER BY m.created_at, a.email"
            )
        )
        return [dict(row) for row in rows.mappings()]


class NewInvite(BaseModel):
    email: str


@router.post("/stores/{store_id}/invites")
async def create_invite(
    store_id: UUID, body: NewInvite, account_id: Account, engine: Engine, settings: AppSettings
) -> dict:
    """Invite an email to the store. Inviting the same email again replaces the old link."""
    email = clean_email(body.email)
    await member_store_or_404(account_id, store_id, engine)
    token = secrets.token_urlsafe(32)
    try:
        row = await save_invite(store_id, email, token, account_id, engine)
    except IntegrityError as error:
        # Two invites for the same email at the same moment: the DELETE below cannot see
        # the other one (not committed yet), so the unique index refuses the second.
        if getattr(error.orig.diag, "constraint_name", None) == PENDING_EMAIL_INDEX:
            raise HTTPException(409, "invite_conflict") from None
        raise
    # The store id is in the link because RLS needs it to find the invite (see accept_invite).
    # token_urlsafe never contains ".", so it safely separates the two.
    link = f"{settings.app_base_url.rstrip('/')}/?invite={store_id}.{token}"
    return {**row, "link": link}


async def save_invite(
    store_id: UUID, email: str, token: str, account_id: UUID, engine: AsyncEngine
) -> dict:
    """Refuse a member's email, drop the old pending invite for it, save the new one."""
    async with store_session(store_id, engine) as conn:
        already = await conn.scalar(
            text(
                "SELECT 1 FROM core.store_members m JOIN core.accounts a ON a.id = m.account_id"
                " WHERE lower(a.email) = lower(:email)"
            ),
            {"email": email},
        )
        if already:
            raise HTTPException(409, "already_member")
        # The old pending invite for this email (if any) stops working.
        await conn.execute(
            text(
                "DELETE FROM core.store_invites"
                " WHERE lower(email) = lower(:email) AND accepted_at IS NULL"
            ),
            {"email": email},
        )
        row = (
            (
                await conn.execute(
                    text(
                        "INSERT INTO core.store_invites"
                        " (store_id, email, token_hash, invited_by, expires_at)"
                        " VALUES (:store, :email, :hash, :account, now() + :lifetime)"
                        " RETURNING id, email, expires_at"
                    ),
                    {
                        "store": store_id,
                        "email": email,
                        "hash": hash_token(token),
                        "account": account_id,
                        "lifetime": INVITE_LIFETIME,
                    },
                )
            )
            .mappings()
            .one()
        )
    return dict(row)


@router.get("/stores/{store_id}/invites")
async def list_invites(store_id: UUID, account_id: Account, engine: Engine) -> list[dict]:
    """Invites still waiting: not used and not expired. Never the token (it is not saved)."""
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        rows = await conn.execute(
            text(
                "SELECT id, email, created_at, expires_at FROM core.store_invites"
                " WHERE accepted_at IS NULL AND expires_at > now()"
                " ORDER BY created_at, email"
            )
        )
        return [dict(row) for row in rows.mappings()]


@router.delete("/stores/{store_id}/invites/{invite_id}", status_code=204)
async def cancel_invite(
    store_id: UUID, invite_id: UUID, account_id: Account, engine: Engine
) -> Response:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        deleted = await conn.execute(
            text("DELETE FROM core.store_invites WHERE id = :id AND accepted_at IS NULL"),
            {"id": invite_id},
        )
    if deleted.rowcount == 0:  # unknown, already used, or another store's (invisible here)
        raise HTTPException(404, "invite_not_found")
    return Response(status_code=204)


class InviteValue(BaseModel):
    invite: str  # "<store_id>.<token>", from the link's ?invite=


def parse_invite(value: str) -> tuple[UUID, str]:
    store_part, _, token = value.partition(".")
    try:
        store_id = UUID(store_part)
    except ValueError:
        raise HTTPException(400, "invalid_invite") from None
    if not token:
        raise HTTPException(400, "invalid_invite")
    return store_id, token


async def usable_invite(
    conn: AsyncConnection, token: str, account_id: UUID, lock: bool = False
) -> UUID:
    """The id of the invite this person may use now, else the error to answer.

    Wrong, expired, used or cancelled: the same answer, 400 invalid_invite.
    Another email than the logged-in account's: 403 invite_for_other_email.
    lock (FOR UPDATE): two accepts at the same moment wait for each other; the second
    no longer matches "accepted_at IS NULL", so an invite is used only once.
    """
    found = (
        await conn.execute(
            text(
                "SELECT id, email FROM core.store_invites"
                " WHERE token_hash = :hash AND accepted_at IS NULL AND expires_at > now()"
                + (" FOR UPDATE" if lock else "")
            ),
            {"hash": hash_token(token)},
        )
    ).first()
    if found is None:
        raise HTTPException(400, "invalid_invite")
    same_email = await conn.scalar(
        text("SELECT lower(email) = lower(:email) FROM core.accounts WHERE id = :id"),
        {"email": found.email, "id": account_id},
    )
    if not same_email:
        raise HTTPException(403, "invite_for_other_email")
    return found.id


async def store_name(conn: AsyncConnection, store_id: UUID) -> str:
    return await conn.scalar(text("SELECT name FROM core.stores WHERE id = :id"), {"id": store_id})


# Why invites work this way:
# - The link (its token) is the secret: long and random, used once, valid 7 days. It is
#   like a password: send it only to the invited person.
# - Sign-up does not prove that a person owns their email. So the email check below only
#   stops someone already signed in under a DIFFERENT email from using a forwarded link;
#   someone holding the link could still sign up with the invited email.
# - Not a member yet, so no member check: the invite itself is the permission. RLS needs
#   the store id to find the invite, which is why the link carries it.


@router.post("/invites/preview")
async def preview_invite(body: InviteValue, account_id: Account, engine: Engine) -> dict:
    """Which store the invite is for, to ask "Join store X?" first. Changes nothing."""
    store_id, token = parse_invite(body.invite)
    async with store_session(store_id, engine) as conn:
        await usable_invite(conn, token, account_id)
        name = await store_name(conn, store_id)
    return {"store_id": str(store_id), "name": name}


@router.post("/invites/accept")
async def accept_invite(body: InviteValue, account_id: Account, engine: Engine) -> dict:
    """The logged-in person joins the store of the invite (after saying yes to the preview).

    A refused try (wrong email) leaves the invite usable for the right person.
    """
    store_id, token = parse_invite(body.invite)
    async with store_session(store_id, engine) as conn:  # one transaction
        invite_id = await usable_invite(conn, token, account_id, lock=True)
        # Already a member (joined another way): nothing to add, the invite is still used.
        await conn.execute(
            text(
                "INSERT INTO core.store_members (store_id, account_id) VALUES (:store, :account)"
                " ON CONFLICT DO NOTHING"
            ),
            {"store": store_id, "account": account_id},
        )
        await conn.execute(
            text(
                "UPDATE core.store_invites SET accepted_at = now(), accepted_by = :account"
                " WHERE id = :id"
            ),
            {"account": account_id, "id": invite_id},
        )
        name = await store_name(conn, store_id)
    return {"store_id": str(store_id), "name": name}
