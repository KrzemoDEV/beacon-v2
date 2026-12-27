"""A panel answer to an ``ask`` form, in the form's own words.

**Send answer** stores what the session reads: ``User answers:`` and the values as JSON, keyed by
the controls' names (omp's own result has that shape). A person reads questions and options, so
the list of replies gets them from the form the session was asking when the answer was sent. The
form is untrusted text from a machine: show it as text, never as markup.
"""

import json
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from beacon.models import Directive, Event

PREFIX = "User answers:"


class Answer(BaseModel):
    # The question as the form asked it; the control's name when the form is gone.
    question: str
    # What was chosen or typed, options by their labels. Empty: nothing was ticked.
    answer: list[str]


async def answers_of(db: AsyncSession, rows: Sequence[Directive]) -> dict[str, list[Answer]]:
    """The answers among ``rows`` (replies), by ``directive_id``. A reply typed as text has none."""
    given = {
        row.directive_id: values
        for row in rows
        if (values := _values(row.payload["text"])) is not None
    }
    if not given:
        return {}
    asked = (
        select(Event.question_form)
        .where(
            Event.session_id == Directive.session_id,
            Event.question_form.is_not(None),
            Event.received_at <= Directive.created_at,
        )
        .order_by(Event.received_at.desc(), Event.event_id.desc())
        .limit(1)
        .scalar_subquery()
    )
    forms = await db.execute(
        select(Directive.directive_id, asked).where(Directive.directive_id.in_(given))
    )
    return {message_id: _in_words(given[message_id], form) for message_id, form in forms}


def _values(text: str) -> dict[str, Any] | None:
    if not text.startswith(PREFIX):
        return None
    try:
        values = json.loads(text[len(PREFIX) :])
    except (ValueError, RecursionError):
        return None
    return values if isinstance(values, dict) and values else None


def _in_words(values: dict[str, Any], form: dict[str, Any] | None) -> list[Answer]:
    blocks = form["blocks"] if form else []
    controls = {block["name"]: block for block in blocks if block["kind"] != "text"}
    answers = []
    for name, value in values.items():
        control = controls.get(name, {})
        labels = {option["value"]: option["label"] for option in control.get("options", [])}
        items = value if isinstance(value, list) else [value]
        said = [item if isinstance(item, str) else json.dumps(item) for item in items]
        answers.append(
            Answer(
                question=control.get("label") or name,
                answer=[labels.get(item) or item for item in said],
            )
        )
    return answers
