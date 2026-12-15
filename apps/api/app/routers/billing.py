import json
import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import get_current_user
from ..models import Client, LedgerEntry, User
from ..services import poketo
from ..services.billing import (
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
        "wallet_balance_idr": client.wallet_balance_idr,
        "ai_credit_balance_idr": ai_credit_balance_idr,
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
                "amount_idr": entry.amount_idr,
                "tokens": entry.tokens,
                "reference": entry.reference,
                "note": entry.note,
                "created_at": entry.created_at,
            }
            for entry in entries
        ],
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
