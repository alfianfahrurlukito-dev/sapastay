"""Billing tiers, the expiring AI credit bucket, and Poketo invoice kinds.

The money math lives in ``app.services.poketo`` (database-free); the
settlement application and usage debit live in ``app.services.billing`` and
run against the per-test database.
"""

import asyncio
import hashlib
import hmac
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import Agency, Agent, Client, Conversation, LedgerEntry, PaymentInvoice, UsageRecord, User, WhatsAppChannel, new_uuid, now_utc
from app.services import billing, poketo
from app.services import whatsapp_inbound as inbound_service
from app.services.ai import Completion
from app.security import hash_password

from conftest import TestingSession


@pytest.fixture
def billing_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enabled", True)
    monkeypatch.setattr(get_settings(), "poketo_secret_key", "sk_test_billing")
    monkeypatch.setattr(get_settings(), "poketo_webhook_secret", "whsec_test")
    monkeypatch.setattr(get_settings(), "billing_usd_idr_rate", 16000.0)
    monkeypatch.setattr(get_settings(), "billing_markup_percent", 30.0)
    monkeypatch.setattr(get_settings(), "billing_subscription_months", 1)


def _seed_client(tier="essential", **balances):
    with TestingSession() as db:
        agency = Agency(name="Billing agency", slug=f"billing-{new_uuid().hex[:8]}")
        db.add(agency)
        db.flush()
        client = Client(
            agency_id=agency.id,
            name="Hotel Billing",
            portal_slug=f"hotel-{new_uuid().hex[:8]}",
            billing_tier=tier,
            **balances,
        )
        db.add(client)
        db.commit()
        return client.id, client.agency_id


def _pending_invoice(db, client_id, agency_id, kind, amount, tier="", months=1):
    invoice = PaymentInvoice(
        id=new_uuid(),
        agency_id=agency_id,
        client_id=client_id,
        order_id=f"ol-test-{new_uuid().hex[:16]}",
        kind=kind,
        tier=tier,
        months=months,
        amount_idr=amount,
        status="pending",
    )
    db.add(invoice)
    db.flush()
    return invoice


def _paid_event(invoice, event_id=None, **overrides):
    data = {
        "id": f"inv-{new_uuid().hex[:8]}",
        "amount": invoice.amount_idr,
        "referenceId": invoice.order_id,
        "metadata": {
            "client_id": str(invoice.client_id),
            "agency_id": str(invoice.agency_id),
            "kind": invoice.kind,
        },
    }
    data.update(overrides)
    return event_id or f"evt-{new_uuid().hex[:8]}", data


def _ledger(db, client_id):
    return db.query(LedgerEntry).filter_by(client_id=client_id).order_by(LedgerEntry.created_at).all()


# --- Pure money math (app.services.poketo) ---


