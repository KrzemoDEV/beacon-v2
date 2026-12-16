"""The chat's ledger and KB read tools."""

import json

import httpx2
import pytest

from beacon.ai import loop
from beacon.ai.tools import read
from beacon.config import Settings
from beacon.kb import search
from tests.ai_helpers import INJECTION, run_tool
from tests.fakes.fake_kb import FakeKb
from tests.kb_share_helpers import SHARED_PAGE, link, poll
from tests.ledger_helpers import add, agent, make_project


def names(settings: Settings) -> set[str]:
    return {t["function"]["name"] for t in loop.tool_schemas(settings)}


@pytest.fixture
def ledger(settings: Settings) -> Settings:
    project_id = make_project(settings, "demo")
    writer = agent(settings, project_id)
    add(settings, writer, project_id, summary="the build uses uv and ruff")
    add(settings, writer, project_id, summary="Private note about the build", visibility="private")
    add(settings, writer, project_id, summary=INJECTION[:200])
    return settings


def test_ledger_tools_are_always_offered_search_kb_only_when_configured(
    settings: Settings,
) -> None:
    assert {"ledger_digest", "ledger_search"} <= names(settings)
    assert "search_kb" not in names(settings)
    on = settings.model_copy(update={"kb_search_url": "http://kb-search.test"})
    assert "search_kb" in names(on)


def test_ledger_search_is_fenced_and_leaves_out_private_entries(ledger: Settings) -> None:
    out = run_tool(ledger, "ledger_search", json.dumps({"query": "build", "project": "demo"}))
    assert out.ok and out.untrusted
    assert "<<<UNTRUSTED:ledger:" in out.content
    assert "the build uses uv and ruff" in out.content
    # A private entry never reaches the chat model.
    assert "Private note" not in out.content


def test_ledger_digest(ledger: Settings) -> None:
    out = run_tool(ledger, "ledger_digest", json.dumps({"project": "demo"}))
    assert out.ok and out.untrusted
    assert "the build uses uv and ruff" in out.content
    assert "Private note" not in out.content
    # The injected entry is inside the fence, its fake end marker broken up.
    assert INJECTION[:200] not in out.content
    assert len(out.content) <= read.fence.MAX_TOOL_CHARS


def test_ledger_tools_refuse_bad_input(ledger: Settings) -> None:
    out = run_tool(ledger, "ledger_digest", json.dumps({"project": "nope"}))
    assert not out.ok and "no project 'nope'" in out.content
    out = run_tool(ledger, "ledger_search", json.dumps({"query": "x", "project": "demo", "n": 3}))
    assert not out.ok and "invalid arguments" in out.content
    out = run_tool(
        ledger, "ledger_search", json.dumps({"query": "x", "project": "demo", "limit": 500})
    )
    assert not out.ok


TLS_PAGES = [f"projects/demo/decisions/tls-{i}" for i in range(20)]


def kb_service(paths: list[str]) -> httpx2.MockTransport:
    def handle(request: httpx2.Request) -> httpx2.Response:
        n = int(request.url.params["n"])
        hits = [
            {"score": 0.9, "path": f"{path}.md", "heading": "TLS", "text": "x" * 5000}
            for path in paths
        ]
        return httpx2.Response(200, json={"results": hits[:n]})

    return httpx2.MockTransport(handle)


def test_search_kb(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search, "transport", kb_service(TLS_PAGES))
    on = settings.model_copy(update={"kb_search_url": "http://kb-search.test"})
    link(on, "demo", "projects/demo")
    kb = FakeKb()
    for path in TLS_PAGES:
        kb.put_page(path, SHARED_PAGE)
    poll(on, kb.kb())

    out = run_tool(on, "search_kb", json.dumps({"query": "what did we decide about TLS?", "n": 8}))
    assert out.ok and out.untrusted
    assert "<<<UNTRUSTED:kb:" in out.content
    assert out.content.count("decisions/tls-") == 8
    # Passages are capped by the client, so eight fit in the output cap.
    assert len(out.content) <= read.fence.MAX_TOOL_CHARS
    # At most eight.
    assert not run_tool(on, "search_kb", json.dumps({"query": "x", "n": 9})).ok


def test_search_kb_gives_the_chat_shared_pages_only(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's model may be a hosted API, so it gets what a delegate may
    get: shared pages. The operator owns every project, so those of every
    linked project; a page outside any project's kb_path is never kept."""
    shared = ["projects/demo/conventions", "projects/other/runbook"]
    hidden = ["projects/demo/salary-notes", "projects/loose/shared-but-unlinked"]
    monkeypatch.setattr(search, "transport", kb_service(hidden + shared))
    on = settings.model_copy(update={"kb_search_url": "http://kb-search.test"})
    link(on, "demo", "projects/demo")
    link(on, "other", "projects/other")
    kb = FakeKb()
    for path in shared:
        kb.put_page(path, SHARED_PAGE)
    kb.put_page(hidden[0], "# Salary notes\n\nConfidential.\n")
    kb.put_page(hidden[1], SHARED_PAGE)
    poll(on, kb.kb())

    out = run_tool(on, "search_kb", json.dumps({"query": "conventions", "n": 8}))

    assert out.ok
    assert [path in out.content for path in shared] == [True, True]
    assert [path in out.content for path in hidden] == [False, False]


def test_search_kb_failure_is_a_refusal(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(search, "transport", httpx2.MockTransport(lambda r: httpx2.Response(503)))
    on = settings.model_copy(update={"kb_search_url": "http://kb-search.test"})
    out = run_tool(on, "search_kb", json.dumps({"query": "tls"}))
    assert not out.ok
    assert "HTTP 503" in out.content
