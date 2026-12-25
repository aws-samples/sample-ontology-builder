"""What an answer says of a figure with two definitions (query/definition_notes.py), on
every path: the other definition named while undecided, the project's named on the other
side once decided, nothing for a pair equal on every measured day, and nothing when what
the SQL counts cannot be told (never a guessed note). And of a definition that asks for a
value no row was seen to hold: that nothing meets it, which a 0 alone does not say."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition, for_questions, formulas
from core.knowledge.model import DefinitionPair, TermKnowledge
from core.query.answer import answer
from core.query.definition_notes import unseen_notes
from core.query.document_held import document_id
from core.query.held import HeldDefinition, class_id
from core.query.path import Path, PathAnswer
from core.query.read import answer_read
from core.query.spec import Measure, Period, QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_definition_pairs import ACTIVE_BY_DAY, ACTIVE_BY_EVENT, knowing
from test_query import FakeModel
from test_query_semantics import TODAY, column, on_duck, snapshot, table

IDS = ("g.daily.active", "g.events.active")
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 3), quote="2026년 7월 1일~3일")


def paired(agree: bool = False, decided: str | None = None):
    pair = DefinitionPair(metrics=IDS, agree=agree, decided=decided)
    return knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(update={"definition_pairs": [pair]})


def by_spec(known, metric: str):
    spec = QuerySpec(answerable=True, measures=[Measure(metric=metric, label="활동")], period=JULY)
    return answer(
        f"{JULY.quote} 활동 플레이어 수", known, client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["7"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip


def by_sql(known, engine: str, sql: str):
    cannot = {"answerable": False, "unsupported": "재집계", "reason": "표현 못 함"}
    got = PathAnswer(
        status="answered", sql=sql, columns=["n"], rows=[["7"]], read=answer_read(known, sql, None)
    )
    return answer(
        "7월 활동 플레이어 수", known, client=FakeModel(cannot), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["7"]], 0), today=date(2026, 7, 30),
        later=[Path(engine=engine, run=lambda q, s, p: got)],
    )  # fmt: skip


def said(found) -> list[tuple[str, dict]]:
    return [(n.code, n.params) for n in found.notes if n.code.startswith("figure.")]


EVENTS_SQL = (
    'SELECT COUNT(DISTINCT t."player_id") AS "n" FROM "g"."events" AS t '
    "WHERE t.\"base_dt\" BETWEEN DATE '2026-07-01' AND DATE '2026-07-03'"
)


def test_the_queryspec_s_figure_names_its_other_definition_while_undecided():
    found = by_spec(paired(), "g.events.active")
    assert found.status == "answered"
    assert said(found) == [
        (
            "figure.other_definition",
            {"metric": "active", "table": "events", "other": "active", "other_table": "daily"},
        )
    ]


@pytest.mark.parametrize("engine", ["ontop", "direct"])
def test_sql_another_path_wrote_counting_a_pair_metric_names_its_other_definition(engine):
    found = by_sql(paired(), engine, EVENTS_SQL)
    assert [code for code, _ in said(found)] == ["figure.other_definition"]


def test_a_pair_equal_on_every_measured_day_or_unmeasured_says_nothing():
    assert said(by_spec(paired(agree=True), "g.events.active")) == []
    unmeasured = knowing(ACTIVE_BY_EVENT, ACTIVE_BY_DAY).model_copy(
        update={"definition_pairs": [DefinitionPair(metrics=IDS)]}
    )
    assert said(by_spec(unmeasured, "g.events.active")) == []


def test_once_decided_the_chosen_side_says_nothing_and_the_other_names_the_project_s():
    known = paired(decided="g.events.active")
    assert said(by_spec(known, "g.events.active")) == []
    assert said(by_spec(known, "g.daily.active")) == [
        (
            "figure.project_definition",
            {"project": "active", "project_table": "events", "metric": "active", "table": "daily"},
        )
    ]
    assert [c for c, _ in said(by_sql(known, "direct", EVENTS_SQL))] == []


@pytest.mark.parametrize(
    "sql",
    [
        # Its own condition: the players who bought, not the figure either metric defines.
        EVENTS_SQL + " AND t.\"kind\" = 'buy'",
        # A count of an expression: what it counts is not one metric's column.
        'SELECT COUNT(DISTINCT t."player_id" || t."kind") AS "n" FROM "g"."events" AS t',
        # Not SQL this reads.
        "SELECT FROM WHERE",
    ],
)
def test_sql_whose_count_cannot_be_told_to_be_a_pair_metric_says_nothing(sql):
    assert said(by_sql(paired(), "direct", sql)) == []


def test_every_catalog_marks_a_pair_measured_apart_and_which_is_the_project_s(monkeypatch):
    from core.query import direct, intent, sparql

    # Ontop's graph offered every table (keyless tables are not mapped otherwise).
    monkeypatch.setattr(sparql, "mapped_tables", lambda known: list(known.tables))

    def marks(known):
        by_id = {m["id"]: m for m in intent.catalog(known)["metrics"]}
        found = {
            "intent": {
                i: {k: v for k, v in m.items() if "definition" in k} for i, m in by_id.items()
            },
            "direct": [
                {k: v for k, v in m.items() if "definition" in k}
                for m in direct.catalog(known)["metrics"]
            ],
            "sparql": [
                {k: v for k, v in m.items() if "definition" in k}
                for m in sparql.vocabulary(known)["metrics"]
            ],
        }
        return found

    # Undecided: no mark (the answer names the other definition instead).
    undecided = marks(paired())
    assert all(not m for m in undecided["intent"].values())
    assert all(not m for m in [*undecided["direct"], *undecided["sparql"]])
    decided = marks(paired(decided="g.events.active"))
    assert decided["intent"] == {
        "g.events.active": {"project_definition": True},
        "g.daily.active": {"project_definition_is": "g.events.active"},
    }
    assert {"project_definition_is": "active (events)"} in decided["direct"]
    assert {"project_definition_is": "active (g.events)"} in decided["sparql"]
    # Equal on every measured day: no mark anywhere.
    alike = marks(paired(agree=True))
    assert all(not m for m in alike["intent"].values())
    assert all(not m for m in [*alike["direct"], *alike["sparql"]])


# ---- a value no row holds -------------------------------------------------------------

LOAN = "bank.loans"
LOANS = table(
    LOAN,
    [
        column("loan_id", "string", "identifier"),
        column("history", "string", "code", values=["current", "past"], label="Credit history"),
        column("rooms", "int", "measure", values=["2", "4"]),
        column("insured", "boolean", "dimension", values=["false"]),
        column("opened", "date", "time", values=["2026-01-01"]),
        column("town", "string", "attribute"),
    ],
    key_columns=["loan_id"],
)


def where(name: str, sign: str, value: object) -> dict:
    return {"table": LOAN, "column": name, "op": sign, "value": value}


def scored(*branches: tuple, otherwise: float | None = 0) -> dict:
    """A figure a CASE gives: each condition with its number."""
    cases = [{"when": when, "then": {"number": n}} for when, n in branches]
    last = None if otherwise is None else {"number": otherwise}
    return {"case": {"branches": cases, "otherwise": last}}


def holding(word: str, **made: object):
    """A question's knowledge of loans with one definition of a document held, and a spec that
    refers to it where one of its kind stands."""
    d = HeldDefinition.model_validate(
        {"id": document_id("guide", word), "term": word, "table": LOAN, "words": word}
        | made
        | {"whole": True}
    )
    term = TermKnowledge(
        term=word,
        meaning=word,
        source="document:guide",
        added_by="document",
        added_at="2026-12-25T00:00:00Z",
        held=d.model_dump(mode="json"),
    )
    count = {"aggregation": "count", "table": LOAN, "label": "n"}
    by: dict = {"dimensions": [{"table": LOAN, "label": "class", "definition": d.id}]}
    if d.kind == "condition":
        by = {"filters": [{"definition": d.id}]}
    elif d.kind == "figure":
        count |= {"aggregation": "sum", "expression": {"definition": d.id}}
    spec = QuerySpec.model_validate({"answerable": True, "measures": [count]} | by)
    return snapshot([LOANS]).model_copy(update={"terms": [term]}), spec


@pytest.mark.parametrize(
    ("asks", "values"),
    [
        (where("history", "in", ["good", "excellent"]), "good, excellent"),
        (where("history", "like", "%good%"), "good"),
        (where("rooms", "=", "3"), "3"),
        (where("insured", "=", "true"), "true"),
        # Beside another: the part that nothing meets is said, whatever the other keeps.
        ({"any_of": [where("history", "=", "good"), where("rooms", ">", "3")]}, "good"),
        # One of several is there, or the same number written another way.
        (where("history", "in", ["good", "past"]), None),
        (where("rooms", "=", "4.0"), None),
        (where("insured", "=", "FALSE"), None),
        # What it leaves out, a limit, a day (more of them come), and a column of more values
        # than are listed.
        (where("history", "!=", "good"), None),
        ({"none_of": [where("history", "=", "good")]}, None),
        (where("rooms", ">", "9"), None),
        (where("opened", "=", "2026-02-01"), None),
        (where("town", "=", "Springfield"), None),
    ],
)
def test_a_definition_that_keeps_rows_by_a_value_no_row_holds_says_so(asks, values):
    view, spec = holding("Prime loan", kind="condition", condition=asks)
    notes = unseen_notes(view, spec)
    assert [n.params["values"] for n in notes] == ([values] if values else [])
    assert all(n.code == "figure.definition_value_unseen" for n in notes)
    assert all(n.params["word"] == "Prime loan" and "Prime loan" in n.text for n in notes)


def test_the_label_of_the_column_is_said_and_only_of_a_definition_the_spec_counts_by():
    view, spec = holding("Prime loan", kind="condition", condition=where("history", "=", "good"))
    assert [n.params["column"] for n in unseen_notes(view, spec)] == ["Credit history"]
    assert unseen_notes(view, None) == []
    assert unseen_notes(view, spec.model_copy(update={"filters": []})) == []


def test_a_figure_and_a_class_ask_for_a_value_as_a_condition_does():
    good, past = where("history", "=", "good"), where("history", "=", "past")
    for figure, said_ in (
        (scored((good, 1.0)), ["good"]),
        # A scale: one of its values is there, and the number is right.
        (scored((good, 2.0), (past, 1.0), otherwise=None), []),
    ):
        view, spec = holding("Points", kind="figure", figure=figure)
        assert [n.params["values"] for n in unseen_notes(view, spec)] == said_
    named = {"branches": [{"when": past, "label": "old"}, {"when": good, "label": "sound"}]}
    view, spec = holding("Loan kind", kind="classes", labels=named)
    assert [n.params["values"] for n in unseen_notes(view, spec)] == ["good"]
    # The rows of one class alone: of that one.
    whole = document_id("guide", "Loan kind")
    for name, said_ in (("sound", ["good"]), ("old", [])):
        one = spec.model_copy(update={"dimensions": [], "filters": []})
        kept = {"filters": [{"definition": class_id(whole, name)}]}
        one = QuerySpec.model_validate(one.model_dump() | kept)
        assert [n.params["values"] for n in unseen_notes(view, one)] == said_


def test_an_answer_counted_by_it_says_why_it_is_none():
    """2026-12-25: a word for customers of a good history, of data where nobody has one, was
    answered 0 with nothing said."""
    d = DocumentDefinition(
        word="Prime loan",
        meaning="A prime loan has a good or excellent history.",
        document_id="guide",
        document_name="Guide",
        quotes=["A prime loan has a good or excellent history."],
    )
    view, spec = holding(
        "Prime loan", kind="condition", condition=where("history", "in", ["good", "excellent"])
    )
    view._document_definitions = for_questions(view, [formulas(view, d)])
    rows = {LOAN: [("a", "current", 2, False, None, "x"), ("b", "past", 4, False, None, "y")]}
    result = answer(
        "How many prime loans are there?", view, client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=on_duck(view, rows), today=TODAY, answered=[], later=(), check=False,
    )  # fmt: skip
    assert result.status == "answered" and [int(r[0]) for r in result.rows] == [0]
    assert "figure.definition_value_unseen" in [n.code for n in result.notes]
