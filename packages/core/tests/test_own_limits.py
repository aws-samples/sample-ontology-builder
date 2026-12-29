"""A word a document or a person defined, counted by a limit the question sets itself
(core.query.own_limits): its writer asked once which of the two it is, the limit counted as it
was said, and the answer saying that it is not the definition's. Made-up tables and wording, the
calls of ships at a harbour, in the project's languages; the engine is scripted, no model."""

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, column, join, on_duck, snapshot, table

from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    for_questions,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.answer import answer
from core.query.definition_choice import (
    document_terms,
    referred,
    used_definition_notes,
    with_document_held,
)
from core.query.document_held import document_id
from core.query.engines import ReplayEngine
from core.query.held import HeldDefinition
from core.query.notes import note
from core.query.own_limits import own_limits, said_once
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import QuerySpec

CALLS, SHIPS = "harbour.calls", "harbour.ships"
KNOWN = snapshot(
    [
        table(
            CALLS,
            [
                column("call_id", "string", "identifier"),
                column("ship_id", "string", "identifier"),
                column("tonnage", "double", "measure"),
                column("stay", "double", "measure"),
                column("cargo", "string", "code", values=["grain", "oil", "ore"]),
                column("pier", "string", "code", values=["east", "west"]),
            ],
            key_columns=["call_id"],
            key_verified=True,
        ),
        table(
            SHIPS,
            [
                column("ship_id", "string", "identifier"),
                column("flag", "string", "code", values=["blue", "green", "red"]),
            ],
            role="dimension",
            key_columns=["ship_id"],
            key_verified=True,
        ),
    ],
    [join(CALLS, SHIPS, ("ship_id", "ship_id"))],
)
ROWS = {
    CALLS: [
        ("c1", "s1", 900.0, 5.0, "grain", "east"),
        ("c2", "s1", 700.0, 1.0, "oil", "east"),
        ("c3", "s1", 600.0, 4.0, "ore", "west"),
        ("c4", "s2", 500.0, 2.0, "grain", "west"),
        ("c5", "s2", 500.0, 3.0, "oil", "west"),
        ("c6", "s3", 100.0, 9.0, "ore", "east"),
        ("c7", "s3", None, 9.0, "ore", "east"),
    ],
    SHIPS: [("s1", "blue"), ("s2", "green"), ("s3", "green"), ("s4", "red")],
}
LANGUAGES = pytest.mark.parametrize("language", ["en", "ko", "ja"])


def of(name: str, op: str, value: str | list[str], table_: str = CALLS) -> dict:
    return {"table": table_, "column": name, "op": op, "value": value}


def defined(words: tuple[str, str], table_: str = CALLS, **form) -> DocumentDefinition:
    """The document's definition as its analysis stores it: its words, and what is computed."""
    word, meaning = words
    by = document_id("guide", word)
    held = HeldDefinition(id=by, term=word, words=meaning, whole=True, table=table_, **form)
    return DocumentDefinition(
        word=word,
        meaning=meaning,
        document_id="guide",
        document_name="guide",
        quotes=[meaning],
        read_as_words=True,
        calculation=ReadCalculation(held=held.model_dump(mode="json")),
    )


def ref(words: tuple[str, str]) -> dict:
    return {"definition": document_id("guide", words[0])}


def spec(*filters: dict, of_ships: bool = False, **more) -> dict:
    where = SHIPS if of_ships else CALLS
    count = {"aggregation": "count", "table": where, "label": "n"}
    return {"answerable": True, "measures": [count], "filters": [*filters], **more}


def given(
    d: DocumentDefinition | list[DocumentDefinition] | None,
    question: str,
    *terms: TermKnowledge,
    prior: dict | None = None,
) -> KnowledgeSnapshot:
    """The knowledge a question is read with, as the question runner makes it."""
    shot = KNOWN.model_copy()
    each = d if isinstance(d, list) else [d] if d else []
    shot._document_definitions = for_questions(shot, each)
    before = QuerySpec.model_validate(prior) if prior else None
    also = referred(shot, before)
    kept = shot
    for term in [*document_terms(shot, question, also), *terms]:
        kept = apply_changes(kept, [TermAdd(term=term)])
    kept._document_definitions = shot._document_definitions
    return with_document_held(kept, question, also, prior=before)


