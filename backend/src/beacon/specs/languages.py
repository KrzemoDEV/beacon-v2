"""What the search for a file's relatives knows about a language (pure).

``related.py`` looks for the tests and the users of a file. What
differs between languages is here, one ``Language`` per family:

* how a file's tests are *named* (``test_pricing.py``, ``pricing.test.ts``,
  ``pricing_test.go``, ``PricingTest.java``, ``pricing_spec.rb``);
* for Python and JavaScript/TypeScript, which *imports* reach a file.

Nothing here parses code properly: a handful of regular expressions over
single lines and import statements, which is enough to find *where to look*.
All of the text is untrusted, so every pattern is linear on hostile input:
repeats are bounded or cannot overlap.

**The import root is not known.** ``src/shop/pricing.py`` may be imported
as ``shop.pricing`` or as ``src.shop.pricing``, and ``@/lib/api`` may be any
``lib/api`` below the directory the alias stands for. So a name written from
a root counts when it is the *end* of the file's path (``ends_with``), and
one word alone (``import client``) only where that cannot be some other
module. A relative import is resolved against the importing file and has to
match exactly.
"""

import posixpath
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final

# A module is its path without the extension, in parts:
# ("src", "shop", "pricing").
type Module = tuple[str, ...]

# "import pricing" works from anywhere when pricing.py is directly in one of these.
_SOURCE_ROOTS: Final = frozenset({"src", "lib"})


@dataclass(frozen=True, slots=True)
class Language:
    """One family of languages whose files can use each other."""

    suffixes: tuple[str, ...]
    # A module -> a regular expression for the end of the path of a test
    # file named after it.
    test_names: Callable[[Module], str]
    # Whether code names a module by its path with dots ("shop.pricing").
    dotted_modules: bool = False
    # (a module, an importing file's path, its text) -> the offsets in the text
    # of the imports that reach the module. None: this language's imports are
    # not understood here.
    imports: Callable[[Module, str, str], Iterator[int]] | None = None


def language_of(path: str) -> Language | None:
    """The language of the file ``path``, by its extension; None when unknown."""
    return next((language for language in _LANGUAGES if path.endswith(language.suffixes)), None)


def ends_with(module: Module, name: Module, *, alone_is_enough: bool) -> bool:
    """Whether ``name``, written from an unknown root, can mean ``module``:
    it is the end of the module's path, and more than one word unless
    ``alone_is_enough``."""
    if not name or module[-len(name) :] != name:
        return False
    return len(name) > 1 or alone_is_enough


def _stands_alone(module: Module) -> bool:
    """Whether the module's last part alone names it from anywhere: it is at
    the root of the repository or of a source directory."""
    return len(module) == 1 or module[-2] in _SOURCE_ROOTS


# --- Python -------------------------------------------------------------------------

# "from ..shop.pricing import a, b" and "from . import (a,\n b)". The module
# name starts with a word character, so it cannot share dots with the group
# before it. The gaps are bounded: with nothing between them, two unbounded
# runs of spaces would be tried in every split. A parenthesised list is read
# to its ")", within a bound too.
_PY_FROM: Final = re.compile(
    r"^[ \t]*from[ \t]{1,20}(\.*)((?:\w[\w.]*)?)[ \t]{1,20}import[ \t]{1,20}"
    r"(\([^)]{0,2000}\)|[^\n]*)",
    re.MULTILINE,
)
_PY_IMPORT: Final = re.compile(r"^[ \t]*import[ \t]+([^\n]+)", re.MULTILINE)
_PY_COMMENT: Final = re.compile(r"#[^\n]*")


def _python_imports(module: Module, importer: str, text: str) -> Iterator[int]:
    package = PurePosixPath(importer).parent.parts
    # "import pricing" also means the file next to the importing one: a
    # script's directory is on the import path.
    alone = _stands_alone(module) or module[:-1] == package
    for match in _PY_FROM.finditer(text):
        dots, source_name, imported = match.groups()
        source = tuple(source_name.split(".")) if source_name else ()
        names = _imported_names(imported)
        if dots:
            # A relative import is resolved like Python does: one dot is the
            # importing file's package, each further dot one package up.
            up = len(dots) - 1
            if up > len(package):
                continue
            hit = _from_path(module, package[: len(package) - up] + source, names)
        else:
            hit = _from_name(module, source, names, alone_is_enough=alone)
        if hit:
            yield match.start()
    for match in _PY_IMPORT.finditer(text):
        imported_modules = [tuple(name.split(".")) for name in _imported_names(match[1])]
        if any(ends_with(module, name, alone_is_enough=alone) for name in imported_modules):
            yield match.start()


