"""The audit log: every write path leaves one row, stamped by the server."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from beacon import audit
from beacon.auth.principals import Principal, PrincipalKind
from beacon.config import Settings
from beacon.models import ACTOR_KINDS, AUDIT_OUTCOMES
from tests.board_helpers import run_db
from tests.conftest import PASSWORD, enroll_machine


def _actions(client: TestClient) -> list[tuple[str, str, str, str]]:
    rows: list[dict[str, Any]] = client.get("/api/audit").json()
    return [(r["action"], r["actor_kind"], r["actor_id"], r["outcome"]) for r in rows]


def test_the_audit_log_needs_login(client: TestClient) -> None:
    assert client.get("/api/audit").status_code == 401


def test_logins_are_audited_both_ways(client: TestClient) -> None:
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 204

    # Newest first.
    assert _actions(client) == [
        ("auth.login", "human", "owner", "ok"),
        ("auth.login", "human", "anonymous", "denied"),
    ]


def test_enrollment_redemption_and_revocation_are_audited(user_client: TestClient) -> None:
    enroll_machine(user_client)
    machine_id = user_client.get("/api/machines").json()[0]["machine_id"]
    user_client.post(f"/api/machines/{machine_id}/revoke")
    # A second revoke changes nothing, so it records nothing.
    user_client.post(f"/api/machines/{machine_id}/revoke")

    assert _actions(user_client) == [
        ("machine.revoke", "human", "owner", "ok"),
        ("machine.enroll", "machine", machine_id, "ok"),
        ("machine.enrollment_create", "human", "owner", "ok"),
        ("auth.login", "human", "owner", "ok"),
    ]


def test_paging_with_before_id(user_client: TestClient) -> None:
    for _ in range(3):
        user_client.post("/api/enrollments")
    first = user_client.get("/api/audit", params={"limit": 2}).json()
    rest = user_client.get("/api/audit", params={"before_id": first[-1]["id"]}).json()

    ids = [r["id"] for r in first + rest]
    assert len(ids) == 4  # one login, three enrollments
    assert ids == sorted(ids, reverse=True)


def test_digest_ignores_key_order_and_whitespace() -> None:
    assert audit.digest({"a": 1, "b": [1, 2]}) == audit.digest({"b": [1, 2], "a": 1})
    assert audit.digest({"a": 1}) != audit.digest({"a": 2})
    assert audit.digest(None) is None


def test_re_enrolling_audits_the_revoked_machine(user_client: TestClient) -> None:
    enroll_machine(user_client)
    old_id = user_client.get("/api/machines").json()[0]["machine_id"]
    enroll_machine(user_client)
    new_id = next(
        m["machine_id"] for m in user_client.get("/api/machines").json() if m["revoked_at"] is None
    )

    actions = _actions(user_client)
    assert ("machine.revoke", "machine", new_id, "ok") in actions
    rows = user_client.get("/api/audit").json()
    revoke = next(r for r in rows if r["action"] == "machine.revoke")
    assert revoke["target"] == old_id


# --- filters and counts -----------------------------------------------------------

# (actor kind, outcome) of the rows ``seed`` writes, oldest first.
SEEDED: list[tuple[PrincipalKind, audit.Outcome]] = [
    ("human", "ok"),
    ("human", "denied"),
    ("session", "ok"),
    ("session", "error"),
    ("machine", "ok"),
    ("orchestrator", "refused"),
    ("policy", "denied"),
    ("system", "ok"),
    ("session", "ok"),
]


def seed(settings: Settings) -> None:
    async def write(db: AsyncSession) -> None:
        for n, (kind, outcome) in enumerate(SEEDED):
            audit.record(db, Principal(kind=kind, id=f"id-{n}"), "test.seeded", outcome=outcome)

    run_db(settings, write)


def rows(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    response = client.get("/api/audit", params=params)
    assert response.status_code == 200
    return [r for r in response.json() if r["action"] == "test.seeded"]


def test_the_list_filters_by_outcome(user_client: TestClient, settings: Settings) -> None:
    seed(settings)

    denied = rows(user_client, outcome=["denied", "refused"])

    assert [(r["actor_kind"], r["outcome"]) for r in denied] == [
        ("policy", "denied"),
        ("orchestrator", "refused"),
        ("human", "denied"),
    ]


def test_the_list_filters_by_actor_kind(user_client: TestClient, settings: Settings) -> None:
    seed(settings)

    found = rows(user_client, actor_kind=["session", "machine"])

    assert [r["actor_kind"] for r in found] == ["session", "machine", "session", "session"]


def test_both_filters_and_paging_combine(user_client: TestClient, settings: Settings) -> None:
    seed(settings)
    wanted = {"actor_kind": ["session", "human"], "outcome": ["ok"]}

    first = rows(user_client, **wanted, limit=1)
    rest = rows(user_client, **wanted, before_id=first[-1]["id"])

    # The owner's login is a human "ok" row too: only the seeded rows are compared.
    assert [(r["actor_kind"], r["outcome"]) for r in first + rest] == [
        ("session", "ok"),
        ("session", "ok"),
        ("human", "ok"),
    ]
    ids = [r["id"] for r in first + rest]
    assert ids == sorted(ids, reverse=True)


@pytest.mark.parametrize(
    "params", [{"outcome": "lost"}, {"actor_kind": "admin"}, {"actor_kind": "Human"}]
)
@pytest.mark.parametrize("path", ["/api/audit", "/api/audit/counts"])
def test_a_word_outside_the_stored_vocabulary_is_a_422(
    user_client: TestClient, path: str, params: dict[str, str]
) -> None:
    assert user_client.get(path, params=params).status_code == 422


def test_the_counts_need_login(client: TestClient) -> None:
    assert client.get("/api/audit/counts").status_code == 401


def test_counts_without_filters_cover_every_stored_word(
    user_client: TestClient, settings: Settings
) -> None:
    seed(settings)

    counts = user_client.get("/api/audit/counts").json()

    # 9 seeded rows and the owner's login (human, ok).
    assert counts["total"] == 10
    assert counts["by_outcome"] == {"ok": 6, "denied": 2, "error": 1, "refused": 1}
    assert set(counts["by_actor_kind"]) == set(ACTOR_KINDS)
    assert counts["by_actor_kind"]["session"] == 3
    assert counts["by_actor_kind"]["agent_conn"] == 0
    assert set(counts["by_outcome"]) == set(AUDIT_OUTCOMES)
    assert sum(counts["by_outcome"].values()) == sum(counts["by_actor_kind"].values()) == 10


def test_counts_are_facets_each_under_the_other_filter(
    user_client: TestClient, settings: Settings
) -> None:
    seed(settings)

    counts = user_client.get(
        "/api/audit/counts", params={"outcome": ["denied", "refused"], "actor_kind": ["human"]}
    ).json()

    # Only the human denial matches both filters ...
    assert counts["total"] == 1
    # ... the tabs count the human rows (the seeded two and the login) ...
    assert counts["by_outcome"] == {"ok": 2, "denied": 1, "error": 0, "refused": 0}
    # ... and the chips count the denied or refused rows of every kind.
    assert {k: n for k, n in counts["by_actor_kind"].items() if n} == {
        "human": 1,
        "orchestrator": 1,
        "policy": 1,
    }
    listed = rows(user_client, outcome=["denied", "refused"], actor_kind=["human"])
    assert len(listed) == counts["total"]
