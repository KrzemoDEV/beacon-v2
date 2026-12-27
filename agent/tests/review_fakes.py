"""Test doubles for the code reviews: bundles as Beacon makes them, the two HTTP routes a
review uses, and an agent's executor against them."""

from __future__ import annotations

import asyncio
import http.server
import io
import json
import os
import tarfile
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from beacon_agent import protocol
from beacon_agent.executor import SessionExecutor
from tests.fakes import make_config

T = TypeVar("T")
SCHEMA = {"type": "object", "required": ["findings"]}


def entry(name: str, content: bytes = b"", kind: bytes = tarfile.REGTYPE, link: str = "") -> Any:
    member = tarfile.TarInfo(name)
    member.type, member.linkname, member.size = kind, link, len(content)
    return member, content


def pack(*entries: Any, prompt: str = "Review it.", diff: bytes = b"+def total(): ...\n") -> bytes:
    """A bundle as Beacon makes one, with ``entries`` added."""
    whole = [
        entry("prompt.md", prompt.encode()),
        entry("schema.json", json.dumps(SCHEMA).encode()),
        entry("src/cart.py", b"def total(): ...\n"),
        entry("review/PR.md", b"# A change\n"),
        entry("review/diff.patch", diff),
        *entries,
    ]
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        for member, content in whole:
            tar.addfile(member, io.BytesIO(content))
    return packed.getvalue()


class Beacon:
    """The two routes a review uses. ``answers``: the statuses of the next uploads (then 204)."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.redirect_to: str | None = None
        self.answers: list[int] = []
        self.cut_short = 0  # so many downloads end in the middle
        self.requests: list[tuple[str, str, str | None]] = []
        self.results: dict[str, dict[str, Any]] = {}
        beacon = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _answer(self, status: int, body: bytes = b"") -> None:
                self.send_response(status)
                if beacon.redirect_to and status == 302:
                    self.send_header("Location", beacon.redirect_to)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                beacon.requests.append(("GET", self.path, self.headers.get("Authorization")))
                if beacon.redirect_to:
                    self._answer(302)
                elif beacon.cut_short:
                    beacon.cut_short -= 1
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(beacon.body)))
                    self.end_headers()
                    self.wfile.write(beacon.body[: len(beacon.body) // 2])
                else:
                    self._answer(200, beacon.body)

            def do_POST(self) -> None:
                beacon.requests.append(("POST", self.path, self.headers.get("Authorization")))
                result = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status = beacon.answers.pop(0) if beacon.answers else 204
                if status == 204:
                    beacon.results[self.path.split("/")[-2]] = result
                self._answer(status)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,))

    def __enter__(self) -> Beacon:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


async def until(predicate: Callable[[], T], seconds: float = 15) -> T:
    async with asyncio.timeout(seconds):
        while not (value := predicate()):  # noqa: ASYNC110 (polls what threads and files say)
            await asyncio.sleep(0.01)
    return value


class Machine:
    """An agent's executor against a fake Beacon."""

    def __init__(self, tmp_path: Path, omp: Path, beacon: Beacon, **config: Any) -> None:
        values = {
            "reviews": True,
            "omp_path": str(omp),
            "max_concurrent": 0,
            # Else a review's omp would not see it (actions/review.py, environment).
            "review_env": ["FAKE_OMP_LOG"],
            **config,
        }
        self.executor = SessionExecutor(make_config(tmp_path, beacon.port, **values))
        self.beacon = beacon
        self.model = "vendor/model-1"
        self.reviews_dir = self.executor.config.reviews_dir
        self.log = tmp_path / "omp.log"

    async def __aenter__(self) -> Machine:
        await self.executor.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.executor.close()

    async def ask(self, run_id: str | None = None) -> dict[str, Any]:
        data = {
            "action_id": str(uuid.uuid4()),
            "kind": "review_pull",
            "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
            "params": {
                "run_id": run_id or str(uuid.uuid4()),
                "model": self.model,
                "max_minutes": 1,
            },
        }
        return await self.executor.run(protocol.parse_action(data))

    async def review(self, seconds: float = 15) -> dict[str, Any]:
        """Run one review to its end: what Beacon was sent."""
        run_id = str(uuid.uuid4())
        answer = await self.ask(run_id)
        assert answer["result"] == {"run_id": run_id, "started": True}
        result = await until(lambda: self.beacon.results.get(run_id), seconds)
        await until(lambda: not self.executor.reviews.running)
        return result

    def runs(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def left(self) -> list[str]:
        return sorted(os.listdir(self.reviews_dir)) if self.reviews_dir.exists() else []
