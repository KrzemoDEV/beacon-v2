"""Reading what a model answered."""

import json


def json_value(text: str) -> object:
    """The JSON value of ``text``. A model that wraps its object in a code fence
    or a sentence is forgiven (from the first "{" to the last "}").

    Raises:
        ValueError: there is none.
    """
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        # ValueError covers broken JSON; RecursionError brackets nested
        # thousands deep.
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end < start:
            raise ValueError("no JSON") from None
        try:
            return json.loads(text[start : end + 1])
        except (ValueError, RecursionError):
            raise ValueError("no JSON") from None