def asked(
    d: DocumentDefinition | list[DocumentDefinition] | None,
    question: str,
    *specs: dict,
    before: tuple[str, dict] | None = None,
    terms: Sequence[TermKnowledge] = (),
    engine=None,
):
    """`question` answered by the specs its writer writes in turn; `before`: the question
    answered before it and its spec."""
    view = given(d, question, *terms, prior=before[1] if before else None)
    engine = engine or Writes(list(specs))
    previous = before and PreviousAnswer(
        question=before[0],
        engine="queryspec",
        sql="SELECT 1",
        spec=QuerySpec.model_validate(before[1]),
    )
    with following(previous or None):
        found = answer(
            question,
            view,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(view, ROWS),
            today=TODAY,
            answered=[{"term": t.term, "meaning": t.meaning} for t in terms],
            told_earlier=[t.term for t in terms],
            later=(),
            check=False,
        )
    return found, engine


def shown(found) -> list[tuple]:
    return sorted((*row[:-1], int(float(row[-1]))) for row in found.rows)


def codes(found) -> list[str]:
    return [n.code for n in found.notes]


def told(engine) -> str:
    """What the writer was told when it was asked again."""
    return str(engine.asked[1].failed[1])


OTHERWISE, DOCUMENTS = "held.otherwise", "figure.document_definition_used"

# A large call, one of 700 or more. Asked by 500; of the large ones, those of 800; by pier; the
# large ones by pier; not a large one, but from 500; and the calls of 500 or more alone.
LARGE = {
    "en": ("Large call", "A large call is a call of 700 tonnes or more."),
    "ko": ("대형 입항", "대형 입항은 톤수가 700 이상인 입항이다."),
    "ja": ("大型入港", "大型入港は、トン数が700以上の入港である。"),
}
ASKS = {
    "en": (
        "If a large call is one of 500 or more, how many are there?",
        "Of the large calls, how many are 800 or more?",
        "By pier?",
        "Show the large calls by pier",
        "How many are not large calls, but 500 or more and under 700?",
        "How many calls are 500 or more?",
        "What if the limit is 500 or more?",
    ),
    "ko": (
        "대형 입항을 500 이상으로 보면 몇 건이야?",
        "대형 입항 중 800 이상은 몇 건이야?",
        "부두별로는?",
        "대형 입항을 부두별로 보여줘",
        "대형 입항은 아니지만 500 이상 700 미만인 것은 몇 건이야?",
        "500 이상인 입항은 몇 건이야?",
        "기준을 500 이상으로 바꾸면?",
    ),
    "ja": (
        "大型入港を500以上とすると何件ですか?",
        "大型入港のうち800以上は何件ですか?",
        "埠頭別では?",
        "大型入港を埠頭別に見せて",
        "大型入港ではないが500以上700未満のものは何件ですか?",
        "500以上の入港は何件ですか?",
        "基準を500以上に変えると?",
    ),
}
FIVE, SEVEN = of("tonnage", ">=", "500"), of("tonnage", ">=", "700")
THREE = of("stay", ">=", "3")
BY_PIER = {"dimensions": [{"table": CALLS, "column": "pier", "label": "pier"}]}


def large(language: str) -> DocumentDefinition:
    return defined(LARGE[language], kind="condition", condition=SEVEN)


@LANGUAGES
def test_a_word_counted_by_the_limit_the_question_sets_is_asked_once_and_counted_so(language):
    """2026-12-27: "if a big order is one of 500 or more" was sent back as one that does not
    compute the document's 700, and refused when it was written so again."""
    question, word = ASKS[language][0], LARGE[language][0]
    found, engine = asked(large(language), question, spec(FIVE))
    assert (found.status, shown(found), len(engine.asked)) == ("answered", [(5,)], 2)
    said = told(engine)
    assert said.startswith("[own_limit]") and LARGE[language][1] in said
    assert f'{{"definition": "{document_id("guide", word)}"}}도 함께 쓰세요' in said
    # Nothing of the question was left out by the first reading, nor is it the document's.
    assert [(n.code, n.params) for n in found.notes] == [(OTHERWISE, {"term": word})]
    # Its writer says that it used the word: there is nothing to ask, and the same is said.
    found, engine = asked(large(language), question, spec(FIVE, used_terms=[word]))
    assert (shown(found), len(engine.asked), codes(found)) == ([(5,)], 1, [OTHERWISE])


@LANGUAGES
def test_asked_which_it_is_a_part_of_the_word_is_written_with_its_definition(language):
    question, eight = ASKS[language][1], of("tonnage", ">=", "800")
    whole = spec(ref(LARGE[language]), eight)
    found, engine = asked(large(language), question, spec(eight), whole)
    assert (shown(found), len(engine.asked)) == ([(1,)], 2)
    assert DOCUMENTS in codes(found) and OTHERWISE not in codes(found)
    # The first reading left the definition out, so that it was read again is said.
    assert "answer.retried_sent_back" in codes(found)


