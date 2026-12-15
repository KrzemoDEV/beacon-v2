"""Model tiers: BEACON_AI_TIER_MODELS, its defaults and validation, the tier a
complexity suggests, and the tier models in GET /api/ai/status."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from beacon.config import Settings
from beacon.main import create_app
from beacon.specs.tiers import ModelTier, parse_tier_models, tier_for
from tests.conftest import PASSWORD

AI = {"ai_base_url": "http://llm.test/v1", "ai_model": "mid", "ai_models": "mid,big"}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", {}),
        ("strong=big", {"strong": "big"}),
        (
            " fast = small , standard=mid,strong=big ",
            {"fast": "small", "standard": "mid", "strong": "big"},
        ),
        ("strong=big,", {"strong": "big"}),
        ("strong=org/model:7b", {"strong": "org/model:7b"}),
    ],
    ids=["empty", "one", "all-with-spaces", "trailing-comma", "model-with-punctuation"],
)
def test_tier_models_are_read_as_tier_equals_model(
    value: str, expected: dict[ModelTier, str]
) -> None:
    assert parse_tier_models(value) == expected


@pytest.mark.parametrize(
    "value",
    ["strong", "strong=", "=big", "huge=big", "Strong=big", "strong=a,strong=b"],
    ids=["no-equals", "no-model", "no-tier", "unknown-tier", "wrong-case", "twice"],
)
def test_a_malformed_tier_setting_is_refused(value: str) -> None:
    with pytest.raises(ValueError):
        parse_tier_models(value)


@pytest.mark.parametrize(
    ("complexity", "tier"),
    [("S", "fast"), ("M", "standard"), ("L", "strong"), ("XL", "strong")],
)
def test_the_complexity_decides_the_tier(complexity: str, tier: str) -> None:
    assert tier_for(complexity) == tier  # type: ignore[arg-type]  # str from the table


def test_tiers_default_to_the_fast_and_the_default_model() -> None:
    assert Settings(**AI, ai_fast_model="small").ai_tiers == {
        "fast": "small",
        "standard": "mid",
        "strong": None,
    }
    # Without a fast model, the default model is the fast one too.
    assert Settings(**AI).ai_tiers["fast"] == "mid"


def test_a_named_tier_replaces_its_default() -> None:
    settings = Settings(**AI, ai_fast_model="small", ai_tier_models="strong=big,standard=big")

    assert settings.ai_tiers == {"fast": "small", "standard": "big", "strong": "big"}


def test_the_fast_model_may_be_named_without_being_listed() -> None:
    settings = Settings(**AI, ai_fast_model="small", ai_tier_models="fast=small")

    assert settings.ai_tiers["fast"] == "small"


@pytest.mark.parametrize(
    "overrides",
    [
        {**AI, "ai_tier_models": "strong=nobody-serves-this"},
        {**AI, "ai_tier_models": "giant=big"},
        {"ai_tier_models": "strong=big"},
    ],
    ids=["model-not-offered", "unknown-tier", "ai-off"],
)
def test_a_tier_setting_that_cannot_work_is_refused_at_start(overrides: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="BEACON_AI_TIER_MODELS|tier"):
        Settings(**overrides)  # type: ignore[arg-type]  # keyword fields from the table


def test_with_ai_off_no_tier_has_a_model() -> None:
    assert Settings().ai_tiers == {"fast": None, "standard": None, "strong": None}


def test_the_ai_status_names_each_tiers_model(ai_settings: Settings) -> None:
    configured = ai_settings.model_copy(update={"ai_tier_models": "strong=test-strong"})

    with TestClient(create_app(configured)) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        body = client.get("/api/ai/status").json()

    assert body["tier_models"] == {
        "fast": "test-fast",
        "standard": "test-orchestrator",
        "strong": "test-strong",
    }


def test_the_ai_status_with_ai_off_names_no_tier_model(user_client: TestClient) -> None:
    body = user_client.get("/api/ai/status").json()

    assert body["tier_models"] == {"fast": None, "standard": None, "strong": None}
