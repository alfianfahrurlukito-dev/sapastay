## Implementation Status: Coins Model

### Backend: ✅ COMPLETE
- Migration 0074: Agency.ai_model column added
- Billing: debit_usage() fixed at 1 coin (Rp50) per reply
- Model catalog: Two default chat models configured
- Poketo: Coins conversion helpers added
- Routers: Global model injection at all levels (agency, agent, portal)
- Tests: Updated expectations for Coins model

### Frontend: ⏳ PENDING
- portal/billing.tsx - Collapse to Coins packages
- portal/ai-usage.tsx - Coins labels and unbilled presentation
- portal/agents.tsx - Remove SAPA_TIERS picker
- types/index.ts - Add ai_model; remove PortalAgent.sapa_tier
- globals.css - Remove sapa-tier-*
- i18n dictionaries - Admin global model picker EN/ES
- settings page - Admin global model picker

### Key Numbers
- 1 AI reply = 1 coin (Rp50)
- Rp50,000 = 1,000 coins
- 2 default models in catalog (openai/gpt-6-luna, deepseek/v4.1-flash)
- 9 files modified
- 2 test files updated

### Behavioral Impact
- Superadmin/agency owner chooses global AI model
- Portal users cannot choose model/provider/tier
- 1 coin charged per billable AI reply (purpose=="reply")
- Non-reply purposes (summary, call, media) stay unbilled
- Legacy subscription/admin endpoints remain reconcilable