"""Self-service hotel sign-up: a new client + portal admin under the
installation's agency, signed in and sent to portal billing."""

from fastapi.testclient import TestClient

from app.config import get_settings


def _signup(client: TestClient, **overrides):
    payload = {
        "business_name": "Villa Baru Bali",
        "name": "Made Wirawan",
        "email": "made@villabaru.test",
        "password": "secure-portal",
    }
    payload.update(overrides)
    return client.post("/api/signup/hotel", json=payload)


def test_hotel_signup_creates_client_admin_and_signs_in(authenticated_client: TestClient):
    response = _signup(authenticated_client)
    assert response.status_code == 200
    body = response.json()
    assert body["portal_slug"].startswith("villa-baru-bali")
    assert body["billing_path"] == f"/portal/{body['portal_slug']}/settings/billing"

    me = authenticated_client.get(f"/api/portal/{body['portal_slug']}/me")
    assert me.status_code == 200
    assert me.json()["role"] == "admin"
    assert me.json()["user_email"] == "made@villabaru.test"

    # The new admin lands on billing with the manage permission already held.
    billing = authenticated_client.get(f"/api/portal/{body['portal_slug']}/billing")
    assert billing.status_code == 200
    assert billing.json()["wallet_balance_idr"] == 0


def test_hotel_signup_rejects_a_duplicate_email(authenticated_client: TestClient):
    assert _signup(authenticated_client).status_code == 200
    again = _signup(authenticated_client, business_name="Villa Kedua Bali")
    assert again.status_code == 409


def test_hotel_signup_rejects_a_short_password(authenticated_client: TestClient):
    assert _signup(authenticated_client, password="short").status_code == 422


def test_portal_by_email_finds_the_signup_portal(authenticated_client: TestClient):
    created = _signup(authenticated_client, email="finder@villabaru.test")
    assert created.status_code == 200
    slug = created.json()["portal_slug"]

    found = authenticated_client.get(
        "/api/signup/portal-by-email", params={"email": "Finder@VillaBaru.test"}
    )
    assert found.status_code == 200
    assert found.json()["portals"] == [
        {"portal_slug": slug, "client_name": "Villa Baru Bali"}
    ]

    missing = authenticated_client.get(
        "/api/signup/portal-by-email", params={"email": "nobody@villabaru.test"}
    )
    assert missing.status_code == 200
    assert missing.json()["portals"] == []


def test_wildcard_subdomain_resolves_to_the_enabled_portal(authenticated_client: TestClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "portal_wildcard_base_domain", "sapastay.ai.id")
    created = _signup(authenticated_client, business_name="Villa Wildcard Bali", email="wild@villabaru.test")
    assert created.status_code == 200
    slug = created.json()["portal_slug"]

    resolved = authenticated_client.get(
        "/api/public/portal-domain", params={"domain": f"{slug}.sapastay.ai.id"}
    )
    assert resolved.status_code == 200
    assert resolved.json()["portal_slug"] == slug

    # Infrastructure labels and unknown slugs never resolve to a portal.
    assert authenticated_client.get(
        "/api/public/portal-domain", params={"domain": "app.sapastay.ai.id"}
    ).status_code == 404
    assert authenticated_client.get(
        "/api/public/portal-domain", params={"domain": "tidak-ada.sapastay.ai.id"}
    ).status_code == 404
    # A nested subdomain is not a portal slug either.
    assert authenticated_client.get(
        "/api/public/portal-domain", params={"domain": f"x.{slug}.sapastay.ai.id"}
    ).status_code == 404


def test_signup_redirects_to_the_wildcard_subdomain_when_configured(authenticated_client: TestClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "portal_wildcard_base_domain", "sapastay.ai.id")
    created = _signup(
        authenticated_client,
        business_name="Villa Subdomain Bali",
        email="sub@villabaru.test",
    )
    assert created.status_code == 200
    slug = created.json()["portal_slug"]
    assert created.json()["billing_path"] == f"https://{slug}.sapastay.ai.id/settings/billing"
