"""Every route must refuse a caller with no credentials.

Authorization is opt-in per route (a dependency on the router or the route),
so a new route that forgets it would ship open. This test walks the real
route table, calls each route with no cookie and no token, and demands a
refusal unless the route is on the explicit list of public ones. Adding to
that list is a decision a reviewer should look at.
"""

import pytest
from fastapi.routing import APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.routing import Route
from starlette.testclient import WebSocketDenialResponse

from beacon.config import Settings
from beacon.main import create_app
from tests.conftest import make_event
from tests.ledger_helpers import REMOTE

# Open on purpose. Each entry says why.
PUBLIC_PATHS = {
    "/api/health": "liveness probe",
    "/api/auth/me": "tells the panel which screen to show",
    "/api/auth/login": "the login itself (throttled)",
    "/api/auth/logout": "clears the cookie",
    "/enroll": "redeems a one-time enrollment token from the body",
    "/api/enroll": "same, under /api",
    "/install.sh": "install script, contains no secret",
    "/api/install.sh": "same, under /api",
}
PUBLIC_PREFIXES = ("/reporter/", "/api/reporter/")  # the reporter's own source files

# Routes that read who is calling from the body: they need a well-formed body
# before they get as far as the credential check.
NEEDS_BODY = {"/events", "/api/events"}
# Routes a reporter calls with the ingest credentials, naming its machine in
# the query: like NEEDS_BODY, they need that before the credential check. They
# are machine routes; which tokens they take is tested in
# test_session_waiting_replies.py.
NEEDS_QUERY = {"/api/sessions/s-1/waiting-replies": {"machine": "mac-mini"}}

REFUSALS = {401, 403}

# Path parameters are filled with what ``ledger_helpers.world()`` creates (the
# project and the session its machine reported), so a route that does accept
# a caller answers past its 404s; any other parameter is "x".
FILL = {"{slug}": "demo", "{session_id}": "s-1"}


def _filled(path: str) -> str:
    # "/sessions/{session_id}" -> "/sessions/s-1"; "{name:path}" -> "x"
    out = []
    for part in path.split("/"):
        out.append(FILL.get(part, "x") if part.startswith("{") else part)
    return "/".join(out)


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def _calls(app: object) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    for route in app.routes:  # type: ignore[attr-defined]
        # FastAPI keeps routers added with include_router() as one lazily
        # expanded entry; effective_route_contexts() yields the real routes
        # with their final paths. It is not documented API, so
        # test_the_route_table_is_not_empty fails loudly if an upgrade changes it.
        if hasattr(route, "effective_route_contexts"):
            for ctx in route.effective_route_contexts():
                if isinstance(ctx.original_route, APIWebSocketRoute):
                    continue  # no HTTP method; walked by _websocket_paths
                methods = set(getattr(ctx.original_route, "methods", None) or {"GET"})
                calls += [(m, _filled(ctx.path)) for m in sorted(methods - {"HEAD", "OPTIONS"})]
        elif isinstance(route, Route):  # e.g. the /mcp ASGI app: any method
            calls.append(("POST", route.path))
    return calls


def _websocket_paths(app: object) -> list[str]:
    return [
        ctx.starlette_route.path
        for route in app.routes  # type: ignore[attr-defined]
        if hasattr(route, "effective_route_contexts")
        for ctx in route.effective_route_contexts()
        if isinstance(ctx.original_route, APIWebSocketRoute)
    ]


