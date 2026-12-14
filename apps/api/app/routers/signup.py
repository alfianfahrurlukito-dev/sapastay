"""Self-service hotel sign-up (public).

This installation is one agency (the operator) serving many clients. A hotel
signing up here does not create a new agency — agency registration stays
closed after the first setup, as designed — it creates a new *client* (the
hotel) under the installation's agency, with its first portal person as
admin, enables that client's portal, signs the person in with a portal
session, and sends them to the portal Billing tab to subscribe or top up.

The person can then work the hotel's inbox; connecting the hotel's
WhatsApp number and agent knowledge remains an assisted onboarding step.
"""

import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import Agency, Client, LedgerEntry, PortalUser, new_uuid, now_utc
from ..ratelimit import login_rate_limit
from ..security import create_portal_token, hash_password
from ..slugs import unique_slug

logger = logging.getLogger(__name__)

router = APIRouter(tags=["signup"])


class HotelSignupRequest(BaseModel):
    business_name: str = Field(min_length=2, max_length=180)
    name: str = Field(default="", max_length=160)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


@router.post("/signup/hotel", dependencies=[Depends(login_rate_limit)])
def hotel_signup(payload: HotelSignupRequest, response: Response, db: Session = Depends(get_db)):
    """Create the hotel's client workspace and sign its admin in."""
    agency = db.scalar(select(Agency).order_by(Agency.created_at).limit(1))
    if agency is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Registration is not available yet")

    email = str(payload.email).lower()
    already = db.scalar(
        select(PortalUser.id)
        .join(Client, Client.id == PortalUser.client_id)
        .where(Client.agency_id == agency.id, PortalUser.email == email)
        .limit(1)
    )
    if already:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists. Sign in to your hotel portal instead.",
        )

    slug = unique_slug(db, Client, "portal_slug", payload.business_name)
    client = Client(
        id=new_uuid(),
        agency_id=agency.id,
        name=payload.business_name.strip(),
        portal_slug=slug,
        # Indonesian hotels are the target market; the agent tells the time
        # in the client's timezone on every reply.
        timezone="Asia/Jakarta",
        portal_enabled=True,
    )
    user = PortalUser(
        id=new_uuid(),
        client_id=client.id,
        email=email,
        name=payload.name.strip() or email,
        role="admin",
        password_hash=hash_password(payload.password),
    )
    # A self-service hotel starts on a free trial: the platform is usable for
    # a fixed number of days and comes with a small AI credit so the owner can
    # test real guest conversations before subscribing.
    settings = get_settings()
    trial_days = max(settings.billing_trial_days, 0)
    if trial_days:
        client.trial_ends_at = now_utc() + timedelta(days=trial_days)
        trial_credit = max(settings.billing_trial_credit_idr, 0)
        if trial_credit:
            client.ai_credit_balance_idr = trial_credit
            client.ai_credit_expires_at = client.trial_ends_at
            db.add(
                LedgerEntry(
                    id=new_uuid(),
                    agency_id=agency.id,
                    client_id=client.id,
                    kind="trial",
                    amount_idr=trial_credit,
                    tokens=0,
                    reference=f"trial:{client.id}",
                    note=f"Free trial credit ({trial_days} days)",
                )
            )
    db.add(client)
    db.add(user)
    db.commit()
    response.set_cookie(
        key="portal_access_token",
        value=create_portal_token(str(client.id), slug, str(user.id)),
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.access_token_minutes * 60,
        path="/",
    )
    logger.info("Hotel sign-up created client %s (%s)", client.id, slug)
    # When wildcard portal hosting is configured, send the new hotel to its
    # own subdomain; otherwise the path-based portal URL on this host.
    base_domain = settings.portal_wildcard_base_domain.strip().lower().lstrip(".")
    billing_path = f"/portal/{slug}/settings/billing"
    if base_domain:
        billing_path = f"https://{slug}.{base_domain}/settings/billing"
    return {
        "client_id": str(client.id),
        "portal_slug": slug,
        "billing_path": billing_path,
    }


@router.get("/signup/portal-by-email", dependencies=[Depends(login_rate_limit)])
def portal_by_email(email: str, db: Session = Depends(get_db)):
    """Find the enabled hotel portals an email belongs to, for the public
    portal finder on the landing page. Returns an empty list for unknown
    addresses (rate-limited like login, since it answers account hints)."""
    normalized = email.strip().lower()
    if "@" not in normalized:
        return {"portals": []}
    clients = db.execute(
        select(Client)
        .join(PortalUser, PortalUser.client_id == Client.id)
        .where(PortalUser.email == normalized, Client.portal_enabled.is_(True))
        .order_by(Client.name)
    ).scalars().all()
    return {
        "portals": [
            {"portal_slug": client.portal_slug, "client_name": client.name}
            for client in clients
        ]
    }
