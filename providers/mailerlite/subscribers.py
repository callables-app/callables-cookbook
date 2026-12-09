"""MailerLite: your groups and one subscriber's status and groups. Read only."""
from callables import Group

from providers.mailerlite.mailerlite_api import SECRETS, MailerLite

mailerlite = Group("mailerlite", title="MailerLite",
                   description="Your MailerLite groups, and one subscriber's status and groups, live.",
                   secrets=SECRETS)


@mailerlite.deploy(title="Groups")
def groups(name_contains: str | None = None) -> list[dict]:
    """Your MailerLite groups with their subscriber counts."""
    rows = [{"group": g.get("name"), "active": g.get("active_count"), "unsubscribed": g.get("unsubscribed_count"),
             "unconfirmed": g.get("unconfirmed_count"), "bounced": g.get("bounced_count"),
             "created": (g.get("created_at") or "")[:10], "group_id": g["id"]} for g in MailerLite().groups()]
    if name_contains:
        rows = [r for r in rows if name_contains.lower() in (r["group"] or "").lower()]
    return rows


@mailerlite.deploy(title="Find a subscriber")
def find_subscriber(email: str) -> dict:
    """One subscriber's status, name and groups."""
    sub = MailerLite().subscriber(email)
    if not sub:
        raise ValueError(f"No MailerLite subscriber with the email {email.strip()!r}.")
    fields = sub.get("fields") or {}
    return {"email": sub.get("email"), "status": sub.get("status"), "name": fields.get("name"),
            "last_name": fields.get("last_name"), "groups": ", ".join(g.get("name") or g["id"]
                                                                       for g in sub.get("groups") or []) or "none",
            "subscribed": (sub.get("subscribed_at") or "")[:10], "unsubscribed": (sub.get("unsubscribed_at") or "")[:10],
            "subscriber_id": sub.get("id")}
