# DONE - Coins Model Implementation

## Backend: DONE (9 files)
- Migration 0074: Agency.ai_model column added
- billing.py: debit_usage() fixed at Rp50 per reply, purpose=="reply" only
- model_catalog.py: _seed() with deepseek/deepseek-v4.1-flash
- poketo.py: Coins constants & helpers (Rp50/coin, Rp50k=1k coins)
- routers/agency.py: ai_model PATCH handling with catalog validation
- routers/agents.py: Global model injection for chat agents
- routers/portal.py: Global model injection for portal agents
- schemas.py: Removed sapa_tier; added ai_model to Agency schemas
- test_billing.py: Updated expectations for Coins model
- test_portal_agents.py: Updated expectations for global model injection

## Frontend: PENDING (7 files)
- portal/billing.tsx - Collapse to Coins packages
- portal/ai-usage.tsx - Coins labels and unbilled presentation
- portal/agents.tsx - Remove SAPA_TIERS picker
- types/index.ts - Add ai_model to Agency; remove PortalAgent.sapa_tier
- globals.css - Remove sapa-tier-*
- lib/i18n/dicts/{portal,settings}.ts - Admin global model picker EN/ES
- settings/[[...section]]/page.tsx - Admin global model picker

## Key Behavioral Shift
| | Before (SapaAI) | After (Coins) |
|---|---|---|
| Model choice | Hotel picks Starter/Pro/Max | Superadmin picks one global model |
| Price per reply | Tier-dependent (Rp0.10+) | Fixed Rp50 per reply |
| Portal UI | Tier picker + model choice | No model/provider/tier selector |
| Non-reply billing | Tier-dependent | Unbilled, free usage visible |
| Coins conversion | N/A | Rp50,000 = 1,000 coins |

## Production
Requires external Coolify redeploy; no local PostgreSQL/Docker for full test suite.