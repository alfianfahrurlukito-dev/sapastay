# Coins Model Implementation Summary

## Objective
Replace SapaAI Starter/Pro/Max tier system with a single **Coins** model: 1 AI reply = 1 coin; Rp50,000 = 1,000 coins (Rp50/chat). Let the agency owner/superadmin choose one global AI model; hotel portal users cannot choose model/provider/tier.

## Completed Backend Changes (9 files)

### 1. Migration 0074_agency_ai_model.py
- Adds `Agency.ai_model` column (String(180), default: "deepseek/deepseek-v4.1-flash")
- Backfills existing rows; meaningful `downgrade()` drops column

### 2. models.py
- `Agency.ai_model` with `DEFAULT_AGENCY_AI_MODEL = "deepseek/deepseek-v4.1-flash"`
- Removed `Agent.sapa_tier` property

### 3. schemas.py
- Removed `sapa_tier` from `AgentSummary`, `PortalAgentCreate/Update/Out`
- Added `ai_model: str` to `AgencyOut`; `ai_model: str | None` to `AgencyUpdate`

### 4. model_catalog.py
- `_seed()` now offers two default chat models: `openai/gpt-6-luna` and `deepseek/deepseek-v4.1-flash`

### 5. poketo.py
- Coins constants: `COIN_PRICE_IDR=50`, `COINS_PER_PACK=1_000`, `COIN_PACK_PRICE_IDR=Rp50,000`
- Helper functions: `coin_amount_idr()`, `coins_from_idr()`, `coin_pack_price_idr()`

### 6. billing.py
- **`debit_usage()`** rewritten: fixed 1 coin (Rp50) only for `purpose == "reply"`
- Non-reply purposes stay unbilled with visible free usage
- Preserves usage:<id> references, credit/wallet split, ledger reconciliation, legacy note parsing

### 7. routers/agency.py
- `update_agency` handles `ai_model` PATCH with catalog validation (tolerates seeded/missing IDs)
- Syncs/forces all agency chat agents on model change

### 8. routers/agents.py
- `create_agent`: Injects global model for chat agents (`kind != "voice"`) when no model provided
- `update_agent`: Injects global model for chat agents when model not explicitly overridden; voice agents keep per-agent model

### 9. routers/portal.py
- `portal_create_agent`: Removes `sapa_tier`, injects agency's global model for chat agents
- `portal_update_agent`: Removes `sapa_tier`, injects global model for chat agents when no override

### Test Updates
- **test_billing.py**: `by_model` amounts are 50 (Rp50/reply), labels are model names, `billed` is True when debit occurred, `spent_total_idr` is 50
- **test_portal_agents.py**: Agent creation expects model = "deepseek/deepseek-v4.1-flash" (global model), not empty string

## Key Behavioral Changes

| Aspect | Before (SapaAI tiers) | After (Coins model) |
|--------|----------------------|---------------------|
| Model choice | Hotel chooses Starter/Pro/Max | Superadmin chooses one global model |
| Price per reply | Tier-dependent (Rp0.10 - varies) | Fixed Rp50 per reply |
| Model override | Per-agent via tier | Impossible for portal users |
| Non-reply purposes | Tier-dependent billing | Unbilled, free usage visible |
| Coins conversion | Not applicable | Rp50,000 = 1,000 coins |
| Portal agent UI | Tier picker (Starter/Pro/Max) | No model/provider/tier selector |

## Remaining Web UI Work
- `portal/billing.tsx`: Collapse to Coins packages only, remove essential/complete plan cards
- `portal/ai-usage.tsx`: Update Coins labels and unbilled presentation
- `portal/agents.tsx`: Remove `SAPA_TIERS`, tier picker, `Draft.sapa_tier`
- `types/index.ts`: Add `ai_model` to `Agency`, remove `PortalAgent.sapa_tier`
- `globals.css`: Remove `sapa-tier-*` CSS rules
- `lib/i18n/dicts/{portal,settings}.ts`: Add admin global model picker EN/ES
- `settings/[[...section]]/page.tsx`: Add admin global model picker