"""The agent ledger's REST API: the source of truth that the CLI, the MCP
tools and the panel all use.

Two principals reach it:

* **S**, a session: ``Authorization: Bearer bm_…`` (an enrolled machine's
  token) plus the session id, in the ``X-Beacon-Session`` header or the
  ``session_id`` query parameter. The session must have been reported by
  that same machine. It acts on its own session's project only (403 for
  any other), and only sees ``shared`` entries, never ``private`` ones.
* **H**, the panel user (login cookie), who sees everything, with
  retracted and quarantined entries flagged rather than hidden.

v1 HMAC ingest tokens are refused: they are bound to one session for
``POST /events`` and open no other door.

Routes under ``/api/projects/{slug}/ledger`` name the project; the same
routes under ``/api/ledger`` (``entries``, ``digest``, ``search``) mean "the
calling session's project", so ``beacon-log`` needs only a session id.

One router per concern: ``entries`` (append, read, search, digest),
``decisions`` (the human's verdicts and the review queue), ``quarantine`` and
``panel`` (counts, digest preview, health).
"""

from fastapi import APIRouter

from beacon.api.ledger import decisions, entries, panel, quarantine

router = APIRouter()
for part in (entries.router, panel.router, decisions.router, quarantine.router):
    router.include_router(part)
