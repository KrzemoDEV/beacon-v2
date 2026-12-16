"""Phoenix's Postgres role and database: docker/phoenix-db-init/.

The scripts run the way compose runs them (init.sh inside a Postgres container, as the superuser,
the secrets in the environment), and every claim about the role is checked by connecting AS that
role. The tests have a server of their own: they create roles and the database `phoenix`, which
are global to a server.
"""

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import asyncpg
import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import ExecConfig

from tests.conftest import BACKEND_DIR, PGVECTOR_IMAGE

SCRIPTS = BACKEND_DIR.parent / "docker" / "phoenix-db-init"
SUPERUSER = "test"
PHOENIX_DB = "phoenix"

DB_PASSWORD = "0123456789abcdef0123456789abcdef"
ADMIN_PASSWORD = "fedcba9876543210fedcba9876543210"
SECRET = "00112233445566778899aabbccddeeff"
GOOD_ENV = {
    "PHOENIX_DB_PASSWORD": DB_PASSWORD,
    "PHOENIX_ADMIN_PASSWORD": ADMIN_PASSWORD,
    "PHOENIX_SECRET": SECRET,
}


@pytest.fixture(scope="module")
def server() -> Iterator[PostgresContainer]:
    container = PostgresContainer(PGVECTOR_IMAGE, username=SUPERUSER, driver=None)
    container.with_volume_mapping(SCRIPTS, "/phoenix-db-init", mode="ro")
    with container:
        yield container


def superuser_sql(server: PostgresContainer, database: str, sql: str) -> str:
    result = server.exec(
        ["psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-U", SUPERUSER, "-d", database]
        + ["-c", sql]
    )
    output = result.output.decode()
    assert result.exit_code == 0, output
    return output.strip()


@pytest.fixture
def database(server: PostgresContainer) -> Iterator[str]:
    """A fresh database shaped like Beacon's: a table with data in `public`, and `public` open to
    everyone for CREATE, as in a database first created by PostgreSQL 14 or older."""
    name = f"beacon_{uuid.uuid4().hex[:8]}"
    superuser_sql(server, "postgres", f"CREATE DATABASE {name}")
    superuser_sql(
        server,
        name,
        "CREATE TABLE public.sessions (id int PRIMARY KEY, title text);"
        "INSERT INTO public.sessions VALUES (1, 'a session');"
        "GRANT CREATE ON SCHEMA public TO PUBLIC;",
    )
    yield name
    superuser_sql(server, "postgres", f"DROP DATABASE IF EXISTS {PHOENIX_DB} WITH (FORCE)")
    # DROP OWNED also takes back the role's grants on objects every database shares (a server
    # setting, say): a test that failed before the script revoked one must not leave the role
    # undroppable for the next test.
    superuser_sql(
        server,
        name,
        "DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'phoenix') THEN"
        " DROP OWNED BY phoenix; END IF; END $$",
    )
    superuser_sql(server, "postgres", f"DROP DATABASE {name} WITH (FORCE)")
    superuser_sql(server, "postgres", "DROP ROLE IF EXISTS phoenix")


def run_init(
    server: PostgresContainer, database: str, env: dict[str, str] = GOOD_ENV
) -> tuple[int, str]:
    """The scripts, the way the phoenix-db-init service runs them."""
    result = server.exec(
        ExecConfig(
            command=["bash", "/phoenix-db-init/init.sh"],
            environment={"PGUSER": SUPERUSER, "PGDATABASE": database, **env},
        )
    )
    return result.exit_code, result.output.decode()


def init(server: PostgresContainer, database: str, env: dict[str, str] = GOOD_ENV) -> None:
    exit_code, output = run_init(server, database, env)
    assert exit_code == 0, output


def connect_as(
    server: PostgresContainer, user: str, password: str, database: str, sql: str
) -> list[Any]:
    """Run SQL as ``user``, over TCP with its password (as Phoenix connects)."""

    async def run() -> list[Any]:
        conn = await asyncpg.connect(
            host=server.get_container_host_ip(),
            port=int(server.get_exposed_port(5432)),
            user=user,
            password=password,
            database=database,
        )
        try:
            return [tuple(row) for row in await conn.fetch(sql)]
        finally:
            await conn.close()

    return asyncio.run(run())