def test_tier_credit_is_capped_at_amount_and_defaults_to_complete():
    assert poketo.tier_credit_idr("essential", 199_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 50_000
    assert poketo.tier_credit_idr("complete", 299_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 100_000
    # A discounted invoice cannot mint more credit than was paid.
    assert poketo.tier_credit_idr("complete", 40_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 40_000
    # Unknown or missing tiers fall back to the complete tier's credit.
    assert poketo.tier_credit_idr(None, 299_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 100_000
    assert poketo.tier_credit_idr("gold", 299_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 100_000


def test_split_usage_debit_spends_credit_first():
    assert poketo.split_usage_debit(208, 100) == (100, 108)
    assert poketo.split_usage_debit(208, 500) == (208, 0)
    assert poketo.split_usage_debit(208, 0) == (0, 208)
    assert poketo.split_usage_debit(208, -50) == (0, 208)


def test_subscription_periods_are_calendar_months():
    now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    assert poketo.subscription_expiry_after(None, 1, now) == datetime(2027, 1, 14, 10, 0, tzinfo=timezone.utc)
    # Short months clamp to their last day instead of overflowing into March.
    jan_31 = datetime(2027, 1, 31, 8, 30, tzinfo=timezone.utc)
    assert poketo.subscription_expiry_after(jan_31, 1, jan_31) == datetime(2027, 2, 28, 8, 30, tzinfo=timezone.utc)
    leap = datetime(2028, 1, 31, 8, 30, tzinfo=timezone.utc)
    assert poketo.subscription_expiry_after(leap, 1, leap) == datetime(2028, 2, 29, 8, 30, tzinfo=timezone.utc)
    # A live paid period stacks; an expired one starts from now.
    live = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    assert poketo.subscription_expiry_after(live, 1, now) == datetime(2027, 1, 20, 0, 0, tzinfo=timezone.utc)
    assert poketo.subscription_expiry_after(datetime(2026, 1, 1, tzinfo=timezone.utc), 1, now) == datetime(2027, 1, 14, 10, 0, tzinfo=timezone.utc)


def test_prepaid_prices_apply_the_configured_discount_ladder(billing_on, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "billing_prepaid_terms", "1,3,6,12")
    monkeypatch.setattr(settings, "billing_prepaid_discounts", "0,5,10,15")
    assert billing.subscription_price_idr(settings, "complete", 1) == 299_000
    assert billing.subscription_price_idr(settings, "complete", 3) == 852_150
    assert billing.subscription_price_idr(settings, "complete", 6) == 1_614_600
    assert billing.subscription_price_idr(settings, "complete", 12) == 3_049_800
    assert billing.subscription_price_idr(settings, "essential", 12) == 2_029_800
    terms = {t["months"]: t for t in billing.prepaid_terms(settings)}
    assert terms[12]["discount_percent"] == 15.0
    assert terms[12]["per_month_idr"]["complete"] == 254_150
    assert terms[12]["per_month_idr"]["essential"] == 169_150
    assert billing.resolve_prepaid_months(settings, 6) == 6
    assert billing.resolve_prepaid_months(settings, 2) == 1
    assert billing.resolve_prepaid_months(settings, None, fallback=3) == 3


def test_prepaid_credit_scales_with_the_term(billing_on):
    # Twelve months of credit at once, capped by what was paid.
    assert poketo.tier_credit_idr(
        "complete", 3_049_800, essential_credit_idr=50_000, complete_credit_idr=100_000, months=12
    ) == 1_200_000
    assert poketo.tier_credit_idr(
        "essential", 2_029_800, essential_credit_idr=50_000, complete_credit_idr=100_000, months=12
    ) == 600_000


def test_idr_cost_for_usage_keeps_the_documented_example():
    # $0.01 at Rp16,000/USD with a 30% markup debits Rp208.
    assert poketo.idr_cost_for_usage(0.01, 16000.0, 30.0) == 208


def test_poketo_signature_freshness_and_tamper():
    body = b'{"event":"invoice.paid"}'
    secret = "whsec_test"
    now = int(time.time())
    sig = "t=" + str(now) + ",v1=" + hmac.new(
        secret.encode(), f"{now}.".encode() + body, hashlib.sha256
    ).hexdigest()
    assert poketo.verify_signature(body, sig, secret)
    assert not poketo.verify_signature(body + b"x", sig, secret)
    assert not poketo.verify_signature(body, sig, "whsec_other")
    old = now - 3600
    stale = "t=" + str(old) + ",v1=" + hmac.new(
        secret.encode(), f"{old}.".encode() + body, hashlib.sha256
    ).hexdigest()
    assert not poketo.verify_signature(body, stale, secret)


# --- Access gate (app.services.billing.ai_access) ---


def _hotel(**fields) -> Client:
    """An unsaved client, enough for the access check to read."""
    return Client(name="Gate Hotel", portal_slug="gate-hotel", **fields)


def test_ai_access_grants_a_running_trial_and_denies_an_ended_one(billing_on):
    now = now_utc()
    running = _hotel(trial_ends_at=now + timedelta(days=2))
    assert billing.ai_access(running) == (True, "")
    ended = _hotel(trial_ends_at=now - timedelta(hours=1))
    assert billing.ai_access(ended) == (False, "trial_ended")


def test_ai_access_follows_the_paid_period(billing_on):
    now = now_utc()
    paid = _hotel(subscription_expires_at=now + timedelta(days=10), billing_tier="essential")
    assert billing.ai_access(paid) == (True, "")
    lapsed = _hotel(subscription_expires_at=now - timedelta(days=1), billing_tier="essential")
    assert billing.ai_access(lapsed) == (False, "subscription_ended")


def test_ai_access_spends_credit_or_wallet_before_pausing(billing_on):
    now = now_utc()
    lapsed = dict(trial_ends_at=now - timedelta(days=1))
    assert billing.ai_access(_hotel(**lapsed, wallet_balance_idr=5_000)) == (True, "")
    assert billing.ai_access(
        _hotel(**lapsed, ai_credit_balance_idr=10_000, ai_credit_expires_at=now + timedelta(days=3))
    ) == (True, "")
    # Credit from a period that already ended is not spendable.
    assert billing.ai_access(
        _hotel(**lapsed, ai_credit_balance_idr=10_000, ai_credit_expires_at=now - timedelta(days=3))
    ) == (False, "trial_ended")


def test_ai_access_leaves_hand_billed_accounts_alone(billing_on):
    # No trial and never a paid period: the agency runs this hotel itself.
    assert billing.ai_access(_hotel()) == (True, "")


def test_ai_access_is_open_while_billing_is_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enabled", False)
    monkeypatch.setattr(get_settings(), "poketo_secret_key", "")
    assert billing.ai_access(_hotel(trial_ends_at=now_utc() - timedelta(days=30))) == (True, "")


# --- Settlement application (app.services.billing.apply_poketo_event) ---


def test_subscription_grants_tier_credit_not_wallet(billing_on):
    client_id, agency_id = _seed_client(tier="essential")
    before = now_utc()
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 199_000, tier="essential")
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.billing_tier == "essential"
        assert client.wallet_balance_idr == 0
        assert client.ai_credit_balance_idr == 50_000
        expires_at = client.subscription_expires_at
        if expires_at.tzinfo is None:  # SQLite drops tzinfo; Postgres keeps it.
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        assert expires_at > before + timedelta(days=27)  # one calendar month, minus clock drift
        assert expires_at < before + timedelta(days=32)
        assert client.ai_credit_expires_at == client.subscription_expires_at
        entries = _ledger(db, client_id)
        assert [e.kind for e in entries] == ["subscription"]
        assert entries[0].amount_idr == 199_000
        assert "platform Rp149,000" in entries[0].note
        assert "AI credit Rp50,000" in entries[0].note

        # A redelivered webhook must not grant twice.
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is False
        db.commit()
        assert db.get(Client, client_id).ai_credit_balance_idr == 50_000


def test_subscription_without_invoice_tier_uses_the_client_tier(billing_on):
    client_id, agency_id = _seed_client(tier="complete")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 299_000)
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.ai_credit_balance_idr == 100_000
        assert client.wallet_balance_idr == 0


def test_pms_setup_fee_credits_no_balance(billing_on):
    client_id, agency_id = _seed_client(tier="complete")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "pms_setup", 250_000)
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 0
        assert client.ai_credit_balance_idr == 0
        assert client.subscription_expires_at is None
        assert client.pms_setup_paid_at is not None
        entries = _ledger(db, client_id)
        assert [e.kind for e in entries] == ["pms_setup"]
        assert entries[0].amount_idr == 250_000


def test_topup_still_credits_the_wallet(billing_on):
    client_id, agency_id = _seed_client(tier="essential")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "topup", 100_000)
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 100_000
        assert client.ai_credit_balance_idr == 0
        assert client.subscription_expires_at is None


def test_renewal_discards_an_expired_credit_leftover(billing_on):
    yesterday = now_utc() - timedelta(days=1)
    client_id, agency_id = _seed_client(
        tier="essential",
        ai_credit_balance_idr=5_000,
        ai_credit_expires_at=yesterday,
        subscription_expires_at=yesterday,
    )
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 199_000, tier="essential")
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        # The expired Rp5,000 is gone; the new period starts from its grant.
        assert client.ai_credit_balance_idr == 50_000


