# MailerLite

Your [MailerLite](https://www.mailerlite.com) groups and subscribers, live and read only. It uses the current MailerLite API (`connect.mailerlite.com`), not MailerLite Classic.

It's part of the [Teachable to MailerLite](../../recipes/teachable_mailerlite/) recipe, which puts every Teachable student in a MailerLite group per course.

| Callable | What it does |
|---|---|
| **Groups** | Your groups with their active, unsubscribed, unconfirmed and bounced counts. **Name contains** filters them |
| **Find a subscriber** | One subscriber by email: status, name, groups, and when they subscribed or unsubscribed |

`mailerlite_api.py` is the client, with no callables in it, so recipes import it: `from providers.mailerlite.mailerlite_api import MailerLite`. It lists groups and their members, finds subscribers, upserts a subscriber into groups (`POST /api/subscribers`, which only ever adds groups), and assigns and unassigns groups. It never passes `resubscribe`, so nobody who unsubscribed, bounced or was marked junk is reactivated. It keeps under MailerLite's 120 requests a minute and retries a 429.

## Set it up

1. In MailerLite, open **Integrations > MailerLite API** and generate a token.
2. In the project's secrets, set `MAILERLITE_API_KEY`.

## Run locally

Put `MAILERLITE_API_KEY` in `.env` at the top of the repo, then:

    pip install callables -r requirements.txt
    call mailerlite groups
    call mailerlite find_subscriber --email jane@example.com
