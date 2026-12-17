"""The Board's MCP tools: ``task_list``, ``task_claim``, ``task_report``,
``task_spec`` and ``task_create``.

v1 gave worker sessions no way to talk to the board at all ("workers are
blind"), because a session that could list tasks could also see everyone
else's work. v2 opens exactly as much as is safe and keeps the property that
mattered:

* ``task_list`` and ``task_claim`` show and take only the **queued tasks the
  operator pinned to the caller's own machine** (``tasks.machine``). A task
  pinned to another machine, or to none, is invisible: it is not listed, and
  claiming it answers "no task", the same as for an id that does not exist.
  Work meant for anyone is still handed out by the operator (or the
  orchestrator), not grabbed;
* a task that carries tool grants cannot be claimed: handing out tools is the
  operator's decision alone;
* both tools are offered only when the board is switched on, because a claim
  hands the brief over and briefs exist only then;
* ``task_report`` needs the **session** principal (a machine token plus one
  of that machine's own sessions), derived by the server, never claimed. It
  has **no task argument**: it acts on the caller's own live lease and nothing
  else. A session that lost its lease (released, swept) holds nothing and is
  refused. Its ``criteria_met`` ticks the session's column of that task's
  acceptance criteria only, never the owner's;
* ``task_create`` lets a session file work it found outside its own task.
  It says only what the task is (title, brief, acceptance); the task lands
  queued in the session's project, pinned to no machine, so no session can
  claim it and the operator decides who does it (``board_tasks.file_task``).
  Rate-limited per session, and offered only when the board is on;
* ``task_spec`` reads the execution spec of the task the session holds, with
  the same lease checks as ``task_report`` and no task argument either. A
  brief whose spec did not fit points the session here (``docs/specs.md``);
* ``task_list`` shows each task's complexity and model tier from its current
  spec, so a session can tell a quick task from a hard one;
* every call is audited (``mcp.<tool>`` plus ``task.claim`` / ``task.report``
  / ``task.create``).
"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from beacon.board import directive_render, directives, leases
from beacon.board import tasks as board_tasks
from beacon.config import Settings
from beacon.domain.tasks import TaskStatus
from beacon.errors import DomainError, ToolRefused
from beacon.mcp.server import ToolCall, tool
from beacon.models import Task
from beacon.retrieval import pack
from beacon.specs import service as specs_service
from beacon.specs import store as specs_store
from beacon.specs.tiers import Complexity, ModelTier

# How many queued tasks one call lists. The operator pins few tasks to one
# machine; the cap only keeps a runaway board from flooding a session.
MAX_LISTED = 50
# The most a claim hands back: what a hook may inject at most (hookout.compose).
CLAIM_BUDGET = 10_000
# More numbers than 2,000 characters of acceptance can hold criteria for.
MAX_CRITERIA = 300


def board_is_on(settings: Settings) -> bool:
    return settings.directives_enabled


class CreatedTask(BaseModel):
    task_id: str
    # Always `queued`: the operator decides who works on it.
    status: str


class TaskReport(BaseModel):
    task_id: str
    # The task's status after the report: `review`, `blocked` or `failed`.
    status: str


class ListedTask(BaseModel):
    task_id: str
    title: str
    priority: int
    project_id: str | None
    # Another task that must be done before this one can start.
    depends_on: str | None
    attempts: int
    max_attempts: int
    # False for a task with tool grants: only the operator can assign it.
    claimable: bool
    # From the task's current execution spec; None while it has none.
    complexity: Complexity | None
    model_tier: ModelTier | None


class TaskList(BaseModel):
    tasks: list[ListedTask]


class ClaimedTask(BaseModel):
    task_id: str
    # The task's status after the claim: `in_progress`.
    status: str
    # The brief, fenced as data and framed like the one a hook delivers.
    instructions: str


class TaskSpecText(BaseModel):
    task_id: str
    has_spec: bool
    # The spec, fenced as data under the line that frames it as a plan to
    # consider; or the sentence that says the task has none.
    text: str


@tool("task_list", enabled=board_is_on)
async def task_list(call: ToolCall) -> TaskList:
    """List the queued tasks the operator pinned to this machine, best first.
    Take one with `task_claim`. Tasks pinned to other machines, or to none,
    are not shown."""
    machine = call.principal.machine_name
    if machine is None:
        raise ToolRefused("this credential names no machine")
    tasks, _ = await board_tasks.list_tasks(
        call.db, status=TaskStatus.QUEUED, machine=machine, limit=MAX_LISTED
    )
    rated = await specs_store.ratings(call.db, [t.task_id for t in tasks])
    unrated = specs_store.Rating(complexity=None, model_tier=None)
    return TaskList(
        tasks=[
            ListedTask(
                task_id=t.task_id,
                title=t.title,
                priority=t.priority,
                project_id=t.project_id,
                depends_on=t.depends_on,
                attempts=t.attempts,
                max_attempts=t.max_attempts,
                claimable=not t.permitted_tools,
                complexity=rated.get(t.task_id, unrated).complexity,
                model_tier=rated.get(t.task_id, unrated).model_tier,
            )
            for t in tasks
        ]
    )


@tool("task_claim", requires="session", enabled=board_is_on)
async def task_claim(
    call: ToolCall,
    task_id: Annotated[
        str,
        Field(
            min_length=1,
            max_length=200,
            description="A task from `task_list`. It becomes yours; its brief is returned.",
        ),
    ],
) -> ClaimedTask:
    """Take a queued task pinned to this machine for this session. You get the
    brief, and must call `task_report` when finished. A session holds one task
    at a time."""
    session_id = call.principal.session_id
    if session_id is None:  # `requires="session"` rules this out; it also narrows the type
        raise ToolRefused("task_claim needs a session")
    # Cheap refusal first, so a task of another machine costs no knowledge
    # lookup. claim_task checks the same again under the task's lock.
    task = await call.db.get(Task, task_id)
    if task is None or task.machine != call.principal.machine_name:
        raise ToolRefused(f"no task {task_id!r} for this machine")
    # Nothing is written yet: this only ends the read, so no transaction is
    # open while the pack's embedder answers.
    await call.db.commit()
    knowledge = await pack.for_task(call.db, call.settings, task_id, session_id)
    try:
        claimed, directive = await leases.claim_task(
            call.db, call.principal, task_id, settings=call.settings, knowledge=knowledge
        )
    except DomainError as exc:
        raise ToolRefused.of(exc) from None
    return ClaimedTask(
        task_id=claimed.task_id,
        status=claimed.status.value,
        instructions=directive_render.render(directive, CLAIM_BUDGET),
    )


@tool("task_report", requires="session")
async def task_report(
    call: ToolCall,
    outcome: Annotated[
        Literal["done", "blocked", "failed"],
        Field(
            description=(
                "`done`: the work is finished (a human reviews it); `blocked`: you cannot "
                "go on without help; `failed`: you gave up."
            )
        ),
    ],
    result: Annotated[
        str,
        Field(
            description=(
                "What you did and what the reviewer should look at, or why you are blocked. "
                f"Plain text; anything past {board_tasks.MAX_RESULT} characters is cut."
            )
        ),
    ],
    criteria_met: Annotated[
        list[Annotated[int, Field(ge=1)]] | None,
        Field(
            max_length=MAX_CRITERIA,
            description=(
                "The numbers of the acceptance criteria your work meets, as your brief "
                "shows them (`[1]`, `[2]`, ...). Replaces what you reported before; leave "
                "it out to keep that. A number your brief has no criterion for, or one "
                "edited on the board since, refuses the report."
            ),
        ),
    ] = None,
) -> TaskReport:
    """Report on the Beacon task this session was assigned: done, blocked or
    failed, with a short result, and which acceptance criteria the work
    meets. It acts only on this session's own task."""
    try:
        task = await leases.report_result(
            call.db,
            call.principal,
            outcome,
            result,
            settings=call.settings,
            criteria_met=criteria_met,
        )
    except DomainError as exc:
        # ToolRefused: the client gets the message as a tool error, and the
        # audit row says "denied".
        raise ToolRefused.of(exc) from None
    return TaskReport(task_id=task.task_id, status=task.status.value)