def test_subscription_paid_during_trial_starts_when_the_trial_ends(billing_on):
    """Paying on day 3 of a 14-day trial must not burn the other 11 days."""
    trial_end = now_utc() + timedelta(days=11)
    client_id, agency_id = _seed_client(tier="complete", trial_ends_at=trial_end)
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 299_000, tier="complete")
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        expires_at = client.subscription_expires_at
        if expires_at.tzinfo is None:  # SQLite drops tzinfo; Postgres keeps it.
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if trial_end.tzinfo is None:
            trial_end_aware = trial_end.replace(tzinfo=timezone.utc)
        else:
            trial_end_aware = trial_end
        # One calendar month after the trial, not one month from today.
        assert expires_at == poketo.subscription_expiry_after(trial_end_aware, 1, trial_end_aware)
        assert expires_at > trial_end_aware + timedelta(days=27)
        assert client.ai_credit_expires_at == client.subscription_expires_at


def test_prepaid_twelve_months_extends_access_and_grants_full_credit(billing_on):
    client_id, agency_id = _seed_client(tier="complete")
    before = now_utc()
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 3_049_800, tier="complete", months=12)
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 0
        assert client.ai_credit_balance_idr == 1_200_000
        expires_at = client.subscription_expires_at
        if expires_at.tzinfo is None:  # SQLite drops tzinfo; Postgres keeps it.
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        assert expires_at > before + timedelta(days=360)
        assert expires_at < before + timedelta(days=371)
        assert client.ai_credit_expires_at == client.subscription_expires_at
        entries = _ledger(db, client_id)
        assert [e.kind for e in entries] == ["subscription"]
        assert entries[0].amount_idr == 3_049_800
        assert "complete plan x12mo" in entries[0].note
        assert "platform Rp1,849,800" in entries[0].note
        assert "AI credit Rp1,200,000" in entries[0].note


def test_mismatched_or_unknown_events_credit_nothing(billing_on):
    client_id, agency_id = _seed_client(tier="essential")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "topup", 100_000)
        # An amount that disagrees with the recorded invoice is rejected.
        event_id, data = _paid_event(invoice, amount=1)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is False
        # An unknown reference with no metadata fallback is ignored.
        event_id, data = _paid_event(invoice, referenceId="ol-unknown-000", metadata={})
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is False
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 0
        assert _ledger(db, client_id) == []
        # The genuine event still applies afterwards.
        event_id, data = _paid_event(invoice)
        assert billing.apply_poketo_event(db, event_id=event_id, data=data) is True
        db.commit()
        assert db.get(Client, client_id).wallet_balance_idr == 100_000


# --- Usage debit order (app.services.billing.debit_usage) ---


def _usage_record(agency_id, cost_usd=0.01):
    return UsageRecord(
        id=new_uuid(),
        agency_id=agency_id,
        agent_id=None,
        provider="openrouter",
        model="deepseek/deepseek-v4-flash",
        input_tokens=4000,
        output_tokens=200,
        cost_usd=cost_usd,
    )


