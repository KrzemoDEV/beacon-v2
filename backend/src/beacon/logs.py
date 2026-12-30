"""One logging setup for both processes (the app and the worker)."""

import logging

import httpx2

from beacon.config import Settings

FORMAT = "%(levelname)s %(name)s: %(message)s"


def _bare_urls(record: logging.LogRecord) -> bool:
    """Cut what may be a credential from the URLs httpx2 logs: the query (the
    token of a signed download) and the user info. A logging filter may change
    the record it is given; True keeps the line."""
    if isinstance(record.args, tuple):
        record.args = tuple(
            arg.copy_with(query=None, fragment=None, userinfo=b"")
            if isinstance(arg, httpx2.URL)
            else arg
            for arg in record.args
        )
    return True


def configure(settings: Settings) -> None:
    # basicConfig does nothing if the root logger already has a handler (a
    # second create_app in one test process, say), so calling it twice is safe.
    logging.basicConfig(level=settings.log_level, format=FORMAT)
    # Adding the same filter again does nothing either.
    logging.getLogger("httpx2").addFilter(_bare_urls)
    # At DEBUG it writes whole headers, a redirect's signed ``Location`` among
    # them. It logs nothing above DEBUG, so this silences only that.
    logging.getLogger("httpcore2").setLevel(logging.INFO)
