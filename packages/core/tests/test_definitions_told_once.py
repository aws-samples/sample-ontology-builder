"""What a document says a word of the question means where no column and no formula binds it: the
writer says that it read it, by any of its names. One that is no figure ("an exhibition hall is
where visitors come in") is told of once, and what is written then stands: the gate threw away the
answers of questions that only named one hall (2026-12-28; definition_choice.uncomputed_formulas,
answer._what_it_asks). A figure in words, or a class whose limit the spec does not hold, is
refused after that as before."""

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from core.documents.model import ExampleApart
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    for_questions,
    formulas,
    together,
)
from core.knowledge.model import Concept, KnowledgeSnapshot, TextForm
from core.query.answer import Answer, answer
from core.query.definition_choice import (
    _FORMULA_REPAIR,
    _MEANT,
    formula_repair,
    uncomputed_formulas,
)
from core.query.document_held import document_id
from core.query.engines import ReplayEngine
from core.query.held import HeldDefinition
from core.query.spec import QuerySpec

sys.path.append(str(Path(__file__).parent))
from test_query import told
from test_query_semantics import column, on_duck, snapshot, table

FEEDINGS = "aqua.feedings"
HALLS = ["E1", "W1", "T1"]
AQUARIUM = snapshot(
    [
        table(
            FEEDINGS,
            [
                column("feeding_id", "string", "identifier"),
                column("hall", "string", "code", values=HALLS),
                column("litres", "bigint", "measure"),
                column("grams", "bigint", "measure"),
                column("fed_on", "date", "time"),
            ],
            key_columns=["feeding_id"],
            key_verified=True,
        )
    ]
)
ROWS: dict[str, list[tuple]] = {
    FEEDINGS: [
        ("f1", HALLS[0], 900, 40, date(2026, 11, 2)),
        ("f2", HALLS[0], 300, 10, date(2026, 11, 3)),
        ("f3", HALLS[1], 700, 20, date(2026, 11, 4)),
        ("f4", HALLS[2], 200, 30, date(2026, 11, 5)),
    ]
}


def _written(word: str, meaning: str, kind: str = "definition", **more: Any) -> DocumentDefinition:
    """What the guide of the aquarium says of a word: its name in English and in Japanese too."""
    names = {
        language: TextForm(label=label, origin="generated", basis="")
        for language, label in zip(("en", "ja"), more.pop("names", ()), strict=False)
    }
    return DocumentDefinition(
        word=word,
        meaning=meaning,
        kind=kind,  # type: ignore[arg-type]
        document_id=more.pop("document", "guide"),
        document_name="안내서",
        i18n=names,
        **more,
    )


HALL = _written(
    "전시장",
    "전시장은 관람객이 들어와 수조를 보는 곳이다.",
    names=("exhibition hall", "展示場"),
)
FED = _written(
    "평균 급여량",
    "평균 급여량은 먹이를 준 날마다 준 양을 더해 그 날 수로 나눈 값이다.",
    "metric",
    names=("average ration", "平均給餌量"),
)
LARGE = _written(
    "대형 수조", "대형 수조는 물이 500리터 넘게 드는 수조다.", names=("large tank", "大型水槽")
)
WELL_FED = _written(
    "우수 사육장",
    "우수 사육장은 평균 급여량이 가장 많은 곳이다.",
    names=("model hall", "優良飼育場"),
)
IN_THREE = ["ko", "en", "ja"]
# The feedings of one hall, by its name.
ONE_HALL = [
    "E1 전시장에서 먹이를 준 것은 몇 번이야?",
    "How many feedings were there in exhibition hall E1?",
    "E1の展示場での給餌は何回ありましたか?",
]


def _held(*definitions: DocumentDefinition, **more: Any) -> KnowledgeSnapshot:
    shot = AQUARIUM.model_copy(update=more)
    shot._document_definitions = for_questions(shot, [formulas(shot, d) for d in definitions])
    return shot


