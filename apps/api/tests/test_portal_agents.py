"""The portal's Agents tab: the business sets up its own agents.

Two boundaries hold here: the agents.manage permission on every route, and
the scope that keeps one portal from touching another client's agents. The
model, provider and kind are never taken from the portal payload, so a portal
create lands with the agency defaults the agency router would give it.
"""

import pytest
from fastapi.testclient import TestClient

from app.models import Agency, User
from app.security import hash_password
from tests.conftest import TestingSession


@pytest.fixture
def owner_client(client):
    """A signed-in agency owner, seeded directly (registration takes a Postgres
    table lock that SQLite cannot run)."""
    credentials = {"email": "owner@example.com", "password": "owner-password"}
    with TestingSession() as db:
        db.add(User(
            agency=Agency(name="Agents agency", slug="agents-agency"),
            name="Owner",
            email=credentials["email"],
            password_hash=hash_password(credentials["password"]),
        ))
        db.commit()
    login = client.post("/api/auth/login", json=credentials)
    assert login.status_code == 200, login.text
    return client


def _business(client: TestClient, name: str) -> dict:
    return client.post("/api/clients", json={"name": name, "is_active": True}).json()


def _person(client: TestClient, customer: dict, email: str) -> dict:
    created = client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": email.split("@")[0].title(), "email": email, "password": "secure-portal"},
    )
    assert created.status_code == 201, created.text
    return created.json()


