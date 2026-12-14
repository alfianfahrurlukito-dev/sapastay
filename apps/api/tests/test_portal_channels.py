"""The portal's Channels tab: the business connects its own messaging channels.

Every route hands the work to the agency's own handler with an actor scoped to
this session's client, so these tests hold the two boundaries that shim adds:
the channels.manage permission on every route, and the client check that keeps
one portal from touching another client's channels in the same agency.
"""

import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.models import Agency, Client, SocialChannel, SocialOAuthState, User, now_utc
from app.routers import portal as portal_router
from app.security import encrypt_secret, hash_password
from tests.conftest import TestingSession


@pytest.fixture
def owner_client(client):
    """A signed-in agency owner, seeded directly (registration takes a Postgres
    table lock that SQLite cannot run)."""
    credentials = {"email": "owner@example.com", "password": "owner-password"}
    with TestingSession() as db:
        db.add(User(
            agency=Agency(name="Channels agency", slug="channels-agency"),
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
    """A business with an agent, an admin, a staff member and an open portal."""
    customer = _business(client, name)
    agent = client.post(
        "/api/agents",
        json={"client_id": customer["id"], "name": "Host", "instructions": "", "personality": "", "model": "", "is_active": True},
    ).json()
    _person(client, customer, f"admin@{tag}.co")   # the first person is the admin
    _person(client, customer, f"staff@{tag}.co")   # new people start as agents
    assert client.patch(f"/api/clients/{customer['id']}/portal", json={"portal_enabled": True}).status_code == 200
    return customer, agent


def _seed_social(client_id: str, agent_id: str, provider: str, external_id: str, label: str | None = None) -> str:
    """A connected account written straight to the table: connecting one for
    real would call the provider's API."""
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(client_id))
        channel = SocialChannel(
            agency_id=hotel.agency_id,
            client_id=hotel.id,
            agent_id=uuid.UUID(agent_id),
            provider=provider,
            external_account_id=external_id,
            status="connected",
            label=label,
        )
        db.add(channel)
        db.commit()
        return str(channel.id)


def test_admin_lists_and_adds_whatsapp_lines(owner_client: TestClient):
    customer, agent = _portal_setup(owner_client, "Channels Co", "channels")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "admin@channels.co")
    base = f"/api/portal/{slug}"

    assert owner_client.get(f"{base}/channels/whatsapp").json() == []
    added = owner_client.post(f"{base}/channels/whatsapp", json={"agent_id": agent["id"], "label": "Front desk"})
    assert added.status_code == 201, added.text

    lines = owner_client.get(f"{base}/channels/whatsapp").json()
    assert [row["label"] for row in lines] == ["Front desk"]
    single = owner_client.get(f"{base}/channels/whatsapp/{lines[0]['id']}")
    assert single.status_code == 200, single.text
    assert single.json()["label"] == "Front desk"
    renamed = owner_client.put(
        f"{base}/channels/whatsapp/{lines[0]['id']}",
        json={"agent_id": agent["id"], "label": "Reception"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["label"] == "Reception"


def test_the_webchat_is_created_and_updated_from_the_portal(owner_client: TestClient):
    customer, agent = _portal_setup(owner_client, "Widget Co", "widget")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "admin@widget.co")
    base = f"/api/portal/{slug}"

    assert owner_client.get(f"{base}/channels/webchat").status_code == 404
    created = owner_client.put(f"{base}/channels/webchat", json={"agent_id": agent["id"], "greeting": "Welcome!"})
    assert created.status_code == 200, created.text
    public_id = created.json()["public_id"]

    # Editing the widget keeps the public id the hotel's website embeds.
    updated = owner_client.put(f"{base}/channels/webchat", json={"agent_id": agent["id"], "greeting": "Hola!"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["public_id"] == public_id
    assert updated.json()["greeting"] == "Hola!"


def test_an_agent_may_not_manage_channels(owner_client: TestClient):
    customer, agent = _portal_setup(owner_client, "Staff Co", "staff")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "staff@staff.co")
    base = f"/api/portal/{slug}"

    # Reading is refused too: these answers carry webhook and verify tokens.
    for path in (
        "channels/whatsapp",
        "channels/whatsapp-cloud",
        "channels/telegram",
        "channels/instagram",
        "channels/messenger",
        "channels/webchat",
        "channels/social/config",
    ):
        assert owner_client.get(f"{base}/{path}").status_code == 403, path

    assert owner_client.post(f"{base}/channels/whatsapp", json={"agent_id": agent["id"]}).status_code == 403
    assert owner_client.put(f"{base}/channels/webchat", json={"agent_id": agent["id"]}).status_code == 403
    assert owner_client.post(f"{base}/channels/telegram", json={"agent_id": agent["id"], "token": "123"}).status_code == 403
    assert owner_client.patch(f"{base}/channels/telegram/{uuid.uuid4()}", json={"label": "x"}).status_code == 403
    assert owner_client.delete(f"{base}/channels/whatsapp/{uuid.uuid4()}").status_code == 403
    oauth = owner_client.post(
        f"{base}/channels/instagram/oauth/start",
        json={"client_id": customer["id"], "agent_id": agent["id"]},
    )
    assert oauth.status_code == 403


def test_a_channel_of_another_client_is_not_reachable(owner_client: TestClient):
    first, first_agent = _portal_setup(owner_client, "First Co", "first")
    second, second_agent = _portal_setup(owner_client, "Second Co", "second")
    # The agency connects a line and an account for the second client.
    created = owner_client.post(
        f"/api/whatsapp/clients/{second['id']}/channels",
        json={"agent_id": second_agent["id"], "label": "Other hotel"},
    )
    assert created.status_code == 201, created.text
    line = created.json()
    photo = _seed_social(second["id"], second_agent["id"], "instagram", "888")

    _sign_in(owner_client, first, "admin@first.co")
    base = f"/api/portal/{first['portal_slug']}"

    # The first portal names a channel it does not own: refused before the
    # agency handler runs, which only scopes by agency.
    assert owner_client.get(f"{base}/channels/whatsapp/{line['id']}").status_code == 404
    renamed = owner_client.put(
        f"{base}/channels/whatsapp/{line['id']}",
        json={"agent_id": first_agent["id"], "label": "Mine now"},
    )
    assert renamed.status_code == 404, renamed.text
    assert owner_client.post(f"{base}/channels/whatsapp/{line['id']}/disconnect").status_code == 404
    assert owner_client.delete(f"{base}/channels/whatsapp/{line['id']}").status_code == 404
    assert owner_client.patch(f"{base}/channels/instagram/{photo}", json={"label": "Mine now"}).status_code == 404
    assert owner_client.get(f"{base}/channels/instagram/{photo}/import-history").status_code == 404

    # The same portal's own channels still work.
    own = owner_client.post(f"{base}/channels/whatsapp", json={"agent_id": first_agent["id"], "label": "Mine"})
    assert own.status_code == 201, own.text


def test_unknown_kinds_and_actions_are_404(owner_client: TestClient):
    customer, agent = _portal_setup(owner_client, "Odd Co", "odd")
    _sign_in(owner_client, customer, "admin@odd.co")
    base = f"/api/portal/{customer['portal_slug']}"
    missing = uuid.uuid4()

    assert owner_client.get(f"{base}/channels/carrier-pigeon").status_code == 404
    assert owner_client.get(f"{base}/channels/carrier-pigeon/{missing}").status_code == 404
    assert owner_client.post(
        f"{base}/channels/carrier-pigeon/oauth/start",
        json={"client_id": customer["id"], "agent_id": agent["id"]},
    ).status_code == 404
    assert owner_client.get(f"{base}/channels/whatsapp/{missing}/import-history").status_code == 404
    assert owner_client.post(f"{base}/channels/whatsapp/{missing}/teleport").status_code == 404
    # Instagram accounts are closed from their own screen, not this route.
    assert owner_client.delete(f"{base}/channels/instagram/{missing}").status_code == 404


def test_telegram_and_social_accounts_are_listed_and_managed(owner_client: TestClient):
    customer, agent = _portal_setup(owner_client, "Social Co", "social")
    bot = _seed_social(customer["id"], agent["id"], "telegram", "777", label="Guest bot")
    photo = _seed_social(customer["id"], agent["id"], "instagram", "888")
    slug = customer["portal_slug"]
    _sign_in(owner_client, customer, "admin@social.co")
    base = f"/api/portal/{slug}"

    config = owner_client.get(f"{base}/channels/social/config")
    assert config.status_code == 200 and set(config.json()) == {"instagram", "messenger"}

    bots = owner_client.get(f"{base}/channels/telegram").json()
    assert [row["label"] for row in bots] == ["Guest bot"]
    renamed = owner_client.patch(f"{base}/channels/telegram/{bot}", json={"label": "Front desk"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["label"] == "Front desk"

    photos = owner_client.get(f"{base}/channels/instagram").json()
    assert [row["id"] for row in photos] == [photo]
    assert owner_client.get(f"{base}/channels/messenger").json() == []

    # No import was ever asked for this account; the handler says so.
    assert owner_client.get(f"{base}/channels/instagram/{photo}/import-history").status_code == 404

    # Disconnecting goes through the agency handler and drops the row.
    done = owner_client.post(f"{base}/channels/telegram/{bot}/disconnect")
    assert done.status_code == 200, done.text
    assert owner_client.get(f"{base}/channels/telegram").json() == []


def test_the_oauth_flow_is_bound_to_this_portal(owner_client: TestClient, monkeypatch):
    customer, agent = _portal_setup(owner_client, "OAuth Co", "oauth")
    other = _business(owner_client, "Elsewhere Co")
    slug = customer["portal_slug"]
    seen = {}

    def fake_start(provider, payload, db=None, user=None):
        seen.update(
            provider=provider,
            client_id=str(payload.client_id),
            agent_id=str(payload.agent_id),
            next_path=payload.next_path,
        )
        return {"authorization_url": "https://example.test/authorize"}

    monkeypatch.setattr(portal_router.social_routes, "start_oauth", fake_start)
    _sign_in(owner_client, customer, "admin@oauth.co")
    base = f"/api/portal/{slug}"

    # Whatever the page sent, the flow starts for this portal's client and
    # comes back to this portal's channels tab.
    sent = owner_client.post(f"{base}/channels/instagram/oauth/start", json={
        "client_id": str(uuid.uuid4()),
        "agent_id": agent["id"],
        "next_path": "/clients/elsewhere/channels/instagram",
    })
    assert sent.status_code == 200, sent.text
    assert seen == {
        "provider": "instagram",
        "client_id": customer["id"],
        "agent_id": agent["id"],
        "next_path": f"/portal/{slug}/settings/channels",
    }
    assert sent.json() == {"authorization_url": "https://example.test/authorize"}

    # A setup issued for another client cannot be completed from this portal.
    foreign = "b" * 64
    _seed_state(customer, other["id"], agent["id"], foreign, owner_client, base)
    refused = owner_client.post(f"{base}/channels/instagram/oauth/complete", json={"setup_id": foreign, "external_account_id": "123"})
    assert refused.status_code == 404, refused.text

    # This portal's own setup passes the client check and reaches the agency
    # handler, which then rejects it for not being a pending authorization.
    mine = "c" * 64
    _seed_state(customer, customer["id"], agent["id"], mine, owner_client, base)
    rejected = owner_client.post(f"{base}/channels/instagram/oauth/complete", json={"setup_id": mine, "external_account_id": "123"})
    assert rejected.status_code == 400, rejected.text
    assert "Start the connection again" in rejected.json()["detail"]


def _seed_state(customer: dict, client_id: str, agent_id: str, setup_id: str, owner_client: TestClient, base: str) -> None:
    """A not-yet-used authorization state, as the provider's return would leave
    one: bound to the person signed in, so only the handler's own checks left."""
    me = owner_client.get(f"{base}/me").json()
    with TestingSession() as db:
        hotel = db.get(Client, uuid.UUID(customer["id"]))
        db.add(SocialOAuthState(
            id=setup_id,
            agency_id=hotel.agency_id,
            user_id=uuid.UUID(me["user_id"]),
            client_id=uuid.UUID(client_id),
            agent_id=uuid.UUID(agent_id),
            provider="instagram",
            redirect_uri="https://example.test/cb",
            next_url="/portal/x/settings/channels",
            encrypted_payload=encrypt_secret(json.dumps({"phase": "completed"})),
            expires_at=now_utc() + timedelta(minutes=5),
        ))
        db.commit()