def test_debit_spends_ai_credit_before_wallet(billing_on):
    future = now_utc() + timedelta(days=10)
    client_id, agency_id = _seed_client(
        tier="essential", wallet_balance_idr=1_000, ai_credit_balance_idr=30, ai_credit_expires_at=future
    )
    with TestingSession() as db:
        record = _usage_record(agency_id)
        billing.debit_usage(db, record, None, conversation=SimpleNamespace(client_id=client_id))
        db.commit()
        client = db.get(Client, client_id)
        # Fixed 1 coin (Rp50) per reply: Rp30 from the credit bucket, Rp20 from the wallet.
        assert client.ai_credit_balance_idr == 0
        assert client.wallet_balance_idr == 980
        entries = _ledger(db, client_id)
        assert [e.kind for e in entries] == ["ai_debit"]
        assert entries[0].amount_idr == -50
        assert entries[0].note == "AI reply (1 coin); AI credit Rp30, wallet Rp20"
        assert "deepseek" not in entries[0].note and "openrouter" not in entries[0].note


def test_debit_charges_one_coin_per_reply_regardless_of_provider_cost(billing_on):
    client_id, agency_id = _seed_client(tier="essential", wallet_balance_idr=1_000, ai_credit_balance_idr=0)
    with TestingSession() as db:
        record = _usage_record(agency_id, cost_usd=9.99)
        billing.debit_usage(db, record, None, conversation=SimpleNamespace(client_id=client_id))
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 950
        entries = _ledger(db, client_id)
        assert [e.amount_idr for e in entries] == [-50]


def test_debit_discards_expired_credit(billing_on):
    yesterday = now_utc() - timedelta(days=1)
    client_id, agency_id = _seed_client(
        tier="essential",
        wallet_balance_idr=1_000,
        ai_credit_balance_idr=5_000,
        ai_credit_expires_at=yesterday,
    )
    with TestingSession() as db:
        record = _usage_record(agency_id)
        billing.debit_usage(db, record, None, conversation=SimpleNamespace(client_id=client_id))
        db.commit()
        client = db.get(Client, client_id)
        assert client.ai_credit_balance_idr == 0
        assert client.ai_credit_expires_at is None
        assert client.wallet_balance_idr == 950


def test_debit_skips_non_reply_purposes(billing_on):
    client_id, agency_id = _seed_client(tier="essential", wallet_balance_idr=1_000, ai_credit_balance_idr=500)
    with TestingSession() as db:
        for purpose in ("summary", "call", "closing_task", "media"):
            record = _usage_record(agency_id)
            record.purpose = purpose
            billing.debit_usage(db, record, None, conversation=SimpleNamespace(client_id=client_id))
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 1_000
        assert client.ai_credit_balance_idr == 500
        assert _ledger(db, client_id) == []


