"""The panel's ledger counts, the list's status / unanswered / ids filters,
paging back, and reverse links, each under the reader's visibility."""

from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient

from beacon.ledger.filters import STATUS_BUCKETS
from beacon.ledger.schema import EntryType
from tests.conftest import post_event
from tests.ledger_helpers import REMOTE, body, login, logout, s_headers, world

URL = "/api/projects/demo/ledger/entries"
COUNTS = "/api/projects/demo/ledger/counts"
TYPES: tuple[str, ...] = get_args(EntryType)

Entries = dict[str, dict[str, Any]]


def _post(client: TestClient, headers: dict[str, str], **fields: Any) -> dict[str, Any]:
    response = client.post(URL, json=body(**fields), headers=headers)
    assert response.status_code == 201, response.text
    entry: dict[str, Any] = response.json()
    return entry


def _human(client: TestClient, path: str, **payload: Any) -> dict[str, Any]:
    response = client.post(path, json=payload)
    assert response.status_code in (200, 201), response.text
    out: dict[str, Any] = response.json()
    return out


def _ledger(client: TestClient) -> tuple[str, Entries]:
    """A ledger with an entry in every bucket, private ones and hidden ones.
    Returns the machine token (logged out) and the entries by name."""
    token = world(client)
    post_event(client, session_id="s-2", git_remote=REMOTE)
    s1, s2 = s_headers(token), s_headers(token, "s-2")
    e: Entries = {}
    e["finding"] = _post(client, s1, summary="shared finding")
    e["private_finding"] = _post(client, s1, summary="private finding", visibility="private")
    e["retracted_finding"] = _post(client, s1, summary="wrong finding")
    e["quarantined"] = _post(client, s2, summary="poisoned finding")
    for name, subject in [
        ("p_accepted", "a"),
        ("p_rejected", "b"),
        ("p_displaced", "c"),
        ("p_pending", "c"),
    ]:
        e[name] = _post(client, s1, type="decision", subject=subject, summary=f"{name} plan")
    e["p_private"] = _post(
        client, s1, type="convention", subject="d", summary="private rule", visibility="private"
    )
    e["question"] = _post(client, s1, type="question", summary="Who owns cron?")
    e["answer"] = _post(
        client, s1, type="answer", answers=e["question"]["id"], summary="The ops team"
    )
    e["open_question"] = _post(client, s1, type="question", summary="Why is CI slow?")
    e["privately_answered"] = _post(client, s1, type="question", summary="Which region?")
    e["private_answer"] = _post(
        client,
        s1,
        type="answer",
        answers=e["privately_answered"]["id"],
        summary="eu-west, for the contract",
        visibility="private",
    )
    e["status"] = _post(client, s1, type="status", summary="running tests")

    login(client)
    e["accepted"] = _human(client, f"{URL}/{e['p_accepted']['id']}/accept")
    e["rejected"] = _human(client, f"{URL}/{e['p_rejected']['id']}/reject")
    e["retraction"] = _human(client, f"{URL}/{e['retracted_finding']['id']}/retract")
    _human(client, "/api/ledger/quarantine", project="demo", source_kind="session", source_id="s-2")
    logout(client)
    return token, e


def _seqs(response: Any) -> list[int]:
    assert response.status_code == 200, response.text
    return [entry["seq"] for entry in response.json()]


def _by_id(response: Any) -> dict[str, dict[str, Any]]:
    assert response.status_code == 200, response.text
    return {entry["id"]: entry for entry in response.json()}


# --- counts ---------------------------------------------------------------------


def test_the_counts_sort_every_entry_into_its_buckets(client: TestClient) -> None:
    _, e = _ledger(client)
    login(client)

    counts = client.get(COUNTS).json()

    def row(all: int, **buckets: int) -> dict[str, int]:
        values = {b: 0 for b in STATUS_BUCKETS} | buckets
        return {"all": all, "any_status": all - values["decided"], **values}

    assert counts["by_type"] == {
        "finding": row(4, hidden=2),
        "decision": row(6, needs_you=1, accepted=1, rejected=1, decided=2),
        "convention": row(1, needs_you=1),
        "question": row(3),
        "answer": row(2),
        "status": row(1),
        "handoff": row(0),
        "checkpoint": row(0),
        "retraction": row(1),
    }
    assert counts["total"] == 18
    assert counts["last_recorded_at"] == e["retraction"]["provenance"]["time"]


