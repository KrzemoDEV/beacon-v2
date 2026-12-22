"""Reading a model's ADR draft (kb/adr_prompts.py): what is accepted, what is
refused, what is cut; and a purpose OpenRouter may not serve."""

import asyncio
import json
from typing import Any

import pytest
from pydantic import SecretStr

from beacon.ai.client import AiClient
from beacon.config import Settings
from beacon.kb import adr_prompts
from beacon.kb.adr_content import MAX_ITEM_CHARS, MAX_TEXT_CHARS, MAX_TITLE_CHARS, AdrDraftError

SEQS = frozenset({3, 12})
PATHS = frozenset({"docs/adr.md", "src/app"})


def answer(**overrides: Any) -> str:
    values: dict[str, Any] = {
        "title": "Retry failed webhooks with backoff",
        "context": "Webhooks that got a 503 were dropped.",
        "options": [
            {"name": "Retry with backoff", "pros": ["no loss"], "cons": [], "chosen": True},
            {"name": "Drop", "pros": [], "cons": ["loss"], "chosen": False},
        ],
        "decision": "Retry up to five times.",
        "consequences": {"positive": ["fewer drops"], "negative": ["duplicates"]},
        "open_questions": [],
        "cited_seqs": [12, 3],
        "paths": ["docs/adr.md"],
    }
    values.update(overrides)
    return json.dumps(values)


def test_a_valid_answer_is_read() -> None:
    content = adr_prompts.parse(answer(), SEQS, PATHS)
    assert content.title == "Retry failed webhooks with backoff"
    assert content.cited_seqs == [12, 3]
    assert content.paths == ["docs/adr.md"]
    assert [o.chosen for o in content.options] == [True, False]


def test_a_wrapped_answer_is_forgiven() -> None:
    assert adr_prompts.parse(f"```json\n{answer()}\n```", SEQS, PATHS).title


def test_what_it_was_not_sent_is_dropped_and_named_first_in_open_questions() -> None:
    content = adr_prompts.parse(
        answer(
            cited_seqs=[12, 99],
            paths=["docs/adr.md", "projects/x/90-Logs/audit"],
            open_questions=["Is five retries enough?"],
        ),
        SEQS,
        PATHS,
    )
    assert content.cited_seqs == [12]
    assert content.paths == ["docs/adr.md"]
    assert content.open_questions == [
        adr_prompts.DROPPED_SEQS.format("#99"),
        adr_prompts.DROPPED_PATHS.format("projects/x/90-Logs/audit"),
        "Is five retries enough?",
    ]


def test_with_no_change_sent_every_path_is_dropped_and_the_draft_kept() -> None:
    content = adr_prompts.parse(answer(paths=["/pl/*"]), SEQS, frozenset())
    assert content.paths == []
    assert content.open_questions == [adr_prompts.DROPPED_PATHS.format("/pl/*")]


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("I think you should retry.", adr_prompts.NOT_JSON),
        ("[1, 2]", adr_prompts.NOT_AN_OBJECT),
        (json.dumps({"title": "x"}), adr_prompts.WRONG_SHAPE),
        (answer(title="   "), adr_prompts.NO_TITLE),
    ],
)
def test_an_answer_that_is_no_draft_is_refused(text: str, error: str) -> None:
    with pytest.raises(AdrDraftError) as raised:
        adr_prompts.parse(text, SEQS, PATHS)
    assert str(raised.value) == error


def test_over_long_strings_are_cut_not_refused() -> None:
    content = adr_prompts.parse(
        answer(
            title="t" * 500,
            context="c" * 10_000,
            options=[
                {"name": f"o{i}", "pros": ["p" * 900] * 20, "cons": [], "chosen": False}
                for i in range(10)
            ],
            open_questions=["q"] * 20,
        ),
        SEQS,
        PATHS,
    )
    assert len(content.title) == MAX_TITLE_CHARS
    assert len(content.context) == MAX_TEXT_CHARS
    assert len(content.options) == 6
    assert len(content.options[0].pros[0]) == MAX_ITEM_CHARS
    assert len(content.open_questions) == 8


def test_an_openrouter_model_not_allowed_for_adrs_is_a_readable_error(
    ai_settings: Settings,
) -> None:
    remote = "anthropic/claude-test"
    settings = ai_settings.model_copy(
        update={
            "openrouter_api_key": SecretStr("sk-or-SECRET-0123"),
            "openrouter_models": remote,
            "openrouter_purposes": "beacon.chat",
            "openrouter_base_url": "http://openrouter.test/v1",
        }
    )

    async def go() -> None:
        client = AiClient(settings)
        try:
            await adr_prompts.ask(client, remote, [], timeout_seconds=5, max_tokens=100)
        finally:
            await client.close()

    with pytest.raises(AdrDraftError) as raised:
        asyncio.run(go())
    message = str(raised.value)
    assert message.startswith("the model call failed: ")
    assert "not allowed for beacon.adr" in message
