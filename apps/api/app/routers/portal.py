import asyncio
import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

import csv
import io
import re

from fastapi import APIRouter, Cookie, Depends, Header, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import Interval, and_, case, exists, func, literal, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload
from starlette.concurrency import run_in_threadpool

from pydantic import BaseModel, Field
from types import SimpleNamespace

from ..config import get_settings
from ..database import get_db, new_session
from ..models import Agency, Agent, AgentMediaAsset, AgentQA, CannedResponse, Client, Contact, ContactTag, ContactTagLink, Conversation, KnowledgeDocument, LedgerEntry, Message, PortalUser, PushDevice, SocialChannel, SocialOAuthState, Team, UsageRecord, WhatsAppChannel, WhatsAppCloudChannel, WidgetChannel, now_utc
from ..portal_permissions import AGENTS_MANAGE, BILLING_MANAGE, CANNED_MANAGE, CHANNELS_MANAGE, CONTACTS_MANAGE, INBOX_DELETE, PROFILE_MANAGE, REPORTS_VIEW, TAGS_MANAGE, TEAMS_MANAGE, TEMPLATES_MANAGE, has_permission, permissions_for
from ..ratelimit import login_rate_limit, public_asset_rate_limit
from ..services.report_conversations import AD_FIELDS, ConversationListFilters, export_csv, facets, list_conversations
from ..services import webpush
from ..services import poketo
from ..services.billing import billing_configured, create_invoice, effective_ai_credit, prepaid_terms, resolve_billing_tier, resolve_prepaid_months, subscription_price_idr, trial_active, trial_days_left, ai_access
from ..schemas import ConversationFacets, ConversationReportPage
from ..schemas import PortalAiUsageDay, PortalAiUsageEntry, PortalAiUsageModel, PortalAiUsageOut, PortalDashboardChannel, PortalDashboardMetric, PortalDashboardOut, PortalDashboardRecent
from ..schemas import (
    ContactBlockOptions,
    ContactBlockUpdate,
    BulkResult,
    ConversationArchiveUpdate,
    ConversationSelection,
    AgentSummary,
    PortalAgentCreate,
    PortalAgentOut,
    PortalAgentUpdate,
    DocumentOut,
    MediaAssetOut,
    MediaAssetUpdate,
    QAPairCreate,
    QAPairOut,
    CannedResponseCreate,
    CannedResponseOut,
    CannedResponseUpdate,
    ContactCreate,
    ContactImportError,
    ContactImportResult,
    ContactTagCreate,
    ContactFieldOut,
    ContactTagOut,
    ContactTagUpdate,
    ContactTagsSet,
    ContactMergeRequest,
    ContactOut,
    ContactUpdate,
    ConversationStart,
    PortalChannelOut,
    PortalReport,
    ReportAgentRow,
    ReportChannelRow,
    ReportDay,
    TemplateCreate,
    TemplateOut,
    TemplateSampleOut,
    TemplateSend,
    ConversationDetail,
    ConversationSummaryOut,
    ConversationSummaryRequest,
    ConversationAssignmentUpdate,
    ConversationModeUpdate,
    ConversationStatusUpdate,
    ConversationOut,
    PortalInboxMine,
    PortalInboxOut,
    PortalInboxSummary,
    PortalLoginRequest,
    PortalMemberOut,
    PortalPublicOut,
    PortalSessionOut,
    PortalAvailabilityUpdate,
    PortalHotelProfile,
    ReactionRequest,
    SendMessageRequest,
    WhatsAppChannelOut,
    WhatsAppChannelUpdate,
    WidgetChannelOut,
    WidgetChannelUpdate,
    ConversationTeamUpdate,
    TeamOut,
    TeamUpsert,
)
from ..security import create_portal_token, decode_portal_token, verify_password
from ..services import channel_accounts
from ..services.sapa_tiers import model_for_tier, tier_for_model
from ..services.capture import field_definitions
from ..services.contact_blocks import hard_block_unavailable, lift_hard_block, place_hard_block
from ..services.contacts import display_name, merge_contacts, normalize_phone, rename_conversations
from ..services.tags import create_tag, delete_tag, get_tag, list_tags, rename_tag, tag_count, tag_out
from ..services.teams import TEAM_CHANNELS, create_team, delete_team, get_team, list_teams, members_out, team_out, update_team
from ..services.whatsapp_templates import (
    create_template,
    delete_template,
    list_templates,
    message_buttons,
    read_sample,
    rendered_text,
    send_components,
    send_template,
    template_credentials,
    upload_sample,
    with_reply_buttons,
    validate_template_name,
    window_is_open,
    window_open_until,
)
from ..services import reply_window
from ..services.conversation_state import record_activity
from ..services.conversation_state import ConversationClosed, assign, ensure_open, note_reply, set_archived, set_mode, set_status, set_team
from ..services.routing import route_conversation
from ..services.summary import SummaryUnavailable, summarize, summary_out
from ..services.notifications import notify_assigned
from ..services.attachments import attachment_response, conversation_attachment, logo_response
from ..services.operator_media import store_operator_media_reply
from ..services.whatsapp import bridge_command, deliver_reaction, resolve_quote, send_channel_message, signal_channel_read
from ..services.social_policy import SOCIAL_PROVIDERS
from ..services import social_connections
from ..schemas_social import SocialChannelOut, SocialChannelRename, SocialChannelUpdate, SocialOAuthComplete, SocialOAuthStart, TelegramChannelCreate, TelegramChannelOut, TelegramChannelUpdate
from ..schemas_whatsapp_cloud import WhatsAppCloudChannelOut, WhatsAppCloudChannelUpdate
from . import social as social_routes
from . import telegram as telegram_routes
from . import webchat as webchat_routes
from . import whatsapp as whatsapp_routes
from . import whatsapp_cloud as whatsapp_cloud_routes


# Playground conversations are rehearsals by the agency: stored, but never
# shown to the client's team nor counted in its reports.
PLAYGROUND = "playground"

router = APIRouter(prefix="/portal", tags=["Client portal"])
logger = logging.getLogger(__name__)


def _public_client(db: Session, slug: str) -> Client:
    client = db.scalar(
        select(Client).where(Client.portal_slug == slug, Client.portal_enabled.is_(True), Client.is_active.is_(True))
    )
    if not client:
        raise HTTPException(status_code=404, detail="Portal not found or disabled")
    return client


def _portal_client(
    slug: str,
    portal_access_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Client:
    # The browser portal carries the session in an httpOnly cookie. Native
    # clients cannot rely on cookie persistence across restarts, so the same
    # token is also accepted as a bearer credential.
    token = portal_access_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Sign in to the portal")
    payload = decode_portal_token(token)
    if not payload or payload.get("portal_slug") != slug:
        raise HTTPException(status_code=401, detail="The portal session expired")
    try:
        client_id = uuid.UUID(payload["sub"])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=401, detail="Invalid portal session") from exc
    client = db.scalar(select(Client).where(Client.id == client_id, Client.portal_slug == slug, Client.portal_enabled.is_(True)))
    if not client:
        raise HTTPException(status_code=401, detail="The portal is no longer available")
    # A named session must stay tied to an active member of this portal.
    # Removing a member cannot turn their token into an anonymous legacy one.
    if payload.get("pu"):
        try:
            user = db.get(PortalUser, uuid.UUID(payload["pu"]))
        except (ValueError, TypeError):
            user = None
        if not user or not user.is_active or user.client_id != client.id:
            raise HTTPException(status_code=401, detail="This account is no longer active")
    return client


