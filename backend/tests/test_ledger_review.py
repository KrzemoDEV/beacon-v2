"""The review queue (accept, reject, retract) and quarantine."""

from typing import Any

from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.ledger.review import LedgerAction
from tests.board_helpers import fetch
from tests.conftest import post_event
from tests.kb_helpers import seeded_kb, use_kb
from tests.ledger_helpers import REMOTE, body, login, logout, s_headers, world

URL = "/api/projects/demo/ledger/entries"


def _propose(client: TestClient, token: str, **fields: Any) -> dict[str, Any]:
    fields.setdefault("type", "decision")
    fields.setdefault("subject", "api/auth/token-ttl")
    fields.setdefault("status", "accepted")  # stored as proposed anyway
    fields.setdefault("summary", "Cut the access-token TTL to 15 minutes")
    response = client.post(URL, json=body(**fields), headers=s_headers(token))
    assert response.status_code == 201, response.text
    entry: dict[str, Any] = response.json()
    return entry


def test_only_the_human_accepts(client: TestClient, settings: Settings) -> None:
    token = world(client)
    proposal = _propose(client, token)
    assert proposal["status"] == "proposed"
    accept_url = f"{URL}/{proposal['id']}/accept"
    assert client.post(accept_url, json={}, headers=s_headers(token)).status_code == 401

    login(client)
    queue = client.get("/api/ledger/review").json()
    assert [(i["project"], i["proposal"]["id"]) for i in queue] == [("demo", proposal["id"])]

    accepted = client.post(accept_url, json={"reason": "agreed in standup"})
    assert accepted.status_code == 200, accepted.text
    out = accepted.json()
    assert (out["status"], out["provenance"]["trust"], out["supersedes"]) == (
        "accepted",
        "human",
        [proposal["id"]],
    )
    assert client.get("/api/ledger/review").json() == []
    row = fetch(
        settings, "SELECT accepted_seq, accepted_entry_id, pending_seq FROM ledger_current"
    )[0]
    assert (row.accepted_seq, row.accepted_entry_id, row.pending_seq) == (2, out["id"], None)
    actions = {(r["action"], r["actor_kind"]) for r in client.get("/api/audit").json()}
    assert (str(LedgerAction.ACCEPT), "human") in actions
    # An accepted copy is not a proposal, so it cannot be accepted again.
    # (A second verdict on the proposal itself: test_ledger_decided_once.py.)
    assert client.post(f"{URL}/{out['id']}/accept", json={}).status_code == 409
    logout(client)

    # The next digest lists it as a current decision.
    digest = client.get("/api/ledger/digest", headers=s_headers(token)).text
    current = digest.split("Current decisions and conventions")[1]
    assert "decision/accepted · trust=human · panel] api/auth/token-ttl" in current


