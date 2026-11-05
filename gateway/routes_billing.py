"""Billing routes: console checkout/verify/history (session auth), browser return redirect, Flutterwave webhook."""
from __future__ import annotations

import hashlib
import hmac
import json

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .auth import Principal, active_user
from .billing import TX_REF_RE, downgrade_to_free, process_transaction, public_txn, start_checkout
from .core import ApiError, audit, effective_plan, now, ok

router = APIRouter(tags=["billing"])


def S(request: Request):
    return request.app.state.gw


class CheckoutIn(BaseModel):
    planId: str = Field(max_length=20)


class VerifyIn(BaseModel):
    txRef: str = Field(pattern=r"^nma-[0-9a-f]{24}$")
    transactionId: str | None = Field(default=None, pattern=r"^\d{1,20}$")


@router.get("/api/console/billing")
def billing(request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    u = s.store.get("users", p.uid) or {}
    plan = effective_plan(s.store, u)
    sub = s.store.get("subscriptions", p.uid)
    txns = s.store.query("transactions", [("uid", "==", p.uid)], order_by="createdAt", desc=True, limit=50)
    return ok(request, {"paymentsConfigured": s.payments_active(), "plan": plan["id"], "planExpired": plan["expired"],
                        "planSource": u.get("planSource", "default"), "planExpiresAt": u.get("planExpiresAt"),
                        "subscription": {k: sub.get(k) for k in ("status", "currentPeriodEnd", "autoRenew", "lastTxRef")} if sub else None,
                        "transactions": [public_txn(t) for t in txns],
                        "notice": "Plans are one-time purchases for one period and do not renew automatically; pay again to renew."})


@router.post("/api/console/billing/checkout", status_code=201)
async def checkout(body: CheckoutIn, request: Request, p: Principal = Depends(active_user)):
    r = await start_checkout(S(request), p.uid, p.get("email") or "", p.get("name") or "", body.planId)
    return ok(request, r, status=201)


@router.post("/api/console/billing/verify")
async def verify(body: VerifyIn, request: Request, p: Principal = Depends(active_user)):
    s = S(request)
    txn = await anyio.to_thread.run_sync(s.store.get, "transactions", body.txRef)
    if not txn or txn["uid"] != p.uid:  # same 404 for foreign and unknown references
        raise ApiError(404, "transaction_not_found", "Transaction not found.")
    res = await process_transaction(s, body.txRef, body.transactionId, actor="user_verify")
    return ok(request, res)


@router.post("/api/console/billing/downgrade")
def downgrade(request: Request, p: Principal = Depends(active_user)):
    return ok(request, downgrade_to_free(S(request), p.uid))


@router.get("/billing/return", include_in_schema=False)
def billing_return(tx_ref: str = "", transaction_id: str = "", status: str = ""):
    """Flutterwave sends the customer's browser here. Query values are UNTRUSTED: they are only passed to the SPA, which asks the
    server to verify with Flutterwave. Nothing is granted here."""
    if not TX_REF_RE.match(tx_ref):
        return RedirectResponse("/#/plans", status_code=303)
    tid = f"/{transaction_id}" if transaction_id.isdigit() and len(transaction_id) <= 20 else ""
    return RedirectResponse(f"/#/billing-result/{tx_ref}{tid}", status_code=303)


@router.post("/api/webhooks/flutterwave", include_in_schema=False)
async def webhook(request: Request):
    s = S(request)
    if s.store is None or not s.payments_active():
        raise ApiError(503, "payments_not_configured", "Online payments are not enabled on this deployment.")
    secret = s.integrations.config("flutterwave")["FLW_SECRET_HASH"]
    sent = request.headers.get("verif-hash", "")
    if not hmac.compare_digest(sent.encode(), secret.encode()):  # Flutterwave v3 sends the dashboard secret hash in `verif-hash`
        raise ApiError(401, "invalid_signature", "Invalid webhook signature.")
    try:
        payload = json.loads(await request.body())
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    except (ValueError, AttributeError):
        raise ApiError(400, "invalid_payload", "Body must be JSON.")
    ref, fid = data.get("tx_ref"), data.get("id")
    if not isinstance(ref, str) or not TX_REF_RE.match(ref):
        return ok(request, {"status": "ignored"})  # not one of ours; 200 so Flutterwave stops retrying
    event_key = hashlib.sha256(f"{payload.get('event') or payload.get('event.type')}:{fid}:{ref}:{data.get('status')}".encode()).hexdigest()

    def claim(tx):  # replay/duplicate protection: first delivery claims the event atomically
        e = tx.get("webhook_events", event_key)
        if e and e.get("state") == "done":
            return "duplicate"
        tx.set("webhook_events", event_key, {"txRef": ref, "state": "processing", "receivedAt": now(), "attempts": (e or {}).get("attempts", 0) + 1})
        return "claimed"

    if await anyio.to_thread.run_sync(s.store.transact, claim) == "duplicate":
        return ok(request, {"status": "duplicate"})
    res = await process_transaction(s, ref, fid, actor="webhook")  # raises 503 (-> Flutterwave retries) if verification is unavailable
    if res.get("status") == "pending":  # not final: leave the event re-processable so a redelivery can still complete it
        await anyio.to_thread.run_sync(s.store.delete, "webhook_events", event_key)
    else:
        await anyio.to_thread.run_sync(s.store.update, "webhook_events", event_key, {"state": "done", "result": res.get("status"), "doneAt": now()})
    return ok(request, {"status": res.get("status")})
