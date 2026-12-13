# Deploying on Coolify + Neon, billing with Midtrans

This guide is the deployment this fork is maintained for: one VPS running
[Coolify](https://coolify.io), Postgres on [Neon](https://neon.tech), source
in your own GitHub fork, and client billing (subscription + wallet top-up)
through [Midtrans](https://midtrans.com) Snap invoices (QRIS, virtual account, e-wallet, card).

## Why this base repository

| Requirement | `sarrazola/openlivery` (chosen, MIT) | Alternatives considered |
|---|---|---|
| Neon | Plain Postgres + Alembic; embeddings are portable JSON, no pgvector or vendor extensions | wacrm and whatsapp-receptionist are built on Supabase Auth/Storage/RLS; Neon is not a drop-in there |
| Coolify/VPS | Ships `docker-compose.yml` (Caddy gateway, healthchecks); the Easypanel variant proved the single-domain PaaS pattern this guide follows | Chatwoot-class stacks are far heavier to run per deployment |
| Multi-client selling | One installation = the agency (you); each hotel/villa is a client workspace with its own portal, agents, and channels | wacrm's model is one installation per customer |
| Metered AI | Every reply already records tokens and reported USD cost (`UsageRecord`, Reports) — billing debits that record | Billing would have to be built from zero elsewhere |
| PMS (optional) | Per-agent HTTP tools call any REST endpoint; an availability API is configuration, not code | Custom integrations per platform otherwise |
| Payments | Midtrans module added in this fork (`/api/billing/*`, migrations 0063–0065) | whatsapp-receptionist ships Stripe (weak for Indonesian QRIS/VA) |

The MIT license permits commercial use and modification; keep the upstream
`LICENSE` and copyright notice in the fork.

## 1. Neon database

1. Create a Neon project and database (e.g. `openlivery`).
2. Copy the **pooled** connection string. SQLAlchemy needs the psycopg
   dialect, so rewrite the scheme only:

   ```
   postgresql://user:pass@ep-x-pooler.region.aws.neon.tech/dbname?sslmode=require
   → postgresql+psycopg://user:pass@ep-x-pooler.region.aws.neon.tech/dbname?sslmode=require
   ```

3. Keep `sslmode=require`; without it psycopg negotiates no TLS.
4. Optional but recommended: create the production database on the `main`
   branch and test deploys against a child branch (Neon branches are cheap
   point-in-time copies, which also makes pre-migration snapshots trivial).
5. The API runs `alembic upgrade head` on start, so no manual migration step
   is needed — but take a branch/snapshot before a deploy that changes schema.

The WhatsApp bridge does **not** use Neon by default: its whatsmeow session
store defaults to a SQLite file (`file:/data/whatsmeow.db`) on the
`whatsapp_data` volume. Live sessions are stateful, and a transaction-pooled
endpoint is a poor fit for them. If you prefer Postgres for the store, set
`WHATSAPP_STORE_URL` to a Neon **direct** (non-pooled) URL ending in
`?sslmode=require&search_path=whatsmeow`.

## 2. GitHub fork

1. Fork `sarrazola/openlivery` to your GitHub account.
2. Clone your fork; keep the original as a remote for updates:

   ```bash
   git clone https://github.com/<you>/openlivery.git
   cd openlivery
   git remote add upstream https://github.com/sarrazola/openlivery.git
   git config core.hooksPath .githooks
   ```

3. Work on `main` (Coolify deploys it) or deploy a dedicated branch. To sync
   upstream fixes: `git fetch upstream && git merge upstream/main`, resolve,
   push. Never force-push a branch Coolify has deployed.
4. Keep the upstream `LICENSE` file untouched.

## 3. Coolify application

1. In Coolify: **+ New → Docker Compose**, point it at your fork, branch
   `main`, and set the Compose file path to `docker-compose.coolify.yml`.
2. Add the environment variables from `.env.coolify.example` in the Coolify
   UI. In particular: `NEON_DATABASE_URL`, `FRONTEND_URL` (public HTTPS
   origin), and the three secrets. `ENCRYPTION_KEY` must never change after
   the first deploy — it decrypts stored AI keys and WhatsApp sessions.
3. Attach your domain (with HTTPS) to the **`proxy` service only**, port 80.
   Coolify's own proxy terminates TLS in front of the bundled Caddy gateway,
   which routes `/api/*` to the API and everything else to the web app.
   Leave `api`, `web`, and `whatsapp` without domains.
   Optional per-hotel subdomains: set `PORTAL_WILDCARD_BASE_DOMAIN` to your
   base domain, publish one DNS-only wildcard A record (`*.<base>` → this
   server; that one label per record also covers the `app.` host's `www.`
   companion record Coolify checks), and attach `https://*.<base>` to the
   `proxy` service with a wildcard certificate from your DNS provider via
   DNS-01 (a Cloudflare API token with Zone > DNS > Edit for the zone is
   the usual route). `<portal-slug>.<base>` then resolves to that client's
   portal, and sign-ups are redirected to billing on their subdomain;
   reserved labels (`app`, `www`, `api`, `mail`, `portal`, `signup`,
   `login`) never resolve as portals.
4. Deploy. First boot creates the schema on Neon through Alembic. Named
   volumes `backend_storage` and `whatsapp_sessions` persist on the VPS — back
   them up like any other state (losing `whatsapp_sessions` only means clients
   re-scan a QR code, but plan for it).
5. Open the domain and complete first-run setup: it creates your agency and
   owner account, then public registration closes permanently.

Building from the fork (rather than pulling upstream images) is deliberate:
billing changes ship with the repository.

## 4. AI provider

Agents answer through the agency-level provider connection configured in the
UI (OpenRouter-compatible `{base_url}/chat/completions`, model chosen per
agent). That key is yours as the operator — clients never hold an AI key.
Per-reply token counts and the provider-reported USD cost land in
`UsageRecord`, which is what billing prices from (Reports shows the same
numbers per client).

## 5. Midtrans billing

Start in the Midtrans sandbox; switch to production only after the checklist
passes. Transactions are created with Snap (server-side, Server Key as
Basic-auth username) and settled through the signed HTTP notification.

1. In the Midtrans sandbox dashboard: copy the Server Key
   (`SB-Mid-server-…`, Settings → Access Keys) and the Signature Secret Key
   (eye icon next to it; since 28 Oct 2026 the two are separate keys, while
   untouched default keys share one value — our handler accepts a signature
   made with either). Register the Payment Notification URL
   `https://<your-domain>/api/billing/webhooks/midtrans` under
   Settings → Configuration. The URL must be reachable from the public
   internet over HTTPS.
2. In Coolify set `MIDTRANS_SERVER_KEY`, `MIDTRANS_SIGNATURE_SECRET_KEY`
   (leave empty while the default key pair is untouched),
   `MIDTRANS_API_BASE_URL=https://app.sandbox.midtrans.com`, and
   `BILLING_ENABLED=true`, plus the commercial dials:
   `BILLING_USD_IDR_RATE` (USD→IDR conversion), `BILLING_MARKUP_PERCENT`
   (margin over the provider-reported cost), `BILLING_SUBSCRIPTION_PRICE_IDR`
   (complete tier), `BILLING_ESSENTIAL_PRICE_IDR`,
   `BILLING_ESSENTIAL_CREDIT_IDR`, `BILLING_COMPLETE_CREDIT_IDR`,
   `BILLING_SUBSCRIPTION_DAYS` and `BILLING_PMS_SETUP_PRICE_IDR`.
3. Create an invoice from the API (agency-owner session cookie):

   ```bash
   curl -X POST https://<your-domain>/api/billing/invoices \
     -H 'Content-Type: application/json' -H "Cookie: access_token=<agency-owner-token>" \
     -d '{"client_id":"<hotel-client-uuid>","kind":"topup","amount_idr":100000}'
   ```

   The response carries Midtrans's `payment_url` (`redirect_url`); send it
   to the hotel. The order is recorded in `payment_invoices` before the
   Snap transaction is created, because notifications echo only the
   `order_id` back to us.
4. Sandbox-test the money path: pay the `payment_url` with a sandbox method
   (for example the test card `4811 1111 1111 1114`, or a sandbox VA/QRIS
   flow), then confirm `GET /api/billing/clients/<client_id>/balance` shows
   the credit and exactly one `midtrans:<order_id>` ledger entry
   (redelivered notifications dedupe on the paid invoice status).
5. Go live by switching to the production Server Key, its Signature Secret
   Key, and `MIDTRANS_API_BASE_URL=https://app.midtrans.com`, and registering
   the same notification URL in the production dashboard. Only a
   `settlement`/`capture` notification with status_code 200 (and an accepted
   fraud status when present) credits wallets.

How the commercial models map to the ledger:

- **Subscription** (`kind=subscription`, optional `tier` of `essential` or
  `complete`, defaulting to the client's tier and its configured price):
  payment extends `subscription_expires_at` by the configured days (paid
  periods stack) and grants the tier's AI credit to the client's expiring
  credit bucket; the rest of the amount is the platform fee and is credited
  to no balance. Recorded as kind `subscription` with the split in the
  entry's note; the ledger amount is the cash paid.
- **Top-up** (`kind=topup`, any amount ≥ Rp10,000): payment credits the
  wallet only (wallet money never expires). Recorded as kind `topup`.
- **PMS setup** (`kind=pms_setup`, configured one-time price): payment only
  records `pms_setup_paid_at`; it credits no balance and extends no period.
  Recorded as kind `pms_setup`.
- **AI usage**: every reply with a provider-reported cost debits
  `ceil(cost_usd × rate × (1 + markup))` rupiah as kind `ai_debit`, in the
  same transaction as the usage record, spending the current period's AI
  credit first and the wallet second (the entry's note records the split).
  Replies with no reported cost are left undebited (Reports values them at
  list price) rather than guessed.

Pre-reply spending limits (refusing to answer when a wallet is empty) are a
deliberate follow-up, not part of this increment: metering is exact from day
one, and the guard belongs in the WhatsApp inbound pipeline once the debit
figures have been validated against real hotel traffic.

## 6. Setting up a hotel client

1. Create the client (the hotel/villa) and its agent. Write the agent
   instructions in English (repository convention); the agent answers guests
   in the guest's language from the knowledge base.
2. Add knowledge (Q&A pairs or documents) for the facts guests ask about:
   street address and the **Google Maps / Google Business Profile link**,
   the **booking link** from that profile (or the booking engine), check-in
   and check-out times, amenities, and cancellation/deposit policies. Teach
   the location rule explicitly: when a guest asks where the property is,
   answer with the stored Maps link — never invent an address.
3. Optionally add an HTTP tool for the property's PMS/channel manager
   availability endpoint. When no tool is configured (or it fails), the
   agent falls back to the booking link instead of inventing availability.
4. Connect WhatsApp for the client: Cloud API (official Meta API, per-client
   credentials) for production, or the QR bridge for a quick pilot — the QR
   path uses the unofficial WhatsApp Web protocol, so treat it as a trial,
   not the sold product.

## Verification checklist

- [ ] `GET https://<your-domain>/api/health` returns `{"status":"ok"}`
- [ ] First-run agency created; public registration is closed afterwards
- [ ] Playground chat answers from the hotel knowledge base
- [ ] Sandbox invoice paid → wallet credited once → retry does not double-credit
- [ ] One AI reply → one `ai_debit` ledger entry at the configured rate/markup
- [ ] A WhatsApp test message is answered, and human takeover still works

## Updating

Push to the deployed branch (enable Coolify's GitHub webhook for automatic
deploys) or redeploy manually. Schema changes arrive as Alembic migrations
and apply on API start; branch Neon first if you want a rollback point.
Upstream sync follows section 2.
