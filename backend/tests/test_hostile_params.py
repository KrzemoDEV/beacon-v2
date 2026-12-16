"""No string from a URL turns a NUL character into a 500.

Postgres cannot store or compare NUL in text, so a path or query value that
reaches a query with one in it fails in the driver, and an unhandled driver
error is a 500. Every such parameter is typed ``api.params.UrlText``, which
refuses NUL with a 422. This walks the documented GET and DELETE routes and
sends ``a\\x00b`` in each of their path and query parameters, once as the
panel user and once as a session (whose ledger and knowledge routes the
panel user reaches by slug only), with the other parameters filled with
values that exist, so the request gets as far as the database.
"""

from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.main import create_app
from tests.ledger_helpers import login, s_headers, world

HOSTILE = "a\x00b"
# Values that exist after ``world()``, so a route answers past its 404s.
EXISTING = {"slug": "demo", "session_id": "s-1", "machine": "mac-mini"}


def _value(param: dict[str, Any]) -> str:
    if param["name"] in EXISTING:
        return EXISTING[param["name"]]
    schema = param["schema"]
    return "1" if schema.get("type") == "integer" else "x"


def _cases(spec: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(method, path template, parameter name) for every path and query
    parameter of a GET or DELETE operation."""
    return [
        (method.upper(), path, param["name"])
        for path, operations in spec["paths"].items()
        for method, operation in operations.items()
        if method in ("get", "delete")
        for param in operation.get("parameters", [])
        if param["in"] in ("path", "query")
    ]


def _request(
    client: TestClient,
    spec: dict[str, Any],
    method: str,
    template: str,
    hostile: str,
    headers: dict[str, str],
) -> int:
    operation = spec["paths"][template][method.lower()]
    path, query = template, {}
    for param in operation["parameters"]:
        if param["in"] not in ("path", "query"):
            continue
        name = param["name"]
        if name != hostile and not (param["in"] == "path" or param.get("required")):
            continue
        value = HOSTILE if name == hostile else _value(param)
        if param["in"] == "path":
            path = path.replace(f"{{{name}}}", quote(value, safe=""))
        else:
            query[name] = value
    return client.request(method, path, params=query, headers=headers).status_code


@pytest.fixture
def walk(settings: Settings) -> Any:
    app = create_app(settings)
    # A 500 comes back as a response, so the walk lists every route that fails.
    with TestClient(app, raise_server_exceptions=False) as client:
        token = world(client)
        yield client, app.openapi(), token


def test_the_walk_covers_the_parameters_that_broke(walk: Any) -> None:
    # The walk must reach the routes the audit found returning 500s.
    _, spec, _ = walk
    cases = {(method, path, name) for method, path, name in _cases(spec)}
    for case in [
        ("GET", "/api/projects/{slug}/ledger/entries", "q"),
        ("GET", "/api/ledger/search", "q"),
        ("GET", "/api/sessions", "project"),
        ("GET", "/api/tasks", "machine"),
        ("GET", "/api/kb/validate", "project"),
        ("GET", "/api/projects/{slug}/knowledge/page", "path"),
        ("GET", "/api/projects/{slug}", "slug"),
    ]:
        assert case in cases, case


def test_no_string_parameter_turns_a_nul_into_a_500(walk: Any) -> None:
    client, spec, token = walk
    failures = []
    for method, template, name in _cases(spec):
        login(client)
        as_human = _request(client, spec, method, template, name, {})
        client.cookies.clear()
        as_session = _request(client, spec, method, template, name, s_headers(token))
        for caller, status in (("panel", as_human), ("session", as_session)):
            if status >= 500:
                failures.append(f"{method} {template} ?{name} as {caller} -> {status}")
    assert not failures, "NUL reached the database:\n" + "\n".join(failures)


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/projects/demo/ledger/entries", {"q": HOSTILE}),
        ("/api/projects/demo/ledger/counts", {"q": HOSTILE}),
        ("/api/projects/a%00b", {}),
    ],
    ids=["entries-q", "counts-q", "slug"],
)
def test_a_nul_is_a_422_for_the_panel_user(walk: Any, path: str, params: dict[str, str]) -> None:
    client, _, _ = walk
    login(client)

    response = client.get(path, params=params)

    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/ledger/search", {"q": HOSTILE}),
        ("/api/ledger/entries", {"session_id": HOSTILE}),
    ],
    ids=["search-q", "session_id"],
)
def test_a_nul_is_a_422_for_a_session(walk: Any, path: str, params: dict[str, str]) -> None:
    client, _, token = walk
    client.cookies.clear()

    response = client.get(path, params=params, headers=s_headers(token))

    assert response.status_code == 422, response.text
