"""Wallet billing on Poketo invoices.

Money movements, all journaled in ``ledger_entries``:

- credit: a paid Poketo ``invoice.paid`` webhook for an invoice this
  deployment created (the ``payment_invoices`` row, matched by the
  ``referenceId`` we sent, carries the client, kind, and tier) either tops
  up the wallet (``topup``), extends the paid period and grants the plan's
  AI credit (``subscription``; the rest of the amount is the platform fee),
  or records the one-time PMS setup fee without crediting any balance
  (``pms_setup``);
- debit: the usage hook below runs inside ``record_usage`` after every AI
  reply and debits the rupiah value of the reply's reported cost, spending
  the current period's AI credit first and the wallet second.

Everything is a no-op while ``billing_enabled`` is false, so an installation
that does not sell usage keeps behaving exactly as before.
"""

import logging
import math
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Agent, Client, LedgerEntry, PaymentInvoice, UsageRecord, new_uuid, now_utc
from . import poketo
from .usage import register_usage_hook
from .poketo import COIN_PRICE_IDR

logger = logging.getLogger(__name__)

_INVOICE_KINDS = {"topup", "subscription", "pms_setup"}


def billing_configured() -> bool:
    settings = get_settings()
    return bool(settings.billing_enabled and settings.poketo_secret_key)


def resolve_billing_tier(value: str | None, fallback: str | None = None) -> str:
    """The billing tier named by ``value``, else ``fallback``, else complete."""
    if value in poketo.BILLING_TIERS:
        return value
    if fallback in poketo.BILLING_TIERS:
        return fallback
    return poketo.TIER_COMPLETE


def subscription_price_idr(settings, tier: str, months: int = 1) -> int:
    """Default invoice amount for ``months`` of ``tier``, with the prepaid
    term's discount applied (a term outside the configured table invoices
    as monthly)."""
    monthly = (
        settings.billing_essential_price_idr
        if tier == poketo.TIER_ESSENTIAL
        else settings.billing_subscription_price_idr
    )
    return poketo.prepaid_price_idr(monthly, months, settings.billing_prepaid_table.get(months, 0.0))


def resolve_prepaid_months(settings, value: int | None, fallback: int = 1) -> int:
    """The prepaid term named by ``value``, else ``fallback``, else monthly."""
    table = settings.billing_prepaid_table
    if value in table:
        return value
    if fallback in table:
        return fallback
    return 1


def prepaid_terms(settings) -> list[dict]:
    """The configured prepaid ladder for price listings: each term's months,
    platform-fee discount percent, and per-month price per tier."""
    table = settings.billing_prepaid_table
    return [
        {
            "months": months,
            "discount_percent": table[months],
            "per_month_idr": {
                poketo.TIER_ESSENTIAL: subscription_price_idr(settings, poketo.TIER_ESSENTIAL, months) // months,
                poketo.TIER_COMPLETE: subscription_price_idr(settings, poketo.TIER_COMPLETE, months) // months,
            },
            "total_idr": {
                poketo.TIER_ESSENTIAL: subscription_price_idr(settings, poketo.TIER_ESSENTIAL, months),
                poketo.TIER_COMPLETE: subscription_price_idr(settings, poketo.TIER_COMPLETE, months),
            },
        }
        for months in sorted(table)
    ]


def _as_aware(moment: datetime | None) -> datetime | None:
    """Older rows may hold naive timestamps (SQLite drops the marker)."""
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def _trial_end(client: Client) -> datetime | None:
    """The trial's end, timezone-aware."""
    return _as_aware(client.trial_ends_at)


def trial_active(client: Client, now=None) -> bool:
    """Whether the client is inside the free trial granted at sign-up."""
    ends_at = _trial_end(client)
    return ends_at is not None and ends_at > (now or now_utc())


def trial_days_left(client: Client, now=None) -> int:
    """Whole days left in the trial, rounded up; zero outside the trial."""
    moment = now or now_utc()
    ends_at = _trial_end(client)
    if ends_at is None or ends_at <= moment:
        return 0
    return max(0, math.ceil((ends_at - moment).total_seconds() / 86_400))


