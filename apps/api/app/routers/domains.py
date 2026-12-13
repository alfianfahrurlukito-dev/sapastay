from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import Client


# Public, unauthenticated: consumed by the gateway's on-demand TLS "ask" hook
# and by the frontend middleware that maps a custom host to its portal.
public_router = APIRouter(prefix="/public", tags=["Public"])

# Subdomains of the wildcard base that are infrastructure, never a portal
# slug, even if a client were somehow named after one of them.
RESERVED_SUBDOMAINS = {"www", "app", "api", "mail", "portal", "signup", "login"}


@public_router.get("/portal-domain")
def resolve_portal_domain(domain: str, db: Session = Depends(get_db)):
    host = domain.strip().lower()
    client = db.scalar(
        select(Client).where(
            Client.portal_domain == host,
            Client.portal_domain_verified.is_(True),
            Client.portal_enabled.is_(True),
        )
    )
    if not client:
        client = _wildcard_portal_client(db, host)
    if not client:
        # Non-2xx tells Caddy not to issue a certificate for this host.
        raise HTTPException(status_code=404, detail="Unknown domain")
    return {"portal_slug": client.portal_slug}


def _wildcard_portal_client(db, host: str):
    """The portal whose slug is the host's first label under the configured
    wildcard base domain (``<slug>.sapastay.ai.id``), when enabled."""
    base = get_settings().portal_wildcard_base_domain.strip().lower().lstrip(".")
    if not base or not host.endswith(f".{base}"):
        return None
    slug = host[: -(len(base) + 1)]
    if not slug or "." in slug or slug in RESERVED_SUBDOMAINS:
        return None
    return db.scalar(
        select(Client).where(
            Client.portal_slug == slug,
            Client.portal_enabled.is_(True),
        )
    )