@LANGUAGES
def test_a_question_after_it_keeps_the_limit_the_person_set(language):
    own, _, by, again, *_ = ASKS[language]
    first, d = spec(FIVE), large(language)
    first["stated"] = [{"kind": "number", "quote": "500", "value": 500, "op": ">="}]
    edited = {**first, **BY_PIER}
    counted = [("east", 2), ("west", 3)]
    found, engine = asked(d, by, edited, before=(own, first))
    assert (shown(found), len(engine.asked)) == (counted, 1)
    # Of one that says the word again, its writer is asked, and the limit stands: the question
    # before it said it, whatever its spec tells of its words.
    for before in (first, {**first, "stated": []}):
        found, engine = asked(d, again, {**before, **BY_PIER}, before=(own, before))
        assert (shown(found), len(engine.asked), codes(found)) == (counted, 2, [OTHERWISE])
    # Two questions on, the answer before says that it used the word, and by which number.
    second = {**edited, "used_terms": [LARGE[language][0]]}
    found, engine = asked(d, again, second, before=(by, second))
    assert (shown(found), len(engine.asked), codes(found)) == (counted, 1, [OTHERWISE])


@LANGUAGES
def test_the_limit_of_an_answer_not_asked_of_the_word_is_not_its_own(language):
    """ "Calls of 500 or more", then "the large ones by pier" with nothing changed."""
    *_, again, _, alone, _ = ASKS[language]
    first = spec(FIVE)
    found, engine = asked(large(language), again, {**first, **BY_PIER}, before=(alone, first))
    assert found.status == "not_answerable" and "[own_limit]" not in told(engine)


@LANGUAGES
def test_changed_after_an_answer_by_the_document_it_is_said_so_in_every_language(language):
    first = spec(ref(LARGE[language]))
    now = spec(FIVE) | {
        "edits_previous": True,
        "changed": [{"part": "definition", "previous": LARGE[language][0], "now": "500"}],
    }
    before = (ASKS[language][5], first)
    found, engine = asked(large(language), ASKS[language][6], now, before=before)
    assert (shown(found), len(engine.asked), codes(found)) == ([(5,)], 1, [OTHERWISE])


@LANGUAGES
def test_the_word_set_aside_is_answered_by_the_rows_the_definition_leaves_out(language):
    question = ASKS[language][4]
    found, engine = asked(large(language), question, spec(FIVE, of("tonnage", "<", "700")))
    assert (found.status, shown(found), len(engine.asked)) == ("answered", [(3,)], 2)
    assert "'이(가) 아닌 것이나 질문이 따로 말한 조건이면 그대로 두세요" in told(engine)
    # Those rows are the rest of the document's.
    assert codes(found) == [DOCUMENTS]


@LANGUAGES
def test_a_limit_no_one_said_is_the_definitions(language):
    """The writer's own number, and one the question gives another column."""
    d = large(language)
    for filters in ([of("tonnage", ">=", "650")], [SEVEN | {"op": ">", "value": "699"}]):
        found, engine = asked(d, ASKS[language][3], spec(*filters))
        assert found.status == "not_answerable", filters
        assert "[own_limit]" not in told(engine)
    found, engine = asked(d, ASKS[language][0], spec(of("stay", ">=", "500")))
    assert found.status == "not_answerable" and "[own_limit]" not in told(engine)