def test_the_walk_finds_every_route_openapi_documents(settings: Settings) -> None:
    # Guards the guard with an independent oracle: the schema lists every
    # documented operation, so a walk that misses one (a FastAPI upgrade
    # changing how routers are stored) fails here instead of proving nothing.
    app = create_app(settings)
    walked = set(_calls(app))
    documented = {
        (method.upper(), _filled(path))
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    assert documented <= walked, sorted(documented - walked)


def test_every_non_public_route_refuses_anonymous_callers(settings: Settings) -> None:
    app = create_app(settings)
    open_routes = []
    with TestClient(app) as client:
        for method, path in _calls(app):
            if _is_public(path):
                continue
            body = make_event() if path in NEEDS_BODY else None
            response = client.request(method, path, json=body, params=NEEDS_QUERY.get(path))
            if response.status_code not in REFUSALS:
                open_routes.append(f"{method} {path} -> {response.status_code}")
    assert not open_routes, "routes that answered an anonymous caller:\n" + "\n".join(open_routes)


def test_every_websocket_route_refuses_anonymous_callers(settings: Settings) -> None:
    # The agent gateway is the one WebSocket route; it must refuse the
    # upgrade itself (an HTTP 401), even with the agent switched on.
    app = create_app(settings.model_copy(update={"agent_enabled": True}))
    paths = _websocket_paths(app)
    assert paths == ["/api/agent/ws"]
    with TestClient(app) as client:
        for path in paths:
            with pytest.raises(WebSocketDenialResponse) as refused, client.websocket_connect(path):
                pass
            assert refused.value.status_code == 401


def test_every_backend_route_outside_api_is_kept_from_the_panel_fallback(
    settings: Settings,
) -> None:
    # The panel answers any unknown path with index.html. spa.API_PATHS and
    # API_PREFIXES list the backend's own routes outside /api by hand, so a new
    # root-level route that is not listed would be shadowed on a miss (a 200
    # page of HTML where an API client expects a 404).
    from beacon.spa import API_PATHS, API_PREFIXES

    unlisted = sorted(
        {
            path
            for _, path in _calls(create_app(settings))
            if not path.startswith("/api/")
            and path.lstrip("/") not in API_PATHS
            and not path.lstrip("/").startswith(API_PREFIXES)
        }
    )
    assert not unlisted, f"add to spa.API_PATHS / API_PREFIXES: {unlisted}"


# Routes a machine token with one of its seen sessions may call, as exact
# (method, filled path) pairs: no prefix and no substring, so a human-only
# route that ever takes a session principal (say, a ledger route switched from
# HumanPrincipal to LedgerPrincipal) fails the matrix below. Adding to this
# list is a decision a reviewer should look at.
SESSION_ROUTES = {
    # Ingest and the reporter's own question.
    ("POST", "/events"),
    ("POST", "/api/events"),
    ("GET", "/api/sessions/s-1/waiting-replies"),
    # The installer's "whose token is this?" (machines.whoami).
    ("GET", "/machine"),
    ("GET", "/api/machine"),
    # MCP (its tools check the session themselves).
    ("POST", "/mcp"),
    # The ledger as a session sees it: its own project's, read and append.
    ("POST", "/api/projects/demo/ledger/entries"),
    ("GET", "/api/projects/demo/ledger/entries"),
    ("POST", "/api/ledger/entries"),
    ("GET", "/api/ledger/entries"),
    ("GET", "/api/projects/demo/ledger/entries/x"),
    ("GET", "/api/projects/demo/ledger/current"),
    ("GET", "/api/projects/demo/ledger/digest"),
    ("GET", "/api/ledger/digest"),
    ("GET", "/api/projects/demo/ledger/search"),
    ("GET", "/api/ledger/search"),
    ("POST", "/api/projects/demo/ledger/entries/x/retract"),
    # Shared KB passages.
    ("GET", "/api/projects/demo/knowledge/search"),
    ("GET", "/api/knowledge/search"),
}


def _machine_reached(app: object, client: TestClient, token: str) -> set[tuple[str, str]]:
    """Every route, called with a machine token and a session it has
    reported, that did not refuse it. With a seen session a session route
    answers (200, or 4xx about the request), so a refusal is about the kind
    of credential, not about an unknown session."""
    headers = {"Authorization": f"Bearer {token}", "X-Beacon-Session": "s-1"}
    reached = set()
    for method, path in _calls(app):
        if _is_public(path):
            continue
        # From demo's repository: another remote would move s-1 out of demo.
        body = make_event(session_id="s-1", git_remote=REMOTE) if path in NEEDS_BODY else None
        response = client.request(
            method, path, json=body, headers=headers, params=NEEDS_QUERY.get(path)
        )
        if response.status_code not in REFUSALS:
            reached.add((method, path))
    return reached


def _machine_world(client: TestClient) -> str:
    """Project demo with session s-1 reported by the enrolled mac-mini;
    returns mac-mini's token. Logged out: the token is the only credential."""
    from tests.ledger_helpers import world

    return world(client)


def test_a_machine_token_reaches_only_the_routes_meant_for_machines(settings: Settings) -> None:
    """A credential of the wrong kind is the realistic escalation: an agent
    holds its machine's token, so every human-only route must refuse it."""
    app = create_app(settings)
    with TestClient(app) as client:
        reached = _machine_reached(app, client, _machine_world(client))
    assert not reached - SESSION_ROUTES, "human-only routes that answered a machine token:\n" + (
        "\n".join(f"{m} {p}" for m, p in sorted(reached - SESSION_ROUTES))
    )
    # Each allowed route did answer: the session principal was valid, so the
    # refusals above are about the credential's kind.
    assert SESSION_ROUTES - reached == set(), sorted(SESSION_ROUTES - reached)


def test_an_agent_credential_reaches_only_the_reviews_it_runs(settings: Settings) -> None:
    """The other half of the split: the agent's own credential is no reporter
    token. Not for ingest, MCP or the ledger, not even with a seen session."""
    from tests.conftest import issue_agent_credential
    from tests.ledger_helpers import login

    app = create_app(settings)
    with TestClient(app) as client:
        _machine_world(client)
        login(client)
        (machine,) = client.get("/api/machines").json()
        token = issue_agent_credential(client, machine["machine_id"])
        client.cookies.clear()
        reached = _machine_reached(app, client, token)
    assert reached == {
        # 422: no body. (The bundle answers 403 here, for another reason: no GitHub.)
        ("POST", "/api/agent/reviews/x/result"),
    }


def test_the_machine_matrix_catches_a_route_with_the_wrong_dependency(
    settings: Settings,
) -> None:
    """The negative control: a human-only ledger route that took
    LedgerPrincipal by mistake (added to this test's app only) is reported.
    The old prefix and "/ledger" substring exemptions let it through."""
    from fastapi import APIRouter

    from beacon.api.ledger.principal import LedgerPrincipal

    probe = APIRouter()

    @probe.get("/projects/{slug}/ledger/human-only-probe")
    async def human_only_probe(slug: str, principal: LedgerPrincipal) -> dict[str, str]:
        return {"kind": principal.kind}

    app = create_app(settings)
    app.include_router(probe, prefix="/api")
    with TestClient(app) as client:
        reached = _machine_reached(app, client, _machine_world(client))
    assert reached - SESSION_ROUTES == {("GET", "/api/projects/demo/ledger/human-only-probe")}


def test_the_shared_ingest_secret_reaches_only_ingest(settings: Settings) -> None:
    from tests.conftest import auth_for

    app = create_app(settings)
    event = make_event()
    reached = []
    with TestClient(app) as client:
        headers = {**auth_for(event), "X-Beacon-Session": event["session_id"]}
        for method, path in _calls(app):
            if _is_public(path) or path in NEEDS_BODY or path in NEEDS_QUERY:
                continue
            response = client.request(method, path, headers=headers)
            if response.status_code not in REFUSALS:
                reached.append(f"{method} {path} -> {response.status_code}")
    assert not reached, "routes that answered the v1 secret:\n" + "\n".join(reached)


def _ws_refusal(client: TestClient, headers: dict[str, str | bytes]) -> int:
    with (
        pytest.raises(WebSocketDenialResponse) as refused,
        client.websocket_connect("/api/agent/ws", headers=headers),
    ):
        pass
    return refused.value.status_code


def test_the_agent_socket_refuses_every_wrong_credential(settings: Settings) -> None:
    """Each credential that is not an enabled machine's agent credential, and
    a valid one while a switch is off, is refused before the upgrade."""
    from tests.conftest import auth_for, enroll_machine, issue_agent_credential
    from tests.ledger_helpers import login

    on = settings.model_copy(update={"agent_enabled": True})
    with TestClient(create_app(on)) as client:
        login(client)
        enroll_machine(client, "disabled-box")
        reporter_token = enroll_machine(client, "enabled-box")
        enroll_machine(client, "revoked-box")
        machines = {m["name"]: m["machine_id"] for m in client.get("/api/machines").json()}
        disabled_token = issue_agent_credential(client, machines["disabled-box"])
        token = issue_agent_credential(client, machines["enabled-box"])
        revoked_token = issue_agent_credential(client, machines["revoked-box"])
        for name in ("enabled-box", "revoked-box"):
            client.patch(f"/api/machines/{machines[name]}/agent", json={"enabled": True})
        client.post(f"/api/machines/{machines['revoked-box']}/revoke")
        cookie_only = _ws_refusal(client, {})
        client.cookies.clear()
        statuses = {
            "unknown token": _ws_refusal(client, {"Authorization": "Bearer ba_unknown"}),
            "the reporter's token": _ws_refusal(
                client, {"Authorization": f"Bearer {reporter_token}"}
            ),
            "revoked machine": _ws_refusal(client, {"Authorization": f"Bearer {revoked_token}"}),
            "v1 shared-secret token": _ws_refusal(client, dict(auth_for(make_event()))),
            "hostile bytes": _ws_refusal(client, {"Authorization": b"Bearer ba_\xff\xfe\x7f"}),
            "not a bearer": _ws_refusal(client, {"Authorization": f"Basic {token}"}),
            "machine switch off": _ws_refusal(
                client, {"Authorization": f"Bearer {disabled_token}"}
            ),
        }
    with TestClient(create_app(settings)) as client:  # BEACON_AGENT_ENABLED off
        statuses["server switch off"] = _ws_refusal(client, {"Authorization": f"Bearer {token}"})

    assert cookie_only == 401
    assert statuses == {
        "unknown token": 401,
        "the reporter's token": 401,
        "revoked machine": 401,
        "v1 shared-secret token": 401,
        "hostile bytes": 401,
        "not a bearer": 401,
        "machine switch off": 403,
        "server switch off": 403,
    }
