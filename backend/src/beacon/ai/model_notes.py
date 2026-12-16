"""``BEACON_AI_MODEL_NOTES``: one line about each model the chat offers, for
its model picker. Parsed by the settings at start (a bad value is refused
there) and read by ``Settings.ai_model_descriptions``.

No import of ``beacon.config``: the settings import this module.
"""

# What the chat's model picker says about the two built-in roles when
# BEACON_AI_MODEL_NOTES says nothing about their model.
DEFAULT_MODEL_NOTE = "The default: answers every conversation that picks no other model"
FAST_MODEL_NOTE = "The fast model: alert one-liners and chat summaries"
MAX_MODEL_NOTE = 120


def parse_model_notes(value: str) -> dict[str, str]:
    """``"a=Local, private; b=Strongest"`` as ``{"a": "Local, private", "b":
    "Strongest"}``. Entries are separated by ``;`` (a description often holds
    a comma); each splits at its first ``=``.

    Raises:
        ValueError: an entry is not ``model=description``, names a model
            twice, or has a description that is too long or holds a control
            character (it is shown as one line in the panel).
    """
    out: dict[str, str] = {}
    for entry in value.split(";"):
        if not entry.strip():
            continue
        model, sep, description = (part.strip() for part in entry.partition("="))
        if not sep or not model or not description:
            raise ValueError(f"{entry.strip()!r} is not model=description")
        if model in out:
            raise ValueError(f"model {model!r} is named twice")
        if len(description) > MAX_MODEL_NOTE:
            raise ValueError(f"{model!r}: a description is at most {MAX_MODEL_NOTE} characters")
        if not description.isprintable():
            raise ValueError(f"the description of {model!r} holds a control character")
        out[model] = description
    return out
