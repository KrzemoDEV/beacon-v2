"""The material of an ADR draft (kb/adr_context.py): what of the change is
sent, how it is bounded, and what never leaves Beacon."""

from datetime import UTC, datetime
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.ai.client import AiClient
from beacon.config import Settings
from beacon.github.client import PrFile
from beacon.kb import adr_context
from beacon.kb.adr_code import ChangeTrail
from beacon.kb.adr_context import FILES, HUNKS, THREAD, WORK, Gathered, fit
from beacon.ledger.queries import Entry
from beacon.secret_scan import WITHHELD
from tests.ai_helpers import execute
from tests.board_helpers import run_db
from tests.ledger_helpers import add, agent, make_project

SECRET = "ghp_" + "a1" * 20
REPO = "github.com/acme/widgets"


def pr_file(
    path: str, *, status: str = "modified", patch: str | None = "@@ -1 +1 @@\n-a\n+b"
) -> PrFile:
    return PrFile(
        path=path, previous_path=None, status=status, additions=2, deletions=1, patch=patch
    )


def trail(files: tuple[PrFile, ...] = (), **fields: Any) -> ChangeTrail:
    return ChangeTrail(how="manual", repo=REPO, pull_number=7, files=files, **fields)


def gathered(t: ChangeTrail) -> Gathered:
    hunks, notes = adr_context.hunk_pieces(t.files)
    return Gathered(
        decision=(),
        sections={
            WORK: adr_context.work_pieces(t),
            FILES: adr_context.file_pieces(t.files),
            HUNKS: hunks,
        },
        notes=(*t.notes, *notes),
    )


def material_of(t: ChangeTrail) -> str:
    return fit(gathered(t), 10_000_000).material


# --- the changed files --------------------------------------------------------------------


def test_files_are_listed_one_by_one_up_to_the_cap() -> None:
    files = tuple(pr_file(f"src/m{i}.py") for i in range(adr_context.MAX_LISTED_FILES))
    pieces = adr_context.file_pieces(files)
    assert len(pieces) == adr_context.MAX_LISTED_FILES
    assert pieces[0].text == "| file src/m0.py · modified +2 -1"


def test_past_the_cap_files_are_aggregated_per_directory_with_status_and_sums() -> None:
    files = (
        *(pr_file(f"src/a/m{i}.py") for i in range(100)),
        *(pr_file(f"src/b/n{i}.py", status="added") for i in range(60)),
        pr_file("README.md", status="removed"),
    )
    texts = [p.text for p in adr_context.file_pieces(files)]
    assert texts == [
        "| directory src/a/ · 100 files (modified 100) +200 -100",
        "| directory src/b/ · 60 files (added 60) +120 -60",
        "| directory ./ · 1 files (removed 1) +2 -1",
    ]


def test_a_directory_or_file_sent_is_a_path_the_model_may_name() -> None:
    files = tuple(pr_file(f"d{i}/x.py") for i in range(200))
    fitted = fit(gathered(trail(files)), 10_000_000)
    assert "d1" in fitted.paths
    assert "d1/x.py" not in fitted.paths
    small = fit(gathered(trail((pr_file("src/x.py"),))), 10_000_000)
    assert small.paths == frozenset({"src/x.py"})


def test_material_does_not_grow_with_a_2000_file_pull_request() -> None:
    def files(count: int) -> tuple[PrFile, ...]:
        return tuple(
            pr_file(f"dir{i}/sub/file{i}.py", patch="+" + "x" * 5000) for i in range(count)
        ) + tuple(pr_file(f"docs/d{i}.md", patch="+" + "y" * 900) for i in range(count))

    commits = tuple(f"commit {i} " + "z" * 2000 for i in range(500))
    huge = material_of(trail(files(2000), commits=commits, pull_body="b" * 100_000))
    # Every section is bounded on its own: directories, hunks, commits, body.
    bound = (
        (adr_context.MAX_DIRECTORIES + 1) * 200
        + adr_context.MAX_HUNK_CHARS
        + adr_context.MAX_COMMITS * (adr_context.MAX_COMMIT_CHARS + 40)
        + adr_context.MAX_PULL_BODY_CHARS
        + 2_000
    )
    assert len(huge) < bound
    assert "x" * 100 not in huge  # no non-contract diff


# --- the contract hunks -------------------------------------------------------------------


def test_only_contract_files_have_their_diffs_sent() -> None:
    contract = [
        "docs/adr.md",
        "backend/migrations/versions/0042.py",
        "backend/src/beacon/config.py",
        "src/beacon/api/routes.py",
        ".env.example",
        "frontend/openapi.json",
        "app/settings.py",
    ]
    files = (
        *(pr_file(p, patch=f"+contract {p}") for p in contract),
        pr_file("src/app.py", patch="+SECRET_LOGIC"),
    )
    text = material_of(trail(files))
    for path in contract:
        assert f"+contract {path}" in text
    assert "SECRET_LOGIC" not in text
    assert "| file src/app.py" in text


