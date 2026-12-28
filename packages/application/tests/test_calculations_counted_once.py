"""A document's calculations read without what it says of rows written twice, where code holds that
of whatever counts the rows (application/documents/calculation_readings.py): what each is told, that
it is kept with what it counts on, and that nothing changes for one that no such rule is of."""

import sys
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from application.documents.calculation_readings import CalculationReader
from application.documents.statement_repeats import repeats_key
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.rows_alike import RowsAlike
from core.query.document_repeats import DocumentRepeats, Repeats
from core.query.repeated_rows import Upheld
from core.query.spec import OneRow

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import (
    NOW,
    definition,
    module,
    published,
    reader,
    registered,
    ruled,
    summed,
)
from test_open_questions import Model, asking
from test_query_semantics import column, join, snapshot, table

__all__ = ["reader"]

MOVES, STOPS = "dw.moves", "dw.stops"
KNOWN = snapshot(
    [
        table(
            MOVES,
            [
                column("move_id", "bigint", "identifier"),
                column("note_no", "string", "identifier"),
                column("distance", "double", "measure"),
            ],
            key_columns=["move_id"],
            key_verified=True,
        ),
        table(
            STOPS,
            [
                column("stop_id", "bigint", "identifier"),
                column("move_id", "bigint", "identifier"),
                column("distance", "double", "measure"),
            ],
            key_columns=["stop_id"],
            key_verified=True,
        ),
        table("dw.yards", [column("distance", "double", "measure")]),
    ],
    [join(STOPS, MOVES, ("move_id", "move_id"))],
)
ALIKE = RowsAlike(things=3, rows=6, same=3, alike=["distance"])
SAME = OneRow(table=MOVES, each=["note_no"])
# A word, what is said of rows written twice, and another rule.
SAID = {
    "en": ("Reach", "Two moves of one note are one move.",
           "A move called off reaches nothing."),
    "ko": ("도달 거리", "전표가 같은 이동 두 건은 한 번의 이동이다.",
           "취소한 이동은 도달하지 않은 것이다."),
    "ja": ("到達距離", "伝票が同じ移動が二件あれば一回の移動とみなす。",
           "取り消した移動は到達していない。"),
}  # fmt: skip


def measured(
    reader: CalculationReader, document: str, quote: str, data: RowsAlike | None = ALIKE, at="r0"
) -> str:
    """What the statement `at` of a document says of the moves, read and measured: its id."""
    said = Repeats(statements=[at], quote=quote, row=SAME, data=data)
    kept = DocumentRepeats(
        project_id="p",
        document_id=document,
        analysis_version=1,
        model="synthetic",
        created_at=NOW,
        kept=[said],
    )
    reader.files.put_json(repeats_key("p", document, 1), kept.model_dump_json())
    return Upheld(document_id=document, document="Guide.pdf", repeats=said).id


@pytest.fixture
def asked(monkeypatch) -> list[dict[str, Any]]:
    """What each reading was given beside its rules; what it was read to is the moves added up."""
    given: list[dict[str, Any]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **more: Any) -> Any:
        given.append({"rules": [r.says for r in rules], **more})
        return of_table(d, MOVES, asked=[*range(1, len(rules) + 1)])

    monkeypatch.setattr(module.dc, "read", read)
    return given


def of_table(d: DocumentDefinition, name: str, **more: Any) -> ReadCalculation:
    read = summed(d, **more)
    assert read.held is not None
    [figure] = read.held["measures"]
    held = {**read.held, "table": name, "measures": [{**figure, "table": name}]}
    return read.model_copy(update={"held": held})


def calculation(reader: CalculationReader, *stated: DocumentDefinition) -> ReadCalculation:
    [first, *others] = [
        d.model_copy(update={"candidate_id": f"c{n}"}) for n, d in enumerate(stated)
    ]
    [found] = reader(KNOWN, [first], registered([first, *others]))
    assert found.calculation is not None and found.calculation.held is not None
    return found.calculation


@pytest.mark.parametrize("language", list(SAID))
def test_a_definition_is_read_without_the_rule_code_holds_and_counts_on_it(
    reader, asked, language: str
):
    word, twice, off = SAID[language]
    ruled(reader, "guide", {twice: word, off: word})
    # Its rows not measured yet: every rule is its to answer, as before.
    before = calculation(reader, definition(word))
    assert asked == [{"rules": [twice, off]}] and before.leans_on == []
    assert [r.says for r in before.not_in_it] == [twice, off]
    asked.clear()
    # Then code holds the one, and the definition, read again, is told so of it.
    once = measured(reader, "guide", twice)
    now = calculation(reader, definition(word))
    assert asked == [{"rules": [twice, off], "kept": module.dc.KeptByCode([twice], [])}]
    assert now.leans_on == [once] and now.taken_from == []
    # Nothing is left to whoever asks of what is held, and who is given its sentence alone is
    # told of it as part of what the word counts.
    assert [r.says for r in now.not_in_it] == [off]
    assert [r.says for r in now.in_it] == [twice] and before.in_it == []
    assert now.given != before.given
    # Read once: what was kept of it is as good.
    asked.clear()
    assert calculation(reader, definition(word)) == now and asked == []