def _spec(*used: str, filters: list | None = None, **more: Any) -> dict:
    east = {"table": FEEDINGS, "column": "hall", "op": "=", "value": HALLS[0]}
    return {
        "answerable": True,
        "measures": [{"aggregation": "count", "table": FEEDINGS, "label": "feedings"}],
        "filters": [east] if filters is None else filters,
        "used_terms": list(used),
    } | more


def _misnamed(*used: str) -> dict:
    """A reading that says it read the words and is sent back by the compiler: of a column the
    table does not have."""
    return _spec(*used, filters=[{"table": FEEDINGS, "column": "tank", "op": "=", "value": "E1"}])


def _asked(
    question: str, shot: KnowledgeSnapshot, *specs: dict, engine: Any = None
) -> tuple[Answer, list[str]]:
    """The answer to `question` by a writer that writes each spec in turn (the last again after),
    and what it was told before each reading."""
    calls: list[dict] = []

    class Turns:
        def converse(self, **request):
            calls.append(request)
            written = specs[min(len(calls), len(specs)) - 1]
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5},
            }

    found = answer(
        question,
        shot,
        client=Turns(),
        model_id="m",
        run_sql=on_duck(shot, ROWS),
        today=date(2026, 12, 6),
        engine=engine,
    )
    return found, [told(call) for call in calls]


def _codes(found: Answer) -> list[str]:
    return [n.code for n in found.notes]


def _counted_by(found: Answer) -> list[str]:
    """The words the answer says it was counted by the document's definition of."""
    return [n.params["word"] for n in found.notes if n.code == "figure.document_definition_used"]


def _refused(found: Answer) -> list[str]:
    return [f.code for f in found.fallthrough]


@pytest.mark.parametrize("question", ONE_HALL, ids=IN_THREE)
def test_a_word_that_is_no_figure_is_told_of_once_and_what_is_written_then_stands(question):
    """The question names one hall, and the spec counts it: that the guide says what a hall is
    changes nothing. It was refused, its writer told that it did not compute the word."""
    shot = _held(HALL)
    for again in (_spec(), _spec("전시장")):
        found, given = _asked(question, shot, _spec(), again)
        assert (found.rows, len(given), _refused(found)) == ([["2"]], 2, []), found.message
        assert HALL.meaning in given[1] and _MEANT.split("\n")[0] in given[1]
        assert _FORMULA_REPAIR.split("\n")[0] not in given[1]
        # Nothing was left uncomputed, and an answer written the same again is not said to be
        # one read again.
        assert "sent_back.formula_uncomputed" not in _codes(found)
        assert ("answer.retried_sent_back" in _codes(found)) == (again != _spec())
        # Nor is one that does not say so said to be counted by the guide's definition.
        assert _counted_by(found) == again["used_terms"]
    # One that says so is not told at all, and one kept from before is answered as it is.
    for spec, engine in (
        (_spec("전시장"), None),
        (_spec(), ReplayEngine(QuerySpec.model_validate(_spec()))),
    ):
        found, given = _asked(question, shot, spec, engine=engine)
        assert found.rows == [["2"]] and len(given) == (0 if engine else 1)
        assert _counted_by(found) == ([] if engine else ["전시장"])


@pytest.mark.parametrize("question", ONE_HALL, ids=IN_THREE)
def test_it_is_told_whichever_reading_leaves_it_unsaid(question):
    """A reading sent back for something else was told nothing of a definition, and the next was
    refused for it with no reading left to say so."""
    found, given = _asked(question, _held(HALL), _misnamed("전시장"), _spec())
    assert (found.rows, len(given), _refused(found)) == ([["2"]], 3, []), found.message
    assert HALL.meaning not in given[1] and _MEANT.split("\n")[0] in given[2]


