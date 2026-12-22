"""The Stripe group, declared once, with its secrets. refunds.py adds callables to it."""
from callables import Group

from providers.stripe.stripe_api import SECRETS

# STRIPE_REFUND_MAX is optional: the most one refund may be, in the charge's currency (default 100)
stripe = Group(
    "stripe",
    title="Stripe",
    description="Refund a Stripe charge with a cap, a reason and a 60-day limit, without a Stripe login, "
                "and see who refunded what. Refunds preview first.",
    secrets=SECRETS + ["STRIPE_REFUND_MAX"],
)
