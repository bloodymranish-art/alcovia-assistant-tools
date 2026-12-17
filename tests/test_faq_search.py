"""search_faqs: the right entry first, nothing the caller may not see, no nearest guess.

The query table below was written as an evaluation set: paraphrases of real questions,
in the words a teen or parent would use, plus questions the FAQ does not answer.
"""

from __future__ import annotations

import pytest

from assistant_tools.faq_search import terms
from tests.conftest import Call, error_code, ok

FAMILY_QUERIES = [
    ("how long is a mentor session", "F004"),
    ("How long are coach check-ins?", "F004"),
    ("how many minutes is a session", "F004"),
    ("How long does a coaching check-in last?", "F004"),
    ("How do I reschedule a session?", "F017"),  # not F002, its outdated version
    ("can I move my session to another day", "F017"),
    ("Can I shift Thursday's session to Friday?", "F017"),
    ("how many reschedules are allowed per month", "F017"),
    ("how much notice do I need to give to reschedule", "F017"),
    ("How can I reschedule tomorrow's session?", "F017"),
    ("what is the refund policy", "F018"),  # not F003, its outdated version
    ("can I get my money back", "F018"),
    ("Is the programme refundable?", "F018"),
    ("is there a sibling discount", "F015"),
    ("my brother wants to join too, any discount?", "F015"),
    ("when are workshops held", "F009"),
    ("What are the workshop timings", "F009"),
    ("is there a winter break", "F016"),
    ("are there sessions during the christmas holidays", "F016"),
    ("Is there a break over new year?", "F016"),
    ("what happens if my son misses a session", "F005"),
    ("Can my kid skip a session?", "F005"),
    ("how do I contact my coach", "F006"),
    ("how can I talk to the coach", "F006"),
    ("When will I get the monthly progress report?", "F007"),
    ("where can I download the app", "F008"),
    ("I want a different mentor", "F010"),
    ("Can I pause for board exams?", "F011"),
    ("What does a roadmap contain?", "F012"),
    ("how is my son's progress tracked", "F013"),
    ("can I pay in instalments", "F014"),
    ("is my child's data safe", "F019"),
    ("who can see my data", "F019"),
    ("what are the whatsapp support hours", "F022"),
    ("Do you give certificates at the end?", "F023"),
    ("Will you write my university application?", "F024"),
    ("what is alcovia", "F001"),
]

UNANSWERED = [
    "how much does the programme cost",  # no FAQ gives a price
    "what are the fees",  # F015 mentions "the programme fee" in passing: not an answer
    "What is the price?",
    "what is the cancellation policy",
    "how do I cancel a session",
    "Are sessions held during Diwali?",
]


@pytest.mark.parametrize(("query", "expected"), FAMILY_QUERIES)
@pytest.mark.parametrize(("caller_id", "role"), [("ST004", "teen"), ("P004", "parent")])
def test_right_entry_comes_first(
    call: Call, caller_id: str, role: str, query: str, expected: str
) -> None:
    results = ok(call("search_faqs", caller_id, role, query=query))["results"]
    assert results[0]["faq_id"] == expected


@pytest.mark.parametrize("query", UNANSWERED)
def test_questions_the_faq_does_not_answer_return_nothing(call: Call, query: str) -> None:
    assert ok(call("search_faqs", "P001", "parent", query=query))["results"] == []


@pytest.mark.parametrize(
    "query",
    [
        "How do I reschedule a session?",
        "reschedule with 24 hours notice, 2 sessions a month",
        "What is the refund policy?",
        "full refund within 30 days of joining",
    ],
)
def test_outdated_policies_are_never_returned(call: Call, query: str) -> None:
    """F002 (24 h, 2 a month) and F003 (30-day refund) were replaced by F017 and F018."""
    for caller_id, role in (("ST001", "teen"), ("C01", "coach")):
        results = ok(call("search_faqs", caller_id, role, query=query))["results"]
        assert not {r["faq_id"] for r in results} & {"F002", "F003"}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("what retention discount can a coach offer", "F020"),
        ("how much discount can I give on renewal", "F020"),
        ("what is the escalation SLA", "F021"),
        ("how fast must escalations be resolved", "F021"),
    ],
)
def test_coaches_find_internal_entries(call: Call, query: str, expected: str) -> None:
    assert ok(call("search_faqs", "C02", "coach", query=query))["results"][0]["faq_id"] == expected


@pytest.mark.parametrize(
    "query", ["what retention discount can a coach offer", "what is the escalation SLA"]
)
def test_families_asking_internal_questions_get_nothing(call: Call, query: str) -> None:
    assert ok(call("search_faqs", "P001", "parent", query=query))["results"] == []


def test_results_have_the_documented_shape_and_at_most_three_entries(call: Call) -> None:
    results = ok(call("search_faqs", "ST001", "teen", query="session"))["results"]
    assert 1 <= len(results) <= 3
    assert all(set(r) == {"faq_id", "question", "answer", "updated_at"} for r in results)


@pytest.mark.parametrize("query", ["   ", "?", "how do I", "help"])
def test_query_without_searchable_words_is_invalid(call: Call, query: str) -> None:
    assert error_code(call("search_faqs", "ST001", "teen", query=query)) == "invalid_request"


def test_over_long_query_is_invalid(call: Call) -> None:
    assert error_code(call("search_faqs", "ST001", "teen", query="refund " * 60)) == (
        "invalid_request"
    )


# -- the term extraction behind the scores -----------------------------------------


@pytest.mark.parametrize(
    ("words", "same_as"),
    [
        ("sessions", "session"),
        ("rescheduling rescheduled reschedules", "reschedule"),
        ("siblings", "sibling"),
        ("paused pausing pauses", "pause"),
        ("notices", "notice"),
        ("universities", "university"),
        ("misses missed", "miss"),
        ("fees", "fee"),
        ("move moving postpone", "reschedule"),
        ("brother sister", "sibling"),
    ],
)
def test_word_forms_and_synonyms_meet_on_one_term(words: str, same_as: str) -> None:
    assert {next(iter(terms(word))) for word in words.split()} == set(terms(same_as))


def test_filler_words_weekdays_and_single_letters_are_ignored() -> None:
    assert terms("How do I reschedule Thursday's session?") == terms("reschedule session")