PATH = _written(
    "관람로", "관람로는 전시장과 전시장을 잇는 길이다.", names=("visitor path", "観覧路")
)
WALKS = [
    ("관람로에서 먹이를 준 것은 몇 번이야?", "관람로와 전시장에서 먹이를 준 것은 몇 번이야?"),
    (
        "How many feedings were there on the visitor path?",
        "How many feedings were there on the visitor path and in the exhibition hall?",
    ),
    ("観覧路での給餌は何回?", "観覧路と展示場での給餌は何回?"),
]


@pytest.mark.parametrize(("walk", "both"), WALKS, ids=IN_THREE)
def test_an_answer_says_it_was_counted_by_the_definitions_it_reads_alone(walk, both):
    """One left unread is not what the answer was counted by, and neither is one that only its
    words name: the answer said that both were. One read is read with what its words name."""
    shot = _held(HALL, PATH)
    for question, used, counted_by in (
        (walk, [], []),
        (walk, ["관람로"], ["관람로", "전시장"]),
        (both, ["관람로"], ["관람로", "전시장"]),
        (both, ["전시장"], ["전시장"]),
        (both, ["전시장", "관람로"], ["관람로", "전시장"]),
    ):
        found, _ = _asked(question, shot, _spec(*used))
        assert (found.rows, sorted(_counted_by(found))) == ([["2"]], counted_by), found.message


@pytest.mark.parametrize("question", ONE_HALL, ids=IN_THREE)
def test_what_a_document_works_out_otherwise_is_told_of_what_the_answer_reads_alone(question):
    """The guide counts halls one way by its rule and another in its own case. An answer that was
    counted by none of it says nothing of that, and neither does a question left unanswered."""
    two = ExampleApart(by_rule="12", written="10")
    shot = _held(HALL.model_copy(update={"example_apart": two}))
    told = {"word": HALL.word, "by_rule": "12", "written": "10"}
    for spec, rows, said in (
        (_spec(), [["2"]], []),
        (_spec("전시장"), [["2"]], [told]),
        ({"answerable": False, "reason": "-"}, [], []),
    ):
        found, _ = _asked(question, shot, spec)
        assert found.rows == rows, found.message
        apart = [n.params for n in found.notes if n.code == "figure.document_example_apart"]
        assert apart == said


# One concept's names: the guide's word is one, and the question says the other.
ONE_CONCEPT = Concept(
    name="hall",
    label="전시장",
    synonyms=["전시관", "exhibition hall", "gallery", "展示場", "展示館"],
)
KEEPING = _written("사육", "사육은 동물에게 먹이를 주며 돌보는 일이다.", names=("keep", "飼育"))


@pytest.mark.parametrize(
    ("question", "itself"),
    [
        (
            "E1 전시관에서 먹이를 준 것은 몇 번이야?",
            "E1 전시관을 전시장으로 보면 먹이는 몇 번 줬어?",
        ),
        (
            "How many feedings were there in gallery E1?",
            "Taking gallery E1 as an exhibition hall, how many feedings were there?",
        ),
        ("E1の展示館での給餌は何回?", "E1の展示館を展示場とみて、給餌は何回?"),
    ],
    ids=IN_THREE,
)
def test_another_name_of_its_concept_is_not_the_word_of_a_thing(question, itself):
    """The project calls a gallery and a hall one, and the guide says what a hall is: a question
    that names one gallery says nothing of it."""
    shot = _held(HALL, concepts=[ONE_CONCEPT])
    found, given = _asked(question, shot, _spec())
    assert (found.rows, len(given), _refused(found)) == ([["2"]], 1, []), found.message
    assert _counted_by(found) == []
    found, given = _asked(itself, shot, _spec())
    assert (found.rows, len(given)) == ([["2"]], 2) and HALL.meaning in given[1]


