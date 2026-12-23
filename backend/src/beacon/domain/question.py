"""The form a session's question waits on (omp's ``ask``), as data.

The omp extension reads the form's HTML into these blocks, in the order of the
form (``reporter/beacon-omp.ts``, ``askForm``). Everything in it is untrusted
text from a machine: the panel shows it as text, never as markup. A form is
kept whole or not at all, so no question or option is ever shown cut.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError, ValidatorFunctionWrapHandler

from beacon import secret_scan

# The largest form, as compact JSON. The extension applies the same bound.
FORM_LIMIT = 32_000


class QuestionOption(BaseModel):
    value: str
    label: str
    selected: bool


class TextBlock(BaseModel):
    kind: Literal["text"]
    text: str
    # Preformatted: line breaks and spacing are part of it.
    pre: bool


class ChoiceBlock(BaseModel):
    kind: Literal["choice"]
    name: str
    label: str
    # What the answer to it holds: one value, a list of values, a lone
    # checkbox's value, or a card's true/false.
    answer: Literal["one", "many", "flag", "yesno"]
    # Whether omp offers a free-text "Other" answer beside the options.
    other: bool
    options: Annotated[list[QuestionOption], Field(min_length=1)]


class InputBlock(BaseModel):
    kind: Literal["input"]
    name: str
    label: str
    # The HTML input type, or "textarea".
    input: str
    value: str


QuestionBlock = Annotated[TextBlock | ChoiceBlock | InputBlock, Field(discriminator="kind")]


class QuestionForm(BaseModel):
    blocks: Annotated[list[QuestionBlock], Field(min_length=1)]


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def whole_or_none(value: Any, handler: ValidatorFunctionWrapHandler) -> QuestionForm | None:
    """``value`` as a form, or None when it is too large or not a form. A hook
    event is never refused over it."""
    try:
        if value is None or len(_compact(value)) > FORM_LIMIT:
            return None
        form: QuestionForm = handler(value)
    except (ValidationError, TypeError, ValueError, RecursionError):
        return None
    return form


# Fixed words of the model itself, not text from the machine.
_FIXED = frozenset({"kind", "answer"})


def redact_stored_form(value: Any) -> Any:
    """A form (as stored, or a part of one) with credential-shaped text replaced
    by the scanner's marker."""
    if isinstance(value, str):
        return secret_scan.redact_or_withhold(value)
    if isinstance(value, dict):
        return {
            key: item if key in _FIXED else redact_stored_form(item) for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_stored_form(item) for item in value]
    return value


def redact_form(form: QuestionForm) -> QuestionForm:
    """``form`` redacted (see ``redact_stored_form``)."""
    return QuestionForm.model_validate(redact_stored_form(form.model_dump()))
