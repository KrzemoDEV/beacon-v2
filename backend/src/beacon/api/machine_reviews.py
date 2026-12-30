"""The two routes of a review on a machine: its agent fetches the run's bundle
and reports the result (docs/agent.md#code-reviews).

The credential is the agent's own (never the reporter's token), and only the
machine a run was sent to gets anything for it, only while it is running. The
panel's cookie is not accepted: this router has no ``CurrentUser`` dependency, on purpose. For the
agent a 5xx means "ask again", and any 4xx that there is no use in it.
"""

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse

from beacon.api.deps import AgentPrincipal, Db, GitHubDep, SettingsDep
from beacon.api.params import UrlText
from beacon.reviews import bundle, results
from beacon.reviews.results import ResultIn

router = APIRouter(prefix="/agent/reviews", tags=["agents"])


@router.get("/{run_id}/bundle", response_class=StreamingResponse)
async def get_bundle(
    run_id: UrlText, machine: AgentPrincipal, db: Db, settings: SettingsDep, github: GitHubDep
) -> StreamingResponse:
    """The run's bundle, a gzip'd tar. 404 for a run that was not sent to this
    machine, 409 for one that is not running (any more), 502 while GitHub does
    not answer."""
    built = await bundle.build(db, settings, github, machine, run_id)
    return StreamingResponse(
        built.chunks(),
        media_type="application/gzip",
        headers={"Content-Length": str(built.size), "Cache-Control": "no-store"},
    )


@router.post("/{run_id}/result", status_code=status.HTTP_204_NO_CONTENT)
async def post_result(
    run_id: UrlText, body: ResultIn, machine: AgentPrincipal, db: Db, settings: SettingsDep
) -> None:
    """What came of the run. The same report again is taken again (204); 404
    and 409 as for the bundle."""
    await results.store(db, settings, machine, run_id, body)
    await db.commit()
