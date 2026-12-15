"""Acceptance criteria: the task-list parser and how ticks follow their text."""

from datetime import UTC, datetime

from beacon.domain import criteria

AT = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def _texts(acceptance: str | None) -> list[str]:
    return [c.text for c in criteria.parse(acceptance)]


def test_task_list_items_are_the_criteria_numbered_in_order() -> None:
    acceptance = (
        "Done when:\n"
        "- [ ] tests pass\n"
        "* [x] the README says how\n"
        "+ [X]   trailing spaces go   \n"
        "1. [ ] ordered items count\n"
        "2) [ ] both ordered markers\n"
        "- a plain item is not a criterion\n"
        "- [ ]\n"
        "-[ ] no space after the marker is not one either\n"
    )
    found = criteria.parse(acceptance)
    assert [(c.n, c.text) for c in found] == [
        (1, "tests pass"),
        (2, "the README says how"),
        (3, "trailing spaces go"),
        (4, "ordered items count"),
        (5, "both ordered markers"),
    ]
    assert found[0].text_sha == criteria.text_sha("tests pass")


def test_nested_items_count_at_any_indent() -> None:
    acceptance = "- [ ] parent\n  - [ ] child\n\t\t- [x] grandchild\r\n    1. [ ] ordered child"
    assert _texts(acceptance) == ["parent", "child", "grandchild", "ordered child"]


def test_items_in_a_code_fence_are_not_criteria() -> None:
    acceptance = (
        "- [ ] before\n"
        "```markdown\n"
        "- [ ] an example, not a criterion\n"
        "```\n"
        "- [ ] after\n"
        "  ```\n"
        "- [ ] inside an unclosed fence\n"
    )
    assert _texts(acceptance) == ["before", "after"]


def test_no_items_means_no_criteria() -> None:
    assert criteria.parse(None) == []
    assert criteria.parse("") == []
    assert criteria.parse("The tests pass and the docs say how.") == []


def test_the_box_in_the_text_does_not_change_the_hash() -> None:
    [unticked] = criteria.parse("- [ ] tests pass")
    [ticked] = criteria.parse("- [x] tests pass")
    assert unticked.text_sha == ticked.text_sha


def test_a_tick_follows_its_text_when_items_move() -> None:
    old = criteria.parse("- [ ] a\n- [ ] b\n- [ ] c")
    checks: list[criteria.Check] = []
    for criterion in old:
        checks = criteria.set_tick(checks, criterion, "owner", AT)

    # "x" is inserted at the top, "b" is reworded, "c" stays.
    new = criteria.parse("- [ ] x\n- [ ] a\n- [ ] b, reworded\n- [ ] c")
    kept = criteria.carry_over(checks, new)

    assert [(c["n"], c["text_sha"]) for c in kept] == [
        (2, criteria.text_sha("a")),
        (4, criteria.text_sha("c")),
    ]
    assert set(criteria.by_n(kept, new)) == {2, 4}


def test_unticking_the_last_column_drops_the_entry() -> None:
    [criterion] = criteria.parse("- [ ] a")
    checks = criteria.set_tick([], criterion, "session", AT, "s1")
    checks = criteria.set_tick(checks, criterion, "owner", AT)
    assert criteria.clear_session_ticks(checks) == [
        {
            "n": 1,
            "text_sha": criterion.text_sha,
            "session_at": None,
            "session_id": None,
            "owner_at": AT.isoformat(),
        }
    ]
    assert criteria.set_tick(criteria.clear_session_ticks(checks), criterion, "owner", None) == []


def test_the_brief_shows_each_criterion_with_its_number() -> None:
    acceptance = (
        "Done when:\n"
        "- [ ] tests pass\n"
        "  * [x]  nested, two spaces kept\n"
        "```\n"
        "- [ ] in a fence: untouched\n"
        "```\n"
        "- [ ]\n"
        "10. [ ] ordered"
    )
    assert criteria.numbered(acceptance) == (
        "Done when:\n"
        "- [1] tests pass\n"
        "  * [2]  nested, two spaces kept\n"
        "```\n"
        "- [ ] in a fence: untouched\n"
        "```\n"
        "- [ ]\n"
        "10. [3] ordered"
    )
    # The numbered text numbers the same criteria, with the same texts.
    assert criteria.parse(acceptance) == [
        criteria.Criterion(c.n, c.text, c.text_sha)
        for c in criteria.parse(acceptance.replace("[x]", "[ ]"))
    ]
    assert [c.text for c in criteria.parse(acceptance)] == [
        "tests pass",
        "nested, two spaces kept",
        "ordered",
    ]