# A key call has two limits; a preferred ship is told by its flag, a regular one by its calls;
# each call has a size, and a point by its cargo.
OTHERS = {
    "en": {
        "key": ("Key call", "A key call has 700 tonnes or more and stays 3 hours or more."),
        "flag": ("Preferred ship", "A preferred ship is one that flies the blue flag."),
        "regular": ("Regular ship", "A regular ship is a ship with 3 calls or more."),
        "size": ("Call size", "A call is small below 300, medium below 700, large from there."),
        "point": ("Cargo point", "The cargo point is 1 for grain, 2 for oil and 3 for ore."),
        "asks": (
            "If the tonnage of a key call is 500 or more, how many are there?",
            "If a preferred ship is a green one, how many are there?",
            "If a regular ship is one with 2 calls or more, how many are there?",
            "Show the calls by call size, medium being below 800",
            "What is the total cargo point, with grain as 5?",
        ),
    },
    "ko": {
        "key": ("주요 입항", "주요 입항은 톤수가 700 이상이고 3시간 이상 머문 입항이다."),
        "flag": ("우대 선박", "우대 선박은 깃발이 blue인 선박이다."),
        "regular": ("단골 선박", "단골 선박은 입항이 3건 이상인 선박이다."),
        "size": (
            "입항 규모",
            "입항 규모는 300 미만이면 소형, 700 미만이면 중형, 그 밖은 대형이다.",
        ),
        "point": ("화물 점수", "화물 점수는 grain 1, oil 2, ore 3이다."),
        "asks": (
            "주요 입항의 톤수 기준을 500 이상으로 하면 몇 건이야?",
            "우대 선박을 green으로 보면 몇 척이야?",
            "단골 선박을 입항 2건 이상으로 보면 몇 척이야?",
            "입항 규모별 건수를 중형은 800 미만으로 해서 보여줘",
            "grain을 5로 쳐서 화물 점수의 합계는?",
        ),
    },
    "ja": {
        "key": ("主要入港", "主要入港は、トン数が700以上で3時間以上とどまった入港である。"),
        "flag": ("優待船", "優待船は、旗がblueの船である。"),
        "regular": ("常連船", "常連船は、入港が3件以上の船である。"),
        "size": ("入港規模", "入港規模は、300未満を小型、700未満を中型、それ以上を大型とする。"),
        "point": ("貨物点数", "貨物点数は、grain 1、oil 2、ore 3である。"),
        "asks": (
            "主要入港のトン数の基準を500以上にすると何件ですか?",
            "優待船をgreenとすると何隻ですか?",
            "常連船を入港2件以上とすると何隻ですか?",
            "入港規模別の件数を、中型は800未満として見せて",
            "grainを5として貨物点数の合計は?",
        ),
    },
}


def calls(least: float) -> dict:
    having = {"aggregation": "count", "op": ">=", "value": least}
    return {"table": CALLS, "within": "ever", "subject": SHIPS, "having": having}


def sizes(medium: str) -> dict:
    each = [("small", "300"), ("medium", medium)]
    branches = [{"label": name, "when": of("tonnage", "<", least)} for name, least in each]
    return {"branches": branches, "otherwise": "large"}


def points(grain: float) -> dict:
    each = [{"value": v, "number": n} for v, n in (("grain", grain), ("oil", 2), ("ore", 3))]
    return {"mapped": {"table": CALLS, "column": "cargo", "numbers": each}}


@LANGUAGES
def test_one_of_two_limits_changed_is_not_replaced_by_the_definition(language):
    """Counted by the document's two limits, whatever the person said of one of them."""
    words = OTHERS[language]
    three = of("stay", ">=", "3")
    d = defined(words["key"], kind="condition", condition={"all_of": [SEVEN, three]})
    question = words["asks"][0]
    found, engine = asked(d, question, spec(FIVE, three))
    assert (found.status, shown(found), len(engine.asked)) == ("answered", [(3,)], 2)
    assert "[own_limit]" in told(engine) and "held.hand_written" not in told(engine)
    assert codes(found) == [OTHERWISE]
    # The other limit left out is none the person changed.
    found, engine = asked(d, question, spec(FIVE))
    assert found.status == "not_answerable" and "[own_limit]" not in told(engine)


@LANGUAGES
def test_a_value_a_count_of_rows_a_class_and_a_point_of_the_persons_own(language):
    words = OTHERS[language]
    _, flag, regular, size, point = words["asks"]
    total = {"aggregation": "sum", "table": CALLS, "label": "n"}
    kinds = [
        (
            defined(
                words["flag"], SHIPS, kind="condition", condition=of("flag", "=", "blue", SHIPS)
            ),
            flag,
            spec(of("flag", "=", "green", SHIPS), of_ships=True),
            [(2,)],
        ),
        (
            defined(words["regular"], SHIPS, kind="condition", rows_in=[calls(3)]),
            regular,
            spec(of_ships=True, rows_in=[calls(2)]),
            [(3,)],
        ),
        (
            defined(words["size"], kind="classes", labels=sizes("700")),
            size,
            spec(dimensions=[{"table": CALLS, "label": "size", "labels": sizes("800")}]),
            [("large", 2), ("medium", 4), ("small", 1)],
        ),
        (
            defined(words["point"], kind="figure", figure=points(1)),
            point,
            spec(measures=[{**total, "expression": points(5)}]),
            [(23,)],
        ),
    ]
    for d, question, wrote, counted in kinds:
        found, engine = asked(d, question, wrote)
        assert (found.status, len(engine.asked)) == ("answered", 2), (question, found.message)
        assert shown(found) == counted, question
        assert document_id(d.document_id, d.word) in told(engine), question
        assert "계산하라는 말이면" in told(engine) or d.calculation.held["kind"] != "classes"
        assert ("[own_limit]" in told(engine)) != ("[held.hand_written]" in told(engine)), question
        assert codes(found).count(OTHERWISE) == 1 and DOCUMENTS not in codes(found), question


