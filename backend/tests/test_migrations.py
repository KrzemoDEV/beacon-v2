import asyncio
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import ModuleType

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

import beacon.models  # noqa: F401  (registers the tables on Base.metadata)
from beacon.config import Settings
from beacon.db import Base, create_engine
from beacon.domain.directives import DirectiveKind
from beacon.ledger import append
from beacon.partitions import include_name
from tests.ai_helpers import execute
from tests.board_helpers import fetch, run_db
from tests.conftest import BACKEND_DIR, run_migrations
from tests.ledger_helpers import make_project


async def _extension_installed(url: str) -> bool:
    engine = create_engine(url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
            return result.scalar() == 1
    finally:
        await engine.dispose()


def test_pgvector_is_enabled_after_upgrade(database_url: str) -> None:
    assert asyncio.run(_extension_installed(database_url))


def test_migrations_round_trip(database_url: str) -> None:
    """Every migration must be reversible: down to nothing, then back up."""
    run_migrations(database_url, "base", downgrade=True)
    assert not asyncio.run(_extension_installed(database_url))

    run_migrations(database_url, "head")
    assert asyncio.run(_extension_installed(database_url))


async def _schema_drift(url: str) -> list[object]:
    engine = create_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.run_sync(
                lambda sync_conn: compare_metadata(
                    # The same filter migrations/env.py uses: runtime
                    # partitions are data, not schema.
                    MigrationContext.configure(sync_conn, opts={"include_name": include_name}),
                    Base.metadata,
                )
            )
    finally:
        await engine.dispose()


def test_models_match_migrations(database_url: str) -> None:
    """The ORM models and the migrated schema must describe the same tables.

    This is what `alembic revision --autogenerate` would find; an empty diff
    means nobody changed a model without writing its migration.
    """
    assert asyncio.run(_schema_drift(database_url)) == []


async def _try_to_rewrite_audit(url: str) -> list[str]:
    """Insert one audit row, then attempt an UPDATE and a DELETE on it."""
    engine = create_engine(url)
    errors: list[str] = []
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO audit (at, actor_kind, actor_id, action, outcome) "
                    "VALUES (now(), 'system', 'test', 'test.append_only', 'ok')"
                )
            )
        for statement in ("UPDATE audit SET outcome = 'error'", "DELETE FROM audit"):
            try:
                async with engine.begin() as conn:
                    await conn.execute(text(statement))
            except DBAPIError as exc:
                errors.append(str(exc.orig))
        async with engine.begin() as conn:
            # TRUNCATE does not fire row triggers; it is how tests reset the table.
            await conn.execute(text("TRUNCATE audit"))
    finally:
        await engine.dispose()
    return errors


def test_audit_is_append_only(database_url: str) -> None:
    errors = asyncio.run(_try_to_rewrite_audit(database_url))
    assert len(errors) == 2
    assert all("audit is append-only" in e for e in errors)


async def _check_constraint_names(url: str) -> set[tuple[str, str]]:
    engine = create_engine(url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT conrelid::regclass::text, conname FROM pg_constraint "
                    "WHERE contype = 'c' AND connamespace = current_schema()::regnamespace"
                )
            )
            return {(row[0], row[1]) for row in result}
    finally:
        await engine.dispose()


def test_check_constraint_names_match_models(database_url: str) -> None:
    """Every named CHECK in the models exists in the database under that exact name.

    Alembic autogenerate does not compare CHECK constraints, so a wrongly
    prefixed name (a missing op.f() in a migration) would go unnoticed.
    """
    expected = {
        (table.name, str(constraint.name))
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint) and constraint.name is not None
    }
    assert expected
    actual = asyncio.run(_check_constraint_names(database_url))
    assert expected <= actual, f"missing: {expected - actual}"


def test_downgrading_past_the_kb_trust_level_keeps_the_entries(settings: Settings) -> None:
    """Both entry tables are append-only, so the downgrade has to get around
    the trigger to rewrite rows that use the new level."""
    project_id = make_project(settings)

    async def write(db: AsyncSession) -> None:
        for type_ in ("finding", "status"):  # `status` entries live in the other table
            await append.append_system(
                db, project_id, type=type_, summary=f"from the kb: {type_}",
                source="beacon://kb", trust="kb",
            )  # fmt: skip

    run_db(settings, write)
    try:
        run_migrations(settings.database_url, "0011", downgrade=True)
        trusts = fetch(
            settings,
            "SELECT trust FROM ledger UNION ALL SELECT trust FROM ephemeral",
        )
        # Back to what the code before 0012 wrote for entries from the KB.
        assert [row.trust for row in trusts] == ["human", "human"]
    finally:
        run_migrations(settings.database_url, "head")
    # Back at head, the trigger is in place again.
    with pytest.raises(DBAPIError, match="append-only"):
        execute(settings, "UPDATE ledger SET summary = 'x'")


def _ledger_visibilities(settings: Settings) -> list[tuple[str, str]]:
    rows = fetch(
        settings,
        "SELECT summary, visibility FROM ledger UNION ALL "
        "SELECT summary, visibility FROM ephemeral ORDER BY summary",
    )
    return [(r.summary, r.visibility) for r in rows]


def test_lan_only_entries_become_shared_and_the_audience_columns_go(settings: Settings) -> None:
    """Two visibilities remain (D6): a ``lan-only`` entry becomes ``shared``,
    ``private`` stays private, embedded private chunks are purged and the
    ledger embed cursor starts over. The downgrade brings the old schema back
    with every machine on the narrow ``cloud`` audience."""
    project_id = make_project(settings)
    run_migrations(settings.database_url, "0027", downgrade=True)
    try:

        async def write(db: AsyncSession) -> None:
            for type_, visibility in (
                ("finding", "lan-only"),
                ("status", "lan-only"),  # `status` entries live in the ephemeral table
                ("finding", "private"),
            ):
                await append.append_system(
                    db, project_id, type=type_, summary=f"{visibility} {type_}",
                    source="beacon://panel", visibility=visibility,
                )  # fmt: skip

        run_db(settings, write)
        execute(
            settings,
            "INSERT INTO machines (machine_id, name, token_hash, enrolled_at, audience) "
            "VALUES ('m1', 'local-box', 'h', now(), 'lan')",
        )
        execute(
            settings,
            "INSERT INTO embeddings (source_kind, source_id, chunk_no, visibility, content, "
            "content_sha256, source_at, created_at) VALUES "
            "('ledger_entry', 'P', 0, 'private', 'p', 'p', now(), now()), "
            "('ledger_entry', 'L', 0, 'lan-only', 'l', 'l', now(), now())",
        )
        execute(
            settings,
            "INSERT INTO embed_cursors (source_kind, last_seen_at, updated_at) "
            "VALUES ('ledger_entry', now(), now()), ('task_result', now(), now())",
        )

        run_migrations(settings.database_url, "head")

        assert _ledger_visibilities(settings) == [
            ("lan-only finding", "shared"),
            ("lan-only status", "shared"),
            ("private finding", "private"),
        ]
        audience_columns = fetch(
            settings,
            "SELECT table_name FROM information_schema.columns WHERE column_name = 'audience'",
        )
        assert audience_columns == []
        embedded = fetch(settings, "SELECT source_id, visibility FROM embeddings")
        assert [(r.source_id, r.visibility) for r in embedded] == [("L", "shared")]
        assert _column(settings, "SELECT source_kind FROM embed_cursors") == ["task_result"]
        with pytest.raises(DBAPIError, match="ck_ledger_visibility"):
            run_db(settings, write)

        async def write_status(db: AsyncSession) -> None:
            await append.append_system(
                db, project_id, type="status", summary="lan-only status",
                source="beacon://panel", visibility="lan-only",
            )  # fmt: skip

        with pytest.raises(DBAPIError, match="ck_ephemeral_visibility"):
            run_db(settings, write_status)

        run_migrations(settings.database_url, "0027", downgrade=True)

        run_db(settings, write)  # the old schema takes `lan-only` again
        assert _column(settings, "SELECT audience FROM machines") == ["cloud"]
    finally:
        run_migrations(settings.database_url, "head")
    # Back at head, both triggers are in place again.
    for table in ("ledger", "ephemeral"):
        with pytest.raises(DBAPIError, match="append-only"):
            execute(settings, f"UPDATE {table} SET summary = 'x'")


