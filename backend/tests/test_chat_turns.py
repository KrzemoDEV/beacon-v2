"""Chat turns that outlive the browser tab: the worker runs them, any number
of viewers follow them, and a turn is never run twice.

The HTTP tests use real sockets on both sides (Beacon's API and the fake model
server): the in-process transports read a response to its end before handing
it over, so they can show neither a closed tab nor a closed model stream.
"""

import asyncio
import json
import os
import signal
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import plugins
from beacon.ai import client as ai_client
from beacon.ai import loop, store, turns
from beacon.ai.client import AiClient
from beacon.ai.runner import TurnLane
from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.domain.chat_turns import TurnStatus
from beacon.worker.main import _run
from beacon.worker.registry import handlers, job_context
from tests.agent_helpers import live_server, serve
from tests.ai_helpers import ChatWorker, chat_worker, execute, hold_turn, new_conversation
from tests.board_helpers import add_session, fetch, run_db
from tests.conftest import live_stream
from tests.fakes.openai_server import FakeOpenAI, Reply, ToolCall

plugins.load()

ANSWER = " ".join(f"word{n}" for n in range(12))


@dataclass
class Frame:
    seq: int
    event: str
    data: dict[str, Any]


def read_frames(response: httpx.Response) -> Iterator[Frame]:
    """The numbered SSE events of a response, as they arrive."""
    fields: dict[str, str] = {}
    for line in response.iter_lines():
        if line:
            name, _, value = line.partition(": ")
            fields[name] = value
        elif "event" in fields:
            yield Frame(int(fields["id"]), fields["event"], json.loads(fields["data"]))
            fields = {}


def wait_for[T](check: Callable[[], T | None], what: str) -> T:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if found := check():
            return found
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


@dataclass
class Panel:
    """A logged-in browser."""

    http: httpx.Client

    def new(self) -> str:
        created = self.http.post("/api/chat/conversations", json={}).json()
        return str(created["conversation_id"])

    def send(self, cid: str, content: str = "hello") -> Any:
        url = f"/api/chat/conversations/{cid}/messages"
        return self.http.stream("POST", url, json={"content": content})

    def leave_after(self, cid: str, kind: str) -> list[Frame]:
        """Send a message and close the tab at the first event of ``kind``."""
        seen = []
        with self.send(cid) as response:
            for frame in read_frames(response):
                seen.append(frame)
                if frame.event == kind:
                    break
        return seen

    def detail(self, cid: str) -> dict[str, Any]:
        body: dict[str, Any] = self.http.get(f"/api/chat/conversations/{cid}").json()
        return body

    def turn_url(self, cid: str) -> str:
        return f"/api/chat/conversations/{cid}/turns/{self.detail(cid)['turn']['turn_id']}"

    def wait_ended(self, cid: str) -> dict[str, Any]:
        def ended() -> dict[str, Any] | None:
            found = self.detail(cid)
            return None if found["answering"] else found

        return wait_for(ended, "the turn to end")


@pytest.fixture
def model(ai_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOpenAI]:
    """The fake model server on a real socket."""
    fake = FakeOpenAI()
    monkeypatch.setattr(ai_client, "transport", None)
    with serve(fake.app) as server:
        ai_settings.ai_base_url = f"{server.url}/v1"
        yield fake


@pytest.fixture
def panel(model: FakeOpenAI, ai_settings: Settings) -> Iterator[Panel]:
    with live_server(ai_settings) as server, server.client() as http:
        yield Panel(http)


@pytest.fixture
def worker(model: FakeOpenAI, ai_settings: Settings) -> Iterator[ChatWorker]:
    with chat_worker(ai_settings) as running:
        yield running


def text_of(frames: list[Frame]) -> str:
    return "".join(f.data["text"] for f in frames if f.event == "delta")


def expire_leases(settings: Settings) -> None:
    execute(settings, "UPDATE chat_turns SET lease_until = now() - interval '1 second'")


def run_job(settings: Settings, name: str) -> None:
    run_db(settings, lambda db: handlers[name](job_context(db, {}, settings)))


# --- a closed tab ---------------------------------------------------------------------


