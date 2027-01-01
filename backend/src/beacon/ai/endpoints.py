"""The names that settings and the client share: which endpoint a model runs
on, and the purposes a request can name.

Kept apart from ``client.py`` because ``config.py`` validates against them and
``client.py`` imports ``config.py``.
"""

from typing import Final, Literal

# Where a model runs. A model name resolves to exactly one of them
# (``Settings.endpoint_of``).
EndpointName = Literal["local", "openrouter"]
LOCAL: Final[EndpointName] = "local"
OPENROUTER: Final[EndpointName] = "openrouter"
ENDPOINTS: Final = (LOCAL, OPENROUTER)
# What the panel calls them.
ENDPOINT_LABELS: Final[dict[EndpointName, str]] = {
    LOCAL: "local endpoint",
    OPENROUTER: "OpenRouter",
}

# Every request names its purpose in the OpenAI ``user`` field, so a traced
# call says "beacon.chat" instead of the server's address (``llm/spans.py``
# reads it back). Fixed words, never a person, a secret or session text.
CALLER_CHAT: Final = "beacon.chat"
CALLER_ALERT: Final = "beacon.alert"
CALLER_SUMMARY: Final = "beacon.summary"
CALLER_SEARCH: Final = "beacon.search"
CALLER_KB_INDEX: Final = "beacon.kb-index"
CALLER_SPEC: Final = "beacon.spec"
CALLER_ADR: Final = "beacon.adr"
# The brief of a pull request's review: its description, its diff and the
# repository's rules.
CALLER_REVIEW: Final = "beacon.review"
# The short summary of a long text of the panel (``beacon/tldr``): a task, a
# review with its findings, a ledger entry, a session's or the chat's answer.
CALLER_TLDR: Final = "beacon.tldr"

# The purposes OpenRouter may be allowed for (BEACON_OPENROUTER_PURPOSES).
# Embeddings (beacon.search, beacon.kb-index) are not among them: they read the
# whole history, and the vectors of two models cannot share one index.
# beacon.review sends a pull request's diff to BEACON_REVIEW_BRIEF_MODEL, only to
# hosts that neither keep nor train on it (``client.PRIVATE_HOSTS``), and so does
# beacon.tldr with its texts.
REMOTE_PURPOSES: Final = frozenset(
    {
        CALLER_CHAT,
        CALLER_ALERT,
        CALLER_SUMMARY,
        CALLER_SPEC,
        CALLER_ADR,
        CALLER_REVIEW,
        CALLER_TLDR,
    }
)


def parse_purposes(text: str) -> frozenset[str]:
    """The purposes of a comma-separated list.

    Raises:
        ValueError: a name is not one of ``REMOTE_PURPOSES``.
    """
    named = [word.strip() for word in text.split(",") if word.strip()]
    for purpose in named:
        if purpose not in REMOTE_PURPOSES:
            raise ValueError(f"{purpose!r} is not one of {', '.join(sorted(REMOTE_PURPOSES))}")
    return frozenset(named)
