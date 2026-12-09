"""A small client for MailerLite's API (https://developers.mailerlite.com, the "new" MailerLite at
connect.mailerlite.com): subscribers and groups. No callables in here, so any folder (or recipe) can import it:
`from providers.mailerlite.mailerlite_api import MailerLite`.

POST /api/subscribers is an upsert: it creates the subscriber or updates the one with that email, and `groups` only
ever adds memberships. It never reactivates someone who unsubscribed, bounced or was marked junk unless you pass
`resubscribe: true`, which this client never does. Rate limit: 120 requests a minute; a 429 waits and tries again.
"""
import os
import time
from urllib.parse import quote

import requests

API = "https://connect.mailerlite.com/api"
SECRETS = ["MAILERLITE_API_KEY"]
OPTED_OUT = ("unsubscribed", "bounced", "junk")
MIN_INTERVAL = 0.55  # seconds between requests: about 110 a minute, under the 120 limit


class MailerLiteError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class MailerLite:
    def __init__(self):
        key = os.environ.get("MAILERLITE_API_KEY")
        if not key:
            raise MailerLiteError("Set MAILERLITE_API_KEY (MailerLite > Integrations > API) in the project's "
                                  "secrets.")
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {key}", "Accept": "application/json",
                                     "Content-Type": "application/json"})
        self._last = 0.0

    def request(self, method: str, path: str, **kwargs) -> dict:
        for attempt in range(6):
            wait = MIN_INTERVAL - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            resp = self.session.request(method, f"{API}{path}", timeout=30, **kwargs)
            if resp.status_code == 429 and attempt < 5:
                time.sleep(float(resp.headers.get("retry-after") or resp.headers.get("x-ratelimit-retry-after")
                                 or 10))
                continue
            if not resp.ok:
                try:
                    body = resp.json()
                    message = body.get("message") or resp.text[:300]
                    if body.get("errors"):
                        message += f" {body['errors']}"
                except ValueError:
                    message = resp.text[:300]
                raise MailerLiteError(f"MailerLite {method} {path} failed ({resp.status_code}): {message}",
                                      resp.status_code)
            return resp.json() if resp.content else {}
        raise MailerLiteError(f"MailerLite kept rate limiting {method} {path}; try again in a minute.", 429)

    def _cursor(self, path: str, params: dict | None = None) -> list[dict]:
        out, cursor = [], None
        while True:
            body = self.request("GET", path, params={**(params or {}), "limit": 1000,
                                                     **({"cursor": cursor} if cursor else {})})
            out += body.get("data") or []
            cursor = (body.get("meta") or {}).get("next_cursor")
            if not cursor or not body.get("data"):
                return out

    # Groups

    def groups(self) -> list[dict]:
        out, page = [], 1
        while True:
            body = self.request("GET", "/groups", params={"limit": 100, "page": page})
            out += body.get("data") or []
            meta = body.get("meta") or {}
            if not body.get("data") or page >= (meta.get("last_page") or 1):
                return out
            page += 1

    def create_group(self, name: str) -> dict:
        return self.request("POST", "/groups", json={"name": name})["data"]

    def group_members(self, group_id: str, status: str = "active,unconfirmed") -> list[dict]:
        """A group's subscribers with these statuses (comma separated)."""
        return self._cursor(f"/groups/{group_id}/subscribers", {"filter[status]": status})

    def assign(self, subscriber_id: str, group_id: str) -> None:
        self.request("POST", f"/subscribers/{subscriber_id}/groups/{group_id}")

    def unassign(self, subscriber_id: str, group_id: str) -> None:
        try:
            self.request("DELETE", f"/subscribers/{subscriber_id}/groups/{group_id}")
        except MailerLiteError as e:
            if e.status != 404:  # already out of the group
                raise

    # Subscribers

    def subscriber(self, email_or_id: str) -> dict | None:
        """One subscriber by email or id, with its groups, or None."""
        try:
            return self.request("GET", f"/subscribers/{quote(email_or_id.strip(), safe='@')}").get("data")
        except MailerLiteError as e:
            if e.status == 404:
                return None
            raise

    def subscribers(self, status: str) -> list[dict]:
        """Every subscriber with these statuses (comma separated, such as "unsubscribed,bounced,junk")."""
        return self._cursor("/subscribers", {"filter[status]": status})

    def upsert(self, email: str, fields: dict | None = None, groups: list[str] | None = None) -> dict:
        """Create or update a subscriber and add them to `groups` (existing memberships stay). Never resubscribes."""
        body: dict = {"email": email}
        if fields:
            body["fields"] = fields
        if groups:
            body["groups"] = groups
        return self.request("POST", "/subscribers", json=body).get("data") or {}