@pytest.mark.parametrize(
    ("question", "itself"),
    [
        ("E1에서 사육사가 먹이를 준 것은 몇 번이야?", "E1에서 사육 중에 먹이를 준 것은 몇 번이야?"),
        ("How often did the keepers feed in E1?", "How often did we feed the ones we keep in E1?"),
        ("E1で飼育員が給餌したのは何回?", "E1での飼育で給餌したのは何回?"),
        ("How many well-keep feedings had E1?", "How many feedings had E1, to keep them well?"),
        ("How many keep-well feedings had E1?", "How many feedings had E1 for its keep - in all?"),
    ],
    ids=[*IN_THREE, "after a hyphen", "before one"],
)
def test_a_longer_word_is_not_the_word_of_a_thing(question, itself):
    """The one who keeps them is another word than to keep, in a language that writes no space
    between words too, and so is one a hyphen makes of it."""
    found, given = _asked(question, _held(KEEPING), _spec())
    assert (found.rows, len(given), _refused(found)) == ([["2"]], 1, []), found.message
    found, given = _asked(itself, _held(KEEPING), _spec())
    assert (found.rows, len(given)) == ([["2"]], 2) and KEEPING.meaning in given[1]


@pytest.mark.parametrize(
    "question",
    ["E1의 EZ에서 먹이를 준 것은?", "How many feedings had the EZ of E1?", "E1のEZでの給餌は何回?"],
    ids=IN_THREE,
)
def test_a_thing_is_said_by_the_short_form_of_its_word(question):
    zone = _written("전시 구역(EZ)", "전시 구역은 관람객이 들어와 수조를 보는 곳이다.")
    found, given = _asked(question, _held(zone), _spec())
    assert (found.rows, len(given)) == ([["2"]], 2) and zone.meaning in given[1]


@pytest.mark.parametrize(
    "asks",
    [
        ("E1의 평균 먹이양은?", "E1의 수조별 평균 급여량은?"),
        ("What is the average feed of E1?", "What is the average ration by tank of E1?"),
        ("E1の平均餌量は?", "E1の水槽別平均給餌量は?"),
    ],
    ids=IN_THREE,
)
def test_a_figure_is_held_by_another_name_and_within_a_longer_word(asks):
    """A figure is said by any name of its concept, and with what it is of written onto it."""
    others = ["먹이양", "ration", "feed", "平均給餌量", "平均餌量"]
    concept = Concept(name="ration", label="급여량", synonyms=others)
    for question in asks:
        found, given = _asked(question, _held(FED, concepts=[concept]), _spec())
        assert (found.rows, len(given)) == ([], 2), question
        assert _refused(found) == ["gate.definition.formula"] and FED.meaning in given[1]


FIGURES = [
    ("E1의 평균 급여량은?", "E1의 우수 사육장은?", "E1 대형 수조의 급여는 몇 번이야?"),
    (
        "What is the average ration of E1?",
        "Which is the model hall of E1?",
        "How many feedings did a large tank of E1 get?",
    ),
    ("E1の平均給餌量は?", "E1の優良飼育場は?", "E1の大型水槽の給餌は何回?"),
]


@pytest.mark.parametrize(("ration", "model", "large"), FIGURES, ids=IN_THREE)
def test_a_figure_or_a_limit_left_out_is_refused_once_told(ration, model, large):
    """Told of it, and as it is told: also where a reading before was sent back for something
    else. A class of a figure is one of its number, and so is one its own words give a limit."""
    shot = _held(FED, LARGE, WELL_FED)
    for question, definition in ((ration, FED), (model, WELL_FED), (large, LARGE)):
        for before in ([], [_misnamed(definition.word)]):
            found, given = _asked(question, shot, *before, _spec())
            assert (found.rows, len(given)) == ([], 2 + len(before)), question
            assert _refused(found) == ["gate.definition.formula"]
            assert definition.meaning in given[-1]
            assert _FORMULA_REPAIR.split("\n")[0] in given[-1]
            assert _MEANT.split("\n")[0] not in given[-1]
            found, given = _asked(question, shot, *before, _spec(), _spec(definition.word))
            assert (found.rows, len(given)) == ([["2"]], 2 + len(before)), found.message
            assert "sent_back.formula_uncomputed" in _codes(found)


