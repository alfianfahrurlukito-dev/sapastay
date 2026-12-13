"""Wallet billing on Midtrans Snap invoices.

Money movements, all journaled in ``ledger_entries``:

- credit: a settled Midtrans notification for an order this deployment
  created (the ``payment_invoices`` row carries the client, agency, kind,
  and tier) either tops up the wallet (``topup``), extends the paid period
  and grants the plan's AI credit (``subscription``; the rest of the amount
  is the platform fee), or records the one-time PMS setup fee without
  crediting any balance (``pms_setup``);
- debit: the usage hook below runs inside ``record_usage`` after every AI
  reply and debits the rupiah value of the reply's reported cost, spending
  the current period's AI credit first and the wallet second.

Everything is a no-op while ``billing_enabled`` is false, so an installation
that does not sell usage keeps behaving exactly as before.
"""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Agent, Client, LedgerEntry, PaymentInvoice, UsageRecord, new_uuid, now_utc
from . import midtrans
from .usage import register_usage_hook

logger = logging.getLogger(__name__)

_INVOICE_KINDS = {"topup", "subscription", "pms_setup"}


def billing_configured() -> bool:
    settings = get_settings()
    return bool(settings.billing_enabled and settings.midtrans_server_key)


def resolve_billing_tier(value: str | None, fallback: str | None = None) -> str:
    """The billing tier named by ``value``, else ``fallback``, else complete."""
    if value in midtrans.BILLING_TIERS:
        return value
    if fallback in midtrans.BILLING_TIERS:
        return fallback
    return midtrans.TIER_COMPLETE


def subscription_price_idr(settings, tier: str) -> int:
    """Default invoice amount for one subscription period of ``tier``."""
    if tier == midtrans.TIER_ESSENTIAL:
        return settings.billing_essential_price_idr
    return settings.billing_subscription_price_idr


def effective_ai_credit(client: Client, now=None) -> tuple[int, datetime | None]:
    """The client's spendable AI credit and its expiry, right now.

    Credit whose period has ended reads as zero here; the stored balance is
    cleared lazily by the next debit or grant that touches it."""
    expires_at = client.ai_credit_expires_at
    if expires_at is not None:
        moment = now or now_utc()
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= moment:
            return 0, None
    return client.ai_credit_balance_idr, expires_at


def _client_for_usage(
    db: Session, record: UsageRecord, conversation=None
) -> Client | None:
    client_id = conversation.client_id if conversation is not None else None
    if client_id is None and record.agent_id is not None:
        agent = db.get(Agent, record.agent_id)
        client_id = agent.client_id if agent is not None else None
    if client_id is None:
        return None
    # Ownership boundary: the wallet is only touched through the agency the
    # usage record already belongs to.
    return db.execute(
        select(Client).where(Client.id == client_id, Client.agency_id == record.agency_id)
    ).scalar_one_or_none()


def debit_usage(db: Session, record: UsageRecord, completion, conversation=None, message=None) -> None:
    """Usage hook: debit one reply's rupiah cost from its client's AI credit, then wallet.

    Runs inside the caller's session before its commit, so the debit and the
    usage record land together or not at all. A reply whose provider reported
    no cost cannot be priced here; the reports already value it at list
    price, and it is left undebited rather than guessed at."""
    if not billing_configured():
        return
    settings = get_settings()
    amount = midtrans.idr_cost_for_usage(
        record.cost_usd, settings.billing_usd_idr_rate, settings.billing_markup_percent
    )
    if amount is None:
        return
    reference = f"usage:{record.id}"
    already = db.execute(
        select(LedgerEntry.id).where(LedgerEntry.reference == reference)
    ).first()
    if already is not None:
        return
    client = _client_for_usage(db, record, conversation)
    if client is None:
        logger.warning("No billable client for usage record %s", record.id)
        return
    # Spend the current period's AI credit first (an expired leftover is
    # discarded here), then the wallet. The journal entry keeps the split in
    # its note so the two balances stay reconcilable against it.
    available_credit, credit_expires_at = effective_ai_credit(client)
    from_credit, from_wallet = midtrans.split_usage_debit(amount, available_credit)
    client.ai_credit_balance_idr = available_credit - from_credit
    client.ai_credit_expires_at = credit_expires_at
    client.wallet_balance_idr -= from_wallet
    note = f"{record.provider}/{record.model}"
    if from_credit:
        note += f"; AI credit Rp{from_credit:,}, wallet Rp{from_wallet:,}"
    db.add(
        LedgerEntry(
            id=new_uuid(),
            agency_id=record.agency_id,
            client_id=client.id,
            kind="ai_debit",
            amount_idr=-amount,
            tokens=(record.input_tokens or 0) + (record.output_tokens or 0),
            reference=reference,
            note=note,
        )
    )


def register_billing_hook() -> None:
    register_usage_hook(debit_usage)


