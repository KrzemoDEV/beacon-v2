"""An ADR draft end to end (kb/adr_generate.py): the ledger, a stand-in
GitHub and a stand-in model; no transaction open while the model answers."""

import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.config import Settings
from beacon.kb import adr_generate, adr_prompts
from beacon.kb.adr_content import AdrDraftError, AdrSource
from beacon.kb.adr_generate import DraftInputs, Generated
from beacon.models import ProjectRepo
from tests.board_helpers import now, run_db
from tests.ledger_helpers import add, agent, make_project
from tests.test_kb_adr_code import REPO, FakeGitHub, pull_request


@dataclass
class FakeAi:
    """Answers ``answer``; records whether ``db`` had a transaction open."""

    answer: str
    db: AsyncSession | None = None
    in_transaction: list[bool] = field(default_factory=list)
    prompts: list[list[dict[str, Any]]] = field(default_factory=list)

    async def complete_json(self, *, messages: list[dict[str, Any]], **_: Any) -> str:
        assert self.db is not None
        self.in_transaction.append(self.db.in_transaction())
        self.prompts.append(messages)
        return self.answer


def setup(settings: Settings) -> tuple[str, int]:
    project_id = make_project(settings)

    async def repo(db: AsyncSession) -> None:
        db.add(ProjectRepo(remote_url_normalized=REPO, project_id=project_id, added_at=now()))

    run_db(settings, repo)
    who = agent(settings, project_id)
    proposal = add(
        settings, who, project_id, type="decision", subject="webhooks", summary="Retry webhooks"
    )
    accepted = add(
        settings,
        who,
        project_id,
        type="decision",
        subject="webhooks",
        summary="Retry webhooks with backoff",
        derived_from=[proposal.entry.id],
    )
    return project_id, accepted.entry.seq


def draft(
    settings: Settings, ai: FakeAi, monkeypatch: pytest.MonkeyPatch, **hints: Any
) -> Generated:
    project_id, seq = setup(settings)
    github = FakeGitHub(pulls={7: pull_request()})
    monkeypatch.setattr(adr_generate, "shared_ai", lambda _: ai)
    monkeypatch.setattr(adr_generate, "shared_github", lambda _: github.client())
    on = settings.model_copy(update={"github_enabled": True})
    inputs = DraftInputs(
        draft_id=1,
        request_id=1,
        project_id=project_id,
        ledger_seq=seq,
        supersedes_entry_id=None,
        model="test-orchestrator",
        pull=hints.get("pull", 7),
        compare=None,
    )
    ai.answer = ai.answer.replace("SEQ", str(seq))

    async def go(db: AsyncSession) -> Generated:
        ai.db = db
        return await adr_generate.generate(db, inputs, on)

    return run_db(settings, go)


ANSWER = json.dumps(
    {
        "title": "Retry webhooks with backoff",
        "context": "Drops.",
        "options": [],
        "decision": "Retry.",
        "consequences": {"positive": [], "negative": []},
        "open_questions": [],
        "cited_seqs": [0],
        "paths": ["docs/x.md"],
    }
).replace("[0]", "[SEQ]")


def test_a_draft_is_written_from_the_ledger_and_the_pull_request(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ai = FakeAi(ANSWER)
    generated = draft(settings, ai, monkeypatch)
    assert ai.in_transaction == [False]
    assert generated.content.title == "Retry webhooks with backoff"
    assert generated.content.paths == ["docs/x.md"]
    assert (generated.repo, generated.pull_number, generated.head_sha) == (REPO, 7, "a" * 40)
    assert AdrSource(kind="pull", ref=f"{REPO}#7", title="Retry webhooks") in generated.sources
    assert {s.kind for s in generated.sources} >= {"ledger", "pull"}
    user = ai.prompts[0][1]["content"]
    assert "Why: drops" in user and "| file docs/x.md · added +3 -0" in user


def test_an_answer_naming_an_unsent_path_keeps_the_draft_without_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ai = FakeAi(ANSWER.replace("docs/x.md", "src/other.py"))
    content = draft(settings, ai, monkeypatch).content
    assert content.paths == []
    assert content.open_questions[0] == adr_prompts.DROPPED_PATHS.format("src/other.py")