def as_phoenix(
    server: PostgresContainer, sql: str, database: str = PHOENIX_DB, password: str = DB_PASSWORD
) -> list[Any]:
    return connect_as(server, "phoenix", password, database, sql)


def legacy_schema(server: PostgresContainer, database: str) -> str:
    """Whether Beacon's database still has a schema `phoenix` (count)."""
    return superuser_sql(
        server, database, "SELECT count(*) FROM pg_namespace WHERE nspname = 'phoenix'"
    )


def test_phoenix_gets_a_database_of_its_own_and_its_own_schema_in_it(
    server: PostgresContainer, database: str
) -> None:
    init(server, database)

    as_phoenix(server, "CREATE TABLE spans (id serial PRIMARY KEY, name text)")
    as_phoenix(server, "INSERT INTO spans (name) VALUES ('chat')")

    assert as_phoenix(server, "SELECT id, name FROM spans") == [(1, "chat")]
    # Unqualified names land in `phoenix`: the role's search_path.
    owner = "SELECT schemaname || ' ' || tableowner FROM pg_tables WHERE tablename = 'spans'"
    assert superuser_sql(server, PHOENIX_DB, owner) == "phoenix phoenix"
    assert (
        superuser_sql(
            server,
            PHOENIX_DB,
            f"SELECT datdba::regrole FROM pg_database WHERE datname = '{PHOENIX_DB}'",
        )
        == "phoenix"
    )
    assert legacy_schema(server, database) == "0"


def test_only_superusers_can_connect_to_beacons_database(
    server: PostgresContainer, database: str
) -> None:
    """LISTEN and NOTIFY need no privilege: a role that connects could read the panel's live
    updates and forge them. So no role but a superuser may connect at all."""
    bystander = f"{database}_bystander"
    superuser_sql(server, database, f"CREATE ROLE {bystander} LOGIN PASSWORD 'bystander'")
    try:
        init(server, database)

        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            as_phoenix(server, "LISTEN beacon_events", database=database)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            connect_as(server, bystander, "bystander", database, "SELECT 1")
        # Nor into Phoenix's: it is the role's alone.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            connect_as(server, bystander, "bystander", PHOENIX_DB, "SELECT 1")
        assert superuser_sql(server, database, "SELECT title FROM public.sessions") == "a session"
    finally:
        superuser_sql(server, "postgres", f"DROP ROLE {bystander}")


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE ROLE intruder",
        "CREATE DATABASE intruder",
        "SELECT rolpassword FROM pg_authid",
        "ALTER ROLE phoenix SUPERUSER",
        f"SET ROLE {SUPERUSER}",
    ],
    ids=[
        "create-role",
        "create-database",
        "read-password-hashes",
        "become-superuser",
        "set-role-superuser",
    ],
)
def test_the_role_has_no_powers_in_its_own_database(
    server: PostgresContainer, database: str, statement: str
) -> None:
    init(server, database)

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        as_phoenix(server, statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM public.sessions",
        "INSERT INTO public.sessions VALUES (2, 'planted')",
        "UPDATE public.sessions SET title = 'changed'",
        "DELETE FROM public.sessions",
        "TRUNCATE public.sessions",
        "CREATE TABLE public.planted (id int)",
        # A schema named like Beacon's role would come first in Beacon's search_path.
        f"CREATE SCHEMA {SUPERUSER}",
    ],
    ids=["read", "insert", "update", "delete", "truncate", "create-in-public", "create-schema"],
)
def test_beacons_tables_stay_closed_even_to_a_connection(
    server: PostgresContainer, database: str, statement: str
) -> None:
    """Were the right to connect given back by hand, the role would still reach nothing."""
    init(server, database)
    superuser_sql(server, database, f"GRANT CONNECT ON DATABASE {database} TO phoenix")

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        as_phoenix(server, statement, database=database)

    assert superuser_sql(server, database, "SELECT title FROM public.sessions") == "a session"