def _from_path(module: Module, source: Module, names: list[str]) -> bool:
    """Whether ``from <source> import <names>`` reaches ``module``, for a
    ``source`` that is a path from the repository's root."""
    # "from shop import pricing" names shop, or shop.pricing.
    return source == module or any(source + (name,) == module for name in names)


def _from_name(module: Module, source: Module, names: list[str], *, alone_is_enough: bool) -> bool:
    """The same for an absolute import, whose root is not known."""
    named = [source, *(source + (name,) for name in names)]
    return any(ends_with(module, name, alone_is_enough=alone_is_enough) for name in named)


def _imported_names(imported: str) -> list[str]:
    """``"a as x, b"`` (with or without parentheses and comments) -> a, b."""
    names: list[str] = []
    for part in _PY_COMMENT.sub("", imported).strip("() \t").split(","):
        words = part.split()
        if words:
            names.append(words[0])
    return names


def _python_tests(module: Module) -> str:
    stem = re.escape(module[-1])
    # "test_github_client.py" for github/client.py: with the directory's name.
    parent = rf"(?:{re.escape(module[-2])}_)?" if len(module) > 1 else ""
    return rf"(?:test_{parent}{stem}|{stem}_test)\.py"


# --- JavaScript and TypeScript ------------------------------------------------------

# from "x", import "x", import("x"), require("x"); the gaps are bounded.
_JS_SPECIFIER: Final = re.compile(
    r"""\b(?:from|import|require)\s{0,20}\(?\s{0,20}["']([^"'\n]{1,300})["']"""
)
_JS_EXTENSION: Final = re.compile(r"\.[cm]?[jt]sx?$")
# What projects commonly map to their source directory.
_JS_ALIASES: Final = ("@/", "~/")


def _script_imports(module: Module, importer: str, text: str) -> Iterator[int]:
    directory = posixpath.dirname(importer)
    for match in _JS_SPECIFIER.finditer(text):
        if _specifier_is(module, directory, match[1]):
            yield match.start(1)


def _specifier_is(module: Module, directory: str, specifier: str) -> bool:
    """Whether ``specifier``, imported by a file in ``directory``, is ``module``."""
    specifier = _JS_EXTENSION.sub("", specifier)
    if specifier.startswith("."):
        # Relative to the importing file.
        target = posixpath.normpath(posixpath.join(directory, specifier))
        return _without_index(target) == module
    for alias in _JS_ALIASES:
        if specifier.startswith(alias):
            name = _without_index(specifier.removeprefix(alias))
            return ends_with(module, name, alone_is_enough=True)
    # "src/lib/api" with a base URL; a package ("react") is one word.
    return ends_with(module, _without_index(specifier), alone_is_enough=False)


def _without_index(path: str) -> Module:
    parts = tuple(path.split("/"))
    return parts[:-1] if len(parts) > 1 and parts[-1] == "index" else parts


def _script_tests(module: Module) -> str:
    stem = re.escape(module[-1])
    return rf"(?:{stem}\.(?:test|spec)\.\w+|__tests__/{stem}\.[\w.]+)"


# --- Go, Java and Kotlin, Ruby ------------------------------------------------------


def _go_tests(module: Module) -> str:
    return rf"{re.escape(module[-1])}_test\.go"


def _jvm_tests(module: Module) -> str:
    # pricing.kt is tested by PricingTest.kt.
    stem = module[-1][:1].upper() + module[-1][1:]
    return rf"{re.escape(stem)}Tests?\.(?:java|kts?)"


def _ruby_tests(module: Module) -> str:
    stem = re.escape(module[-1])
    return rf"(?:{stem}_(?:spec|test)|test_{stem})\.rb"


_LANGUAGES: Final = (
    Language(
        suffixes=(".py", ".pyi"),
        test_names=_python_tests,
        dotted_modules=True,
        imports=_python_imports,
    ),
    Language(
        # Vue and Svelte components import and call the same modules.
        suffixes=(".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte"),
        test_names=_script_tests,
        imports=_script_imports,
    ),
    Language(
        suffixes=(".go",),
        test_names=_go_tests,
    ),
    Language(
        suffixes=(".java", ".kt", ".kts"),
        test_names=_jvm_tests,
        # "import shop.Pricing" names the file src/main/java/shop/Pricing.java.
        dotted_modules=True,
    ),
    Language(
        suffixes=(".rb", ".rake"),
        test_names=_ruby_tests,
    ),
)