def test_every_count_equals_the_list_it_labels(client: TestClient) -> None:
    _ledger(client)
    login(client)
    by_type = client.get(COUNTS).json()["by_type"]

    for type_ in TYPES:
        listed = _seqs(client.get(f"{URL}?types={type_}&limit=200"))
        assert len(listed) == by_type[type_]["all"], type_
        for bucket in STATUS_BUCKETS:
            filtered = _seqs(client.get(f"{URL}?types={type_}&status={bucket}&limit=200"))
            assert len(filtered) == by_type[type_][bucket], (type_, bucket)
    for bucket in STATUS_BUCKETS:
        everywhere = _seqs(client.get(f"{URL}?status={bucket}&limit=200"))
        assert len(everywhere) == sum(c[bucket] for c in by_type.values()), bucket


def test_an_empty_ledger_counts_zero(client: TestClient) -> None:
    world(client)
    login(client)

    counts = client.get(COUNTS).json()

    assert counts["total"] == 0 and counts["last_recorded_at"] is None
    assert set(counts["by_type"]) == set(TYPES)
    assert all(v == 0 for c in counts["by_type"].values() for v in c.values())


def test_only_the_panel_user_reads_the_counts(client: TestClient) -> None:
    token = world(client)

    assert client.get(COUNTS).status_code == 401
    assert client.get(COUNTS, headers=s_headers(token)).status_code == 401
    login(client)
    assert client.get("/api/projects/nope/ledger/counts").status_code == 404


# --- the status filter ------------------------------------------------------------


def test_the_status_filter_combines_buckets(client: TestClient) -> None:
    _, e = _ledger(client)
    login(client)

    both = _seqs(client.get(f"{URL}?status=needs_you,decided"))
    hidden = _seqs(client.get(f"{URL}?status=hidden"))

    names = ["p_accepted", "p_rejected", "p_pending", "p_private"]
    assert both == sorted(e[n]["seq"] for n in names)
    assert hidden == sorted(e[n]["seq"] for n in ["retracted_finding", "quarantined"])


def test_a_session_sees_only_its_own_buckets(client: TestClient) -> None:
    token, e = _ledger(client)
    s1 = s_headers(token)

    needs_you = _seqs(client.get(f"{URL}?status=needs_you", headers=s1))
    decided = _seqs(client.get(f"{URL}?status=decided", headers=s1))
    hidden = client.get(f"{URL}?status=hidden", headers=s1)
    mixed = client.get(f"{URL}?status=accepted,hidden", headers=s1)

    assert needs_you == [e["p_pending"]["seq"]]  # not the private convention
    assert decided == [e["p_accepted"]["seq"], e["p_rejected"]["seq"]]
    assert hidden.status_code == 403
    assert mixed.status_code == 403


def test_a_quarantined_pending_proposal_still_needs_you(client: TestClient) -> None:
    token = world(client)
    post_event(client, session_id="s-2", git_remote=REMOTE)
    s2 = s_headers(token, "s-2")
    displaced = _post(client, s2, type="decision", subject="q", summary="first idea")
    pending = _post(client, s2, type="decision", subject="q", summary="second idea")
    finding = _post(client, s2, summary="poisoned finding")
    login(client)
    _human(client, "/api/ledger/quarantine", project="demo", source_kind="session", source_id="s-2")

    decision = client.get(COUNTS).json()["by_type"]["decision"]
    listed = {b: _seqs(client.get(f"{URL}?status={b}")) for b in STATUS_BUCKETS}
    queue = [i["proposal"]["seq"] for i in client.get("/api/ledger/review").json()]
    health = client.get("/api/ledger/health").json()["pending_reviews"]
    logout(client)
    agent = _seqs(client.get(f"{URL}?status=needs_you", headers=s_headers(token)))

    # The review queue shows it, so it needs you, and only that: each entry
    # is in one status bucket at most.
    assert listed["needs_you"] == queue == [pending["seq"]]
    assert listed["hidden"] == [displaced["seq"], finding["seq"]]
    assert (decision["needs_you"], decision["hidden"]) == (1, 1)
    assert health == decision["needs_you"]
    every = [seq for seqs in listed.values() for seq in seqs]
    assert len(every) == len(set(every))
    assert agent == []  # an agent still never sees a quarantined entry


def test_a_retracted_proposal_stays_hidden(client: TestClient) -> None:
    token = world(client)
    proposal = _post(client, s_headers(token), type="decision", subject="q", summary="an idea")
    login(client)
    _human(client, f"{URL}/{proposal['id']}/retract")

    decision = client.get(COUNTS).json()["by_type"]["decision"]

    assert (decision["needs_you"], decision["hidden"]) == (0, 1)
    assert _seqs(client.get(f"{URL}?status=hidden")) == [proposal["seq"]]
    assert client.get("/api/ledger/review").json() == []


