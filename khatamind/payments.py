"""UPI payment links + signed payment-webhook verification (sandbox).

Links are standard UPI deep links (`upi://pay?...`) that open any UPI app, plus a hosted
page with a QR code. In sandbox mode the page has a "simulate payment" button that calls
the webhook with a valid HMAC signature, exactly like a payment gateway would
(Razorpay/Cashfree style: HMAC-SHA256 of the raw body in a header).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import quote, urlencode

from .config import Settings
from .db import DB

SIGNATURE_HEADER = "X-KhataMind-Signature"


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(body: bytes, signature: str | None, secret: str) -> bool:
    return bool(signature) and hmac.compare_digest(sign(body, secret), signature)


def upi_uri(vpa: str, payee: str, amount: float, ref: str, note: str) -> str:
    return "upi://pay?" + urlencode({"pa": vpa, "pn": payee, "am": f"{amount:.2f}", "cu": "INR",
                                     "tr": ref, "tn": note}, quote_via=quote)


class Payments:
    def __init__(self, s: Settings, db: DB):
        self.s, self.db = s, db

    def create_link(self, phone: str, amount: float, order_id: int | None = None, note: str = "") -> dict:
        ref = "KM" + secrets.token_hex(4).upper()
        uri = upi_uri(self.s.shop_upi_vpa, self.s.shop_name, amount, ref, note or f"KhataMind {ref}")
        page = f"{self.s.public_base_url}/pay/{ref}"
        self.db.x("INSERT INTO payments(ref, phone, order_id, amount, status, link, created_at) VALUES (?,?,?,?,?,?,?)",
                  (ref, phone, order_id, round(amount, 2), "pending", uri, time.time()))
        return {"ref": ref, "upi": uri, "page": page, "amount": amount}

    def sandbox_webhook_body(self, ref: str, txn: str | None = None, amount: float | None = None) -> tuple[bytes, str]:
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,))
        body = json.dumps({"event": "payment.captured", "ref": ref,
                           "amount": amount if amount is not None else (link or {}).get("amount", 0),
                           "txn_id": txn or "UTR" + secrets.token_hex(5).upper(), "method": "upi"}).encode()
        return body, sign(body, self.s.payment_webhook_secret)
