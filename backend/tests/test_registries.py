"""Every decorator registry refuses a second registration of the same key
(audit lesson 27): a second ``@follower("session")`` would otherwise replace
the session-stats follower, and panels would silently stop getting counts."""

import copy
from collections.abc import Callable
from typing import Any

import pytest

from beacon import projects
from beacon.ai import executor
from beacon.domain.actions import ActionName
from beacon.ledger import review
from beacon.realtime import bus


async def _noop(*args: Any) -> None:
    return None


def _second_registration(register: Callable[[], Any]) -> None:
    with pytest.raises(ValueError, match="registered twice"):
        register()


@pytest.fixture
def restore(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test copies of the tables, so what it registers never reaches
    other tests (the decorators look their table up as a module global)."""
    for module, name in (
        (bus, "followers"),
        (bus, "rehydrators"),
        (executor, "HANDLERS"),
        (projects, "_listeners"),
        (review, "_accept_listeners"),
    ):
        monkeypatch.setattr(module, name, copy.deepcopy(getattr(module, name)))


@pytest.mark.usefixtures("restore")
def test_a_second_follower_of_a_kind_is_refused() -> None:
    bus.follower("registry_probe")(_noop)
    _second_registration(lambda: bus.follower("registry_probe")(_noop))


@pytest.mark.usefixtures("restore")
def test_a_second_rehydrator_of_a_kind_is_refused() -> None:
    bus.rehydrator("registry_probe")(_noop)
    _second_registration(lambda: bus.rehydrator("registry_probe")(_noop))


@pytest.mark.usefixtures("restore")
def test_a_second_action_handler_is_refused() -> None:
    # The fixture's copy: whether beacon.ai.handlers was imported yet or not.
    executor.HANDLERS.pop(ActionName.ACK_SESSION, None)
    executor.handles(ActionName.ACK_SESSION)(_noop)
    _second_registration(lambda: executor.handles(ActionName.ACK_SESSION)(_noop))


@pytest.mark.usefixtures("restore")
def test_a_project_listener_registered_twice_is_refused() -> None:
    projects.on_created(_noop)
    _second_registration(lambda: projects.on_created(_noop))


@pytest.mark.usefixtures("restore")
def test_an_acceptance_listener_registered_twice_is_refused() -> None:
    review.on_accepted(_noop)
    _second_registration(lambda: review.on_accepted(_noop))
