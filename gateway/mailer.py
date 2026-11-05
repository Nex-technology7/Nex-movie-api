"""Optional Resend mailer. A no-op (returns False) unless the email integration is active. Failures are logged, never raised."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger("gateway.mail")


class ResendMailer:
    def __init__(self, manager):
        self.m = manager

    def available(self) -> bool:
        return self.m.active("email")

    def send(self, to: str, subject: str, text: str) -> bool:
        if not to or not self.available():
            return False
        cfg = self.m.config("email")
        try:
            r = httpx.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {cfg['RESEND_API_KEY']}"}, timeout=10,
                           json={"from": cfg["EMAIL_FROM"], "to": [to], "subject": subject[:200], "text": text[:5000]})
            if r.status_code >= 300:
                log.warning("resend returned %s", r.status_code)
            return r.status_code < 300
        except httpx.HTTPError as e:
            log.warning("resend unreachable: %s", type(e).__name__)
            return False