def test_entries_that_came_back_from_the_kb_are_relabelled(settings: Settings) -> None:
    """Rows written before the `kb` trust level carry `human`; the upgrade
    relabels exactly the ones that came from the KB."""
    project_id = make_project(settings)
    run_migrations(settings.database_url, "0014", downgrade=True)
    try:

        async def write(db: AsyncSession) -> None:
            await append.append_system(
                db,
                project_id,
                type="finding",
                summary="from the kb",
                source="beacon://kb",
                trust="human",
            )
            await append.append_system(
                db,
                project_id,
                type="finding",
                summary="from the panel",
                source="beacon://panel",
                trust="human",
            )

        run_db(settings, write)
        run_migrations(settings.database_url, "head")
        rows = fetch(settings, "SELECT summary, trust FROM ledger ORDER BY seq")
        assert [(r.summary, r.trust) for r in rows] == [
            ("from the kb", "kb"),
            ("from the panel", "human"),
        ]
    finally:
        run_migrations(settings.database_url, "head")


def test_machines_enrolled_before_the_agent_column_are_not_enabled(settings: Settings) -> None:
    """The upgrade must not let Beacon act on a machine nobody opted in."""
    run_migrations(settings.database_url, "0015", downgrade=True)
    try:
        execute(
            settings,
            "INSERT INTO machines (machine_id, name, token_hash, enrolled_at) "
            "VALUES ('m1', 'old-box', 'h', now())",
        )

        run_migrations(settings.database_url, "head")

        rows = fetch(settings, "SELECT agent_enabled FROM machines")
        assert [r.agent_enabled for r in rows] == [False]
    finally:
        run_migrations(settings.database_url, "head")


def test_projects_created_before_the_threshold_column_use_the_default(
    settings: Settings,
) -> None:
    """Upgrading changes nothing for existing projects: NULL means the
    server default."""
    run_migrations(settings.database_url, "0016", downgrade=True)
    try:
        execute(
            settings,
            "INSERT INTO projects (project_id, slug, name, created_at) "
            "VALUES ('p1', 'demo', 'Demo', now())",
        )

        run_migrations(settings.database_url, "head")

        rows = fetch(settings, "SELECT stale_after_seconds FROM projects")
        assert [r.stale_after_seconds for r in rows] == [None]
    finally:
        run_migrations(settings.database_url, "head")


def _minute(minute: int) -> datetime:
    return datetime(2026, 11, 30, 12, minute, tzinfo=UTC)


# 0022 deletes the sessions that belong to no project, so the sessions the tests
# below carry across it belong to this one.
OLD_PROJECT = (
    "INSERT INTO projects (project_id, slug, name, created_at) "
    "VALUES ('p-old', 'old', 'Old', now())"
)


def _old_session(session_id: str) -> str:
    return (
        "INSERT INTO sessions (session_id, machine, tool, status, first_seen_at, "
        "last_event_at, last_event_received_at, project_id) VALUES "
        f"('{session_id}', 'mac-mini', 'claude-code', 'idle', now(), now(), now(), 'p-old')"
    )


RECEIVED_EARLY = "'2026-11-30 12:05:01+00'"
RECEIVED_LATE = "'2026-11-30 12:05:02+00'"
RECEIVED_AT_TEN = "'2026-11-30 12:10:00+00'"
MONTH_AHEAD = "'2026-12-30 12:00:00+00'"


def _old_event(
    event_id: str,
    session_id: str,
    hook: str,
    message: str | None,
    minute: int,
    *,
    at: str | None = None,
    received: str = "now()",
) -> str:
    """``at`` and ``received`` are SQL timestamps; ``at`` replaces the minute."""
    quoted = "NULL" if message is None else f"'{message}'"
    event_at = at if at is not None else f"'2026-11-30 12:{minute:02d}:00+00'"
    return (
        "INSERT INTO events (event_id, session_id, machine, tool, hook_event_name, status, "
        f"message, event_at, received_at) VALUES ('{event_id}', '{session_id}', 'mac-mini', "
        f"'claude-code', '{hook}', 'idle', {quoted}, {event_at}, {received})"
    )


# The upgrade's expected result for _insert_old_turns, by session_id.
BACKFILLED = [
    ("answered", "finished", "fixed", _minute(2)),
    ("blank-stop", "prompt", "hello", _minute(1)),
    ("skewed", "prompt", "on time", _minute(20)),
    ("tie", "finished", "second", _minute(5)),
    ("tool-last", "prompt", "run tests", _minute(1)),
    ("tools-only", None, None, None),
    ("waiting", "prompt", "deploy it", _minute(3)),
]


def _insert_old_turns(settings: Settings) -> None:
    """Sessions and events as they were before 0018, one case per session."""
    execute(settings, OLD_PROJECT)
    for session_id, *_ in BACKFILLED:
        execute(settings, _old_session(session_id))
    for statement in (
        _old_event("a1", "answered", "UserPromptSubmit", "fix it", 1),
        _old_event("a2", "answered", "Stop", "fixed", 2),
        _old_event("t1", "tool-last", "UserPromptSubmit", "run tests", 1),
        _old_event("t2", "tool-last", "PreToolUse", "Bash: pytest", 2),
        _old_event("b1", "blank-stop", "UserPromptSubmit", "hello", 1),
        _old_event("b2", "blank-stop", "Stop", " \n", 2),
        _old_event("b3", "blank-stop", "Stop", None, 3),
        _old_event("o1", "tools-only", "PreToolUse", "Bash: ls", 1),
        _old_event("o2", "tools-only", "SessionStart", "started", 2),
        # Same timestamp: the one received last wins (as at ingest), not
        # the greater event_id.
        _old_event("e-b", "tie", "UserPromptSubmit", "first", 5, received=RECEIVED_EARLY),
        _old_event("e-a", "tie", "Stop", "second", 5, received=RECEIVED_LATE),
        # A clock a month ahead is clamped to five minutes past receipt
        # (12:15), as at ingest, so the later real prompt (12:20) wins.
        _old_event("s1", "skewed", "Stop", "ahead", 0, at=MONTH_AHEAD, received=RECEIVED_AT_TEN),
        _old_event("s2", "skewed", "UserPromptSubmit", "on time", 20, received="now()"),
        _old_event("w1", "waiting", "UserPromptSubmit", "deploy it", 3),
    ):
        execute(settings, statement)


def _last_turns(settings: Settings) -> list[tuple[object, ...]]:
    rows = fetch(
        settings,
        "SELECT session_id, last_turn_kind, last_turn_message, last_turn_at "
        "FROM sessions ORDER BY session_id",
    )
    return [tuple(row) for row in rows]


