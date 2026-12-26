"""Small text helpers shared by every package (``domain/`` excepted: it
imports nothing outside itself)."""

import unicodedata


def one_line(text: str) -> str:
    """``text`` on one line: line breaks, tabs and runs of spaces become single
    spaces, and the ends are trimmed."""
    return " ".join(text.split())


def visible_line(text: str) -> str:
    """``text`` as one line, uncut: line breaks, tabs and runs of spaces
    become single spaces, and every other control or invisible character
    (NUL, escape, a zero-width space, a bidi override; the Unicode "C"
    categories) is removed. What is left is exactly what a reader sees."""
    kept = "".join(
        char for char in text if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    return one_line(kept)