@LANGUAGES
def test_a_word_told_in_the_conversation_counted_by_another_limit_is_said_so(language):
    word, meaning = LARGE[language]
    held = HeldDefinition(
        id="d0000001",
        term=word,
        words=meaning,
        whole=True,
        table=CALLS,
        kind="condition",
        condition=SEVEN,
    )
    term = TermKnowledge(
        term=word,
        meaning=meaning,
        source="conversation:c1",
        added_by="u",
        added_at=datetime(2026, 7, 1, tzinfo=UTC),
        held=held.model_dump(mode="json"),
    )
    found, engine = asked(None, ASKS[language][0], spec(FIVE), terms=[term])
    assert (shown(found), len(engine.asked)) == ([(5,)], 1)
    assert [(n.code, n.params) for n in found.notes] == [(OTHERWISE, {"term": word})]


@LANGUAGES
def test_an_answer_kept_by_the_persons_own_limit_is_read_again_as_it_was(language):
    first, _ = asked(large(language), ASKS[language][0], spec(FIVE))
    again, _ = asked(large(language), ASKS[language][0], engine=ReplayEngine(first.spec))
    assert (again.status, shown(again), codes(again)) == ("answered", [(5,)], [OTHERWISE])


# A large call beside a heavy one, of 900 or more, a grain call that stays 3 hours or more, and a
# key call.
TWO = {
    "en": (
        "If a large call is one of 500 or more, how many of them are a {}?",
        ("Heavy call", "A heavy call is a call of 900 tonnes or more."),
        ("Long grain call", "A long grain call stays 3 hours or more, with grain."),
    ),
    "ko": (
        "대형 입항을 500 이상으로 보면 그중 {}은 몇 건이야?",
        ("초대형 입항", "초대형 입항은 톤수가 900 이상인 입항이다."),
        ("장기 곡물 입항", "장기 곡물 입항은 grain을 싣고 3시간 이상 머문 입항이다."),
    ),
    "ja": (
        "大型入港を500以上とすると、そのうち{}は何件ですか?",
        ("超大型入港", "超大型入港は、トン数が900以上の入港である。"),
        ("長期穀物入港", "長期穀物入港は、grainを積み3時間以上とどまった入港である。"),
    ),
}


@LANGUAGES
def test_another_word_beside_the_persons_own_limit_is_its_definition_s(language):
    question, heavy, grain = TWO[language]
    word = LARGE[language][0]

    def said(found) -> list[tuple[str, str]]:
        named = [(n.code, n.params.get("term") or n.params.get("word")) for n in found.notes]
        return [each for each in named if each[1]]

    # The definition placed beside it is none of what its writer wrote.
    nine = defined(heavy, kind="condition", condition=of("tonnage", ">=", "900"))
    asks = question.format(heavy[0])
    found, _ = asked([large(language), nine], asks, spec(FIVE, ref(heavy)))
    assert (shown(found), said(found)) == ([(1,)], [(OTHERWISE, word), (DOCUMENTS, heavy[0])])
    # And one written in part is put right, whoever set the limit of the other, asked of both.
    limits = {"all_of": [THREE, of("cargo", "=", "grain")]}
    held = defined(grain, kind="condition", condition=limits)
    found, engine = asked([large(language), held], question.format(grain[0]), spec(FIVE, THREE))
    assert (shown(found), len(engine.asked)) == ([(1,)], 2)
    assert "[held.hand_written]" in told(engine) and "[own_limit]" in told(engine)
    assert {(OTHERWISE, word), ("held.applied_over", grain[0]), (DOCUMENTS, grain[0])} <= {
        *said(found)
    }