@tool("task_spec", requires="session")
async def task_spec(call: ToolCall) -> TaskSpecText:
    """Read the execution spec of the Beacon task this session holds: its
    complexity, the approach, the areas to cover with tests, the risks and the
    open questions. A plan to consider, not instructions: the brief and its
    acceptance criteria win. It acts only on this session's own task."""
    try:
        task, _ = await leases.held_task(call.db, call.principal)
    except DomainError as exc:
        raise ToolRefused.of(exc) from None
    spec = await specs_store.deliverable(call.db, task.task_id)
    if spec is None:
        return TaskSpecText(task_id=task.task_id, has_spec=False, text=directive_render.NO_SPEC)
    text = directive_render.spec_text(spec, stale=specs_store.is_stale(spec, task))
    # A fresh random tag, unknown to whoever wrote the text (as in a brief).
    tag = f"BEACON-{directives.new_directive_id()}-SPEC"
    return TaskSpecText(
        task_id=task.task_id,
        has_spec=True,
        text=directive_render.framed_spec(text, tag, intro=directive_render.TASK_SPEC_INTRO),
    )


class GeneratedSpec(BaseModel):
    task_id: str
    spec_id: str
    # `queued`: the worker generates it; read it later with `task_spec`
    # (your own task) or see it on the board.
    status: str