def test_each_hunk_is_whole_or_skipped_within_the_total_cap() -> None:
    big = pr_file("docs/big.md", patch="+" + "b" * adr_context.MAX_HUNK_CHARS)
    small = [pr_file(f"docs/s{i}.md", patch="+" + str(i) * 3_000) for i in range(5)]
    pieces, notes = adr_context.hunk_pieces((big, *small))
    sent = "\n".join(p.text for p in pieces)
    assert "b" * 100 not in sent
    # 3 of 5 small diffs fit the cap; each one sent is whole.
    assert len(pieces) == 3
    for i in range(3):
        assert str(i) * 3_000 in sent
    assert sum(len(p.text) + 1 for p in pieces) <= adr_context.MAX_HUNK_CHARS
    assert notes == [adr_context.HUNKS_LEFT_OUT.format(3)]


def test_secrets_in_the_pull_request_and_diffs_are_withheld() -> None:
    files = (pr_file("docs/x.md", patch=f"+token = {SECRET}"),)
    text = material_of(
        trail(
            files,
            pull_title="Retry",
            pull_body=f"uses {SECRET}",
            task_id="t1",
            task_title="Task",
            task_brief=f"key {SECRET}",
            commits=(f"add {SECRET}",),
        )
    )
    assert SECRET not in text
    assert text.count(WITHHELD) >= 4


def test_a_contract_file_without_a_diff_gets_a_note() -> None:
    _, notes = adr_context.hunk_pieces((pr_file("docs/x.pdf", patch=None),))
    assert notes == [adr_context.NO_DIFF.format(1)]


# --- the ledger ---------------------------------------------------------------------------


class _NoAi:
    """Never called: the test settings have no embedding model."""


def test_gather_sends_the_shared_thread_only_and_notes_what_was_not_read(
    settings: Settings,
) -> None:
    project_id = make_project(settings)
    who = agent(settings, project_id)
    shared = add(
        settings, who, project_id, type="question", subject="webhooks", summary="Retry how often?"
    )
    add(
        settings,
        who,
        project_id,
        type="decision",
        subject="webhooks",
        summary="hidden plan",
        visibility="private",
    )
    later = add(settings, who, project_id, type="finding", summary="later")
    accepted = accepted_entry(project_id, later.entry.seq + 1)
    result = gather(settings, project_id, accepted)
    fitted = fit(result, 1_000_000)
    assert fitted.seqs == {accepted.seq, shared.entry.seq}
    assert "Retry how often?" in fitted.material
    assert "hidden plan" not in fitted.material
    assert SECRET not in fitted.material and WITHHELD in fitted.material
    assert [p.text for p in result.sections[THREAD]] != []
    assert "no change was found" in fitted.notes
    assert adr_context.NO_SUPERSEDED_PAGE in fitted.notes


@pytest.mark.parametrize("moved", [False, True])
def test_a_superseded_page_is_quoted_only_while_it_is_the_projects_own(
    settings: Settings, moved: bool
) -> None:
    project_id = make_project(settings, "demo")
    owner = make_project(settings, "other") if moved else project_id
    page = "projects/demo/30-Decisions/ADR-001-webhooks"
    execute(
        settings,
        "INSERT INTO kb_adr_requests (project_id, ledger_seq, entry_id, subject, state, kb_ref, "
        "created_at) VALUES (:pid, 1, :entry, 'webhooks', 'created', :path, now())",
        pid=project_id,
        entry=SUPERSEDED_ENTRY,
        path=page,
    )
    execute(
        settings,
        "INSERT INTO kb_pages (path, project_id, last_modified, size, seen_at, shared_body) "
        "VALUES (:path, :pid, 1, 10, now(), 'Webhooks are never retried.')",
        path=page,
        pid=owner,
    )
    result = gather(settings, project_id, accepted_entry(project_id, 2))
    material = fit(result, 1_000_000).material
    assert ("never retried" in material) is not moved
    assert (adr_context.SUPERSEDED_NOT_SHARED in result.notes) is moved


SUPERSEDED_ENTRY = "01JADR000000000000000000SS"


def accepted_entry(project_id: str, seq: int) -> Entry:
    return Entry(
        project_id=project_id,
        seq=seq,
        id="01JADR000000000000000000AC",
        type="decision",
        subject="webhooks",
        status="accepted",
        summary="Retry webhooks",
        body=[{"kind": "text", "text": f"the key is {SECRET}"}],
        refs=[],
        supersedes=[],
        answers=None,
        derived_from=[],
        covers_until_seq=None,
        confidence=None,
        valid_from=None,
        valid_until=None,
        git_repo=None,
        git_branch=None,
        git_commit=None,
        visibility="shared",
        trust="human",
        source="panel",
        actor_kind="human",
        machine_id=None,
        machine=None,
        session_id=None,
        agent=None,
        model=None,
        recorded_at=datetime.now(UTC),
    )


def gather(settings: Settings, project_id: str, accepted: Entry) -> Gathered:
    async def go(db: AsyncSession) -> Gathered:
        result = await adr_context.gather(
            db,
            settings,
            ai=cast(AiClient, _NoAi()),
            project_id=project_id,
            accepted=accepted,
            proposal=None,
            trail=ChangeTrail(how="none", notes=("no change was found",)),
            supersedes_entry_id=SUPERSEDED_ENTRY,
        )
        assert not db.in_transaction()
        return result

    return run_db(settings, go)
