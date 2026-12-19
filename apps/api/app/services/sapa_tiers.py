"""The three SapaAI models a hotel can pick for its agent in the portal.

Starter runs a free OpenRouter model and costs a flat Rp0.50 per reply from
the hotel's AI balance. Pro and Max run paid models and cost the reply's
reported USD price converted at the SapaAI rupiah rate. That rate is an
internal billing parameter and is never shown in the portal.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

TWO_PLACES = Decimal("0.01")
# Starter's flat per-reply price. The paid tiers never charge less than one
# sen above it, so Starter is always the cheapest tier on the AI balance.
STARTER_FLAT_IDR = Decimal("0.1")
PAID_MIN_IDR = STARTER_FLAT_IDR + TWO_PLACES


@dataclass(frozen=True)
class SapaTier:
    key: str
    label: str
    model: str
    # Flat rupiah charged per reply; None means price the reply from its USD cost.
    flat_idr: Decimal | None = None


SAPA_TIERS: tuple[SapaTier, ...] = (
    SapaTier("starter", "SapaAI Starter", "z-ai/glm-5.3:free", flat_idr=STARTER_FLAT_IDR),
    SapaTier("pro", "SapaAI Pro", "deepseek/deepseek-v4.1-flash"),
    SapaTier("max", "SapaAI Max", "openai/gpt-5.4-nano"),
)
DEFAULT_TIER = "starter"
_BY_KEY = {tier.key: tier for tier in SAPA_TIERS}
_BY_MODEL = {tier.model: tier for tier in SAPA_TIERS}


def tier_for_key(key: str | None) -> SapaTier | None:
    return _BY_KEY.get(key or "")


def model_for_tier(key: str | None) -> str:
    """The OpenRouter model behind a tier key; an unknown key falls back to the default."""
    tier = _BY_KEY.get(key or "") or _BY_KEY[DEFAULT_TIER]
    return tier.model


def tier_for_model(model: str | None) -> SapaTier | None:
    """The SapaAI tier a stored agent model belongs to, or None for other models."""
    return _BY_MODEL.get((model or "").strip())


def debit_amount(tier: SapaTier, cost_usd: float | None, usd_idr_rate: float) -> Decimal | None:
    """Rupiah to charge one reply for a SapaAI tier.

    Starter always charges its flat per-reply price (the free model reports no
    cost). The paid tiers convert the reported USD cost, floored at
    ``PAID_MIN_IDR`` so they always cost more than Starter; a reply the
    provider left unpriced returns None, like any other unpriced usage.
    """
    if tier.flat_idr is not None:
        return tier.flat_idr
    if cost_usd is None or cost_usd <= 0 or usd_idr_rate <= 0:
        return None
    amount = (Decimal(str(cost_usd)) * Decimal(str(usd_idr_rate))).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    return max(PAID_MIN_IDR, amount)
