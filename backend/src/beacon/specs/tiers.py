"""Complexity levels and model tiers: which kind of model a task needs.

A spec rates a task S, M, L or XL; the tier follows from that (S fast,
M standard, L and XL strong) and ``BEACON_AI_TIER_MODELS`` names the model of
each tier. Pure code: ``config`` imports it to validate the setting.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Literal, get_args

Complexity = Literal["S", "M", "L", "XL"]
ModelTier = Literal["fast", "standard", "strong"]
# get_args() turns a Literal into the tuple of its values.
COMPLEXITIES: Final[tuple[Complexity, ...]] = get_args(Complexity)
MODEL_TIERS: Final[tuple[ModelTier, ...]] = get_args(ModelTier)

# MappingProxyType: a read-only view, so nobody can change the rule at runtime.
TIER_FOR_COMPLEXITY: Final[Mapping[Complexity, ModelTier]] = MappingProxyType(
    {"S": "fast", "M": "standard", "L": "strong", "XL": "strong"}
)
# The setting's words, mapped to the typed tier (a lookup that also narrows
# a plain str to the Literal for mypy).
_TIER_BY_NAME: Final[Mapping[str, ModelTier]] = MappingProxyType({t: t for t in MODEL_TIERS})


def tier_for(complexity: Complexity) -> ModelTier:
    return TIER_FOR_COMPLEXITY[complexity]


def tier_named(name: str) -> ModelTier | None:
    """The tier called ``name`` (as stored or configured); None if none is."""
    return _TIER_BY_NAME.get(name)


def parse_tier_models(value: str) -> dict[ModelTier, str]:
    """``"fast=a, strong=b"`` as ``{"fast": "a", "strong": "b"}``. A tier left
    out keeps its default (the caller's business).

    Raises:
        ValueError: an entry is not ``tier=model``, names an unknown tier,
            names a tier twice, or has no model.
    """
    out: dict[ModelTier, str] = {}
    for entry in value.split(","):
        if not entry.strip():
            continue
        tier, sep, model = (part.strip() for part in entry.partition("="))
        if not sep or not model:
            raise ValueError(f"{entry.strip()!r} is not tier=model")
        known = tier_named(tier)
        if known is None:
            raise ValueError(f"unknown model tier {tier!r} (known: {', '.join(MODEL_TIERS)})")
        if known in out:
            raise ValueError(f"model tier {tier!r} is named twice")
        out[known] = model
    return out
