"""Poketo helpers: signed webhooks, invoice payloads, and IDR conversion.

Kept free of database and HTTP imports so the money math and the signature
check can be unit-tested on their own. Reference: https://poketo.id/docs
(the llms.txt summary describes the whole API).
"""

import hashlib
import hmac
import math
import time
from datetime import datetime, timedelta

# Poketo signs every webhook as HMAC-SHA256 over "<t>.<raw body>" and asks
# receivers to reject timestamps older than five minutes.
SIGNATURE_TOLERANCE_SECONDS = 300

# Poketo invoice amounts are whole rupiah with a Rp10,000 minimum.
MIN_INVOICE_IDR = 10000


def verify_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str,
    *,
    now: int | None = None,
    tolerance_seconds: int = SIGNATURE_TOLERANCE_SECONDS,
) -> bool:
    """True when ``Poketo-Signature: t=<unix>,v1=<hex>`` is valid and fresh."""
    if not signature_header or not secret:
        return False
    parts = dict(part.split("=", 1) for part in signature_header.split(",") if "=" in part)
    timestamp, given = parts.get("t", ""), parts.get("v1", "")
    if not timestamp.isdigit() or not given:
        return False
    if now is None:
        now = int(time.time())
    if abs(now - int(timestamp)) > tolerance_seconds:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, given)


def idr_cost_for_usage(
    cost_usd: float | None, usd_idr_rate: float, markup_percent: float
) -> int | None:
    """Rupiah to debit for one AI reply, or None when the reply carries no
    reported cost to price (reports already value those at list price)."""
    if cost_usd is None or cost_usd <= 0 or usd_idr_rate <= 0:
        return None
    markup = 1.0 + max(markup_percent, 0.0) / 100.0
    return max(1, math.ceil(cost_usd * usd_idr_rate * markup))


def subscription_expiry_after(current: datetime | None, days: int, now: datetime) -> datetime:
    """The new expiry when access is bought again: paid days stack onto a
    still-active period instead of overwriting it."""
    base = current if current is not None and current > now else now
    return base + timedelta(days=max(days, 0))


def invoice_payload(
    *,
    amount_idr: int,
    title: str,
    reference_id: str,
    customer_name: str = "",
    customer_email: str = "",
    customer_phone: str = "",
    metadata: dict | None = None,
) -> dict:
    """The POST /v1/invoices body. ``referenceId`` (<= 64 chars) dedupes on
    Poketo's side; the caller also sends it as the Idempotency-Key header."""
    if amount_idr < MIN_INVOICE_IDR:
        raise ValueError(f"Poketo invoices require at least Rp{MIN_INVOICE_IDR:,}")
    payload: dict = {
        "amount": amount_idr,
        "title": title,
        "referenceId": reference_id[:64],
    }
    customer = {
        key: value
        for key, value in (
            ("name", customer_name),
            ("email", customer_email),
            ("phone", customer_phone),
        )
        if value
    }
    if customer:
        payload["customer"] = customer
    if metadata:
        payload["metadata"] = metadata
    return payload