def test_a_closed_tab_does_not_end_the_turn(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI
) -> None:
    model.script.append(Reply(text=ANSWER, token_delay=0.05))
    cid = panel.new()
    panel.leave_after(cid, "delta")

    ended = panel.wait_ended(cid)
    assert ended["turn"]["status"] == "done"
    assert [(m["role"], m["state"]) for m in ended["messages"]] == [
        ("user", "complete"),
        ("assistant", "complete"),
    ]
    assert ended["messages"][1]["content"] == ANSWER
    assert (len(model.chat_requests), model.aborted_streams) == (1, 0)


@pytest.mark.parametrize("how", ["header", "query"])
def test_reattaching_gets_the_rest_without_gap_or_duplicate(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI, how: str
) -> None:
    model.script.append(Reply(text=ANSWER, token_delay=0.25))
    cid = panel.new()
    seen = panel.leave_after(cid, "delta")
    assert panel.detail(cid)["answering"] is True

    last = seen[-1].seq
    where: dict[str, Any] = (
        {"headers": {"Last-Event-ID": str(last)}}
        if how == "header"
        else {"params": {"after": last}}
    )
    url = f"{panel.turn_url(cid)}/stream"
    with panel.http.stream("GET", url, **where) as response:
        rest = list(read_frames(response))

    whole = seen + rest
    assert [f.seq for f in whole] == list(range(1, len(whole) + 1))
    assert text_of(whole) == ANSWER
    assert [f.event for f in whole].count("done") == 1

    # Opened after the end: the same events, once; and nothing after the last.
    with panel.http.stream("GET", url) as response:
        assert list(read_frames(response)) == whole
    assert panel.http.get(url, params={"after": whole[-1].seq}).status_code == 204


# --- Stop -----------------------------------------------------------------------------


def test_stop_ends_a_detached_turn_and_closes_the_model_stream(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI
) -> None:
    model.script.append(Reply(text="word " * 2000, token_delay=0.05))
    cid = panel.new()
    panel.leave_after(cid, "delta")

    stopped = panel.http.post(f"{panel.turn_url(cid)}/stop")
    assert (stopped.status_code, stopped.json()["stopping"]) == (200, True)

    ended = panel.wait_ended(cid)
    assert (ended["turn"]["status"], ended["turn"]["stopping"]) == ("cancelled", False)
    assert ended["messages"][-1]["state"] == "interrupted"
    assert ended["messages"][-1]["content"].startswith("word ")
    wait_for(lambda: model.aborted_streams == 1, "the model stream to be closed")
    # A viewer that attaches now is told how it ended, last.
    with panel.http.stream("GET", f"{panel.turn_url(cid)}/stream") as response:
        final = list(read_frames(response))[-1]
    assert (final.event, final.data["kind"]) == ("error", "cancelled")
    # Pressed again: nothing changes.
    again = panel.http.post(f"{panel.turn_url(cid)}/stop")
    assert (again.status_code, again.json()["status"]) == (200, "cancelled")


