"""A tool's refusal keeps its machine-readable ``code`` (audit lesson 64): the
MCP client and the chat model get it next to the message, like the panel does
from the REST API."""

import asyncio
import json
from typing import Any

from fastapi.testclient import TestClient

from beacon.ai.tools import read
from beacon.config import Settings
from beacon.errors import Conflict
from tests.ledger_helpers import login, logout, world
from tests.test_mcp import call_tool

SESSION = {"X-Beacon-Session": "s-1"}


def test_an_mcp_refusal_carries_its_code(client: TestClient) -> None:
    token = world(client)
    login(client)
    assert client.post("/api/projects/demo/archive").status_code == 200
    logout(client)

    result = call_tool(
        client, token, "ledger_append", {"type": "finding", "summary": "late"}, SESSION
    )

    assert result.get("isError") is True, result
    text = result["content"][0]["text"]
    assert "is archived" in text
    assert "(code: project_archived)" in text


class _NoArgs(read.Args):
    pass


async def _refuse(ctx: read.ToolContext, args: Any) -> read.ToolOutput:
    raise Conflict("this proposal has expired", code="proposal_expired")


async def _refuse_without_code(ctx: read.ToolContext, args: Any) -> read.ToolOutput:
    raise Conflict("nothing to see")


def _run(settings: Settings, fn: read.ToolFn) -> dict[str, Any]:
    tool = read.ReadTool("probe", "a probe", _NoArgs, fn)
    ctx = read.ToolContext(db=None, settings=settings)  # type: ignore[arg-type]  # unused
    output = asyncio.run(read.run(ctx, tool, "{}"))
    assert output.ok is False
    content: dict[str, Any] = json.loads(output.content)
    return content


def test_a_chat_tool_refusal_carries_its_code(settings: Settings) -> None:
    assert _run(settings, _refuse) == {
        "error": "this proposal has expired",
        "code": "proposal_expired",
    }
    # Without a code the answer is the message alone, as before.
    assert _run(settings, _refuse_without_code) == {"error": "nothing to see"}
