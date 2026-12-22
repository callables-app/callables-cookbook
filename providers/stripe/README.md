# Stripe

Let support refund Stripe charges without a Stripe login. **Refund a charge** is a form with a refund limit, a reason, a note and a "charge must be under 60 days old" check. The restricted Stripe key stays in Callables' secrets, and support never sees it. **Refund log** shows who refunded what, which Stripe's own activity log doesn't track by team member.

| Callable | What it does |
|---|---|
| **Refund a charge** | Refund a charge (`ch_...`) or payment (`pi_...`), in full or in part. Refused if it's over the limit (100 by default), 60 days old or more, disputed, failed, or already refunded. The refund carries the person's name, the reason and the note in its Stripe metadata |
| **Refund log** | Every refund in the last N days: date, who refunded it, amount, reason, note, status, charge. Refunds made in the Stripe dashboard show as "Stripe (not via support)" |

**Refund a charge** has **Dry run** ticked by default: the run checks everything and shows the charge, what's already been refunded and what would be refunded, and changes nothing. Untick it to refund. Running the same refund twice (a double click, a re-run) refunds once: each refund is sent with a Stripe idempotency key.

## How it's built

    providers/stripe/stripe_api.py   the API client: charges, payment intents, refunds, paging, currency units. No callables
    providers/stripe/group.py        the Stripe group and its secrets, declared once
    providers/stripe/refunds.py      Refund a charge (dry run by default) and Refund log

The rules are constants at the top of `refunds.py` (`MAX_AGE_DAYS = 60`, the reasons) and the `STRIPE_REFUND_MAX` secret. Amounts are in the charge's currency, so zero-decimal currencies like JPY work.

## Set it up

### 1. Make a restricted key (once)

In Stripe, open **Developers > API keys** and choose **+ Create restricted key**. Give it only:

- **Charges**: Read
- **PaymentIntents**: Read
- **Refunds**: Write

Everything else stays **None**. Make one in test mode first (`rk_test_...`) to try it; the result says whether it ran in live or test mode.

### 2. Deploy

1. In Callables, open **New project** and pick your fork of this repo. Leave **Folder** empty for the whole cookbook, or set it to `recipes/support_refunds` for just this.
2. Set the project secrets:
   - `STRIPE_API_KEY`: the restricted key
   - `STRIPE_REFUND_MAX` (optional): the most one refund may be, such as `50`. Default `100`

### 3. Give it to support only

A newly deployed function is private: only you, and the workspace's owners and admins, can run it. Invite your support people as **Members**, then in **Refund a charge**'s sharing settings add each of them with **Can run**. Don't share it with the whole workspace. Share **Refund log** with whoever should review refunds, or keep it to admins.

Members can run the form but never see the key, the code or another person's runs. Owners and admins see every run in Callables' run history, with who started it and what they entered, alongside the names in **Refund log**.

## Try it locally

    call check --root recipes/support_refunds
    call stripe refund_charge --charge ch_... --reason "Customer asked" --note "Ticket 1234, double shipped" --refunded-by Ann
    call stripe refund_log --days 7