@pytest.fixture
def last_turn_migration(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The 0018 migration module that the next ``run_migrations`` executes.

    Alembic loads every migration file afresh for each command, so patching a
    loaded module changes nothing unless the command reuses that load: every
    command in the test gets this one ``ScriptDirectory``.
    """
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))
    monkeypatch.setattr(ScriptDirectory, "from_config", lambda config: script)
    migration = script.get_revision("0018")
    assert migration is not None
    return migration.module


def test_sessions_that_already_have_events_get_their_last_turn_backfilled(
    settings: Settings,
) -> None:
    """Per session: the newest prompt or final answer with words in it."""
    run_migrations(settings.database_url, "0017", downgrade=True)
    try:
        _insert_old_turns(settings)

        run_migrations(settings.database_url, "head")

        assert _last_turns(settings) == BACKFILLED
        # Alone, the clock running ahead is stored clamped, never as reported.
        execute(settings, "DELETE FROM events WHERE event_id = 's2'")
        run_migrations(settings.database_url, "0017", downgrade=True)
        run_migrations(settings.database_url, "head")
        [skewed] = fetch(settings, "SELECT last_turn_at FROM sessions WHERE session_id = 'skewed'")
        assert skewed.last_turn_at == _minute(15)
    finally:
        run_migrations(settings.database_url, "head")


def test_a_backfill_in_many_small_batches_picks_the_same_turns(
    settings: Settings, last_turn_migration: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seven sessions in batches of two: three full batches and a partial one."""
    monkeypatch.setattr(last_turn_migration, "BATCH_SIZE", 2)
    run_migrations(settings.database_url, "0017", downgrade=True)
    try:
        _insert_old_turns(settings)

        run_migrations(settings.database_url, "head")

        assert _last_turns(settings) == BACKFILLED
    finally:
        run_migrations(settings.database_url, "head")


@dataclass(frozen=True)
class _OldEvent:
    event_id: str
    session_id: str
    hook: str
    message: str | None
    at: datetime
    received: datetime


def _random_old_events(rng: random.Random, sessions: int) -> list[_OldEvent]:
    """Few distinct minutes, so equal times and equal receipts are common; a
    clock a month ahead on some events; blank and missing messages."""
    start = datetime(2026, 11, 30, 12, tzinfo=UTC)
    hooks = ["UserPromptSubmit", "Stop", "PreToolUse", "SessionStart"]
    messages = [None, "", " \n", "fix it", "done", "Bash: ls"]
    events = []
    for s in range(sessions):
        for _ in range(rng.randint(0, 10)):
            received = start + timedelta(minutes=rng.randint(0, 4))
            behind = timedelta(minutes=rng.randint(0, 3))
            ahead = rng.random() < 0.2
            at = received + timedelta(days=30) if ahead else received - behind
            events.append(
                _OldEvent(
                    event_id=f"e{len(events):04d}",
                    session_id=f"s{s:02d}",
                    hook=rng.choice(hooks),
                    message=rng.choice(messages),
                    at=at,
                    received=received,
                )
            )
    return events


def _newest_turns(session_ids: list[str], events: list[_OldEvent]) -> list[tuple[object, ...]]:
    """The expected backfill, computed in Python instead of SQL."""
    expected: list[tuple[object, ...]] = []
    for session_id in session_ids:
        turns = [
            e
            for e in events
            if e.session_id == session_id
            and e.hook in ("UserPromptSubmit", "Stop")
            and e.message
            and e.message.strip()
        ]
        if not turns:
            expected.append((session_id, None, None, None))
            continue

        def turn_at(e: _OldEvent) -> datetime:
            return min(e.at, e.received + timedelta(minutes=5))

        newest = max(turns, key=lambda e: (turn_at(e), e.received, e.event_id))
        kind = "prompt" if newest.hook == "UserPromptSubmit" else "finished"
        expected.append((session_id, kind, newest.message, turn_at(newest)))
    return expected


def test_a_batched_backfill_of_generated_history_matches_an_independent_oracle(
    settings: Settings, last_turn_migration: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Forty sessions in batches of three: thirteen full batches and a partial one."""
    monkeypatch.setattr(last_turn_migration, "BATCH_SIZE", 3)
    session_ids = [f"s{s:02d}" for s in range(40)]
    events = _random_old_events(random.Random(18), len(session_ids))
    run_migrations(settings.database_url, "0017", downgrade=True)
    try:
        execute(settings, OLD_PROJECT)
        execute(
            settings,
            "INSERT INTO sessions (session_id, machine, tool, status, first_seen_at, "
            "last_event_at, last_event_received_at, project_id) SELECT s, 'mac-mini', "
            "'claude-code', 'idle', now(), now(), now(), 'p-old' "
            "FROM unnest(CAST(:ids AS text[])) AS s",
            ids=session_ids,
        )
        execute(
            settings,
            "INSERT INTO events (event_id, session_id, machine, tool, hook_event_name, status, "
            "message, event_at, received_at) SELECT e, s, 'mac-mini', 'claude-code', h, 'idle', "
            "m, a, r FROM unnest(CAST(:e AS text[]), CAST(:s AS text[]), CAST(:h AS text[]), "
            "CAST(:m AS text[]), CAST(:a AS timestamptz[]), CAST(:r AS timestamptz[])) "
            "AS t(e, s, h, m, a, r)",
            e=[e.event_id for e in events],
            s=[e.session_id for e in events],
            h=[e.hook for e in events],
            m=[e.message for e in events],
            a=[e.at for e in events],
            r=[e.received for e in events],
        )

        run_migrations(settings.database_url, "head")

        assert _last_turns(settings) == _newest_turns(session_ids, events)
    finally:
        run_migrations(settings.database_url, "head")


class Interrupted(Exception):
    """Stands in for whatever stops a migration half-way (a crash, a kill)."""


# A turn the live ingest records for 'tie' while the backfill runs.
LIVE_TURN = (
    "UPDATE sessions SET last_turn_kind = 'prompt', last_turn_message = 'live', "
    "last_turn_at = :at WHERE session_id = 'tie'"
)
WITH_LIVE_TURN = [
    ("tie", "prompt", "live", _minute(30)) if row[0] == "tie" else row for row in BACKFILLED
]


def test_a_backfill_interrupted_after_one_batch_resumes_on_the_next_run(
    settings: Settings, last_turn_migration: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(last_turn_migration, "BATCH_SIZE", 2)
    run_migrations(settings.database_url, "0017", downgrade=True)
    try:
        _insert_old_turns(settings)
        backfill_batch = last_turn_migration._backfill_batch
        batches_done: list[list[str]] = []

        def one_batch_then_crash(bind: Connection, session_ids: list[str]) -> None:
            if batches_done:
                raise Interrupted
            backfill_batch(bind, session_ids)
            batches_done.append(session_ids)

        with monkeypatch.context() as patch, pytest.raises(Interrupted):
            patch.setattr(last_turn_migration, "_backfill_batch", one_batch_then_crash)
            run_migrations(settings.database_url, "head")

        # The schema step and the first batch are committed, 0018 is not
        # stamped yet, so the next start runs the whole migration again.
        [version] = fetch(settings, "SELECT version_num FROM alembic_version")
        assert version.version_num == "0017"
        assert _last_turns(settings) == [
            *BACKFILLED[:2],
            *[(session_id, None, None, None) for session_id, *_ in BACKFILLED[2:]],
        ]
        # Meanwhile a live ingest records a newer turn for a session the
        # backfill has not reached: the next run must not overwrite it.
        execute(settings, LIVE_TURN, at=_minute(30))

        # Up to 0018 only: the stamp below is this migration's, whatever the head is.
        run_migrations(settings.database_url, "0018")

        assert _last_turns(settings) == WITH_LIVE_TURN
        [version] = fetch(settings, "SELECT version_num FROM alembic_version")
        assert version.version_num == "0018"
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'sessions' AND column_name LIKE 'last_turn%' ORDER BY 1",
        )
        assert [c.column_name for c in columns] == [
            "last_turn_at",
            "last_turn_kind",
            "last_turn_message",
        ]
        constraints = fetch(
            settings,
            "SELECT conname FROM pg_constraint WHERE conname = 'ck_sessions_last_turn_kind'",
        )
        assert len(constraints) == 1
    finally:
        run_migrations(settings.database_url, "head")


def test_a_turn_written_while_its_batch_runs_is_not_overwritten(
    settings: Settings, last_turn_migration: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ingest may record a turn between a batch's choice of sessions and
    its UPDATE; the backfilled turn is older and must not replace it."""
    monkeypatch.setattr(last_turn_migration, "BATCH_SIZE", 2)
    backfill_batch = last_turn_migration._backfill_batch

    def ingest_then_backfill(bind: Connection, session_ids: list[str]) -> None:
        if "tie" in session_ids:
            # The migration's own connection is in autocommit mode, so this
            # write is committed before the batch starts, as a live one would be.
            bind.execute(text(LIVE_TURN), {"at": _minute(30)})
        backfill_batch(bind, session_ids)

    monkeypatch.setattr(last_turn_migration, "_backfill_batch", ingest_then_backfill)
    run_migrations(settings.database_url, "0017", downgrade=True)
    try:
        _insert_old_turns(settings)

        run_migrations(settings.database_url, "head")

        assert _last_turns(settings) == WITH_LIVE_TURN
    finally:
        run_migrations(settings.database_url, "head")


def test_downgrading_past_the_last_turn_drops_its_columns(settings: Settings) -> None:
    try:
        run_migrations(settings.database_url, "0017", downgrade=True)
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'sessions' AND column_name LIKE 'last_turn%'",
        )
        constraints = fetch(
            settings,
            "SELECT conname FROM pg_constraint WHERE conname = 'ck_sessions_last_turn_kind'",
        )
        assert columns == []
        assert constraints == []
    finally:
        run_migrations(settings.database_url, "head")


def test_the_last_turn_kind_is_a_closed_set(settings: Settings) -> None:
    with pytest.raises(DBAPIError, match="ck_sessions_last_turn_kind"):
        execute(
            settings,
            "INSERT INTO sessions (session_id, machine, tool, status, first_seen_at, "
            "last_event_at, last_event_received_at, news_at, last_turn_kind) VALUES ('s', 'm', "
            "'t', 'idle', now(), now(), now(), now(), 'thinking')",
        )


def _directive(settings: Settings, directive_id: str, kind: str) -> None:
    execute(
        settings,
        "INSERT INTO directives (directive_id, session_id, kind, payload, created_at, "
        "created_by_kind, created_by_id, expires_at) VALUES (:id, 's', :kind, '{}', now(), "
        "'human', 'owner', now() + interval '1 hour')",
        id=directive_id,
        kind=kind,
    )


def _old_session_for_directives(settings: Settings) -> None:
    execute(settings, OLD_PROJECT)
    execute(
        settings,
        "INSERT INTO sessions (session_id, machine, tool, status, first_seen_at, "
        "last_event_at, last_event_received_at, news_at, project_id) VALUES ('s', 'm', "
        "'claude-code', 'idle', now(), now(), now(), now(), 'p-old')",
    )


def test_open_sessions_that_finished_a_prompt_become_ready_and_seen(settings: Settings) -> None:
    run_migrations(settings.database_url, "0057", downgrade=True)
    try:
        execute(settings, OLD_PROJECT)
        # Per session: its tool and old status, and its hooks in the order they were received,
        # each with the minute it happened.
        for session_id, tool, status, hooks in [
            ("answered", "claude-code", "idle", [("SessionStart", 0), ("Stop", 1)]),
            ("asked", "claude-code", "waiting", [("Stop", 0), ("PermissionRequest", 1)]),
            ("closed", "claude-code", "waiting", [("SessionEnd", 0), ("Notification", 1)]),
            ("failed", "claude-code", "waiting", [("StopFailure", 0), ("Notification", 1)]),
            ("failing", "claude-code", "error", [("Stop", 0), ("StopFailure", 1)]),
            ("late-stop", "claude-code", "idle", [("SessionStart", 2), ("Stop", 1)]),
            ("late-tool", "claude-code", "idle", [("Stop", 2), ("PostToolUse", 1)]),
            ("omp-retry", "omp", "waiting", [("Stop", 0), ("Notification", 1)]),
            ("reminded", "claude-code", "waiting", [("Stop", 0), ("Notification", 1)]),
            ("restarted", "claude-code", "idle", [("Stop", 0), ("SessionStart", 1)]),
            ("silent", "claude-code", "idle", []),
            ("tool", "claude-code", "error", [("Stop", 0), ("PostToolUseFailure", 1)]),
            (
                "tool-asks",
                "claude-code",
                "waiting",
                [("PostToolUseFailure", 0), ("Notification", 1)],
            ),
        ]:
            execute(settings, _old_session(session_id))
            for order, (hook, minute) in enumerate(hooks):
                received = f"'2026-11-30 12:1{order}:00+00'"
                event = _old_event(
                    f"{session_id}-{hook}", session_id, hook, hook, minute, received=received
                )
                execute(settings, event)
            execute(
                settings,
                f"UPDATE sessions SET tool = '{tool}', status = '{status}', last_message = 'old' "
                f"WHERE session_id = '{session_id}'",
            )
            execute(
                settings,
                f"UPDATE events SET tool = '{tool}' WHERE session_id = '{session_id}'",
            )

        run_migrations(settings.database_url, "head")

        query = (
            "SELECT session_id, status, last_message, acked_at IS NOT NULL "
            "FROM sessions ORDER BY session_id"
        )
        failed = fetch(settings, "SELECT session_id FROM sessions WHERE turn_failed ORDER BY 1")
        assert [row.session_id for row in failed] == ["failed", "failing"]
        assert [tuple(row) for row in fetch(settings, query)] == [
            ("answered", "ready", "Stop", True),
            ("asked", "waiting", "old", False),
            ("closed", "done", "SessionEnd", False),
            ("failed", "error", "StopFailure", False),
            ("failing", "error", "StopFailure", False),
            ("late-stop", "idle", "old", False),
            ("late-tool", "ready", "Stop", True),
            ("omp-retry", "waiting", "old", False),
            ("reminded", "ready", "Stop", True),
            ("restarted", "idle", "old", False),
            ("silent", "idle", "old", False),
            ("tool", "error", "old", False),
            ("tool-asks", "waiting", "old", False),
        ]

        run_migrations(settings.database_url, "0057", downgrade=True)
        statuses = {row.status for row in fetch(settings, "SELECT status FROM sessions")}
        assert statuses == {"idle", "waiting", "error", "done"}
    finally:
        run_migrations(settings.database_url, "head")


def test_every_directive_kind_passes_the_database_check(settings: Settings) -> None:
    _old_session_for_directives(settings)

    for kind in DirectiveKind:
        _directive(settings, f"d-{kind.value}", kind.value)

    rows = fetch(settings, "SELECT kind FROM directives ORDER BY kind")
    assert [r.kind for r in rows] == sorted(k.value for k in DirectiveKind)


def test_downgrading_past_operator_messages_deletes_only_them(settings: Settings) -> None:
    _old_session_for_directives(settings)
    _directive(settings, "reply", "operator_message")
    _directive(settings, "withdrawal", "withdraw_task")
    try:
        run_migrations(settings.database_url, "0018", downgrade=True)

        rows = fetch(settings, "SELECT directive_id FROM directives")
        assert [r.directive_id for r in rows] == ["withdrawal"]
        with pytest.raises(DBAPIError, match="ck_directives_kind"):
            _directive(settings, "reply-again", "operator_message")
    finally:
        run_migrations(settings.database_url, "head")
    # Back at head, a reply can be stored again.
    _directive(settings, "reply-at-head", "operator_message")


# --- 0022: only sessions that belong to a project are kept ----------------------


def _unlinked_session(
    settings: Settings, session_id: str, remote: str | None, cwd: str, first: int, last: int
) -> None:
    execute(
        settings,
        "INSERT INTO sessions (session_id, machine, tool, status, cwd, git_remote, first_seen_at, "
        "last_event_at, last_event_received_at) VALUES (:id, 'mac-mini', 'claude-code', 'idle', "
        ":cwd, :remote, :first, :last, :last)",
        id=session_id,
        cwd=cwd,
        remote=remote,
        first=_minute(first),
        last=_minute(last),
    )


def _task(settings: Settings, task_id: str, status: str, session_id: str, *, live: bool) -> None:
    execute(
        settings,
        "INSERT INTO tasks (task_id, title, brief, status, created_at, updated_at, "
        "created_by_kind, created_by_id) VALUES (:id, 't', 'b', :status, now(), now(), "
        "'human', 'owner')",
        id=task_id,
        status=status,
    )
    execute(
        settings,
        "INSERT INTO assignments (assignment_id, task_id, session_id, machine, claimed_at, "
        "released_at, outcome) VALUES (:a, :id, :session, 'mac-mini', now(), "
        "CASE WHEN :live THEN NULL ELSE now() END, CASE WHEN :live THEN NULL ELSE 'review' END)",
        a=f"a-{task_id}",
        id=task_id,
        session=session_id,
        live=live,
    )


def _window(settings: Settings, source_id: str, session_id: str | None, kind: str) -> None:
    execute(
        settings,
        "INSERT INTO embeddings (source_kind, source_id, chunk_no, session_id, content, "
        "content_sha256, source_at, created_at) VALUES (:kind, :id, 0, :session, :id, :id, "
        "now(), now())",
        kind=kind,
        id=source_id,
        session=session_id,
    )


def _column(settings: Settings, sql: str) -> list[object]:
    return [row[0] for row in fetch(settings, sql)]


def test_sessions_of_no_project_are_purged_and_their_repos_remembered(settings: Settings) -> None:
    run_migrations(settings.database_url, "0021", downgrade=True)
    try:
        execute(settings, OLD_PROJECT)
        execute(settings, _old_session("kept"))  # belongs to a project
        # Two sessions of one repo, one of another, one with no repo at all.
        _unlinked_session(settings, "a", "github.com/ex/gone", "/work/a", 1, 5)
        _unlinked_session(settings, "b", "github.com/ex/gone", "/work/b", 3, 9)
        _unlinked_session(settings, "c", "github.com/ex/other", "/work/c", 2, 2)
        _unlinked_session(settings, "bare", None, "/work/bare", 4, 4)
        for event_id, session_id in [
            ("e-kept", "kept"),
            ("e-a1", "a"),
            ("e-a2", "a"),
            ("e-b", "b"),
        ]:
            execute(settings, _old_event(event_id, session_id, "Stop", "done", 1))
        execute(settings, _old_event("e-c", "c", "Stop", "done", 1))
        # The board: a task held by an unlinked session goes back in the queue (its
        # assignment is deleted with the session, and a held task with no lease
        # would be stuck); one held by a kept session, and finished work, stay.
        _task(settings, "held", "in_progress", "a", live=True)
        _task(settings, "finished", "review", "a", live=False)
        _task(settings, "mine", "in_progress", "kept", live=True)
        for directive_id, session_id in [("d-a", "a"), ("d-kept", "kept")]:
            execute(
                settings,
                "INSERT INTO directives (directive_id, session_id, kind, payload, created_at, "
                "created_by_kind, created_by_id, expires_at) VALUES (:id, :session, "
                "'operator_message', '{}', now(), 'human', 'owner', now() + interval '1 hour')",
                id=directive_id,
                session=session_id,
            )
        # Derived data of the deleted events is deleted too, the rest stays.
        _window(settings, "e-a1", "a", "transcript_window")
        _window(settings, "e-kept", "kept", "transcript_window")
        _window(settings, "task-result", None, "task_result")

        run_migrations(settings.database_url, "head")

        assert _column(settings, "SELECT session_id FROM sessions") == ["kept"]
        assert _column(settings, "SELECT event_id FROM events") == ["e-kept"]
        assert dict(fetch(settings, "SELECT task_id, status FROM tasks")) == {
            "held": "queued",
            "finished": "review",
            "mine": "in_progress",
        }
        assert _column(settings, "SELECT assignment_id FROM assignments") == ["a-mine"]
        assert _column(settings, "SELECT directive_id FROM directives") == ["d-kept"]
        assert sorted(_column(settings, "SELECT source_id FROM embeddings")) == [
            "e-kept",
            "task-result",
        ]
        remotes = fetch(settings, "SELECT * FROM seen_remotes ORDER BY remote_url_normalized")
        assert [
            (r.remote_url_normalized, r.first_seen_at, r.last_seen_at, r.event_count, r.example_cwd)
            for r in remotes
        ] == [
            ("github.com/ex/gone", _minute(1), _minute(9), 3, "/work/b"),
            ("github.com/ex/other", _minute(2), _minute(2), 1, "/work/c"),
        ]
    finally:
        run_migrations(settings.database_url, "head")


# --- 0032: the summary line of a stored tool message ----------------------------


def test_downgrading_past_tool_previews_keeps_the_messages(settings: Settings) -> None:
    execute(
        settings,
        "INSERT INTO conversations (conversation_id, title, created_at, updated_at) "
        "VALUES ('c-preview', 't', now(), now())",
    )
    execute(
        settings,
        "INSERT INTO messages (message_id, conversation_id, seq, role, content, tool_call_id, "
        "tool_name, preview, tool_ok, created_at) VALUES ('m-tool', 'c-preview', 1, 'tool', "
        "'{}', 'call-1', 'list_sessions', '4 sessions, 2 alerting', true, now())",
    )
    try:
        run_migrations(settings.database_url, "0031", downgrade=True)
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'messages' AND column_name IN ('preview', 'tool_ok')",
        )
        assert columns == []
        assert [r.message_id for r in fetch(settings, "SELECT message_id FROM messages")] == [
            "m-tool"
        ]
    finally:
        run_migrations(settings.database_url, "head")
    # Back at head the message is there; its summary was not kept.
    rows = fetch(settings, "SELECT preview, tool_ok FROM messages WHERE message_id = 'm-tool'")
    assert [(r.preview, r.tool_ok) for r in rows] == [(None, None)]