def test_stop_ends_a_queued_turn_at_once(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    cid = new_conversation(ai_settings)
    turn_id = queue(ai_settings, cid)
    stopped = ai_client_app.post(f"/api/chat/conversations/{cid}/turns/{turn_id}/stop")
    assert (stopped.json()["status"], stopped.json()["stopping"]) == ("cancelled", False)
    assert run_db(ai_settings, lambda db: turns.claim(db, ai_settings)) is None
    assert fake_ai.chat_requests == []


def test_archiving_stops_the_open_turn(ai_client_app: TestClient, ai_settings: Settings) -> None:
    cid = new_conversation(ai_settings)
    queue(ai_settings, cid)
    assert ai_client_app.delete(f"/api/chat/conversations/{cid}").status_code == 204
    assert statuses(ai_settings) == ["cancelled"]


# --- a worker that goes away -------------------------------------------------------------


def hanging_turn(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI, settings: Settings
) -> tuple[str, int]:
    """A turn that has made a proposal and now waits for a silent model; its
    conversation, and how many times the model was asked."""
    add_session(settings, "s1")
    model.script.extend(
        [
            Reply(tool_calls=[ToolCall("ack_session", {"session_id": "s1"})]),
            Reply(text="Never.", first_token_delay=60),
        ]
    )
    cid = panel.new()
    panel.leave_after(cid, "proposal")
    wait_for(lambda: len(model.chat_requests) == 2, "the second round")
    return cid, 2


def assert_not_run_again(
    panel: Panel, model: FakeOpenAI, settings: Settings, cid: str, asked: int
) -> None:
    """A new worker takes the next turn and leaves the interrupted one alone."""
    turn = panel.detail(cid)["turn"]
    assert (turn["status"], turn["error"]) == ("interrupted", turns.LOST)
    other = panel.new()
    with chat_worker(settings), panel.send(other) as response:
        assert list(read_frames(response))[-1].event == "done"
    assert len(model.chat_requests) == asked + 1
    after = panel.detail(cid)
    assert (after["turn"]["status"], after["answering"]) == ("interrupted", False)
    assert after["messages"][-1]["state"] == "interrupted"
    # Its proposal ran nothing and still waits for a click.
    assert [p["status"] for p in after["proposals"]] == ["pending"]


def test_a_restarted_worker_leaves_its_turn_interrupted(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI, ai_settings: Settings
) -> None:
    cid, asked = hanging_turn(panel, worker, model, ai_settings)
    worker.stop()
    assert_not_run_again(panel, model, ai_settings, cid, asked)


def test_a_crashed_workers_turn_is_swept_not_repeated(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI, ai_settings: Settings
) -> None:
    cid, asked = hanging_turn(panel, worker, model, ai_settings)
    worker.kill()
    # Its lease still holds: the worker may only be slow.
    run_job(ai_settings, "chat_turn_sweep")
    assert panel.detail(cid)["turn"]["status"] == "running"

    expire_leases(ai_settings)
    run_job(ai_settings, "chat_turn_sweep")
    assert_not_run_again(panel, model, ai_settings, cid, asked)


def test_the_worker_process_runs_turns_until_it_is_told_to_stop(
    ai_settings: Settings,
    fake_ai: FakeOpenAI,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No periodic jobs: they would call the fake model too.
    monkeypatch.setattr("beacon.worker.main.schedule", {})
    configured = ai_settings.model_copy(update={"worker_heartbeat_file": tmp_path / "hb"})
    queue(configured, new_conversation(configured))

    async def go() -> int:
        async def stop_when_answered() -> None:
            check = asyncio.to_thread(
                wait_for, lambda: statuses(configured) == ["done"], "the turn to be done"
            )
            try:
                await check
            finally:
                os.kill(os.getpid(), signal.SIGTERM)

        code, _ = await asyncio.wait_for(asyncio.gather(_run(configured), stop_when_answered()), 30)
        return code

    assert asyncio.run(go()) == 0


def test_a_worker_that_lost_its_turn_cannot_write_to_it(ai_settings: Settings) -> None:
    cid = new_conversation(ai_settings)
    turn_id = queue(ai_settings, cid)
    late = [turns.NumberedEvent(2, "delta", {"text": "late"})]

    async def lose_it(db: AsyncSession) -> tuple[turns.Report, bool]:
        assert await turns.claim(db, ai_settings) is not None
        await db.commit()
        expired = "UPDATE chat_turns SET lease_until = now() - interval '1 second'"
        await db.execute(text(expired))
        assert await turns.end_lost(db) == 1
        told = await turns.report(db, turn_id, late)
        return told, await turns.finish(db, turn_id, TurnStatus.DONE, late)

    told, finished = run_db(ai_settings, lose_it)
    assert (told.held, finished) == (False, False)
    assert statuses(ai_settings) == ["interrupted"]
    events = fetch(ai_settings, "SELECT kind, data FROM chat_turn_events ORDER BY seq")
    assert [e.kind for e in events] == ["status", "error"]
    assert events[-1].data["kind"] == "interrupted"


def test_a_turn_that_was_ended_writes_no_message_and_runs_no_action(
    ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    """Its worker only stalled: when it wakes, another turn may be running."""
    cid = new_conversation(ai_settings)
    turn_id = hold_turn(ai_settings, cid)

    async def wake_up() -> list[str]:
        engine = create_engine(ai_settings.database_url)
        client = AiClient(ai_settings)
        sessions = create_session_factory(engine)
        state = loop.TurnState(turn_id, cid, "test-orchestrator", ai_settings, sessions, client)
        async with sessions() as db:
            await db.execute(text("UPDATE chat_turns SET status = 'interrupted'"))
            await db.commit()
        seen = []
        try:
            with pytest.raises(loop.TurnCancelled):
                async for event in loop.run_turn(state):
                    seen.append(event.kind)
            async with sessions() as db:
                # What an ``auto`` action checks before it is claimed.
                with pytest.raises(loop.TurnCancelled):
                    await loop.require_held(db, state)
        finally:
            await client.close()
            await engine.dispose()
        return seen

    assert asyncio.run(wake_up()) == ["status"]
    assert fetch(ai_settings, "SELECT 1 FROM messages") == []
    assert fake_ai.chat_requests == []


def test_a_worker_told_to_stop_as_it_claims_leaves_the_turn_queued(ai_settings: Settings) -> None:
    queue(ai_settings, new_conversation(ai_settings))

    async def go() -> bool:
        engine = create_engine(ai_settings.database_url)
        client = AiClient(ai_settings)
        stopping = asyncio.Event()
        stopping.set()
        try:
            lane = TurnLane(create_session_factory(engine), client, ai_settings, stopping)
            return await lane._start_next()
        finally:
            await client.close()
            await engine.dispose()

    assert asyncio.run(go()) is False
    assert statuses(ai_settings) == ["queued"]


def test_an_endpoint_error_that_postgres_cannot_store_still_ends_the_turn(
    ai_settings: Settings, fake_ai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(self: AiClient, **_: Any) -> Any:
        raise ai_client.AiFailed("bad\x00 \ud83d" + "x" * 5_000)
        yield

    monkeypatch.setattr(AiClient, "stream_chat", broken)
    queue(ai_settings, new_conversation(ai_settings))
    with chat_worker(ai_settings):
        wait_for(lambda: statuses(ai_settings) == ["error"], "the turn to fail")
    [row] = fetch(ai_settings, "SELECT error FROM chat_turns")
    assert row.error.startswith("bad ?xxx")
    assert len(row.error) == loop.MAX_FAILURE_CHARS


# --- the clocks -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("allowed_seconds", "status"), [(6000, "done"), (120, "error")], ids=["allowed", "too slow"]
)
def test_a_first_token_after_more_than_120_s_needs_the_setting(
    ai_settings: Settings,
    fake_ai: FakeOpenAI,
    monkeypatch: pytest.MonkeyPatch,
    allowed_seconds: int,
    status: str,
) -> None:
    # The loop's clock runs 500 times too fast: half a second is 250 s, and
    # the 6000 s allowed are 12 real ones.
    fast = SimpleNamespace(monotonic=lambda: time.monotonic() * 500)
    monkeypatch.setattr(loop, "time", fast)
    monkeypatch.setattr(loop, "TICK_SECONDS", 0.01)
    fake_ai.script.append(Reply(text="Thought about it.", first_token_delay=0.5))
    patient = ai_settings.model_copy(update={"ai_first_token_timeout_seconds": allowed_seconds})
    cid = new_conversation(patient)
    queue(patient, cid)
    with chat_worker(patient):
        wait_for(lambda: statuses(patient) == [status], f"the turn to be {status}")
    [answer] = fetch(patient, "SELECT content FROM messages WHERE role = 'assistant'")
    assert answer.content == ("Thought about it." if status == "done" else "")


def test_the_http_client_waits_longer_than_the_first_token_may_take(
    ai_settings: Settings, fake_ai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []
    inner = fake_ai.transport()

    class Recording(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            waits.append(request.extensions["timeout"]["read"])
            return await inner.handle_async_request(request)

    monkeypatch.setattr(ai_client, "transport", Recording())

    async def ask(seconds: int) -> None:
        settings = ai_settings.model_copy(update={"ai_first_token_timeout_seconds": seconds})
        client = AiClient(settings)
        try:
            async for _ in client.stream_chat(model="test-orchestrator", messages=[]):
                pass
        finally:
            await client.close()

    asyncio.run(ask(900))
    asyncio.run(ask(10))
    assert waits[0] > 900
    # A short first-token limit does not shorten the wait between later tokens.
    assert waits[1] == ai_client.REQUEST_TIMEOUT_SECONDS


def test_a_turn_ends_at_the_wall_clock_limit(
    panel: Panel, model: FakeOpenAI, ai_settings: Settings
) -> None:
    model.script.append(Reply(text="word " * 2000, token_delay=0.05))
    short = ai_settings.model_copy(update={"ai_turn_timeout_seconds": 1})
    cid = panel.new()
    with chat_worker(short), panel.send(cid) as response:
        last = list(read_frames(response))[-1]
    assert (last.event, last.data["kind"]) == ("error", "turn_timeout")
    ended = panel.detail(cid)
    assert (ended["turn"]["status"], ended["messages"][-1]["state"]) == ("error", "interrupted")
    # A viewer that opens the conversation later can tell this from a failure of the model.
    assert ended["turn"]["error_kind"] == "turn_timeout"


def test_the_first_token_limit_must_fit_in_the_turn_limit() -> None:
    with pytest.raises(ValidationError, match="BEACON_AI_FIRST_TOKEN_TIMEOUT_SECONDS"):
        Settings(ai_first_token_timeout_seconds=600, ai_turn_timeout_seconds=300)


# --- the queue ----------------------------------------------------------------------------


def queue(settings: Settings, cid: str, model: str = "test-orchestrator") -> str:
    async def go(db: AsyncSession) -> str:
        return (await turns.start(db, cid, model, "hello")).turn_id

    return run_db(settings, go)


def statuses(settings: Settings) -> list[str]:
    return [r.status for r in fetch(settings, "SELECT status FROM chat_turns ORDER BY created_at")]


def test_a_turn_over_the_limit_waits_and_says_so(
    panel: Panel, worker: ChatWorker, model: FakeOpenAI
) -> None:
    model.script.append(Reply(text="word " * 2000, token_delay=0.05))
    first, second = panel.new(), panel.new()
    panel.leave_after(first, "delta")

    # The first event a waiting turn sends is that it waits.
    [waiting] = panel.leave_after(second, "status")
    assert waiting.data["state"] == "queued"
    behind = panel.detail(second)
    assert behind["answering"] is True
    assert (behind["turn"]["status"], behind["turn"]["queue_position"]) == ("queued", 1)
    assert len(model.chat_requests) == 1

    panel.http.post(f"{panel.turn_url(first)}/stop")
    ended = panel.wait_ended(second)
    assert (ended["turn"]["status"], ended["turn"]["queue_position"]) == ("done", None)


def test_each_endpoint_has_its_own_limit(ai_settings: Settings) -> None:
    both = ai_settings.model_copy(
        update={
            "openrouter_api_key": SecretStr("sk-or-test-key"),
            "openrouter_models": "far/model",
            "openrouter_purposes": "beacon.chat",
            "openrouter_max_running_turns": 2,
        }
    )
    for name in ("test-orchestrator", "test-orchestrator", "far/model", "far/model", "far/model"):
        queue(both, new_conversation(both), name)

    async def claim_all(db: AsyncSession) -> list[str]:
        taken = []
        while (claimed := await turns.claim(db, both)) is not None:
            taken.append(claimed.model)
        return taken

    assert run_db(both, claim_all) == ["test-orchestrator", "far/model", "far/model"]


def test_racing_workers_do_not_exceed_the_limit(ai_settings: Settings) -> None:
    for _ in range(6):
        queue(ai_settings, new_conversation(ai_settings))

    async def race() -> list[turns.ClaimedTurn | None]:
        engine = create_engine(ai_settings.database_url)
        sessions = create_session_factory(engine)

        async def one() -> turns.ClaimedTurn | None:
            async with sessions() as db:
                claimed = await turns.claim(db, ai_settings)
                await db.commit()
                return claimed

        try:
            return await asyncio.gather(*(one() for _ in range(6)))
        finally:
            await engine.dispose()

    assert sum(claimed is not None for claimed in asyncio.run(race())) == 1
    assert sorted(statuses(ai_settings)) == ["queued"] * 5 + ["running"]


def test_racing_messages_start_one_turn(ai_settings: Settings) -> None:
    cid = new_conversation(ai_settings)

    async def race() -> list[Any]:
        engine = create_engine(ai_settings.database_url)
        sessions = create_session_factory(engine)

        async def one() -> None:
            async with sessions() as db:
                await turns.start(db, cid, "test-orchestrator", "hello")
                await db.commit()

        try:
            return await asyncio.gather(*(one() for _ in range(5)), return_exceptions=True)
        finally:
            await engine.dispose()

    refused = [str(r) for r in asyncio.run(race()) if r is not None]
    assert len(refused) == 4
    assert all("already answering" in reason for reason in refused)
    [count] = fetch(ai_settings, "SELECT count(*) AS n FROM messages")
    assert count.n == 1


def test_a_decided_proposal_continues_after_the_running_turn_once(ai_settings: Settings) -> None:
    cid = new_conversation(ai_settings)
    hold_turn(ai_settings, cid)
    roomy = ai_settings.model_copy(update={"ai_max_running_turns": 5})

    async def decide_twice(db: AsyncSession) -> turns.ClaimedTurn | None:
        await turns.continue_later(db, cid, "test-orchestrator")
        await turns.continue_later(db, cid, "test-orchestrator")
        return await turns.claim(db, roomy)

    assert run_db(ai_settings, decide_twice) is None
    assert sorted(statuses(ai_settings)) == ["queued", "running"]
    execute(ai_settings, "UPDATE chat_turns SET status = 'done' WHERE status = 'running'")
    assert run_db(ai_settings, lambda db: turns.claim(db, roomy)) is not None


def test_the_list_says_which_conversations_are_answering_or_waiting(
    ai_client_app: TestClient, ai_settings: Settings
) -> None:
    running, first, second, stopped, idle = (new_conversation(ai_settings) for _ in range(5))
    hold_turn(ai_settings, running)
    # The reaction to a decided proposal waits behind the turn that runs: the running one counts.
    run_db(ai_settings, lambda db: turns.continue_later(db, running, "test-orchestrator"))
    execute(
        ai_settings,
        "UPDATE chat_turns SET created_at = now() + interval '1 hour' WHERE status = 'queued'",
    )
    queue(ai_settings, first)
    queue(ai_settings, second)
    turn_id = queue(ai_settings, stopped)
    ai_client_app.post(f"/api/chat/conversations/{stopped}/turns/{turn_id}/stop")

    listed = {
        c["conversation_id"]: c["open_turn"]
        for c in ai_client_app.get("/api/chat/conversations").json()
    }
    assert (listed[running]["status"], listed[running]["queue_position"]) == ("running", None)
    assert listed[running]["started_at"] is not None
    assert listed[first] == {"status": "queued", "queue_position": 1, "started_at": None}
    assert listed[second] == {"status": "queued", "queue_position": 2, "started_at": None}
    assert (listed[stopped], listed[idle]) == (None, None)
    # A rename answers with the same summary.
    renamed = ai_client_app.patch(f"/api/chat/conversations/{second}", json={"title": "x"})
    assert renamed.json()["open_turn"] == listed[second]


def test_a_queued_reaction_follows_a_switch_of_model(ai_settings: Settings) -> None:
    cid = new_conversation(ai_settings)

    async def decide_switch_decide(db: AsyncSession) -> turns.ClaimedTurn | None:
        await turns.continue_later(db, cid, "test-orchestrator")
        await turns.continue_later(db, cid, "test-strong")
        return await turns.claim(db, ai_settings)

    claimed = run_db(ai_settings, decide_switch_decide)
    assert claimed is not None and claimed.model == "test-strong"


def test_an_archived_conversation_gets_no_reaction(ai_settings: Settings) -> None:
    cid = new_conversation(ai_settings)
    execute(ai_settings, "UPDATE conversations SET archived_at = now()")
    run_db(ai_settings, lambda db: turns.continue_later(db, cid, "test-orchestrator"))
    assert statuses(ai_settings) == []


def test_a_queued_turn_of_a_removed_model_is_never_sent(ai_settings: Settings) -> None:
    queue(ai_settings, new_conversation(ai_settings), "far/removed")
    queue(ai_settings, new_conversation(ai_settings))
    claimed = run_db(ai_settings, lambda db: turns.claim(db, ai_settings))
    assert claimed is not None and claimed.model == "test-orchestrator"
    assert statuses(ai_settings) == ["error", "running"]
    [row] = fetch(ai_settings, "SELECT error FROM chat_turns WHERE status = 'error'")
    assert "far/removed is no longer offered" in row.error


def test_an_approve_click_queues_the_models_reaction(
    ai_client_app: TestClient, ai_worker: ChatWorker, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    add_session(ai_settings, "s1")
    fake_ai.script.extend(
        [
            Reply(tool_calls=[ToolCall("ack_session", {"session_id": "s1"})]),
            Reply(text="Waiting for you."),
            Reply(text="Good, it is acknowledged."),
        ]
    )
    cid = new_conversation(ai_settings)
    queue(ai_settings, cid)
    wait_for(lambda: statuses(ai_settings) == ["done"], "the first turn")
    [proposal] = ai_client_app.get("/api/proposals").json()
    ai_client_app.post(f"/api/proposals/{proposal['proposal_id']}/approve")
    wait_for(lambda: statuses(ai_settings) == ["done", "done"], "the reaction")
    messages = ai_client_app.get(f"/api/chat/conversations/{cid}").json()["messages"]
    assert messages[-1]["content"] == "Good, it is acknowledged."


# --- telling the panel, and housekeeping -----------------------------------------------------


def test_a_finished_turn_reaches_the_live_stream(
    ai_client_app: TestClient, ai_settings: Settings, fake_ai: FakeOpenAI
) -> None:
    cid = new_conversation(ai_settings)
    with live_stream(ai_client_app) as next_message, chat_worker(ai_settings):
        turn_id = queue(ai_settings, cid)
        told = []
        while not told or told[-1]["status"] != "done":
            message = next_message()
            if message["type"] == "chat_turn":
                told.append(message)
    assert [m["status"] for m in told] == ["queued", "running", "done"]
    # Ids and a status: never the text.
    assert told[-1] == {
        "type": "chat_turn",
        "conversation_id": cid,
        "turn_id": turn_id,
        "status": "done",
    }


def test_logging_out_ends_an_open_stream(panel: Panel) -> None:
    # No worker: the turn stays queued, so only the logout can end the stream.
    cid = panel.new()
    with panel.send(cid) as response:
        frames = read_frames(response)
        assert next(frames).data["state"] == "queued"
        assert panel.http.post("/api/auth/logout").status_code == 204
        assert list(frames) == []


def test_with_ai_off_queued_turns_are_ended(ai_settings: Settings, settings: Settings) -> None:
    queue(ai_settings, new_conversation(ai_settings))
    run_job(ai_settings, "chat_turn_sweep")
    assert statuses(ai_settings) == ["queued"]
    run_job(settings, "chat_turn_sweep")
    assert statuses(ai_settings) == ["interrupted"]


def test_events_are_pruned_a_day_after_the_turn_and_messages_stay(ai_settings: Settings) -> None:
    old, recent = (new_conversation(ai_settings) for _ in range(2))
    for cid in (old, recent):
        turn_id = queue(ai_settings, cid)
        run_db(ai_settings, lambda db, c=cid, t=turn_id: turns.stop(db, c, t))
    execute(
        ai_settings,
        "UPDATE chat_turns SET finished_at = now() - interval '25 hours' "
        "WHERE conversation_id = :c",
        c=old,
    )
    run_job(ai_settings, "chat_turn_events_prune")
    kept = fetch(
        ai_settings,
        "SELECT DISTINCT conversation_id FROM chat_turn_events JOIN chat_turns USING (turn_id)",
    )
    assert [r.conversation_id for r in kept] == [recent]
    assert len(run_db(ai_settings, lambda db: store.messages(db, old))) == 1


# --- the routes' refusals --------------------------------------------------------------------


def test_turn_routes_need_login(client: TestClient) -> None:
    base = "/api/chat/conversations/c/turns/t"
    assert client.get(f"{base}/stream").status_code == 401
    assert client.post(f"{base}/stop").status_code == 401


def test_a_turn_is_only_found_in_its_own_conversation(
    ai_client_app: TestClient, ai_settings: Settings
) -> None:
    turn_id = queue(ai_settings, new_conversation(ai_settings))
    elsewhere = f"/api/chat/conversations/{new_conversation(ai_settings)}/turns/{turn_id}"
    assert ai_client_app.get(f"{elsewhere}/stream").status_code == 404
    assert ai_client_app.post(f"{elsewhere}/stop").status_code == 404
    assert statuses(ai_settings) == ["queued"]


@pytest.mark.parametrize("position", ["-1", "x", "99999999999"])
def test_a_bad_position_is_422(
    ai_client_app: TestClient, ai_settings: Settings, position: str
) -> None:
    cid = new_conversation(ai_settings)
    url = f"/api/chat/conversations/{cid}/turns/{queue(ai_settings, cid)}/stream"
    assert ai_client_app.get(url, params={"after": position}).status_code == 422
    assert ai_client_app.get(url, headers={"Last-Event-ID": position}).status_code == 422