@pytest.mark.parametrize("language", list(SAID))
def test_what_its_own_words_say_of_them_is_told_by_its_clause(reader, asked, language: str):
    word, twice, off = SAID[language]
    ruled(reader, "guide", {off: word, twice: "Pace"})
    clause = twice.strip(".。")
    once = measured(reader, "guide", clause, at="r1")
    # Over two lines there, and with no stop.
    says = f"{word}: {clause[:9]}\n{clause[9:]}"
    found = calculation(reader, definition(word, meaning=says))
    [given] = asked
    assert given["kept"] == module.dc.KeptByCode([], [clause])
    assert off in given["rules"] and twice not in given["rules"]
    assert found.leans_on == [once]


def test_nothing_changes_for_one_that_no_rule_code_holds_is_of(reader, asked):
    word, twice, off = SAID["en"]
    ruled(reader, "guide", {off: word, twice: "Pace"})
    before = calculation(reader, definition(word))
    # Another word's rule; and rows that were read and differ, or were not read.
    measured(reader, "guide", twice, at="r1")
    assert calculation(reader, definition(word)) == before
    differing = ALIKE.model_copy(update={"same": 2, "apart": {"distance": 1}, "alike": []})
    for data in (differing, None):
        ruled(reader, "guide", {twice: word})
        measured(reader, "guide", twice, data)
        assert calculation(reader, definition(word)).leans_on == []
    assert asked == [{"rules": [off]}, {"rules": [twice]}]


def test_what_another_document_says_of_the_rows_is_that_one_s_to_be_there(
    reader, asked, monkeypatch
):
    word, twice, off = SAID["en"]
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {off: word})
    ruled(reader, "memo", {twice: word}, "Reach is by the note.")
    once = measured(reader, "memo", twice)
    memo = definition(word, "memo", "Reach is by the note.")
    calculation(reader, definition(word), memo)
    assert asked == [{"rules": [off, twice], "kept": module.dc.KeptByCode([twice], [])}]
    # It is computed only for who may read the memo, and not once that is gone, though the
    # reading carries no rule of it out.
    for name, leans in ((MOVES, True), (STOPS, True), ("dw.yards", False)):
        reading = partial(of_table, name=name, carried=[])
        monkeypatch.setattr(module.dc, "read", lambda *a, read=reading, **_: read(a[3]))
        for at in [k for k in reader.files.items if "/calculations/" in k]:
            del reader.files.items[at]
        found = calculation(reader, definition(word), memo)
        assert found.leans_on == ([once] if leans else [])
        assert found.taken_from == (["memo"] if leans else [])


def test_what_answers_what_it_left_open_is_held_by_code_too(reader, monkeypatch):
    """No rule of the word says how two of one note are counted: a statement of another does."""
    word, twice, off = SAID["en"]
    ruled(reader, "guide", {off: word, twice: "Pace"})
    once = measured(reader, "guide", twice, at="r1")
    d = definition(word)
    asks = asking("Are two of one note one?")
    model = Model(monkeypatch, asks, of_table(d, MOVES, carried=[]), picks=[[twice]])
    reader.client = lambda: model
    found = calculation(reader, d)
    first, again = model.given
    assert "kept" not in first and again["kept"] == module.dc.KeptByCode([twice], [])
    assert [r.says for r in again["rules"]] == [off, twice]
    assert found.leans_on == [once]


def picks(read: ReadCalculation) -> bool:
    """Whether what was read says itself which of several rows counts."""
    assert read.held is not None
    return any("one_row" in c for m in read.held["measures"] for c in m.get("filters", ()))


@pytest.mark.parametrize("said_again", [True, False])
def test_one_read_before_the_rule_was_stands_by_its_own_words(
    reader, asked, monkeypatch, said_again
):
    """It says itself which of two moves counts. Read again without that, it is computed so; and
    where nothing is read of it then, as it was: it counts on no rule."""
    word, twice, _ = SAID["en"]
    ruled(reader, "guide", {twice: word})
    own = {"one_row": {"table": MOVES, "each": ["note_no"], "by": "move_id", "earliest": True}}

    def before(_client, _model, _snapshot, d, *_: Any, **_more: Any) -> ReadCalculation:
        read = of_table(d, MOVES, carried=[1], checks=module.dc.CHECKS)
        assert read.held is not None
        [figure] = read.held["measures"]
        held = {**read.held, "measures": [{**figure, "filters": [own]}]}
        return read.model_copy(update={"held": held})

    monkeypatch.setattr(module.dc, "read", before)
    first = calculation(reader, definition(word))
    assert first.leans_on == [] and picks(first)
    once = measured(reader, "guide", twice)

    def now(_client, _model, _snapshot, d, *_: Any, **_more: Any) -> ReadCalculation:
        return of_table(d, MOVES, carried=[]) if said_again else ReadCalculation(why="form")

    monkeypatch.setattr(module.dc, "read", now)
    found = calculation(reader, definition(word).model_copy(update={"calculation": first}))
    assert found.leans_on == ([once] if said_again else [])
    assert picks(found) != said_again