# --- 0033: stop_session joins the hard floor --------------------------------------


def test_a_stored_auto_stop_session_becomes_confirm(settings: Settings) -> None:
    """0033 turns a stored ``auto`` for stop_session into ``confirm`` before the
    CHECK is tightened; the downgrade loosens the CHECK and leaves the row."""
    run_migrations(settings.database_url, "0032", downgrade=True)
    try:
        for action in ("stop_session", "ack_session"):
            execute(
                settings,
                "INSERT INTO action_policies (action, policy, updated_at, updated_by) "
                "VALUES (:action, 'auto', now(), 'owner')",
                action=action,
            )

        run_migrations(settings.database_url, "0033")
        rows = fetch(settings, "SELECT action, policy FROM action_policies ORDER BY action")
        # Only the floored action changed.
        assert [tuple(r) for r in rows] == [("ack_session", "auto"), ("stop_session", "confirm")]
        with pytest.raises(DBAPIError, match="ck_action_policies_hard_floor"):
            execute(settings, "UPDATE action_policies SET policy = 'auto'")

        run_migrations(settings.database_url, "0032", downgrade=True)
        rows = fetch(settings, "SELECT action, policy FROM action_policies ORDER BY action")
        assert [tuple(r) for r in rows] == [("ack_session", "auto"), ("stop_session", "confirm")]
        # The old CHECK floors three actions only.
        execute(settings, "UPDATE action_policies SET policy = 'auto'")
    finally:
        run_migrations(settings.database_url, "head")
    rows = fetch(settings, "SELECT action, policy FROM action_policies ORDER BY action")
    assert [tuple(r) for r in rows] == [("ack_session", "auto"), ("stop_session", "confirm")]


