"""Exactly four default plans. All numbers are configurable STARTING VALUES that administrators can edit.
Seeding is idempotent: existing plan documents (and admin edits) are never overwritten."""
from __future__ import annotations

DEFAULT_PLANS = [
    {"id": "free", "name": "Free", "order": 0, "priceMonthly": 0, "currency": "USD", "periodDays": 30, "monthlyQuota": 500, "requestsPerMinute": 10, "concurrency": 2,
     "maxResolution": 480, "entitlements": {"files": False, "stream": True, "download": False, "proxy": False}, "features": ["Search, trending, details and suggestions", "No checkout required"], "description": "Genuinely usable, limited.", "available": True},
    {"id": "starter", "name": "Starter", "order": 1, "priceMonthly": 9, "currency": "USD", "periodDays": 30, "monthlyQuota": 10000, "requestsPerMinute": 60, "concurrency": 5,
     "maxResolution": 720, "entitlements": {"files": True, "stream": True, "download": True, "proxy": False}, "features": ["Everything in Free", "File metadata endpoint", "Higher limits"], "description": "Entry paid tier.", "available": True},
    {"id": "pro", "name": "Pro", "order": 2, "priceMonthly": 29, "currency": "USD", "periodDays": 30, "monthlyQuota": 100000, "requestsPerMinute": 300, "concurrency": 15,
     "maxResolution": 1080, "entitlements": {"files": True, "stream": True, "download": True, "proxy": False}, "features": ["Everything in Starter", "10x Starter quota"], "description": "Higher quota and rate limits.", "available": True},
    {"id": "business", "name": "Business", "order": 3, "priceMonthly": 99, "currency": "USD", "periodDays": 30, "monthlyQuota": 1000000, "requestsPerMinute": 1200, "concurrency": 50,
     "maxResolution": 2160, "entitlements": {"files": True, "stream": True, "download": True, "proxy": True}, "features": ["Everything in Pro", "Highest standard limits"], "description": "Highest standard tier.", "available": True},
]
PLAN_IDS = {p["id"] for p in DEFAULT_PLANS}
DEFAULT_PLAN_ID = "free"
EDITABLE_FIELDS = {"maxResolution", "name", "priceMonthly", "currency", "periodDays", "monthlyQuota", "requestsPerMinute", "concurrency", "entitlements", "features", "description", "available"}
ENTITLEMENT_KEYS = {"files", "stream", "download", "proxy"}
DEFAULTS_BY_ID = {pl["id"]: pl for pl in DEFAULT_PLANS}


def seed_plans(store) -> int:
    """Create missing plans; for existing plans only ADD fields that did not exist yet (e.g. after an upgrade). Never overwrite."""
    created = 0
    for plan in DEFAULT_PLANS:
        existing = store.get("plans", plan["id"])
        if existing is None:
            store.set("plans", plan["id"], dict(plan))
            created += 1
        else:
            missing = {k: v for k, v in plan.items() if k not in existing}
            ent = {**plan.get("entitlements", {}), **(existing.get("entitlements") or {})}  # add NEW entitlements, keep admin choices
            if ent != existing.get("entitlements"):
                missing["entitlements"] = ent
            if missing:
                store.update("plans", plan["id"], missing)
    return created
