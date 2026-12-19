from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


APP_DIR = Path(__file__).resolve().parents[1]   # apps/api
REPO_ROOT = Path(__file__).resolve().parents[3]  # monorepo root (used for a shared local .env)


class Settings(BaseSettings):
    app_name: str = "OpenLivery API"
    database_url: str = "postgresql+psycopg://openlivery:openlivery@localhost:5432/openlivery"
    secret_key: str = "dev-local-change-this-key-please"
    encryption_key: str = "dev-local-change-this-key-too"
    frontend_url: str = "http://localhost:3000"
    access_token_minutes: int = 60 * 24 * 7
    # Session cookie flags. Defaults suit local HTTP; set cookie_secure=true (and
    # cookie_samesite=none when the frontend and API are on different sites)
    # behind HTTPS in production.
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    # Rate limiting on public/unauthenticated endpoints (per client IP). Disable
    # only for tests or when a proxy in front already enforces limits.
    rate_limit_enabled: bool = True
    # SSRF guard for agent HTTP tools: URLs resolving to private/loopback
    # addresses are rejected. Enable only on self-hosted deployments that need
    # tools to reach internal services.
    tools_allow_private_urls: bool = False
    storage_dir: Path = APP_DIR / "storage"
    backend_url: str = "http://localhost:8000"
    whatsapp_bridge_url: str = "http://localhost:3101"
    whatsapp_bridge_token: str = "dev-local-change-this-bridge-token"
    # Meta Graph API root used by the WhatsApp Cloud API channel; override to
    # point at a mock server in tests.
    meta_graph_base_url: str = "https://graph.facebook.com/v23.0"
    # The Meta app the WhatsApp Cloud API tokens belong to. Only needed to
    # upload the sample file of a template header: Meta files uploads under
    # the app, not the business account.
    whatsapp_app_id: str = ""
    @property
    def billing_prepaid_table(self) -> dict[int, float]:
        """Prepaid terms as {months: discount percent}, parsed from the two
        hyphenated dials above; pairs that fail to parse are skipped."""
        terms = [part.strip() for part in self.billing_prepaid_terms.split(",")]
        discounts = [part.strip() for part in self.billing_prepaid_discounts.split(",")]
        table: dict[int, float] = {}
        for term, discount in zip(terms, discounts, strict=False):
            try:
                months, percent = int(term), float(discount)
            except ValueError:
                continue
            if months > 0 and percent >= 0:
                table[months] = percent
        return table or {1: 0.0}

    # Speech-to-text models offered for the audio capability. OpenRouter serves
    # them through its audio endpoint but lists them nowhere its API exposes,
    # so the offer is declared here; every other model is read live.
    transcription_models: str = "openai/gpt-4o-mini-transcribe,openai/gpt-4o-transcribe,openai/gpt-transcribe"
    # Official messaging APIs. App credentials remain on the server.
    social_graph_version: str = "v25.0"
    social_worker_enabled: bool = True
    social_worker_interval_seconds: float = 2.0
    instagram_app_id: str = ""
    instagram_app_secret: str = ""
    instagram_webhook_verify_token: str = ""
    instagram_human_agent_enabled: bool = False
    messenger_app_id: str = ""
    messenger_app_secret: str = ""
    messenger_webhook_verify_token: str = ""
    messenger_human_agent_enabled: bool = False
    messenger_login_config_id: str = ""
    # Public HTTPS origin; defaults to frontend_url when left empty.
    social_public_url: str = ""
    # Public HTTPS origin ElevenLabs calls during a phone call (who is
    # calling, the agent's tools) and when one ends; defaults to frontend_url
    # when left empty.
    phone_public_url: str = ""
    social_oauth_state_minutes: int = 10

    # Conversations the AI is answering resolve themselves after this many
    # hours without a message from either side. Conversations a person took
    # over are never closed automatically: only that person decides. 0 disables.
    auto_resolve_after_hours: float = 24.0
    # How often due inactivity follow-ups are sent, in seconds. They are an
    # agent setting; this only paces the timer that sends them. 0 disables it.
    follow_up_sweep_seconds: float = 60.0

    # Push notifications for the mobile app. "none" (the default) sends nothing
    # and needs no account with anyone; "webhook" POSTs each event to
    # push_webhook_url so you can route it through whatever you already use.
    # Deployments may register further providers at startup — see
    # app/services/notifications.py and docs/push-notifications.md.
    push_provider: str = "none"
    push_webhook_url: str = ""
    push_webhook_secret: str = ""
    # Web push for the portal needs no provider, only a VAPID key pair the
    # deployment owns: `python -m app.webpush_keys` prints one. Empty leaves
    # browsers out; the mobile provider above is independent of it. The
    # subject is who the browser vendors may contact about this sender.
    push_webpush_private_key: str = ""
    push_webpush_subject: str = ""

    # Billing through Poketo (IDR invoices, QRIS/VA/card). Disabled until the
    # deployment turns it on and sets both secrets: the sandbox key is
    # "sk_test_...", the live key "sk_live_...", and the webhook signing
    # secret starts with "whsec_". When disabled, no usage is debited and the
    # invoice endpoint answers 503.
    billing_enabled: bool = False
    poketo_api_base_url: str = "https://poketo.id/api/v1"
    poketo_secret_key: str = ""
    poketo_webhook_secret: str = ""
    # Conversion applied to each reply's reported USD cost before it is
    # debited from the client's rupiah wallet.
    billing_usd_idr_rate: float = 16000.0
    billing_markup_percent: float = 30.0
    # Conversion for the paid SapaAI tiers (Pro and Max). Internal only: the
    # portal never displays this rate.
    sapa_usd_idr_rate: float = 20000.0
    # Subscription invoices, per billing tier. A subscription payment gives
    # access for this many calendar months (the same date next month, clamped
    # to the last day when the month is shorter) and grants the tier's AI
    # credit (the rest of the amount is the platform fee, credited to no
    # balance). The complete tier's price keeps the historical setting name.
    billing_subscription_months: int = 1
    billing_subscription_price_idr: int = 299000
    billing_essential_price_idr: int = 199000
    billing_essential_credit_idr: int = 50000
    billing_complete_credit_idr: int = 100000
    # Prepaid terms (paid in full up front) and their platform-fee discounts:
    # months each term buys, hyphenated, in the same field shape as the
    # transcription models above. The AI credit is never discounted.
    billing_prepaid_terms: str = "1,3,6,12"
    billing_prepaid_discounts: str = "0,5,10,15"
    # One-time PMS integration setup fee; credits no balance and extends no
    # paid period.
    billing_pms_setup_price_idr: int = 250000
    # Self-service hotels start on a free trial instead of paying on day one:
    # this many days of access plus the AI credit below, granted once when
    # the hotel signs up. Zero days turns the trial off.
    billing_trial_days: int = 14
    billing_trial_credit_idr: int = 20000

    # Where the portal's people can get a mobile app for it, if the deployment
    # publishes one: the store pages, shown as the stores' own badges on the
    # portal's sign-in page and under Preferences. Empty shows nothing.
    portal_ios_app_url: str = ""
    portal_android_app_url: str = ""
    # What a client's own portal domain must point at on this deployment: the
    # host its gateway answers on, e.g. "app.youragency.com". The client page
    # shows it as the value of the CNAME record; empty shows a placeholder and
    # the note that the multi-domain gateway has to be enabled first.
    portal_domain_cname_target: str = ""

    # Optional wildcard portal hosting: when set (e.g. "sapastay.ai.id"),
    # a request to <portal_slug>.<this domain> resolves to that client's
    # portal, so sign-ups land on their own subdomain. Requires a wildcard
    # DNS record for *.<domain> pointing at this server and a wildcard TLS
    # certificate in front of it; empty disables the fallback.
    portal_wildcard_base_domain: str = ""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", APP_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