def _portal_user(
    portal_access_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> PortalUser | None:
    """The person behind the session, when the token names one.

    Sessions issued before portal users existed carry no person, and those keep
    working for reading. Anything that needs to know who acted should depend on
    this and treat None as "the business itself".
    """
    token = portal_access_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    payload = decode_portal_token(token) if token else None
    raw_user = (payload or {}).get("pu")
    if not raw_user:
        return None
    try:
        user = db.get(PortalUser, uuid.UUID(raw_user))
    except (ValueError, TypeError):
        return None
    if not user or not user.is_active:
        return None
    # A cheap heartbeat: the portal polls every few seconds, so last_seen_at
    # tracks real presence with one write a minute at most.
    now = now_utc()
    if user.last_seen_at is None or (now - user.last_seen_at).total_seconds() > 60:
        user.last_seen_at = now
        db.commit()
    return user


def require_permission(key: str):
    """Route dependency: the person behind the session must hold ``key``.

    Sessions with no person behind them hold nothing, so a legacy token can
    still read but never manage. The check is by permission, not by role;
    see app.portal_permissions.
    """

    def dependency(user: PortalUser | None = Depends(_portal_user)) -> None:
        if not user or not has_permission(user.role, key):
            raise HTTPException(status_code=403, detail="Your role cannot do this")

    return dependency


def _sender_name(
    slug: str,
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
) -> str:
    """Who to sign a reply as.

    Now that a portal can have several people, a reply should carry the name of
    the one who wrote it rather than the business's. Two cases fall back to the
    business: a session issued before portal users existed, and a person with no
    name set - their e-mail is a login, and this name is shown to the customer.
    """
    if user and user.name.strip():
        return user.name.strip()
    client = db.scalar(select(Client).where(Client.portal_slug == slug))
    return client.name if client else "Support"


def _last_inbound_at(conversation: Conversation):
    stamps = [m.created_at for m in conversation.messages if m.kind == "message" and m.sender_type == "visitor"]
    return max(stamps) if stamps else None


def _window_fields(conversation: Conversation, last_inbound_at) -> dict:
    if conversation.channel in SOCIAL_PROVIDERS:
        from ..services.social_policy import window_fields
        return window_fields(conversation)
    if conversation.channel != "whatsapp_cloud":
        return {"reply_window_until": None, "reply_window_open": True}
    return {"reply_window_until": window_open_until(last_inbound_at), "reply_window_open": window_is_open(last_inbound_at)}


def _present(conversation: Conversation) -> ConversationDetail:
    assignee = conversation.assignee
    return ConversationDetail.model_validate(conversation).model_copy(
        update={
            "assignee_name": (assignee.name.strip() or assignee.email) if assignee else None,
            "team_name": conversation.team.name if conversation.team else None,
            "contact_email": (conversation.contact.email or None) if conversation.contact else None,
            **_window_fields(conversation, _last_inbound_at(conversation)),
        }
    )


def _detail(db: Session, client: Client, conversation_id: uuid.UUID) -> Conversation:
    conversation = db.scalar(
        select(Conversation)
        .options(selectinload(Conversation.messages).selectinload(Message.attachments), joinedload(Conversation.agent), joinedload(Conversation.assignee))
        .execution_options(populate_existing=True)
        .where(Conversation.id == conversation_id, Conversation.client_id == client.id)
    )
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


@router.get("/{slug}", response_model=PortalPublicOut)
def public_portal(slug: str, db: Session = Depends(get_db)):
    client = _public_client(db, slug)
    agency = db.get(Agency, client.agency_id)
    return {
        "client_name": client.name,
        "portal_title": client.portal_title or f"{client.name} Inbox",
        "portal_slug": client.portal_slug,
        "agency_name": agency.name,
        "agency_brand_color": agency.brand_color,
        # Login page uses the agency logo; the client's own space (inbox) uses
        # the client logo when set.
        "agency_logo_url": f"/api/portal/{slug}/logo" if agency.logo_data else None,
        "client_logo_url": f"/api/portal/{slug}/client-logo" if client.logo_mime else None,
    }


@router.get("/{slug}/logo", dependencies=[Depends(public_asset_rate_limit)])
def public_logo(slug: str, db: Session = Depends(get_db)):
    client = _public_client(db, slug)
    agency = db.get(Agency, client.agency_id)
    if not agency.logo_data or not agency.logo_mime:
        raise HTTPException(status_code=404, detail="Logo not found")
    return logo_response(agency.logo_data, agency.logo_mime)


@router.get("/{slug}/client-logo", dependencies=[Depends(public_asset_rate_limit)])
def public_client_logo(slug: str, db: Session = Depends(get_db)):
    client = _public_client(db, slug)
    if not client.logo_data or not client.logo_mime:
        raise HTTPException(status_code=404, detail="Logo not found")
    return logo_response(client.logo_data, client.logo_mime)


@router.post("/{slug}/login", response_model=PortalSessionOut, dependencies=[Depends(login_rate_limit)])
def portal_login(slug: str, payload: PortalLoginRequest, response: Response, db: Session = Depends(get_db)):
    client = _public_client(db, slug)
    email = payload.email.lower()
    portal_user = db.scalar(
        select(PortalUser).where(
            PortalUser.client_id == client.id,
            PortalUser.email == email,
            PortalUser.is_active.is_(True),
        )
    )
    if not portal_user or not verify_password(payload.password, portal_user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    settings = get_settings()
    response.set_cookie(
        key="portal_access_token",
        value=create_portal_token(
            str(client.id), client.portal_slug, str(portal_user.id) if portal_user else None
        ),
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.access_token_minutes * 60,
        path="/",
    )
    agency = db.get(Agency, client.agency_id)
    return {
        "client_id": client.id,
        "client_name": client.name,
        "portal_slug": client.portal_slug,
        "agency_name": agency.name,
        "user_id": portal_user.id,
        "user_name": portal_user.name.strip() or portal_user.email,
        "user_email": portal_user.email,
        "role": portal_user.role,
        "permissions": sorted(permissions_for(portal_user.role)),
    }


@router.post("/{slug}/logout", status_code=status.HTTP_204_NO_CONTENT)
def portal_logout(response: Response):
    response.delete_cookie("portal_access_token", path="/")


@router.get("/{slug}/me", response_model=PortalSessionOut)
def portal_me(
    slug: str,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    agency = db.get(Agency, client.agency_id)
    return {
        "client_id": client.id,
        "client_name": client.name,
        "portal_slug": client.portal_slug,
        "agency_name": agency.name,
        "user_id": user.id if user else None,
        "user_name": (user.name.strip() or user.email) if user else None,
        "user_email": user.email if user else None,
        "role": user.role if user else None,
        "permissions": sorted(permissions_for(user.role)) if user else [],
    }


class PortalInvoiceCreate(BaseModel):
    """A self-service payment from the portal's Billing tab."""

    kind: Literal["topup", "subscription", "pms_setup"] = "topup"
    tier: Literal["essential", "complete"] | None = None
    months: int = 1
    amount_idr: int | None = None


@router.get("/{slug}/billing", dependencies=[Depends(require_permission(BILLING_MANAGE))])
def portal_billing(
    slug: str,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """The business's balances and plan prices, for the portal Billing tab.
    Admin only: agents work the inbox and never see money."""
    settings = get_settings()
    ai_credit, ai_credit_expires_at = effective_ai_credit(client)
    entries = db.execute(
        select(LedgerEntry)
        .where(LedgerEntry.client_id == client.id, LedgerEntry.agency_id == client.agency_id)
        .order_by(LedgerEntry.created_at.desc())
        .limit(20)
    ).scalars().all()
    return {
        "billing_configured": billing_configured(),
        "billing_tier": resolve_billing_tier(client.billing_tier),
        "wallet_balance_idr": float(client.wallet_balance_idr or 0),
        "ai_credit_balance_idr": float(ai_credit or 0),
        "ai_credit_expires_at": ai_credit_expires_at,
        "subscription_expires_at": client.subscription_expires_at,
        "trial_ends_at": client.trial_ends_at,
        "trial_active": trial_active(client),
        "trial_days_left": trial_days_left(client),
        "ai_paused": not ai_access(client)[0],
        "ai_pause_reason": ai_access(client)[1],
        "pms_setup_paid_at": client.pms_setup_paid_at,
        "plans": {
            "essential": {
                "price_idr": settings.billing_essential_price_idr,
                "credit_idr": settings.billing_essential_credit_idr,
                "months": settings.billing_subscription_months,
            },
            "complete": {
                "price_idr": settings.billing_subscription_price_idr,
                "credit_idr": settings.billing_complete_credit_idr,
                "months": settings.billing_subscription_months,
            },
            "pms_setup": {
                "price_idr": settings.billing_pms_setup_price_idr,
                "paid": client.pms_setup_paid_at is not None,
            },
            "topup_min_idr": poketo.MIN_INVOICE_IDR,
            "prepaid_terms": prepaid_terms(settings),
        },
        "recent_entries": [
            {
                "kind": entry.kind,
                "amount_idr": float(entry.amount_idr or 0),
                "tokens": entry.tokens,
                "note": entry.note,
                "created_at": entry.created_at,
            }
            for entry in entries
        ],
    }


@router.post("/{slug}/billing/invoices", dependencies=[Depends(require_permission(BILLING_MANAGE))])
def portal_create_billing_invoice(
    slug: str,
    payload: PortalInvoiceCreate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Start a self-service payment; the signed Poketo webhook is
    what credits the balance, never this response."""
    if not billing_configured():
        raise HTTPException(status_code=503, detail="Billing is not configured on this deployment")
    settings = get_settings()
    tier = resolve_billing_tier(payload.tier, client.billing_tier)
    months = resolve_prepaid_months(settings, payload.months) if payload.kind == "subscription" else 1
    amount = payload.amount_idr
    if amount is None and payload.kind == "subscription":
        amount = subscription_price_idr(settings, tier, months)
    if amount is None and payload.kind == "pms_setup":
        amount = settings.billing_pms_setup_price_idr
    if amount is None or amount < poketo.MIN_INVOICE_IDR:
        raise HTTPException(
            status_code=422,
            detail=f"amount_idr must be at least Rp{poketo.MIN_INVOICE_IDR:,}",
        )
    try:
        invoice = create_invoice(
            db,
            client=client,
            kind=payload.kind,
            amount_idr=amount,
            tier=tier,
            months=months,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "payment_url": invoice.get("redirect_url") or invoice.get("paymentUrl") or invoice.get("payment_url"),
        "order_id": invoice.get("order_id"),
        "amount_idr": amount,
        "kind": payload.kind,
    }


@router.get("/{slug}/profile", dependencies=[Depends(require_permission(PROFILE_MANAGE))])
def portal_profile(
    slug: str,
    client: Client = Depends(_portal_client),
):
    """The hotel's profile data for the agent's system prompt."""
    return {
        "name": client.name,
        "property_type": client.property_type,
        "address": client.address,
        "description": client.description,
        "check_in_time": client.check_in_time,
        "check_out_time": client.check_out_time,
        "room_count": client.room_count,
        "room_category": client.room_category,
        "price_range": client.price_range,
        "cancellation_policy": client.cancellation_policy,
        "facilities": client.facilities,
        "facility_hours": client.facility_hours,
        "has_parking": client.has_parking,
        "google_maps_url": client.google_maps_url,
        "ota_links": client.ota_links,
    }


@router.post("/{slug}/profile", dependencies=[Depends(require_permission(PROFILE_MANAGE))])
def portal_update_profile(
    slug: str,
    payload: PortalHotelProfile,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Save the hotel profile the agent reads. Only the fields sent change."""
    values = payload.model_dump(exclude_unset=True)
    for key, value in values.items():
        setattr(client, key, value)
    db.commit()
    return {"ok": True}


@router.get("/{slug}/members", response_model=list[PortalMemberOut])
def portal_members(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    """The people a conversation can be handed to."""
    return members_out(db, client)


@router.get("/{slug}/teams", response_model=list[TeamOut])
def portal_teams(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    return [team_out(db, team) for team in list_teams(db, client)]


@router.post("/{slug}/teams", response_model=TeamOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_permission(TEAMS_MANAGE))])
def portal_create_team(
    slug: str, payload: TeamUpsert, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    return team_out(db, create_team(db, client, payload))


@router.patch("/{slug}/teams/{team_id}", response_model=TeamOut, dependencies=[Depends(require_permission(TEAMS_MANAGE))])
def portal_update_team(
    slug: str,
    team_id: uuid.UUID,
    payload: TeamUpsert,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    return team_out(db, update_team(db, client, team_id, payload))


@router.delete("/{slug}/teams/{team_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_permission(TEAMS_MANAGE))])
def portal_delete_team(
    slug: str, team_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    delete_team(db, client, team_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{slug}/me", response_model=PortalMemberOut)
def portal_update_availability(
    slug: str,
    payload: PortalAvailabilityUpdate,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    if not user or user.client_id != client.id:
        raise HTTPException(status_code=401, detail="Sign in with your own user to change availability")
    user.availability = payload.availability
    db.commit()
    return {
        "id": user.id,
        "name": user.name.strip() or user.email,
        "email": user.email,
        "availability": user.availability,
    }


# --- Web push: the browser subscribes, the server remembers where to reach it. ---


class WebPushConfigOut(BaseModel):
    enabled: bool
    # The VAPID public key the browser subscribes with; empty when off.
    public_key: str = ""


class WebPushSubscriptionIn(BaseModel):
    # PushSubscription.toJSON(), as the browser gives it.
    endpoint: str = Field(min_length=12, max_length=2000)
    keys: dict[str, str]


class WebPushSubscriptionOut(BaseModel):
    registered: bool


class WebPushForget(BaseModel):
    endpoint: str = Field(min_length=12, max_length=2000)


@router.get("/{slug}/push", response_model=WebPushConfigOut)
def portal_push_config(slug: str, client: Client = Depends(_portal_client)):
    """Whether this server notifies browsers, and the key to subscribe with."""
    return WebPushConfigOut(enabled=webpush.enabled(), public_key=webpush.public_key())


@router.post("/{slug}/push/subscriptions", response_model=WebPushSubscriptionOut)
def portal_push_subscribe(
    slug: str,
    payload: WebPushSubscriptionIn,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    """Register this browser for the person signed in.

    Keyed on the subscription, so the same browser registering again (every
    portal load does, cheaply) moves the row to whoever is signed in now rather
    than leaving a subscription that rings for the previous person.
    """
    if not user or user.client_id != client.id:
        raise HTTPException(status_code=401, detail="Sign in with your own user to receive notifications")
    try:
        subscription = webpush.Subscription.parse({"endpoint": payload.endpoint, "keys": payload.keys})
    except webpush.WebPushError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    token = subscription.token()
    device = db.scalar(select(PushDevice).where(PushDevice.token == token))
    if device:
        device.client_id = client.id
        device.portal_user_id = user.id
        device.provider = webpush.PROVIDER
        device.platform = webpush.PLATFORM
        device.last_seen_at = now_utc()
    else:
        db.add(PushDevice(client_id=client.id, portal_user_id=user.id, token=token, provider=webpush.PROVIDER, platform=webpush.PLATFORM))
    db.commit()
    return WebPushSubscriptionOut(registered=webpush.enabled())


@router.delete("/{slug}/push/subscriptions", status_code=status.HTTP_204_NO_CONTENT)
def portal_push_unsubscribe(
    slug: str,
    payload: WebPushForget,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    """Stop notifying this browser: the person switched it off or signed out."""
    if not user or user.client_id != client.id:
        raise HTTPException(status_code=401, detail="Sign in with your own user to change notifications")
    rows = db.scalars(
        select(PushDevice).where(PushDevice.client_id == client.id, PushDevice.provider == webpush.PROVIDER)
    ).all()
    for row in rows:
        try:
            if webpush.Subscription.parse(row.token).endpoint == payload.endpoint:
                db.delete(row)
        except webpush.WebPushError:
            db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{slug}/agents", response_model=list[AgentSummary])
def portal_agents(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    return db.scalars(select(Agent).where(Agent.client_id == client.id, Agent.deleted_at.is_(None)).order_by(Agent.name)).all()


# --- Agent setup from the portal ---------------------------------------------
# The business sets up its own agents here (how they speak, what they know).
# The model, provider and kind are never taken from the portal payload: they
# stay the agency's, exactly as a newly created agent has them. The hotel
# profile feeds every agent through build_system_prompt, so what the client
# wrote in the Profile tab is what the agent answers from.

PORTAL_AGENT_PROMPT_LANGUAGE = "en"


def _portal_agent(db: Session, client: Client, agent_id: uuid.UUID) -> Agent:
    """One of this portal's agents, or 404. Never another client's agent."""
    agent = db.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.client_id == client.id,
            Agent.deleted_at.is_(None),
        )
    )
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.post("/{slug}/agents", response_model=PortalAgentOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_create_agent(
    slug: str,
    payload: PortalAgentCreate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    data = payload.model_dump()
    # Remove sapa_tier; inject the agency's global model for chat agents.
    # Portal agents cannot choose model/provider/tier — the agency superadmin
    # chooses one global model via Agency.ai_model.
    tier_key = data.pop("sapa_tier", None)
    if not data.get("model", "").strip():
        # No model provided: inject the agency's global model.
        global_model = db.execute(
            select(Agency.ai_model).where(Agency.id == client.agency_id)
        ).scalar_one_or_none() or "deepseek/deepseek-v4.1-flash"
        data["model"] = global_model
    else:
        # Model explicitly provided (e.g. from tier lookup); keep it as-is
        # but ensure it's retained even if empty string falls through.
        data["model"] = data.get("model", "")
    agent = Agent(
        agency_id=client.agency_id,
        client_id=client.id,
        model=data.get("model", ""),
        prompt_language=PORTAL_AGENT_PROMPT_LANGUAGE,
        **data,
    )
    db.add(agent)
    db.commit()
    db.refresh(agent)
    return agent


@router.get("/{slug}/agents/{agent_id}", response_model=PortalAgentOut, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_get_agent(
    slug: str,
    agent_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    return _portal_agent(db, client, agent_id)


@router.patch("/{slug}/agents/{agent_id}", response_model=PortalAgentOut, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_update_agent(
    slug: str,
    agent_id: uuid.UUID,
    payload: PortalAgentUpdate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    values = payload.model_dump(exclude_unset=True)
    # Remove sapa_tier; inject the agency's global model for chat agents.
    # Portal agents cannot choose model/provider/tier — the agency superadmin
    # chooses one global model via Agency.ai_model.
    tier_key = values.pop("sapa_tier", None)
    if not values.get("model", "").strip():
        # No model override: inject the agency's global model for chat agents.
        # Voice agents keep their per-agent model (already set).
        if agent.kind != "voice":
            global_model = db.execute(
                select(Agency.ai_model).where(Agency.id == client.agency_id)
            ).scalar_one_or_none() or "deepseek/deepseek-v4.1-flash"
            values["model"] = global_model
        # else: voice agent model stays as-is
    for key, value in values.items():
        setattr(agent, key, value)
    db.commit()
    db.refresh(agent)
    return agent


def _document_out(doc: KnowledgeDocument) -> dict:
    chunks = doc.chunks or []
    return {
        "id": doc.id,
        "filename": doc.filename,
        "status": doc.status,
        "error_message": doc.error_message,
        "created_at": doc.created_at,
        "character_count": len(doc.extracted_text or ""),
        "indexed_model": chunks[0].embedding_model if chunks else None,
        "chunk_count": len(chunks),
    }


def _portal_document(db: Session, agent: Agent, document_id: uuid.UUID) -> KnowledgeDocument:
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.agent_id == agent.id,
        )
    )
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


@router.get("/{slug}/agents/{agent_id}/documents", response_model=list[DocumentOut], dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_list_documents(
    slug: str,
    agent_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    docs = db.scalars(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.agent_id == agent.id)
        .order_by(KnowledgeDocument.created_at.desc())
    ).all()
    return [_document_out(doc) for doc in docs]


@router.post("/{slug}/agents/{agent_id}/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
async def portal_upload_document(
    slug: str,
    agent_id: uuid.UUID,
    file: UploadFile = File(...),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    from io import BytesIO
    from pathlib import Path

    from pypdf import PdfReader

    from ..services.knowledge import embed_document_chunks

    agent = _portal_agent(db, client, agent_id)
    original_name = file.filename or "document.pdf"
    if file.content_type != "application/pdf" and not original_name.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed")
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="The PDF exceeds the 20 MB limit")

    safe_name = re.sub(r"[^\w. -]", "_", Path(original_name).name)[:220] or "document.pdf"
    document = KnowledgeDocument(agent_id=agent.id, filename=safe_name, file_data=data, status="processed")
    try:
        reader = PdfReader(BytesIO(data))
        document.extracted_text = "\n\n".join((page.extract_text() or "").strip() for page in reader.pages).strip()
        if not document.extracted_text:
            document.status = "error"
            document.error_message = "No extractable text was found in the PDF. It may be a scanned document."
    except Exception:
        document.status = "error"
        document.error_message = "The PDF could not be processed. Check that the file is not damaged or protected."
    db.add(document)
    db.commit()
    db.refresh(document)
    if document.status == "processed":
        try:
            await embed_document_chunks(db, agent, document)
        except Exception:
            db.rollback()
    return _document_out(document)


@router.delete("/{slug}/agents/{agent_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_delete_document(
    slug: str,
    agent_id: uuid.UUID,
    document_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    db.delete(_portal_document(db, agent, document_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _portal_media(db: Session, agent: Agent, asset_id: uuid.UUID) -> AgentMediaAsset:
    asset = db.scalar(select(AgentMediaAsset).where(AgentMediaAsset.id == asset_id, AgentMediaAsset.agent_id == agent.id))
    if not asset:
        raise HTTPException(status_code=404, detail="File not found")
    return asset


@router.get("/{slug}/agents/{agent_id}/media", response_model=list[MediaAssetOut], dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_list_media(
    slug: str,
    agent_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    return db.scalars(
        select(AgentMediaAsset).where(AgentMediaAsset.agent_id == agent.id).order_by(AgentMediaAsset.created_at)
    ).all()


@router.post("/{slug}/agents/{agent_id}/media", response_model=MediaAssetOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
async def portal_upload_media(
    slug: str,
    agent_id: uuid.UUID,
    file: UploadFile = File(...),
    name: str = Form(...),
    description: str = Form(""),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    from ..services.media_library import (
        MAX_DESCRIPTION_CHARS,
        MAX_FILE_UPLOAD_BYTES,
        MAX_MEDIA_ASSETS,
        MAX_NAME_CHARS,
        MediaValidationError,
        guess_mime,
        normalize_upload,
        upload_limit,
    )

    agent = _portal_agent(db, client, agent_id)
    count = db.scalar(select(func.count()).select_from(AgentMediaAsset).where(AgentMediaAsset.agent_id == agent.id)) or 0
    if count >= MAX_MEDIA_ASSETS:
        raise HTTPException(status_code=409, detail=f"This agent already has {MAX_MEDIA_ASSETS} files, the maximum. Remove one first.")
    clean_name = " ".join(name.split())
    if not clean_name:
        raise HTTPException(status_code=422, detail="Give the file a name")
    if len(clean_name) > MAX_NAME_CHARS:
        raise HTTPException(status_code=422, detail=f"The name can have at most {MAX_NAME_CHARS} characters")
    clash = db.scalar(
        select(AgentMediaAsset.id).where(
            AgentMediaAsset.agent_id == agent.id, func.lower(AgentMediaAsset.name) == clean_name.lower()
        )
    )
    if clash:
        raise HTTPException(status_code=409, detail="Another file of this agent already has that name")
    clean_description = " ".join(description.split())
    if len(clean_description) > MAX_DESCRIPTION_CHARS:
        raise HTTPException(status_code=422, detail=f"The description can have at most {MAX_DESCRIPTION_CHARS} characters")
    data = await file.read(MAX_FILE_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty")
    mime = guess_mime(file.content_type, file.filename, data)
    limit = upload_limit(mime)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"The file exceeds the {limit // (1024 * 1024)} MB limit")
    try:
        normalized = normalize_upload(data, mime, file.filename)
    except MediaValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    asset = AgentMediaAsset(
        agent_id=agent.id, name=clean_name, description=clean_description, kind=normalized.kind, mime=normalized.mime,
        filename=normalized.filename, size_bytes=len(normalized.data), data=normalized.data,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset


@router.patch("/{slug}/agents/{agent_id}/media/{asset_id}", response_model=MediaAssetOut, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_update_media(
    slug: str,
    agent_id: uuid.UUID,
    asset_id: uuid.UUID,
    payload: MediaAssetUpdate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    from ..services.media_library import MAX_DESCRIPTION_CHARS, MAX_NAME_CHARS

    agent = _portal_agent(db, client, agent_id)
    asset = _portal_media(db, agent, asset_id)
    if payload.name is not None:
        clean_name = " ".join(payload.name.split())
        if not clean_name:
            raise HTTPException(status_code=422, detail="Give the file a name")
        if len(clean_name) > MAX_NAME_CHARS:
            raise HTTPException(status_code=422, detail=f"The name can have at most {MAX_NAME_CHARS} characters")
        clash = db.scalar(
            select(AgentMediaAsset.id).where(
                AgentMediaAsset.agent_id == agent.id,
                func.lower(AgentMediaAsset.name) == clean_name.lower(),
                AgentMediaAsset.id != asset.id,
            )
        )
        if clash:
            raise HTTPException(status_code=409, detail="Another file of this agent already has that name")
        asset.name = clean_name
    if payload.description is not None:
        clean_description = " ".join(payload.description.split())
        if len(clean_description) > MAX_DESCRIPTION_CHARS:
            raise HTTPException(status_code=422, detail=f"The description can have at most {MAX_DESCRIPTION_CHARS} characters")
        asset.description = clean_description
    asset.updated_at = now_utc()
    db.commit()
    db.refresh(asset)
    return asset


@router.delete("/{slug}/agents/{agent_id}/media/{asset_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_delete_media(
    slug: str,
    agent_id: uuid.UUID,
    asset_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    db.delete(_portal_media(db, agent, asset_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{slug}/agents/{agent_id}/qa", response_model=list[QAPairOut], dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_list_qa(
    slug: str,
    agent_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    return db.scalars(select(AgentQA).where(AgentQA.agent_id == agent.id).order_by(AgentQA.position, AgentQA.created_at)).all()


@router.post("/{slug}/agents/{agent_id}/qa", response_model=QAPairOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_create_qa(
    slug: str,
    agent_id: uuid.UUID,
    payload: QAPairCreate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    position = db.scalar(select(func.count(AgentQA.id)).where(AgentQA.agent_id == agent.id)) or 0
    pair = AgentQA(agent_id=agent.id, question=payload.question.strip(), answer=payload.answer.strip(), position=position)
    db.add(pair)
    db.commit()
    db.refresh(pair)
    return pair


@router.delete("/{slug}/agents/{agent_id}/qa/{qa_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_permission(AGENTS_MANAGE))])
def portal_delete_qa(
    slug: str,
    agent_id: uuid.UUID,
    qa_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    agent = _portal_agent(db, client, agent_id)
    pair = db.scalar(select(AgentQA).where(AgentQA.id == qa_id, AgentQA.agent_id == agent.id))
    if not pair:
        raise HTTPException(status_code=404, detail="Q&A pair not found")
    db.delete(pair)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _conversation_page(
    db: Session,
    client: Client,
    user: PortalUser | None,
    *,
    status: str | None = None,
    mode: str | None = None,
    archived: bool = False,
    channel: str | None = None,
    assignee: str | None = None,
    team: uuid.UUID | None = None,
    search: str | None = None,
    unread: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[ConversationOut], int]:
    """One page of the portal inbox and the total behind the same filters."""
    # Same shape as the agency inbox: the latest message and the unread count
    # are resolved in SQL, so the list never loads message histories, and the
    # filters run server-side so paging stays consistent with what is shown.
    ranked = (
        select(
            Message.conversation_id.label("cid"),
            Message.content.label("content"),
            func.row_number().over(partition_by=Message.conversation_id, order_by=Message.created_at.desc()).label("rn"),
        )
        .where(Message.kind == "message")
        .subquery()
    )
    last = select(ranked).where(ranked.c.rn == 1).subquery()
    unread_counts = (
        select(Message.conversation_id.label("cid"), func.count(Message.id).label("n"))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.sender_type == "visitor",
            Message.is_historical.is_(False),
            or_(Conversation.operator_read_at.is_(None), Message.created_at > Conversation.operator_read_at),
        )
        .group_by(Message.conversation_id)
    ).subquery()
    # Unread is a call to action for a person: the contact wrote and nobody
    # has looked. While the AI answers there is nothing to act on, and a
    # conversation a colleague holds is theirs to catch up on, so unread only
    # counts what is mine or nobody's.
    concerns_me = or_(Conversation.assignee_id.is_(None), Conversation.assignee_id == (user.id if user else None))
    unread_count = case(
        (and_(Conversation.mode == "human", concerns_me), func.coalesce(unread_counts.c.n, 0)),
        else_=0,
    )

    last_inbound = (
        select(Message.conversation_id.label("cid"), func.max(Message.created_at).label("at"))
        .where(Message.kind == "message", Message.sender_type == "visitor")
        .group_by(Message.conversation_id)
        .subquery()
    )
    query = (
        select(Conversation, last.c.content, unread_count.label("unread_count"), PortalUser.name.label("assignee_name"), PortalUser.email.label("assignee_email"), last_inbound.c.at.label("last_inbound_at"), Team.name.label("team_name"))
        .outerjoin(last, last.c.cid == Conversation.id)
        .outerjoin(unread_counts, unread_counts.c.cid == Conversation.id)
        .outerjoin(PortalUser, PortalUser.id == Conversation.assignee_id)
        .outerjoin(last_inbound, last_inbound.c.cid == Conversation.id)
        .outerjoin(Team, Team.id == Conversation.team_id)
        .outerjoin(Contact, Contact.id == Conversation.contact_id)
        .where(Conversation.client_id == client.id, Conversation.channel != PLAYGROUND, Contact.blocked_at.is_(None))
    )
    # The archive is its own inbox: archived conversations show only there.
    query = query.where(Conversation.archived_at.is_not(None) if archived else Conversation.archived_at.is_(None))
    if channel is not None:
        if channel not in TEAM_CHANNELS:
            raise HTTPException(status_code=422, detail="Unknown inbox channel")
        query = query.where(Conversation.channel == channel)
    if team is not None:
        query = query.where(Conversation.team_id == team)
    if assignee == "me" and user:
        query = query.where(Conversation.assignee_id == user.id)
    elif assignee == "none":
        query = query.where(Conversation.mode == "human", Conversation.assignee_id.is_(None))
    # No status filter means everything, so clients that predate statuses keep
    # seeing their whole list.
    if status in ("open", "resolved"):
        query = query.where(Conversation.status == status)
    if mode in ("ai", "human"):
        query = query.where(Conversation.mode == mode)
    if unread:
        query = query.where(unread_count > 0)
    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        query = query.where(
            or_(
                func.lower(Conversation.title).like(term),
                func.lower(func.coalesce(Conversation.contact_name, "")).like(term),
                func.lower(func.coalesce(last.c.content, "")).like(term),
            )
        )
    # A conversation moves up only when the contact writes. Reading it,
    # replying, assigning or resolving all touch updated_at, and none of them
    # should reshuffle the list under the person working it.
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(
        query.order_by(func.coalesce(last_inbound.c.at, Conversation.created_at).desc(), Conversation.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    channel_accounts.annotate(db, [row[0] for row in rows])
    items = [
        ConversationOut.model_validate(conv).model_copy(
            update={
                "preview": (content or "")[:140].strip(),
                "unread": int(row_unread_count) > 0,
                "unread_count": int(row_unread_count),
                "assignee_name": ((assignee_name or "").strip() or assignee_email) if conv.assignee_id else None,
                "last_inbound_at": last_inbound_at,
                "team_name": team_name,
                **_window_fields(conv, last_inbound_at),
            }
        )
        for conv, content, row_unread_count, assignee_name, assignee_email, last_inbound_at, team_name in rows
    ]
    return items, total


@router.get("/{slug}/conversations", response_model=list[ConversationOut])
def portal_conversations(
    slug: str,
    status: str | None = None,
    mode: str | None = None,
    archived: bool = False,
    channel: str | None = None,
    assignee: str | None = None,
    team: uuid.UUID | None = None,
    search: str | None = None,
    unread: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    response: Response = None,  # type: ignore[assignment]
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    items, total = _conversation_page(
        db, client, user, status=status, mode=mode, archived=archived, channel=channel, assignee=assignee,
        team=team, search=search, unread=unread, limit=limit, offset=offset,
    )
    # The total for the same filters travels in a header so the list can say
    # how far it has paged without changing the body shape.
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
    return items


@router.get("/{slug}/inbox", response_model=PortalInboxOut)
def portal_inbox(
    slug: str,
    status: str | None = None,
    mode: str | None = None,
    archived: bool = False,
    channel: str | None = None,
    assignee: str | None = None,
    team: uuid.UUID | None = None,
    search: str | None = None,
    unread: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    """Everything one refresh of the inbox needs, in one response.

    The portal refreshes every few seconds and used to ask three questions for
    it: the page of conversations, the counters, and the open conversations
    held by the signed-in person (to announce a new assignment). Each paid the
    full cost of a request for one part of the same picture. The separate
    endpoints remain for callers that want one part.
    """
    items, total = _conversation_page(
        db, client, user, status=status, mode=mode, archived=archived, channel=channel, assignee=assignee,
        team=team, search=search, unread=unread, limit=limit, offset=offset,
    )
    mine: list[dict] = []
    if user:
        rows = db.execute(
            select(Conversation.id, Conversation.title)
            .outerjoin(Contact, Contact.id == Conversation.contact_id)
            .where(
                Conversation.client_id == client.id,
                Conversation.channel != PLAYGROUND,
                Contact.blocked_at.is_(None),
                Conversation.archived_at.is_(None),
                Conversation.status == "open",
                Conversation.assignee_id == user.id,
            )
            .order_by(Conversation.created_at.desc())
            .limit(100)
        ).all()
        mine = [{"id": row.id, "title": row.title} for row in rows]
    return {"items": items, "total": total, "summary": _inbox_summary(db, client, user), "mine": mine}


@router.post("/{slug}/conversations/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def portal_mark_read(
    slug: str,
    conversation_id: uuid.UUID,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    conversation = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.client_id == client.id)
    )
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conversation.operator_read_at = now_utc()
    db.commit()
    # Opening the thread is the operator reading it: blue-tick the latest
    # visitor message on WhatsApp too. Best-effort by design, and off the
    # request: the portal opens the thread on this answer, and the channel's
    # API takes longer than everything else the click does put together.
    latest_external = db.scalar(
        select(Message.external_message_id)
        .where(
            Message.conversation_id == conversation.id,
            Message.role == "user",
            Message.external_message_id.is_not(None),
        )
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    if latest_external:
        _signal_read_later(conversation.id, [latest_external])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Read signals in flight, so the loop keeps a reference until each is done.
_read_signals: set["asyncio.Task[None]"] = set()


def _signal_read_later(conversation_id: uuid.UUID, external_ids: list[str]) -> None:
    """Blue-tick ``external_ids`` on the conversation's channel after the
    response has gone out. Opens its own session, since the request's is
    closed by then; the failure of a read receipt is logged, never surfaced."""

    async def run() -> None:
        db = new_session()
        try:
            conversation = db.get(Conversation, conversation_id)
            if conversation:
                await signal_channel_read(db, conversation, external_ids, typing=False)
        except Exception:  # noqa: BLE001
            logger.warning("read signal for conversation %s failed", conversation_id, exc_info=True)
        finally:
            db.close()

    task = asyncio.get_running_loop().create_task(run())
    _read_signals.add(task)
    task.add_done_callback(_read_signals.discard)


async def flush_read_signals() -> None:
    """Wait for every read signal in flight. For tests."""
    if _read_signals:
        await asyncio.gather(*list(_read_signals), return_exceptions=True)


def _contact_stats():
    per_contact = (
        select(
            Conversation.contact_id.label("cid"),
            func.count(Conversation.id).label("total"),
            func.count(Conversation.id).filter(Conversation.status == "open").label("open"),
            func.max(Conversation.updated_at).label("last_activity_at"),
        )
        .where(Conversation.contact_id.is_not(None))
        .group_by(Conversation.contact_id)
        .subquery()
    )
    return per_contact


def _contact_out(contact: Contact, stats) -> ContactOut:
    # Built by hand: the ORM object's ``conversations`` is the relationship,
    # not the count the portal wants.
    return ContactOut(
        id=contact.id,
        name=contact.name,
        phone=contact.phone,
        email=contact.email,
        notes=contact.notes,
        attributes={key: str(value) for key, value in (contact.attributes or {}).items()},
        created_at=contact.created_at,
        updated_at=contact.updated_at,
        conversation_count=int((stats.total if stats is not None else None) or 0),
        open_count=int((stats.open if stats is not None else None) or 0),
        last_activity_at=stats.last_activity_at if stats is not None else None,
        blocked_at=contact.blocked_at,
        hard_blocked=bool(contact.whatsapp_blocks),
        tags=[ContactTagOut(id=tag.id, name=tag.name, color=tag.color) for tag in contact.tags],
    )


def _clean_attributes(db: Session, client: Client, attributes: dict[str, str]) -> dict[str, str]:
    """Only the client's custom fields, trimmed; an empty value drops the key."""
    definitions = field_definitions(db, client.id)
    cleaned = {}
    for key, value in attributes.items():
        definition = definitions.get(key)
        if definition is None or definition.builtin:
            raise HTTPException(status_code=422, detail=f"Unknown contact field: {key}")
        value = " ".join(str(value or "").split())[:500]
        if value:
            cleaned[key] = value
    return cleaned


def _portal_contact(db: Session, client: Client, contact_id: uuid.UUID) -> Contact:
    contact = db.scalar(select(Contact).where(Contact.id == contact_id, Contact.client_id == client.id))
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    return contact


def _assert_phone_free(db: Session, client: Client, phone: str, *, except_id: uuid.UUID | None = None) -> None:
    query = select(Contact.id).where(Contact.client_id == client.id, Contact.phone == phone)
    if except_id:
        query = query.where(Contact.id != except_id)
    if db.scalar(query):
        raise HTTPException(status_code=409, detail="A contact with this phone number already exists")


@router.get("/{slug}/contacts", response_model=list[ContactOut])
def portal_contacts(
    slug: str,
    response: Response,
    search: str | None = None,
    tag: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """One page of contacts, newest first by creation, so editing one or a
    sweep touching its conversations does not move it. The total for the same
    search travels in X-Total-Count so the list can page without changing
    the body shape that native clients already read."""
    stats = _contact_stats()
    scope = [Contact.client_id == client.id]
    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        scope.append(
            or_(
                func.lower(Contact.name).like(term),
                func.coalesce(Contact.phone, "").like(term),
                func.lower(func.coalesce(Contact.email, "")).like(term),
            )
        )
    if tag is not None:
        scope.append(Contact.id.in_(select(ContactTagLink.contact_id).where(ContactTagLink.tag_id == tag)))
    query = select(Contact, stats).outerjoin(stats, stats.c.cid == Contact.id).where(*scope).options(selectinload(Contact.tags))
    rows = db.execute(
        query.order_by(Contact.created_at.desc(), Contact.id).limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count(Contact.id)).where(*scope)) or 0
    response.headers["X-Total-Count"] = str(total)
    return [_contact_out(row[0], row) for row in rows]


@router.post("/{slug}/contacts", response_model=ContactOut, status_code=status.HTTP_201_CREATED)
def portal_create_contact(
    slug: str, payload: ContactCreate, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    phone = normalize_phone(payload.phone)
    if not phone:
        raise HTTPException(status_code=422, detail="Enter a phone number with its country code")
    _assert_phone_free(db, client, phone)
    contact = Contact(
        client_id=client.id,
        name=payload.name.strip(),
        phone=phone,
        email=(payload.email or None),
        notes=payload.notes.strip(),
        attributes=_clean_attributes(db, client, payload.attributes),
    )
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return _contact_out(contact, None)


# --- CSV import and export -------------------------------------------------
# These live above the /{contact_id} routes on purpose: "export", "import" and
# "import-template" would otherwise be parsed as a contact id.

_IMPORT_COLUMNS = {
    "name": {"name", "nombre", "contact", "contacto", "full name", "nombre completo"},
    "phone": {"phone", "telefono", "teléfono", "celular", "mobile", "whatsapp", "number", "numero", "número"},
    "email": {"email", "e-mail", "correo", "mail", "correo electronico", "correo electrónico"},
    "notes": {"notes", "notas", "note", "nota", "comments", "comentarios"},
}
_IMPORT_MAX_ROWS = 5000
_IMPORT_MAX_BYTES = 2 * 1024 * 1024
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Phones are stored as digits only with the country code (573001234567). The
# sample shows that form; the import also tolerates a leading plus and the
# separators spreadsheets add, since they do not change the number.
_PHONE_CHARS_RE = re.compile(r"^\+?[0-9][0-9 ().-]*$")
_TEMPLATE_ROWS = [
    ("name", "phone", "email", "notes"),
    ("Ana Gómez", "573001234567", "ana@example.com", "Prefers mornings"),
    ("Luis Pérez", "525512345678", "", "Asked about pricing"),
]


def _csv_response(rows, filename: str) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    for row in rows:
        writer.writerow(row)
    # The BOM lets Excel open UTF-8 accents correctly without an import wizard.
    body = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _map_columns(header: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, raw in enumerate(header):
        key = (raw or "").strip().strip("\ufeff").lower()
        for field, aliases in _IMPORT_COLUMNS.items():
            if key in aliases and field not in mapping:
                mapping[field] = index
    return mapping


def _decode_csv(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


@router.get("/{slug}/contacts/import-template", dependencies=[Depends(require_permission(CONTACTS_MANAGE))])
def portal_contacts_import_template(slug: str, client: Client = Depends(_portal_client)):
    """A small CSV showing the expected columns, with two example rows."""
    return _csv_response(_TEMPLATE_ROWS, "contacts-template.csv")


@router.get("/{slug}/contacts/export", dependencies=[Depends(require_permission(CONTACTS_MANAGE))])
def portal_contacts_export(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    """Every contact of the client as CSV, in the same columns the import reads
    plus the read-only ones (blocked, conversations, created)."""
    stats = _contact_stats()
    rows = db.execute(
        select(Contact, stats).outerjoin(stats, stats.c.cid == Contact.id)
        .where(Contact.client_id == client.id)
        .options(selectinload(Contact.tags))
        .order_by(Contact.name, Contact.created_at)
    ).all()

    def lines():
        yield ("name", "phone", "email", "notes", "tags", "blocked", "conversations", "created_at")
        for row in rows:
            contact = row[0]
            yield (
                contact.name,
                f"+{contact.phone}" if contact.phone else "",
                contact.email or "",
                contact.notes,
                ", ".join(tag.name for tag in contact.tags),
                "yes" if contact.blocked_at else "no",
                int(row.total or 0),
                contact.created_at.date().isoformat(),
            )

    stamp = now_utc().date().isoformat()
    return _csv_response(lines(), f"contacts-{client.portal_slug or 'export'}-{stamp}.csv")


@router.post("/{slug}/contacts/import", dependencies=[Depends(require_permission(CONTACTS_MANAGE))], response_model=ContactImportResult)
async def portal_contacts_import(
    slug: str,
    file: UploadFile = File(...),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Load contacts from a CSV. Each row is validated on its own: valid rows
    are saved, invalid ones are reported with their line number and reason,
    so one bad line never blocks the rest. An existing phone is not
    duplicated; the import only fills in fields the contact has empty."""
    data = await file.read()
    if len(data) > _IMPORT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is too large; split it into files under 2 MB")
    text = _decode_csv(data)
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        header = next(reader)
    except StopIteration:
        raise HTTPException(status_code=422, detail="The file is empty")
    columns = _map_columns(header)
    if "phone" not in columns:
        raise HTTPException(status_code=422, detail="The file needs a phone column (name, phone, email, notes)")

    result = ContactImportResult()
    seen_in_file: dict[str, int] = {}
    existing = {
        contact.phone: contact
        for contact in db.scalars(select(Contact).where(Contact.client_id == client.id, Contact.phone.is_not(None)))
    }

    def cell(row: list[str], field: str) -> str:
        index = columns.get(field)
        if index is None or index >= len(row):
            return ""
        return (row[index] or "").strip()

    def reject(line: int, row: list[str], reason: str) -> None:
        result.errors.append(ContactImportError(row=line, name=cell(row, "name")[:80], phone=cell(row, "phone")[:40], reason=reason))

    for offset, row in enumerate(reader):
        line = offset + 2  # 1-based, after the header
        if not any((value or "").strip() for value in row):
            continue
        if offset >= _IMPORT_MAX_ROWS:
            result.truncated += 1
            continue
        raw_phone = cell(row, "phone")
        if not raw_phone:
            reject(line, row, "phone_missing")
            continue
        phone = normalize_phone(raw_phone) if _PHONE_CHARS_RE.match(raw_phone) else None
        if not phone or len(phone) > 15:
            reject(line, row, "phone_invalid")
            continue
        name = cell(row, "name")
        email = cell(row, "email") or None
        notes = cell(row, "notes")
        if len(name) > 180:
            reject(line, row, "name_too_long")
            continue
        if email and (len(email) > 255 or not _EMAIL_RE.match(email)):
            reject(line, row, "email_invalid")
            continue
        if len(notes) > 5000:
            reject(line, row, "notes_too_long")
            continue
        if phone in seen_in_file:
            reject(line, row, "duplicate_in_file")
            continue
        seen_in_file[phone] = line

        contact = existing.get(phone)
        if contact is None:
            contact = Contact(client_id=client.id, name=name, phone=phone, email=email, notes=notes)
            db.add(contact)
            existing[phone] = contact
            result.created += 1
            continue
        changed = False
        if name and not contact.name.strip():
            contact.name = name
            changed = True
        if email and not contact.email:
            contact.email = email
            changed = True
        if notes and not contact.notes.strip():
            contact.notes = notes
            changed = True
        if changed:
            result.updated += 1
        else:
            result.unchanged += 1

    db.commit()
    return result


# --- Tags: a catalog the client keeps by hand -------------------------------

@router.get("/{slug}/contact-fields", response_model=list[ContactFieldOut])
def portal_contact_fields(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    """Every field a contact can hold, built-ins first, so the portal can
    label the values. Definitions are managed from the client's settings."""
    return [
        ContactFieldOut(id=getattr(d, "id", None), key=d.key, label=d.label, kind=d.kind, description=d.description, builtin=d.builtin)
        for d in field_definitions(db, client.id).values()
    ]


@router.get("/{slug}/tags", response_model=list[ContactTagOut])
def portal_tags(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    return list_tags(db, client)


@router.post("/{slug}/tags", dependencies=[Depends(require_permission(TAGS_MANAGE))], response_model=ContactTagOut, status_code=status.HTTP_201_CREATED)
def portal_create_tag(slug: str, payload: ContactTagCreate, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    return tag_out(create_tag(db, client, payload.name, payload.color))


@router.patch("/{slug}/tags/{tag_id}", dependencies=[Depends(require_permission(TAGS_MANAGE))], response_model=ContactTagOut)
def portal_update_tag(
    slug: str, tag_id: uuid.UUID, payload: ContactTagUpdate, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    tag = get_tag(db, client, tag_id)
    rename_tag(db, client, tag, payload.name, payload.color)
    # Routing is the agency's call (set from the agent editor); the portal
    # can rename and recolor but a route_team_id here is ignored on purpose.
    db.commit()
    db.refresh(tag)
    return tag_out(tag, tag_count(db, tag))


@router.delete("/{slug}/tags/{tag_id}", dependencies=[Depends(require_permission(TAGS_MANAGE))], status_code=status.HTTP_204_NO_CONTENT)
def portal_delete_tag(slug: str, tag_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    delete_tag(db, client, tag_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{slug}/contacts/{contact_id}/tags", response_model=ContactOut)
def portal_set_contact_tags(
    slug: str, contact_id: uuid.UUID, payload: ContactTagsSet, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    """Replace the contact's tags with the given set. Unknown ids are ignored
    rather than failing the whole change."""
    contact = _portal_contact(db, client, contact_id)
    wanted = set(payload.tag_ids)
    tags = list(db.scalars(select(ContactTag).where(ContactTag.client_id == client.id, ContactTag.id.in_(wanted)))) if wanted else []
    contact.tags = tags
    db.commit()
    db.refresh(contact)
    stats = _contact_stats()
    row = db.execute(select(stats).where(stats.c.cid == contact.id)).first()
    return _contact_out(contact, row)


@router.get("/{slug}/contacts/{contact_id}", response_model=ContactOut)
def portal_contact(slug: str, contact_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    contact = _portal_contact(db, client, contact_id)
    stats = _contact_stats()
    row = db.execute(select(stats).where(stats.c.cid == contact.id)).first()
    return _contact_out(contact, row)


@router.patch("/{slug}/contacts/{contact_id}", response_model=ContactOut)
def portal_update_contact(
    slug: str,
    contact_id: uuid.UUID,
    payload: ContactUpdate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    contact = _portal_contact(db, client, contact_id)
    if payload.phone is not None:
        phone = normalize_phone(payload.phone)
        if not phone:
            raise HTTPException(status_code=422, detail="Enter a phone number with its country code")
        _assert_phone_free(db, client, phone, except_id=contact.id)
        contact.phone = phone
    if payload.name is not None:
        contact.name = payload.name.strip()
    if "email" in payload.model_fields_set:
        contact.email = payload.email or None
    if payload.notes is not None:
        contact.notes = payload.notes.strip()
    if payload.attributes is not None:
        contact.attributes = _clean_attributes(db, client, payload.attributes)
    contact.updated_at = now_utc()
    rename_conversations(db, contact)
    db.commit()
    db.refresh(contact)
    stats = _contact_stats()
    row = db.execute(select(stats).where(stats.c.cid == contact.id)).first()
    return _contact_out(contact, row)


@router.post("/{slug}/contacts/{contact_id}/merge", dependencies=[Depends(require_permission(CONTACTS_MANAGE))], response_model=ContactOut)
def portal_merge_contact(
    slug: str,
    contact_id: uuid.UUID,
    payload: ContactMergeRequest,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Fold the addressed contact into the primary one; the addressed contact
    is deleted and its conversations move over."""
    merged = _portal_contact(db, client, contact_id)
    if payload.primary_contact_id == merged.id:
        raise HTTPException(status_code=409, detail="Pick a different contact to merge into")
    if merged.whatsapp_blocks:
        raise HTTPException(status_code=409, detail="Unblock this contact before merging it: it is blocked on WhatsApp")
    primary = _portal_contact(db, client, payload.primary_contact_id)
    merge_contacts(db, primary, merged)
    db.commit()
    db.refresh(primary)
    stats = _contact_stats()
    row = db.execute(select(stats).where(stats.c.cid == primary.id)).first()
    return _contact_out(primary, row)


@router.get("/{slug}/contacts/{contact_id}/block", dependencies=[Depends(require_permission(CONTACTS_MANAGE))], response_model=ContactBlockOptions)
def portal_contact_block_options(
    slug: str, contact_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    """Whether the contact can be hard-blocked right now, and why not."""
    reason = hard_block_unavailable(db, _portal_contact(db, client, contact_id))
    return ContactBlockOptions(hard_available=reason is None, hard_unavailable_reason=reason)


@router.post("/{slug}/contacts/{contact_id}/block", dependencies=[Depends(require_permission(CONTACTS_MANAGE))], response_model=ContactOut)
async def portal_block_contact(
    slug: str,
    contact_id: uuid.UUID,
    payload: ContactBlockUpdate,
    client: Client = Depends(_portal_client),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    """Block or unblock a contact.

    Blocked, their messages are stored but never reach the agent or a phone,
    and their conversations leave the inboxes (a soft block: the person
    notices nothing). With ``hard`` the person is also put on the block list
    of the WhatsApp API numbers they wrote to in the last 24 hours, so they
    can no longer write there; that fails, changing nothing, when WhatsApp
    cannot block them. A soft-blocked contact can be hard-blocked later.

    Unblocking lifts both. It does not answer the backlog: the open
    conversation is resolved with a note, and the contact's next message opens
    a fresh one that the agent handles as usual.
    """
    contact = _portal_contact(db, client, contact_id)
    open_ones = select(Conversation).where(Conversation.contact_id == contact.id, Conversation.status == "open")
    if payload.blocked:
        if payload.hard and not contact.whatsapp_blocks:
            await place_hard_block(db, contact)
        if contact.blocked_at is None:
            contact.blocked_at = now_utc()
            for conversation in db.scalars(open_ones).all():
                record_activity(db, conversation, "blocked", actor=sender_name)
    elif contact.blocked_at is not None:
        await lift_hard_block(db, contact)
        contact.blocked_at = None
        for conversation in db.scalars(open_ones).all():
            set_status(db, conversation, "resolved", actor=sender_name)
            record_activity(db, conversation, "unblocked", actor=sender_name)
    db.commit()
    db.refresh(contact)
    stats = _contact_stats()
    row = db.execute(select(stats).where(stats.c.cid == contact.id)).first()
    return _contact_out(contact, row)


@router.delete("/{slug}/contacts/{contact_id}", dependencies=[Depends(require_permission(CONTACTS_MANAGE))], status_code=status.HTTP_204_NO_CONTENT)
def portal_delete_contact(
    slug: str, contact_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    # Everything about the person goes with them: their conversations (and
    # with those, the messages and attachments). The portal asks the person
    # to type the contact's name before it calls this.
    contact = _portal_contact(db, client, contact_id)
    # WhatsApp's block would stay with nothing left here to lift it from.
    if contact.whatsapp_blocks:
        raise HTTPException(status_code=409, detail="Unblock this contact before deleting it: it is blocked on WhatsApp")
    for conversation in db.scalars(select(Conversation).where(Conversation.contact_id == contact.id, Conversation.channel != PLAYGROUND)).all():
        db.delete(conversation)
    db.delete(contact)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{slug}/contacts/{contact_id}/conversations", response_model=list[ConversationOut])
def portal_contact_conversations(
    slug: str,
    contact_id: uuid.UUID,
    response: Response,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    since: date | None = None,
    until: date | None = None,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """One page of the contact's past cases, newest first, optionally limited
    to the cases opened between two dates (inclusive); the total travels in
    X-Total-Count so the card can page as the person scrolls."""
    contact = _portal_contact(db, client, contact_id)
    scope = [Conversation.contact_id == contact.id, Conversation.channel != PLAYGROUND]
    if since:
        scope.append(Conversation.created_at >= datetime.combine(since, time.min, tzinfo=timezone.utc))
    if until:
        scope.append(Conversation.created_at < datetime.combine(until + timedelta(days=1), time.min, tzinfo=timezone.utc))
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count(Conversation.id)).where(*scope)) or 0)
    ranked = (
        select(
            Message.conversation_id.label("cid"),
            Message.content.label("content"),
            func.row_number().over(partition_by=Message.conversation_id, order_by=Message.created_at.desc()).label("rn"),
        )
        .where(Message.kind == "message")
        .subquery()
    )
    last = select(ranked).where(ranked.c.rn == 1).subquery()
    rows = db.execute(
        select(Conversation, last.c.content)
        .outerjoin(last, last.c.cid == Conversation.id)
        .where(*scope)
        .order_by(Conversation.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    channel_accounts.annotate(db, [row[0] for row in rows])
    return [
        ConversationOut.model_validate(conv).model_copy(update={"preview": (content or "")[:140].strip()})
        for conv, content in rows
    ]


WINDOW_CLOSED = reply_window.WINDOW_CLOSED


def _require_open_conversation(conversation: Conversation) -> None:
    try:
        ensure_open(conversation)
    except ConversationClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _require_open_window(db: Session, conversation: Conversation) -> None:
    # The send service checks the window again; here it fails before anything is stored.
    if conversation.channel in SOCIAL_PROVIDERS:
        from ..services.social_policy import require_reply
        require_reply(conversation, human=True)
    reply_window.require_open_window(db, conversation)


def _cloud_channel(db: Session, client: Client, channel_id: uuid.UUID | None = None) -> WhatsAppCloudChannel | None:
    """The requested WhatsApp API number of the business, or its first enabled one."""
    query = select(WhatsAppCloudChannel).where(WhatsAppCloudChannel.client_id == client.id)
    if channel_id:
        return db.scalar(query.where(WhatsAppCloudChannel.id == channel_id))
    return db.scalar(query.order_by(WhatsAppCloudChannel.is_enabled.desc(), WhatsAppCloudChannel.created_at).limit(1))


def _qr_channel(db: Session, client: Client, channel_id: uuid.UUID | None = None) -> WhatsAppChannel | None:
    """The requested QR line of the business, or its first enabled one."""
    query = select(WhatsAppChannel).where(WhatsAppChannel.client_id == client.id)
    if channel_id:
        return db.scalar(query.where(WhatsAppChannel.id == channel_id))
    return db.scalar(query.order_by(WhatsAppChannel.is_enabled.desc(), WhatsAppChannel.created_at).limit(1))


@router.get("/{slug}/channels", response_model=list[PortalChannelOut])
def portal_channels(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    """Which WhatsApp lines this business has, so the portal knows how it can
    reach a contact first."""
    from ..models import SocialChannel
    from ..services.social_policy import CAPABILITIES
    out = [{"id": item.id, "channel": item.provider, "status": item.status, "label": item.label,
            "external_account_id": item.external_account_id, "display_name": item.display_name,
            "username": item.username, "capabilities": CAPABILITIES.copy()} for item in db.scalars(
        select(SocialChannel).where(SocialChannel.client_id == client.id, SocialChannel.is_enabled.is_(True))
        .order_by(SocialChannel.created_at))]
    for cloud in db.scalars(select(WhatsAppCloudChannel).where(
            WhatsAppCloudChannel.client_id == client.id, WhatsAppCloudChannel.is_enabled.is_(True)).order_by(WhatsAppCloudChannel.created_at)):
        out.append({
            "id": cloud.id, "channel": "whatsapp_cloud", "status": cloud.status, "label": cloud.label,
            "phone_number": cloud.phone_number, "display_name": cloud.display_name,
            "supports_templates": bool(cloud.encrypted_access_token and cloud.waba_id),
        })
    for qr in db.scalars(select(WhatsAppChannel).where(
            WhatsAppChannel.client_id == client.id, WhatsAppChannel.is_enabled.is_(True)).order_by(WhatsAppChannel.created_at)):
        out.append({"id": qr.id, "channel": "whatsapp", "status": qr.status, "label": qr.label,
                    "phone_number": qr.phone_number, "display_name": qr.display_name})
    return out


# --- Channel management -------------------------------------------------------
# The business connects its own channels from its portal: WhatsApp by QR,
# WhatsApp Cloud API, Instagram, Messenger, Telegram and the web chat. Each
# route hands the work to the agency's own handler with an actor scoped to
# this client, so credentials, encryption, validation and webhook wiring
# stay in one place. The client is always the session's — no route below
# accepts one — and every channel reference is checked against it first,
# because those handlers scope their queries by agency and one agency
# serves several clients.


def _channel_actor(client: Client, user: PortalUser | None) -> SimpleNamespace:
    """The agency-side user a channel handler acts as.

    Those handlers read ``agency_id`` to scope their queries and ``id`` to
    record who started a connection. A portal session names a PortalUser,
    not a User row, so this shim carries the session's person (the client
    itself on a session that predates portal users) beside the agency of
    the session's client.
    """
    return SimpleNamespace(id=user.id if user else client.id, agency_id=client.agency_id)


def _channel_ref(db: Session, client: Client, model, ref: uuid.UUID) -> uuid.UUID:
    """``ref`` when it names one of this client's channels, else 404.

    The agency handlers match on agency only, so a portal narrows every
    reference to its own client here.
    """
    if not db.scalar(select(model.id).where(model.id == ref, model.client_id == client.id)):
        raise HTTPException(status_code=404, detail="Channel not found")
    return ref


# What each kind can be asked to do, and which table its channel ids are in.
CHANNEL_ACTIONS: dict[str, tuple[str, ...]] = {
    "whatsapp": ("connect", "disconnect"),
    "whatsapp-cloud": ("connect", "disconnect", "refresh"),
    "instagram": ("connect", "disconnect", "import-history"),
    "messenger": ("connect", "disconnect", "import-history"),
    "telegram": ("connect", "disconnect"),
}
CHANNEL_MODELS = {
    "whatsapp": WhatsAppChannel,
    "whatsapp-cloud": WhatsAppCloudChannel,
    "instagram": SocialChannel,
    "messenger": SocialChannel,
    "telegram": SocialChannel,
}


@router.get("/{slug}/channels/social/config", dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_social_config(slug: str, client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user)):
    """Which Meta channels can be authorized here, and with which application."""
    return social_routes.configuration(_channel_actor(client, user))


@router.get("/{slug}/channels/webchat", response_model=WidgetChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_webchat(slug: str, client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """The business's web chat widget; 404 until it is created."""
    return webchat_routes.get_channel(client.id, db=db, user=_channel_actor(client, user))


@router.put("/{slug}/channels/webchat", response_model=WidgetChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_configure_webchat(slug: str, payload: WidgetChannelUpdate, client: Client = Depends(_portal_client),
                             user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Create or update the web chat. Its public id never changes, so a
    snippet embedded on the hotel's site survives every edit."""
    return webchat_routes.configure_channel(client.id, payload, db=db, user=_channel_actor(client, user))


@router.get("/{slug}/channels/whatsapp", response_model=list[WhatsAppChannelOut], dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_whatsapp_lines(slug: str, client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Every WhatsApp QR line of the business, oldest first."""
    return whatsapp_routes.list_channels(client.id, db=db, user=_channel_actor(client, user))


@router.post("/{slug}/channels/whatsapp", response_model=WhatsAppChannelOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_add_whatsapp_line(slug: str, payload: WhatsAppChannelUpdate, client: Client = Depends(_portal_client),
                             user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Add a line; it is linked afterwards by scanning its QR."""
    return whatsapp_routes.create_channel(client.id, payload, db=db, user=_channel_actor(client, user))


@router.put("/{slug}/channels/whatsapp/{ref}", response_model=WhatsAppChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_update_whatsapp_line(slug: str, ref: uuid.UUID, payload: WhatsAppChannelUpdate, client: Client = Depends(_portal_client),
                                user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Change a line's agent or name."""
    return whatsapp_routes.configure_channel(_channel_ref(db, client, WhatsAppChannel, ref), payload,
                                             db=db, user=_channel_actor(client, user))


@router.get("/{slug}/channels/whatsapp-cloud", response_model=list[WhatsAppCloudChannelOut], dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_whatsapp_cloud_numbers(slug: str, client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Every WhatsApp API number of the business, oldest first."""
    return whatsapp_cloud_routes.list_channels(client.id, db=db, user=_channel_actor(client, user))


@router.post("/{slug}/channels/whatsapp-cloud", response_model=WhatsAppCloudChannelOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_add_whatsapp_cloud_number(slug: str, payload: WhatsAppCloudChannelUpdate, client: Client = Depends(_portal_client),
                                     user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Add a WhatsApp API number with its Meta credentials."""
    return whatsapp_cloud_routes.create_channel(client.id, payload, db=db, user=_channel_actor(client, user))


@router.put("/{slug}/channels/whatsapp-cloud/{ref}", response_model=WhatsAppCloudChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_update_whatsapp_cloud_number(slug: str, ref: uuid.UUID, payload: WhatsAppCloudChannelUpdate, client: Client = Depends(_portal_client),
                                        user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Save a number's agent, name and credentials."""
    return whatsapp_cloud_routes.configure_channel(_channel_ref(db, client, WhatsAppCloudChannel, ref), payload,
                                                   db=db, user=_channel_actor(client, user))


@router.get("/{slug}/channels/telegram", response_model=list[TelegramChannelOut], dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_telegram_bots(slug: str, client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Every Telegram bot connected to the business, oldest first."""
    return telegram_routes.list_channels(client.id, db=db, user=_channel_actor(client, user))


@router.post("/{slug}/channels/telegram", response_model=TelegramChannelOut, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
async def portal_connect_telegram_bot(slug: str, payload: TelegramChannelCreate, client: Client = Depends(_portal_client),
                                      user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Connect a bot with the token @BotFather issued for it."""
    return await telegram_routes.connect_channel(client.id, payload, db=db, user=_channel_actor(client, user))


@router.patch("/{slug}/channels/telegram/{ref}", response_model=TelegramChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
async def portal_update_telegram_bot(slug: str, ref: uuid.UUID, payload: TelegramChannelUpdate, client: Client = Depends(_portal_client),
                                     user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Change a bot's agent or name, or replace its token."""
    return await telegram_routes.update_channel(_channel_ref(db, client, SocialChannel, ref), payload,
                                                db=db, user=_channel_actor(client, user))


@router.get("/{slug}/channels/{provider}", response_model=list[SocialChannelOut], dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_social_accounts(slug: str, provider: str, client: Client = Depends(_portal_client),
                           user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Every Instagram or Messenger account of the business, oldest first.

    The other kinds have their own routes above; an unknown one is 404
    rather than an empty list.
    """
    if provider not in ("instagram", "messenger"):
        raise HTTPException(status_code=404, detail="Unknown channel kind")
    return social_routes.list_channels(provider, client.id, db=db, user=_channel_actor(client, user))


@router.post("/{slug}/channels/{provider}/oauth/start", dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_oauth_start(slug: str, provider: str, payload: SocialOAuthStart, client: Client = Depends(_portal_client),
                       user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Send the browser to Meta to authorize an account.

    Whatever the page sent, the state binds this portal's client and comes
    back to this portal's channels tab — the only screen that can finish it.
    """
    bound = payload.model_copy(update={"client_id": client.id, "next_path": f"/portal/{slug}/settings/channels"})
    return social_routes.start_oauth(provider, bound, db=db, user=_channel_actor(client, user))


@router.get("/{slug}/channels/{provider}/oauth/pending", dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_oauth_pending(slug: str, provider: str, client: Client = Depends(_portal_client),
                         user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """The accounts Meta authorized but not yet chosen, if any."""
    return social_routes.pending_oauth(provider, client.id, db=db, user=_channel_actor(client, user))


@router.post("/{slug}/channels/{provider}/oauth/complete", response_model=SocialChannelOut,
             dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
async def portal_oauth_complete(slug: str, provider: str, payload: SocialOAuthComplete, client: Client = Depends(_portal_client),
                                user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Connect the account the person chose from what Meta authorized."""
    setup = db.scalar(select(SocialOAuthState.id).where(
        SocialOAuthState.id == payload.setup_id, SocialOAuthState.client_id == client.id))
    if not setup:
        raise HTTPException(status_code=404, detail="This connection request is invalid or expired")
    return await social_routes.complete_oauth(provider, payload, db=db, user=_channel_actor(client, user))


@router.get("/{slug}/channels/{kind}/{ref}", dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_channel(slug: str, kind: str, ref: uuid.UUID, client: Client = Depends(_portal_client),
                   user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """One channel of any kind — what a QR line's poll reads while it links."""
    if kind not in CHANNEL_MODELS:
        raise HTTPException(status_code=404, detail="Unknown channel kind")
    _channel_ref(db, client, CHANNEL_MODELS[kind], ref)
    actor = _channel_actor(client, user)
    if kind == "whatsapp":
        return whatsapp_routes.get_channel(ref, db=db, user=actor)
    if kind == "whatsapp-cloud":
        return whatsapp_cloud_routes.get_channel(ref, db=db, user=actor)
    if kind == "telegram":
        return telegram_routes.get_channel(ref, db=db, user=actor)
    return social_routes.get_channel(kind, ref, db=db, user=actor)


@router.get("/{slug}/channels/{kind}/{ref}/import-history", dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_history_import_status(slug: str, kind: str, ref: uuid.UUID, client: Client = Depends(_portal_client),
                                 user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """The state of the last history import requested for one account."""
    if kind not in ("instagram", "messenger"):
        raise HTTPException(status_code=404, detail="Unknown channel kind")
    _channel_ref(db, client, SocialChannel, ref)
    return social_routes.history_import_status(kind, ref, db=db, user=_channel_actor(client, user))


@router.post("/{slug}/channels/{kind}/{ref}/{action}", dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
async def portal_channel_action(slug: str, kind: str, ref: uuid.UUID, action: str, client: Client = Depends(_portal_client),
                                user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Connect, disconnect, refresh or start a history import on one channel."""
    if action not in CHANNEL_ACTIONS.get(kind, ()):
        raise HTTPException(status_code=404, detail="Unknown channel action")
    _channel_ref(db, client, CHANNEL_MODELS[kind], ref)
    actor = _channel_actor(client, user)
    if kind == "whatsapp":
        if action == "connect":
            return await whatsapp_routes.connect_channel(ref, db=db, user=actor)
        return await whatsapp_routes.disconnect_channel(ref, db=db, user=actor)
    if kind == "whatsapp-cloud":
        if action == "connect":
            return await whatsapp_cloud_routes.connect_channel(ref, db=db, user=actor)
        if action == "refresh":
            return await whatsapp_cloud_routes.refresh_channel(ref, db=db, user=actor)
        return whatsapp_cloud_routes.disconnect_channel(ref, db=db, user=actor)
    if kind == "telegram":
        if action == "connect":
            return await telegram_routes.reconnect_channel(ref, db=db, user=actor)
        return await telegram_routes.disconnect_channel(ref, db=db, user=actor)
    if action == "connect":
        return await social_routes.connect_channel(kind, ref, db=db, user=actor)
    if action == "disconnect":
        return await social_routes.disconnect_channel(kind, ref, db=db, user=actor)
    return social_routes.import_history(kind, ref, db=db, user=actor)


@router.put("/{slug}/channels/{provider}/{ref}", response_model=SocialChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
async def portal_configure_social_account(slug: str, provider: str, ref: uuid.UUID, payload: SocialChannelUpdate,
                                          client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user),
                                          db: Session = Depends(get_db)):
    """Connect an account with credentials the hotel holds, or update one.

    ``ref`` is the account's channel — or this client's own id, which adds
    one; another client's channel is refused by the guard below.
    """
    if ref != client.id:
        _channel_ref(db, client, SocialChannel, ref)
    return await social_routes.configure_channel(provider, ref, payload, db=db, user=_channel_actor(client, user))


@router.patch("/{slug}/channels/{provider}/{ref}", response_model=SocialChannelOut, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
def portal_rename_social_account(slug: str, provider: str, ref: uuid.UUID, payload: SocialChannelRename,
                                 client: Client = Depends(_portal_client), user: PortalUser | None = Depends(_portal_user),
                                 db: Session = Depends(get_db)):
    """Change an account's agent or name without touching its authorization."""
    _channel_ref(db, client, SocialChannel, ref)
    return social_routes.rename_channel(provider, ref, payload, db=db, user=_channel_actor(client, user))


@router.delete("/{slug}/channels/{kind}/{ref}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_permission(CHANNELS_MANAGE))])
async def portal_remove_channel(slug: str, kind: str, ref: uuid.UUID, client: Client = Depends(_portal_client),
                                user: PortalUser | None = Depends(_portal_user), db: Session = Depends(get_db)):
    """Remove a line or a number. Its conversations stay as history."""
    actor = _channel_actor(client, user)
    if kind == "whatsapp":
        _channel_ref(db, client, WhatsAppChannel, ref)
        return await whatsapp_routes.remove_channel(ref, db=db, user=actor)
    if kind == "whatsapp-cloud":
        _channel_ref(db, client, WhatsAppCloudChannel, ref)
        return whatsapp_cloud_routes.remove_channel(ref, db=db, user=actor)
    raise HTTPException(status_code=404, detail="This channel is closed from its own screen")


@router.get("/{slug}/templates", response_model=list[TemplateOut])
async def portal_templates(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    token, waba_id = template_credentials(db, client)
    return await list_templates(token, waba_id)


@router.post("/{slug}/templates", dependencies=[Depends(require_permission(TEMPLATES_MANAGE))], response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
async def portal_create_template(
    slug: str, payload: TemplateCreate, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    token, waba_id = template_credentials(db, client)
    return await create_template(
        token,
        waba_id,
        name=validate_template_name(payload.name),
        language=payload.language.strip(),
        category=payload.category,
        header=payload.header.model_dump() if payload.header else None,
        body=payload.body.strip(),
        footer=payload.footer,
        buttons=[button.model_dump() for button in payload.buttons],
        examples=payload.examples,
    )


@router.post("/{slug}/templates/samples", dependencies=[Depends(require_permission(TEMPLATES_MANAGE))], response_model=TemplateSampleOut, status_code=status.HTTP_201_CREATED)
async def portal_upload_template_sample(
    slug: str, file: UploadFile = File(...), client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    """Store the sample file a media header is reviewed with; the handle
    goes into the template."""
    token, _waba_id = template_credentials(db, client)
    data, mime, filename = await read_sample(file)
    return {"handle": await upload_sample(token, data=data, mime=mime, filename=filename)}


@router.delete("/{slug}/templates/{name}", dependencies=[Depends(require_permission(TEMPLATES_MANAGE))], status_code=status.HTTP_204_NO_CONTENT)
async def portal_delete_template(
    slug: str,
    name: str,
    hsm_id: str | None = Query(default=None, max_length=64),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Remove a template from the business account. Meta offers no way to
    disable one, so deletion is how a template is retired."""
    token, waba_id = template_credentials(db, client)
    await delete_template(token, waba_id, name=validate_template_name(name), hsm_id=hsm_id)


def _canned_response(db: Session, client: Client, canned_id: uuid.UUID) -> CannedResponse:
    canned = db.scalar(
        select(CannedResponse).where(CannedResponse.id == canned_id, CannedResponse.client_id == client.id)
    )
    if not canned:
        raise HTTPException(status_code=404, detail="Saved reply not found")
    return canned


def _require_free_shortcut(db: Session, client: Client, shortcut: str, but: uuid.UUID | None = None) -> None:
    clash = db.scalar(
        select(CannedResponse).where(
            CannedResponse.client_id == client.id, CannedResponse.shortcut == shortcut, CannedResponse.id != but
        )
    )
    if clash:
        raise HTTPException(status_code=409, detail="A saved reply already uses that shortcut")


@router.get("/{slug}/canned-responses", response_model=list[CannedResponseOut])
def portal_canned_responses(slug: str, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    """The saved replies the composer offers when the operator types a slash."""
    return db.scalars(
        select(CannedResponse).where(CannedResponse.client_id == client.id).order_by(CannedResponse.shortcut)
    ).all()


@router.post("/{slug}/canned-responses", dependencies=[Depends(require_permission(CANNED_MANAGE))], response_model=CannedResponseOut, status_code=status.HTTP_201_CREATED)
def portal_create_canned_response(
    slug: str, payload: CannedResponseCreate, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    _require_free_shortcut(db, client, payload.shortcut)
    canned = CannedResponse(client_id=client.id, shortcut=payload.shortcut, content=payload.content.strip())
    db.add(canned)
    db.commit()
    db.refresh(canned)
    return canned


@router.patch("/{slug}/canned-responses/{canned_id}", dependencies=[Depends(require_permission(CANNED_MANAGE))], response_model=CannedResponseOut)
def portal_update_canned_response(
    slug: str,
    canned_id: uuid.UUID,
    payload: CannedResponseUpdate,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    canned = _canned_response(db, client, canned_id)
    if payload.shortcut is not None:
        _require_free_shortcut(db, client, payload.shortcut, but=canned.id)
        canned.shortcut = payload.shortcut
    if payload.content is not None:
        canned.content = payload.content.strip()
    db.commit()
    db.refresh(canned)
    return canned


@router.delete("/{slug}/canned-responses/{canned_id}", dependencies=[Depends(require_permission(CANNED_MANAGE))], status_code=status.HTTP_204_NO_CONTENT)
def portal_delete_canned_response(
    slug: str, canned_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    db.delete(_canned_response(db, client, canned_id))
    db.commit()


def _portal_list_filters(client: Client, *, date_from, date_to, channel, tz, status, mode, assignee_id, team_id, ad,
                         ad_source_type, ad_source_id, ad_source_url, ad_headline, ad_body, ad_media_type, q) -> ConversationListFilters:
    if date_to < date_from or (date_to - date_from).days > 366:
        raise HTTPException(status_code=422, detail="Pick a range of at most a year, oldest day first")
    values = dict(zip(AD_FIELDS, (ad_source_type, ad_source_id, ad_source_url, ad_headline, ad_body, ad_media_type)))
    return ConversationListFilters(
        client.agency_id, date_from=date_from, date_to=date_to, client_id=client.id, channel=channel, tz=tz,
        status=status, mode=mode, assignee_id=assignee_id, team_id=team_id, ad=ad,
        ad_values={key: value for key, value in values.items() if value}, q=q, client_scope=True,
    )


@router.get("/{slug}/reports/conversations", dependencies=[Depends(require_permission(REPORTS_VIEW))],
            response_model=ConversationReportPage, responses={200: {"content": {"text/csv": {}}}})
def portal_conversations_report(
    slug: str,
    from_: date = Query(alias="from"),
    to: date = Query(),
    tz: str | None = Query(default=None, max_length=64),
    channel: str | None = Query(default=None, max_length=40),
    status_: str | None = Query(default=None, alias="status", max_length=20),
    mode: str | None = Query(default=None, max_length=10),
    assignee_id: uuid.UUID | None = Query(default=None),
    team_id: uuid.UUID | None = Query(default=None),
    ad: str | None = Query(default=None, max_length=10),
    ad_source_type: str | None = Query(default=None, max_length=500),
    ad_source_id: str | None = Query(default=None, max_length=500),
    ad_source_url: str | None = Query(default=None, max_length=500),
    ad_headline: str | None = Query(default=None, max_length=500),
    ad_body: str | None = Query(default=None, max_length=500),
    ad_media_type: str | None = Query(default=None, max_length=500),
    q: str | None = Query(default=None, max_length=120),
    sort: str | None = Query(default=None, max_length=30),
    order: str | None = Query(default=None, max_length=4),
    format: str | None = Query(default=None, max_length=10),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """The client's conversations that started in the range, one row each,
    with the figures for the filtered set. Same filters as the agency list,
    scoped to this client; ``format=csv`` downloads the whole list."""
    filters = _portal_list_filters(
        client, date_from=from_, date_to=to, channel=channel, tz=tz, status=status_, mode=mode, assignee_id=assignee_id,
        team_id=team_id, ad=ad, ad_source_type=ad_source_type, ad_source_id=ad_source_id, ad_source_url=ad_source_url,
        ad_headline=ad_headline, ad_body=ad_body, ad_media_type=ad_media_type, q=q,
    )
    if format == "csv":
        return Response(
            content=export_csv(db, filters, sort=sort, order=order), media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="conversations-{from_.isoformat()}-{to.isoformat()}.csv"'},
        )
    return list_conversations(db, filters, sort=sort, order=order, limit=limit, offset=offset)


@router.get("/{slug}/reports/conversations/facets", dependencies=[Depends(require_permission(REPORTS_VIEW))],
            response_model=ConversationFacets)
def portal_conversations_facets(
    slug: str,
    from_: date = Query(alias="from"),
    to: date = Query(),
    tz: str | None = Query(default=None, max_length=64),
    channel: str | None = Query(default=None, max_length=40),
    status_: str | None = Query(default=None, alias="status", max_length=20),
    mode: str | None = Query(default=None, max_length=10),
    assignee_id: uuid.UUID | None = Query(default=None),
    team_id: uuid.UUID | None = Query(default=None),
    ad: str | None = Query(default=None, max_length=10),
    q: str | None = Query(default=None, max_length=120),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """The referral keys and values the client's filtered range carries."""
    filters = _portal_list_filters(
        client, date_from=from_, date_to=to, channel=channel, tz=tz, status=status_, mode=mode, assignee_id=assignee_id,
        team_id=team_id, ad=ad, ad_source_type=None, ad_source_id=None, ad_source_url=None, ad_headline=None,
        ad_body=None, ad_media_type=None, q=q,
    )
    return facets(db, filters)


@router.get("/{slug}/ai-usage", dependencies=[Depends(require_permission(BILLING_MANAGE))], response_model=PortalAiUsageOut)
def portal_ai_usage(
    slug: str,
    tz_offset: int = Query(default=0, ge=-840, le=840),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """The portal's AI token monitoring. ``tz_offset`` is the viewer's UTC
    offset in minutes as JavaScript reports it (positive west), so days group
    the way the operator's clock reads them. Only the balances and the AI
    debits the client's own ledger holds are shown, never another client's.

    Billed spend comes from the client's AI debits, while replies, tokens and
    model activity come from usage records (including free and unbilled
    replies) scoped through the client's agents and conversations."""
    ai_credit, ai_credit_expires_at = effective_ai_credit(client)
    ai_credit = ai_credit or 0
    wallet = client.wallet_balance_idr or 0
    spent_filters = (
        LedgerEntry.client_id == client.id,
        LedgerEntry.agency_id == client.agency_id,
        LedgerEntry.kind == "ai_debit",
    )
    spent_total, ledger_tokens_total, ledger_count_total = db.execute(
        select(
            func.coalesce(func.sum(-LedgerEntry.amount_idr), 0),
            func.coalesce(func.sum(LedgerEntry.tokens), 0),
            func.count(LedgerEntry.id),
        ).where(*spent_filters)
    ).one()

    # A usage record belongs to the client through its agent or conversation.
    usage_scope = (
        UsageRecord.agency_id == client.agency_id,
        or_(
            Agent.client_id == client.id,
            Conversation.client_id == client.id,
        ),
    )

    def usage_query(*columns):
        return (
            select(*columns)
            .select_from(UsageRecord)
            .outerjoin(Agent, Agent.id == UsageRecord.agent_id)
            .outerjoin(Conversation, Conversation.id == UsageRecord.conversation_id)
            .where(*usage_scope)
        )

    usage_count, usage_in_total, usage_out_total = db.execute(
        usage_query(
            func.count(UsageRecord.id),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
        )
    ).one()
    usage_count = int(usage_count or 0)
    usage_in_total = int(usage_in_total or 0)
    usage_out_total = int(usage_out_total or 0)

    shift = timedelta(minutes=tz_offset)
    local_today = (now_utc() - shift).date()
    first_day = local_today - timedelta(days=29)
    start = datetime.combine(first_day, time.min, tzinfo=timezone.utc) + shift
    end = datetime.combine(local_today, time.min, tzinfo=timezone.utc) + shift + timedelta(days=1)

    def local_date(column):
        # PostgreSQL shifts with an interval; SQLite (local/embed tests) with a
        # date modifier. Both subtract the viewer's offset as JS reports it.
        if db.get_bind().dialect.name == "sqlite":
            return func.date(column, f"{-tz_offset} minutes")
        return func.date(column - literal(shift, Interval))

    local_day = local_date(LedgerEntry.created_at)
    rows = db.execute(
        select(
            local_day,
            func.coalesce(func.sum(-LedgerEntry.amount_idr), 0),
            func.coalesce(func.sum(LedgerEntry.tokens), 0),
            func.count(LedgerEntry.id),
        )
        .where(*spent_filters, LedgerEntry.created_at >= start, LedgerEntry.created_at < end)
        .group_by(local_day)
    ).all()
    days = [first_day + timedelta(days=i) for i in range(30)]
    ledger_days: dict[date, tuple[float, int, int]] = {day: (0.0, 0, 0) for day in days}
    for day, amount, tokens, count in rows:
        if isinstance(day, str):
            day = date.fromisoformat(day)
        if day in ledger_days:
            ledger_days[day] = (float(amount or 0), int(tokens or 0), int(count or 0))

    usage_day = local_date(UsageRecord.created_at)
    usage_rows_30d = db.execute(
        usage_query(
            usage_day,
            func.count(UsageRecord.id),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
        )
        .where(UsageRecord.created_at >= start, UsageRecord.created_at < end)
        .group_by(usage_day)
    ).all()
    usage_by_day: dict[date, tuple[int, int, int]] = {}
    for day, replies, input_tokens, output_tokens in usage_rows_30d:
        if isinstance(day, str):
            day = date.fromisoformat(day)
        if day in ledger_days:
            usage_by_day[day] = (int(replies or 0), int(input_tokens or 0), int(output_tokens or 0))

    daily = []
    for day in days:
        amount_idr, ledger_tokens, ledger_count = ledger_days[day]
        if day in usage_by_day:
            replies, input_tokens, output_tokens = usage_by_day[day]
            tokens = input_tokens + output_tokens
        else:
            # Legacy ledger debits written before usage records carried tokens.
            replies, input_tokens, output_tokens, tokens = ledger_count, 0, 0, ledger_tokens
        daily.append(PortalAiUsageDay(
            date=day,
            amount_idr=amount_idr,
            tokens=tokens,
            replies=replies,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        ))

    spent_30d = sum(day.amount_idr for day in daily)
    usage_tokens_total = usage_in_total + usage_out_total
    tokens_total = usage_tokens_total if usage_count else int(ledger_tokens_total or 0)
    replies_total = usage_count if usage_count else int(ledger_count_total or 0)
    tokens_30d = sum(day.tokens for day in daily)
    replies_30d = sum(day.replies for day in daily)
    input_tokens_30d = sum(day.input_tokens for day in daily)
    output_tokens_30d = sum(day.output_tokens for day in daily)
    avg_daily = round(spent_30d / 30, 2)
    total_balance = float(ai_credit + wallet)
    projected_days_left = int(total_balance // avg_daily) if avg_daily > 0 else None

    def model_label(model: str) -> str:
        tier = tier_for_model(model)
        return tier.label if tier is not None else (model or "AI")

    model_rows = db.execute(
        usage_query(
            UsageRecord.model,
            func.count(UsageRecord.id),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
        ).group_by(UsageRecord.model)
    ).all()
    models: dict[str, dict] = {}
    for model, replies, input_tokens, output_tokens in model_rows:
        key = (model or "").strip() or "unknown"
        input_tokens = int(input_tokens or 0)
        output_tokens = int(output_tokens or 0)
        models[key] = {
            "model": key,
            "label": model_label(key),
            "replies": int(replies or 0),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "tokens": input_tokens + output_tokens,
            "amount_idr": 0.0,
        }

    def ledger_head(note: str) -> tuple[str, str]:
        head = (note or "").split(";", 1)[0].strip()
        match = re.match(r"^(.*?)\s*\[([^\]]+)\]$", head)
        if match:
            return match.group(1).strip(), match.group(2).strip()
        return head, head

    if spent_total:
        cost_rows = db.execute(
            select(LedgerEntry.note, LedgerEntry.amount_idr, LedgerEntry.tokens).where(*spent_filters)
        ).all()
        for note, amount, tokens in cost_rows:
            ledger_model, label = ledger_head(note)
            key = None
            if label:
                key = next((name for name, item in models.items() if item["label"] == label), None)
            if key is None and ledger_model:
                key = next((name for name in models if ledger_model == name or ledger_model.endswith("/" + name)), None)
            if key is None:
                key = ledger_model or label or "unknown"
                models.setdefault(key, {
                    "model": key,
                    "label": label or model_label(key),
                    "replies": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "tokens": 0,
                    "amount_idr": 0.0,
                })
            models[key]["amount_idr"] += float(-(amount or 0))
            if not models[key]["replies"]:
                # A legacy debit without a usage record still counts as one reply
                # and carries its tokens.
                models[key]["replies"] += 1
                models[key]["tokens"] += int(tokens or 0)
    by_model = sorted(
        (PortalAiUsageModel(**item) for item in models.values()),
        key=lambda item: (item.amount_idr, item.replies, item.tokens),
        reverse=True,
    )

    usage_recent = db.scalars(
        usage_query(UsageRecord)
        .order_by(UsageRecord.created_at.desc())
        .limit(20)
    ).all()
    usage_refs = [f"usage:{record.id}" for record in usage_recent]
    ledger_for_usage: dict[str, LedgerEntry] = {}
    if usage_refs:
        for entry in db.scalars(
            select(LedgerEntry).where(*spent_filters, LedgerEntry.reference.in_(usage_refs))
        ):
            ledger_for_usage[entry.reference] = entry

    def entry_time(value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

    recent_entries: list[PortalAiUsageEntry] = []
    for record in usage_recent:
        ledger = ledger_for_usage.get(f"usage:{record.id}")
        model = (record.model or "").strip()
        input_tokens, output_tokens = int(record.input_tokens or 0), int(record.output_tokens or 0)
        recent_entries.append(PortalAiUsageEntry(
            amount_idr=float(-(ledger.amount_idr or 0)) if ledger is not None else 0.0,
            tokens=input_tokens + output_tokens,
            created_at=record.created_at,
            model=model,
            label=model_label(model),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            billed=ledger is not None,
        ))
    ledger_recent = db.scalars(
        select(LedgerEntry).where(*spent_filters).order_by(LedgerEntry.created_at.desc()).limit(20)
    ).all()
    for row in ledger_recent:
        if row.reference in usage_refs:
            continue
        model, label = ledger_head(row.note)
        recent_entries.append(PortalAiUsageEntry(
            amount_idr=float(-(row.amount_idr or 0)),
            tokens=int(row.tokens or 0),
            created_at=row.created_at,
            model=model,
            label=label,
            billed=True,
        ))
    recent_entries.sort(key=lambda item: entry_time(item.created_at), reverse=True)

    allowed, reason = ai_access(client)
    return PortalAiUsageOut(
        ai_credit_balance_idr=float(ai_credit),
        ai_credit_expires_at=ai_credit_expires_at,
        wallet_balance_idr=float(wallet),
        total_balance_idr=total_balance,
        spent_total_idr=float(spent_total or 0),
        tokens_total=tokens_total,
        spent_30d_idr=spent_30d,
        tokens_30d=tokens_30d,
        ai_paused=not allowed,
        ai_pause_reason=reason,
        daily=daily,
        recent=recent_entries[:20],
        replies_total=replies_total,
        replies_30d=replies_30d,
        input_tokens_total=usage_in_total,
        output_tokens_total=usage_out_total,
        input_tokens_30d=input_tokens_30d,
        output_tokens_30d=output_tokens_30d,
        avg_daily_spend_30d_idr=avg_daily,
        projected_days_left=projected_days_left,
        by_model=by_model,
    )


@router.get("/{slug}/dashboard", response_model=PortalDashboardOut)
def portal_dashboard(
    slug: str,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """The portal's home. Four headline numbers over the last 30 days, each with
    its move against the 30 before; the freshest conversations; line health; and
    where the traffic came from. Read-only, so every signed-in member sees it."""
    window_end = now_utc()
    window_start = window_end - timedelta(days=30)
    prev_end = window_start
    prev_start = prev_end - timedelta(days=30)
    # Rehearsals by the agency stay out of everything, as in the reports.
    conv_filters = [Conversation.client_id == client.id, Conversation.channel != PLAYGROUND]
    # Imported archives did not start a case in this inbox, as in the reports.
    conv_filters.append(or_(Conversation.social_channel_id.is_(None), exists(
        select(Message.id).where(Message.conversation_id == Conversation.id,
            Message.kind == "message", Message.is_historical.is_(False)).correlate(Conversation))))

    def started_between(start, end):
        return db.scalar(
            select(func.count()).select_from(Conversation).where(
                *conv_filters, Conversation.created_at >= start, Conversation.created_at < end
            )
        ) or 0

    conversations = started_between(window_start, window_end)
    conversations_prev = started_between(prev_start, prev_end)

    sent_filters = [
        *conv_filters,
        Message.kind == "message",
        Message.is_historical.is_(False),
        Message.role == "assistant",
    ]

    def sent_between(start, end):
        return db.scalar(
            select(func.count())
            .select_from(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(*sent_filters, Message.created_at >= start, Message.created_at < end)
        ) or 0

    messages_sent = sent_between(window_start, window_end)
    messages_sent_prev = sent_between(prev_start, prev_end)

    def active_between(start, end):
        return db.scalar(
            select(func.count(func.distinct(Conversation.contact_id)))
            .select_from(Conversation)
            .where(
                *conv_filters,
                Conversation.contact_id.is_not(None),
                Conversation.created_at >= start,
                Conversation.created_at < end,
            )
        ) or 0

    active_contacts = active_between(window_start, window_end)
    active_contacts_prev = active_between(prev_start, prev_end)

    # A conversation "answered" when a reply of any kind followed it.
    answered = db.scalar(
        select(func.count()).select_from(Conversation).where(
            *conv_filters,
            Conversation.created_at >= window_start,
            Conversation.created_at < window_end,
            Conversation.first_reply_at.is_not(None),
        )
    ) or 0
    response_rate = round(answered / conversations * 100, 1) if conversations else None
    answered_prev = db.scalar(
        select(func.count()).select_from(Conversation).where(
            *conv_filters,
            Conversation.created_at >= prev_start,
            Conversation.created_at < prev_end,
            Conversation.first_reply_at.is_not(None),
        )
    ) or 0
    response_rate_prev = round(answered_prev / conversations_prev * 100, 1) if conversations_prev else None

    # Delivery health over the WhatsApp API line, from Meta's receipts.
    cloud_status_rows = db.execute(
        select(Message.delivery_status, func.count())
        .select_from(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(
            *sent_filters,
            Conversation.channel == "whatsapp_cloud",
            Message.delivery_status.is_not(None),
            Message.created_at >= window_start,
            Message.created_at < window_end,
        )
        .group_by(Message.delivery_status)
    ).all()
    delivery_counts = {status: count for status, count in cloud_status_rows}
    delivered_total = sum(delivery_counts.values())
    delivery_rate = (
        round((delivery_counts.get("delivered", 0) + delivery_counts.get("read", 0)) / delivered_total * 100, 1)
        if delivered_total else None
    )

    channel_rows = db.execute(
        select(Conversation.channel, func.count())
        .select_from(Conversation)
        .where(*conv_filters, Conversation.created_at >= window_start, Conversation.created_at < window_end)
        .group_by(Conversation.channel)
        .order_by(func.count().desc())
        .limit(4)
    ).all()
    top_channels = [PortalDashboardChannel(channel=channel, conversations=count) for channel, count in channel_rows]

    from ..models import SocialChannel
    channels_total = db.scalar(
        select(func.count()).select_from(SocialChannel).where(
            SocialChannel.client_id == client.id, SocialChannel.is_enabled.is_(True))
    ) or 0
    channels_connected = db.scalar(
        select(func.count()).select_from(SocialChannel).where(
            SocialChannel.client_id == client.id, SocialChannel.is_enabled.is_(True), SocialChannel.status == "connected")
    ) or 0
    for model in (WhatsAppChannel, WhatsAppCloudChannel):
        channels_total += db.scalar(
            select(func.count()).select_from(model).where(model.client_id == client.id, model.is_enabled.is_(True))
        ) or 0
        channels_connected += db.scalar(
            select(func.count()).select_from(model).where(
                model.client_id == client.id, model.is_enabled.is_(True), model.status == "connected")
        ) or 0

    # The freshest conversations, open inboxes only; unread comes from the
    # operator-read marker like the inbox list computes it.
    recent_rows = db.scalars(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(*conv_filters, Conversation.archived_at.is_(None), Conversation.status != "resolved")
        .order_by(Conversation.updated_at.desc())
        .limit(4)
    ).all()
    recent = []
    for conversation in recent_rows:
        last = next(
            (m for m in reversed(conversation.messages) if m.kind == "message" and not m.is_historical),
            None,
        )
        # Unread the way the inbox list reads it: nothing marked the
        # conversation read, or the last message arrived after that mark.
        read_at = conversation.operator_read_at
        unread = read_at is None or (last is not None and last.created_at > read_at)
        recent.append(PortalDashboardRecent(
            id=conversation.id,
            title=conversation.contact_name or conversation.title,
            channel=conversation.channel,
            preview=last.content[:140] if last else "",
            unread=unread,
            updated_at=conversation.updated_at,
            status=conversation.status or "open",
        ))

    def metric(total: int, prev: int) -> PortalDashboardMetric:
        growth = round((total - prev) / prev * 100, 1) if prev else None
        return PortalDashboardMetric(total=total, growth_pct=growth)

    return PortalDashboardOut(
        conversations=metric(conversations, conversations_prev),
        messages_sent=metric(messages_sent, messages_sent_prev),
        active_contacts=metric(active_contacts, active_contacts_prev),
        response_rate=PortalDashboardMetric(total=response_rate or 0, growth_pct=(
            round((response_rate - response_rate_prev), 1)
            if response_rate is not None and response_rate_prev is not None else None)),
        recent=recent,
        channels_total=channels_total,
        channels_connected=channels_connected,
        delivery_rate=delivery_rate,
        top_channels=top_channels,
    )


@router.get("/{slug}/reports", dependencies=[Depends(require_permission(REPORTS_VIEW))], response_model=PortalReport)
def portal_report(
    slug: str,
    from_: date = Query(alias="from"),
    to: date = Query(),
    tz_offset: int = Query(default=0, ge=-840, le=840),
    channel: str | None = Query(default=None, max_length=40),
    assignee_id: uuid.UUID | None = Query(default=None),
    team_id: uuid.UUID | None = Query(default=None),
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Basic activity metrics over a local-day range. ``tz_offset`` is the
    viewer's UTC offset in minutes as JavaScript reports it (positive west),
    so days group the way the operator's clock reads them. ``channel``,
    ``assignee_id`` and ``team_id`` narrow every conversation-based number."""
    if to < from_ or (to - from_).days > 366:
        raise HTTPException(status_code=422, detail="Pick a range of at most a year, oldest day first")
    shift = timedelta(minutes=tz_offset)
    start = datetime.combine(from_, time.min, tzinfo=timezone.utc) + shift
    end = datetime.combine(to, time.min, tzinfo=timezone.utc) + shift + timedelta(days=1)
    conv_filters = [Conversation.client_id == client.id, Conversation.channel != PLAYGROUND]
    # Imported archives did not start or resolve a case in this inbox.
    conv_filters.append(or_(Conversation.social_channel_id.is_(None), exists(
        select(Message.id).where(Message.conversation_id == Conversation.id,
            Message.kind == "message", Message.is_historical.is_(False)).correlate(Conversation))))
    if channel:
        conv_filters.append(Conversation.channel == channel)
    if assignee_id:
        conv_filters.append(Conversation.assignee_id == assignee_id)
    if team_id:
        conv_filters.append(Conversation.team_id == team_id)

    def local_day(column):
        return func.date(column - literal(shift, Interval))

    started_day = local_day(Conversation.created_at)
    started_rows = db.execute(
        select(started_day, func.count())
        .where(*conv_filters, Conversation.created_at >= start, Conversation.created_at < end)
        .group_by(started_day)
    ).all()
    resolved_day = local_day(Conversation.resolved_at)
    resolved_rows = db.execute(
        select(resolved_day, func.count())
        .where(*conv_filters, Conversation.resolved_at >= start, Conversation.resolved_at < end)
        .group_by(resolved_day)
    ).all()
    handoffs, ai_resolved = db.execute(
        select(
            func.count().filter(Conversation.taken_over_at.is_not(None)),
            func.count().filter(Conversation.status == "resolved", Conversation.taken_over_at.is_(None)),
        ).where(*conv_filters, Conversation.created_at >= start, Conversation.created_at < end)
    ).one()

    human_reply = and_(Message.role == "assistant", Message.sender_type == "human")
    ai_reply = and_(Message.role == "assistant", Message.sender_type != "human")
    message_filters = [
        *conv_filters,
        Message.kind == "message",
        Message.is_historical.is_(False),
        Message.created_at >= start,
        Message.created_at < end,
    ]
    message_day = local_day(Message.created_at)
    message_rows = db.execute(
        select(
            message_day,
            func.count().filter(Message.role == "user"),
            func.count().filter(ai_reply),
            func.count().filter(human_reply),
        )
        .select_from(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(*message_filters)
        .group_by(message_day)
    ).all()

    days = {from_ + timedelta(days=i): ReportDay(date=from_ + timedelta(days=i)) for i in range((to - from_).days + 1)}
    for day, count in started_rows:
        if day in days:
            days[day].started = count
    for day, count in resolved_rows:
        if day in days:
            days[day].resolved = count
    for day, inbound_count, ai_count, human_count in message_rows:
        if day in days:
            days[day].inbound, days[day].ai_replies, days[day].human_replies = inbound_count, ai_count, human_count
    inbound = sum(d.inbound for d in days.values())
    ai_replies = sum(d.ai_replies for d in days.values())
    human_replies = sum(d.human_replies for d in days.values())

    channel_rows = db.execute(
        select(Conversation.channel, func.count())
        .where(*conv_filters, Conversation.created_at >= start, Conversation.created_at < end)
        .group_by(Conversation.channel)
        .order_by(func.count().desc())
    ).all()

    active_contacts = db.scalar(
        select(func.count(func.distinct(Conversation.contact_id))).where(
            *conv_filters,
            Conversation.contact_id.is_not(None),
            Conversation.created_at >= start,
            Conversation.created_at < end,
        )
    )
    open_now = db.scalar(
        select(func.count()).select_from(Conversation).where(*conv_filters, Conversation.status != "resolved")
    )
    avg_first_reply = db.scalar(
        select(func.avg(func.extract("epoch", Conversation.first_reply_at - Conversation.created_at))).where(
            *conv_filters,
            Conversation.first_reply_at.is_not(None),
            Conversation.created_at >= start,
            Conversation.created_at < end,
        )
    )
    avg_resolution = db.scalar(
        select(func.avg(func.extract("epoch", Conversation.resolved_at - Conversation.created_at))).where(
            *conv_filters,
            Conversation.resolved_at >= start,
            Conversation.resolved_at < end,
        )
    )

    users = db.execute(
        select(PortalUser.id, PortalUser.name, PortalUser.availability).where(PortalUser.client_id == client.id)
    ).all()
    replies_by_user = dict(
        db.execute(
            select(Message.portal_user_id, func.count())
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                *conv_filters,
                Message.kind == "message",
                human_reply,
                Message.portal_user_id.is_not(None),
                Message.is_historical.is_(False),
                Message.created_at >= start,
                Message.created_at < end,
            )
            .group_by(Message.portal_user_id)
        ).all()
    )
    assigned_by_user = dict(
        db.execute(
            select(Conversation.assignee_id, func.count())
            .where(
                *conv_filters,
                Conversation.assignee_id.is_not(None),
                Conversation.assigned_at >= start,
                Conversation.assigned_at < end,
            )
            .group_by(Conversation.assignee_id)
        ).all()
    )
    open_by_user = dict(
        db.execute(
            select(Conversation.assignee_id, func.count())
            .where(
                *conv_filters,
                Conversation.assignee_id.is_not(None),
                Conversation.status != "resolved",
            )
            .group_by(Conversation.assignee_id)
        ).all()
    )
    agents = sorted(
        (
            ReportAgentRow(
                name=name or "",
                availability=availability,
                replies=replies_by_user.get(user_id, 0),
                assigned=assigned_by_user.get(user_id, 0),
                open_now=open_by_user.get(user_id, 0),
            )
            for user_id, name, availability in users
            if not assignee_id or user_id == assignee_id
        ),
        key=lambda row: (-row.replies, -row.assigned, row.name),
    )

    return PortalReport(
        started=sum(d.started for d in days.values()),
        resolved=sum(d.resolved for d in days.values()),
        open_now=open_now or 0,
        inbound_messages=inbound,
        human_replies=human_replies,
        ai_replies=ai_replies,
        active_contacts=active_contacts or 0,
        agents_online=sum(1 for _, _, availability in users if availability == "online"),
        handoffs=handoffs,
        ai_resolved=ai_resolved,
        avg_first_reply_seconds=float(avg_first_reply) if avg_first_reply is not None else None,
        avg_resolution_seconds=float(avg_resolution) if avg_resolution is not None else None,
        by_day=list(days.values()),
        by_channel=[ReportChannelRow(channel=channel, started=count) for channel, count in channel_rows],
        by_agent=agents,
    )


async def _send_template_to(db: Session, client: Client, to: str, payload: TemplateSend, channel: WhatsAppCloudChannel | None) -> tuple[str | None, str, list[dict] | None]:
    """Send the template from ``channel`` and return (external id, text as the person reads it, its buttons)."""
    if channel is None:
        raise HTTPException(status_code=409, detail="This conversation's WhatsApp API number no longer exists")
    token, waba_id = template_credentials(db, client, channel)
    approved = next(
        (t for t in await list_templates(token, waba_id)
         if t["name"] == payload.name and t["language"] == payload.language and t["status"] == "APPROVED"),
        None,
    )
    if not approved:
        raise HTTPException(status_code=409, detail="That template is not approved for this language")
    components = send_components(
        approved,
        body_values=payload.variables,
        header_value=payload.header_value,
        location=payload.location.model_dump() if payload.location else None,
        button_values=payload.button_values,
    )
    external_id = await send_template(
        token, channel.phone_number_id, to, name=payload.name, language=payload.language, components=components
    )
    return external_id, rendered_text(approved, body_values=payload.variables, header_value=payload.header_value), message_buttons(approved)


@router.post("/{slug}/contacts/{contact_id}/conversations", response_model=ConversationDetail, status_code=status.HTTP_201_CREATED)
async def portal_start_conversation(
    slug: str,
    contact_id: uuid.UUID,
    payload: ConversationStart,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    """Write to a contact first. On the Cloud API that means an approved
    template; on the QR line any text goes. The new conversation is the
    sender's, so the AI does not answer when the person replies."""
    contact = _portal_contact(db, client, contact_id)
    if not contact.phone:
        raise HTTPException(status_code=409, detail="This contact has no phone number")
    cloud, qr = _cloud_channel(db, client, payload.channel_id), _qr_channel(db, client, payload.channel_id)
    channel_name = payload.channel or ("whatsapp_cloud" if cloud and cloud.is_enabled else "whatsapp" if qr and qr.is_enabled else None)
    if channel_name == "whatsapp_cloud" and cloud and cloud.is_enabled:
        if not payload.template:
            raise HTTPException(status_code=422, detail="Starting a conversation on the WhatsApp API takes an approved template")
        fk_field, channel_row, external_chat_id = "whatsapp_cloud_channel_id", cloud, contact.phone
    elif channel_name == "whatsapp" and qr and qr.is_enabled:
        if not (payload.text or "").strip():
            raise HTTPException(status_code=422, detail="Write the message to send")
        fk_field, channel_row, external_chat_id = "whatsapp_channel_id", qr, f"{contact.phone}@s.whatsapp.net"
    else:
        raise HTTPException(status_code=409, detail="This business has no WhatsApp line to send from")

    fk_column = getattr(Conversation, fk_field)
    existing = db.scalar(
        select(Conversation).where(
            fk_column == channel_row.id, Conversation.external_chat_id == external_chat_id, Conversation.status != "resolved"
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="This contact already has an open conversation on that line")

    now = now_utc()
    conversation = Conversation(
        agency_id=channel_row.agency_id,
        client_id=client.id,
        agent_id=channel_row.agent_id,
        channel=channel_name,
        external_chat_id=external_chat_id,
        contact_id=contact.id,
        contact_name=contact.name or None,
        title=display_name(contact)[:240],
        mode="human",
        taken_over_at=now,
        assignee_id=user.id if user else None,
        assigned_at=now if user else None,
        **{fk_field: channel_row.id},
    )
    db.add(conversation)
    db.flush()

    buttons = None
    if channel_name == "whatsapp_cloud":
        external_message_id, text, buttons = await _send_template_to(db, client, contact.phone, payload.template, channel_row)
    else:
        text = payload.text.strip()
        external_message_id = await send_channel_message(db, conversation, text)
    record_activity(db, conversation, "started", actor=sender_name)
    db.add(
        Message(
            conversation_id=conversation.id,
            role="assistant",
            content=text,
            llm_content=with_reply_buttons(text, buttons) if buttons else None,
            buttons=buttons,
            sender_type="human",
            sender_name=sender_name,
            portal_user_id=user.id if user else None,
            external_message_id=external_message_id,
        )
    )
    from ..services.phone_handover import cancel_phone_pause
    cancel_phone_pause(conversation)
    note_reply(conversation)
    conversation.updated_at = now_utc()
    db.commit()
    return _present(_detail(db, client, conversation.id))


@router.post("/{slug}/conversations/{conversation_id}/reply-template", response_model=ConversationDetail)
async def portal_reply_template(
    slug: str,
    conversation_id: uuid.UUID,
    payload: TemplateSend,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    """Reach a person again after the window closed."""
    conversation = _detail(db, client, conversation_id)
    _require_open_conversation(conversation)
    if conversation.mode != "human":
        raise HTTPException(status_code=409, detail="Take control of the conversation before replying")
    if conversation.channel != "whatsapp_cloud" or not conversation.external_chat_id:
        raise HTTPException(status_code=409, detail="Templates only exist on the WhatsApp API line")
    if conversation.phone_pause_until is not None:
        set_mode(db, conversation, "human")
        db.commit()
    external_message_id, text, buttons = await _send_template_to(
        db, client, conversation.external_chat_id, payload, _cloud_channel(db, client, conversation.whatsapp_cloud_channel_id)
    )
    db.add(
        Message(
            conversation_id=conversation.id,
            role="assistant",
            content=text,
            llm_content=with_reply_buttons(text, buttons) if buttons else None,
            buttons=buttons,
            sender_type="human",
            sender_name=sender_name,
            portal_user_id=user.id if user else None,
            external_message_id=external_message_id,
        )
    )
    from ..services.phone_handover import cancel_phone_pause
    cancel_phone_pause(conversation)
    note_reply(conversation)
    conversation.updated_at = now_utc()
    db.commit()
    return _present(_detail(db, client, conversation_id))


@router.get("/{slug}/conversations/summary", response_model=PortalInboxSummary)
def portal_inbox_summary(
    slug: str,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    return _inbox_summary(db, client, user)


def _inbox_summary(db: Session, client: Client, user: PortalUser | None) -> dict:
    """Counts behind the list's switches and chips, computed the same way the
    list is so a badge never promises something the filter does not show."""
    unread_exists = (
        select(Message.id)
        .where(
            Message.conversation_id == Conversation.id,
            Message.sender_type == "visitor",
            Message.is_historical.is_(False),
            or_(Conversation.operator_read_at.is_(None), Message.created_at > Conversation.operator_read_at),
        )
        .exists()
    )
    live = Conversation.archived_at.is_(None)
    is_open = and_(Conversation.status == "open", live)
    is_human = Conversation.mode == "human"
    is_mine = Conversation.assignee_id == (user.id if user else None)
    concerns_me = or_(Conversation.assignee_id.is_(None), is_mine)
    row = db.execute(
        select(
            func.count().filter(is_open).label("open"),
            func.count().filter(Conversation.status == "resolved", live).label("resolved"),
            func.count().filter(Conversation.archived_at.is_not(None)).label("archived"),
            func.count().filter(is_open, is_human).label("human"),
            func.count().filter(is_open, Conversation.mode == "ai").label("ai"),
            func.count().filter(is_open, is_human, concerns_me, unread_exists).label("unread"),
            func.count().filter(is_open, is_mine).label("mine"),
            func.count().filter(is_open, is_human, Conversation.assignee_id.is_(None)).label("unassigned"),
        )
        .select_from(Conversation)
        .outerjoin(Contact, Contact.id == Conversation.contact_id)
        .where(Conversation.client_id == client.id, Conversation.channel != PLAYGROUND, Contact.blocked_at.is_(None))
    ).one()
    return {
        "open": row.open, "resolved": row.resolved, "archived": row.archived, "human": row.human, "ai": row.ai,
        "unread": row.unread, "mine": row.mine, "unassigned": row.unassigned,
    }


@router.post("/{slug}/conversations/archive-resolved", dependencies=[Depends(require_permission(INBOX_DELETE))], response_model=BulkResult)
def portal_archive_resolved(
    slug: str,
    client: Client = Depends(_portal_client),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    """Move every resolved conversation of the portal to the archive.

    Open ones are being handled and stay where they are.
    """
    rows = db.scalars(
        select(Conversation).where(
            Conversation.client_id == client.id,
            Conversation.channel != PLAYGROUND,
            Conversation.status == "resolved",
            Conversation.archived_at.is_(None),
        )
    ).all()
    for conversation in rows:
        set_archived(db, conversation, True, actor=sender_name)
    db.commit()
    return {"count": len(rows)}


@router.post("/{slug}/conversations/delete-archived", dependencies=[Depends(require_permission(INBOX_DELETE))], response_model=BulkResult)
def portal_delete_archived(
    slug: str,
    payload: ConversationSelection | None = None,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    """Delete archived conversations, messages included. Final.

    With ``ids`` only those are deleted (and only the archived ones among
    them); without, the whole archive goes.
    """
    query = select(Conversation).where(Conversation.client_id == client.id, Conversation.archived_at.is_not(None))
    if payload and payload.ids is not None:
        query = query.where(Conversation.id.in_(payload.ids))
    rows = db.scalars(query).all()
    for conversation in rows:
        db.delete(conversation)
    db.commit()
    return {"count": len(rows)}


@router.patch("/{slug}/conversations/{conversation_id}/archive", dependencies=[Depends(require_permission(INBOX_DELETE))], response_model=ConversationDetail)
def portal_archive(
    slug: str,
    conversation_id: uuid.UUID,
    payload: ConversationArchiveUpdate,
    client: Client = Depends(_portal_client),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    if set_archived(db, conversation, payload.archived, actor=sender_name):
        db.commit()
    return _present(_detail(db, client, conversation_id))


@router.delete("/{slug}/conversations/{conversation_id}", dependencies=[Depends(require_permission(INBOX_DELETE))], status_code=status.HTTP_204_NO_CONTENT)
def portal_delete_conversation(
    slug: str, conversation_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)
):
    """Delete one conversation for good. Only from the archive, so nothing
    disappears from an inbox in a single step."""
    conversation = _detail(db, client, conversation_id)
    if conversation.archived_at is None:
        raise HTTPException(status_code=409, detail="Archive the conversation before deleting it")
    db.delete(conversation)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{slug}/conversations/{conversation_id}", response_model=ConversationDetail)
def portal_conversation(slug: str, conversation_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    return _present(_detail(db, client, conversation_id))


@router.get("/{slug}/conversations/{conversation_id}/summary", response_model=ConversationSummaryOut)
def portal_conversation_summary(slug: str, conversation_id: uuid.UUID, client: Client = Depends(_portal_client), db: Session = Depends(get_db)):
    """The stored summary, if anyone asked for one. Reading it costs nothing."""
    return summary_out(db, _detail(db, client, conversation_id))


@router.post("/{slug}/conversations/{conversation_id}/summary", response_model=ConversationSummaryOut)
async def portal_summarize_conversation(
    slug: str,
    conversation_id: uuid.UUID,
    payload: ConversationSummaryRequest,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    db: Session = Depends(get_db),
):
    """Write the summary with the conversation agent's model, billed like a reply.
    Returns the stored one without calling the model when nothing new arrived."""
    conversation = _detail(db, client, conversation_id)
    try:
        return await summarize(db, conversation, payload.language, requested_by=user and (user.name or user.email))
    except SummaryUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - a provider error reads as a message, not a 500
        logger.warning("Summary failed for conversation %s: %s", conversation_id, exc)
        raise HTTPException(status_code=502, detail="The summary could not be written. Try again in a moment.") from exc


@router.patch("/{slug}/conversations/{conversation_id}/mode", response_model=ConversationDetail)
def portal_mode(
    slug: str,
    conversation_id: uuid.UUID,
    payload: ConversationModeUpdate,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    try:
        changed = set_mode(db, conversation, payload.mode, actor=sender_name, user=user)
    except ConversationClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if changed:
        db.commit()
    return _present(_detail(db, client, conversation_id))


@router.patch("/{slug}/conversations/{conversation_id}/team", response_model=ConversationDetail)
async def portal_set_conversation_team(
    slug: str,
    conversation_id: uuid.UUID,
    payload: ConversationTeamUpdate,
    client: Client = Depends(_portal_client),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    team = get_team(db, client, payload.team_id) if payload.team_id else None
    try:
        changed = set_team(db, conversation, team, actor=sender_name)
    except ConversationClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    routed = None
    if changed and team and conversation.mode == "human" and conversation.assignee_id is None:
        routed = route_conversation(db, conversation, actor=sender_name)
    db.commit()
    if routed:
        await notify_assigned(db, conversation, routed, sender_name)
    return _present(_detail(db, client, conversation_id))


@router.post("/{slug}/conversations/{conversation_id}/assignment", response_model=ConversationDetail)
async def portal_assign(
    slug: str,
    conversation_id: uuid.UUID,
    payload: ConversationAssignmentUpdate,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    if not payload.assignee_id:
        # A conversation is either the AI's or a person's. To let go of it,
        # hand it back to the AI rather than leaving it without an owner.
        raise HTTPException(status_code=422, detail="Choose a person, or return the conversation to the AI")
    assignee = db.scalar(
        select(PortalUser).where(
            PortalUser.id == payload.assignee_id, PortalUser.client_id == client.id, PortalUser.is_active.is_(True)
        )
    )
    if not assignee:
        raise HTTPException(status_code=404, detail="That person is not part of this portal")
    try:
        changed = assign(db, conversation, assignee, actor=sender_name, actor_user=user)
    except ConversationClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if changed:
        db.commit()
        if assignee and (not user or assignee.id != user.id):
            await notify_assigned(db, conversation, assignee, sender_name)
    return _present(_detail(db, client, conversation_id))


@router.patch("/{slug}/conversations/{conversation_id}/status", response_model=ConversationDetail)
def portal_status(
    slug: str,
    conversation_id: uuid.UUID,
    payload: ConversationStatusUpdate,
    client: Client = Depends(_portal_client),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    try:
        changed = set_status(db, conversation, payload.status, actor=sender_name)
    except ConversationClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if changed:
        db.commit()
    return _present(_detail(db, client, conversation_id))


@router.get("/{slug}/conversations/{conversation_id}/attachments/{attachment_id}")
async def portal_attachment(
    slug: str,
    conversation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    playback_format: str | None = Query(default=None, alias="format", pattern="^m4a$"),
    portal_access_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    def load_attachment():
        # Keep authentication and reads in one worker, so no connection is held
        # between worker invocations when concurrent downloads fill the pool.
        try:
            client = _portal_client(slug, portal_access_token, authorization, db)
            conversation = db.scalar(select(Conversation).where(
                Conversation.id == conversation_id, Conversation.client_id == client.id,
            ))
            if not conversation:
                raise HTTPException(status_code=404, detail="Conversation not found")
            return conversation_attachment(db, conversation, attachment_id)
        finally:
            # Bytes are loaded already. Release before conversion or response IO.
            db.close()

    # Synchronous database IO must not block other requests on the event loop.
    attachment = await run_in_threadpool(load_attachment)
    if playback_format is None:
        return attachment_response(attachment)
    if attachment.kind != "audio":
        raise HTTPException(status_code=422, detail="Playback conversion is only available for audio")
    from ..services.audio import to_native_audio

    converted = await to_native_audio(attachment.data)
    if converted is None:
        raise HTTPException(status_code=422, detail="This audio could not be prepared for playback")
    return Response(
        content=converted,
        media_type="audio/mp4",
        headers={
            "Cache-Control": "private, max-age=3600",
            "Vary": "Origin",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": 'inline; filename="voice-note.m4a"',
        },
    )


@router.post("/{slug}/conversations/{conversation_id}/reply-media", response_model=ConversationDetail)
async def portal_reply_media(
    slug: str,
    conversation_id: uuid.UUID,
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    _require_open_conversation(conversation)
    if conversation.mode != "human":
        raise HTTPException(status_code=409, detail="Take control of the conversation before replying")
    _require_open_window(db, conversation)
    await store_operator_media_reply(
        db, conversation, file=file, caption=caption, sender_name=sender_name, portal_user_id=user.id if user else None
    )
    return _present(_detail(db, client, conversation_id))


@router.post("/{slug}/conversations/{conversation_id}/reply", response_model=ConversationDetail)
async def portal_reply(
    slug: str,
    conversation_id: uuid.UUID,
    payload: SendMessageRequest,
    client: Client = Depends(_portal_client),
    user: PortalUser | None = Depends(_portal_user),
    sender_name: str = Depends(_sender_name),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    _require_open_conversation(conversation)
    if conversation.mode != "human":
        raise HTTPException(status_code=409, detail="Take control of the conversation before replying")
    _require_open_window(db, conversation)
    if conversation.channel in SOCIAL_PROVIDERS:
        from ..services.social_delivery import queue_message
        if payload.quoted_message_id:
            raise HTTPException(status_code=422, detail="Quoted replies are not supported by this channel.")
        message = Message(conversation_id=conversation.id, role="assistant", content=payload.content.strip(),
            sender_type="human", sender_name=sender_name, portal_user_id=user.id if user else None)
        db.add(message)
        queue_message(db, conversation, message)
        conversation.updated_at = now_utc()
        db.commit()
        return _present(_detail(db, client, conversation_id))
    if conversation.phone_pause_until is not None:
        set_mode(db, conversation, "human")
        db.commit()
    quoted_id, quoted_external = resolve_quote(db, conversation, payload.quoted_message_id)
    external_message_id = await send_channel_message(
        db, conversation, payload.content.strip(), quoted_external_id=quoted_external
    )
    db.add(
        Message(
            conversation_id=conversation.id,
            role="assistant",
            content=payload.content.strip(),
            sender_type="human",
            sender_name=sender_name,
            portal_user_id=user.id if user else None,
            external_message_id=external_message_id,
            quoted_message_id=quoted_id,
        )
    )
    from ..services.phone_handover import cancel_phone_pause
    cancel_phone_pause(conversation)
    note_reply(conversation)
    conversation.updated_at = now_utc()
    db.commit()
    return _present(_detail(db, client, conversation_id))


@router.post(
    "/{slug}/conversations/{conversation_id}/messages/{message_id}/reaction", response_model=ConversationDetail
)
async def portal_react(
    slug: str,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    payload: ReactionRequest,
    client: Client = Depends(_portal_client),
    db: Session = Depends(get_db),
):
    conversation = _detail(db, client, conversation_id)
    _require_open_conversation(conversation)
    if conversation.mode != "human":
        raise HTTPException(status_code=409, detail="Take control of the conversation before reacting")
    target = db.scalar(select(Message).where(Message.id == message_id, Message.conversation_id == conversation.id))
    if not target:
        raise HTTPException(status_code=404, detail="Message not found")
    if target.role != "user":
        raise HTTPException(status_code=409, detail="Reactions go on the customer's messages")
    emoji = payload.emoji.strip()
    await deliver_reaction(db, conversation, target, emoji)
    target.reaction = emoji or None
    db.commit()
    return _present(_detail(db, client, conversation_id))