# A place and a figure whose words write no number, each read onto the catalog: the rows of the one
# and the calculation of the other are the code's to hold a spec to.
SHADED = _written(
    "그늘 전시장", "그늘 전시장은 지붕이 있는 곳이다.", names=("shaded hall", "日陰の展示場")
)
PER_FEED = _written(
    "한 끼 양", "한 끼 양은 준 물을 먹이를 준 횟수로 나눈 것이다.", names=("meal size", "一食の量")
)
OF_SHADED = {
    "kind": "condition",
    "condition": {"table": FEEDINGS, "column": "hall", "op": "in", "value": ["E1", "T1"]},
}
OF_PER_FEED = {
    "kind": "measures",
    "measures": [
        {"label": "litres", "aggregation": "sum", "table": FEEDINGS, "column": "litres"},
        {"label": "feedings", "aggregation": "count", "table": FEEDINGS},
        {"label": "meal", "derive": {"op": "ratio", "of": 0, "other": 1}},
    ],
}
READ = [
    ("그늘 전시장의 급여는 몇 번이야?", "가려진 곳의 급여는 몇 번이야?", "한 끼 양은?"),
    ("How often did a shaded hall feed?", "How often did a covered place feed?", "The meal size?"),
    ("日陰の展示場の給餌は何回?", "屋根付き場所の給餌は何回?", "一食の量は?"),
]


def _read(d: DocumentDefinition, form: dict) -> DocumentDefinition:
    whole = {"table": FEEDINGS, "whole": True, "term": d.word, "words": d.meaning, **form}
    held = HeldDefinition.model_validate({"id": document_id(d.document_id, d.word), **whole})
    calculation = ReadCalculation(held=held.model_dump(mode="json"))
    return d.model_copy(update={"calculation": calculation})


@pytest.mark.parametrize(("shaded", "covered", "meal"), READ, ids=IN_THREE)
def test_what_the_code_holds_the_calculation_of_is_refused_once_told(shaded, covered, meal):
    """A class whose rows are read of its words, and a figure read of them though nothing says it is
    one: a spec that leaves either out answered another question. The class stands untold only
    where the question says another name of its concept."""
    names = ["shaded hall", "日陰の展示場", "가려진 곳", "covered place", "屋根付き場所"]
    concept = Concept(name="shaded", label="그늘 전시장", synonyms=names)
    shot = _held(_read(SHADED, OF_SHADED), _read(PER_FEED, OF_PER_FEED), concepts=[concept])
    for question, d in ((shaded, SHADED), (meal, PER_FEED)):
        found, given = _asked(question, shot, _spec(filters=[]))
        assert (found.rows, len(given), _refused(found)) == ([], 2, ["gate.definition.formula"])
        assert d.meaning in given[1] and _FORMULA_REPAIR.split("\n")[0] in given[1]
    found, given = _asked(covered, shot, _spec(filters=[]))
    assert (found.rows, len(given)) == ([["4"]], 1), found.message


def test_only_what_its_writer_was_told_of_stands():
    """A definition unsaid for the first time by the reading after was never told of."""
    keeper = _written("사육사", "사육사는 수조를 돌보고 먹이를 주는 사람이다.")
    question = "E1 전시장에서 사육사가 먹이를 준 것은 몇 번이야?"
    shot = _held(HALL, keeper)
    found, given = _asked(question, shot, _spec("사육사"), _spec("전시장"))
    assert HALL.meaning in given[1] and keeper.meaning not in given[1]
    assert (found.rows, _refused(found)) == ([], ["gate.definition.formula"])
    found, given = _asked(question, shot, _spec())
    assert (found.rows, len(given)) == ([["2"]], 2)
    assert HALL.meaning in given[1] and keeper.meaning in given[1]