def test_debit_is_skipped_when_billing_is_disabled(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enabled", False)
    client_id, agency_id = _seed_client(tier="essential", wallet_balance_idr=1_000)
    with TestingSession() as db:
        billing.debit_usage(
            db, _usage_record(agency_id), None, conversation=SimpleNamespace(client_id=client_id)
        )
        db.commit()
        assert db.get(Client, client_id).wallet_balance_idr == 1_000
        assert _ledger(db, client_id) == []


# --- Balance endpoint ---


def test_balance_endpoint_reports_tier_and_credit(client):
    # Seed the agency, its owner, and the hotel directly (the registration
    # endpoint takes a Postgres-only table lock), then log in as the owner.
    future = now_utc() + timedelta(days=10)
    with TestingSession() as db:
        agency = Agency(name="Balance agency", slug="balance-agency")
        db.add(agency)
        db.flush()
        db.add(User(
            agency_id=agency.id,
            name="Billing Owner",
            email="billing-owner@example.com",
            password_hash=hash_password("billing-password-123"),
        ))
        hotel = Client(
            agency_id=agency.id,
            name="Balance Hotel",
            portal_slug="balance-hotel",
            billing_tier="essential",
            wallet_balance_idr=12_345,
            ai_credit_balance_idr=40_000,
            ai_credit_expires_at=future,
        )
        db.add(hotel)
        db.commit()
        client_id = hotel.id

    login = client.post(
        "/api/auth/login",
        json={"email": "billing-owner@example.com", "password": "billing-password-123"},
    )
    assert login.status_code == 200, login.text

    response = client.get(f"/api/billing/clients/{client_id}/balance")
    assert response.status_code == 200
    body = response.json()
    assert body["billing_tier"] == "essential"
    assert body["wallet_balance_idr"] == 12_345
    assert body["ai_credit_balance_idr"] == 40_000
    assert body["ai_credit_expires_at"] is not None
    assert body["pms_setup_paid_at"] is None


def test_an_expired_trial_stops_the_ai_reply_until_the_hotel_pays(client, billing_on, monkeypatch):
    """The gate sits in the shared inbound pipeline, so every live channel
    inherits it: the message is kept, no model is called, and a paid period
    brings the agent back."""
    with TestingSession() as db:
        agency = Agency(name="Gate agency", slug="gate-agency")
        db.add(agency)
        db.flush()
        db.add(User(agency_id=agency.id, name="Gate Owner", email="gate-owner@example.com",
                    password_hash=hash_password("gate-password-123")))
        db.commit()
    login = client.post("/api/auth/login", json={"email": "gate-owner@example.com", "password": "gate-password-123"})
    assert login.status_code == 200, login.text
    client.put("/api/providers/openrouter", json={"api_key": "secret"})
    customer = client.post("/api/clients", json={"name": "Gate Hotel", "is_active": True}).json()
    agent = client.post("/api/agents", json={
        "client_id": customer["id"], "name": "Host", "instructions": "", "personality": "",
        "model": "openai/gpt-4.1", "is_active": True,
    }).json()
    client.put(f"/api/whatsapp/channels/{customer['id']}", json={"agent_id": agent["id"]})

    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        hotel.trial_ends_at = now_utc() - timedelta(hours=1)
        db.commit()
        channel_id = db.scalar(select(WhatsAppChannel.id))

    completion = AsyncMock(return_value=Completion(text="Welcome!"))
    monkeypatch.setattr(inbound_service, "run_completion", completion)
    monkeypatch.setattr(inbound_service, "send_channel_message", AsyncMock(return_value="wamid-out"))
    # The WhatsApp pipeline takes a Postgres advisory lock per chat; SQLite
    # has no such thing, and the lock is irrelevant to what is tested here.
    monkeypatch.setattr("app.services.whatsapp_coexistence.lock_chats_off_loop", AsyncMock())

    def inbound(db, channel, external_id: str, text: str):
        return asyncio.run(inbound_service.process_inbound(
            db, channel,
            inbound_service.InboundMessage(external_message_id=external_id, external_chat_id="573001112233@s.whatsapp.net",
                                           sender_name="Guest", text=text),
            conversation_channel="whatsapp",
            channel_fk_field="whatsapp_channel_id",
        ))

    with TestingSession() as db:
        channel = db.get(WhatsAppChannel, channel_id)
        result = inbound(db, channel, "wa-gate-1", "hola")
        assert result.accepted and result.reply is None
        db.refresh(channel)
        assert "trial ended" in (channel.last_error or "")
    completion.assert_not_awaited()

    # The hotel subscribes: the next message is answered again.
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        hotel.subscription_expires_at = now_utc() + timedelta(days=30)
        db.commit()
    with TestingSession() as db:
        channel = db.get(WhatsAppChannel, channel_id)
        result = inbound(db, channel, "wa-gate-2", "sigo aquí")
        assert result.accepted and result.reply == "Welcome!"
    completion.assert_awaited_once()


# --- Portal self-service billing (admin only) ---


def _portal_billing_setup(client):
    customer = client.post(
        "/api/clients",
        json={"name": "Portal Billing Hotel", "is_active": True},
    ).json()
    # First person becomes the admin; the second stays an agent.
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Ana Owner", "email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Pablo Staff", "email": "pablo@portal-billing.example.com", "password": "secure-portal"},
    )
    client.patch(f"/api/clients/{customer['id']}/portal", json={"portal_enabled": True})
    return customer


def test_portal_billing_admin_can_view_and_agent_cannot(authenticated_client, billing_on):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "pablo@portal-billing.example.com", "password": "secure-portal"},
    )
    assert authenticated_client.get(f"/api/portal/{slug}/billing").status_code == 403

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    response = authenticated_client.get(f"/api/portal/{slug}/billing")
    assert response.status_code == 200
    body = response.json()
    assert body["billing_configured"] is True
    assert body["wallet_balance_idr"] == 0 and body["wallet_coins"] == 0
    assert body["ai_credit_balance_idr"] == 0 and body["ai_credit_coins"] == 0
    assert body["total_balance_idr"] == 0 and body["total_coins"] == 0
    assert body["coins"] == {
        "price_idr": 50,
        "per_pack": 1_000,
        "pack_price_idr": 50_000,
        "min_topup_idr": 10_000,
        "min_topup_coins": 200,
    }
    assert "plans" not in body
    assert body["recent_entries"] == []


def test_portal_billing_hides_legacy_models_and_old_plans(authenticated_client, billing_on):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        db.add_all([
            LedgerEntry(
                id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id, kind="ai_debit",
                amount_idr=-50, tokens=120, reference=f"usage:{new_uuid()}",
                note="openrouter/openai/gpt-6-luna [SapaAI Max]; AI credit Rp0, wallet Rp50",
            ),
            LedgerEntry(
                id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id, kind="subscription",
                amount_idr=299_000, tokens=0, reference=f"manual:{new_uuid()}",
                note="Manual subscription; complete plan x1mo: platform Rp199,000, AI credit Rp100,000",
            ),
            LedgerEntry(
                id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id, kind="topup",
                amount_idr=50_000, tokens=0, reference=f"poketo:{new_uuid()}",
                note="Poketo invoice inv-1234",
            ),
        ])
        db.commit()

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    response = authenticated_client.get(f"/api/portal/{slug}/billing")
    assert response.status_code == 200
    body = response.json()
    assert "plans" not in body and "billing_tier" not in body and "pms_setup_paid_at" not in body
    notes = [entry["note"] for entry in body["recent_entries"]]
    assert sorted(notes) == ["AI reply", "Coin top-up", "Coin top-up"]
    for leaked in ("gpt", "SapaAI", "openrouter", "plan", "Max"):
        assert leaked not in response.text
    assert sorted(entry["coins"] for entry in body["recent_entries"]) == [1, 1000, 5980]