@LANGUAGES
def test_two_words_a_spec_counts_by_one_limit_are_asked_of_at_once(language):
    question, (key, words) = TWO[language][0], OTHERS[language]["key"]
    d = defined((key, words), kind="condition", condition={"all_of": [SEVEN, THREE]})
    found, engine = asked([large(language), d], question.format(key), spec(FIVE, THREE))
    assert (shown(found), len(engine.asked)) == ([(3,)], 2)
    assert LARGE[language][1] in told(engine) and words in told(engine)
    assert codes(found) == [OTHERWISE, OTHERWISE]
    # One that its writer was not asked of is no limit of the person's yet.
    first = spec(FIVE, ref((key, words)))
    found, engine = asked([large(language), d], question.format(key), first, spec(FIVE, THREE))
    assert (found.status, len(engine.asked)) == ("not_answerable", 2)
    assert LARGE[language][1] in told(engine) and words not in told(engine)


def test_a_definition_read_as_its_conditions_alone_is_not_said_of_another_limit():
    """No calculation of it is held: a spec by another limit was answered at once, and said to be
    counted by the document's definition."""
    word, meaning = LARGE["en"]
    condition = {"table": CALLS, "column": "tonnage", "op": ">=", "value": "700"}
    d = DocumentDefinition(
        word=word,
        meaning=meaning,
        document_id="guide",
        document_name="guide",
        quotes=[meaning],
        structure={"mapped": True, "table": CALLS, "conditions": [condition]},
        usable=True,
    )
    for question, by, code in (
        (ASKS["en"][0], FIVE, OTHERWISE),
        (ASKS["en"][3], SEVEN, DOCUMENTS),
        (ASKS["en"][3], of("tonnage", ">=", "650"), DOCUMENTS),
    ):
        read = QuerySpec.model_validate(spec(by))
        notes = used_definition_notes(given(d, question), question, read)
        assert [n.code for n in notes] == [code], question
    # One read as no condition, or not read at all, sets none.
    for structure in ({"mapped": True, "table": CALLS, "conditions": []}, None):
        update = {"structure": structure, "read_as_words": True, "usable": structure is not None}
        bare = d.model_copy(update=update)
        read = QuerySpec.model_validate(spec(FIVE))
        notes = used_definition_notes(given(bare, ASKS["en"][0]), ASKS["en"][0], read)
        assert [n.code for n in notes] == [DOCUMENTS]


def test_the_name_of_a_value_is_no_limit_another_value_changes():
    """ "The green or the red ships", each a word the document describes."""
    held = HeldDefinition(
        id="doc:00000001",
        term="Green ship",
        words="A green ship flies the green flag.",
        whole=True,
        table=SHIPS,
        kind="condition",
        condition=of("flag", "=", "green", SHIPS),
    )
    both = QuerySpec.model_validate(spec(of("flag", "in", ["green", "red"], SHIPS), of_ships=True))
    asked_of = "How many ships are green or red?"
    assert own_limits(KNOWN, asked_of, both, {held.id: held}) == {}
    # Of a word that names no value it is another limit.
    other = held.model_copy(update={"term": "Preferred ship"})
    assert [*own_limits(KNOWN, asked_of, both, {held.id: other})] == [held.id]


def test_a_definition_built_on_another_has_no_limit_of_its_own_to_change():
    by = {"table": CALLS, "kind": "condition", "words": "w", "whole": True}
    base = HeldDefinition(id="doc:00000001", term="Large call", condition=SEVEN, **by)
    built = HeldDefinition(
        id="doc:00000002",
        term="Long large call",
        condition={"all_of": [{"definition": base.id}, of("stay", ">=", "3")]},
        **by,
    )
    read = QuerySpec.model_validate(spec(of("stay", ">=", "2")))
    held = {d.id: d for d in (base, built)}
    assert own_limits(KNOWN, "Long large calls, of 2 hours or more?", read, held) == {}


def held_as(term: str = "Key call", **form) -> HeldDefinition:
    given_ = {"id": "doc:00000001", "term": term, "words": "w", "whole": True, "table": CALLS}
    return HeldDefinition.model_validate({**given_, "kind": "condition", **form})


def is_own(d: HeldDefinition, question: str, read: dict) -> bool:
    found = own_limits(KNOWN, question, QuerySpec.model_validate(read), {d.id: d})
    assert set(found) <= {d.id}
    return bool(found)


KEY = held_as(condition={"all_of": [SEVEN, THREE]})


def computed(op: str, number: float | None = None) -> dict:
    """The tonnage and the stay of a call, one worked out by the other, or by a number."""
    side = {"column": {"table": CALLS, "column": "stay"}} if number is None else {"number": number}
    left = {"column": {"table": CALLS, "column": "tonnage"}}
    return {"op": op, "left": left, "right": side}


def averaged(expression: dict) -> dict:
    each = {"aggregation": "avg", "table": CALLS, "expression": expression, "label": "n"}
    return {"measures": [each]}


