---
title: "What needs review before changing the payments ledger?"
aliases: []
type: guide
status: approved
owner: "Payments"
created: 2026-11-12
last_updated: 2026-11-12
source_of_truth: false
sensitivity: public
source_ids: ["E-001", "E-005"]
tags: []
---

# What needs review before changing the payments ledger?

In this fictional payments service, a developer plans to edit `src/payments/ledger.py`.
The path falls under `src/payments/**`, the scope of
[[06-decisions/d-001-store-money-as-integer-cents|D-001, Store money as integer cents]].

**Needs review.** D-001 cites E-001, the retired 2025 finance audit checklist.
Its replacement, E-005, requires a currency code on every stored amount. Before
merging, check that each ledger entry carries its currency. If the team changes
the rule, record a successor to D-001 that cites E-005.

**Applies.** A change to `src/webhooks/refunds.py` matches
[[06-decisions/d-003-make-every-webhook-handler-idempotent|D-003, Make every webhook handler idempotent]].
On the same date, WhyKit found no review signal for that decision. The reviewer
still checks how the handler behaves when the provider retries a refund.

## Reproduce the result

From a checkout of WhyKit, run the review as of 12 November 2026. The command
matches planned paths, so you can run it before creating either file.

```bash
whykit affected --root examples/payments --today 2026-11-12 \
  --files src/payments/ledger.py src/webhooks/refunds.py
```