def test_a_role_of_that_name_from_before_loses_its_powers(
    server: PostgresContainer, database: str
) -> None:
    superuser_sql(
        server,
        database,
        "CREATE ROLE phoenix LOGIN SUPERUSER CREATEDB CREATEROLE REPLICATION BYPASSRLS;"
        "GRANT pg_read_all_data TO phoenix;"
        "GRANT SELECT ON public.sessions TO phoenix;"
        f"GRANT CREATE, CONNECT ON DATABASE {database} TO phoenix;"
        "GRANT CREATE ON SCHEMA public TO phoenix;"
        # Would win over the role's own search_path, in this database.
        f"ALTER ROLE phoenix IN DATABASE {database} SET search_path = public;",
    )

    init(server, database)

    attributes = (
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin "
        "FROM pg_roles WHERE rolname = 'phoenix'"
    )
    assert superuser_sql(server, database, attributes) == "f|f|f|f|f|t"
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        as_phoenix(server, "SELECT 1", database=database)
    superuser_sql(server, database, f"GRANT CONNECT ON DATABASE {database} TO phoenix")
    for statement in ["SELECT * FROM public.sessions", "CREATE SCHEMA other"]:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            as_phoenix(server, statement, database=database)
    assert as_phoenix(server, "SHOW search_path") == [("phoenix",)]


@pytest.mark.parametrize(
    ("grant", "after_init", "probe"),
    [
        (
            "GRANT SELECT (title) ON public.sessions TO phoenix",
            "",
            "SELECT title FROM public.sessions",
        ),
        (
            "CREATE FUNCTION public.titles() RETURNS SETOF text LANGUAGE sql SECURITY DEFINER"
            " AS 'SELECT title FROM public.sessions';"
            "REVOKE EXECUTE ON FUNCTION public.titles() FROM PUBLIC;"
            "GRANT EXECUTE ON FUNCTION public.titles() TO phoenix",
            "",
            "SELECT public.titles()",
        ),
        # A table Beacon's next migration creates.
        (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {SUPERUSER} IN SCHEMA public"
            " GRANT SELECT ON TABLES TO phoenix",
            "CREATE TABLE public.later (id int)",
            "SELECT * FROM public.later",
        ),
        # archive_command runs a program on the server.
        (
            "GRANT ALTER SYSTEM ON PARAMETER archive_command TO phoenix",
            "",
            "ALTER SYSTEM SET archive_command = 'true'",
        ),
    ],
    ids=["column", "routine", "default-privileges", "parameter"],
)
def test_grants_of_a_role_from_before_are_taken_back(
    server: PostgresContainer, database: str, grant: str, after_init: str, probe: str
) -> None:
    superuser_sql(server, database, f"CREATE ROLE phoenix; {grant}")

    init(server, database)
    if after_init:
        superuser_sql(server, database, after_init)

    # Through a connection given back by hand: the grant itself must be gone.
    superuser_sql(server, database, f"GRANT CONNECT ON DATABASE {database} TO phoenix")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        as_phoenix(server, probe, database=database)


def test_it_refuses_a_role_that_owns_something_outside_its_schema(
    server: PostgresContainer, database: str
) -> None:
    # A schema named like Beacon's role comes first in Beacon's search_path: its tables would
    # stand in for Beacon's own.
    superuser_sql(
        server, database, f"CREATE ROLE phoenix; CREATE SCHEMA {SUPERUSER} AUTHORIZATION phoenix"
    )

    exit_code, output = run_init(server, database)

    assert exit_code != 0
    assert f"schema {SUPERUSER}" in output
    # Nothing of the run is kept: the role still cannot log in, and has no database.
    login = "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'phoenix'"
    assert superuser_sql(server, database, login) == "f"
    exists = f"SELECT count(*) FROM pg_database WHERE datname = '{PHOENIX_DB}'"
    assert superuser_sql(server, database, exists) == "0"


