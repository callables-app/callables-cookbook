"""Refunds for support, without a Stripe login: a capped, reasoned refund of a charge under 60 days old, and the log
of who refunded what.

Stripe's own activity log doesn't say which team member issued a refund, so every refund made here carries the
person's name, the reason and a note in the refund's metadata. Refund log reads them back from Stripe. Callables'
run history also keeps each run with who started it and what they typed.

Refund has Dry run ticked by default: the run checks everything and shows what would be refunded, and changes
nothing. Untick it to refund.
"""
import os
import time
from typing import Literal

from providers.stripe.group import stripe
from providers.stripe.stripe_api import Stripe, to_major, to_minor, when

MAX_AGE_DAYS = 60
DEFAULT_CAP = 100.0
SOURCE = "callables"
REASONS = {
    "Customer asked": "requested_by_customer",
    "Duplicate charge": "duplicate",
    "Fraudulent": "fraudulent",
}
PREVIEW = "Preview only: nothing refunded. Untick Dry run and run again to refund."


def refund_cap() -> float:
    """The most one refund may be, in the charge's currency: STRIPE_REFUND_MAX, or 100."""
    raw = os.environ.get("STRIPE_REFUND_MAX", "").strip()
    if not raw:
        return DEFAULT_CAP
    try:
        return float(raw)
    except ValueError:
        raise RuntimeError(f"STRIPE_REFUND_MAX must be a number, like 100 (it's {raw!r}).")


def check_refund(charge: dict, amount: float | None, cap: float, now: float) -> int:
    """The amount to refund in minor units, or a ValueError saying why this refund isn't allowed."""
    currency = charge["currency"]
    if not charge.get("paid") or charge.get("status") != "succeeded":
        raise ValueError(f"This charge didn't go through (status: {charge.get('status')}), so there's nothing to refund.")
    if charge.get("disputed"):
        raise ValueError("This charge is disputed. Disputes are handled in Stripe, not refunded: ask an admin.")
    age_days = (now - charge["created"]) / 86400
    if age_days > MAX_AGE_DAYS:
        raise ValueError(f"This charge is {int(age_days)} days old. Support can refund charges under "
                         f"{MAX_AGE_DAYS} days old: ask an admin.")
    left = charge["amount"] - charge.get("amount_refunded", 0)
    if left <= 0:
        raise ValueError("This charge has already been refunded in full.")
    minor = left if amount is None else to_minor(amount, currency)
    if minor <= 0:
        raise ValueError("Amount must be more than 0. Leave it empty to refund what's left of the charge.")
    if minor > left:
        raise ValueError(f"Only {to_major(left, currency):.2f} {currency.upper()} of this charge is left to refund.")
    if minor > to_minor(cap, currency):
        raise ValueError(f"Refunds over {cap:.2f} {currency.upper()} need an admin. "
                         f"This one is {to_major(minor, currency):.2f} {currency.upper()}.")
    return minor


@stripe.deploy(title="Refund a charge")
def refund_charge(
    charge: str,
    reason: Literal["Customer asked", "Duplicate charge", "Fraudulent"],
    note: str,
    refunded_by: str,
    amount: float | None = None,
    dry_run: bool = True,
) -> dict:
    """Refund a customer's Stripe charge, up to the refund limit, if it's under 60 days old.

    Charge is the charge id (ch_...) or payment id (pi_...). Leave Amount empty to refund what's left of the charge,
    or enter a partial amount like 12.50. Note says why, for the log; Refunded by is your name. Untick Dry run to refund.
    """
    note, refunded_by = note.strip(), refunded_by.strip()
    if len(note) < 5:
        raise ValueError("Write a short note about why, such as the ticket number and what went wrong.")
    if not refunded_by:
        raise ValueError("Fill in Refunded by with your name, for the refund log.")
    api = Stripe()
    ch = api.charge(charge)
    currency = ch["currency"]
    minor = check_refund(ch, amount, refund_cap(), time.time())
    summary = {
        "charge": ch["id"],
        "customer": ch.get("billing_details", {}).get("email") or ch.get("receipt_email") or ch.get("customer"),
        "charged": f"{to_major(ch['amount'], currency):.2f} {currency.upper()} on {when(ch['created'])}",
        "already_refunded": f"{to_major(ch.get('amount_refunded', 0), currency):.2f} {currency.upper()}",
        "refund": f"{to_major(minor, currency):.2f} {currency.upper()}",
        "reason": reason,
        "note": note,
        "refunded_by": refunded_by,
        "mode": "live" if api.live else "test",
    }
    if dry_run:
        return {"result": PREVIEW, **summary}
    refund = api.refund(
        ch["id"], minor, REASONS[reason],
        # Stripe metadata values are capped at 500 characters
        metadata={"source": SOURCE, "refunded_by": refunded_by[:500], "note": note[:500]},
        # The same refund retried (a double click, a re-run) is made once: the key changes after each refund
        idempotency_key=f"support-refund-{ch['id']}-{ch.get('amount_refunded', 0)}-{minor}",
    )
    return {"result": f"Refunded: {refund['id']} ({refund['status']}).", "refund_id": refund["id"], **summary}


@stripe.deploy(title="Refund log")
def refund_log(days: int = 30, only_support_refunds: bool = False) -> list[dict]:
    """Every Stripe refund in the last days, newest first, with who issued it, why and the note.

    Refunds made through Refund a charge show the person's name. Refunds made in the Stripe dashboard or by your
    own code show "Stripe (not via support)". Tick Only support refunds to hide those.
    """
    if not 1 <= days <= 365:
        raise ValueError("Days must be between 1 and 365.")
    api = Stripe()
    rows = []
    for r in api.refunds(since=int(time.time()) - days * 86400):
        meta = r.get("metadata") or {}
        via_support = meta.get("source") == SOURCE
        if only_support_refunds and not via_support:
            continue
        currency = r["currency"]
        rows.append({
            "date": when(r["created"]),
            "refunded_by": meta.get("refunded_by", "?") if via_support else "Stripe (not via support)",
            "amount": round(to_major(r["amount"], currency), 2),
            "currency": currency.upper(),
            "reason": r.get("reason") or "",
            "note": meta.get("note", ""),
            "status": r.get("status"),
            "charge": r.get("charge"),
            "refund": r["id"],
        })
    return rows