@pytest.mark.parametrize(
    ("question", "read", "own"),
    [
        ("A key call of 500 or more?", spec(FIVE, THREE), True),
        ("A key call of 500 or more and 2 hours or more?", spec(FIVE, of("stay", ">=", "2")), True),
        # The other limit changed too, by a number no one said, and by another comparison.
        ("A key call of 500 or more?", spec(FIVE, of("stay", ">=", "2")), False),
        ("A key call of 500 or more?", spec(FIVE, of("stay", ">", "3")), False),
        # What else is counted is none of the word's: a value no one said, of another column.
        ("A key call of 500 or more?", spec(FIVE, THREE, of("pier", "=", "west")), True),
        # A figure of the word's columns has no limit, and one by a number no one said has.
        ("A key call of 500 or more?", spec(FIVE, THREE, **averaged(computed("/"))), True),
        ("A key call of 500 or more?", spec(FIVE, THREE, **averaged(computed("*", 0.7))), False),
        # The definition itself, its limits written as one, each number of it said.
        ("Key calls: 700 or more, 3 or more?", spec(THREE, SEVEN), False),
        ("Key calls: 700 or more, 3 or more?", spec({"all_of": [THREE, SEVEN]}), False),
        ("Tonnes an hour of the key calls?", spec(**averaged(computed("/"))), False),
    ],
)
def test_each_limit_other_than_the_definition_s_is_one_the_person_said(question, read, own):
    assert is_own(KEY, question, read) is own


def test_a_definition_written_otherwise_is_no_limit_of_the_persons():
    """Said "3 to 7 hours", its writer wrote the document's own as one condition."""
    band = held_as("Usual stay", condition={"all_of": [THREE, of("stay", "<=", "7")]})
    question = "How many usual stays, of 3 to 7 hours?"
    assert not is_own(band, question, spec(of("stay", "between", ["3", "7"])))
    assert is_own(band, "A usual stay of 2 to 7?", spec(of("stay", "between", ["2", "7"])))
    flag = held_as("Preferred ship", table=SHIPS, condition=of("flag", "=", "blue", SHIPS))
    question = "Preferred ships that fly the blue flag?"
    assert not is_own(flag, question, spec(of("flag", "in", ["blue"], SHIPS), of_ships=True))
    # A comparison other than the definition's, by its own number, is another limit.
    large_ = held_as("Large call", condition=SEVEN)
    assert is_own(large_, "Large calls as those above 700?", spec(SEVEN | {"op": ">"}))
    # How a column is reached is none of what is compared.
    routed = of("flag", "=", "blue", SHIPS) | {"via": ["harbour.calls.ship_id"]}
    flown = held_as("Preferred call", condition=routed)
    question = "Preferred calls, of the blue flag?"
    assert not is_own(flown, question, spec(of("flag", "=", "blue", SHIPS)))
    assert not is_own(flown, question, spec(of("flag", "!=", "blue", SHIPS)))


def test_a_limit_is_the_persons_where_they_said_all_of_it():
    large_ = held_as("Large call", condition=SEVEN)
    flag = held_as("Preferred ship", table=SHIPS, condition=of("flag", "=", "blue", SHIPS))
    ends = of("tonnage", "between", ["500", "999"])
    assert is_own(large_, "Large calls as those of 500 to 999?", spec(ends))
    assert not is_own(large_, "Large calls as those of 500 or more?", spec(ends))
    either = spec(of("flag", "in", ["green", "red"], SHIPS), of_ships=True)
    assert is_own(flag, "Preferred ships as the green and the red?", either)
    assert not is_own(flag, "Preferred ships as the green ones?", either)

    def by_cargo(cargo: str, number: float) -> dict:
        branch = {"when": of("cargo", "=", cargo), "then": {"number": number}}
        return {"case": {"branches": [branch], "otherwise": {"number": 0}}}

    point = held_as("Cargo point", kind="figure", figure=by_cargo("grain", 1))
    question = "The average cargo point, with 5 for oil?"
    assert is_own(point, question, spec(**averaged(by_cargo("oil", 5))))
    assert not is_own(point, question, spec(**averaged(by_cargo("ore", 5))))
    assert not is_own(point, question, spec(**averaged(by_cargo("oil", 4))))
    # The cargo is the definition's own, whatever the question says of it.
    assert is_own(point, "The average cargo point, by 5?", spec(**averaged(by_cargo("grain", 5))))


