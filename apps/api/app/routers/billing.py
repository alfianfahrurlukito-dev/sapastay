import json
import logging
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import get_current_user
from ..models import Client, LedgerEntry, PaymentInvoice, User, now_utc
from ..services import poketo
from ..services.billing import (
    ai_access,
    apply_manual_subscription,
    apply_poketo_event,
    billing_configured,
    create_invoice,
    effective_ai_credit,
    prepaid_terms,
    resolve_billing_tier,
    resolve_prepaid_months,
    trial_active,
    trial_days_left,
    subscription_price_idr,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing", tags=["billing"])


class InvoiceCreate(BaseModel):
    client_id: uuid.UUID
    # "topup" credits the wallet; "subscription" extends the paid period and
    # grants the plan's AI credit; "pms_setup" is the one-time PMS
    # integration fee and credits no balance.
    kind: Literal["topup", "subscription", "pms_setup"] = "topup"
    # Billing tier for subscription invoices; defaults to the client's tier.
    tier: Literal["essential", "complete"] | None = None
    # Prepaid term in months for subscriptions (1 = monthly); a term outside
    # the deployment's ladder invoices as monthly.
    months: int = 1
    # Whole rupiah. Required for topups (minimum Rp10,000 on this deployment);
    # subscriptions and the PMS setup fee default to the deployment's
    # configured prices.
    amount_idr: int | None = None
    customer_name: str = ""
    customer_email: str = ""
    customer_phone: str = ""


class ManualSubscriptionCreate(BaseModel):
    # A subscription the client paid outside Poketo (transfer, cash), recorded
    # by an agency admin. Tier defaults to the client's current tier; the term
    # follows the deployment's prepaid ladder; amount defaults to the plan
    # price for the term and can be lowered for negotiated payments.
    tier: Literal["essential", "complete"] | None = None
    months: int = 1
    amount_idr: int | None = None
    note: str = ""


def _own_client(db: Session, user: User, client_id: uuid.UUID) -> Client:
    """The client, but only inside the caller's agency (ownership boundary)."""
    client = db.execute(
        select(Client).where(Client.id == client_id, Client.agency_id == user.agency_id)
    ).scalar_one_or_none()
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")
    return client


@router.post("/invoices")
def create_billing_invoice(
    payload: InvoiceCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create a Poketo invoice (QRIS, virtual account, or card) to be settled
    through the signed webhook. Nothing is credited here: only the webhook
    does that."""
    client = _own_client(db, user, payload.client_id)
    if not billing_configured():
        raise HTTPException(status_code=503, detail="Billing is not configured on this deployment")
    settings = get_settings()
    tier = resolve_billing_tier(payload.tier, client.billing_tier)
    months = resolve_prepaid_months(settings, payload.months) if payload.kind == "subscription" else 1
    amount = payload.amount_idr
    if amount is None and payload.kind == "subscription":
        amount = subscription_price_idr(settings, tier, months)
    if amount is None and payload.kind == "pms_setup":
        amount = settings.billing_pms_setup_price_idr
    if amount is None or amount < poketo.MIN_INVOICE_IDR:
        raise HTTPException(
            status_code=422,
            detail=f"amount_idr must be at least Rp{poketo.MIN_INVOICE_IDR:,}",
        )
    try:
        invoice = create_invoice(
            db,
            client=client,
            kind=payload.kind,
            amount_idr=amount,
            customer_name=payload.customer_name,
            customer_email=payload.customer_email,
            customer_phone=payload.customer_phone,
            tier=tier,
            months=months,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "invoice_id": invoice.get("order_id"),
        "payment_url": invoice.get("redirect_url") or invoice.get("paymentUrl") or invoice.get("payment_url"),
        "status": "pending",
        "amount_idr": amount,
        "months": months,
        "reference_id": invoice.get("order_id"),
    }


@router.get("/clients/{client_id}/balance")
def client_balance(
    client_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The client's wallet, AI credit, tier, paid period, and recent movements."""
    client = _own_client(db, user, client_id)
    entries = db.execute(
        select(LedgerEntry)
        .where(LedgerEntry.client_id == client.id, LedgerEntry.agency_id == user.agency_id)
        .order_by(LedgerEntry.created_at.desc())
        .limit(20)
    ).scalars().all()
    ai_credit_balance_idr, ai_credit_expires_at = effective_ai_credit(client)
    return {
        "client_id": str(client.id),
        "billing_tier": resolve_billing_tier(client.billing_tier),
        "wallet_balance_idr": float(client.wallet_balance_idr or 0),
        "ai_credit_balance_idr": float(ai_credit_balance_idr or 0),
        "ai_credit_expires_at": ai_credit_expires_at,
        "subscription_expires_at": client.subscription_expires_at,
        "prepaid_terms": prepaid_terms(get_settings()),
        "trial_ends_at": client.trial_ends_at,
        "trial_active": trial_active(client),
        "trial_days_left": trial_days_left(client),
        "pms_setup_paid_at": client.pms_setup_paid_at,
        "recent_entries": [
            {
                "kind": entry.kind,
                "amount_idr": float(entry.amount_idr or 0),
                "tokens": entry.tokens,
                "reference": entry.reference,
                "note": entry.note,
                "created_at": entry.created_at,
            }
            for entry in entries
        ],
    }


@router.post("/clients/{client_id}/manual-subscription")
def manual_subscription(
    client_id: uuid.UUID,
    payload: ManualSubscriptionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record a subscription paid outside Poketo and grant it immediately.

    The client paid by transfer or cash; the admin records the amount and
    the plan is extended with its AI credit in the same call, following the
    same stacking and trial rules as a settled Poketo invoice. The payment
    lands in the agency revenue overview like any other paid invoice."""
    client = _own_client(db, user, client_id)
    settings = get_settings()
    tier = resolve_billing_tier(payload.tier, client.billing_tier)
    months = resolve_prepaid_months(settings, payload.months)
    amount = payload.amount_idr
    if amount is None:
        amount = subscription_price_idr(settings, tier, months)
    if amount < 0:
        raise HTTPException(status_code=422, detail="amount_idr cannot be negative")
    result = apply_manual_subscription(
        db,
        client=client,
        tier=tier,
        months=months,
        amount_idr=amount,
        note_text=payload.note,
        actor_label=f"{user.name} <{user.email}>",
    )
    db.commit()
    ai_credit_balance_idr, ai_credit_expires_at = effective_ai_credit(client)
    return {
        "client_id": str(client.id),
        "invoice_id": result["invoice"].order_id,
        "status": "paid",
        "billing_tier": result["tier"],
        "months": result["months"],
        "amount_idr": amount,
        "granted_ai_credit_idr": result["granted_ai_credit_idr"],
        "subscription_expires_at": client.subscription_expires_at,
        "ai_credit_balance_idr": float(ai_credit_balance_idr or 0),
        "ai_credit_expires_at": ai_credit_expires_at,
        "wallet_balance_idr": float(client.wallet_balance_idr or 0),
    }


def _as_aware(moment):
    """Naive timestamps (older rows, SQLite) read as UTC."""
    from datetime import timezone

    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def _client_status(client: Client, moment) -> str:
    """A single, operator-readable billing state for the admin overview.

    Paused means the AI gate closed (trial over, period over, money empty);
    everything else names what keeps the client running."""
    if client.trial_ends_at is None and client.subscription_expires_at is None:
        # No trial and no paid period ever: billed by hand outside the app.
        return "hand_billed"
    can_answer, _reason = ai_access(client, moment)
    if not can_answer:
        return "paused"
    if trial_active(client, moment):
        return "trial"
    paid_until = _as_aware(client.subscription_expires_at)
    if paid_until is not None and paid_until > moment:
        return "subscribed"
    return "credit"


@router.get("/overview")
def billing_overview(
    days: int = 180,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Agency-wide billing picture for the admin dashboard: every client's
    trial/subscription state, the Poketo revenue, and the newest invoices.
    Read-only; scoped to the caller's agency."""
    agency_id = user.agency_id
    moment = now_utc()
    settings = get_settings()

    clients = db.execute(
        select(Client).where(Client.agency_id == agency_id).order_by(Client.name)
    ).scalars().all()

    counts = {"trial": 0, "subscribed": 0, "paused": 0, "hand_billed": 0, "credit": 0, "expired": 0}
    trial_soon = 0
    clients_out = []
    paid_until_values: dict = {}
    for client in clients:
        status = _client_status(client, moment)
        counts[status] = counts.get(status, 0) + 1
        days_left = trial_days_left(client, moment)
        if status == "trial" and days_left <= 3:
            trial_soon += 1
        credit, credit_expires = effective_ai_credit(client, moment)
        paid_until = _as_aware(client.subscription_expires_at)
        last_paid = None
        clients_out.append(
            {
                "id": str(client.id),
                "name": client.name,
                "status": status,
                "billing_tier": resolve_billing_tier(client.billing_tier),
                "trial_ends_at": client.trial_ends_at,
                "trial_days_left": days_left,
                "subscription_expires_at": client.subscription_expires_at,
                "wallet_balance_idr": float(client.wallet_balance_idr or 0),
                "ai_credit_balance_idr": float(credit or 0),
                "ai_credit_expires_at": credit_expires,
                "pms_setup_paid_at": client.pms_setup_paid_at,
            }
        )
        if paid_until is not None:
            paid_until_values[client.id] = (client, paid_until)

    # Poketo revenue: every invoice this agency created, settled or not.
    invoices = db.execute(
        select(PaymentInvoice)
        .where(PaymentInvoice.agency_id == agency_id)
        .order_by(PaymentInvoice.created_at.desc())
    ).scalars().all()
    client_names = {client.id: client.name for client in clients}

    paid_total = 0
    pending_total = 0
    by_kind_paid: dict[str, int] = {}
    by_tier_paid: dict[str, int] = {}
    by_kind_pending: dict[str, int] = {}
    for invoice in invoices:
        if invoice.status == "paid":
            paid_total += invoice.amount_idr
            by_kind_paid[invoice.kind] = by_kind_paid.get(invoice.kind, 0) + invoice.amount_idr
            if invoice.kind == "subscription" and invoice.tier:
                by_tier_paid[invoice.tier] = by_tier_paid.get(invoice.tier, 0) + invoice.amount_idr
        else:
            pending_total += invoice.amount_idr
            by_kind_pending[invoice.kind] = by_kind_pending.get(invoice.kind, 0) + invoice.amount_idr

    # Monthly collected revenue over the window, zero-filled, newest last.
    months: list[dict] = []
    bucket: dict[str, int] = {}
    for invoice in invoices:
        if invoice.status != "paid" or invoice.paid_at is None:
            continue
        stamp = _as_aware(invoice.paid_at).strftime("%Y-%m")
        bucket[stamp] = bucket.get(stamp, 0) + invoice.amount_idr
    today = moment.date().replace(day=1)
    for _ in range(6):
        key = today.strftime("%Y-%m")
        months.append({"month": key, "amount_idr": bucket.get(key, 0)})
        today = (today - timedelta(days=1)).replace(day=1)
    months.reverse()

    recent_invoices = [
        {
            "id": str(invoice.id),
            "client_id": str(invoice.client_id),
            "client_name": client_names.get(invoice.client_id, ""),
            "kind": invoice.kind,
            "tier": invoice.tier,
            "months": invoice.months,
            "amount_idr": invoice.amount_idr,
            "status": invoice.status,
            "created_at": invoice.created_at,
            "paid_at": invoice.paid_at,
        }
        for invoice in invoices[:12]
    ]

    # Clients with a live paid period, soonest to end first, for "renewals due".
    renewals = [
        {
            "client_id": str(client.id),
            "client_name": client.name,
            "billing_tier": resolve_billing_tier(client.billing_tier),
            "subscription_expires_at": client.subscription_expires_at,
        }
        for client, paid_until in sorted(paid_until_values.values(), key=lambda pair: pair[1])
        if paid_until > moment
    ][:8]

    return {
        "billing_configured": billing_configured(),
        "today": moment,
        "clients_total": len(clients),
        "counts": counts,
        "trial_ending_soon": trial_soon,
        "revenue": {
            "paid_total_idr": paid_total,
            "pending_total_idr": pending_total,
            "paid_count": sum(1 for i in invoices if i.status == "paid"),
            "pending_count": sum(1 for i in invoices if i.status != "paid"),
            "by_kind_paid": by_kind_paid,
            "by_kind_pending": by_kind_pending,
            "by_tier_paid": by_tier_paid,
            "monthly": months,
        },
        "plans": {
            "essential": {"price_idr": settings.billing_essential_price_idr, "credit_idr": settings.billing_essential_credit_idr},
            "complete": {"price_idr": settings.billing_subscription_price_idr, "credit_idr": settings.billing_complete_credit_idr},
            "prepaid_terms": prepaid_terms(settings),
        },
        "renewals_due": renewals,
        "clients": clients_out,
        "recent_invoices": recent_invoices,
    }


@router.post("/webhooks/poketo")
async def poketo_webhook(request: Request, db: Session = Depends(get_db)):
    """Poketo event receiver. The signature over the raw body is the only
    credential: verified with a timing-safe comparison and a five-minute
    freshness window, then credited exactly once per Poketo-Event-Id."""
    settings = get_settings()
    raw_body = await request.body()
    if not poketo.verify_signature(
        raw_body,
        request.headers.get("Poketo-Signature"),
        settings.poketo_webhook_secret,
    ):
        raise HTTPException(status_code=401, detail="Invalid Poketo signature")
    try:
        payload = json.loads(raw_body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed JSON") from None

    event = request.headers.get("Poketo-Event") or payload.get("event") or payload.get("type") or ""
    if event != "invoice.paid":
        return {"status": "ignored", "event": event}

    data = payload.get("data") or payload
    event_id = request.headers.get("Poketo-Event-Id") or str(data.get("id", ""))
    if not event_id:
        raise HTTPException(status_code=400, detail="Missing Poketo-Event-Id")
    try:
        applied = apply_poketo_event(db, event_id=event_id, data=data)
        db.commit()
    except Exception:
        db.rollback()
        # A 5xx makes Poketo retry the delivery; the paid invoice status
        # and the ledger's unique reference keep that retry from crediting
        # twice.
        logger.exception("Failed to apply Poketo event %s", event_id)
        raise HTTPException(status_code=500, detail="Could not apply the payment") from None
    return {"status": "applied" if applied else "duplicate-or-unmatched"}
