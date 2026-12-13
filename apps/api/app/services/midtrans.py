"""Midtrans Snap helpers plus the provider-independent billing money math.

The pure money math (IDR conversion, billing tiers, usage split, paid-period
stacking) also lived in the previous provider module and is kept here
unchanged; only the payment transport differs. Midtrans specifics:

- Transactions are created server-side with Snap
  (``POST {base}/snap/v1/transactions``, HTTP Basic auth with the Server Key
  as username and an empty password) and the buyer pays on the returned
  ``redirect_url``.
- Payment notifications are signed as
  ``SHA512(order_id + status_code + gross_amount + SignatureSecretKey)``.
  Since 28 Oct 2026 the Signature Secret Key is separate from the Server
  Key (for default keys created earlier the two share a value); verification
  accepts a match against either configured secret to survive rotation.

Reference: https://docs.midtrans.com/docs/snap-snap-integration-guide
"""

import hashlib
import hmac
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

# Our own minimum invoice size, kept from the previous provider so the
# router's validation messages stay stable.
MIN_INVOICE_IDR = 10000

# Transaction statuses that mean the money has been received.
SETTLED_STATUSES = ("settlement", "capture")

# Statuses after which an unpaid invoice will never settle.
TERMINAL_UNPAID_STATUSES = ("deny", "cancel", "expire", "failure")


def verify_notification_signature(notification: dict, secrets) -> bool:
    """True when ``signature_key`` matches SHA512(order_id+status_code+
    gross_amount+secret) for any of the accepted secrets."""
    given = str(notification.get("signature_key") or "")
    if not given:
        return False
    raw = (
        f"{notification.get('order_id', '')}"
        f"{notification.get('status_code', '')}"
        f"{notification.get('gross_amount', '')}"
    )
    for secret in secrets:
        if not secret:
            continue
        expected = hashlib.sha512(f"{raw}{secret}".encode("utf-8")).hexdigest()
        if hmac.compare_digest(expected, given):
            return True
    return False


def parse_gross_amount(value) -> int | None:
    """Midtrans reports gross amounts as strings like ``"299000.00"``; return
    the integer rupiah, or None when it is not a whole amount."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if amount != amount.to_integral_value() or amount <= 0:
        return None
    return int(amount)


def is_settled_notification(notification: dict) -> bool:
    """True only for a confirmed success: HTTP status_code 200, a settled
    transaction status, and no fraud rejection when FDS ran."""
    if str(notification.get("status_code", "")) != "200":
        return False
    if str(notification.get("transaction_status") or "").lower() not in SETTLED_STATUSES:
        return False
    fraud_status = str(notification.get("fraud_status") or "").lower()
    return fraud_status in ("", "accept")


def transaction_payload(
    *,
    order_id: str,
    amount_idr: int,
    title: str,
    customer_name: str = "",
    customer_email: str = "",
    customer_phone: str = "",
) -> dict:
    """The Snap create-transaction body. ``order_id`` (max 50 chars) is our
    own reference: Midtrans echoes it in every notification, and it is how a
    settlement is matched back to the client it credits."""
    if amount_idr < MIN_INVOICE_IDR:
        raise ValueError(f"Invoices require at least Rp{MIN_INVOICE_IDR:,}")
    payload: dict = {
        "transaction_details": {
            "order_id": order_id[:50],
            "gross_amount": amount_idr,
        },
        "item_details": [
            {
                "id": order_id[:50],
                "name": title[:50],
                "price": amount_idr,
                "quantity": 1,
            }
        ],
        "credit_card": {"secure": True},
    }
    customer: dict = {}
    if customer_name:
        first, _, last = customer_name.partition(" ")
        customer["first_name"] = first
        if last:
            customer["last_name"] = last
    if customer_email:
        customer["email"] = customer_email
    if customer_phone:
        customer["phone"] = customer_phone
    if customer:
        payload["customer_details"] = customer
    return payload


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
) -> int:
    """AI credit granted by one subscription payment of ``amount_idr``.

    The rest of the invoice amount is the platform fee and is not credited to
    any client balance. The granted credit never exceeds what was paid (a
    discounted invoice cannot mint more credit than its amount), and an
    unknown or missing tier falls back to the complete tier's credit."""
    configured = essential_credit_idr if tier == TIER_ESSENTIAL else complete_credit_idr
    return max(0, min(configured, amount_idr))


def split_usage_debit(amount_idr: int, available_credit_idr: int) -> tuple[int, int]:
    """Split one usage debit into (from AI credit, from wallet).

    The subscription's AI credit is spent first; only the remainder comes
    from the wallet top-up balance."""
    from_credit = min(max(available_credit_idr, 0), amount_idr)
    return from_credit, amount_idr - from_credit


def subscription_expiry_after(current: datetime | None, days: int, now: datetime) -> datetime:
    """The new expiry when access is bought again: paid days stack onto a
    still-active period instead of overwriting it."""
    if current is not None and current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    base = current if current is not None and current > now else now
    return base + timedelta(days=max(days, 0))
