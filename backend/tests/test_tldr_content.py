"""What Beacon keeps of a model's summary: the caps, one line each, no verdict on
a text the owner judges, and as many findings as fit, the worst first."""

import json

import pytest

from beacon.config import Settings
from beacon.tldr import prompts
from beacon.tldr.content import RawText, TldrError, clean, says_verdict
from beacon.tldr.prompts import build, parse
from beacon.tldr.sources import Finding, Part, Source
from tests.tldr_helpers import EN, PL


def raw(**fields: object) -> RawText:
    return RawText.model_validate({**EN, **fields})


def test_a_long_answer_is_cut_to_the_caps() -> None:
    kept = clean(
        raw(
            next_step="n" * 500,
            bottom_line="b" * 500,
            points=["p" * 500, " ", "two\nlines", "3", "4", "5", "6"],
            watch_out="w" * 500,
        ),
    )

    assert kept.next_step == "n" * 159 + "…"
    assert kept.bottom_line == "b" * 159 + "…"
    assert kept.watch_out == "w" * 159 + "…"
    assert kept.points == ["p" * 139 + "…", "two lines", "3", "4", "5"]


def test_empty_lines_are_none_and_an_empty_bottom_line_is_no_summary() -> None:
    kept = clean(raw(next_step=" ", watch_out=""))
    assert (kept.next_step, kept.watch_out) == (None, None)

    with pytest.raises(TldrError, match="no bottom line"):
        clean(raw(bottom_line="\u200b "))


@pytest.mark.parametrize(
    "text",
    [
        "Approve the pull request.",
        "Read the diff, then merge it.",
        "Everything is fine: accept",
        "You can dismiss the finding.",
        "Zatwierdź PR.",
        "Przejrzyj zmiany i zaakceptuj je.",
        "Możesz scalić tę zmianę.",
        "Odrzuć propozycję.",
        "Click Approve.",
        "Just approve it.",
        "It is safe to merge.",
        "You may merge it.",
        '"Approve" the PR.',
        "Kliknij Zatwierdź.",
        "Śmiało zatwierdź.",
        "Przyjmij propozycję.",
        # Around an article, as a noun, in another form.
        "Click the Approve button.",
        "Press the Merge button now.",
        "Complete the merge.",
        "Go ahead with the merge.",
        "Finish by approving and merging the pull request.",
        "Give it your approval.",
        "Get it published.",
        "Give your acceptance.",
        "Kliknij przycisk zatwierdzenia.",
        "Dokończ scalanie.",
        "Przejdź do scalenia.",
        "Zatwierdzaj.",
        "Scalaj zmiany.",
        "Odrzucaj takie uwagi.",
        "Zmerguj to.",
        "Daj akceptację.",
        "Możesz scalic\u0301 zmianę.",  # the accent as a character of its own
        # A check around it does not hide it.
        "Check the diff before you merge, then approve it.",
        "Check `client.py:42` and merge.",
        "Before approving the plan, merge it.",
    ],
)
def test_a_verdict_is_recognised(text: str) -> None:
    assert says_verdict(text)


@pytest.mark.parametrize(
    "text",
    [
        "Check `client.py:42` before you approve.",
        "Check the retry before approving or merging it.",
        "Sprawdź `client.py:42`, zanim zatwierdzisz.",
        "Sprawdź migrację przed scaleniem.",
        "Run the tests on the release branch.",
        # A place in the code, whatever the file is called.
        "Check `reviews/merge.py:42`: the head is not compared.",
        "Sprawdź reviews/merge.py:42.",
        # Words that only look like one.
        "Check the acceptance criteria one by one.",
        "Sprawdź kryteria akceptacji.",
        "Check how the scalar query scales in an emergency.",
    ],
)
def test_a_check_is_no_verdict(text: str) -> None:
    assert not says_verdict(text)