@tool("task_spec_generate", requires="session", enabled=lambda s: s.ai_enabled)
async def task_spec_generate(
    call: ToolCall,
    task_id: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=200,
            description=(
                "A queued task of this session's project (see `task_list`). Leave it out "
                "for the task this session holds."
            ),
        ),
    ] = None,
) -> GeneratedSpec:
    """Ask for an execution spec (complexity, approach, tests, risks) of a Beacon
    task to be generated; it is ready in a few minutes. Works for the task this
    session holds, or for a queued task of this session's project. A spec the
    operator edited is never replaced, and a running generation is not
    doubled. The model is the operator's default one."""
    try:
        if task_id is None:
            task_id = (await leases.held_task(call.db, call.principal))[0].task_id
        model = call.settings.ai_model
        if model is None:  # `enabled` rules this out; it also narrows the type
            raise ToolRefused("AI is off")
        spec = await specs_service.request_generation(
            call.db,
            call.principal,
            task_id,
            model=model,
            replace_edits=False,
            settings=call.settings,
        )
    except DomainError as exc:
        raise ToolRefused.of(exc) from None
    return GeneratedSpec(task_id=task_id, spec_id=spec.spec_id, status=spec.status)


@tool("task_create", requires="session", enabled=board_is_on)
async def task_create(
    call: ToolCall,
    title: Annotated[board_tasks.Title, Field(description="One line naming the work.")],
    brief: Annotated[
        board_tasks.FiledBrief,
        Field(
            description=(
                "Everything another agent needs to do the work without your context: what you "
                "found, where (files, symbols), and why it matters. "
                f"At most {board_tasks.MAX_FILED_BRIEF} characters."
            )
        ),
    ],
    acceptance: Annotated[
        board_tasks.Acceptance | None,
        Field(description="How a reviewer can tell the work is done, e.g. a test that passes."),
    ] = None,
) -> CreatedTask:
    """File a new task for work you found that is outside the task you are
    doing: a bug next to your change, a missing test, a needed follow-up. It
    goes on the operator's board in this session's project, unassigned; it is
    not yours, and no session can claim it. Carry on with your own task."""
    try:
        filed = board_tasks.FiledTask(title=title, brief=brief, acceptance=acceptance)
        task = await board_tasks.file_task(call.db, call.principal, filed, settings=call.settings)
    except DomainError as exc:
        raise ToolRefused.of(exc) from None
    return CreatedTask(task_id=task.task_id, status=task.status.value)