def test_kb_writes_in_conflict_get_their_reason_and_state_time(settings: Settings) -> None:
    """0031: a stored conflict keeps its cause (read from the old error text)
    and its time; the downgrade drops the new columns again."""
    run_migrations(settings.database_url, "0030", downgrade=True)
    try:
        at = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        execute(
            settings,
            "INSERT INTO projects (project_id, slug, name, created_at) "
            "VALUES ('p1', 'demo', 'Demo', now())",
        )
        for path, state, conflict_at, error in [
            ("a", "conflict", at, "deleted outside Beacon"),
            ("b", "conflict", at, "edited outside Beacon"),
            ("c", "ok", None, None),
        ]:
            execute(
                settings,
                "INSERT INTO kb_writes (path, project_id, kind, state, conflict_at, last_error) "
                "VALUES (:path, 'p1', 'digest', :state, :conflict_at, :error)",
                path=path,
                state=state,
                conflict_at=conflict_at,
                error=error,
            )

        run_migrations(settings.database_url, "head")
        rows = fetch(
            settings,
            "SELECT path, conflict_reason, state_changed_at, private_left_out "
            "FROM kb_writes ORDER BY path",
        )
        assert [tuple(r) for r in rows] == [
            ("a", "deleted", at, 0),
            ("b", "edited", at, 0),
            ("c", None, None, 0),
        ]
        assert (
            fetch(settings, "SELECT supersedes_entry_id, supersedes_ref FROM kb_adr_requests") == []
        )

        run_migrations(settings.database_url, "0030", downgrade=True)
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns WHERE column_name IN "
            "('conflict_reason', 'state_changed_at', 'private_left_out', 'supersedes_entry_id', "
            "'supersedes_ref')",
        )
        assert columns == []
    finally:
        run_migrations(settings.database_url, "head")


def test_tasks_from_before_the_criteria_column_start_with_no_ticks(settings: Settings) -> None:
    """0029 adds ``tasks.acceptance_checks``: an old task gets ``[]``, and the
    downgrade drops the column with its ticks."""
    run_migrations(settings.database_url, "0028", downgrade=True)
    try:
        execute(
            settings,
            "INSERT INTO tasks (task_id, title, brief, status, acceptance, created_at, "
            "updated_at, created_by_kind, created_by_id) VALUES ('t1', 't', 'b', 'review', "
            "'- [ ] tests pass', now(), now(), 'human', 'owner')",
        )

        run_migrations(settings.database_url, "0029")
        assert [
            r.acceptance_checks for r in fetch(settings, "SELECT acceptance_checks FROM tasks")
        ] == [[]]
        execute(
            settings,
            "UPDATE tasks SET acceptance_checks = "
            '\'[{"n": 1, "text_sha": "x", "session_at": null, "session_id": null, '
            '"owner_at": "2026-12-15T09:00:00+00:00"}]\'::jsonb',
        )

        run_migrations(settings.database_url, "0028", downgrade=True)
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'tasks' AND column_name = 'acceptance_checks'",
        )
        assert columns == []
        assert [r.task_id for r in fetch(settings, "SELECT task_id FROM tasks")] == ["t1"]
    finally:
        run_migrations(settings.database_url, "head")


