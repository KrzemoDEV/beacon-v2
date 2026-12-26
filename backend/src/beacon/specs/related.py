"""The files that belong with one file of a repository: its tests and its users (pure).

A spec's author who sees only the files a task names has to guess what the rest
of the repository does with them. ``find_tests`` and ``find_usages`` look the
answers up in the repository's files (``{path: text}``, from
``github/snapshot.py``). What they know about each language is in ``languages.py``.

**Tests** are found by the naming habits of the language, the ones that import
the file's module first.

**Users** are the other files of the same language that import the file's
module, or name it by its path with dots.
"""

import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final

from beacon.specs.languages import Language, Module, ends_with, language_of

# Words that are in too many paths to say anything (compared in lower case).
STOP_WORDS: Final = frozenset(
    {
        "args", "async", "await", "class", "config", "const", "data", "default", "else",
        "enum", "error", "export", "false", "from", "function", "import", "index", "init",
        "interface", "item", "items", "kwargs", "list", "main", "name", "none", "null",
        "props", "result", "return", "self", "setup", "state", "test", "tests", "this",
        "true", "type", "types", "value", "values", "with",
    }
)  # fmt: skip

# A file that stands for its directory: "shop/__init__.py" is the module
# "shop", and "Price/index.tsx" is imported as "./Price".
_PACKAGE_FILES: Final = frozenset({"__init__", "index"})

_TEST_FILE: Final = re.compile(
    r"(?:^|/)(?:"
    r"test_[^/]*\.(?:py|rb)"
    r"|[^/]*_test\.(?:py|go|rb)"
    r"|[^/]*\.(?:test|spec)\.\w+"
    r"|[^/]*Tests?\.(?:java|kts?)"
    r"|[^/]*_spec\.rb"
    r")$|(?:^|/)__tests__/"
)


@dataclass(frozen=True, slots=True)
class Subject:
    """One file, as the search for its relatives needs it."""

    path: str
    # A package file stands for its directory: shop/__init__.py is ("shop",).
    module: Module
    is_package: bool
    # None: nothing is looked for around this file.
    language: Language | None


def subject_of(path: str) -> Subject:
    """``path``, prepared for the two searches."""
    module = PurePosixPath(path).with_suffix("").parts
    is_package = len(module) > 1 and module[-1] in _PACKAGE_FILES
    return Subject(
        path=path,
        module=module[:-1] if is_package else module,
        is_package=is_package,
        # Nothing is looked for around a test file: it has no tests of its own
        # and nobody imports it.
        language=None if _TEST_FILE.search(path) else language_of(path),
    )


def find_tests(subject: Subject, files: Mapping[str, str]) -> list[str]:
    """The paths of the subject's test files, the most telling first."""
    language = subject.language
    if language is None:
        return []
    named = re.compile(rf"(?:^|/){language.test_names(subject.module)}$")
    by_name = [path for path in files if named.search(path) and path != subject.path]
    # "test_client.py" can be the test of some other client.py: the ones
    # that import this module come first.
    return sorted(by_name, key=lambda path: (not _references(subject, path, files[path]), path))


def find_usages(subject: Subject, files: Mapping[str, str], skip: Collection[str]) -> list[str]:
    """The paths of the files that use the subject's module, the ones with most
    lines that do first. The subject's own file and ``skip`` are left out."""
    language = subject.language
    if language is None:
        return []
    lines = {
        path: len(_line_numbers(text, _references(subject, path, text)))
        for path, text in files.items()
        # Code is used by code of its own language: the same word in a
        # document or in a generated schema is not a usage.
        if path.endswith(language.suffixes) and path != subject.path and path not in skip
    }
    return sorted((path for path in lines if lines[path]), key=lambda path: (-lines[path], path))


def _references(subject: Subject, path: str, text: str) -> list[int]:
    """Where ``text`` (the file ``path``) reaches the subject's module: an
    import of it, or the module written with dots."""
    language = subject.language
    # Every way of naming a module ends in its last part: most files fail this.
    if language is None or subject.module[-1] not in text:
        return []
    found: list[int] = []
    if language.dotted_modules and len(subject.module) > 1:
        found.extend(_dotted_mentions(subject, text))
    if language.imports is not None:
        found.extend(language.imports(subject.module, path, text))
    return found


def _dotted_mentions(subject: Subject, text: str) -> Iterator[int]:
    """Where the module is written with dots, as in ``shop.pricing.TAX`` or
    ``patch("shop.pricing.TAX")``: the last two parts of its path, and any
    longer end of the path before them (``languages.ends_with``)."""
    module = subject.module
    name = f"{module[-2]}.{module[-1]}"
    # A dotted name that is longer than the whole path cannot mean it.
    longest_prefix = len(".".join(module[:-2])) + 2
    start = text.find(name)
    while start != -1:
        end = start + len(name)
        after = text[end : end + 1]
        # "shop.rates" names a module inside the package shop, not shop.
        is_whole = not _is_name_char(after) and not (subject.is_package and after == ".")
        first = start
        while first > 0 and start - first < longest_prefix and _is_dotted_char(text[first - 1]):
            first -= 1
        parts = tuple(text[first:end].split("."))
        if is_whole and ends_with(module, parts, alone_is_enough=False):
            yield first
        start = text.find(name, end)


def _is_name_char(char: str) -> bool:
    return char.isalnum() or char in ("_", "$")


def _is_dotted_char(char: str) -> bool:
    return char == "." or _is_name_char(char)


def _line_numbers(text: str, offsets: Iterable[int]) -> list[int]:
    """The 1-based line of each offset, ascending, each line once."""
    numbers: list[int] = []
    line = 1
    position = 0
    for offset in sorted(offsets):
        # Counted from the previous offset on: one pass over the text.
        line += text.count("\n", position, offset)
        position = offset
        if not numbers or numbers[-1] != line:
            numbers.append(line)
    return numbers
