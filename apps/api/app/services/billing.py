"""Wallet billing on Poketo invoices.

Two money movements, both journaled in ``ledger_entries``:

- credit: a Poketo ``invoice.paid`` webhook for an invoice this deployment
  created (metadata carries the client, agency, and kind) tops the client's
  wallet up and, for a subscription, extends its paid period;
- debit: the usage hook below runs inside ``record_usage`` after every AI
  reply and debits the rupiah value of the reply's reported cost.

Everything is a no-op while ``billing_enabled`` is false, so an installation
that does not sell usage keeps behaving exactly as before.
"""

import logging
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Agent, Client, LedgerEntry, UsageRecord, new_uuid, now_utc
from . import poketo
from .usage import register_usage_hook

logger = logging.getLogger(__name__)

_CREDIT_KINDS = {"topup", "subscription"}


def billing_configured() -> bool:
    settings = get_settings()
    return bool(settings.billing_enabled and settings.poketo_secret_key)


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
    """Usage hook: debit one reply's rupiah cost from its client's wallet.

    Runs inside the caller's session before its commit, so the debit and the
    usage record land together or not at all. A reply whose provider reported
    no cost cannot be priced here; the reports already value it at list
    price, and it is left undebited rather than guessed at."""
    if not billing_configured():
        return
    settings = get_settings()
    amount = poketo.idr_cost_for_usage(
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
    client.wallet_balance_idr -= amount
    db.add(
        LedgerEntry(
            id=new_uuid(),
            agency_id=record.agency_id,
            client_id=client.id,
            kind="ai_debit",
            amount_idr=-amount,
            tokens=(record.input_tokens or 0) + (record.output_tokens or 0),
            reference=reference,
            note=f"{record.provider}/{record.model}",
        )
    )


def register_billing_hook() -> None:
    register_usage_hook(debit_usage)


def apply_paid_invoice(db: Session, *, event_id: str, data: dict) -> bool:
    """Credit a paid Poketo invoice. Returns False when the event was already
    applied (Poketo retries deliveries) or carries no client to credit; the
    caller owns the commit."""
    reference = f"poketo:{event_id}"
    already = db.execute(
        select(LedgerEntry.id).where(LedgerEntry.reference == reference)
    ).first()
    if already is not None:
        return False

    metadata = data.get("metadata") or {}
    kind = metadata.get("kind") or "topup"
    amount = data.get("amount")
    try:
        client_id = uuid.UUID(str(metadata.get("client_id", "")))
        agency_id = uuid.UUID(str(metadata.get("agency_id", "")))
    except ValueError:
        logger.warning("Poketo invoice without a usable client reference: %s", data.get("id"))
        return False
    if not isinstance(amount, int) or amount <= 0:
        logger.warning("Poketo invoice without a positive amount: %s", data.get("id"))
        return False

    client = db.execute(
        select(Client).where(Client.id == client_id, Client.agency_id == agency_id)
    ).scalar_one_or_none()
    if client is None:
        logger.warning("Poketo invoice for an unknown client: %s", data.get("id"))
        return False

    if kind not in _CREDIT_KINDS:
        kind = "topup"
    if kind == "subscription":
        settings = get_settings()
        client.subscription_expires_at = poketo.subscription_expiry_after(
            client.subscription_expires_at, settings.billing_subscription_days, now_utc()
        )
    client.wallet_balance_idr += amount
    db.add(
        LedgerEntry(
            id=new_uuid(),
            agency_id=client.agency_id,
            client_id=client.id,
            kind=kind,
            amount_idr=amount,
            tokens=0,
            reference=reference,
            note=f"Poketo invoice {data.get('id', '')}".strip(),
        )
    )
    return True


def create_invoice(
    *,
    client: Client,
    kind: str,
    amount_idr: int,
    customer_name: str = "",
    customer_email: str = "",
    customer_phone: str = "",
) -> dict:
    """Create a Poketo invoice for this client and return Poketo's invoice.

    The buyer pays the service fee on top of ``amount_idr``; this deployment
    receives the full amount. Raises RuntimeError with a safe message when
    Poketo refuses, which the router maps to 502."""
    settings = get_settings()
    if not billing_configured():
        raise RuntimeError("Billing is not configured on this deployment")
    reference_id = f"ol-{kind[:4]}-{str(client.id)[:8]}-{uuid.uuid4().hex[:12]}"
    payload = poketo.invoice_payload(
        amount_idr=amount_idr,
        title=f"{kind.capitalize()} for {client.name}",
        reference_id=reference_id,
        customer_name=customer_name,
        customer_email=customer_email,
        customer_phone=customer_phone,
        metadata={
            "client_id": str(client.id),
            "agency_id": str(client.agency_id),
            "kind": kind,
        },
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
        raise RuntimeError("Could not reach Poketo to create the invoice") from exc
    if response.status_code >= 400:
        logger.warning("Poketo invoice creation failed (%s): %s", response.status_code, response.text[:300])
        raise RuntimeError("Poketo refused to create the invoice")
    return response.json()
