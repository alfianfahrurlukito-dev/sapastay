# Final Summary: Coins Model Implementation

## STATUS: Backend Complete, Frontend Pending

### Completed (Backend - 9 files)
1. **Migration 0074**: `Agency.ai_model` column with default `deepseek/deepseek-v4.1-flash`
2. **models.py**: Added `ai_model` to Agency; removed `sapa_tier` from Agent
3. **schemas.py**: Removed `sapa_tier` from all portal agent schemas; added `ai_model` to AgencyOut/AgencyUpdate
4. **model_catalog.py**: `_seed()` includes `deepseek/deepseek-v4.1-flash` as second default
5. **poketo.py**: Coins helpers: `COIN_PRICE_IDR=50`, `coin_amount_idr()`, `coins_from_idr()`, `coin_pack_price_idr()`
6. **billing.py**: `debit_usage()` rewritten - fixed Rp50 per reply only for `purpose=="reply"`; non-reply purposes unbilled
7. **routers/agency.py**: `update_agency` handles `ai_model` PATCH with catalog validation
8. **routers/agents.py**: Global model injected for chat agents (`kind != "voice"`); voice agents keep per-agent model
9. **routers/portal.py**: Portal agent create/update injects agency global model; `sapa_tier` removed

### Test Updates (2 files)
- `test_billing.py`: Coins expectations (Rp50/reply, model-name labels, billed status)
- `test_portal_agents.py`: Global model injection expectations; no `sapa_tier` in test payloads

### Behavioral Shift
| | Before (SapaAI) | After (Coins) |
|---|---|---|
| Model selector | Hotel picks Starter/Pro/Max | Superadmin picks one global model |
| Price per reply | Tier-dependent | Fixed Rp50 per reply |
| Non-reply billing | Tier-dependent | Unbilled, free usage visible |
| Portal UI | Tier picker + model choice | No model/provider/tier selector |
| Coins conversion | N/A | Rp50,000 = 1,000 coins |

### Remaining (Frontend - 7 files)
1. `portal/billing.tsx` - Collapse to Coins packages only
2. `portal/ai-usage.tsx` - Coins labels and unbilled presentation
3. `portal/agents.tsx` - Remove `SAPA_TIERS`, `Draft.sapa_tier`, tier picker
4. `types/index.ts` - Add `ai_model` to `Agency`; remove `PortalAgent.sapa_tier`
5. `globals.css` - Remove `sapa-tier-*` CSS rules
6. `lib/i18n/dicts/{portal,settings}.ts` - Admin global model picker (EN/ES)
7. `settings/[[...section]]/page.tsx` - Admin global model picker

### Key Numbers
- 1 AI reply = 1 coin (Rp50)
- Rp50,000 = 1,000 coins
- 2 default models in catalog
- 9 backend files modified
- 2 test files updated

### Impact
- **Superadmin/agency owner**: Chooses global AI model via agency console
- **Portal users**: Cannot choose model/provider/tier - fixed to agency global model
- **AI replies**: 1 coin (Rp50) debited per billable reply only
- **Non-reply usage**: Summaries, calls, media - stay unbilled, visible in portal
- **Legacy subscriptions**: Remain reconcilable; admin endpoints unchanged