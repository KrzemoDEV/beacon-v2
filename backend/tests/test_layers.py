"""The import direction between packages (audit lessons 19 and 62).

``api → services → domain``: a route module may import a service, never the
other way round, so editing a route cannot break an MCP tool, a job or a
domain rule. ``domain`` is pure: no database, no framework, nothing from
Beacon outside itself. Checked on the source's import statements (``ast``),
so an import inside a function or under ``TYPE_CHECKING`` counts too.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PACKAGE = SRC / "beacon"

# The app factory composes the routers; it is the one module outside
# ``beacon.api`` that may import them.
API_IMPORTERS_ALLOWED = frozenset({"beacon.main"})


def _module_name(path: Path) -> str:
    parts = path.relative_to(SRC).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path) -> Iterator[str]:
    """Every module ``path`` imports, as dotted names; ``from beacon import api``
    yields ``beacon.api`` as well as ``beacon``."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            yield node.module
            yield from (f"{node.module}.{alias.name}" for alias in node.names)


def _modules() -> list[tuple[str, Path]]:
    return sorted((_module_name(path), path) for path in PACKAGE.rglob("*.py"))


def _within(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")


def test_the_walk_sees_the_package() -> None:
    """A guard for the tests below: an empty walk would pass them all."""
    names = {name for name, _ in _modules()}
    assert {"beacon.main", "beacon.api.sessions", "beacon.domain.status"} <= names


def test_only_the_api_and_the_app_factory_import_the_api() -> None:
    offenders = sorted(
        f"{name} imports {imported}"
        for name, path in _modules()
        if not _within(name, "beacon.api") and name not in API_IMPORTERS_ALLOWED
        for imported in _imports(path)
        if _within(imported, "beacon.api")
    )
    assert offenders == []


@pytest.mark.parametrize("forbidden", ["sqlalchemy", "beacon.models", "fastapi", "pydantic"])
def test_the_domain_imports_no_database_or_framework(forbidden: str) -> None:
    offenders = sorted(
        f"{name} imports {imported}"
        for name, path in _modules()
        if _within(name, "beacon.domain")
        for imported in _imports(path)
        if _within(imported, forbidden)
    )
    assert offenders == []


def test_the_domain_imports_nothing_from_beacon_outside_itself() -> None:
    offenders = sorted(
        f"{name} imports {imported}"
        for name, path in _modules()
        if _within(name, "beacon.domain")
        for imported in _imports(path)
        if _within(imported, "beacon")
        and not _within(imported, "beacon.domain")
        # ``from beacon.domain import status`` also yields "beacon"
        and imported != "beacon"
    )
    assert offenders == []