@pytest.mark.parametrize(("ration", "model", "large"), FIGURES, ids=IN_THREE)
def test_a_spec_says_it_read_a_definition_by_any_of_its_names(ration, model, large):
    """The word of its document, its name in another language of the project, another name the
    document gives it, or the word beside its short form."""
    del model, large
    named = FED.model_copy(update={"word": "평균 급여량(ARV)"})
    named._names = ["하루 급여"]

    def unsaid(*used: str) -> bool:
        return bool(
            uncomputed_formulas(_held(named), ration, QuerySpec.model_validate(_spec(*used)))
        )

    for used in (
        "평균 급여량(ARV)",
        "평균 급여량",
        "average ration",
        "Average ration (ARV)",
        "平均給餌量",
        "하루 급여",
        "ARV",
    ):
        assert not unsaid(used), used
    # Another figure, or a word with more to it, is another name.
    for used in ("급여량", "최대 급여량", "median ration", "하루 급여 비율", ""):
        assert unsaid(used), used
    assert unsaid()


def test_a_name_of_any_statement_a_definition_is_made_of_says_it():
    """What one passage says of the words of one concept is one definition, called by the first
    of them: a spec that lists another of them read it."""
    cited = {"citations": ["document:guide#analysis-1/segment-2"], "document": "guide"}
    hall = _written("전시장", "전시장은 관람객이 들어와 수조를 보는 곳이다.", **cited)
    room = _written("전시실", "전시실은 벽면 수조만 있는 작은 곳이다.", names=("gallery",), **cited)
    shot = _held(hall)
    shot._document_definitions = [together([formulas(shot, hall), formulas(shot, room)])]
    question = "E1 전시장에서 먹이를 준 것은?"
    for used, unsaid in (
        ("전시실", False),
        ("gallery", False),
        ("전시장", False),
        ("수조실", True),
    ):
        spec = QuerySpec.model_validate(_spec(used))
        assert bool(uncomputed_formulas(shot, question, spec)) == unsaid, used


def test_a_figure_among_the_statements_of_a_word_is_one():
    """The first says what the place is, and the next how a number is made of it."""
    cited = {"citations": ["document:guide#analysis-1/segment-2"]}
    hall = _written("전시장", "전시장은 관람객이 들어와 수조를 보는 곳이다.", **cited)
    level = _written("전시장", "전시장은 하루 관람객 수의 평균으로 나눈다.", "metric", **cited)
    question = "E1 전시장에서 먹이를 준 것은?"
    for statements, once in (([hall], True), ([hall, level], False)):
        shot = _held(hall)
        shot._document_definitions = [together([formulas(shot, d) for d in statements])]
        found = uncomputed_formulas(shot, question, QuerySpec.model_validate(_spec()))
        assert [u.once for u in found] == [once]


def test_the_rules_of_a_document_are_read_by_any_of_its_names():
    """Rules asked by the name of their document, as a formula in words is."""
    read = {"rules": 1, "read_as_words": True}
    rules = _written("급여 규칙", "hall이 E1인 급여만 센다.", names=("feeding rules",), **read)
    question = "급여 규칙으로 세면 몇 번이야?"
    for used, unsaid in (("feeding rules", False), ("급여 규칙(FR)", False), ("규칙", True)):
        spec = QuerySpec.model_validate(_spec(used))
        assert bool(uncomputed_formulas(_held(rules), question, spec)) == unsaid, used


def test_what_is_told_of_a_figure_and_of_a_thing_together():
    """Each in its own words: of the one that it was not computed, of the other what it is."""
    shot = _held(FED, HALL)
    question = "E1 전시장의 평균 급여량은?"
    found = uncomputed_formulas(shot, question, QuerySpec.model_validate(_spec()))
    assert {u.definition.word: u.once for u in found} == {"평균 급여량": False, "전시장": True}
    said = formula_repair(found)
    figure, thing = said.split(_MEANT.split("\n")[0])
    assert FED.meaning in figure and HALL.meaning not in figure
    assert HALL.meaning in thing and FED.meaning not in thing
    assert "(used_terms)" in figure and "answerable=false" not in thing
