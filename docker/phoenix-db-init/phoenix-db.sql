-- Phoenix's own database, `phoenix` (compose profile `tracing`, docs/observability.md).
--
-- Run by init.sh in that database, as the superuser, after beacon-db.sql made the role and the
-- database and Phoenix's data from an older install was copied in. It makes sure that:
--   * the schema `phoenix` and everything in it belongs to the role `phoenix` (an install that
--     ran Phoenix as the superuser before has its tables there, owned by the superuser);
--   * only that role (the database's owner) and superusers can connect.
-- Running it again changes nothing.

\set ON_ERROR_STOP on

BEGIN;

-- A setting for this role in this database alone would win over its own search_path (set by
-- beacon-db.sql), so there must be none. :"DBNAME" is psql's name of the current database, quoted.
ALTER ROLE phoenix IN DATABASE :"DBNAME" RESET ALL;

-- The owner keeps its own right to connect; nobody else gets one.
REVOKE CONNECT, TEMPORARY ON DATABASE :"DBNAME" FROM PUBLIC;

CREATE SCHEMA IF NOT EXISTS phoenix AUTHORIZATION phoenix;
ALTER SCHEMA phoenix OWNER TO phoenix;

-- Hand over what an earlier Phoenix, connected as the superuser, created in the schema.
-- Indexes, row types and sequences that belong to a column (serial, identity) follow their table
-- and cannot be given away on their own.
DO $$
DECLARE
    item record;
BEGIN
    FOR item IN
        SELECT
            c.oid::regclass AS name,
            CASE c.relkind
                WHEN 'v' THEN 'VIEW'
                WHEN 'm' THEN 'MATERIALIZED VIEW'
                WHEN 'S' THEN 'SEQUENCE'
                WHEN 'f' THEN 'FOREIGN TABLE'
                ELSE 'TABLE'
            END AS kind
        FROM pg_class AS c
        WHERE c.relnamespace = 'phoenix'::regnamespace
          AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
          AND c.relowner <> 'phoenix'::regrole
          AND NOT EXISTS (
              SELECT FROM pg_depend AS d
              WHERE d.classid = 'pg_class'::regclass
                AND d.objid = c.oid
                AND d.deptype IN ('a', 'i')
          )
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO phoenix', item.kind, item.name);
    END LOOP;

    -- Enums, domains, ranges and standalone composite types.
    FOR item IN
        SELECT t.oid::regtype AS name, CASE t.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END AS kind
        FROM pg_type AS t
        LEFT JOIN pg_class AS c ON c.oid = t.typrelid
        WHERE t.typnamespace = 'phoenix'::regnamespace
          AND t.typowner <> 'phoenix'::regrole
          AND t.typtype IN ('c', 'd', 'e', 'r')
          AND (t.typtype <> 'c' OR c.relkind = 'c')
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO phoenix', item.kind, item.name);
    END LOOP;

    -- Functions, procedures and aggregates.
    FOR item IN
        SELECT p.oid::regprocedure AS name
        FROM pg_proc AS p
        WHERE p.pronamespace = 'phoenix'::regnamespace
          AND p.proowner <> 'phoenix'::regrole
    LOOP
        EXECUTE format('ALTER ROUTINE %s OWNER TO phoenix', item.name);
    END LOOP;
END
$$;

COMMIT;
