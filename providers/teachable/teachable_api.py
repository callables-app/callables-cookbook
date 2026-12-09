"""A small client for Teachable's public API (https://docs.teachable.com): courses, users and course enrollments.
No callables in here, so any folder (or recipe) can import it: `from providers.teachable.teachable_api import Teachable`.

The API key goes in a header named `apiKey` (not Authorization). Lists are paged with `page` and `per`, and every
list response has `meta.number_of_pages`. The API is limited per school (100 requests a minute on Teachable's rate
limit page), so requests are spaced out and a 429 waits and tries again.
"""
import os
import time
from datetime import datetime, timezone

import requests

API = "https://developers.teachable.com/v1"
SECRETS = ["TEACHABLE_API_KEY"]
PER_PAGE = 100
MIN_INTERVAL = 0.65  # seconds between requests: about 92 a minute, under the school's limit


class TeachableError(RuntimeError):
    pass


def parse_time(value: str | None) -> datetime | None:
    """Teachable's ISO 8601 times ("2024-03-01T10:00:00Z" or with an offset) as aware datetimes."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def enrollment_is_active(enrollment: dict, now: datetime | None = None) -> bool:
    """An enrollment from a course's enrollment list counts as active unless it has expired. The user record's
    courses carry `is_active_enrollment`; when it's there, it wins."""
    if "is_active_enrollment" in enrollment and enrollment["is_active_enrollment"] is not None:
        return bool(enrollment["is_active_enrollment"])
    expires = parse_time(enrollment.get("expires_at"))
    return expires is None or expires > (now or datetime.now(timezone.utc))


class Teachable:
    def __init__(self):
        key = os.environ.get("TEACHABLE_API_KEY")
        if not key:
            raise TeachableError("Set TEACHABLE_API_KEY (Teachable admin > Settings > API keys) in the project's "
                                 "secrets.")
        self.session = requests.Session()
        self.session.headers.update({"apiKey": key, "Accept": "application/json"})
        self._last = 0.0

    def request(self, method: str, path: str, **kwargs) -> dict:
        for attempt in range(6):
            wait = MIN_INTERVAL - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            resp = self.session.request(method, f"{API}{path}", timeout=30, **kwargs)
            if resp.status_code == 429 and attempt < 5:
                time.sleep(float(resp.headers.get("retry-after") or 15))
                continue
            if resp.status_code == 401:
                raise TeachableError("Teachable refused the API key (401). Check TEACHABLE_API_KEY; the API needs "
                                     "a plan that includes it.")
            if not resp.ok:
                try:
                    message = resp.json().get("message") or resp.text[:300]
                except ValueError:
                    message = resp.text[:300]
                raise TeachableError(f"Teachable {method} {path} failed ({resp.status_code}): {message}")
            return resp.json() if resp.content else {}
        raise TeachableError(f"Teachable kept rate limiting {method} {path}; try again in a minute.")

    def _pages(self, path: str, key: str, params: dict | None = None) -> list[dict]:
        out, page = [], 1
        while True:
            body = self.request("GET", path, params={**(params or {}), "page": page, "per": PER_PAGE})
            items = body.get(key) or []
            out += items
            pages = (body.get("meta") or {}).get("number_of_pages") or 1
            if not items or page >= pages:
                return out
            page += 1

    def courses(self, published_only: bool = False) -> list[dict]:
        """Every course: id, name, heading, is_published, image_url."""
        return self._pages("/courses", "courses", {"is_published": "true"} if published_only else None)

    def course(self, course_id: int) -> dict:
        return self.request("GET", f"/courses/{course_id}").get("course") or {}

    def enrollments(self, course_id: int) -> list[dict]:
        """A course's enrollments: user_id, enrolled_at, completed_at, percent_complete, expires_at."""
        return self._pages(f"/courses/{course_id}/enrollments", "enrollments", {"sort_direction": "asc"})

    def users(self) -> list[dict]:
        """Every user in the school: id, name, email. The list API pages through the first 10,000; see README."""
        return self._pages("/users", "users")

    def user(self, user_id: int) -> dict:
        """One user with role, tags and courses (course_id, course_name, enrolled_at, is_active_enrollment,
        completed_at, percent_complete)."""
        return self.request("GET", f"/users/{user_id}").get("user") or {}

    def user_by_email(self, email: str) -> dict | None:
        """The full user record for an email address, or None."""
        email = email.strip()
        matches = self.request("GET", "/users", params={"email": email}).get("users") or []
        match = next((u for u in matches if (u.get("email") or "").lower() == email.lower()), None)
        return self.user(match["id"]) if match else None
