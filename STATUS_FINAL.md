STATUS: Backend complete, frontend pending

COMPLETED (9 files):
1. 0074_agency_ai_model.py - Agency.ai_model column
2. models.py - Agency.ai_model; removed Agent.sapa_tier
3. schemas.py - Removed sapa_tier; added ai_model to AgencyOut/AgencyUpdate
4. model_catalog.py - _seed() with deepseek/deepseek-v4.1-flash
5. poketo.py - Coins constants & helpers (Rp50/coin, Rp50k=1k coins)
6. billing.py - debit_usage(): fixed Rp50 per reply, purpose=="reply" only
7. routers/agency.py - ai_model PATCH with catalog validation
8. routers/agents.py - Global model injection for chat agents
9. routers/portal.py - Global model injection for portal agents

TEST UPDATES (2 files):
- test_billing.py: Coins expectations (Rp50/reply, model-name labels)
- test_portal_agents.py: Global model injection expectations

REMAINING (7 files):
1. portal/billing.tsx - Collapse to Coins packages
2. portal/ai-usage.tsx - Coins labels/unbilled presentation
3. portal/agents.tsx - Remove SAPA_TIERS picker
4. types/index.ts - Add ai_model to Agency; remove PortalAgent.sapa_tier
5. globals.css - Remove sapa-tier-*
6. lib/i18n/dicts/{portal,settings}.ts - Admin picker EN/ES
7. settings/[[...section]]/page.tsx - Admin global model picker

KEY SHIFT:
- Before: Hotel picks Starter/Pro/Max; tier-dependent pricing
- After: Superadmin picks one global model; Rp50 fixed per reply; no portal model selector

PRODUCTION: Requires external Coolify redeploy; no local PostgreSQL/Docker for full suite.