def test_review_runs_from_before_the_verdict_and_plan_columns_have_neither(
    settings: Settings,
) -> None:
    """0030 adds ``review_runs.verdict`` (a closed set) and ``plan``: a run that
    exists already has NULL in both, and the downgrade drops the columns but
    keeps the run."""
    run_migrations(settings.database_url, "0029", downgrade=True)
    try:
        execute(
            settings,
            "INSERT INTO tasks (task_id, title, brief, status, created_at, updated_at, "
            "created_by_kind, created_by_id) VALUES ('t1', 't', 'b', 'review', now(), now(), "
            "'human', 'owner')",
        )
        execute(
            settings,
            "INSERT INTO review_runs (run_id, task_id, pr_number, commit_sha, model, status, "
            "summary, created_at) VALUES ('r1', 't1', 1, 'abc', 'm', 'done', 'Old.', now())",
        )

        run_migrations(settings.database_url, "0030")

        (row,) = fetch(settings, "SELECT summary, verdict, plan FROM review_runs")
        assert (row.summary, row.verdict, row.plan) == ("Old.", None, None)
        execute(
            settings,
            "UPDATE review_runs SET verdict = 'changes', "
            'plan = \'{"planned": ["a.py"], "skipped": []}\'::jsonb',
        )
        with pytest.raises(DBAPIError, match="verdict"):
            execute(settings, "UPDATE review_runs SET verdict = 'approve'")

        run_migrations(settings.database_url, "0029", downgrade=True)
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'review_runs' AND column_name IN ('verdict', 'plan')",
        )
        assert columns == []
        assert [r.run_id for r in fetch(settings, "SELECT run_id FROM review_runs")] == ["r1"]
    finally:
        run_migrations(settings.database_url, "head")


def test_a_database_stamped_before_the_verdict_columns_existed_is_repaired(
    settings: Settings,
) -> None:
    """Revision 0030 first shipped as a no-op placeholder: a database migrated
    then is stamped 0030-0038 with no ``verdict`` or ``plan`` and would never
    get them. 0039 adds what is missing, and does nothing where it is there."""
    try:
        # What such a database looks like: at 0038, the columns never added.
        # (Down to 0039 first: the revisions after it are not part of the picture.)
        run_migrations(settings.database_url, "0039", downgrade=True)
        execute(settings, "ALTER TABLE review_runs DROP CONSTRAINT ck_review_runs_verdict")
        execute(settings, "ALTER TABLE review_runs DROP COLUMN verdict, DROP COLUMN plan")
        execute(settings, "UPDATE alembic_version SET version_num = '0038'")

        run_migrations(settings.database_url, "0039")

        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'review_runs' AND column_name IN ('verdict', 'plan') "
            "ORDER BY column_name",
        )
        assert [c.column_name for c in columns] == ["plan", "verdict"]
        execute(
            settings,
            "INSERT INTO tasks (task_id, title, brief, status, created_at, updated_at, "
            "created_by_kind, created_by_id) VALUES ('t1', 't', 'b', 'review', now(), now(), "
            "'human', 'owner')",
        )
        execute(
            settings,
            "INSERT INTO review_runs (run_id, task_id, pr_number, commit_sha, model, status, "
            "summary, verdict, created_at) VALUES ('r1', 't1', 1, 'abc', 'm', 'done', 's', "
            "'merge', now())",
        )
        with pytest.raises(DBAPIError, match="ck_review_runs_verdict"):
            execute(settings, "UPDATE review_runs SET verdict = 'approve'")

        # Already there (a database that went through the real 0030): a no-op,
        # and the downgrade leaves the columns to 0030's own downgrade.
        run_migrations(settings.database_url, "0038", downgrade=True)
        run_migrations(settings.database_url, "0050")
        (row,) = fetch(settings, "SELECT verdict FROM review_runs")
        assert row.verdict == "merge"
    finally:
        run_migrations(settings.database_url, "head")


def _audit_actors(settings: Settings) -> list[tuple[str, str]]:
    rows = fetch(
        settings, "SELECT actor_kind, actor_id FROM audit WHERE action = 'kb.write' ORDER BY id"
    )
    return [(r.actor_kind, r.actor_id) for r in rows]


def _ledger_actors(settings: Settings) -> list[tuple[str, str]]:
    rows = fetch(settings, "SELECT summary, actor_kind FROM ledger ORDER BY seq")
    return [(r.summary, r.actor_kind) for r in rows]


def test_the_kb_link_gets_its_own_actor_kind_and_gives_it_back(settings: Settings) -> None:
    """0036: rows the KB writer and poller wrote as ``orchestrator`` become
    ``kb`` (the audit log and the ledger, around their append-only
    triggers); the chat's rows stay ``orchestrator``. The downgrade maps
    ``kb`` back and drops ``audit.detail``."""
    project_id = make_project(settings)
    run_migrations(settings.database_url, "0035", downgrade=True)
    try:
        for actor_id in ("kb-writer", "orchestrator", "kb-poller"):
            execute(
                settings,
                "INSERT INTO audit (at, actor_kind, actor_id, action, outcome) "
                "VALUES (now(), 'orchestrator', :id, 'kb.write', 'ok')",
                id=actor_id,
            )

        async def write(db: AsyncSession) -> None:
            for summary, source, trust in [
                ("ended in the kb", "beacon://kb", "kb"),
                ("not from the kb", "beacon://panel", "system"),
            ]:
                await append.append_system(
                    db,
                    project_id,
                    type="finding",
                    summary=summary,
                    source=source,
                    trust=trust,
                    actor_kind="orchestrator",
                )

        run_db(settings, write)

        run_migrations(settings.database_url, "head")
        assert _audit_actors(settings) == [
            ("kb", "kb-writer"),
            ("orchestrator", "orchestrator"),
            ("kb", "kb-poller"),
        ]
        assert _ledger_actors(settings) == [
            ("ended in the kb", "kb"),
            ("not from the kb", "orchestrator"),
        ]
        execute(
            settings,
            "INSERT INTO audit (at, actor_kind, actor_id, action, outcome, detail) "
            "VALUES (now(), 'kb', 'kb-writer', 'kb.write', 'refused', 'kb conflict: page edited')",
        )
        with pytest.raises(DBAPIError, match="ck_audit_detail"):
            execute(
                settings,
                "INSERT INTO audit (at, actor_kind, actor_id, action, outcome, detail) "
                "VALUES (now(), 'human', 'owner', 'x', 'ok', E'two\\nlines')",
            )

        run_migrations(settings.database_url, "0035", downgrade=True)
        assert _audit_actors(settings) == [
            ("orchestrator", "kb-writer"),
            ("orchestrator", "orchestrator"),
            ("orchestrator", "kb-poller"),
            ("orchestrator", "kb-writer"),
        ]
        assert _ledger_actors(settings) == [
            ("ended in the kb", "orchestrator"),
            ("not from the kb", "orchestrator"),
        ]
        columns = fetch(
            settings,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'audit' AND column_name = 'detail'",
        )
        assert columns == []
        # The append-only triggers the relabelling lifted are back.
        triggers = fetch(
            settings,
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN "
            "('audit_append_only', 'ledger_append_only', 'ephemeral_append_only') "
            "AND tgrelid IN ('audit'::regclass, 'ledger'::regclass, 'ephemeral'::regclass) "
            "ORDER BY tgname",
        )
        assert [t.tgname for t in triggers] == [
            "audit_append_only",
            "ephemeral_append_only",
            "ledger_append_only",
        ]
        for statement in ("UPDATE audit SET outcome = 'error'", "DELETE FROM ledger"):
            with pytest.raises(DBAPIError, match="append-only"):
                execute(settings, statement)
        with pytest.raises(DBAPIError, match="ck_audit_actor_kind"):
            execute(
                settings,
                "INSERT INTO audit (at, actor_kind, actor_id, action, outcome) "
                "VALUES (now(), 'kb', 'kb-writer', 'kb.write', 'ok')",
            )
    finally:
        run_migrations(settings.database_url, "head")


