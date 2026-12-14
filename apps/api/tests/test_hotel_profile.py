"""The hotel/villa profile in the portal: what the business saves is what the
agent reads in its system prompt."""
import uuid

import pytest

from app.models import Agency, Agent, Client, User
from app.security import hash_password
from app.services.knowledge import build_system_prompt
from tests.conftest import TestingSession, test_engine

# The portal session touches timestamps that SQLite stores naive; Postgres
# keeps them timezone-aware. These portal round-trip checks run on Postgres.
sqlite_only = pytest.mark.skipif(
    test_engine.dialect.name == "sqlite",
    reason="Portal session timestamps need timezone-aware storage (Postgres).",
)


@pytest.fixture
def owner_client(client):
    """A signed-in agency owner, seeded directly (registration takes a Postgres
    table lock that SQLite cannot run)."""
    credentials = {"email": "owner@example.com", "password": "owner-password"}
    with TestingSession() as db:
        db.add(User(
            agency=Agency(name="Profile agency", slug="profile-agency"),
            name="Owner",
            email=credentials["email"],
            password_hash=hash_password(credentials["password"]),
        ))
        db.commit()
    login = client.post("/api/auth/login", json=credentials)
    assert login.status_code == 200, login.text
    return client


def _profile_setup(client):
    customer = client.post("/api/clients", json={"name": "Villa Profile", "is_active": True}).json()
    agent = client.post("/api/agents", json={
        "client_id": customer["id"], "name": "Host", "instructions": "", "personality": "",
        "model": "openai/gpt-4.1", "is_active": True, "prompt_language": "en",
    }).json()
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Ana Owner", "email": "ana@example.com", "password": "secure-portal"},
    )
    client.post(
        f"/api/clients/{customer['id']}/portal-users",
        json={"name": "Pablo Staff", "email": "pablo@example.com", "password": "secure-portal"},
    )
    client.patch(f"/api/clients/{customer['id']}/portal", json={"portal_enabled": True})
    return customer, agent


@sqlite_only
def test_profile_round_trips_through_the_portal(owner_client):
    customer, _ = _profile_setup(owner_client)
    slug = customer["portal_slug"]

    owner_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "ana@example.com", "password": "secure-portal"},
    )
    saved = owner_client.post(f"/api/portal/{slug}/profile", json={
        "name": "Villa Profile",
        "property_type": "Villa",
        "address": "Jl. Pantai No. 1, Bali",
        "description": "A quiet beachfront villa with 12 rooms.",
        "check_in_time": "14:00",
        "check_out_time": "12:00",
        "room_count": 12,
        "room_category": "Deluxe, Suite",
        "price_range": "Rp750.000 - Rp1.500.000 / night",
        "cancellation_policy": "Free cancellation up to 24 hours before check-in.",
        "facilities": ["Pool", "Free WiFi", "Restaurant"],
        "facility_hours": "Pool 07:00-21:00, Restaurant 07:00-22:00",
        "has_parking": True,
        "google_maps_url": "https://maps.google.com/?q=villa",
        "ota_links": {"traveloka": "https://traveloka.com/x", "agoda": "https://agoda.com/x"},
    })
    assert saved.status_code == 200, saved.text

    body = owner_client.get(f"/api/portal/{slug}/profile").json()
    assert body["property_type"] == "Villa"
    assert body["address"] == "Jl. Pantai No. 1, Bali"
    assert body["check_in_time"] == "14:00"
    assert body["room_count"] == 12
    assert body["room_category"] == "Deluxe, Suite"
    assert body["price_range"] == "Rp750.000 - Rp1.500.000 / night"
    assert body["cancellation_policy"] == "Free cancellation up to 24 hours before check-in."
    assert body["facilities"] == ["Pool", "Free WiFi", "Restaurant"]
    assert body["facility_hours"] == "Pool 07:00-21:00, Restaurant 07:00-22:00"
    assert body["has_parking"] is True
    assert body["google_maps_url"] == "https://maps.google.com/?q=villa"
    assert body["ota_links"]["traveloka"] == "https://traveloka.com/x"


@sqlite_only
def test_profile_is_admin_only(owner_client):
    customer, _ = _profile_setup(owner_client)
    slug = customer["portal_slug"]

    owner_client.post(
        f"/api/portal/{slug}/login",
        json={"email": "pablo@example.com", "password": "secure-portal"},
    )
    assert owner_client.get(f"/api/portal/{slug}/profile").status_code == 403
    assert owner_client.post(
        f"/api/portal/{slug}/profile", json={"room_count": 5}
    ).status_code == 403


def test_agent_prompt_reads_the_saved_profile(owner_client):
    customer, agent = _profile_setup(owner_client)
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        hotel.property_type = "Villa"
        hotel.address = "Jl. Pantai No. 1, Bali"
        hotel.room_count = 9
        hotel.room_category = "Garden View"
        hotel.price_range = "Rp750.000 - Rp1.500.000 / night"
        hotel.cancellation_policy = "Free cancellation up to 24 hours before check-in."
        hotel.facilities = ["Spa", "Beach access"]
        hotel.facility_hours = "Spa 09:00-20:00, Pool 07:00-21:00"
        hotel.has_parking = True
        hotel.google_maps_url = "https://maps.google.com/?q=villa"
        hotel.ota_links = {"booking": "https://booking.com/x"}
        stored_agent = db.get(Agent, uuid.UUID(agent["id"]))
        db.commit()

        prompt = build_system_prompt(stored_agent, "", with_time=False)

    assert "The property" in prompt
    assert "Villa" in prompt
    assert "Jl. Pantai No. 1, Bali" in prompt
    assert "9" in prompt
    assert "Garden View" in prompt
    assert "Rp750.000 - Rp1.500.000 / night" in prompt
    assert "Free cancellation up to 24 hours before check-in." in prompt
    assert "Spa" in prompt and "Beach access" in prompt
    assert "Spa 09:00-20:00, Pool 07:00-21:00" in prompt
    assert "Available" in prompt  # parking
    assert "https://maps.google.com/?q=villa" in prompt
    assert "Booking.com: https://booking.com/x" in prompt


def test_empty_profile_adds_no_property_section(owner_client):
    _, agent = _profile_setup(owner_client)
    with TestingSession() as db:
        stored_agent = db.get(Agent, uuid.UUID(agent["id"]))
        prompt = build_system_prompt(stored_agent, "", with_time=False)
    assert "The property" not in prompt