@pytest.mark.parametrize(
    ("grant", "refusal"),
    [
        # A REVOKE by the superuser acts as the table's owner, and leaves a grant made by a role
        # that had the grant option.
        (
            "GRANT SELECT ON public.sessions TO {granter} WITH GRANT OPTION;"
            "SET ROLE {granter}; GRANT SELECT ON public.sessions TO phoenix; RESET ROLE;",
            "table public.sessions",
        ),
        # The same for the right to connect.
        (
            "GRANT CONNECT ON DATABASE {database} TO {granter} WITH GRANT OPTION;"
            "SET ROLE {granter}; GRANT CONNECT ON DATABASE {database} TO phoenix; RESET ROLE;",
            "can still connect",
        ),
    ],
    ids=["table", "connect"],
)
def test_it_refuses_a_grant_only_another_role_can_take_back(
    server: PostgresContainer, database: str, grant: str, refusal: str
) -> None:
    granter = f"{database}_granter"
    superuser_sql(
        server,
        database,
        f"CREATE ROLE phoenix; CREATE ROLE {granter};"
        + grant.format(granter=granter, database=database),
    )
    try:
        exit_code, output = run_init(server, database)

        assert exit_code != 0
        assert refusal in output
    finally:
        superuser_sql(
            server,
            database,
            f"REVOKE ALL ON public.sessions FROM {granter} CASCADE;"
            f"REVOKE ALL ON DATABASE {database} FROM {granter} CASCADE; DROP ROLE {granter}",
        )


def test_its_own_large_objects_temporary_tables_and_defaults_are_no_obstacle(
    server: PostgresContainer, database: str
) -> None:
    """What Phoenix may make while it runs does not stop the next start."""
    init(server, database)
    as_phoenix(server, "SELECT lo_create(0)")
    as_phoenix(server, "ALTER DEFAULT PRIVILEGES GRANT SELECT ON TABLES TO PUBLIC")

    async def init_while_a_session_holds_a_temporary_table() -> tuple[int, str]:
        conn = await asyncpg.connect(
            host=server.get_container_host_ip(),
            port=int(server.get_exposed_port(5432)),
            user="phoenix",
            password=DB_PASSWORD,
            database=PHOENIX_DB,
        )
        try:
            await conn.execute("CREATE TEMP TABLE scratch (id int)")
            return await asyncio.to_thread(run_init, server, database)
        finally:
            await conn.close()

    exit_code, output = asyncio.run(init_while_a_session_holds_a_temporary_table())
    assert exit_code == 0, output


def test_phoenix_data_in_beacons_database_moves_to_its_own(
    server: PostgresContainer, database: str
) -> None:
    """An install from before Phoenix had a database of its own: its data, keys and users
    included, sits in the schema `phoenix` of Beacon's database, owned by the role."""
    superuser_sql(
        server,
        database,
        f"CREATE ROLE phoenix LOGIN PASSWORD '{DB_PASSWORD}';"
        "CREATE SCHEMA phoenix AUTHORIZATION phoenix;"
        "SET ROLE phoenix;"
        "CREATE TABLE phoenix.alembic_version (version_num text PRIMARY KEY);"
        "INSERT INTO phoenix.alembic_version VALUES ('abc123');"
        "CREATE TABLE phoenix.api_keys (id serial PRIMARY KEY, name text);"
        "INSERT INTO phoenix.api_keys (name) VALUES ('exporter');"
        "RESET ROLE;",
    )

    init(server, database)

    assert legacy_schema(server, database) == "0"
    assert as_phoenix(server, "SELECT version_num FROM alembic_version") == [("abc123",)]
    assert as_phoenix(server, "SELECT id, name FROM api_keys") == [(1, "exporter")]
    # The serial keeps counting where it was.
    assert as_phoenix(server, "INSERT INTO api_keys (name) VALUES ('reader') RETURNING id") == [
        (2,)
    ]

    init(server, database)

    assert as_phoenix(server, "SELECT count(*) FROM api_keys") == [(2,)]


