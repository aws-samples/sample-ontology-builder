"""A term's draft as the model writes it (terms._draft): each field of it that does not
validate is left out and the reply is read into its term all the same, never the run ended
for it (BIRD-Interact museum_4, 2026-12-11: synonyms written as one text, no list, failed
the run with no answer), and what was left out is kept in the run's trace by its fields'
names alone."""

import json
import logging

from test_held_mint import SAID, mint
from test_plan_held import SCORE

from core.knowledge.model import MODEL
from core.query.computed_terms import answered_word
from core.query.execution_trace import Trace, tracing
from core.query.held import held_of
from core.query.spec import Clarification, Option
from core.query.terms import TermDraft, with_words
from core.query.told_parts import reply_of

USUAL = "the usual one"


def test_a_name_written_alone_is_one_synonym_never_split():
    for written, read in (
        ("Conservation Budget Crisis", ["Conservation Budget Crisis"]),
        ("budget crisis, conservation", ["budget crisis, conservation"]),
        (["budget crisis", "crisis"], ["budget crisis", "crisis"]),
    ):
        draft = TermDraft.model_validate({"meaning": "m", "synonyms": written}, context=MODEL)
        assert draft.synonyms == read
    assert mint(USUAL, {"meaning": "m", "synonyms": "usual"})[0].synonyms == ["usual"]
    # Asked its structure too (the reply writes a number): the structure is held as well.
    term, _ = mint(
        SAID, {"meaning": "m", "table": "bank.risk", "figure": SCORE, "synonyms": "risk"}
    )
    held = held_of(term)
    assert term.synonyms == ["risk"] and held is not None and held.whole


def test_a_field_that_does_not_validate_is_read_as_not_written_and_the_rest_as_written():
    term, _ = mint(
        USUAL,
        {"meaning": "the usual score", "refers": "bank.risk", "synonyms": [1], "agreed": None},
    )
    assert term.meaning == with_words("the usual score", USUAL)
    assert (term.refers, term.synonyms, term.assumption) == ([], [], None)
    # No meaning read: the reply's own words, as of a reply the model wrote no draft of.
    for draft in ({"synonyms": ["usual"]}, {"meaning": ["the", "usual"]}, "the usual score"):
        assert mint(USUAL, draft)[0].meaning == USUAL
    assert mint(USUAL, {"synonyms": ["usual"]})[0].synonyms == ["usual"]


def test_a_structure_is_held_unless_it_is_the_field_left_out():
    kept, _ = mint(SAID, {"meaning": "m", "table": "bank.risk", "figure": SCORE, "synonyms": 3})
    held = held_of(kept)
    assert held is not None and held.whole and kept.synonyms == []
    broken = {"meaning": "a weighted score", "table": "bank.risk", "figure": {"op": "+"}}
    term, _ = mint(SAID, broken | {"synonyms": 3})
    assert term.held is None and term.meaning.startswith("a weighted score")


def test_a_proposal_agreed_to_unreadably_is_none_agreed_and_the_reply_s_words_kept():
    grades = Clarification(
        term="grade score",
        question="Which score does each grade get?",
        reads_as="mapping",
        options=[Option(label="A 1, B 2"), Option(label="A 2, B 4")],
    )
    said = "the first proposal"
    term, _ = mint(said, {"meaning": "grades scored", "agreed": ["A 1, B 2"]}, grades)
    assert term.assumption is not None
    assert (term.assumption.offered, term.assumption.agreed) == (["A 1, B 2", "A 2, B 4"], "")
    word = answered_word(term, set())
    assert "assumption" not in word and reply_of(word["meaning"]) == said


def test_what_was_left_out_is_kept_in_the_run_s_trace_by_its_fields_names(caplog):
    trace = Trace({"question_id": "q"})
    secret = {"meaning": "m", "synonyms": [{"name": "Hidden Words"}], "agreed": None}
    with tracing(trace), caplog.at_level(logging.WARNING, logger="core.query.terms"):
        mint(USUAL, secret)
    (span,) = [s for s in trace.spans if s["kind"] == "terms.draft"]
    assert (span["status"], span["error_type"]) == ("failed", "ValidationError")
    assert (span["draft"], span["unread"]) == ("TermDraft", ["agreed", "synonyms"])
    assert "terms.draft_unread draft=TermDraft fields=agreed,synonyms" in caplog.text
    # Never what the model wrote in them: the trace holds no customer text.
    assert "Hidden" not in json.dumps(span) and "Hidden" not in caplog.text
    clean = Trace({"question_id": "q"})
    with tracing(clean):
        mint(SAID, {"meaning": "m", "table": "bank.risk", "figure": SCORE})
    (read,) = [s for s in clean.spans if s["kind"] == "terms.draft"]
    assert (read["status"], read["draft"]) == ("completed", "HeldDraft") and "unread" not in read
