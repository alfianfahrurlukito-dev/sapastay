"""The portal dashboard answers its headline metrics and recent conversations."""

import uuid

from fastapi.testclient import TestClient

from conftest import customer_conversation

from app.database import SessionLocal
from app.models import Conversation, now_utc


def _portal(client: TestClient) -> tuple[str, list[str]]:
    customer = client.post("/api/clients", json={"name": "Dashboard Co", "is_active": True}).json()
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Ana", "email": "ana@dashboard.co", "password": "secure-portal"},
    )
    client.patch(f"/api/clients/{customer['id']}/portal", json={"portal_enabled": True})
    agent = client.post(
        "/api/agents",
        json={
            "client_id": customer["id"],
            "name": "Host",
            "instructions": "",
            "personality": "",
            "model": "",
            "is_active": True,
        },
    ).json()
    client.post(
        f"/api/portal/{customer['portal_slug']}/login",
        json={"email": "ana@dashboard.co", "password": "secure-portal"},
    )
    conversation_ids = [customer_conversation(client, agent["id"])["id"] for _ in range(3)]
    return customer["portal_slug"], conversation_ids


def test_dashboard_accepts_a_fractional_response_rate(authenticated_client: TestClient):
    client = authenticated_client
    slug, conversation_ids = _portal(client)

    with SessionLocal() as db:
        # Two of three conversations answered: 66.7%, not an integer.
        for conversation_id in conversation_ids[:2]:
            conversation = db.get(Conversation, uuid.UUID(conversation_id))
            conversation.first_reply_at = now_utc()
        resolved = db.get(Conversation, uuid.UUID(conversation_ids[2]))
        resolved.status = "resolved"
        resolved.resolved_at = now_utc()
        db.commit()

    response = client.get(f"/api/portal/{slug}/dashboard")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["conversations"]["total"] == 3
    assert payload["response_rate"]["total"] == 66.7
    assert len(payload["recent"]) == 2
    assert all(row["status"] == "open" for row in payload["recent"])