def test_portal_ai_usage_shows_balance_and_spend(authenticated_client, billing_on):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]
    client_id = uuid.UUID(customer["id"])
    with TestingSession() as db:
        hotel = db.get(Client, client_id)
        hotel.ai_credit_balance_idr = 80_000
        hotel.wallet_balance_idr = 20_000
        db.add(LedgerEntry(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id, kind="topup",
            amount_idr=100_000, tokens=0, reference=f"test:{new_uuid()}", note="Top-up",
        ))
        now = now_utc()
        for offset, (amount, tokens) in enumerate(((12_000, 400), (8_000, 250))):
            db.add(LedgerEntry(
                id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id, kind="ai_debit",
                amount_idr=-amount, tokens=tokens, reference=f"usage:{new_uuid()}", note="openai/gpt-6-luna",
                created_at=now - timedelta(minutes=2 - offset),
            ))
        db.commit()

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "pablo@portal-billing.example.com", "password": "secure-portal"},
    )
    assert authenticated_client.get(f"/api/portal/{slug}/ai-usage").status_code == 403

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    response = authenticated_client.get(f"/api/portal/{slug}/ai-usage")
    assert response.status_code == 200
    body = response.json()
    assert body["ai_credit_balance_idr"] == 80_000
    assert body["ai_credit_coins"] == 1_600
    assert body["wallet_balance_idr"] == 20_000
    assert body["wallet_coins"] == 400
    assert body["total_balance_idr"] == 100_000
    assert body["total_coins"] == 2_000
    assert body["coin_price_idr"] == 50
    assert body["spent_total_idr"] == 20_000
    assert body["coins_spent_total"] == 400
    assert body["tokens_total"] == 650
    assert body["spent_30d_idr"] == 20_000
    assert body["coins_spent_30d"] == 400
    assert len(body["daily"]) == 30
    assert sum(day["amount_idr"] for day in body["daily"]) == 20_000
    assert sum(day["coins"] for day in body["daily"]) == 400
    assert [entry["amount_idr"] for entry in body["recent"]] == [8_000, 12_000]
    assert [entry["coins"] for entry in body["recent"]] == [160, 240]
    assert body["recent"][0]["tokens"] == 250
    assert "by_model" not in body
    for entry in body["recent"]:
        assert {"model", "label", "billed"}.isdisjoint(entry)
    assert "gpt-6-luna" not in response.text and "openai/" not in response.text


def test_portal_ai_usage_counts_free_usage_records_without_model_details(authenticated_client, billing_on):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]
    now = now_utc().replace(hour=12, minute=0, second=0, microsecond=0)
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        agent = Agent(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id,
            name="Host", provider="openrouter", model="z-ai/glm-5.3:free",
        )
        db.add(agent)
        db.flush()
        conversation = Conversation(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id,
            agent_id=agent.id, channel="widget",
        )
        db.add(conversation)
        other = Client(
            id=new_uuid(), agency_id=hotel.agency_id, name="Other hotel",
            portal_slug=f"other-{new_uuid().hex[:8]}",
        )
        db.add(other)
        db.flush()
        other_agent = Agent(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=other.id,
            name="Other host", provider="openrouter", model="other/model",
        )
        db.add(other_agent)
        db.flush()
        # Usage records without a debit still count for the hotel; another
        # hotel's usage stays out. No model details reach the portal.
        db.add_all([
            UsageRecord(
                id=new_uuid(), agency_id=hotel.agency_id, agent_id=agent.id,
                conversation_id=conversation.id, provider="openrouter",
                model="z-ai/glm-5.3:free", input_tokens=900, output_tokens=300,
                cost_usd=None, created_at=now - timedelta(hours=2),
            ),
            UsageRecord(
                id=new_uuid(), agency_id=hotel.agency_id, agent_id=agent.id,
                conversation_id=conversation.id, provider="openrouter",
                model="meta/muse-ember-1.1:free", input_tokens=500, output_tokens=100,
                cost_usd=0, created_at=now - timedelta(hours=1),
            ),
            UsageRecord(
                id=new_uuid(), agency_id=hotel.agency_id, agent_id=other_agent.id,
                provider="openrouter", model="other/model", input_tokens=9_000,
                output_tokens=1_000, cost_usd=0, created_at=now,
            ),
        ])
        db.commit()

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    response = authenticated_client.get(f"/api/portal/{slug}/ai-usage")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["spent_total_idr"] == 0 and body["coins_spent_total"] == 0
    assert body["spent_30d_idr"] == 0 and body["coins_spent_30d"] == 0
    assert body["replies_total"] == 2 and body["replies_30d"] == 2
    assert body["tokens_total"] == 1_800 and body["tokens_30d"] == 1_800
    assert body["input_tokens_total"] == 1_400 and body["output_tokens_total"] == 400
    assert body["input_tokens_30d"] == 1_400 and body["output_tokens_30d"] == 400
    assert body["avg_daily_spend_30d_idr"] == 0
    assert body["projected_days_left"] is None
    assert body["daily"][-1]["replies"] == 2 and body["daily"][-1]["tokens"] == 1_800
    assert body["daily"][-1]["coins"] == 0
    assert sum(day["tokens"] for day in body["daily"]) == 1_800
    assert "by_model" not in body
    assert [(entry["amount_idr"], entry["coins"], entry["tokens"]) for entry in body["recent"]] == [
        (0, 0, 600), (0, 0, 1_200),
    ]
    for entry in body["recent"]:
        assert {"model", "label", "billed"}.isdisjoint(entry)
    for leaked in ("z-ai/glm-5.3:free", "meta/muse-ember-1.1:free", "other/model", "by_model", "billed", "SapaAI"):
        assert leaked not in response.text