# --- 0045: ADR drafts ------------------------------------------------------------------


def test_downgrading_past_adr_drafts_fails_the_requests_waiting_for_one(
    settings: Settings,
) -> None:
    project_id = make_project(settings, "adr-down")
    for seq, state in ((1, "awaiting_draft"), (2, "drafted"), (3, "pending")):
        execute(
            settings,
            "INSERT INTO kb_adr_requests (project_id, ledger_seq, entry_id, subject, state, "
            "attempts, created_at) VALUES (:p, :seq, :e, 's', :state, 0, now())",
            p=project_id,
            seq=seq,
            e=f"e{seq}",
            state=state,
        )
    try:
        run_migrations(settings.database_url, "0044", downgrade=True)
        rows = fetch(
            settings,
            "SELECT ledger_seq, state, error, done_at FROM kb_adr_requests ORDER BY ledger_seq",
        )
        assert [(r.ledger_seq, r.state) for r in rows] == [
            (1, "failed"),
            (2, "failed"),
            (3, "pending"),
        ]
        assert rows[0].error.startswith("ADR draft support was removed")
        assert rows[0].done_at is not None and rows[2].done_at is None
    finally:
        run_migrations(settings.database_url, "head")


# --- 0049: code reviews on a machine ------------------------------------------------


def test_downgrading_past_code_reviews_deletes_only_those_actions(settings: Settings) -> None:
    def action(action_id: str, kind: str) -> None:
        execute(
            settings,
            "INSERT INTO agent_actions (action_id, machine_id, kind, params, params_digest, "
            "actor_kind, actor_id, state, created_at, expires_at) VALUES (:id, 'm-review', :kind, "
            "'{}', '', 'human', 'cli', 'succeeded', now(), now())",
            id=action_id,
            kind=kind,
        )

    execute(
        settings,
        "INSERT INTO machines (machine_id, name, token_hash, enrolled_at) "
        "VALUES ('m-review', 'studio', 'h', now())",
    )
    action("review", "review_pull")
    action("listing", "list_sessions")
    try:
        run_migrations(settings.database_url, "0048", downgrade=True)

        rows = fetch(settings, "SELECT action_id FROM agent_actions")
        assert [r.action_id for r in rows] == ["listing"]
        with pytest.raises(DBAPIError, match="ck_agent_actions_kind"):
            action("review-again", "review_pull")
    finally:
        run_migrations(settings.database_url, "head")


# --- 0050: pull requests get a table of their own ----------------------------------------


def _reviewed_task(
    settings: Settings, task_id: str, repo: str, number: int | None, *, moved_to: str | None = None
) -> None:
    """A task of the old schema, with its pull request in its own columns."""
    execute(
        settings,
        "INSERT INTO tasks (task_id, title, brief, status, created_at, updated_at, "
        "created_by_kind, created_by_id, repo, base_branch, work_branch, pr_number, pr_url, "
        "pr_state, pr_head_sha, pr_checked_at) VALUES (:t, 'Title of ' || :t, 'b', 'review', "
        "now(), now(), 'human', 'owner', :repo, 'develop', 'beacon/' || :t, :n, :url, :state, "
        ":sha, now())",
        t=task_id,
        repo=moved_to or repo,
        n=number,
        url=None if number is None else f"https://github.com/{repo.split('/', 1)[1]}/pull/{number}",
        state=None if number is None else "merged",
        sha=None if number is None else "a" * 40,
    )


def _review_rows(
    settings: Settings, name: str, task_id: str, number: int, sha: str, *, url: str | None = None
) -> None:
    """A run, a submitted review (``url``: GitHub's link to it) and a comment
    of both, on pull request ``number``."""
    execute(
        settings,
        "INSERT INTO review_runs (run_id, task_id, pr_number, commit_sha, model, status, "
        "created_at) VALUES (:id, :t, :n, :sha, 'm', 'done', now())",
        id=name,
        t=task_id,
        n=number,
        sha=sha,
    )
    execute(
        settings,
        "INSERT INTO code_reviews (review_id, task_id, pr_number, commit_sha, event, state, "
        "actor_kind, actor_id, github_url, created_at) VALUES (:id, :t, :n, :sha, 'APPROVE', "
        "'submitted', 'human', 'owner', :url, now())",
        id=name,
        t=task_id,
        n=number,
        sha=sha,
        url=url,
    )
    execute(
        settings,
        "INSERT INTO review_comments (comment_id, task_id, pr_number, commit_sha, path, line, "
        "side, body, author_kind, run_id, state, review_id, created_at, updated_at) VALUES "
        "(:id, :t, :n, :sha, 'a.py', 1, 'RIGHT', 'Why?', 'human', :id, 'submitted', :id, now(), "
        "now())",
        id=name,
        t=task_id,
        n=number,
        sha=sha,
    )


REVIEWS_OF_TASKS = """
SELECT r.run_id AS id, r.task_id, r.pr_number, c.review_id, m.run_id, m.body
FROM review_runs r
JOIN code_reviews c ON (c.review_id, c.task_id, c.pr_number) = (r.run_id, r.task_id, r.pr_number)
JOIN review_comments m
  ON (m.comment_id, m.task_id, m.pr_number) = (r.run_id, r.task_id, r.pr_number)
ORDER BY r.run_id
"""
PULLS_OF_TASKS = (
    "SELECT task_id, pr_number, pr_url, pr_state, pr_head_sha, pr_checked_at "
    "FROM tasks ORDER BY task_id"
)


def test_pull_requests_and_their_reviews_survive_the_move_to_their_own_table(
    settings: Settings,
) -> None:
    run_migrations(settings.database_url, "0049", downgrade=True)
    try:
        execute(
            settings,
            "INSERT INTO projects (project_id, slug, name, created_at) "
            "VALUES ('p1', 'demo', 'Demo', now())",
        )
        execute(
            settings,
            "INSERT INTO project_repos (remote_url_normalized, project_id, added_at) "
            "VALUES ('github.com/acme/widgets', 'p1', now())",
        )
        _reviewed_task(settings, "t1", "github.com/acme/widgets", 7)
        _reviewed_task(settings, "t2", "github.com/acme/gadgets", 7, moved_to="github.com/acme/new")
        _reviewed_task(settings, "t3", "github.com/acme/widgets", None)
        # The task's pull request, and an earlier one that was closed and replaced.
        _review_rows(settings, "now", "t1", 7, "a" * 40)
        link = "https://github.com/Acme/widgets/pull/5#pullrequestreview-1"
        _review_rows(settings, "earlier", "t1", 5, "b" * 40, url=link)
        _review_rows(settings, "other", "t2", 7, "a" * 40)
        tasks_before = fetch(settings, PULLS_OF_TASKS)
        reviews_before = fetch(settings, REVIEWS_OF_TASKS)
        assert len(reviews_before) == 3

        run_migrations(settings.database_url, "0050")

        pulls = fetch(
            settings,
            "SELECT p.repo, p.number, p.state, p.project_id, p.title, p.head_branch, p.head_sha, "
            "p.url, t.task_id, r.run_id, c.review_id, m.comment_id FROM pull_requests p "
            "LEFT JOIN tasks t USING (pull_id) JOIN review_runs r USING (pull_id) "
            "JOIN code_reviews c USING (pull_id) JOIN review_comments m USING (pull_id) "
            "ORDER BY p.repo, p.number",
        )
        gadgets, widgets = "github.com/acme/gadgets", "github.com/acme/widgets"
        assert [tuple(row) for row in pulls] == [
            # The repository the pull request is in, not the one its task moved to.
            (gadgets, 7, "merged", None, "Title of t2", "beacon/t2", "a" * 40)
            + (f"https://{gadgets}/pull/7", "t2", "other", "other", "other"),
            # Not known to be closed: open until the next sync reads it.
            (widgets, 5, "open", "p1", "Title of t1", "beacon/t1", "b" * 40)
            + (f"https://{widgets}/pull/5", None, "earlier", "earlier", "earlier"),
            (widgets, 7, "merged", "p1", "Title of t1", "beacon/t1", "a" * 40)
            + (f"https://{widgets}/pull/7", "t1", "now", "now", "now"),
        ]
        # A pull request without a task cannot go back: the old schema has no place for it.
        execute(
            settings,
            "INSERT INTO pull_requests (pull_id, repo, number, title, url, state, draft, "
            "from_fork, base_branch, head_branch, head_sha, created_at, updated_at, checked_at) "
            "VALUES ('byhand', 'github.com/acme/widgets', 9, 't', 'u', 'open', false, true, "
            "'main', 'beacon/t3', 'abc', now(), now(), now())",
        )
        execute(
            settings,
            "INSERT INTO review_runs (run_id, pull_id, commit_sha, model, status, created_at) "
            "VALUES ('byhand', 'byhand', 'abc', 'm', 'done', now())",
        )

        run_migrations(settings.database_url, "0049", downgrade=True)

        assert fetch(settings, PULLS_OF_TASKS) == tasks_before
        assert fetch(settings, REVIEWS_OF_TASKS) == reviews_before
        assert len(fetch(settings, "SELECT 1 FROM review_runs")) == 3
    finally:
        run_migrations(settings.database_url, "head")


