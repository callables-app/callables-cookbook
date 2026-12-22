# Support refunds

Deploy only the Stripe refund tool, as its own project: set **Folder** to `recipes/support_refunds`. Its `callables.toml` brings in [`providers/stripe/`](../../providers/stripe/), so the project gets **Refund a charge** and **Refund log** and nothing else from the cookbook, with its own secrets and sharing.

```toml
include = ["providers/stripe"]
```

Set `STRIPE_API_KEY` (a restricted key: Charges Read, PaymentIntents Read, Refunds Write) and optionally `STRIPE_REFUND_MAX`, then share **Refund a charge** with your support people only. The full setup is in [`providers/stripe/README.md`](../../providers/stripe/README.md).

    call check --root recipes/support_refunds
