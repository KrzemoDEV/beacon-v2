"""The type of every string a route reads from its URL (path or query).

Postgres cannot store or compare a NUL character in text: a value with one
in it fails inside the database driver, and the caller would get a 500 for
what is a bad request. ``UrlText`` refuses it while FastAPI validates the
request, so the answer is a 422 like any other invalid parameter.

``AfterValidator(f)`` inside ``Annotated`` makes pydantic call ``f`` on the
value once it is a ``str``; raising ``ValueError`` there is a validation
error. Further rules stack on top as usual::

    slug: UrlText
    q: Annotated[UrlText | None, Query(max_length=200)] = None

The one exception is a parameter with a ``pattern`` that admits no NUL
already (a span id, a machine name, a list of ids): it stays ``str``,
because pydantic leaves a pattern out of the OpenAPI schema once a validator
wraps the type, and the generated panel types would lose it.

``tests/test_hostile_params.py`` walks the routes and sends a NUL in each
parameter, so a new route that takes a plain ``str`` fails there.
"""

from typing import Annotated

from pydantic import AfterValidator


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain a NUL character")
    return value


UrlText = Annotated[str, AfterValidator(_no_nul)]
