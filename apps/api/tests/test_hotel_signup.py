"""Self-service hotel sign-up: a new client + portal admin under the
installation's agency, signed in and sent to portal billing."""

from fastapi.testclient import TestClient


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
