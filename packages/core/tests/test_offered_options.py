"""A question back answered in words is read, and answered with, what it offered
(query/offered_options.py). The option a reply took is kept before the person's own words, by its
place, which is no number of theirs; what was offered is told of a reply that took none of it."""

import sys
from pathlib import Path

import pytest

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import TermKnowledge, TermRef
from core.query.computed_terms import answered_word, options_of
from core.query.offered_options import means, named, shown, taken
from core.query.spec import Clarification, Option, QuerySpec
from core.query.terms import option_taken, term_from_option, term_from_text
from core.query.told_parts import (
    beside,
    in_hand,
    newest_reply,
    replies_of,
    reply_of,
    spec_quotes_unheld,
    spec_unheld,
    stated,
    told_with,
    took_in_words,
    unheld,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_chosen_relationship import Reads
from test_join_choices import COUNTED, PARCELS, answered, of_gold, post

# A word asked back; each option by its name and by what is said of it; replies that take the
# second by its place, its number and what is said of it, and with more said; one that takes none.
HEAVY = {
    "ko": {
        "word": "무거운",
        "asked": "'무거운'을 어떤 기준으로 볼까요?",
        "options": [
            ("무게 4 이상", "가장 흔한 크기부터"),
            ("무게 7 이상", "혼자 들기 어려운 것"),
            ("무게 9 이상", "차에 실어야 하는 것"),
        ],
        "replies": [
            "두 번째요",
            "2번으로 해 주세요",
            "혼자 들기 어려운 것으로요",
            "두 번째로 하되 올해 것만",
        ],
        "none": "다 아니고, 받는 사람이 골드인 거야",
    },
    "en": {
        "word": "heavy",
        "asked": "What should count as 'heavy'?",
        "options": [
            ("Weight of 4 or more", "From the usual size up"),
            ("Weight of 7 or more", "Hard to lift alone"),
            ("Weight of 9 or more", "Has to go by van"),
        ],
        "replies": [
            "The second one",
            "Number 2 please",
            "The ones hard to lift alone",
            "The second one, and only this year's",
        ],
        "none": "None of these, I mean those gold clients got",
    },
    "ja": {
        "word": "重い",
        "asked": "「重い」はどの基準で見ますか",
        "options": [
            ("重さ4以上", "ふつうの大きさから"),
            ("重さ7以上", "一人では持ちにくいもの"),
            ("重さ9以上", "車で運ぶもの"),
        ],
        "replies": [
            "2つ目で",
            "2番でお願いします",
            "一人では持ちにくいもので",
            "2つ目で、今年のものだけ",
        ],
        "none": "どれでもなく、ゴールド顧客が受け取ったものです",
    },
}
LANGUAGES = [*HEAVY]
KILOS = TermRef(table=PARCELS, column="kilos")


def heavy(language="en", **more) -> Clarification:
    """What is asked back of the word."""
    said = HEAVY[language]
    options = [
        Option(label=name, description=of_it, meaning=name, refers=[KILOS])
        for name, of_it in said["options"]
    ]
    given = {"term": said["word"], "question": said["asked"], "reads_as": "condition"}
    return Clarification.model_validate(given | {"options": options} | more)


def read(asked, reply, *drafts) -> tuple[TermKnowledge, Reads]:
    """A reply as it is read by a model that writes `drafts`, with what it was given."""
    model = Reads(*drafts)
    source = {"source": "conversation:c", "added_by": "u"}
    return term_from_text(asked, reply, post(), model, "m", **source), model


def test_an_option_is_shown_by_its_name_and_what_is_said_of_it_where_that_says_more():
    options = [
        Option(label="Weight of 7 or more", description="Hard to lift alone"),
        Option(label="Weight of 7 or more", description="weight of 7"),
        Option(label="Weight of 7 or more"),
        Option(label="", description="Hard to lift alone"),
        Option(label="n" * 130, description="s" * 310),
    ]
    assert shown(heavy(options=options)) == [
        "Weight of 7 or more: Hard to lift alone",
        *["Weight of 7 or more"] * 2,
        "Hard to lift alone",
        f"{'n' * 120}: {'s' * 300}",
    ]
    # Relationships are told by their names alone, and proposals as they always were.
    assert shown(answered(of_gold()).clarification) == []
    assert shown(heavy(reads_as="mapping")) == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_reply_in_words_is_read_with_what_was_offered_and_keeps_what_it_took(language):
    asked, said = heavy(language), HEAVY[language]
    offered = [f"{name}: {of_it}" for name, of_it in said["options"]]
    for reply in said["replies"]:
        term, model = read(asked, reply, {"meaning": "As they said.", "agreed": offered[1]})
        given, agreed = model.last
        assert given["offered"] == offered and "enum" not in agreed
        name = said["options"][1][0]
        assert term.meaning == f"As they said.\n[② {name}]\n«{reply}»"
        # What they mean, no assumption of Knoria's; of the columns the option is of.
        assert (term.assumption, term.refers) == (None, [KILOS])
        assert option_taken(asked, term.meaning) == 1
        assert reply_of(term.meaning) == f"{name}\n{reply}"
    term, _ = read(asked, said["none"], {"meaning": "Those gold clients got.", "agreed": ""})
    assert term.meaning == f"Those gold clients got.\n«{said['none']}»"
    assert (term.assumption, option_taken(asked, term.meaning)) == (None, None)


@pytest.mark.parametrize(
    ("written", "places"),
    [
        ("Weight of 7 or more: Hard to lift alone", [2]),
        ("weight of 7 or more", [2]),
        ("2. \u201cWeight of 7 or more\u201d.", [2]),
        ("Weight of 9 or more, Weight of 7 or more", [2, 3]),
        ("1) Weight of 4 or more; 3) Weight of 9 or more: Has to go by van", [1, 3]),
        # With more said, which may be in its stead, by another place, or in other words.
        ("Weight of 7 or more, but from 8", []),
        ("3. Weight of 7 or more", []),
        ("Hard to lift alone", []),
        ("the second one", []),
        ("", []),
    ],
)
def test_what_a_reply_took_is_an_option_written_as_it_was_offered(written, places):
    asked = heavy()
    assert taken(asked, written) == [(i, asked.options[i - 1]) for i in places]
    term, _ = read(asked, "Those", {"meaning": "Those.", "agreed": written})
    assert [place for place, _ in newest_reply(term.meaning).took] == places
    # One alone is as one picked.
    assert option_taken(asked, term.meaning) == (places[0] - 1 if len(places) == 1 else None)


def test_options_a_sign_apart_are_two_and_ones_named_alike_are_told_by_their_descriptions():
    signs = heavy(options=[Option(label=f"Weight {sign} 5") for sign in (">=", ">")])
    assert [place for place, _ in taken(signs, "Weight > 5")] == [2]
    assert (named(signs, "weight > 5"), named(signs, "weight >= 5")) == (1, 0)
    alike = heavy(options=[Option(label="Cost", description=of) for of in ("Upkeep", "Cleaning")])
    assert (named(alike, "cost"), named(alike, "Cost: Cleaning")) == (None, 1)
    assert [place for place, _ in taken(alike, "Cost: Cleaning")] == [2]


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_option_s_name_and_no_more_is_that_option_clicked_and_no_model_reads_it(language):
    asked = heavy(language)
    (name, of_it), kept = HEAVY[language]["options"][1], {"added_at"}
    clicked = term_from_option(asked, asked.options[1], source="conversation:c", added_by="u")
    for reply in (name, f" \u201c{name}\u201d. ", f"{name}: {of_it}"):
        term, model = read(asked, reply)
        assert model.requests == []
        assert term.model_dump(exclude=kept) == clicked.model_dump(exclude=kept)


@pytest.mark.parametrize("reply", ["3번이요", "Number 3 please", "3番で"])
def test_a_proposal_taken_by_its_place_is_agreed_to_and_the_place_no_number_of_theirs(reply):
    proposals = ["gold = 10, silver = 20", "gold = 30, silver = 40", "gold = 50, silver = 60"]
    asked = heavy(reads_as="mapping", options=[Option(label=one) for one in proposals])
    term, model = read(asked, reply, {"meaning": "As offered.", "agreed": proposals[2]})
    assert model.last[0]["offered"] == proposals
    assert term.assumption is not None
    assert (term.assumption.offered, term.assumption.agreed) == (proposals, proposals[2])
    assert _demanded(answered_word(term, set())) == [50, 60]


def _demanded(word, known=None) -> list[float]:
    """The numbers a word the person answered is held to."""
    with told_with([word]):
        [told] = in_hand(known or post())
    return stated(told.held_to or told.words)


def test_the_options_a_reply_took_are_theirs_and_their_places_are_no_numbers_of_theirs():
    took = [(2, "Weight of 7 or more"), (3, "Weight of 9 or more")]
    kept = beside("Both.", "Numbers 2 and 3, over 100 times", took)
    assert kept == (
        "Both.\n[② Weight of 7 or more]\n[③ Weight of 9 or more]\n«Numbers 2 and 3, over 100 times»"
    )
    reply = newest_reply(kept)
    assert (reply.said, reply.took) == ("Numbers 2 and 3, over 100 times", tuple(took))
    assert reply.words == (
        "Weight of 7 or more\nWeight of 9 or more\nNumbers 2 and 3, over 100 times"
    )
    # A number of their own may stand in the option's stead; with none, the option's are theirs.
    assert _demanded({"term": "heavy", "meaning": kept}) == [100]
    both = beside("Both.", "Numbers 2 and 3", took)
    assert _demanded({"term": "heavy", "meaning": both}) == [7, 9]
    # Answered twice, each with what it took.
    twice = f"{both} · {beside('Since May.', 'since May')} · {beside('It.', 'No 1', [(1, 'All')])}"
    assert replies_of(twice) == (
        "Weight of 7 or more\nWeight of 9 or more\nNumbers 2 and 3", "since May", "All\nNo 1",
    )  # fmt: skip
    assert reply_of(twice) == "All\nNo 1"
    # A reading with brackets of its own took nothing, nor does one of an option past the marks.
    assert newest_reply("As [2] says.\n«yes»").took == ()
    assert beside("It.", "the last one", [(51, "Weight of 60")]) == "It.\n«the last one»"


def test_a_reply_that_took_an_option_is_no_plain_click():
    with told_with([{"term": "heavy", "meaning": "Weight of 7 or more"}]):
        assert not took_in_words()
    word = {"term": "heavy", "meaning": beside("It.", "No 2", [(2, "Weight of 7 or more")])}
    with told_with([word]):
        assert took_in_words()
    with told_with([word], earlier=["heavy"]):
        assert not took_in_words()  # of another question


@pytest.mark.parametrize("language", LANGUAGES)
def test_what_was_offered_is_told_of_a_reply_that_took_none_of_it(language):
    asked, said = heavy(language), HEAVY[language]
    offered = shown(asked)
    none, _ = read(asked, said["none"], {"meaning": "Those gold clients got."})
    took, _ = read(asked, said["replies"][0], {"meaning": "It.", "agreed": offered[1]})
    for term, told in ((none, {"offered": offered}), (took, {})):
        word = answered_word(term, set(), None, options_of([asked]))
        assert {k: v for k, v in word.items() if k == "offered"} == told
        with told_with([word]):
            [definition] = in_hand(post())
        payload = definition.payload()
        assert payload["definition"] == reply_of(term.meaning)
        assert {k: v for k, v in payload.items() if k == "offered"} == told
    # Of the same word asked twice, what was offered last; of another word, nothing.
    again = heavy(language, options=[Option(label="Any")])
    assert options_of([asked, again]) == {said["word"].casefold(): ["Any"]}
    assert "offered" not in answered_word(none, set(), None, {"other": offered})


def test_the_document_an_option_is_of_is_called_by_its_name_which_is_no_value():
    """The one that "Glossary 2026" says: a query is to write neither that name nor its number."""
    known = post()
    known._document_definitions = [
        DocumentDefinition(
            word="heavy", meaning="From 7 kilos.", document_id="d1", document_name="Glossary 2026"
        )
    ]
    option = "Heavy, as 'Glossary 2026' says: from 7 kilos"
    word = {"term": "bulky", "meaning": beside("It.", "the second one", [(2, option)])}
    assert _demanded(word, known) == [7]
    bulky = {"table": PARCELS, "column": "kilos", "op": ">=", "value": "7"}
    kinds = {"branches": [{"when": bulky, "label": "Bulky"}], "otherwise": "Other"}
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [COUNTED],
            "dimensions": [{"table": PARCELS, "label": "Kind", "labels": kinds}],
        }
    )
    sql = "SELECT COUNT(*) AS n FROM post.parcels AS t WHERE t.kilos >= 7"

    def lacking(known):
        """What its SQL, then its spec, is told to hold of it."""
        by_sql = unheld(in_hand(known), [], sql, snapshot=known)
        by_spec = [*spec_unheld(known, spec), *spec_quotes_unheld(known, spec)]
        return [[one.missing for one in found] for found in (by_sql, by_spec)]

    with told_with([word]):
        assert lacking(known) == [[], []]
        # Of no document in hand, a name is words like any other.
        assert lacking(post()) == [["2026", "Glossary 2026"]] * 2
    assert _demanded(word) == [2026, 7]


def test_what_a_picked_option_means_is_its_meaning_else_its_name_with_what_is_said_of_it():
    option = Option(label="Weight of 7 or more", description="Hard to lift alone")
    assert means(option) == "Weight of 7 or more Hard to lift alone"
    assert means(option.model_copy(update={"meaning": "From 7."})) == "From 7."


def test_a_reply_kept_is_read_back_by_the_option_as_it_was_offered():
    """An option since written otherwise is not the one they took."""
    asked = heavy()
    kept = beside("It.", "the second one", [(2, "Weight of 7 or more")])
    assert option_taken(asked, kept) == 1
    others = [o.model_copy(update={"meaning": f"{o.meaning} kilos"}) for o in asked.options]
    assert option_taken(heavy(options=others), kept) is None
    assert option_taken(heavy(options=others[:1]), kept) is None
