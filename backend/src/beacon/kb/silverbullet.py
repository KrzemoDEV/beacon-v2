"""The SilverBullet ``.fs`` adapter: GET/PUT of ``<base>/<path>.md``.

What the API does (probed read-only before this was written):

* ``GET <base>/`` answers ``307`` unless the request carries
  ``X-Sync-Mode: true``; with it, a JSON array of
  ``{name, created, lastModified, contentType, size, perm}``.
* ``GET <base>/<path>.md`` returns the page and an ``X-Last-Modified``
  header (milliseconds). A missing page is ``404``.
* ``HEAD`` answers ``405``, so every check is a ``GET``.
* ``PUT`` replaces the whole file. There is no locking, ETag or If-Match:
  the guard is our own read-before and read-back-after.
* A server that requires a login takes ``Authorization: Bearer <token>``
  (``SB_AUTH_TOKEN``, or an account's API token): ``BEACON_KB_TOKEN`` is
  sent on every request when it is set.

Every request has a 10 s timeout and a fresh client (one poll a minute does
not need a connection pool). Bodies are read in chunks and refused as soon as
they pass their limit, so a KB that answers with gigabytes never has them held
in memory.
"""

import json
from urllib.parse import quote

import httpx2
from pydantic import SecretStr

from beacon.kb.base import KbConflict, KbError, Page, PageMeta

TIMEOUT_SECONDS = 10.0
# A page bigger than this is not read (the listing says how big it is).
MAX_PAGE_BYTES = 2 * 1024 * 1024
# The listing names every file of the space, at about 150 bytes each.
MAX_LISTING_BYTES = 16 * 1024 * 1024


class SilverBulletKb:
    adapter = "silverbullet"
    writable = True

    def __init__(
        self,
        base_url: str,
        *,
        token: SecretStr | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        # Tests pass an ASGI transport that reaches an in-process fake KB.
        self.transport = transport

    def _client(self) -> httpx2.AsyncClient:
        headers = {}
        if self.token is not None:
            headers["Authorization"] = f"Bearer {self.token.get_secret_value()}"
        return httpx2.AsyncClient(
            transport=self.transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers=headers,
        )

    def _url(self, path: str) -> str:
        # quote() keeps "/" and escapes spaces and the like.
        return f"{self.base_url}/{quote(path)}.md"

    async def _get(
        self, url: str, limit: int, what: str, headers: dict[str, str] | None = None
    ) -> tuple[int, httpx2.Headers, bytes]:
        """GET ``url``: the status, the headers and, for a 200, the body (at
        most ``limit`` bytes; more is a KbError). Other answers' bodies are not
        read."""
        try:
            async with (
                self._client() as client,
                client.stream("GET", url, headers=headers) as response,
            ):
                body = b""
                if response.status_code == 200:
                    body = await _read_capped(response, limit, what)
        except httpx2.HTTPError as exc:
            raise KbError(f"{what} failed: {exc.__class__.__name__}") from None
        return response.status_code, response.headers, body

    async def list_pages(self) -> list[PageMeta]:
        status, _, body = await self._get(
            f"{self.base_url}/", MAX_LISTING_BYTES, "KB listing", {"X-Sync-Mode": "true"}
        )
        if 300 <= status < 400:
            raise KbError(
                f"the KB answered {status} to the listing: is "
                "BEACON_KB_URL a SilverBullet .fs address (ending in /.fs), "
                "and BEACON_KB_TOKEN set if the KB requires a login?"
            )
        if status in (401, 403):
            raise KbError(f"the KB refused the listing (HTTP {status}): check BEACON_KB_TOKEN")
        if status != 200:
            raise KbError(f"KB listing answered HTTP {status}")
        try:
            items = json.loads(body)
        except ValueError:
            raise KbError("KB listing is not JSON") from None
        if not isinstance(items, list):
            raise KbError("KB listing is not a JSON array")
        pages = []
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name.endswith(".md"):
                continue  # attachments, plugs, folders
            pages.append(
                PageMeta(
                    path=name[: -len(".md")].lstrip("/"),
                    last_modified=int(item.get("lastModified") or 0),
                    size=int(item.get("size") or 0),
                )
            )
        return pages

    async def read(self, path: str) -> Page | None:
        status, headers, body = await self._get(self._url(path), MAX_PAGE_BYTES, f"reading {path}")
        if status == 404:
            return None
        if status != 200:
            raise KbError(f"reading {path} answered HTTP {status}")
        header = headers.get("X-Last-Modified")
        if header is None or not header.strip().isdigit():
            raise KbError(f"reading {path}: no X-Last-Modified header")
        return Page(text=body.decode("utf-8", errors="replace"), last_modified=int(header))

    async def _put(self, path: str, data: bytes) -> None:
        try:
            # Streamed so that the answer's body, which says nothing we use, is never read.
            async with (
                self._client() as client,
                client.stream(
                    "PUT",
                    self._url(path),
                    content=data,
                    headers={"Content-Type": "text/markdown; charset=utf-8"},
                ) as response,
            ):
                status = response.status_code
        except httpx2.HTTPError as exc:
            raise KbError(f"writing {path} failed: {exc.__class__.__name__}") from None
        if status not in (200, 201, 204):
            raise KbError(f"writing {path} answered HTTP {status}")

    async def _read_back(self, path: str, data: bytes) -> int:
        """The page's new last_modified, if it holds exactly what we sent."""
        page = await self.read(path)
        # Bytes, not strings: two texts can differ in ways a str comparison
        # after decoding might hide (a replaced invalid byte, say).
        if page is None or page.text.encode() != data:
            raise KbConflict(f"{path} changed between our write and the read-back")
        return page.last_modified

    async def create(self, path: str, text: str) -> int:
        if await self.read(path) is not None:
            raise KbConflict(f"{path} already exists")
        data = text.encode()
        await self._put(path, data)
        return await self._read_back(path, data)

    async def replace(self, path: str, text: str, expect_last_modified: int) -> int:
        page = await self.read(path)
        if page is None:
            raise KbConflict(f"{path} was deleted")
        if page.last_modified != expect_last_modified:
            raise KbConflict(f"{path} was edited outside Beacon")
        data = text.encode()
        await self._put(path, data)
        return await self._read_back(path, data)


async def _read_capped(response: httpx2.Response, limit: int, what: str) -> bytes:
    """The body, refused as soon as it passes ``limit`` bytes."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > limit:
            raise KbError(f"{what}: the answer is over {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)
