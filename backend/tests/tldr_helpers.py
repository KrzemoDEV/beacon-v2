"""Shared helpers for the summary tests: asking as the panel does, the job run
as the worker runs it, and what the fake model answers."""

import json
from typing import Any

from fastapi.testclient import TestClient

from beacon.config import Settings
from beacon.tldr import service
from beacon.worker.registry import handlers, job_context
from tests.board_helpers import fetch, run_db
from tests.fakes.openai_server import Reply

EN = {
    "next_step": "Check `client.py:42`: the retry has no limit.",
    "bottom_line": "Login works; one high finding is open.",
    "points": ["The tests pass", "Two small naming remarks"],
    "watch_out": "The migration drops a column.",
}
PL = {
    "next_step": "Sprawdź `client.py:42`: retry nie ma limitu.",
    "bottom_line": "Logowanie działa; zostało jedno poważne znalezisko.",
    "points": ["Testy przechodzą", "Dwie drobne uwagi do nazw"],
    "watch_out": "Migracja usuwa kolumnę.",
}


def answer(**both: Any) -> Reply:
    """The model's answer; ``both`` changes a field in both languages."""
    return Reply(content=json.dumps({"pl": {**PL, **both}, "en": {**EN, **both}}))


def ask(client: TestClient, kind: str, ref: str, **fields: Any) -> Any:
    return client.post("/api/tldrs", json={"kind": kind, "ref": ref, **fields})


def queued(settings: Settings) -> list[dict[str, Any]]:
    """The payloads of the generations queued so far, oldest first."""
    return [
        row.payload
        for row in fetch(
            settings, "SELECT payload FROM jobs WHERE kind = :kind ORDER BY id", kind=service.JOB
        )
    ]


def run_job(settings: Settings, tldr_id: str) -> None:
    payload = {"tldr_id": tldr_id}
    run_db(settings, lambda db: handlers[service.JOB](job_context(db, payload, settings)))


def summarized(client: TestClient, settings: Settings, kind: str, ref: str) -> dict[str, Any]:
    """Ask, let the worker write it, and read it."""
    asked = ask(client, kind, ref)
    assert asked.status_code == 202, asked.text
    run_job(settings, asked.json()["tldr_id"])
    read = client.get(f"/api/tldrs/{asked.json()['tldr_id']}")
    assert read.status_code == 200, read.text
    body: dict[str, Any] = read.json()
    return body
