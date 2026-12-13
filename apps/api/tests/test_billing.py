"""Billing tiers, the expiring AI credit bucket, and Midtrans invoice kinds.

The money math lives in ``app.services.midtrans`` (database-free); the
settlement application and usage debit live in ``app.services.billing`` and
run against the per-test database.
"""

import hashlib
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.models import Agency, Client, LedgerEntry, PaymentInvoice, UsageRecord, User, new_uuid, now_utc
from app.services import billing, midtrans

from conftest import TestingSession


@pytest.fixture
def billing_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enabled", True)
    monkeypatch.setattr(get_settings(), "midtrans_server_key", "SB-Mid-server-test")
    monkeypatch.setattr(get_settings(), "midtrans_signature_secret_key", "")
    monkeypatch.setattr(get_settings(), "billing_usd_idr_rate", 16000.0)
    monkeypatch.setattr(get_settings(), "billing_markup_percent", 30.0)
    monkeypatch.setattr(get_settings(), "billing_subscription_days", 30)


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


def _pending_invoice(db, client_id, agency_id, kind, amount, tier=""):
    invoice = PaymentInvoice(
        id=new_uuid(),
        agency_id=agency_id,
        client_id=client_id,
        order_id=f"ol-test-{new_uuid().hex[:16]}",
        kind=kind,
        tier=tier,
        amount_idr=amount,
        status="pending",
    )
    db.add(invoice)
    db.flush()
    return invoice


def _settlement(invoice, **overrides):
    notification = {
        "order_id": invoice.order_id,
        "status_code": "200",
        "gross_amount": f"{invoice.amount_idr}.00",
        "transaction_status": "settlement",
        "transaction_id": f"mid-{new_uuid().hex[:12]}",
    }
    notification.update(overrides)
    return notification


def _ledger(db, client_id):
    return db.query(LedgerEntry).filter_by(client_id=client_id).order_by(LedgerEntry.created_at).all()


# --- Pure money math (app.services.midtrans) ---


def test_tier_credit_is_capped_at_amount_and_defaults_to_complete():
    assert midtrans.tier_credit_idr("essential", 199_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 50_000
    assert midtrans.tier_credit_idr("complete", 299_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 100_000
    # A discounted invoice cannot mint more credit than was paid.
    assert midtrans.tier_credit_idr("complete", 40_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 40_000
    # Unknown or missing tiers fall back to the complete tier's credit.
    assert midtrans.tier_credit_idr(None, 299_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 100_000
    assert midtrans.tier_credit_idr("gold", 299_000, essential_credit_idr=50_000, complete_credit_idr=100_000) == 100_000


def test_split_usage_debit_spends_credit_first():
    assert midtrans.split_usage_debit(208, 100) == (100, 108)
    assert midtrans.split_usage_debit(208, 500) == (208, 0)
    assert midtrans.split_usage_debit(208, 0) == (0, 208)
    assert midtrans.split_usage_debit(208, -50) == (0, 208)


def test_idr_cost_for_usage_keeps_the_documented_example():
    # $0.01 at Rp16,000/USD with a 30% markup debits Rp208.
    assert midtrans.idr_cost_for_usage(0.01, 16000.0, 30.0) == 208


def test_notification_signature_and_settlement_rules():
    notification = {
        "order_id": "ol-top-abc123",
        "status_code": "200",
        "gross_amount": "100000.00",
        "transaction_status": "settlement",
    }
    signed = hashlib.sha512(
        f"{notification['order_id']}{notification['status_code']}{notification['gross_amount']}SB-Mid-server-test".encode()
    ).hexdigest()
    notification["signature_key"] = signed
    assert midtrans.verify_notification_signature(notification, ["SB-Mid-server-test"])
    assert not midtrans.verify_notification_signature(notification, ["SB-Mid-server-other"])
    assert not midtrans.verify_notification_signature({**notification, "gross_amount": "1.00"}, ["SB-Mid-server-test"])
    assert midtrans.is_settled_notification(notification)
    assert not midtrans.is_settled_notification({**notification, "transaction_status": "pending"})
    assert not midtrans.is_settled_notification({**notification, "fraud_status": "deny"})
    assert not midtrans.is_settled_notification({**notification, "status_code": "201"})
    assert midtrans.parse_gross_amount("299000.00") == 299_000
    assert midtrans.parse_gross_amount("100.50") is None
    assert midtrans.parse_gross_amount("not-a-number") is None


# --- Settlement application (app.services.billing.apply_midtrans_notification) ---


def test_subscription_grants_tier_credit_not_wallet(billing_on):
    client_id, agency_id = _seed_client(tier="essential")
    before = now_utc()
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 199_000, tier="essential")
        assert billing.apply_midtrans_notification(db, _settlement(invoice)) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.billing_tier == "essential"
        assert client.wallet_balance_idr == 0
        assert client.ai_credit_balance_idr == 50_000
        expires_at = client.subscription_expires_at
        if expires_at.tzinfo is None:  # SQLite drops tzinfo; Postgres keeps it.
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        assert expires_at > before + timedelta(days=29)
        assert client.ai_credit_expires_at == client.subscription_expires_at
        entries = _ledger(db, client_id)
        assert [e.kind for e in entries] == ["subscription"]
        assert entries[0].amount_idr == 199_000
        assert "platform Rp149,000" in entries[0].note
        assert "AI credit Rp50,000" in entries[0].note

        # A redelivered notification must not grant twice.
        assert billing.apply_midtrans_notification(db, _settlement(invoice)) is False
        db.commit()
        assert db.get(Client, client_id).ai_credit_balance_idr == 50_000


def test_subscription_without_invoice_tier_uses_the_client_tier(billing_on):
    client_id, agency_id = _seed_client(tier="complete")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "subscription", 299_000)
        assert billing.apply_midtrans_notification(db, _settlement(invoice)) is True
        db.commit()
        client = db.get(Client, client_id)
        assert client.ai_credit_balance_idr == 100_000
        assert client.wallet_balance_idr == 0


def test_pms_setup_fee_credits_no_balance(billing_on):
    client_id, agency_id = _seed_client(tier="complete")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "pms_setup", 250_000)
        assert billing.apply_midtrans_notification(db, _settlement(invoice)) is True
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
        assert billing.apply_midtrans_notification(db, _settlement(invoice)) is True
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
        assert billing.apply_midtrans_notification(db, _settlement(invoice)) is True
        db.commit()
        client = db.get(Client, client_id)
        # The expired Rp5,000 is gone; the new period starts from its grant.
        assert client.ai_credit_balance_idr == 50_000


def test_unsettled_or_mismatched_notifications_credit_nothing(billing_on):
    client_id, agency_id = _seed_client(tier="essential")
    with TestingSession() as db:
        invoice = _pending_invoice(db, client_id, agency_id, "topup", 100_000)
        # Still pending at Midtrans: recorded, not credited.
        assert billing.apply_midtrans_notification(
            db, _settlement(invoice, transaction_status="pending")
        ) is False
        # Wrong amount even with a settlement status: rejected outright.
        assert billing.apply_midtrans_notification(
            db, _settlement(invoice, gross_amount="1.00")
        ) is False
        db.commit()
        client = db.get(Client, client_id)
        assert client.wallet_balance_idr == 0
        assert _ledger(db, client_id) == []
        # Unknown orders are ignored, not errors.
        assert billing.apply_midtrans_notification(
            db, _settlement(invoice, order_id="ol-unknown-000")
        ) is False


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
        tier="essential", wallet_balance_idr=1_000, ai_credit_balance_idr=100, ai_credit_expires_at=future
    )
    with TestingSession() as db:
        record = _usage_record(agency_id)
        billing.debit_usage(db, record, None, conversation=SimpleNamespace(client_id=client_id))
        db.commit()
        client = db.get(Client, client_id)
        # Rp208 debit: Rp100 from the credit bucket, Rp108 from the wallet.
        assert client.ai_credit_balance_idr == 0
        assert client.wallet_balance_idr == 892
        entries = _ledger(db, client_id)
        assert [e.kind for e in entries] == ["ai_debit"]
        assert entries[0].amount_idr == -208
        assert "AI credit Rp100" in entries[0].note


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
        assert client.wallet_balance_idr == 792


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
    from app.security import hash_password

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


