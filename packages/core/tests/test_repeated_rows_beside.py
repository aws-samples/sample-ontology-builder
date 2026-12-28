"""The rows a document says are one thing written again are counted once (core.query.repeated_
rows) beside what else an answer is held to: the relationship its question chose, kept where it
is read again (spec_attempt.AttemptState.kept), and the days it is counted on again when the data
ends before those asked (answer._to_the_data). The made-up survey of test_repeated_rows, each
sheet filled in at one desk and read in at another."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_held_answer import Writes
from test_query_semantics import join
from test_repeated_rows import (
    AGAIN_ROWS,
    DESKS,
    ONCE,
    SHEETS,
    SURVEY,
    asked,
    by,
    count,
    ident,
    known,
    rule,
)
from test_repeated_rows_answer import LANGUAGES, of_it, told
from test_rows_alike import Asks

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.knowledge.rows_alike import read_alike
from core.query.answer import RELATIONSHIP_UNKEPT
from core.query.spec import Condition, QuerySpec, RelativePeriod

ELSEWHERE = {"d1": "d2", "d2": "d1"}


def two_desks(rows: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    return rows | {SHEETS: [(*row, ELSEWHERE[row[2]]) for row in rows[SHEETS]]}


TWICE = two_desks(AGAIN_ROWS)
LONG = "long sheet"
MEANS = {"term": LONG, "asked": "meaning", "meaning": "a sheet of 4 pages or more"}


def by_either_desk() -> KnowledgeSnapshot:
    """The survey told of the desk a sheet was read in at, and what a long sheet is."""
    sheets = SURVEY.table(SHEETS)
    wider = sheets.model_copy(update={"columns": [*sheets.columns, ident("read_at", "string")]})
    filled, *rest = SURVEY.joins
    read = join(SHEETS, DESKS, ("read_at", "desk_id"))
    term = TermKnowledge(
        term=LONG,
        meaning=MEANS["meaning"],
        source="conversation:c1",
        added_by="person",
        added_at=datetime(2031, 6, 30, tzinfo=UTC),
    )
    view = SURVEY.model_copy(
        update={
            "tables": [wider if t.id == SHEETS else t for t in SURVEY.tables],
            "joins": [
                filled.model_copy(update={"id": "filled"}),
                read.model_copy(update={"id": "read"}),
                *rest,
            ],
            "terms": [term],
        }
    )
    data = read_alike(view, SHEETS, ["form_ref"], Asks(TWICE, view), 10**6)
    return known(rule(data), view=view)


def of_area(via: str, *conditions: Condition) -> QuerySpec:
    return asked(
        count(),
        dimensions=[by(DESKS, "area", via=[via])],
        filters=list(conditions),
        used_terms=[LONG],
    )


LONG_ONES = Condition(table=SHEETS, column="pages", op=">=", value="4")
QUESTIONS = {
    "en": "How many long sheets were read in at the desks of each area?",
    "ko": "지역별로 그 지역 창구에서 읽어 들인 long sheet는 몇 장이야?",
    "ja": "地域ごとに、その地域の窓口で読み込まれたlong sheetは何枚ですか",
}


@LANGUAGES
def test_a_reading_again_is_held_to_the_relationship_it_chose_and_never_to_the_code_s_condition(
    language: str,
):
    """The number it was told is written again; the condition of the rule, which code put on what
    ran and its writer never saw, is no other relationship."""
    readings = [of_area("read"), of_area("read", LONG_ONES)]
    engine = Writes([one.model_dump(mode="json") for one in readings])
    found, _ = told(
        readings[0],
        by_either_desk(),
        TWICE,
        language=language,
        engine=engine,
        question=QUESTIONS[language],
        answered=[MEANS],
    )
    assert len(engine.asked) == 2 and (found.status, found.engine) == ("answered", "queryspec")
    # Of the sheets read in twice, each once: three and two, not five and three.
    assert sorted(found.rows) == [["north", "3"], ["south", "2"]]
    assert of_it(found) == ["document.rows_once"]
    assert [d.via for d in found.spec.dimensions] == [["read"]]


def test_a_reading_again_by_the_other_relationship_is_refused_with_the_rule_as_without():
    readings = [of_area("read"), of_area("filled", LONG_ONES)]
    for view, rows in ((by_either_desk(), TWICE), (_unruled(by_either_desk()), TWICE)):
        found, _ = told(
            readings[0],
            view,
            rows,
            engine=Writes([one.model_dump(mode="json") for one in readings]),
            question=QUESTIONS["en"],
            answered=[MEANS],
        )
        assert found.status == "not_answerable" and found.rows == []
        assert found.refusal.code == RELATIONSHIP_UNKEPT


def _unruled(view: KnowledgeSnapshot) -> KnowledgeSnapshot:
    plain = view.model_copy()
    plain._document_rules = []
    return plain


RECENT = {
    "en": "How many sheets in the last 30 days?",
    "ko": "최근 30일 동안 설문지는 몇 장이야?",
    "ja": "直近30日間の調査票は何枚ですか",
}


NEWEST = date(2031, 5, 3)


def ended(rows: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    """The survey as it stood that day, a month and more before the question."""
    return rows | {SHEETS: [row for row in rows[SHEETS] if row[3] <= NEWEST]}


def known_to_its_end() -> KnowledgeSnapshot:
    days = {"earliest_date": "2031-05-01", "newest_date": str(NEWEST)}
    return SURVEY.model_copy(
        update={
            "tables": [t.model_copy(update=days) if t.id == SHEETS else t for t in SURVEY.tables]
        }
    )


@LANGUAGES
@pytest.mark.parametrize(
    ("rows", "ruled", "figure"),
    [(AGAIN_ROWS, True, "5"), (AGAIN_ROWS, False, "8"), (ONCE, True, "5")],
)
def test_what_is_counted_again_to_the_data_s_last_day_counts_each_thing_once(
    language: str, rows: dict[str, list[tuple]], ruled: bool, figure: str
):
    days = RelativePeriod(relative="last_n_days", n=30, length="30")
    view = known_to_its_end()
    found, _ = told(
        asked(count(), period_relative=days),
        known(view=view) if ruled else view,
        ended(rows),
        language=language,
        question=RECENT[language],
        count_to_the_data=True,
    )
    assert (found.engine, found.rows) == ("queryspec", [[figure]])
    assert "period.data_clock" in {n.code for n in found.notes}
    assert (found.spec.period.start, found.spec.period.end) == (date(2031, 4, 4), NEWEST)
    assert of_it(found) == (["document.rows_once"] if ruled else [])
    # Its rule is told in its document's words, and never as the condition code wrote for it.
    told_of: list[Any] = [*found.notes, *(found.read.rules or [])]
    assert not {"filter.tree", "filter.tree_null"} & {n.code for n in told_of}
