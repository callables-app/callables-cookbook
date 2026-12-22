"""A small Stripe REST client for refunds: look up a charge or payment, refund it, list refunds.
No callables in here, so any folder (or recipe) can import it: `from providers.stripe.stripe_api import Stripe`.

Set this as a project secret in Callables, or in .env locally:

    STRIPE_API_KEY   a restricted key (rk_live_... or rk_test_...) with Charges: Read, PaymentIntents: Read
                     and Refunds: Write. Developers > API keys > + Create restricted key

API reference: https://docs.stripe.com/api/refunds
"""
import os
from datetime import datetime, timezone

import requests

API = "https://api.stripe.com/v1"
SECRETS = ["STRIPE_API_KEY"]

# Currencies Stripe counts in whole units, not cents: https://docs.stripe.com/currencies#zero-decimal
ZERO_DECIMAL = {"bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf"}


def to_minor(amount: float, currency: str) -> int:
    """12.50 USD -> 1250; 500 JPY -> 500."""
    return round(amount) if currency.lower() in ZERO_DECIMAL else round(amount * 100)


def to_major(amount: int, currency: str) -> float:
    """1250 USD -> 12.5; 500 JPY -> 500."""
    return float(amount) if currency.lower() in ZERO_DECIMAL else amount / 100


def when(timestamp: int | None) -> str | None:
    """A Stripe timestamp (seconds) as YYYY-MM-DD HH:MM UTC."""
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


class Stripe:
    """One Stripe account, through a restricted key."""

    def __init__(self):
        key = os.environ.get("STRIPE_API_KEY", "").strip()
        if not key:
            raise RuntimeError("Set the STRIPE_API_KEY secret first (see providers/stripe/README.md).")
        self._session = requests.Session()
        self._session.auth = (key, "")  # Stripe takes the key as the basic-auth username
        self.live = not key.startswith(("sk_test_", "rk_test_"))

    def request(self, method: str, path: str, params: dict | None = None, data: dict | None = None,
                idempotency_key: str | None = None) -> dict:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        resp = self._session.request(method, f"{API}{path}", params=params, data=data, headers=headers, timeout=60)
        if not resp.ok:
            try:
                error = resp.json().get("error", {})
                message = error.get("message") or resp.text[:300]
            except ValueError:
                message = resp.text[:300]
            if resp.status_code in (401, 403):
                message += " Check that the restricted key has Charges: Read, PaymentIntents: Read and Refunds: Write."
            raise RuntimeError(f"Stripe refused {method} {path} ({resp.status_code}): {message}")
        return resp.json()

    def charge(self, id_or_payment: str) -> dict:
        """A charge by its id (ch_/py_), or the latest charge of a payment intent (pi_)."""
        ref = id_or_payment.strip()
        if ref.startswith("pi_"):
            intent = self.request("GET", f"/payment_intents/{ref}", params={"expand[]": "latest_charge"})
            charge = intent.get("latest_charge")
            if not charge:
                raise ValueError(f"Payment {ref} has no charge yet, so there's nothing to refund.")
            return charge
        if not ref.startswith(("ch_", "py_")):
            raise ValueError("Paste a charge id (ch_...) or a payment id (pi_...) from the customer's receipt or Stripe.")
        return self.request("GET", f"/charges/{ref}")

    def refund(self, charge_id: str, amount: int, reason: str, metadata: dict[str, str],
               idempotency_key: str) -> dict:
        """Refund `amount` (minor units) of a charge. reason is duplicate, fraudulent or requested_by_customer."""
        data = {"charge": charge_id, "amount": amount, "reason": reason}
        data.update({f"metadata[{k}]": v for k, v in metadata.items()})
        return self.request("POST", "/refunds", data=data, idempotency_key=idempotency_key)

    def refunds(self, since: int, limit: int = 1000) -> list[dict]:
        """Refunds created since a unix timestamp, newest first, following Stripe's cursor paging."""
        items: list[dict] = []
        params = {"limit": 100, "created[gte]": since}
        while len(items) < limit:
            page = self.request("GET", "/refunds", params=params)
            items += page.get("data", [])
            if not page.get("has_more") or not page.get("data"):
                break
            params["starting_after"] = page["data"][-1]["id"]
        return items[:limit]