def _audited(settings: Settings, task_id: str, action: str, detail: str | None) -> None:
    execute(
        settings,
        "INSERT INTO audit (at, actor_kind, actor_id, action, target, outcome, detail) "
        "VALUES (clock_timestamp(), 'human', 'owner', :action, :t, 'ok', :detail)",
        action=action,
        t=task_id,
        detail=detail,
    )


def test_a_review_of_an_uncertain_repository_moves_to_a_stand_in_not_to_a_guess(
    settings: Settings,
) -> None:
    """A queued task could be moved to another repository, so the number its
    old reviews name may be another pull request's there."""
    new = "github.com/acme/new"
    run_migrations(settings.database_url, "0049", downgrade=True)
    try:
        # Reviewed elsewhere as number 5, moved, now new#9; new#5 is another task's.
        _reviewed_task(settings, "collides", new, 9)
        _review_rows(settings, "collides-old", "collides", 5, "b" * 40)
        _review_rows(settings, "collides-now", "collides", 9, "a" * 40)
        _reviewed_task(settings, "owner", new, 5)
        _review_rows(settings, "owner-now", "owner", 5, "a" * 40)
        # The same, and nobody has the number yet: the next sync may.
        _reviewed_task(settings, "moved", new, 12)
        _review_rows(settings, "moved-old", "moved", 4, "b" * 40)
        # Reviewed elsewhere as number 6, moved, and linked to new#6: the number is no proof.
        _reviewed_task(settings, "same", new, 6)
        _audited(settings, "same", "task.create", None)
        _review_rows(settings, "same-old", "same", 6, "b" * 40)
        _audited(settings, "same", "task.update", "changed=repo,title")
        _review_rows(settings, "same-now", "same", 6, "a" * 40)
        # Never moved, by the audit log: the earlier number is certain.
        _reviewed_task(settings, "stayed", new, 21)
        _audited(settings, "stayed", "task.create", None)
        _review_rows(settings, "stayed-old", "stayed", 20, "b" * 40)
        _audited(settings, "stayed", "task.update", "changed=title")
        # The old schema let two tasks name one pull request, and any number or link.
        _reviewed_task(settings, "twin", new, 9)
        _review_rows(settings, "twin-now", "twin", 9, "a" * 40)
        _reviewed_task(settings, "broken", new, 0)
        execute(
            settings, "UPDATE tasks SET pr_url = NULL, pr_state = NULL WHERE task_id = 'broken'"
        )
        _review_rows(settings, "broken-now", "broken", 0, "a" * 40)
        # Both reviews of the shared one are on their way.
        execute(settings, "UPDATE code_reviews SET state = 'pending' WHERE pr_number = 9")
        tasks_before = fetch(settings, PULLS_OF_TASKS)
        reviews_before = fetch(settings, REVIEWS_OF_TASKS)

        run_migrations(settings.database_url, "0050")

        assert {
            row.run_id: (row.repo, row.number, row.state)
            for row in fetch(
                settings,
                "SELECT r.run_id, p.repo, p.number, p.state FROM review_runs r "
                "JOIN pull_requests p USING (pull_id) JOIN code_reviews c USING (pull_id) "
                "JOIN review_comments m USING (pull_id) "
                "WHERE r.run_id = c.review_id AND r.run_id = m.comment_id",
            )
        } == {
            "collides-old": ("unknown/collides", 5, "closed"),
            "collides-now": (new, 9, "merged"),
            "owner-now": (new, 5, "merged"),
            "moved-old": ("unknown/moved", 4, "closed"),
            "same-old": ("unknown/same", 6, "closed"),
            "same-now": (new, 6, "merged"),
            "stayed-old": (new, 20, "open"),
            "twin-now": ("unknown/twin", 9, "merged"),
            "broken-now": ("unknown/broken", 0, "closed"),
        }
        linked = "SELECT t.task_id, p.number FROM tasks t JOIN pull_requests p USING (pull_id)"
        assert {row.task_id: row.number for row in fetch(settings, linked)} == {
            row.task_id: row.pr_number for row in tasks_before
        }

        run_migrations(settings.database_url, "0049", downgrade=True)

        assert fetch(settings, REVIEWS_OF_TASKS) == reviews_before
        links = [(row.task_id, row.pr_number, row.pr_url) for row in tasks_before]
        after = fetch(settings, PULLS_OF_TASKS)
        assert [(row.task_id, row.pr_number, row.pr_url) for row in after] == links
    finally:
        run_migrations(settings.database_url, "head")


# --- 0051: reviews run on the operator's machines ----------------------------------------


def test_reviews_of_the_old_model_stay_as_history_and_its_drafts_do_not(
    settings: Settings,
) -> None:
    add_comment = (
        "INSERT INTO review_comments (comment_id, pull_id, commit_sha, path, line, side, body, "
        "author_kind, run_id, title, evidence, state, created_at, updated_at) VALUES "
        "(:id, 'p', 'abc', 'a.py', 1, 'RIGHT', 'Why?', :author, 'done', 'T', 'x = 1', :state, "
        "now() - interval '1 hour', now() - :edited * interval '1 hour')"
    )
    try:
        run_migrations(settings.database_url, "0050", downgrade=True)
        execute(
            settings,
            "INSERT INTO pull_requests (pull_id, repo, number, title, url, state, draft, "
            "from_fork, base_branch, head_branch, head_sha, created_at, updated_at, checked_at) "
            "VALUES ('p', 'github.com/acme/widgets', 1, 't', 'u', 'open', false, false, 'main', "
            "'x', 'abc', now(), now(), now())",
        )
        for run_id, status in (("done", "done"), ("open", "running")):
            execute(
                settings,
                "INSERT INTO review_runs (run_id, pull_id, commit_sha, model, status, verdict, "
                "created_at) VALUES (:id, 'p', 'abc', 'old', :status, 'merge', now())",
                id=run_id,
                status=status,
            )
        model = "reviewer_model"
        execute(settings, add_comment, id="untouched", author=model, state="draft", edited=1)
        execute(settings, add_comment, id="edited", author=model, state="draft", edited=0)
        execute(settings, add_comment, id="sent", author=model, state="submitted", edited=1)
        execute(settings, add_comment, id="mine", author="human", state="draft", edited=1)
        execute(
            settings,
            "INSERT INTO jobs (kind, run_after, created_at) "
            "VALUES ('review_model_run', now(), now())",
        )

        run_migrations(settings.database_url, "0051")

        runs = fetch(settings, "SELECT run_id, status, brief, error FROM review_runs ORDER BY 1")
        assert [(r.run_id, r.status, r.brief) for r in runs] == [
            ("done", "done", None),
            ("open", "failed", None),
        ]
        assert "start a new one" in runs[1].error
        comments = fetch(settings, "SELECT comment_id, state, author_kind FROM review_comments")
        assert {c.comment_id: (c.state, c.author_kind) for c in comments} == {
            "untouched": ("discarded", model),
            "edited": ("draft", "human"),
            "sent": ("submitted", model),
            "mine": ("draft", "human"),
        }
        assert fetch(settings, "SELECT 1 FROM jobs WHERE kind = 'review_model_run'") == []

        run_migrations(settings.database_url, "0050", downgrade=True)
        assert len(fetch(settings, "SELECT verdict FROM review_runs")) == 2
    finally:
        run_migrations(settings.database_url, "head")