def test_a_verdict_is_dropped_in_both_languages_and_only_where_the_owner_judges() -> None:
    # The Polish one passes on its own: the two must still say the same.
    answer = json.dumps({"pl": PL, "en": {**EN, "next_step": "Approve it now."}})

    judged = parse(answer, judged=True, omitted=0)
    assert (judged.pl.next_step, judged.en.next_step) == (None, None)
    assert judged.en.bottom_line == EN["bottom_line"]

    other = parse(answer, judged=False, omitted=0)
    assert (other.pl.next_step, other.en.next_step) == (PL["next_step"], "Approve it now.")


@pytest.mark.parametrize(
    "answer", ["", "no json", "[]", json.dumps({"en": EN}), json.dumps({"pl": "x", "en": EN})]
)
def test_an_answer_that_is_not_both_summaries_is_refused(answer: str) -> None:
    with pytest.raises(TldrError, match="not a summary"):
        parse(answer, judged=False, omitted=0)


@pytest.mark.parametrize("around", ["```json\n{}\n```", "Here is the summary:\n{}", "{}\nDone."])
def test_an_answer_with_words_around_it_is_read(around: str) -> None:
    wrapped = around.replace("{}", json.dumps({"pl": PL, "en": EN}))
    assert parse(wrapped, judged=False, omitted=0).en.bottom_line == EN["bottom_line"]


def finding(number: int, severity: str, failure: str) -> Finding:
    return Finding(f"f{number}", severity, f"defect {number}", f"src/a{number}.py:1", failure)


def small_model(tokens: int) -> Settings:
    return Settings(
        ai_base_url="http://llm.test/v1",
        ai_model="big",
        ai_fast_model="small",
        ai_fast_context_tokens=tokens,
    )


def test_findings_that_do_not_fit_are_counted_and_the_high_ones_stay() -> None:
    found = [finding(n, "high" if n < 3 else "low", "x" * 3_000) for n in range(200)]
    source = Source("a review", (Part("title", "t"),), judged=True, findings=tuple(found))

    prompt = build(small_model(4_096), "small", source)

    sent = prompt.messages[1]["content"]
    assert all(f"| high: defect {n} " in sent for n in range(3))
    listed = sum(f"defect {n} (" in sent for n in range(200))
    assert 3 < listed < 200
    assert prompt.omitted == 200 - listed
    assert f"{prompt.omitted} more findings did not fit" in sent
    # All of it is within what the model reads.
    chars = sum(len(message["content"]) for message in prompt.messages)
    assert chars / prompts.budget.CHARS_PER_TOKEN + prompt.answer_tokens <= 4_096


def test_every_finding_is_named_before_any_is_told_in_full() -> None:
    found = (finding(1, "high", "long story"), finding(2, "low", "short story"))
    source = Source("a review", (Part("title", "t"),), findings=found)

    prompt = build(small_model(16_384), "small", source)

    sent = prompt.messages[1]["content"]
    assert sent.index("defect 2 (") < sent.index("long story")
    assert prompt.omitted == 0 and "did not fit" not in sent


def test_a_finding_that_is_not_named_is_not_told_either() -> None:
    # The named ones have long stories, which do not fit; the short stories, which
    # would, belong to findings whose names are too long for the room.
    found = tuple(
        Finding(
            f"f{n}", "low", f"defect {n}", f"src/{'d' * 230}/{n}.py", "x" * (2_000 if n < 50 else 1)
        )
        for n in range(100)
    )
    source = Source("a review", (Part("title", "t"),), findings=found)

    # Several sizes, since what is left at the end differs with each.
    for tokens in range(4_096, 4_196, 10):
        prompt = build(small_model(tokens), "small", source)
        sent = prompt.messages[1]["content"]
        listed = {n for n in range(100) if f"defect {n} (" in sent}
        told = {n for n in range(100) if f"defect {n}\n" in sent}
        assert listed and told <= listed
        assert prompt.omitted == 100 - len(listed)


def test_a_text_longer_than_the_context_is_refused_not_cut() -> None:
    source = Source("a task", (Part("brief", "word " * 10_000),))
    with pytest.raises(TldrError, match="does not fit"):
        build(small_model(4_096), "small", source)
