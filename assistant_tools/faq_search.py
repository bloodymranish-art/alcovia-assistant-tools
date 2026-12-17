"""Keyword search over the FAQ that prefers saying nothing to guessing.

How a query is scored against an FAQ:

1. Both are cut into terms: lower-case words, minus filler words ("how", "the",
   weekdays), with plural and -ing/-ed endings removed and a few everyday words mapped
   onto the FAQ's own wording ("move" -> "reschedule").
2. Each query term is weighted by how rare it is across the FAQ (inverse document
   frequency). "Refund" says more about the question than "session" does, and a word
   that appears in no FAQ at all gets the highest weight.
3. An FAQ's score is the share of that weight it covers: full credit for a term in
   its question, half credit for a term only in its answer.

An entry is returned only if it covers at least half of the query *and* its question
shares a term with the query. That is what makes "how much does the programme cost?"
return nothing instead of a nearest guess: "cost" appears in no FAQ, so no entry covers
enough of it. And "what are the fees?" does not return the sibling-discount entry just
because its answer mentions "the programme fee" in passing.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .dataset import Faq
from .errors import invalid

MAX_RESULTS = 3
MIN_SCORE = 0.5  # share of the query an entry must cover
ANSWER_WEIGHT = 0.5  # a term found only in the answer counts half

# Filler: question words, pronouns, generic verbs, weekdays. They say nothing about
# which policy the user is asking about.
_STOPWORDS = frozenset(
    """
    a about also am an and another any anything are as at back be been being but by can
    come contain contains could day days did different do does during each every fast
    find for from get give go goes got had has have hello help hey hi how i if in include
    includes into is it its just know last lasts let like look make makes many me mean
    means much must my need new of ok okay on or other our out over per please possible
    quick quickly really say should show so some soon still take takes tell than thank
    thanks that the their them then there these they this time times timing timings to
    too up us use
    want wants was we were what when where which who why will with work works would you
    your allow allowed monday tuesday wednesday thursday friday saturday sunday today
    tonight tomorrow yesterday
    """.split()
)

# Everyday phrases and words mapped onto the words the FAQ uses. Words are stemmed
# below, so "moving" and "moved" map to "reschedule" too.
_PHRASES = {"money back": "refund", "new year": "winter", "board exam": "exam"}
_SYNONYMS = {
    "move": "reschedule",
    "postpone": "reschedule",
    "prepone": "reschedule",
    "rebook": "reschedule",
    "shift": "reschedule",
    "skip": "miss",
    "duration": "long",
    "length": "long",
    "brother": "sibling",
    "sister": "sibling",
    "twin": "sibling",
    "kid": "child",
    "children": "child",
    "son": "child",
    "daughter": "child",
    "holiday": "break",
    "vacation": "break",
    "christmas": "winter",
    "monthly": "month",
    "refundable": "refund",
    "privacy": "protected",
    "private": "protected",
    "safe": "protected",
    "secure": "protected",
    "see": "visible",
    "pay": "payment",
    "install": "download",
    "program": "programme",
    "talk": "contact",
    "reach": "contact",
}


def _stem(word: str) -> str:
    """Crude suffix stripping, enough to match "sessions"/"session" and "paused"/"pause"."""
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("es") and len(word) > 4:
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


_STEMMED_SYNONYMS = {_stem(word): _stem(target) for word, target in _SYNONYMS.items()}


def terms(text: str) -> frozenset[str]:
    """The searchable terms of a piece of text (used for queries and FAQ entries alike)."""
    text = text.lower()
    for phrase, replacement in _PHRASES.items():
        text = text.replace(phrase, replacement)
    result = set()
    for word in re.findall(r"[a-z0-9]+", text):
        if len(word) < 2 or word in _STOPWORDS:
            continue
        stem = _stem(word)
        result.add(_STEMMED_SYNONYMS.get(stem, stem))
    return frozenset(result)


@dataclass(frozen=True)
class _Entry:
    faq: Faq
    question: frozenset[str]
    answer: frozenset[str]

    def mentions(self, term: str) -> bool:
        return term in self.question or term in self.answer


def search(faqs: Sequence[Faq], query: str) -> list[Faq]:
    """Return up to MAX_RESULTS entries that answer ``query``, best first.

    ``faqs`` must already be filtered to what the caller may see.
    """
    query_terms = terms(query)
    if not query_terms:
        raise invalid(
            "The query has no searchable words. Pass the user's question in plain words, "
            "e.g. 'how do I reschedule a session'."
        )
    entries = [_Entry(faq, terms(faq.question), terms(faq.answer)) for faq in faqs]
    weight = {term: _idf(term, entries) for term in query_terms}
    total = sum(weight.values())

    ranked = []
    for entry in entries:
        covered = sum(
            weight[term] * (1.0 if term in entry.question else ANSWER_WEIGHT)
            for term in query_terms
            if entry.mentions(term)
        )
        score = covered / total
        if score >= MIN_SCORE and query_terms & entry.question:
            # On equal scores, prefer the entry whose question is most about the query
            # ("what is alcovia" -> F001, not the university-applications entry).
            focus = len(query_terms & entry.question) / max(len(entry.question), 1)
            ranked.append((score, focus, entry.faq))
    ranked.sort(key=lambda r: (-r[0], -r[1], -r[2].updated_at.toordinal(), r[2].faq_id))
    return [faq for _, _, faq in ranked[:MAX_RESULTS]]


def _idf(term: str, entries: Sequence[_Entry]) -> float:
    containing = sum(1 for entry in entries if entry.mentions(term))
    return math.log(1 + len(entries) / (1 + containing))
