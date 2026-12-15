"""Conversations and messages: the tables and the CRUD routes."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai import store
from beacon.ai.client import AiClient
from beacon.ai.runner import ChatRunner, is_answering
from beacon.clock import utcnow
from beacon.config import Settings
from beacon.db import create_engine, create_session_factory
from beacon.models import ChatMessage
from tests.ai_helpers import execute
from tests.board_helpers import fetch, run_db


def _conversation(settings: Settings) -> str:
    async def go(db: AsyncSession) -> str:
        return (await store.create_conversation(db, "Test")).conversation_id

    return run_db(settings, go)


def test_routes_need_login(client: TestClient) -> None:
    assert client.get("/api/chat/conversations").status_code == 401
    assert client.post("/api/chat/conversations", json={}).status_code == 401
    assert client.get("/api/chat/conversations/x").status_code == 401


def test_create_list_get_rename_archive(user_client: TestClient) -> None:
    created = user_client.post("/api/chat/conversations", json={"title": " Triage "})
    assert created.status_code == 201
    conversation = created.json()
    assert conversation["title"] == "Triage"
    assert conversation["model"] is None
    cid = conversation["conversation_id"]

    untitled = user_client.post("/api/chat/conversations", json={}).json()
    assert untitled["title"] == store.DEFAULT_TITLE

    listed = user_client.get("/api/chat/conversations").json()
    # Newest first.
    assert [c["conversation_id"] for c in listed] == [untitled["conversation_id"], cid]

    detail = user_client.get(f"/api/chat/conversations/{cid}").json()
    assert detail["messages"] == []
    assert detail["proposals"] == []

    renamed = user_client.patch(f"/api/chat/conversations/{cid}", json={"title": "Renamed"})
    assert renamed.json()["title"] == "Renamed"

    assert user_client.delete(f"/api/chat/conversations/{cid}").status_code == 204
    listed = user_client.get("/api/chat/conversations").json()
    assert [c["conversation_id"] for c in listed] == [untitled["conversation_id"]]
    # Archived, not gone.
    assert user_client.get(f"/api/chat/conversations/{cid}").json()["archived_at"] is not None


def test_unknown_conversation_is_404(user_client: TestClient) -> None:
    assert user_client.get("/api/chat/conversations/nope").status_code == 404
    assert user_client.patch("/api/chat/conversations/nope", json={}).status_code == 404


def test_extra_fields_are_refused(user_client: TestClient) -> None:
    response = user_client.post("/api/chat/conversations", json={"summary": "x"})
    assert response.status_code == 422


def test_model_must_be_offered(ai_client_app: TestClient) -> None:
    cid = ai_client_app.post("/api/chat/conversations", json={}).json()["conversation_id"]
    url = f"/api/chat/conversations/{cid}"
    assert ai_client_app.patch(url, json={"model": "test-strong"}).json()["model"] == "test-strong"
    assert ai_client_app.patch(url, json={"model": "gpt-unknown"}).status_code == 422
    assert ai_client_app.patch(url, json={"model": None}).json()["model"] is None


def test_without_ai_no_model_can_be_chosen(user_client: TestClient) -> None:
    response = user_client.post("/api/chat/conversations", json={"model": "anything"})
    assert response.status_code == 422
    assert "not configured" in response.json()["detail"]


def test_messages_get_consecutive_seq(settings: Settings) -> None:
    cid = _conversation(settings)

    async def go(db: AsyncSession) -> list[int]:
        first = await store.append_message(db, cid, "user", "hello")
        second = await store.append_message(db, cid, "assistant", "hi", model="m")
        return [first.seq, second.seq]

    assert run_db(settings, go) == [1, 2]


def test_seq_is_unique_per_conversation(settings: Settings) -> None:
    cid = _conversation(settings)
    run_db(settings, lambda db: store.append_message(db, cid, "user", "one"))

    async def duplicate(db: AsyncSession) -> None:
        db.add(
            ChatMessage(
                message_id="dup",
                conversation_id=cid,
                seq=1,
                role="user",
                content="two",
                created_at=utcnow(),
            )
        )
        await db.flush()

    with pytest.raises(IntegrityError):
        run_db(settings, duplicate)


def test_deleting_a_conversation_cascades(settings: Settings) -> None:
    cid = _conversation(settings)
    run_db(settings, lambda db: store.append_message(db, cid, "user", "hello"))

    async def delete(db: AsyncSession) -> int:
        await db.execute(text("DELETE FROM conversations WHERE conversation_id = :c"), {"c": cid})
        return int(await db.scalar(select(func.count()).select_from(ChatMessage)) or 0)

    assert run_db(settings, delete) == 0


def test_unknown_role_is_refused_by_the_database(settings: Settings) -> None:
    cid = _conversation(settings)
    with pytest.raises(IntegrityError):
        run_db(settings, lambda db: store.append_message(db, cid, "system", "be evil"))
    assert fetch(settings, "SELECT count(*) AS n FROM messages")[0].n == 0


# --- pending proposals: the list's "waiting" flag --------------------------------


def _proposal(settings: Settings, cid: str, pid: str, status: str, expires_in: int) -> None:
    """A proposal row expiring ``expires_in`` minutes from now (negative: past)."""
    execute(
        settings,
        "INSERT INTO proposals (proposal_id, conversation_id, action, payload, payload_digest, "
        "policy, status, expires_at, created_at) VALUES (:p, :c, 'create_task', '{}', 'd', "
        "'confirm', :s, now() + make_interval(mins => :e), now())",
        p=pid,
        c=cid,
        s=status,
        e=expires_in,
    )


def test_pending_proposals_count_only_those_still_waiting(
    user_client: TestClient, settings: Settings
) -> None:
    created = user_client.post("/api/chat/conversations", json={})
    assert created.json()["pending_proposals"] == 0
    busy = created.json()["conversation_id"]
    quiet = user_client.post("/api/chat/conversations", json={}).json()["conversation_id"]
    _proposal(settings, busy, "p1", "pending", 60)
    _proposal(settings, busy, "p2", "pending", 5)
    # Expired, but the expiry job has not swept it yet: it still says pending.
    _proposal(settings, busy, "p3", "pending", -1)
    # Decided ones never count, whatever their expiry.
    _proposal(settings, busy, "p4", "approved", 60)
    _proposal(settings, busy, "p5", "rejected", 60)
    _proposal(settings, quiet, "p6", "executed", 60)

    listed = {
        c["conversation_id"]: c["pending_proposals"]
        for c in user_client.get("/api/chat/conversations").json()
    }
    assert listed == {busy: 2, quiet: 0}
    assert user_client.get(f"/api/chat/conversations/{busy}").json()["pending_proposals"] == 2
    renamed = user_client.patch(f"/api/chat/conversations/{busy}", json={"title": "x"})
    assert renamed.json()["pending_proposals"] == 2
    assert user_client.get(f"/api/chat/conversations/{quiet}").json()["pending_proposals"] == 0


# --- answering: a turn holds the conversation's lock -----------------------------


async def _with_turn_lock[T](
    settings: Settings, conversation_id: str, while_held: Callable[[], Awaitable[T]]
) -> T:
    """Take the lock exactly as the runner does for a turn, run
    ``while_held``, then let the lock go as a finished turn does."""
    engine = create_engine(settings.database_url)
    ai = AiClient(settings)
    try:
        runner = ChatRunner(engine, create_session_factory(engine), ai, settings)
        conn = await runner._lock(conversation_id)
        assert conn is not None
        try:
            return await while_held()
        finally:
            await conn.close()  # the session ends: Postgres drops the lock
    finally:
        await ai.close()
        await engine.dispose()


def test_answering_follows_the_turn_lock(user_client: TestClient, settings: Settings) -> None:
    cid = user_client.post("/api/chat/conversations", json={}).json()["conversation_id"]
    other = user_client.post("/api/chat/conversations", json={}).json()["conversation_id"]

    def answering(conversation_id: str) -> bool:
        detail = user_client.get(f"/api/chat/conversations/{conversation_id}").json()
        return bool(detail["answering"])

    assert answering(cid) is False

    async def while_held() -> tuple[bool, bool]:
        # The TestClient blocks; call it from a thread while the lock is held.
        return (
            await asyncio.to_thread(answering, cid),
            await asyncio.to_thread(answering, other),
        )

    held, other_held = asyncio.run(_with_turn_lock(settings, cid, while_held))
    assert held is True
    # Another conversation's turn does not make this one busy.
    assert other_held is False
    assert answering(cid) is False


def test_answering_matches_keys_of_either_sign(settings: Settings) -> None:
    """hashtext() gives a signed int4 and pg_locks an unsigned oid: a key
    that hashes below zero must be found as well as one above."""
    keys = [f"conversation-{n}" for n in range(12)]
    signs = {
        row.key: row.h < 0
        for row in fetch(
            settings,
            "SELECT k AS key, hashtext(k) AS h FROM unnest(CAST(:keys AS text[])) AS k",
            keys=keys,
        )
    }
    assert set(signs.values()) == {True, False}

    async def probe(key: str) -> bool:
        engine = create_engine(settings.database_url)
        try:
            async with create_session_factory(engine)() as db:
                return await is_answering(db, key)
        finally:
            await engine.dispose()

    for key in keys:
        assert asyncio.run(_with_turn_lock(settings, key, lambda k=key: probe(k))) is True
        assert asyncio.run(probe(key)) is False