# --- Portal self-service billing (admin only) ---


def _portal_billing_setup(client):
    customer = client.post(
        "/api/clients",
        json={"name": "Portal Billing Hotel", "is_active": True},
    ).json()
    # First person becomes the admin; the second stays an agent.
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Ana Owner", "email": "ana@portal-billing.test", "password": "secure-portal"},
    )
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Pablo Staff", "email": "pablo@portal-billing.test", "password": "secure-portal"},
    )
    client.patch(f"/api/clients/{customer['id']}/portal", json={"portal_enabled": True})
    return customer


def test_portal_billing_admin_can_view_and_agent_cannot(authenticated_client, billing_on):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "pablo@portal-billing.test", "password": "secure-portal"},
    )
    assert authenticated_client.get(f"/api/portal/{slug}/billing").status_code == 403

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.test", "password": "secure-portal"},
    )
    response = authenticated_client.get(f"/api/portal/{slug}/billing")
    assert response.status_code == 200
    body = response.json()
    settings = get_settings()
    assert body["billing_configured"] is True
    assert body["plans"]["essential"]["price_idr"] == settings.billing_essential_price_idr
    assert body["plans"]["complete"]["price_idr"] == settings.billing_subscription_price_idr
    assert body["plans"]["pms_setup"]["paid"] is False
    assert body["plans"]["topup_min_idr"] == 10_000
    assert body["recent_entries"] == []


def test_portal_create_invoice_requires_admin_and_uses_the_portal_client(authenticated_client, billing_on, monkeypatch):
    customer = _portal_billing_setup(authenticated_client)
    slug = customer["portal_slug"]
    calls = {}

    def fake_create_invoice(db, *, client, kind, amount_idr, tier=None, **kwargs):
        calls.update(client_id=client.id, kind=kind, amount_idr=amount_idr, tier=tier)
        return {"redirect_url": "https://pay.example.test/x", "order_id": "ol-portal-test"}

    monkeypatch.setattr("app.routers.portal.create_invoice", fake_create_invoice)

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "pablo@portal-billing.test", "password": "secure-portal"},
    )
    refused = authenticated_client.post(
        f"/api/portal/{slug}/billing/invoices", json={"kind": "topup", "amount_idr": 50_000}
    )
    assert refused.status_code == 403
    assert calls == {}

    authenticated_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@portal-billing.test", "password": "secure-portal"},
    )
    response = authenticated_client.post(
        f"/api/portal/{slug}/billing/invoices",
        json={"kind": "subscription", "tier": "essential"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["payment_url"] == "https://pay.example.test/x"
    assert body["order_id"] == "ol-portal-test"
    assert calls["client_id"] == customer["id"]
    assert calls["kind"] == "subscription"
    assert calls["tier"] == "essential"
    assert calls["amount_idr"] == get_settings().billing_essential_price_idr
