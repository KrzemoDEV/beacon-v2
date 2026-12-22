"""What an ADR draft holds (decision #47): the fields a model fills and the
operator edits, and the sources it was written from. No database, no KB.

The model never writes the page. It fills these fields as strict JSON
(``adr_prompts``); the operator edits them in the panel; ``adr_render``
puts them into the project's template and makes every one of them inert.
Every string is capped here, so a stored draft is always within bounds,
whoever wrote it.
"""

from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

# Caps on one draft. The model is told them (``adr_prompts``); an edit over
# them is refused (422), an answer over them is cut.
MAX_TITLE_CHARS: Final = 120
MAX_TEXT_CHARS: Final = 4_000
MAX_OPTIONS: Final = 6
MAX_OPTION_NAME_CHARS: Final = 160
MAX_ITEMS: Final = 8
MAX_ITEM_CHARS: Final = 400
MAX_CITED: Final = 30
MAX_PATHS: Final = 30
MAX_PATH_CHARS: Final = 400
MAX_SOURCES: Final = 40
MAX_SOURCE_REF_CHARS: Final = 300
MAX_SOURCE_TITLE_CHARS: Final = 200
MAX_ERROR_CHARS: Final = 500

Item = Annotated[str, Field(max_length=MAX_ITEM_CHARS)]
Path = Annotated[str, Field(max_length=MAX_PATH_CHARS)]


class AdrOption(BaseModel):
    """One option the decision weighed."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_OPTION_NAME_CHARS)
    pros: Annotated[list[Item], Field(max_length=MAX_ITEMS)] = []
    cons: Annotated[list[Item], Field(max_length=MAX_ITEMS)] = []
    chosen: bool = False


class AdrConsequences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    positive: Annotated[list[Item], Field(max_length=MAX_ITEMS)] = []
    negative: Annotated[list[Item], Field(max_length=MAX_ITEMS)] = []


class AdrDraftContent(BaseModel):
    """The draft's fields, as stored (``kb_adr_drafts.content``) and edited.

    ``cited_seqs`` are the ledger entries the text rests on and ``paths``
    the changed files it names; both were checked against what the model
    was sent when it answered (``adr_prompts.parse``)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARS)
    context: str = Field(max_length=MAX_TEXT_CHARS)
    options: Annotated[list[AdrOption], Field(max_length=MAX_OPTIONS)] = []
    decision: str = Field(max_length=MAX_TEXT_CHARS)
    consequences: AdrConsequences = AdrConsequences()
    open_questions: Annotated[list[Item], Field(max_length=MAX_ITEMS)] = []
    cited_seqs: Annotated[list[int], Field(max_length=MAX_CITED)] = []
    paths: Annotated[list[Path], Field(max_length=MAX_PATHS)] = []


# What a source is: a ledger entry (``#<seq>``), the task, a pull request
# (``owner/repo#12``), a commit range (``owner/repo base...head``), a KB page.
AdrSourceKind = Literal["ledger", "task", "pull", "compare", "kb"]


class AdrSource(BaseModel):
    """One thing the draft was written from, as the panel lists it."""

    model_config = ConfigDict(extra="forbid")

    kind: AdrSourceKind
    ref: str = Field(max_length=MAX_SOURCE_REF_CHARS)
    title: str = Field(max_length=MAX_SOURCE_TITLE_CHARS)


class AdrDraftError(Exception):
    """A generation that produced no draft; the message (Beacon's words,
    never untrusted text) is stored on the draft and shown to the operator."""