def test_reject_clears_the_pending_slot(client: TestClient, settings: Settings) -> None:
    token = world(client)
    proposal = _propose(client, token)
    login(client)
    rejected = client.post(f"{URL}/{proposal['id']}/reject", json={"reason": "too short"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert fetch(settings, "SELECT pending_seq, accepted_seq FROM ledger_current")[0] == (
        None,
        None,
    )
    assert client.get("/api/ledger/review").json() == []


def test_retraction_rules(client: TestClient, settings: Settings) -> None:
    token = world(client)
    post_event(client, session_id="s-2", git_remote=REMOTE)
    mine = client.post(URL, json=body(summary="wrong finding"), headers=s_headers(token)).json()
    theirs = client.post(URL, json=body(), headers=s_headers(token, "s-2")).json()
    decision = _propose(client, token)

    def retract(entry: dict[str, Any], session: str = "s-1", **extra: Any) -> Any:
        return client.post(
            f"{URL}/{entry['id']}/retract", json=extra, headers=s_headers(token, session)
        )

    assert retract(theirs).status_code == 403  # not its own
    assert retract(decision).status_code == 403  # decisions: humans only
    leaked = retract(mine, reason="key was sk-" + "q" * 30)
    assert leaked.status_code == 422
    assert leaked.json()["code"] == "secret_detected"
    done = retract(mine, reason="misread the log")
    assert done.status_code == 200, done.text
    assert done.json()["type"] == "retraction"
    assert done.json()["summary"] == f"Retracted #{mine['seq']}: misread the log"
    again = retract(mine)
    assert (again.status_code, again.json()["code"]) == (409, "entry_retracted")

    tail = client.get(URL, headers=s_headers(token)).json()
    assert mine["id"] not in {e["id"] for e in tail}  # hidden from agents

    login(client)
    flagged = {e["id"]: e for e in client.get(URL).json()}
    assert flagged[mine["id"]]["retracted"] is True  # the panel still sees it
    assert client.post(f"{URL}/{decision['id']}/retract", json={}).status_code == 200
    assert fetch(settings, "SELECT pending_seq FROM ledger_current")[0][0] is None


def test_quarantine_hides_without_deleting(client: TestClient, settings: Settings) -> None:
    token = world(client)
    post_event(client, session_id="s-2", git_remote=REMOTE)
    bad = client.post(URL, json=body(summary="poisoned note"), headers=s_headers(token)).json()
    client.post(URL, json=body(summary="from another session"), headers=s_headers(token, "s-2"))

    login(client)
    created = client.post(
        "/api/ledger/quarantine",
        json={"project": "demo", "source_kind": "session", "source_id": "s-1", "reason": "odd"},
    )
    assert created.status_code == 201, created.text
    again = client.post(
        "/api/ledger/quarantine",
        json={"project": "demo", "source_kind": "session", "source_id": "s-1"},
    )
    assert again.status_code == 409
    panel = {e["summary"]: e for e in client.get(URL).json()}
    assert panel["poisoned note"]["quarantined"] is True
    logout(client)

    seen = [e["summary"] for e in client.get(URL, headers=s_headers(token, "s-2")).json()]
    assert seen == ["from another session"]
    assert "poisoned" not in client.get("/api/ledger/digest", headers=s_headers(token, "s-2")).text
    assert client.get(f"{URL}/{bad['id']}", headers=s_headers(token, "s-2")).status_code == 404
    assert fetch(settings, "SELECT count(*) FROM ledger")[0][0] == 2  # nothing deleted

    login(client)
    qid = created.json()["quarantine_id"]
    assert client.delete(f"/api/ledger/quarantine/{qid}").status_code == 200
    assert client.get("/api/ledger/quarantine").json() == []
    logout(client)
    seen = [e["summary"] for e in client.get(URL, headers=s_headers(token, "s-2")).json()]
    assert "poisoned note" in seen


def test_machine_quarantine_across_projects(client: TestClient, settings: Settings) -> None:
    token = world(client)
    client.post(URL, json=body(summary="from the machine"), headers=s_headers(token))
    machine_id = fetch(settings, "SELECT machine_id FROM machines")[0][0]
    login(client)
    response = client.post(
        "/api/ledger/quarantine", json={"source_kind": "machine", "source_id": machine_id}
    )
    assert response.status_code == 201 and response.json()["project"] is None
    logout(client)
    assert client.get(URL, headers=s_headers(token)).json() == []
    assert (
        client.post(
            "/api/ledger/quarantine", json={"source_kind": "machine", "source_id": "x"}
        ).status_code
        == 401
    )


def test_what_the_kb_link_will_use(client: TestClient, settings: Settings) -> None:
    """PLAN-007's hooks: accepted decisions without a KB page, set_kb_ref,
    and the system append path for changes coming back from the KB."""
    from sqlalchemy.ext.asyncio import AsyncSession

    from beacon.ledger import append, queries
    from tests.board_helpers import run_db

    token = world(client)
    proposal = _propose(client, token)
    login(client)
    client.post(f"{URL}/{proposal['id']}/accept", json={})
    pid = fetch(settings, "SELECT project_id FROM projects")[0][0]

    async def missing(db: AsyncSession) -> list[str]:
        return [i.subject for i in await queries.accepted_without_kb_ref(db, pid)]

    assert run_db(settings, missing) == ["api/auth/token-ttl"]

    async def link(db: AsyncSession) -> append.Appended:
        assert await append.set_kb_ref(db, pid, "api/auth/token-ttl", "projects/demo/ADR-001")
        return await append.append_system(
            db,
            pid,
            type="decision",
            subject="api/auth/token-ttl",
            status="superseded",
            summary="ADR-001 superseded in the knowledge base",
            source="beacon://kb",
            trust="human",
        )

    added = run_db(settings, link)
    assert (added.entry.trust, added.entry.source) == ("human", "beacon://kb")
    assert run_db(settings, missing) == []
    current = client.get("/api/projects/demo/ledger/current").json()[0]
    assert current["kb_ref"] == "projects/demo/ADR-001"


def test_a_retracted_proposal_cannot_be_accepted(client: TestClient) -> None:
    token = world(client)
    proposal = _propose(client, token)
    login(client)
    assert client.post(f"{URL}/{proposal['id']}/retract", json={}).status_code == 200

    response = client.post(f"{URL}/{proposal['id']}/accept", json={})

    assert response.status_code == 409
    assert response.json()["code"] == "entry_retracted"


def test_an_archived_project_takes_no_verdicts_or_retractions(client: TestClient) -> None:
    token = world(client)
    proposal = _propose(client, token)
    finding = client.post(URL, json=body(), headers=s_headers(token)).json()
    login(client)
    assert client.post("/api/projects/demo/archive").status_code == 200

    refused = [
        client.post(f"{URL}/{proposal['id']}/accept", json={}),
        client.post(f"{URL}/{proposal['id']}/reject", json={}),
        client.post(f"{URL}/{proposal['id']}/retract", json={}),
    ]
    queue = client.get("/api/ledger/review").json()
    health = client.get("/api/ledger/health").json()
    logout(client)
    own = client.post(f"{URL}/{finding['id']}/retract", json={}, headers=s_headers(token))

    for response in [*refused, own]:
        assert (response.status_code, response.json()["code"]) == (409, "project_archived")
    assert queue == []
    assert health["pending_reviews"] == 0


def test_unarchiving_brings_the_proposals_back(client: TestClient) -> None:
    token = world(client)
    proposal = _propose(client, token)
    login(client)
    client.post("/api/projects/demo/archive")

    client.post("/api/projects/demo/unarchive")

    assert [i["proposal"]["id"] for i in client.get("/api/ledger/review").json()] == [
        proposal["id"]
    ]
    assert client.get("/api/ledger/health").json()["pending_reviews"] == 1
    assert client.post(f"{URL}/{proposal['id']}/accept", json={}).status_code == 200


def test_a_review_item_names_the_adr_page_it_would_replace(
    client: TestClient, settings: Settings
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from beacon.ledger import append
    from tests.board_helpers import run_db

    token = world(client)
    first = _propose(client, token)
    login(client)
    client.post(f"{URL}/{first['id']}/accept", json={})
    pid = fetch(settings, "SELECT project_id FROM projects")[0][0]

    async def link(db: AsyncSession) -> None:
        assert await append.set_kb_ref(db, pid, "api/auth/token-ttl", "projects/demo/ADR-001")

    run_db(settings, link)
    logout(client)
    second = _propose(client, token, summary="Cut it to 10 minutes")
    login(client)

    [item] = client.get("/api/ledger/review").json()

    assert item["proposal"]["id"] == second["id"]
    assert item["kb_ref"] == "projects/demo/ADR-001"


def test_an_accepted_decision_the_owner_records_requests_its_adr(
    client: TestClient, settings: Settings
) -> None:
    world(client)
    fetch(settings, "UPDATE projects SET kb_path = 'projects/demo' RETURNING project_id")
    login(client)

    def record(**fields: Any) -> dict[str, Any]:
        fields.setdefault("type", "decision")
        fields.setdefault("subject", "db/pool")
        fields.setdefault("summary", "Pool size 8")
        response = client.post(URL, json=body(**fields))
        assert response.status_code in (200, 201), response.text
        out: dict[str, Any] = response.json()
        return out

    accepted = record(status="accepted")
    record(status="proposed", subject="db/timeout")
    record(status="accepted", subject="db/secret-plan", visibility="private")
    retried = record(id=accepted["id"], status="accepted")

    requests = fetch(settings, "SELECT ledger_seq, subject, state FROM kb_adr_requests")
    assert retried["duplicate"] is True
    assert [tuple(r) for r in requests] == [(accepted["seq"], "db/pool", "pending")]


def test_without_a_kb_path_an_owner_decision_requests_nothing(
    client: TestClient, settings: Settings
) -> None:
    world(client)
    login(client)

    response = client.post(
        URL, json=body(type="decision", subject="db/pool", status="accepted", summary="Pool 8")
    )

    assert response.status_code == 201
    assert fetch(settings, "SELECT count(*) FROM kb_adr_requests")[0][0] == 0


def test_a_review_item_says_whether_its_adr_page_can_be_previewed(
    client: TestClient, settings: Settings
) -> None:
    """The same answer the preview itself gives: KB link on, a KB path, and
    a shared entry (a private decision never goes to the KB)."""
    token = world(client)
    shared = _propose(client, token)
    private = _propose(client, token, subject="db/pool", visibility="private")
    login(client)

    def available() -> dict[int, bool]:
        queue = client.get("/api/ledger/review").json()
        return {i["proposal"]["seq"]: i["adr_preview_available"] for i in queue}

    def previewable(seq: int) -> bool:
        return client.get(f"/api/projects/demo/decisions/{seq}/adr-preview").status_code == 200

    kb_off = available()
    use_kb(client, seeded_kb().kb(writable=False))
    no_path = available()
    fetch(settings, "UPDATE projects SET kb_path = 'projects/demo' RETURNING project_id")
    linked = available()

    assert kb_off == no_path == {shared["seq"]: False, private["seq"]: False}
    assert linked == {shared["seq"]: True, private["seq"]: False}
    assert {seq: previewable(seq) for seq in linked} == linked


def test_a_quarantined_entry_says_why_when_and_by_whom(client: TestClient) -> None:
    token = world(client)
    proposal = _propose(client, token)
    finding = client.post(URL, json=body(summary="poisoned"), headers=s_headers(token)).json()
    login(client)
    quarantine = client.post(
        "/api/ledger/quarantine",
        json={
            "project": "demo",
            "source_kind": "session",
            "source_id": "s-1",
            "reason": "leaked a test password",
        },
    ).json()
    note = {
        "quarantined_reason": "leaked a test password",
        "quarantined_at": quarantine["created_at"],
        "quarantined_by": "human",
    }

    def notes(entry: dict[str, Any]) -> dict[str, Any]:
        return {key: entry[key] for key in note}

    listed = {e["id"]: e for e in client.get(URL, params={"limit": 200}).json()}
    [item] = client.get("/api/ledger/review").json()
    [current] = client.get("/api/projects/demo/ledger/current").json()

    assert notes(listed[finding["id"]]) == notes(listed[proposal["id"]]) == note
    assert notes(item["proposal"]) == notes(current["pending"]) == note

    client.delete(f"/api/ledger/quarantine/{quarantine['quarantine_id']}")
    lifted = client.get(f"{URL}/{finding['id']}").json()
    assert notes(lifted) == dict.fromkeys(note)
