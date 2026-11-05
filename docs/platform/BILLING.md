# Billing (Flutterwave v3)

**Status: implemented; logic executed against a MOCKED provider only. It has NOT been tested with Flutterwave test credentials, so payment functionality is NOT approved.** Payments are an OPTIONAL integration (disabled until configured). Run the checklist at the bottom before charging anyone.

## Model
- Four plans; Free needs no checkout. Paid plans are **one-time purchases for `periodDays` (default 30)**. There is **no automatic renewal** — the UI says so; the user pays again to renew. Renewing the same plan before expiry extends from the current expiry; switching plans starts a new period from now (no proration, no refunds). Expiry reverts to Free automatically.
- Price, currency and plan come from the server-side plan document. The browser sends only a plan id; anything else it sends is ignored.
- Manually assigned plans (admin) are marked `planSource: manual` and block self-service checkout/downgrade, so a payment can never silently overwrite an admin decision.

## Flow
1. `POST /api/console/billing/checkout {planId}` → server creates `transactions/{nma-<24hex>}` (`pending`) and calls `POST {FLW_BASE_URL}/payments` (Bearer secret key) with `tx_ref`, server price/currency, `redirect_url = PUBLIC_BASE_URL/billing/return`, customer email from the verified token. Returns Flutterwave's hosted link.
2. Customer pays on Flutterwave. Browser returns to `/billing/return` which only redirects to the SPA (`#/billing-result/<tx_ref>`). **Nothing is granted from the redirect or its query string.**
3. SPA calls `POST /api/console/billing/verify`; the server asks Flutterwave (`GET /transactions/{id}/verify`, or `/transactions/verify_by_reference?tx_ref=` when no id) and requires: provider status `successful`, same `tx_ref`, same currency, amount ≥ price, customer email matches, provider transaction id present. Failures of identity/amount/currency move the transaction to `needs_review` (nothing granted). `pending` stays pending. `failed/cancelled` → `failed`.
4. `POST /api/webhooks/flutterwave` authenticates `verif-hash` against `FLW_SECRET_HASH` (constant-time), claims the event atomically (duplicate deliveries return 200 `duplicate`), then runs the **same** verification — the webhook body is never trusted. Provider unreachable → 503 so Flutterwave retries.
5. The grant is **one atomic transaction** (`transactions`, `users`, `subscriptions`, `plan_history`, `flw_transactions`): concurrent verify/webhook calls produce exactly one grant; a provider transaction id can pay for only one `tx_ref`.

## Admin
Payments page: list/filter, **Re-verify** (also re-evaluates a `needs_review` hold), **Record refund** (removes the entitlement that payment granted). Refunds/chargebacks are issued in the Flutterwave dashboard; **automatic handling of refund/chargeback webhooks is NOT implemented** (event shapes were not verified) — record them manually.

## Not implemented
Recurring/auto-renewal, saved cards, proration, invoices/receipts, tax, automatic refund webhooks, payouts. Only `charge.completed`-style verification is supported.

## Verification checklist (do before going live)
- [ ] Test-mode secret key + secret hash set; checkout opens Flutterwave test page.
- [ ] Pay with a Flutterwave test card → return page shows "Payment confirmed"; plan and entitlement change; transaction `successful`.
- [ ] Webhook delivered (Dashboard → Webhooks shows 200); resend it → response `duplicate`, nothing changes.
- [ ] Failed card → transaction `failed`, plan unchanged. Abandoned checkout stays `pending`.
- [ ] Confirm `GET /v3/transactions/verify_by_reference` behaves as used (written from third-party docs; the by-id path is the primary one for webhooks).
- [ ] Switch to live keys only after all of the above; re-check currency/amount rounding for your currency.