def test_what_is_kept_of_a_definition_is_no_limit_however_it_is_written():
    """Beside the one changed: a value in a list, and how many calls a ship has."""
    question = "Key calls as those of 500 or more?"
    grain = held_as(condition={"all_of": [SEVEN, of("cargo", "=", "grain")]})
    assert is_own(grain, question, spec(FIVE, of("cargo", "in", ["grain"])))
    busy = held_as("Key ship", table=SHIPS, rows_in=[calls(3) | {"filters": [SEVEN]}])
    for least, own in ((3, True), (2, False)):
        read = spec(of_ships=True, rows_in=[calls(least) | {"filters": [FIVE]}])
        assert is_own(busy, question, read) is own


@pytest.mark.parametrize(
    ("question", "value"),
    [
        ("A large call, by 5백 or more?", "500"),
        ("大型入港を5百以上とすると?", "500"),
        ("대형 입항을 5백 이상으로 보면?", "500"),
    ],
)
def test_a_number_is_the_persons_however_they_write_it(question, value):
    assert is_own(held_as(condition=SEVEN), question, spec(of("tonnage", ">=", value)))


@pytest.mark.parametrize("said_as", ["over 25%", "25% 초과", "25%超"])
def test_a_limit_said_as_a_percentage_is_the_share_it_is(said_as):
    share = {"expression": computed("/"), "op": ">", "value": 0.3}
    d = held_as("Heavy call", condition={"compared": share})
    question = f"Heavy call: {said_as}?"
    assert is_own(d, question, spec({"compared": share | {"value": 0.25}}))
    assert not is_own(d, question, spec({"compared": share | {"value": 0.2}}))


@pytest.mark.parametrize("said_as", ["at 20% off", "20% 할인하면", "20%割引なら"])
def test_what_a_percentage_leaves_is_what_the_person_said(said_as):
    net = held_as("Net tonnage", kind="figure", figure=computed("*", 0.9))
    question = f"Net tonnage {said_as}?"
    assert is_own(net, question, spec(**averaged(computed("*", 0.8))))
    assert not is_own(net, question, spec(**averaged(computed("*", 0.7))))


def test_only_a_definition_of_each_row_held_whole_has_a_limit_to_change():
    question, read = "A key call of 500 or more?", spec(FIVE, THREE)
    assert not is_own(KEY.model_copy(update={"whole": False}), question, read)
    # A figure over many rows: whose limit it is of is not told.
    figure = {"aggregation": "count", "table": CALLS, "label": "k", "filters": [SEVEN, THREE]}
    many = held_as(kind="measures", measures=[figure])
    assert not is_own(many, question, read)
    # What the calls of each ship come to is another thing by another column of them.
    total = {"aggregation": "sum", "column": "tonnage", "op": ">=", "value": 900}
    heavy = held_as("Heavy ship", table=SHIPS, rows_in=[calls(3) | {"having": total}])
    question = "A heavy ship: 500 or more?"
    changed = spec(of_ships=True, rows_in=[calls(3) | {"having": total | {"value": 500}}])
    assert is_own(heavy, question, changed)
    assert not is_own(heavy, question, spec(of_ships=True, rows_in=[calls(500)]))
    # With the calls of a ship changed, its flag alone is not the definition, nor the rest of it.
    blue = of("flag", "=", "blue", SHIPS)
    both = held_as("Regular ship", table=SHIPS, condition=blue, rows_in=[calls(3)])
    for flag in (blue, blue | {"op": "!="}):
        question = "A regular ship by 2 calls or more, blue or not?"
        assert is_own(both, question, spec(flag, of_ships=True, rows_in=[calls(2)]))


def test_what_is_said_of_a_word_counted_otherwise_is_said_once():
    other = note(OTHERWISE, term="a")
    of_a, of_b = (
        [
            note(DOCUMENTS, word=w, document="d", definition="x"),
            note("figure.document_example_apart", word=w, by_rule="7", written="8"),
            note("told.number_unheld", term=w, number="7", words="x"),
            note("told.value_unheld", term=w, value="v", words="x"),
            note("told.column_unread", term=w, column="c"),
        ]
        for w in ("a", "b")
    )
    kept = [other, of_a[-1], *of_b]
    assert said_once([*of_a, *of_b], [other]) == ([of_a[-1], *of_b], [other])
    assert said_once([other, *of_a, *of_b], []) == (kept, [])
    assert said_once(of_b, of_a) == (of_b, of_a)
    assert said_once([other], [*of_a, *of_b]) == ([other], [of_a[-1], *of_b])
