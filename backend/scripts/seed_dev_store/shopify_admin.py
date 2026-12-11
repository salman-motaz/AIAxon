"""A small Shopify Admin GraphQL client for the seed script (standard library only).

Not the product's store adapter: that comes in S-1.1. The access token is kept
in memory only, never printed or logged.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API_VERSION = "2026-10"

# What to do for the token errors we have met.
HINTS = {
    "application_cannot_be_found": "Check DEV_STORE_CLIENT_ID / _SECRET in .env (and save it).",
    "app_not_installed": "Install the app on the store from the Shopify Dev Dashboard.",
}


class ShopifyError(RuntimeError):
    pass


class ShopifyAdmin:
    def __init__(self, shop: str, client_id: str, client_secret: str):
        self.base = f"https://{shop}.myshopify.com"
        self._client_id = client_id
        self._client_secret = client_secret
        self._token: str | None = None

    def _get_token(self) -> str:
        """Client credentials grant: works only for stores in the app's own organization."""
        body = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            }
        ).encode()
        request = urllib.request.Request(
            f"{self.base}/admin/oauth/access_token",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)["access_token"]
        except urllib.error.HTTPError as error:
            page = error.read().decode(errors="replace")
            title = re.search(r"<title>(.*?)</title>", page, re.S)  # Shopify answers with HTML
            detail = title.group(1).strip() if title else page[:300]
            hint = HINTS.get(detail.rsplit(" ", 1)[-1], "")
            raise ShopifyError(f"could not get an access token: {detail}. {hint}") from None

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        if self._token is None:
            self._token = self._get_token()
        payload = json.dumps({"query": query, "variables": variables or {}}).encode()
        for attempt in range(6):
            request = urllib.request.Request(
                f"{self.base}/admin/api/{API_VERSION}/graphql.json",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Shopify-Access-Token": self._token,
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    result = json.load(response)
            except urllib.error.HTTPError as error:
                if error.code == 429:  # too many requests: wait and try again
                    time.sleep(float(error.headers.get("Retry-After", 2)) + attempt)
                    continue
                detail = error.read().decode(errors="replace")[:300]
                raise ShopifyError(f"HTTP {error.code}: {detail}") from None
            errors = result.get("errors")
            if errors and any(e.get("extensions", {}).get("code") == "THROTTLED" for e in errors):
                time.sleep(2 + attempt)
                continue
            if errors:
                raise ShopifyError(json.dumps(errors, ensure_ascii=False)[:1000])
            return result["data"]
        raise ShopifyError("still throttled after several tries")