@pytest.mark.parametrize(
    "query",
    ["status=nonsense", "status=needs_you,bogus", "status=", "status=accepted,", "status=Hidden"],
    ids=["unknown", "one-unknown", "empty", "trailing-comma", "wrong-case"],
)
def test_an_unknown_status_is_422(client: TestClient, query: str) -> None:
    world(client)
    login(client)
    assert client.get(f"{URL}?{query}").status_code == 422


def test_a_retracted_verdict_still_decides_for_the_panel_only(client: TestClient) -> None:
    token, e = _ledger(client)
    login(client)
    _human(client, f"{URL}/{e['accepted']['id']}/retract")

    panel = _by_id(client.get(URL, params={"ids": e["p_accepted"]["id"]}))
    panel_decided = _seqs(client.get(f"{URL}?status=decided"))
    logout(client)
    agent = _by_id(client.get(URL, params={"ids": e["p_accepted"]["id"]}, headers=s_headers(token)))
    agent_decided = _seqs(client.get(f"{URL}?status=decided", headers=s_headers(token)))

    # The review queue would refuse a second verdict, so the panel calls it
    # decided; an agent never learns a hidden verdict exists.
    assert panel[e["p_accepted"]["id"]]["decided_by_seq"] == e["accepted"]["seq"]
    assert e["p_accepted"]["seq"] in panel_decided
    assert agent[e["p_accepted"]["id"]]["decided_by_seq"] is None
    assert agent_decided == [e["p_rejected"]["seq"]]


# --- unanswered questions -----------------------------------------------------------


def test_unanswered_questions_follow_what_the_reader_can_see(client: TestClient) -> None:
    token, e = _ledger(client)

    agent = _seqs(client.get(f"{URL}?unanswered=true", headers=s_headers(token)))
    login(client)
    panel = _seqs(client.get(f"{URL}?unanswered=true"))

    # The private answer answers the question for the panel user only.
    assert agent == [e["open_question"]["seq"], e["privately_answered"]["seq"]]
    assert panel == [e["open_question"]["seq"]]


def test_a_retracted_answer_leaves_its_question_open(client: TestClient) -> None:
    _, e = _ledger(client)
    login(client)
    _human(client, f"{URL}/{e['answer']['id']}/retract")

    assert e["question"]["seq"] in _seqs(client.get(f"{URL}?unanswered=true"))


# --- paging back --------------------------------------------------------------------


def test_before_seq_pages_back_newest_first(client: TestClient) -> None:
    _ledger(client)
    login(client)
    everything = _seqs(client.get(f"{URL}?order=desc&limit=200"))

    pages: list[int] = []
    before = ""
    while True:
        page = _seqs(client.get(f"{URL}?order=desc&limit=5{before}"))
        if not page:
            break
        pages += page
        before = f"&before_seq={page[-1]}"

    assert pages == everything
    assert client.get(f"{URL}?before_seq=0").status_code == 422


# --- ids= ------------------------------------------------------------------------------


def test_ids_fetch_link_targets_the_reader_may_see(client: TestClient) -> None:
    token, e = _ledger(client)
    names = ["finding", "private_finding", "retracted_finding", "quarantined", "p_pending"]
    ids = ",".join(e[n]["id"].lower() for n in names)  # any case

    agent = _seqs(client.get(f"{URL}?ids={ids}", headers=s_headers(token)))
    login(client)
    panel = _seqs(client.get(f"{URL}?ids={ids}"))

    assert agent == [e["finding"]["seq"], e["p_pending"]["seq"]]
    assert panel == sorted(e[n]["seq"] for n in names)


@pytest.mark.parametrize(
    "ids",
    [
        ",".join(["01ARZ3NDEKTSV4RRFFQ69G5FAV"] * 101),
        "not-an-id",
        "01ARZ3NDEKTSV4RRFFQ69G5FAV,",
        "01ARZ3NDEKTSV4RRFFQ69G5FA\x00",
    ],
    ids=["101-ids", "malformed", "trailing-comma", "nul"],
)
def test_bad_ids_are_422(client: TestClient, ids: str) -> None:
    world(client)
    login(client)
    assert client.get(URL, params={"ids": ids}).status_code == 422


