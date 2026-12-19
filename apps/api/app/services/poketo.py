"""Poketo helpers: signed webhooks, invoice payloads, and IDR conversion.

Kept free of database and HTTP imports so the money math and the signature
check can be unit-tested on their own. Reference: https://poketo.id/docs
(the llms.txt summary describes the whole API).

Billing ran on Midtrans Snap for a short stint and returned here: the
tier/credit money math below is provider-independent and unchanged, only
the payment transport differs.
"""

import calendar
import hashlib
import hmac
import math
import time
from datetime import datetime

# Poketo signs every webhook as HMAC-SHA256 over "<t>.<raw body>" and asks
# receivers to reject timestamps older than five minutes.
SIGNATURE_TOLERANCE_SECONDS = 300

# --- Coins model (0074) ---
# 1 AI reply = 1 coin (Rp50 per chat). Rp50,000 = 1,000 coins.
COIN_PRICE_IDR = 50  # rupiah per coin
COINS_PER_PACK = 1_000  # coins per top-up pack
COIN_PACK_PRICE_IDR = COINS_PER_PACK * COIN_PRICE_IDR  # Rp50,000

# Poketo invoice amounts are whole rupiah with a Rp10,000 minimum.
MIN_INVOICE_IDR = 10000


def coin_amount_idr(coins: int) -> int:
    """Rupiah amount for a given number of coins."""
    return coins * COIN_PRICE_IDR


def coins_from_idr(amount_idr: int) -> int:
    """Number of coins for a given rupiah amount."""
    return amount_idr // COIN_PRICE_IDR


def coin_pack_price_idr() -> int:
    """Rupiah price of a coin pack (Rp50,000)."""
    return COIN_PACK_PRICE_IDR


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


TIER_ESSENTIAL = "essential"
TIER_COMPLETE = "complete"
BILLING_TIERS = (TIER_ESSENTIAL, TIER_COMPLETE)


def tier_credit_idr(
    tier: str | None,
    amount_idr: int,
    *,
    essential_credit_idr: int,
    complete_credit_idr: int,
    months: int = 1,
) -> int:
    """AI credit granted by one subscription payment of ``amount_idr``.

    A prepaid term grants its months of credit at once into one bucket that
    expires with the paid period. The rest of the invoice amount is the
    platform fee and is not credited to any client balance. The granted
    credit never exceeds what was paid (a discounted invoice cannot mint
    more credit than its amount), and an unknown or missing tier falls back
    to the complete tier's credit."""
    per_month = essential_credit_idr if tier == TIER_ESSENTIAL else complete_credit_idr
    configured = per_month * max(months, 1)
    return max(0, min(configured, amount_idr))


def prepaid_price_idr(monthly_price_idr: int, months: int, discount_percent: float) -> int:
    """Invoice amount for ``months`` of a tier, with the term's discount."""
    discount = 1.0 - max(discount_percent, 0.0) / 100.0
    return max(MIN_INVOICE_IDR, math.ceil(monthly_price_idr * months * discount))


def split_usage_debit(amount_idr: int, available_credit_idr: int) -> tuple[int, int]:
    """Split one usage debit into (from AI credit, from wallet).

    The subscription's AI credit is spent first; only the remainder comes
    from the wallet top-up balance."""
    from_credit = min(max(available_credit_idr, 0), amount_idr)
    return from_credit, amount_idr - from_credit


def _add_months(moment: datetime, months: int) -> datetime:
    """The same day ``months`` later, clamped to the last day of a shorter
    month (31 Jan + 1 month = 28 Feb), keeping the time and timezone."""
    index = moment.month - 1 + months
    year = moment.year + index // 12
    month = index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def subscription_expiry_after(current: datetime | None, months: int, now: datetime) -> datetime:
    """The new expiry when access is bought again: paid months stack onto a
    still-active period instead of overwriting it, and a calendar month lands
    on the same date next month."""
    base = current if current is not None and current > now else now
    return _add_months(base, max(months, 0))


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
