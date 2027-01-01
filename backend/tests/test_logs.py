"""What the HTTP client's own log lines may say: never a credential in a URL."""

import logging
from collections.abc import Iterator

import httpx2
import pytest

from beacon import logs
from beacon.config import Settings

HTTP_LOGGERS = ("httpx2", "httpcore2")


@pytest.fixture(autouse=True)
def restore_loggers() -> Iterator[None]:
    """Loggers are global: other tests get them back as they were."""
    loggers = [logging.getLogger(name) for name in HTTP_LOGGERS]
    before = [(logger.level, logger.filters[:]) for logger in loggers]
    yield
    for logger, (level, filters) in zip(loggers, before, strict=True):
        logger.setLevel(level)
        logger.filters[:] = filters


def test_a_signed_url_is_logged_without_its_token(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    logs.configure(settings)
    transport = httpx2.MockTransport(lambda request: httpx2.Response(403))
    url = "https://user:hunter2@codeload.github.com/acme/app/legacy.tar.gz/abc?token=s3cret"

    with caplog.at_level(logging.INFO), httpx2.Client(transport=transport) as client:
        client.get(url)

    assert "s3cret" not in caplog.text
    assert "hunter2" not in caplog.text
    # Still enough to see which request GitHub refused.
    assert "https://codeload.github.com/acme/app/legacy.tar.gz/abc" in caplog.text
    assert "403 Forbidden" in caplog.text


def test_debug_does_not_log_the_headers_a_redirect_carries(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """At DEBUG httpcore2 writes every response header, ``Location`` with a
    signed URL included."""
    with caplog.at_level(logging.DEBUG):
        logs.configure(settings.model_copy(update={"log_level": "DEBUG"}))
        logging.getLogger("httpcore2.http11").debug("Location: https://x.test/?token=s3cret")

    assert "s3cret" not in caplog.text
