"""Shared KB passages on demand (``GET /api/knowledge/search``).

``beacon-log context`` comes here; the answer is built in
``beacon.retrieval.knowledge``, which the MCP tool ``knowledge_search``
calls too. Two principals, as in the ledger: a session (machine token plus
session id) reads its own project's, the panel names the project.
"""

from typing import Annotated

from fastapi import APIRouter, Query

from beacon.api.deps import Db, SettingsDep
from beacon.api.ledger.principal import LedgerPrincipal
from beacon.api.params import UrlText
from beacon.retrieval.knowledge import MAX_QUERY, KnowledgeOut, find

router = APIRouter(tags=["knowledge"])

QueryText = Annotated[UrlText, Query(min_length=1, max_length=MAX_QUERY)]


@router.get("/projects/{slug}/knowledge/search", response_model=KnowledgeOut)
async def search_project(
    slug: UrlText, q: QueryText, db: Db, settings: SettingsDep, principal: LedgerPrincipal
) -> KnowledgeOut:
    """The shared KB passages that fit ``q`` in a project."""
    return await find(slug, q, db, settings, principal)


@router.get("/knowledge/search", response_model=KnowledgeOut)
async def search_own(
    q: QueryText, db: Db, settings: SettingsDep, principal: LedgerPrincipal
) -> KnowledgeOut:
    """The same, in the calling session's own project."""
    return await find(None, q, db, settings, principal)