def apply_midtrans_notification(db: Session, notification: dict) -> bool:
    """Apply one Midtrans notification. Returns True exactly once per order:
    when a settled notification credits the invoice's client. The caller
    owns the commit; Midtrans retries are absorbed here (an already-paid
    invoice, or an existing ledger reference, credits nothing again)."""
    order_id = str(notification.get("order_id") or "")
    if not order_id:
        logger.warning("Midtrans notification without an order_id")
        return False
    invoice = db.execute(
        select(PaymentInvoice).where(PaymentInvoice.order_id == order_id)
    ).scalar_one_or_none()
    if invoice is None:
        logger.warning("Midtrans notification for an unknown order: %s", order_id)
        return False
    amount = midtrans.parse_gross_amount(notification.get("gross_amount"))
    if amount is None or amount != invoice.amount_idr:
        logger.warning(
            "Midtrans notification amount %r does not match invoice %s (%s)",
            notification.get("gross_amount"), order_id, invoice.amount_idr,
        )
        return False

    status = str(notification.get("transaction_status") or "").lower()
    if not midtrans.is_settled_notification(notification):
        if status in midtrans.TERMINAL_UNPAID_STATUSES and invoice.status == "pending":
            invoice.status = status
            invoice.midtrans_transaction_id = str(notification.get("transaction_id") or "")[:64]
        return False
    if invoice.status == "paid":
        return False
    reference = f"midtrans:{order_id}"
    already = db.execute(
        select(LedgerEntry.id).where(LedgerEntry.reference == reference)
    ).first()
    if already is not None:
        return False

    client = db.execute(
        select(Client).where(
            Client.id == invoice.client_id, Client.agency_id == invoice.agency_id
        )
    ).scalar_one_or_none()
    if client is None:
        logger.warning("Midtrans order %s references an unknown client", order_id)
        return False

    kind = invoice.kind if invoice.kind in _INVOICE_KINDS else "topup"
    settings = get_settings()
    now = now_utc()
    note = f"Midtrans order {order_id} ({notification.get('transaction_id', '')})".strip()
    if kind == "subscription":
        tier = resolve_billing_tier(invoice.tier, client.billing_tier)
        client.billing_tier = tier
        client.subscription_expires_at = midtrans.subscription_expiry_after(
            client.subscription_expires_at, settings.billing_subscription_days, now
        )
        # Grant this period's AI credit on top of any still-live remainder;
        # an expired leftover is discarded rather than resurrected. The
        # credit expires with the (possibly stacked) paid period.
        live_credit, _ = effective_ai_credit(client, now)
        granted = midtrans.tier_credit_idr(
            tier,
            amount,
            essential_credit_idr=settings.billing_essential_credit_idr,
            complete_credit_idr=settings.billing_complete_credit_idr,
        )
        client.ai_credit_balance_idr = live_credit + granted
        client.ai_credit_expires_at = client.subscription_expires_at
        note += f"; {tier} plan: platform Rp{amount - granted:,}, AI credit Rp{granted:,}"
    elif kind == "pms_setup":
        client.pms_setup_paid_at = now
        note += "; PMS setup fee (no wallet credit)"
    else:
        client.wallet_balance_idr += amount

    invoice.status = "paid"
    invoice.midtrans_transaction_id = str(notification.get("transaction_id") or "")[:64]
    invoice.paid_at = now
    db.add(
        LedgerEntry(
            id=new_uuid(),
            agency_id=client.agency_id,
            client_id=client.id,
            kind=kind,
            amount_idr=amount,
            tokens=0,
            reference=reference,
            note=note,
        )
    )
    return True


def create_invoice(
    db: Session,
    *,
    client: Client,
    kind: str,
    amount_idr: int,
    customer_name: str = "",
    customer_email: str = "",
    customer_phone: str = "",
    tier: str | None = None,
) -> dict:
    """Create a Midtrans Snap transaction for this client and record the
    order locally first (the notification only echoes the order_id back).

    The buyer pays on the returned ``redirect_url``; nothing is credited
    until the signed settlement notification arrives. Raises RuntimeError
    with a safe message when Midtrans refuses, which the router maps to 502
    (the recorded order is rolled back with it)."""
    settings = get_settings()
    if not billing_configured():
        raise RuntimeError("Billing is not configured on this deployment")
    resolved_tier = resolve_billing_tier(tier, client.billing_tier) if kind == "subscription" else None
    titles = {
        "topup": "Wallet top-up",
        "subscription": f"{resolved_tier} subscription",
        "pms_setup": "PMS setup",
    }
    order_id = f"ol-{kind[:4]}-{client.id.hex[:8]}-{uuid.uuid4().hex[:12]}"
    db.add(
        PaymentInvoice(
            id=new_uuid(),
            agency_id=client.agency_id,
            client_id=client.id,
            order_id=order_id,
            kind=kind,
            tier=resolved_tier or "",
            amount_idr=amount_idr,
            status="pending",
        )
    )
    db.flush()
    payload = midtrans.transaction_payload(
        order_id=order_id,
        amount_idr=amount_idr,
        title=f"{titles.get(kind, kind)} for {client.name}",
        customer_name=customer_name,
        customer_email=customer_email,
        customer_phone=customer_phone,
    )
    try:
        response = httpx.post(
            f"{settings.midtrans_api_base_url.rstrip('/')}/snap/v1/transactions",
            json=payload,
            auth=(settings.midtrans_server_key, ""),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            timeout=30,
        )
    except httpx.HTTPError as exc:
        db.rollback()
        raise RuntimeError("Could not reach Midtrans to create the transaction") from exc
    if response.status_code not in (200, 201):
        db.rollback()
        logger.warning("Midtrans transaction creation failed (%s): %s", response.status_code, response.text[:300])
        raise RuntimeError("Midtrans refused to create the transaction")
    data = response.json()
    db.commit()
    return {**data, "order_id": order_id}
