"""Flutterwave (API v3) billing: hosted checkout, server-side verification, atomic idempotent entitlement grants.

Rules enforced here:
 * price/currency/plan come ONLY from trusted server-side plan data; the browser sends just a plan id.
 * a paid plan is granted ONLY after Flutterwave's verify endpoint says successful with matching tx_ref/currency/amount
   (browser redirects and webhook payloads are never trusted by themselves);
 * the grant is one atomic transaction, so duplicate webhooks / concurrent verifications can never double-grant;
 * billing is one-time per period (periodDays). There is NO automatic recurring billing; renewal = pay again."""
from __future__ import annotations

import re
import secrets
from decimal import Decimal, InvalidOperation

import anyio
import httpx

from .core import ApiError, AppState, audit, now
from .plans import PLAN_IDS

TX_REF_RE = re.compile(r"^nma-[0-9a-f]{24}$")


class FlwError(Exception):
    def __init__(self, message: str, unavailable: bool = False):
        super().__init__(message)
        self.unavailable = unavailable


class FlutterwaveClient:
    """Thin wrapper over the official v3 REST API. `transport` lets tests inject mocked responses (no network)."""

    def __init__(self, cfg: dict, timeout: float = 15, transport: httpx.AsyncBaseTransport | None = None):
        self.secret, self.timeout, self.transport = cfg["FLW_SECRET_KEY"], timeout, transport
        self.base = (cfg.get("FLW_BASE_URL") or "https://api.flutterwave.com/v3").rstrip("/")

    async def _call(self, method: str, path: str, **kw) -> dict:
        headers = {"Authorization": f"Bearer {self.secret}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(base_url=self.base, timeout=self.timeout, transport=self.transport) as c:
                r = await c.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as e:
            raise FlwError(f"network error: {type(e).__name__}", unavailable=True)
        if r.status_code >= 500:
            raise FlwError(f"flutterwave {r.status_code}", unavailable=True)
        try:
            return r.json()
        except ValueError:
            raise FlwError("non-JSON response from Flutterwave", unavailable=True)

    async def create_payment(self, payload: dict) -> str:
        j = await self._call("POST", "/payments", json=payload)
        link = (j.get("data") or {}).get("link")
        if j.get("status") != "success" or not link:
            raise FlwError(j.get("message") or "Flutterwave rejected the payment request")
        return link

    async def verify(self, tx_ref: str, transaction_id: str | int | None = None) -> dict:
        """Returns Flutterwave's raw JSON. By id when known, else by merchant reference."""
        if transaction_id:
            return await self._call("GET", f"/transactions/{int(transaction_id)}/verify")
        return await self._call("GET", "/transactions/verify_by_reference", params={"tx_ref": tx_ref})


def _dec(v) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def _flw(state: AppState):
    c = state.flw()
    if c is None or not state.settings.public_base_url:
        raise ApiError(503, "payments_not_configured", "Online payments are not available on this deployment. An administrator can enable them under Admin > Integrations.")
    return c


def _receipt(state: AppState, txn: dict):
    """Best-effort email receipt through the OPTIONAL email integration. Never affects the payment outcome."""
    try:
        if state.mailer and txn.get("email"):
            state.mailer.send(txn["email"], "Nex Movie API payment received", f"Thanks! Your {txn['planId']} plan is active. Reference: {txn['txRef']}. Amount: {txn['currency']} {txn['amount']}.")
    except Exception:
        pass


def public_txn(t: dict) -> dict:
    return {k: t.get(k) for k in ("txRef", "planId", "amount", "currency", "status", "granted", "createdAt", "updatedAt", "failureReason")}


async def start_checkout(state: AppState, uid: str, email: str, name: str, plan_id: str) -> dict:
    flw, store, cfg = _flw(state), state.store, state.settings
    opts = (state.integrations.config("flutterwave").get("FLW_PAYMENT_OPTIONS") if state.integrations else None)
    if plan_id not in PLAN_IDS or plan_id == "free":
        raise ApiError(422, "invalid_plan", "Choose a paid plan: starter, pro or business.")
    plan = await anyio.to_thread.run_sync(store.get, "plans", plan_id)
    user = await anyio.to_thread.run_sync(store.get, "users", uid)
    if not plan or not plan.get("available", True) or not plan.get("priceMonthly"):
        raise ApiError(409, "plan_unavailable", "That plan is not available for purchase.")
    if not user or user.get("status") != "active":
        raise ApiError(403, "account_inactive", "Account is not active.")
    if user.get("planSource") == "manual" and user.get("planId") != "free" and not (user.get("planExpiresAt") and user["planExpiresAt"] < now()):
        raise ApiError(409, "manual_plan_active", "An administrator assigned your current plan. Contact support to change it.")
    pend = await anyio.to_thread.run_sync(lambda: store.query("transactions", [("uid", "==", uid), ("status", "==", "pending")], order_by="createdAt", desc=True, limit=5))
    if sum(1 for t in pend if t["createdAt"] > now() - 3600) >= 5:
        raise ApiError(429, "too_many_pending", "Too many unfinished checkouts. Complete or wait before starting another.", headers={"Retry-After": "600"})

    ref = "nma-" + secrets.token_hex(12)
    amount, currency = plan["priceMonthly"], plan["currency"]  # trusted server-side values only
    txn = {"txRef": ref, "uid": uid, "email": email, "planId": plan_id, "amount": amount, "currency": currency, "periodDays": plan.get("periodDays", 30),
           "status": "pending", "granted": False, "createdAt": now(), "updatedAt": now(), "provider": "flutterwave"}
    await anyio.to_thread.run_sync(store.set, "transactions", ref, txn)
    payload = {"tx_ref": ref, "amount": amount, "currency": currency, "redirect_url": f"{cfg.public_base_url}/billing/return",
               "customer": {"email": email, "name": name or email}, "meta": {"uid": uid, "plan_id": plan_id},
               "customizations": {"title": "Nex Movie API", "description": f"{plan['name']} plan ({plan.get('periodDays', 30)} days)"}}
    if opts:
        payload["payment_options"] = opts
    try:
        link = await flw.create_payment(payload)
    except FlwError as e:
        await anyio.to_thread.run_sync(store.update, "transactions", ref, {"status": "failed", "failureReason": "initialization_failed", "updatedAt": now()})
        raise ApiError(502 if not e.unavailable else 503, "checkout_unavailable", "Could not start checkout with the payment provider. Try again shortly.")
    return {"txRef": ref, "link": link}


def _set_status(store, ref: str, from_states: tuple, status: str, reason: str | None = None) -> bool:
    def fn(tx):
        t = tx.get("transactions", ref)
        if not t or t["status"] not in from_states:
            return False
        t.update({"status": status, "updatedAt": now(), "failureReason": reason})
        tx.set("transactions", ref, t)
        return True
    return store.transact(fn)


def _grant(store, ref: str, flw_id, ts: float) -> str:
    """ONE atomic transaction: claim the provider transaction id, update subscription/user/history, mark the txn granted."""
    def fn(tx):
        t = tx.get("transactions", ref)
        idmap = tx.get("flw_transactions", str(flw_id))
        user = tx.get("users", t["uid"]) if t else None
        plan = tx.get("plans", t["planId"]) if t else None
        if not t:
            return "unknown"
        if t.get("granted"):
            return "already_granted"
        if t["status"] not in ("pending", "failed"):
            return t["status"]  # refunded / needs_review are never auto-granted
        problem = None
        if idmap and idmap.get("txRef") != ref:
            problem = "provider_transaction_reused"
        elif not user or user.get("status") == "deleted":
            problem = "user_missing"
        elif not plan:
            problem = "plan_missing"
        elif user.get("planSource") == "manual" and user.get("planId") != "free" and not (user.get("planExpiresAt") and user["planExpiresAt"] < ts):
            problem = "manual_plan_active"
        if problem:
            t.update({"status": "needs_review", "failureReason": problem, "flwTransactionId": str(flw_id), "updatedAt": ts})
            tx.set("transactions", ref, t)
            return "needs_review"
        same_active = user.get("planId") == t["planId"] and user.get("planSource") == "payment" and (user.get("planExpiresAt") or 0) > ts
        start = user["planExpiresAt"] if same_active else ts
        end = start + t.get("periodDays", 30) * 86400
        old = user.get("planId")
        user.update({"planId": t["planId"], "planSource": "payment", "planExpiresAt": end, "quotaOverride": None})
        tx.set("users", user["uid"], user)
        tx.set("subscriptions", user["uid"], {"uid": user["uid"], "planId": t["planId"], "status": "active", "currentPeriodEnd": end, "lastTxRef": ref,
                                              "source": "payment", "autoRenew": False, "updatedAt": ts})
        tx.set("plan_history", f"pay_{ref}", {"uid": user["uid"], "from": old, "to": t["planId"], "expiresAt": end, "by": "system:flutterwave",
                                              "source": "payment", "txRef": ref, "reason": "verified payment", "ts": ts})
        t.update({"status": "successful", "granted": True, "flwTransactionId": str(flw_id), "verifiedAt": ts, "updatedAt": ts, "failureReason": None})
        tx.set("transactions", ref, t)
        tx.set("flw_transactions", str(flw_id), {"txRef": ref, "ts": ts})
        return "granted"
    return store.transact(fn)


async def process_transaction(state: AppState, tx_ref: str, transaction_id=None, actor: str = "system") -> dict:
    """Verify with Flutterwave and, only if every check passes, grant. Safe to call repeatedly and concurrently."""
    flw, store = _flw(state), state.store
    txn = await anyio.to_thread.run_sync(store.get, "transactions", tx_ref)
    if not txn:
        return {"status": "unknown"}
    if txn.get("granted") or txn["status"] in ("refunded", "needs_review"):
        return {"status": txn["status"], "alreadyProcessed": True}
    try:
        resp = await flw.verify(tx_ref, transaction_id)
    except (FlwError, ValueError):
        raise ApiError(503, "verification_unavailable", "Could not reach the payment provider to verify. It will be retried.", headers={"Retry-After": "30"})
    data = resp.get("data") or {}
    if resp.get("status") != "success" or not data:
        return {"status": "pending", "detail": "provider has no completed record yet"}
    pstatus = str(data.get("status", "")).lower()
    if pstatus in ("failed", "cancelled"):
        await anyio.to_thread.run_sync(_set_status, store, tx_ref, ("pending",), "failed", f"provider_{pstatus}")
        return {"status": "failed"}
    if pstatus != "successful":
        return {"status": "pending"}  # pending / processing / unknown: never grant
    paid, due = _dec(data.get("amount")), _dec(txn["amount"])
    email_ok = not data.get("customer", {}).get("email") or data["customer"]["email"].strip().lower() == (txn.get("email") or "").strip().lower()
    bad = None
    if data.get("tx_ref") != tx_ref:
        bad = "reference_mismatch"
    elif str(data.get("currency", "")).upper() != txn["currency"].upper():
        bad = "currency_mismatch"
    elif paid is None or due is None or paid < due:
        bad = "amount_mismatch"
    elif not data.get("id"):
        bad = "missing_provider_id"
    elif transaction_id and str(data.get("id")) != str(transaction_id):
        bad = "transaction_id_mismatch"
    elif not email_ok:
        bad = "customer_mismatch"
    if bad in ("reference_mismatch", "transaction_id_mismatch"):  # caller-supplied id pointed elsewhere: change nothing
        return {"status": "pending", "reason": bad}
    if bad:
        await anyio.to_thread.run_sync(_set_status, store, tx_ref, ("pending", "failed"), "needs_review", bad)
        await anyio.to_thread.run_sync(audit, state, "system:billing", "payment.rejected", txn["uid"], {"txRef": tx_ref, "reason": bad})
        return {"status": "needs_review", "reason": bad}
    outcome = await anyio.to_thread.run_sync(_grant, store, tx_ref, data["id"], now())
    if outcome == "granted":
        await anyio.to_thread.run_sync(audit, state, f"system:{actor}", "payment.granted", txn["uid"], {"txRef": tx_ref, "plan": txn["planId"]})
        await anyio.to_thread.run_sync(_receipt, state, txn)
        return {"status": "successful", "granted": True}
    if outcome == "already_granted":
        return {"status": "successful", "alreadyProcessed": True}
    return {"status": outcome}


def refund_transaction(state: AppState, tx_ref: str, admin_uid: str, reason: str) -> dict:
    """Admin records a refund/chargeback handled in the Flutterwave dashboard; entitlements from that payment are removed."""
    ts = now()

    def fn(tx):
        t = tx.get("transactions", tx_ref)
        if not t:
            return None
        user = tx.get("users", t["uid"])
        sub = tx.get("subscriptions", t["uid"])
        if t["status"] == "refunded":
            return t
        t.update({"status": "refunded", "updatedAt": ts, "failureReason": reason[:200]})
        tx.set("transactions", tx_ref, t)
        if user and sub and sub.get("lastTxRef") == tx_ref:
            user.update({"planId": "free", "planSource": "none", "planExpiresAt": None})
            sub.update({"status": "cancelled", "updatedAt": ts})
            tx.set("users", user["uid"], user)
            tx.set("subscriptions", user["uid"], sub)
            tx.set("plan_history", f"refund_{tx_ref}", {"uid": user["uid"], "from": t["planId"], "to": "free", "by": admin_uid, "source": "refund", "txRef": tx_ref, "reason": reason[:200], "ts": ts})
        return t

    res = state.store.transact(fn)
    if res is None:
        raise ApiError(404, "transaction_not_found", "Transaction not found.")
    audit(state, admin_uid, "payment.refund_recorded", res["uid"], {"txRef": tx_ref, "reason": reason[:200]})
    return res


def downgrade_to_free(state: AppState, uid: str) -> dict:
    ts = now()

    def fn(tx):
        u = tx.get("users", uid)
        sub = tx.get("subscriptions", uid)
        if not u:
            return "missing"
        if u.get("planSource") == "manual" and u.get("planId") != "free":
            return "manual"
        old = u.get("planId")
        u.update({"planId": "free", "planSource": "user", "planExpiresAt": None})
        tx.set("users", uid, u)
        if sub:
            sub.update({"status": "cancelled", "updatedAt": ts})
            tx.set("subscriptions", uid, sub)
        tx.set("plan_history", f"dg_{uid}_{int(ts)}", {"uid": uid, "from": old, "to": "free", "by": uid, "source": "user", "reason": "user downgrade (no refund)", "ts": ts})
        return "ok"

    r = state.store.transact(fn)
    if r == "manual":
        raise ApiError(409, "manual_plan_active", "An administrator assigned your plan; contact support to change it.")
    if r == "missing":
        raise ApiError(404, "profile_missing", "Profile not found.")
    return {"planId": "free"}