def test_objects_made_by_the_superuser_move_to_the_role_and_keep_working(
    server: PostgresContainer, database: str
) -> None:
    # What an earlier Phoenix, connected as the superuser, leaves behind in Beacon's database;
    # plus the other kinds of object the scripts hand over.
    superuser_sql(
        server,
        database,
        "CREATE SCHEMA phoenix;"
        "CREATE TABLE phoenix.spans (id serial PRIMARY KEY, name text);"
        "INSERT INTO phoenix.spans (name) VALUES ('old');"
        "CREATE TABLE phoenix.traces (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY);"
        "CREATE VIEW phoenix.span_names AS SELECT name FROM phoenix.spans;"
        "CREATE MATERIALIZED VIEW phoenix.span_count AS SELECT count(*) AS n FROM phoenix.spans;"
        "CREATE SEQUENCE phoenix.standalone;"
        "CREATE TYPE phoenix.mood AS ENUM ('ok');"
        "CREATE DOMAIN phoenix.positive AS int CHECK (VALUE > 0);"
        "CREATE FUNCTION phoenix.one() RETURNS int LANGUAGE sql AS 'SELECT 1';",
    )

    init(server, database)

    assert legacy_schema(server, database) == "0"
    not_owned = """
        SELECT relname FROM pg_class
        WHERE relnamespace = 'phoenix'::regnamespace AND relowner <> 'phoenix'::regrole
        UNION ALL
        SELECT typname FROM pg_type
        WHERE typnamespace = 'phoenix'::regnamespace AND typowner <> 'phoenix'::regrole
        UNION ALL
        SELECT proname FROM pg_proc
        WHERE pronamespace = 'phoenix'::regnamespace AND proowner <> 'phoenix'::regrole
        UNION ALL
        SELECT nspname FROM pg_namespace
        WHERE nspname = 'phoenix' AND nspowner <> 'phoenix'::regrole
    """
    assert superuser_sql(server, PHOENIX_DB, not_owned) == ""
    as_phoenix(server, "INSERT INTO spans (name) VALUES ('new')")
    as_phoenix(server, "INSERT INTO traces DEFAULT VALUES")
    as_phoenix(server, "REFRESH MATERIALIZED VIEW span_count")
    as_phoenix(server, "ALTER TABLE spans ADD COLUMN kind text")
    checks = "SELECT n, nextval('standalone'), 'ok'::mood, 2::positive, one() FROM span_count"
    assert as_phoenix(server, checks) == [(2, 1, "ok", 2, 1)]
    assert as_phoenix(server, "SELECT name FROM span_names ORDER BY name") == [("new",), ("old",)]


def test_a_copy_that_fails_keeps_the_data_where_it_was(
    server: PostgresContainer, database: str
) -> None:
    # A column of a type outside the schema: the copy cannot be restored without it.
    superuser_sql(
        server,
        database,
        "CREATE TYPE public.colour AS ENUM ('red');"
        "CREATE SCHEMA phoenix;"
        "CREATE TABLE phoenix.spans (id int, colour public.colour);"
        "INSERT INTO phoenix.spans VALUES (1, 'red');",
    )

    exit_code, output = run_init(server, database)

    assert exit_code != 0, output
    assert superuser_sql(server, database, "SELECT id FROM phoenix.spans") == "1"
    copied = "SELECT count(*) FROM pg_class WHERE relnamespace = to_regnamespace('phoenix')"
    assert superuser_sql(server, PHOENIX_DB, copied) == "0"


def test_a_move_that_stopped_before_the_drop_is_finished(
    server: PostgresContainer, database: str
) -> None:
    superuser_sql(
        server,
        database,
        "CREATE SCHEMA phoenix; CREATE TABLE phoenix.spans (name text);"
        "INSERT INTO phoenix.spans VALUES ('moved');",
    )
    init(server, database)
    # What Beacon's database holds when a run stopped between the copy and the drop.
    superuser_sql(
        server,
        database,
        "CREATE SCHEMA phoenix; CREATE TABLE phoenix.spans (name text);"
        "INSERT INTO phoenix.spans VALUES ('moved');",
    )

    init(server, database)

    assert legacy_schema(server, database) == "0"
    assert as_phoenix(server, "SELECT name FROM spans") == [("moved",)]


