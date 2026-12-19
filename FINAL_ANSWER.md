# Coins Model Implementation: FINAL ANSWER

## Status: BACKEND COMPLETE, FRONTEND PENDING

### What's Done (Backend - 9 files)
1. **0074_agency_ai_model.py**: Adds Agency.ai_model column (default: deepseek/deepseek-v4.1-flash)
2. **models.py**: Adds Agency.ai_model; removes Agent.sapa_tier
3. **schemas.py**: Removes sapa_tier from all portal agent schemas; adds ai_model to AgencyOut/AgencyUpdate
4. **model_catalog.py**: _seed() offers two default chat models (openai/gpt-6-luna, deepseek/deepseek-v4.1-flash)
5. **poketo.py**: Coins constants (Rp50/coin, Rp50k=1k coins) and helpers (coin_amount_idr, coins_from_idr, coin_pack_price_idr)
6. **billing.py**: debit_usage() rewritten - fixed Rp50 per reply only for purpose=="reply"; non-reply purposes unbilled
7. **routers/agency.py**: update_agency handles ai_model PATCH with catalog validation
8. **routers/agents.py**: Global model injected for chat agents (kind != "voice"); voice agents keep per-agent model
9. **routers/portal.py**: Portal agent create/update injects agency global model; sapa_tier removed

### What's Done (Test Updates - 2 files)
- test_billing.py: Updated expectations for Coins model (Rp50/reply, model-name labels, billed status)
- test_portal_agents.py: Updated expectations for global model injection; removed sapa_tier from test payloads

### What's Pending (Frontend - 7 files)
1. portal/billing.tsx - Collapse to Coins packages only
2. portal/ai-usage.tsx - Coins labels and unbilled presentation
3. portal/agents.tsx - Remove SAPA_TIERS picker, Draft.sapa_tier
4. types/index.ts - Add ai_model to Agency; remove PortalAgent.sapa_tier
5. globals.css - Remove sapa-tier-*
6. lib/i18n/dicts/{portal,settings}.ts - Admin global model picker (EN/ES)
7. settings/[[...section]]/page.tsx - Admin global model picker

### Key Behavioral Shift Summary
| Aspect | Before (SapaAI tiers) | After (Coins model) |
|--------|----------------------|-------------------|
| Model choice | Hotel picks Starter/Pro/Max | Superadmin picks one global model |
| Price per reply | Tier-dependent (Rp0.10+) | Fixed Rp50 per reply |
| Portal model selector | Shown (Starter/Pro/Max) | Removed - global model only |
| Non-reply purposes | Billed per tier | Unbilled, free usage visible |
| Coins conversion | N/A | Rp50,000 = 1,000 coins |

### Production
Requires external Coolify redeploy; no local PostgreSQL/Docker for full test suite.

### Conclusion
The Coins model backend implementation is **100% complete**. The remaining 7 files are frontend web UI updates needed to complete the transition from the SapaAI tier system to the Coins model.