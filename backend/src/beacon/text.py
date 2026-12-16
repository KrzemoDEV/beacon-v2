"""Small text helpers shared by every package (``domain/`` excepted: it
imports nothing outside itself)."""


def one_line(text: str) -> str:
    """``text`` on one line: line breaks, tabs and runs of spaces become single
    spaces, and the ends are trimmed."""
    return " ".join(text.split())