# Why the AI stopped answering, in wording an operator can act on. The codes
# are stable (the portal maps them to its own copy); anything unknown falls
# back to the generic sentence.
PAUSE_NOTICES = {
    "trial_ended": "The free trial ended, so AI replies are paused. The hotel can top up coins in its portal Billing tab.",
    "subscription_ended": "The subscription expired, so AI replies are paused. The hotel can renew in its portal Billing tab.",
    "credit_exhausted": "The coin balance is empty, so AI replies are paused. The hotel can top up coins in its portal Billing tab.",
}


def ai_access(client: Client, now: datetime | None = None) -> tuple[bool, str]:
    """Whether this client's agents may answer, and why not when they may not.

    Access comes from a running trial, a live paid period, or money left to
    spend (AI credit or wallet top-up). Clients the agency runs by hand — no
    trial and no paid period ever — keep answering: the gate exists to stop
    self-service hotels that ran out of trial or credit, not to switch off
    accounts billed outside this app. With billing disabled nothing is gated.
    """
    if not billing_configured():
        return True, ""
    moment = now or now_utc()
    if trial_active(client, moment):
        return True, ""
    paid_until = _as_aware(client.subscription_expires_at)
    if paid_until is not None and paid_until > moment:
        return True, ""
    credit, _ = effective_ai_credit(client, moment)
    if (credit or 0) > 0 or (client.wallet_balance_idr or 0) > 0:
        return True, ""
    if client.trial_ends_at is None and client.subscription_expires_at is None:
        return True, ""
    if client.trial_ends_at is not None and paid_until is None:
        return False, "trial_ended"
    if paid_until is not None:
        return False, "subscription_ended"
    return False, "credit_exhausted"