def test_portal_ai_usage_links_usage_records_to_debits_once(authenticated_client, billing_on):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]
    now = now_utc().replace(hour=12, minute=0, second=0, microsecond=0)
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        agent = Agent(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id,
            name="Host", provider="openrouter", model="deepseek/deepseek-v4.1-flash",
        )
        db.add(agent)
        db.flush()
        conversation = Conversation(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id,
            agent_id=agent.id, channel="widget",
        )
        db.add(conversation)
        db.flush()
        usage = UsageRecord(
            id=new_uuid(), agency_id=hotel.agency_id, agent_id=agent.id,
            conversation_id=conversation.id, provider="openrouter",
            model="deepseek/deepseek-v4.1-flash", input_tokens=1_200, output_tokens=300,
            cost_usd=0.0002, created_at=now,
        )
        db.add(usage)
        db.add(LedgerEntry(
            id=new_uuid(), agency_id=hotel.agency_id, client_id=hotel.id, kind="ai_debit",
            amount_idr=-50, tokens=1_500, reference=f"usage:{usage.id}", created_at=now,
            note="openrouter/deepseek/deepseek-v4.1-flash [SapaAI Pro]; AI credit Rp4, wallet Rp46",
        ))
        db.commit()

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    response = authenticated_client.get(f"/api/portal/{slug}/ai-usage")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["spent_total_idr"] == 50 and body["coins_spent_total"] == 1
    assert body["spent_30d_idr"] == 50 and body["coins_spent_30d"] == 1
    assert body["tokens_total"] == 1_500 and body["tokens_30d"] == 1_500
    assert body["replies_total"] == 1 and body["replies_30d"] == 1
    assert body["daily"][-1]["tokens"] == 1_500 and body["daily"][-1]["replies"] == 1
    assert body["daily"][-1]["coins"] == 1 and body["daily"][-1]["amount_idr"] == 50
    assert "by_model" not in body
    assert len(body["recent"]) == 1
    entry = body["recent"][0]
    assert (entry["amount_idr"], entry["coins"], entry["tokens"]) == (50, 1, 1_500)
    assert {"model", "label", "billed"}.isdisjoint(entry)
    for leaked in ("deepseek", "openrouter", "SapaAI", "billed", "by_model"):
        assert leaked not in response.text


def test_create_invoice_unwraps_the_poketo_envelope(billing_on, monkeypatch):
    """Poketo answers {"data": {...}} with the payment link as ``paymentUrl``;
    the invoice we return must expose those fields at the top level."""
    client_id, _ = _seed_client()

    class FakeResponse:
        status_code = 201
        text = ""

        def json(self):
            return {
                "data": {
                    "object": "invoice",
                    "id": "INV-PKT-TEST",
                    "referenceId": "ol-topu-test",
                    "status": "pending",
                    "amount": 50_000,
                    "paymentUrl": "https://pay.poketo.test/inv/abc",
                }
            }

    monkeypatch.setattr("app.services.billing.httpx.post", lambda *args, **kwargs: FakeResponse())

    with TestingSession() as db:
        client = db.get(Client, client_id)
        invoice = billing.create_invoice(db, client=client, kind="topup", amount_idr=50_000)

    assert "data" not in invoice
    assert invoice["paymentUrl"] == "https://pay.poketo.test/inv/abc"
    assert invoice["order_id"].startswith("ol-topu-")