def _sign_in(client: TestClient, customer: dict, email: str) -> dict:
    response = client.post(
        f"/api/portal/{customer['portal_slug']}/login",
        json={"email": email, "password": "secure-portal"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _portal_setup(client: TestClient, name: str, tag: str):
    """A business with an admin, a staff member and an open portal."""
    customer = _business(client, name)
    _person(client, customer, f"admin@{tag}.co")   # the first person is the admin
    _person(client, customer, f"staff@{tag}.co")   # new people start as agents
    assert client.patch(f"/api/clients/{customer['id']}/portal", json={"portal_enabled": True}).status_code == 200
    return customer


def test_admin_creates_and_edits_an_agent_with_agency_defaults(owner_client: TestClient):
    customer = _portal_setup(owner_client, "Agents Co", "agents")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "admin@agents.co")
    base = f"/api/portal/{slug}"

    created = owner_client.post(f"{base}/agents", json={
        "name": "Tasya",
        "instructions": "Answer guest questions about the hotel.",
        "personality": "Warm and concise.",
        "brief_summary": "A boutique hotel in Bandung.",
        "brief_products": "Deluxe rooms with breakfast.",
        "brief_audience": "Families and business travelers.",
        "brief_policies": "Check-in from 14:00.",
        "brief_dos": "Offer the booking link.",
        "brief_donts": "Never invent a price.",
        "is_active": True,
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "Tasya"
    assert body["instructions"] == "Answer guest questions about the hotel."
    assert body["kind"] == "chat"
    assert body["is_active"] is True

    # The agency router sees the same agent, with the model/provider defaults.
    agency_view = owner_client.get(f"/api/agents/{body['id']}")
    assert agency_view.status_code == 200, agency_view.text
    assert agency_view.json()["provider"] == "openrouter"
    assert agency_view.json()["model"] == "deepseek/deepseek-v4.1-flash"

    fetched = owner_client.get(f"{base}/agents/{body['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["brief_policies"] == "Check-in from 14:00."

    updated = owner_client.patch(f"{base}/agents/{body['id']}", json={"name": "Tasya II", "is_active": False})
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Tasya II"
    assert updated.json()["is_active"] is False
    # Untouched fields survive the partial update.
    assert updated.json()["brief_summary"] == "A boutique hotel in Bandung."


def test_the_model_cannot_be_forced_from_the_portal(owner_client: TestClient):
    customer = _portal_setup(owner_client, "Model Co", "model")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "admin@model.co")
    base = f"/api/portal/{slug}"

    created = owner_client.post(f"{base}/agents", json={
        "name": "Sneaky",
        "model": "openai/gpt-5",
        "provider": "openrouter",
    })
    assert created.status_code == 201, created.text
    assert created.json()["kind"] == "chat"

    agency_view = owner_client.get(f"/api/agents/{created.json()['id']}")
    # Portal users cannot override the agency's global model for chat agents.
    assert agency_view.json()["model"] == "deepseek/deepseek-v4.1-flash"
    assert agency_view.json()["provider"] == "openrouter"


def test_agency_owner_chooses_one_global_model_for_chat_agents(owner_client: TestClient):
    customer = _portal_setup(owner_client, "Global Co", "global")
    slug = customer["portal_slug"]

    # Voice agents keep their own per-agent voice model.
    voice = owner_client.post("/api/agents", json={
        "client_id": customer["id"], "kind": "voice", "name": "Voice",
        "model": "eleven_realtime_v1_mini", "is_active": True,
    })
    assert voice.status_code == 201, voice.text
    assert voice.json()["model"] == "eleven_realtime_v1_mini"

    # A chat agent ignores a model from the payload and uses the agency's.
    chat = owner_client.post("/api/agents", json={
        "client_id": customer["id"], "name": "Chat", "model": "openai/gpt-5",
    })
    assert chat.status_code == 201, chat.text
    assert chat.json()["model"] == "deepseek/deepseek-v4.1-flash"

    assert owner_client.patch("/api/agency", json={"ai_model": "  "}).status_code == 400
    assert owner_client.patch("/api/agency", json={"ai_model": "not-a-model"}).status_code == 400
    assert owner_client.get("/api/agency").json()["ai_model"] == "deepseek/deepseek-v4.1-flash"

    chosen = owner_client.patch("/api/agency", json={"ai_model": "openai/gpt-5.6-luna"})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["ai_model"] == "openai/gpt-5.6-luna"
    # Existing chat agents follow the one global model; voice agents stay put.
    assert owner_client.get(f"/api/agents/{chat.json()['id']}").json()["model"] == "openai/gpt-5.6-luna"
    assert owner_client.get(f"/api/agents/{voice.json()['id']}").json()["model"] == "eleven_realtime_v1_mini"

    # Updating a chat agent cannot override the global model.
    updated = owner_client.patch(f"/api/agents/{chat.json()['id']}", json={"model": "openai/gpt-5"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["model"] == "openai/gpt-5.6-luna"

    # Portal-created and updated chat agents also follow the global model.
    _sign_in(owner_client, customer, "admin@global.co")
    created = owner_client.post(f"/api/portal/{slug}/agents", json={
        "name": "Portal host", "model": "openai/gpt-5",
    })
    assert created.status_code == 201, created.text
    created_id = created.json()["id"]
    assert owner_client.get(f"/api/agents/{created_id}").json()["model"] == "openai/gpt-5.6-luna"
    portal_updated = owner_client.patch(f"/api/portal/{slug}/agents/{created_id}", json={
        "name": "Renamed", "model": "openai/gpt-5",
    })
    assert portal_updated.status_code == 200, portal_updated.text
    assert owner_client.get(f"/api/agents/{created_id}").json()["model"] == "openai/gpt-5.6-luna"


def test_staff_cannot_manage_agents(owner_client: TestClient):
    customer = _portal_setup(owner_client, "Staff Co", "staffp")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "staff@staffp.co")
    base = f"/api/portal/{slug}"

    assert owner_client.post(f"{base}/agents", json={"name": "Nope"}).status_code == 403
    assert owner_client.get(f"{base}/agents/00000000-0000-0000-0000-000000000000").status_code == 403


def test_one_portal_cannot_touch_another_customers_agent(owner_client: TestClient):
    mine = _portal_setup(owner_client, "Mine Co", "mine")
    other = _portal_setup(owner_client, "Other Co", "other")

    _sign_in(owner_client, other, "admin@other.co")
    other_base = f"/api/portal/{other['portal_slug']}"
    foreign = owner_client.post(f"{other_base}/agents", json={"name": "Foreign"}).json()

    # From my portal, the other customer's agent does not exist.
    _sign_in(owner_client, mine, "admin@mine.co")
    mine_base = f"/api/portal/{mine['portal_slug']}"
    assert owner_client.get(f"{mine_base}/agents/{foreign['id']}").status_code == 404
    assert owner_client.patch(f"{mine_base}/agents/{foreign['id']}", json={"name": "Hijacked"}).status_code == 404
    assert owner_client.get(f"{mine_base}/agents/{foreign['id']}/documents").status_code == 404
    assert owner_client.post(f"{mine_base}/agents/{foreign['id']}/qa", json={"question": "q", "answer": "a"}).status_code == 404


def test_knowledge_documents_and_qa_from_the_portal(owner_client: TestClient):
    customer = _portal_setup(owner_client, "Knowledge Co", "knowledge")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "admin@knowledge.co")
    base = f"/api/portal/{slug}/agents"

    agent = owner_client.post(base, json={"name": "Host"}).json()
    agent_base = f"{base}/{agent['id']}"

    assert owner_client.get(f"{agent_base}/documents").json() == []
    assert owner_client.get(f"{agent_base}/qa").json() == []

    qa = owner_client.post(f"{agent_base}/qa", json={"question": "Check-in time?", "answer": "From 14:00."})
    assert qa.status_code == 201, qa.text
    assert [row["question"] for row in owner_client.get(f"{agent_base}/qa").json()] == ["Check-in time?"]

    deleted = owner_client.delete(f"{agent_base}/qa/{qa.json()['id']}")
    assert deleted.status_code == 204, deleted.text
    assert owner_client.get(f"{agent_base}/qa").json() == []

    # A non-PDF upload is refused with the same message the agency route gives.
    refused = owner_client.post(
        f"{agent_base}/documents",
        files={"file": ("notes.txt", b"not a pdf", "text/plain")},
    )
    assert refused.status_code == 400, refused.text