def test_running_it_again_changes_nothing(server: PostgresContainer, database: str) -> None:
    init(server, database)
    as_phoenix(server, "CREATE TABLE spans (id serial PRIMARY KEY, name text)")
    as_phoenix(server, "INSERT INTO spans (name) VALUES ('kept')")
    # Everything the scripts decide, except the password hash: SCRAM salts it anew each time.
    state = """
        SELECT concat_ws(' ', rolsuper, rolcreatedb, rolcreaterole, rolreplication,
                         rolbypassrls, rolcanlogin, rolconfig)
        FROM pg_roles WHERE rolname = 'phoenix'
        UNION ALL
        SELECT concat_ws(' ', datname, datdba::regrole, datacl) FROM pg_database
        WHERE datname = current_database()
        UNION ALL
        SELECT concat_ws(' ', nspname, nspowner::regrole, nspacl) FROM pg_namespace
        WHERE nspname IN ('public', 'phoenix')
        UNION ALL
        SELECT concat_ws(' ', oid::regclass, relowner::regrole, relacl) FROM pg_class
        WHERE relnamespace IN ('public'::regnamespace, to_regnamespace('phoenix'))
        ORDER BY 1
    """
    before = [superuser_sql(server, db, state) for db in (database, PHOENIX_DB)]

    init(server, database)

    assert [superuser_sql(server, db, state) for db in (database, PHOENIX_DB)] == before
    assert as_phoenix(server, "SELECT name FROM spans") == [("kept",)]


def test_a_new_password_replaces_the_old_one(server: PostgresContainer, database: str) -> None:
    init(server, database)
    new_password = "a1" * 16

    init(server, database, {**GOOD_ENV, "PHOENIX_DB_PASSWORD": new_password})

    with pytest.raises(asyncpg.InvalidPasswordError):
        as_phoenix(server, "SELECT 1", password=DB_PASSWORD)
    assert as_phoenix(server, "SELECT 1", password=new_password) == [(1,)]


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("PHOENIX_DB_PASSWORD", None),
        ("PHOENIX_DB_PASSWORD", ""),
        # It goes into PHOENIX_SQL_DATABASE_URL.
        ("PHOENIX_DB_PASSWORD", "pass@word/1"),
        ("PHOENIX_ADMIN_PASSWORD", None),
        ("PHOENIX_ADMIN_PASSWORD", ""),
        # Phoenix's factory password.
        ("PHOENIX_ADMIN_PASSWORD", "admin"),
        ("PHOENIX_ADMIN_PASSWORD", SECRET),
        ("PHOENIX_ADMIN_PASSWORD", DB_PASSWORD),
        ("PHOENIX_SECRET", None),
        ("PHOENIX_SECRET", ""),
    ],
    ids=[
        "db-password-unset",
        "db-password-empty",
        "db-password-not-url-safe",
        "admin-password-unset",
        "admin-password-empty",
        "admin-password-default",
        "admin-password-is-secret",
        "admin-password-is-db-password",
        "secret-unset",
        "secret-empty",
    ],
)
def test_it_refuses_missing_or_unsafe_secrets_and_changes_nothing(
    server: PostgresContainer, database: str, variable: str, value: str | None
) -> None:
    env = {name: secret for name, secret in GOOD_ENV.items() if name != variable}
    if value is not None:
        env[variable] = value

    exit_code, output = run_init(server, database, env)

    assert exit_code != 0
    assert variable in output
    for secret in GOOD_ENV.values():
        assert secret not in output
    left_behind = (
        "SELECT count(*) FROM pg_roles WHERE rolname = 'phoenix'"
        f" UNION ALL SELECT count(*) FROM pg_database WHERE datname = '{PHOENIX_DB}'"
    )
    assert superuser_sql(server, database, left_behind) == "0\n0"