def pause_notice(reason: str) -> str:
    """The operator-facing sentence for an ``ai_access`` reason."""
    return PAUSE_NOTICES.get(reason, PAUSE_NOTICES["credit_exhausted"])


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
    usage record land together or not at all.

    Coins model (0074): 1 AI reply = 1 coin (Rp50 / chat), charged only when
    ``purpose == "reply"``.  Other purposes (summary, call, closing_task,
    media, etc.) stay unbilled with free usage visible.

    A reply whose provider reported no cost cannot be priced here; the reports
    already value it at list price, and it is left undebited rather than guessed at.

    When billing is disabled the function is a no-op so an installation that does
    not sell usage keeps behaving exactly as before.
    """
    if not billing_configured():
        return
    settings = get_settings()

    # --- Coins model: fixed 1 coin (Rp50) per reply only for purpose == "reply" ---
    purpose = getattr(record, "purpose", None) or "reply"
    if purpose != "reply":
        # Non-reply purposes (summary, call, closing_task, media, etc.) stay
        # unbilled; their usage remains visible in the portal without ledger debit.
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

    # Fixed 1 coin (Rp50) per reply in the Coins model.
    amount_idr = COIN_PRICE_IDR  # Rp50

    # Spend the current period's AI credit first, then the wallet.
    # The journal entry keeps the split in its note so the two balances stay
    # reconcilable against it.
    available_credit, credit_expires_at = effective_ai_credit(client)
    from_credit, from_wallet = poketo.split_usage_debit(amount_idr, available_credit)
    client.ai_credit_balance_idr = available_credit - from_credit
    client.ai_credit_expires_at = credit_expires_at
    client.wallet_balance_idr -= from_wallet
    # Keep the ledger note neutral: the client portal shows it, and hotels
    # should only see the coin charge, never the underlying model or split.
    note = f"AI reply (1 coin); AI credit Rp{_money(from_credit)}, wallet Rp{_money(from_wallet)}"
    db.add(
        LedgerEntry(
            id=new_uuid(),
            agency_id=record.agency_id,
            client_id=client.id,
            kind="ai_debit",
            amount_idr=-amount_idr,
            tokens=(record.input_tokens or 0) + (record.output_tokens or 0),
            reference=reference,
            note=note,
        )
    )


def _money(value) -> str:
    """Rupiah amount for a ledger note: whole amounts without decimals, fractions with two."""
    number = Decimal(str(value))
    return f"{number:,.0f}" if number == number.to_integral_value() else f"{number:,.2f}"


def register_billing_hook() -> None:
    register_usage_hook(debit_usage)


def _grant_subscription(client: Client, *, tier: str, months: int, amount_idr: int, now) -> int:
    """Extend the paid period by ``months`` and grant the plan's AI credit.

    A still-running free trial sets the start, so paying early never burns
    the remaining trial days; a live paid period stacks instead. The term
    grants its months of AI credit at once into one bucket expiring with
    the paid period; live credit from the previous period carries over.
    Returns the granted credit (never more than what was paid)."""
    settings = get_settings()
    client.billing_tier = tier
    start = _as_aware(client.subscription_expires_at)
    if start is None or start <= now:
        start = _trial_end(client) if trial_active(client, now) else None
    client.subscription_expires_at = poketo.subscription_expiry_after(start, months, now)
    live_credit, _ = effective_ai_credit(client, now)
    granted = poketo.tier_credit_idr(
        tier,
        amount_idr,
        essential_credit_idr=settings.billing_essential_credit_idr,
        complete_credit_idr=settings.billing_complete_credit_idr,
        months=months,
    )
    client.ai_credit_balance_idr = live_credit + granted
    client.ai_credit_expires_at = client.subscription_expires_at
    return granted


def apply_manual_subscription(
    db: Session,
    *,
    client: Client,
    tier: str | None,
    months: int,
    amount_idr: int,
    note_text: str = "",
    actor_label: str = "",
) -> dict:
    """Record a subscription paid outside Poketo (transfer, cash) and grant
    it exactly like a settled invoice: a paid ``PaymentInvoice`` row for the
    books and the agency revenue overview, the period extension, and a
    journal entry naming who recorded it. The caller owns the commit."""
    settings = get_settings()
    resolved_tier = resolve_billing_tier(tier, client.billing_tier)
    resolved_months = resolve_prepaid_months(settings, months)
    now = now_utc()
    order_id = f"manual-sub-{client.id.hex[:8]}-{uuid.uuid4().hex[:12]}"
    invoice = PaymentInvoice(
        id=new_uuid(),
        agency_id=client.agency_id,
        client_id=client.id,
        order_id=order_id,
        kind="subscription",
        tier=resolved_tier,
        months=resolved_months,
        amount_idr=amount_idr,
        status="paid",
        provider_transaction_id="manual",
        paid_at=now,
    )
    db.add(invoice)
    db.flush()
    granted = _grant_subscription(
        client, tier=resolved_tier, months=resolved_months, amount_idr=amount_idr, now=now,
    )
    note = (
        f"Manual subscription payment recorded by {actor_label or 'agency admin'}; "
        f"{resolved_tier} plan x{resolved_months}mo: platform Rp{amount_idr - granted:,}, "
        f"AI credit Rp{granted:,}"
    )
    extra = " ".join((note_text or "").split())[:300]
    if extra:
        note += f"; {extra}"
    db.add(
        LedgerEntry(
            id=new_uuid(),
            agency_id=client.agency_id,
            client_id=client.id,
            kind="subscription",
            amount_idr=amount_idr,
            tokens=0,
            reference=f"manual:{order_id}",
            note=note,
        )
    )
    return {
        "invoice": invoice,
        "tier": resolved_tier,
        "months": resolved_months,
        "granted_ai_credit_idr": granted,
    }


def apply_poketo_event(db: Session, *, event_id: str, data: dict) -> bool:
    """Credit a paid Poketo invoice. Returns False when the event was already
    applied (Poketo retries deliveries) or carries no client to credit; the
    caller owns the commit. The client, kind, tier, and amount are read from
    the invoice row recorded at creation (matched by ``referenceId``), with
    the webhook metadata as a fallback for invoices created before the row
    existed."""
    reference = f"poketo:{event_id}"
    already = db.execute(
        select(LedgerEntry.id).where(LedgerEntry.reference == reference)
    ).first()
    if already is not None:
        return False

    amount = data.get("amount")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        logger.warning("Poketo invoice without a positive amount: %s", data.get("id"))
        return False

    invoice = None
    months = 1
    reference_id = str(data.get("referenceId") or "")
    if reference_id:
        invoice = db.execute(
            select(PaymentInvoice).where(PaymentInvoice.order_id == reference_id)
        ).scalar_one_or_none()
    if invoice is not None:
        if amount != invoice.amount_idr:
            logger.warning(
                "Poketo amount %s does not match invoice %s (%s)",
                amount, reference_id, invoice.amount_idr,
            )
            return False
        if invoice.status == "paid":
            return False
        client_id, agency_id = invoice.client_id, invoice.agency_id
        kind, tier_value = invoice.kind, invoice.tier
        months = invoice.months or 1
    else:
        metadata = data.get("metadata") or {}
        try:
            client_id = uuid.UUID(str(metadata.get("client_id", "")))
            agency_id = uuid.UUID(str(metadata.get("agency_id", "")))
        except ValueError:
            logger.warning("Poketo invoice without a usable client reference: %s", data.get("id"))
            return False
        kind, tier_value = metadata.get("kind") or "topup", metadata.get("tier")

    client = db.execute(
        select(Client).where(Client.id == client_id, Client.agency_id == agency_id)
    ).scalar_one_or_none()
    if client is None:
        logger.warning("Poketo invoice for an unknown client: %s", data.get("id"))
        return False

    if kind not in _INVOICE_KINDS:
        kind = "topup"
    settings = get_settings()
    now = now_utc()
    note = f"Poketo invoice {data.get('id', '')}".strip()
    if kind == "subscription":
        tier = resolve_billing_tier(tier_value, client.billing_tier)
        granted = _grant_subscription(client, tier=tier, months=months, amount_idr=amount, now=now)
        note += f"; {tier} plan x{months}mo: platform Rp{amount - granted:,}, AI credit Rp{granted:,}"
    elif kind == "pms_setup":
        client.pms_setup_paid_at = now
        note += "; PMS setup fee (no wallet credit)"
    else:
        client.wallet_balance_idr += amount

    if invoice is not None:
        invoice.status = "paid"
        invoice.provider_transaction_id = str(data.get("id") or "")[:64]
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
    months: int = 1,
) -> dict:
    """Create a Poketo invoice for this client and record it locally first
    (keyed by the ``referenceId`` sent to Poketo).

    The buyer pays on the returned ``paymentUrl``; nothing is credited until
    the signed ``invoice.paid`` webhook arrives. Raises RuntimeError with a
    safe message when Poketo refuses, which the router maps to 502 (the
    recorded invoice is rolled back with it)."""
    settings = get_settings()
    if not billing_configured():
        raise RuntimeError("Billing is not configured on this deployment")
    resolved_tier = resolve_billing_tier(tier, client.billing_tier) if kind == "subscription" else None
    resolved_months = months if kind == "subscription" else 1
    titles = {
        "topup": "Wallet top-up",
        "subscription": f"{resolved_tier} subscription"
        + (f" x{resolved_months} months" if resolved_months > 1 else ""),
        "pms_setup": "PMS setup",
    }
    reference_id = f"ol-{kind[:4]}-{client.id.hex[:8]}-{uuid.uuid4().hex[:12]}"
    metadata = {
        "client_id": str(client.id),
        "agency_id": str(client.agency_id),
        "kind": kind,
    }
    if resolved_tier is not None:
        metadata["tier"] = resolved_tier
        metadata["months"] = resolved_months
    db.add(
        PaymentInvoice(
            id=new_uuid(),
            agency_id=client.agency_id,
            client_id=client.id,
            order_id=reference_id,
            kind=kind,
            tier=resolved_tier or "",
            months=resolved_months,
            amount_idr=amount_idr,
            status="pending",
        )
    )
    db.flush()
    payload = poketo.invoice_payload(
        amount_idr=amount_idr,
        title=f"{titles.get(kind, kind)} for {client.name}",
        reference_id=reference_id,
        customer_name=customer_name,
        customer_email=customer_email,
        customer_phone=customer_phone,
        metadata=metadata,
    )
    try:
        response = httpx.post(
            f"{settings.poketo_api_base_url.rstrip('/')}/invoices",
            json=payload,
            headers={
                "Authorization": f"Bearer {settings.poketo_secret_key}",
                "Content-Type": "application/json",
                "Idempotency-Key": reference_id,
            },
            timeout=30,
        )
    except httpx.HTTPError as exc:
        db.rollback()
        raise RuntimeError("Could not reach Poketo to create the invoice") from exc
    if response.status_code >= 400:
        db.rollback()
        logger.warning("Poketo invoice creation failed (%s): %s", response.status_code, response.text[:300])
        raise RuntimeError("Poketo refused to create the invoice")
    data = response.json()
    # Poketo wraps the invoice in {"data": {...}}; the payment URL lives on
    # the invoice itself as ``paymentUrl``. Older shapes returned it at the
    # top level, so keep both readable.
    invoice = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else data
    db.commit()
    return {**invoice, "order_id": reference_id}