def test_a_hundred_ids_are_fine(client: TestClient) -> None:
    world(client)
    login(client)
    ids = ",".join(["01ARZ3NDEKTSV4RRFFQ69G5FAV"] * 100)
    assert client.get(URL, params={"ids": ids}).json() == []


# --- reverse links ---------------------------------------------------------------------


def test_the_panel_sees_every_reverse_link(client: TestClient) -> None:
    _, e = _ledger(client)
    login(client)

    out = _by_id(client.get(f"{URL}?limit=200"))

    def links(name: str) -> tuple[Any, Any, Any]:
        entry = out[e[name]["id"]]
        return entry["retracted_by_seq"], entry["answered_by_seqs"], entry["decided_by_seq"]

    assert links("retracted_finding") == (e["retraction"]["seq"], [], None)
    assert links("question") == (None, [e["answer"]["seq"]], None)
    assert links("privately_answered") == (None, [e["private_answer"]["seq"]], None)
    assert links("p_accepted") == (None, [], e["accepted"]["seq"])
    assert links("p_rejected") == (None, [], e["rejected"]["seq"])
    assert links("p_pending") == (None, [], None)
    assert links("accepted") == (None, [], None)  # a verdict is not decided itself
    one = client.get(f"{URL}/{e['question']['id']}").json()
    assert one["answered_by_seqs"] == [e["answer"]["seq"]]


def test_a_session_never_learns_of_a_private_answer_through_a_link(client: TestClient) -> None:
    token, e = _ledger(client)
    s1 = s_headers(token)

    listed = _by_id(client.get(f"{URL}?limit=200", headers=s1))
    one = client.get(f"{URL}/{e['privately_answered']['id']}", headers=s1).json()
    found = client.get("/api/ledger/search?q=region", headers=s1).json()

    assert listed[e["privately_answered"]["id"]]["answered_by_seqs"] == []
    assert listed[e["question"]["id"]]["answered_by_seqs"] == [e["answer"]["seq"]]
    assert one["answered_by_seqs"] == []
    assert [f["answered_by_seqs"] for f in found] == [[]]
    # And no entry it receives carries a seq it may not see.
    visible = {entry["seq"] for entry in listed.values()}
    for entry in listed.values():
        pointed = [entry["retracted_by_seq"], entry["decided_by_seq"], *entry["answered_by_seqs"]]
        assert {s for s in pointed if s is not None} <= visible


# --- searching the list ----------------------------------------------------------


@pytest.mark.parametrize("q", ["finding", "plan", "cron OR region"])
def test_every_count_of_a_search_equals_the_list_it_labels(client: TestClient, q: str) -> None:
    """Search is one more filter of the list, so the tabs keep true totals."""
    _ledger(client)
    login(client)
    counts = client.get(COUNTS, params={"q": q}).json()

    assert counts["total"] == len(_seqs(client.get(URL, params={"q": q, "limit": 200})))
    for type_ in TYPES:
        for bucket in ("all", *STATUS_BUCKETS):
            params = {"q": q, "types": type_, "limit": 200}
            if bucket != "all":
                params["status"] = bucket
            listed = _seqs(client.get(URL, params=params))
            assert len(listed) == counts["by_type"][type_][bucket], (type_, bucket)


def test_a_search_takes_the_type_and_status_filters_and_pages_back(client: TestClient) -> None:
    _, e = _ledger(client)
    login(client)
    findings = ["finding", "private_finding", "retracted_finding", "quarantined"]

    def search(**params: Any) -> list[int]:
        return _seqs(client.get(URL, params={"q": "finding", "order": "desc", **params}))

    newest = search(types="finding", limit=2)
    older = search(types="finding", limit=2, before_seq=newest[-1])
    hidden = search(status="hidden")

    assert newest + older == sorted((e[n]["seq"] for n in findings), reverse=True)
    assert hidden == sorted((e[n]["seq"] for n in findings[2:]), reverse=True)
    assert search(types="decision") == []


def test_a_session_searches_the_list_under_its_own_visibility(client: TestClient) -> None:
    token, e = _ledger(client)

    found = _seqs(client.get(URL, params={"q": "finding"}, headers=s_headers(token)))

    # Not the private finding, nor the hidden ones.
    assert found == [e["finding"]["seq"]]


@pytest.mark.parametrize("q", ["", "x" * 201])
def test_a_bad_search_is_422(client: TestClient, q: str) -> None:
    world(client)
    login(client)

    assert client.get(URL, params={"q": q}).status_code == 422
    assert client.get(COUNTS, params={"q": q}).status_code == 422
