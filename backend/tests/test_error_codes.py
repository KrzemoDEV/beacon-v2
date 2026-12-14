"""The one DomainError handler: the body carries a ``code`` only when the error has one."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.errors import Conflict, NotFound
from beacon.main import create_app


@pytest.fixture
def raising(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)

    @app.get("/api/test-errors/coded")
    async def coded() -> None:
        raise Conflict("replies are off", code="directives_off")

    @app.get("/api/test-errors/plain")
    async def plain() -> None:
        raise NotFound("no such thing")

    with TestClient(app) as client:
        yield client


def test_a_coded_error_puts_the_code_next_to_the_message(raising: TestClient) -> None:
    response = raising.get("/api/test-errors/coded")

    assert response.status_code == 409
    assert response.json() == {"detail": "replies are off", "code": "directives_off"}


def test_an_error_without_a_code_keeps_the_old_body(raising: TestClient) -> None:
    response = raising.get("/api/test-errors/plain")

    assert response.status_code == 404
    assert response.json() == {"detail": "no such thing"}
