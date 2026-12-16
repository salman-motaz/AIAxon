"""Who is asking: the account of the session cookie (login: app/login/).

Every route that needs a logged-in person depends on `current_account_id`.
No cookie, an unknown token or an expired session -> 401 "not_logged_in",
and the website shows the login screen.
"""

from typing import Annotated
from uuid import UUID

from fastapi import Cookie, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import get_engine
from app.login.sessions import COOKIE_NAME, account_for_token


async def current_account_id(
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> UUID:
    account_id = None
    if token:
        async with engine.connect() as conn:
            account_id = await account_for_token(conn, token)
    if account_id is None:
        raise HTTPException(401, "not_logged_in")
    return account_id