def test_portal_create_invoice_requires_admin_and_uses_the_portal_client(authenticated_client, billing_on, monkeypatch):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]
    calls = {}

    def fake_create_invoice(db, *, client, kind, amount_idr, tier=None, months=1, **kwargs):
        calls.update(client_id=client.id, kind=kind, amount_idr=amount_idr, tier=tier, months=months)
        return {"redirect_url": "https://pay.example.test/x", "order_id": "ol-portal-test"}

    monkeypatch.setattr("app.routers.portal.create_invoice", fake_create_invoice)

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "pablo@portal-billing.example.com", "password": "secure-portal"},
    )
    refused = authenticated_client.post(
        f"/api/portal/{slug}/billing/invoices", json={"kind": "topup", "amount_idr": 50_000}
    )
    assert refused.status_code == 403
    assert calls == {}

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.example.com", "password": "secure-portal"},
    )
    too_small = authenticated_client.post(
        f"/api/portal/{slug}/billing/invoices", json={"kind": "topup", "amount_idr": 5_000}
    )
    assert too_small.status_code == 422
    assert calls == {}

    response = authenticated_client.post(
        f"/api/portal/{slug}/billing/invoices",
        json={"kind": "topup", "amount_idr": 50_000},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["payment_url"] == "https://pay.example.test/x"
    assert body["order_id"] == "ol-portal-test"
    assert body["amount_idr"] == 50_000 and body["coins"] == 1_000 and body["kind"] == "topup"
    # `client.id` is a UUID; the response id came back as a string.
    assert str(calls["client_id"]) == customer["id"]
    assert calls["kind"] == "topup"
    assert calls["amount_idr"] == 50_000
    assert calls["tier"] is None and calls["months"] == 1

    # The portal no longer sells subscription plans.
    legacy = authenticated_client.post(
        f"/api/portal/{slug}/billing/invoices",
        json={"kind": "subscription", "tier": "essential"},
    )
    assert legacy.status_code == 422
    assert calls["amount_idr"] == 50_000


# --- Manual subscription recorded by an agency admin ---


def _login_agency(http_client, agency_id):
    email = f"admin-{new_uuid().hex[:8]}@example.com"
    with TestingSession() as db:
        db.add(User(
            agency_id=agency_id, name="Agency Admin", email=email,
            password_hash=hash_password("contrasena-segura"), role="admin",
        ))
        db.commit()
    response = http_client.post(
        "/api/auth/login", json={"email": email, "password": "contrasena-segura"},
    )
    assert response.status_code == 200
    return email


def _expiry(body):
    return datetime.fromisoformat(body["subscription_expires_at"])


def test_manual_subscription_extends_grants_and_records_invoice(client):
    client_id, agency_id = _seed_client(tier="essential")
    _login_agency(client, agency_id)
    settings = get_settings()

    response = client.post(
        f"/api/billing/clients/{client_id}/manual-subscription",
        json={"tier": "essential", "months": 3, "note": "Transfer BCA 16 Dec"},
    )
    assert response.status_code == 200
    body = response.json()
    expected_amount = billing.subscription_price_idr(settings, "essential", 3)
    assert body["billing_tier"] == "essential"
    assert body["months"] == 3
    assert body["amount_idr"] == expected_amount
    assert body["granted_ai_credit_idr"] == settings.billing_essential_credit_idr * 3
    assert body["ai_credit_balance_idr"] == settings.billing_essential_credit_idr * 3
    first_expiry = _expiry(body)
    assert first_expiry > now_utc() + timedelta(days=89)

    with TestingSession() as db:
        invoice = db.query(PaymentInvoice).filter_by(client_id=client_id).one()
        assert invoice.kind == "subscription"
        assert invoice.status == "paid"
        assert invoice.provider_transaction_id == "manual"
        assert invoice.tier == "essential"
        assert invoice.months == 3
        assert invoice.paid_at is not None
        entries = _ledger(db, client_id)
        assert len(entries) == 1
        assert entries[0].kind == "subscription"
        assert entries[0].amount_idr == expected_amount
        assert entries[0].reference.startswith("manual:")
        assert "Transfer BCA 16 Dec" in entries[0].note

    # A second record stacks onto the live period and switches the tier.
    response = client.post(
        f"/api/billing/clients/{client_id}/manual-subscription",
        json={"tier": "complete", "months": 1, "amount_idr": 299_000},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["billing_tier"] == "complete"
    assert _expiry(body) > first_expiry + timedelta(days=27)
    assert body["ai_credit_balance_idr"] == (
        settings.billing_essential_credit_idr * 3 + settings.billing_complete_credit_idr
    )


def test_manual_subscription_during_trial_starts_after_trial(client):
    trial_end = now_utc() + timedelta(days=10)
    client_id, agency_id = _seed_client(tier="essential", trial_ends_at=trial_end)
    _login_agency(client, agency_id)

    response = client.post(
        f"/api/billing/clients/{client_id}/manual-subscription", json={"months": 1},
    )
    assert response.status_code == 200
    expected = poketo.subscription_expiry_after(trial_end, 1, now_utc())
    assert abs((_expiry(response.json()) - expected).total_seconds()) < 2


def test_manual_subscription_caps_granted_credit_at_amount_paid(client):
    client_id, agency_id = _seed_client(tier="complete")
    _login_agency(client, agency_id)

    response = client.post(
        f"/api/billing/clients/{client_id}/manual-subscription",
        json={"tier": "complete", "months": 1, "amount_idr": 40_000},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["granted_ai_credit_idr"] == 40_000
    assert body["ai_credit_balance_idr"] == 40_000


def test_manual_subscription_is_scoped_to_the_callers_agency(client):
    client_id, _agency_id = _seed_client(tier="essential")
    with TestingSession() as db:
        other = Agency(name="Other agency", slug=f"other-{new_uuid().hex[:8]}")
        db.add(other)
        db.commit()
        other_id = other.id
    _login_agency(client, other_id)

    response = client.post(
        f"/api/billing/clients/{client_id}/manual-subscription", json={"months": 1},
    )
    assert response.status_code == 404
