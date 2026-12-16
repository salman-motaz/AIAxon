"""Google adapter for "Sign in with Google" (OpenID Connect, authorization code + PKCE).

The flow: we send the owner to Google with a random `state`; Google sends them
back with a one-time `code`; we exchange the code for an access token and ask
Google who the person is. PKCE: we keep a random `code_verifier` and send only
its SHA-256 (`code_challenge`) at the start, so a stolen code is useless
without the verifier.

We read the person from Google's userinfo endpoint, server to server over TLS,
with the access token we just received. So we know the answer comes from
Google and no JWT library is needed to check a signed id_token.

Docs: developers.google.com/identity/openid-connect/openid-connect
"""

import base64
import hashlib
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

import httpx2
from fastapi import Depends

from app.config import Settings, get_settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPE = "openid email"


@dataclass(frozen=True)
class GoogleUser:
    sub: str  # Google's id for the person; never changes
    email: str
    email_verified: bool


class GoogleLoginError(Exception):
    """Google refused the code or answered something unexpected."""


class GoogleLogin:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        transport: httpx2.AsyncBaseTransport | None = None,  # tests pass a fake one
    ):
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport

    @staticmethod
    def code_challenge(code_verifier: str) -> str:
        """PKCE "S256": base64url(sha256(verifier)) without the "=" padding."""
        digest = hashlib.sha256(code_verifier.encode()).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")

    def authorize_url(self, state: str, code_challenge: str, redirect_uri: str) -> str:
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": SCOPE,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "prompt": "select_account",  # let the owner pick which Google account
            }
        )
        return f"{AUTHORIZE_URL}?{query}"

    async def user(self, code: str, code_verifier: str, redirect_uri: str) -> GoogleUser:
        async with httpx2.AsyncClient(transport=self._transport, timeout=30) as client:
            token_response = await client.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                },
            )
            if token_response.status_code != 200:
                raise GoogleLoginError(f"token request failed ({token_response.status_code})")
            access_token = token_response.json().get("access_token")
            if not access_token:
                raise GoogleLoginError("no access token")
            info_response = await client.get(
                USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}
            )
        if info_response.status_code != 200:
            raise GoogleLoginError(f"userinfo request failed ({info_response.status_code})")
        info = info_response.json()
        if not info.get("sub") or not info.get("email"):
            raise GoogleLoginError("userinfo without sub or email")
        return GoogleUser(
            sub=str(info["sub"]),
            email=info["email"],
            email_verified=info.get("email_verified") is True,
        )


def get_google_login(
    settings: Annotated[Settings, Depends(get_settings)],
) -> GoogleLogin | None:
    """The Google adapter, or None when GOOGLE_CLIENT_ID / SECRET are not set."""
    if not (settings.google_client_id and settings.google_client_secret):
        return None
    return GoogleLogin(settings.google_client_id, settings.google_client_secret.get_secret_value())
