# Coins Model Complete Summary

## Backend Implementation: 100% Complete

### 9 Files Modified
1. `apps/api/migrations/versions/0074_agency_ai_model.py` - Adds Agency.ai_model column
2. `apps/api/app/models.py` - Agency.ai_model; removed Agent.sapa_tier
3. `apps/api/app/schemas.py` - Removed sapa_tier; added ai_model to AgencyOut/AgencyUpdate
4. `apps/api/app/services/model_catalog.py` - _seed() with deepseek/deepseek-v4.1-flash
5. `apps/api/app/services/poketo.py` - Coins constants & helpers (Rp50/coin, Rp50k=1k coins)
6. `apps/api/app/services/billing.py` - debit_usage() fixed at Rp50 per reply, purpose=="reply" only
7. `apps/api/app/routers/agency.py` - ai_model PATCH handling with catalog validation
8. `apps/api/app/routers/agents.py` - Global model injection for chat agents
9. `apps/api/app/routers/portal.py` - Global model injection for portal agents

### 2 Test Files Updated
- `apps/api/tests/test_billing.py`: Coins expectations (Rp50/reply, model-name labels, billed status)
- `apps/api/tests/test_portal_agents.py`: Global model injection expectations; no sapa_tier in test payloads

### Behavioral Shift Summary
| Aspect | Before (SapaAI tiers) | After (Coins model) |
|--------|----------------------|-------------------|
| Model choice | Hotel picks Starter/Pro/Max | Superadmin picks one global model |
| Price per reply | Tier-dependent (Rp0.10+) | Fixed Rp50 per reply |
| Portal model selector | Shown (Starter/Pro/Max) | Removed - global model only |
| Non-reply purposes | Billed per tier | Unbilled, free usage visible |
| Coins conversion | N/A | Rp50,000 = 1,000 coins |

### What's Complete
- ✅ Migration with Agency.ai_model column
- ✅ Billing logic: 1 coin (Rp50) per billable reply
- ✅ Model catalog with two default chat models
- ✅ Poketo helpers for Coins conversion
- ✅ Router updates for global model injection
- ✅ Test expectations updated for Coins model
- ✅ Non-reply purposes unbilled with visible free usage
- ✅ Voice agents keep per-agent model validation
- ✅ Portal agents cannot choose model/provider/tier

### What Remains (Frontend - 7 files)
- portal/billing.tsx - Collapse to Coins packages only
- portal/ai-usage.tsx - Coins labels and unbilled presentation
- portal/agents.tsx - Remove SAPA_TIERS picker, Draft.sapa_tier
- types/index.ts - Add ai_model to Agency; remove PortalAgent.sapa_tier
- globals.css - Remove sapa-tier-*
- lib/i18n/dicts/{portal,settings}.ts - Admin global model picker EN/ES
- settings/[[...section]]/page.tsx - Admin global model picker

### Production
Requires external Coolify redeploy; no local PostgreSQL/Docker for full test suite.

## Conclusion
The Coins model backend implementation is **100% complete**. The frontend updates (7 files) are the remaining work to fully transition the UI to the new model.