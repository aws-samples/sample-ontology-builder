"""An answer that leaves rows out of a sum for want of one item (empty_items), or shows a figure
with no value in any row (blank_figures), from the run that found it to the answer given: the
writer of its query is told once and writes it again or keeps it, on a reading that is no other
check's; the answer stands wherever the one after it gives none, and says what it leaves out.
Whichever engine wrote it. The boat yard of test_empty_items."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path as FilePath
from typing import Any

import pytest

from core.analysis.athena import QueryFailed
from core.query import blank_figures, empty_items
from core.query.answer import answer
from core.query.direct import DOUBTED_SAID, answer_directly
from core.query.engines import Authored
from core.query.intent import IntentError
from core.query.path import Path, PathAnswer
from core.query.spec import QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_empty_items import BOATS, KNOWN, ROWS, changed, jobs, many, ran
from test_query_semantics import column, table

T = date(2026, 4, 1)
ASKED = "What did each kind of job cost?"
LABOUR, PAINT, RIG = (
    {"column": {"table": "yard.jobs", "column": name}} for name in ("labour", "paint", "rig")
)
# The paint of a job, 0 where none was billed.
PAINT_OR_NONE = {
    "case": {
        "branches": [
            {
                "when": {"table": "yard.jobs", "column": "paint", "op": "is null"},
                "then": {"number": 0},
            }
        ],
        "otherwise": PAINT,
    }
}
FULL = [["hull", "1990.0"], ["mast", "1150.0"], ["sail", "760.0"]]
SHORT = [["hull", "1790.0"], ["mast", "550.0"], ["sail", "360.0"]]


def cost(second: dict = PAINT, *more: dict, **extra) -> dict:
    """The spec of what each kind cost: labour and `second`, beside `more` measures."""
    made = {"op": "+", "left": LABOUR, "right": second}
    return {
        "answerable": True,
        "measures": [
            {"table": "yard.jobs", "aggregation": "sum", "expression": made, "label": "cost"},
            *more,
        ],
        "dimensions": [{"table": "yard.jobs", "column": "kind", "label": "kind"}],
    } | extra


# The rigging of a kind on the jobs of more paint than any had.
NONE = {
    "table": "yard.jobs",
    "aggregation": "avg",
    "column": "rig",
    "label": "rigging",
    "filters": [{"table": "yard.jobs", "column": "paint", "op": ">", "value": "1000"}],
}
SOME = NONE | {"filters": []}
REFUSES = {"answerable": False, "unsupported": "other", "reason": "it cannot be told"}
ASKS = {
    "answerable": False,
    "clarify": {
        "term": "cost",
        "question": "Is a job with no paint billed counted as 0?",
        "options": [{"label": "As 0"}, {"label": "Left out"}],
    },
}


class Writes:
    """An engine writing the next of `specs` each time it is asked, the last again after that;
    an exception among them is raised. `edit`: what it says of the answer shown before."""

    name = "scripted"

    def __init__(self, *specs, replayed=False, edit=None):
        self.specs, self.asked, self.replayed, self.edit = [*specs], [], replayed, edit

    def author(self, request):
        self.asked.append(request)
        spec = self.specs.pop(0) if len(self.specs) > 1 else self.specs[0]
        if isinstance(spec, Exception):
            raise spec
        read = QuerySpec.model_validate(spec)
        tokens = {"input": 10, "output": 1}
        return Authored(read, tokens, replayed=self.replayed, edit=self.edit)

    @property
    def told(self) -> list[str]:
        """What it was told each time after the first."""
        return [request.failed[1] for request in self.asked[1:]]


class NoModel:
    def converse(self, **_request):
        raise AssertionError("no model is asked")


class Reviews:
    """A review of each answer in turn: whether it answers."""

    def __init__(self, *answers):
        self.answers = [*answers]

    def converse(self, **request):
        [tool] = request["toolConfig"]["tools"]
        assert tool["toolSpec"]["name"] == "record_review"
        fine = self.answers.pop(0)
        given = {"answers": fine} | ({} if fine else {"kind": "figure", "problem": "Not that."})
        call = {"toolUseId": "r", "name": "record_review", "input": given}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def scans(size: int, run):
    """`run`, each query of which reads `size` bytes."""
    return lambda *args, **options: replace(run(*args, **options), scanned_bytes=size)


def by_spec(engine, known=KNOWN, run=None, asked=ASKED, **options):
    options = {"client": NoModel(), "check": False, "later": ()} | options
    return answer(
        asked, known, model_id="m", engine=engine, run_sql=run or ran(known=known), today=T,
        **options,
    )  # fmt: skip


def codes(found) -> list[str]:
    """What an answer says of what was left out, shown empty, or read again."""
    kinds = ("rows_left_out", "retried", "blank_figure", "constant_figure")
    return [n.code for n in found.notes if any(kind in n.code for kind in kinds)]


# The answer of a spec.


def test_the_writer_of_a_spec_is_told_once_and_writes_it_again():
    engine = Writes(cost(), cost(PAINT_OR_NONE))
    found = by_spec(engine)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", FULL)
    assert codes(found) == ["answer.retried_items_empty"]
    [told] = engine.told
    assert told.startswith(empty_items.LOST_SAID) and "읽은 8행 중 3행" in told
    assert "yard.jobs.paint (Paint cost) 3행" in told
    # Both readings are what the answer took, and what it was told of is its own spec.
    assert found.tokens["input"] == 20
    assert engine.asked[1].failed[0] == QuerySpec.model_validate(cost())


def test_a_writer_that_keeps_its_spec_is_told_no_second_time_and_the_answer_says_it():
    engine, run = Writes(cost()), ran()
    found = by_spec(engine, run=run)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", SHORT, 2)
    assert codes(found) == ["answer.retried_items_empty", "figure.rows_left_out"]
    [said] = [n for n in found.notes if n.code == "figure.rows_left_out"]
    assert said.params == {"items": "Paint cost", "rows": "3", "of": "8"}
    # Counting reads no more than the answer did.
    assert all(o == {} for o in run.options)


@pytest.mark.parametrize(
    "after",
    [
        REFUSES,
        IntentError("not a spec", "{}"),
        RuntimeError("the model is away"),
        # Nothing it can compile, and nothing its rows show.
        cost(measures=[{"table": "yard.jobs", "aggregation": "sum", "column": "hours",
                        "label": "hours"}]),
        cost(filters=[{"table": "yard.jobs", "column": "labour", "op": "<", "value": "1"}]),
        cost(measures=[NONE]),
    ],
    ids=["refuses", "no spec", "crashes", "compiles not", "empty", "no figure"],
)  # fmt: skip
def test_the_answer_stands_where_the_reading_after_it_gives_none(after):
    engine = Writes(cost(), after)
    found = by_spec(engine)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", SHORT)
    assert found.spec == QuerySpec.model_validate(cost()) and found.fallthrough == []
    assert "figure.rows_left_out" in codes(found)
    assert "answer.retried_items_empty" not in codes(found)  # it is the first writing
    assert len(engine.asked) >= 2 and found.refusal is None and not found.message
    # What was spent on those after it is the answer's too.
    wrote = len(engine.asked) if isinstance(after, dict) else 1
    assert found.tokens["input"] == 10 * wrote


def test_the_answer_stands_where_the_query_after_it_fails():
    run = ran()

    def fails(table, sql, *args, **options):
        if "CASE WHEN" in sql and "SUM" in sql:
            raise QueryFailed("out of time")
        return run(table, sql, *args, **options)

    found = by_spec(Writes(cost(), cost(PAINT_OR_NONE)), run=fails)
    assert (found.status, found.rows) == ("answered", SHORT)
    assert codes(found) == ["figure.rows_left_out"]


def test_a_reading_after_that_the_review_doubts_goes_to_a_later_path():
    """It gave an answer: the one before it, which left rows out, does not stand in for it."""
    later = PathAnswer(
        status="answered", sql=WITH_NONE, columns=["kind", "cost"],
        column_types=["varchar", "double"], rows=FULL,
    )  # fmt: skip
    found = by_spec(
        Writes(cost(), cost(PAINT_OR_NONE)),
        client=Reviews(False, False, True),
        check=True,
        later=[Path("direct", lambda *_: later)],
    )
    assert (found.status, found.engine, found.rows) == ("answered", "direct", FULL)
    assert [f.kind for f in found.fallthrough] == ["doubted"]


def test_what_the_writer_asks_back_is_asked():
    """Which of the two an empty paint means is the person's to say, where nothing said does."""
    found = by_spec(Writes(cost(), ASKS))
    assert found.status == "needs_clarification" and found.rows == []
    assert found.clarification.term == "cost"


UNKNOWN = {"table": "yard.jobs", "aggregation": "sum", "column": "hours", "label": "hours"}


@pytest.mark.parametrize(
    "specs, asked",
    [
        # Sent back for a mistake first: still told of what the reading after leaves out.
        ([cost(measures=[UNKNOWN]), cost(), cost(PAINT_OR_NONE)], 3),
        # Told of it first: a mistake in the reading after is still sent back.
        ([cost(), cost(measures=[UNKNOWN]), cost(PAINT_OR_NONE)], 3),
    ],
)
def test_being_told_takes_no_other_check_s_reading(specs, asked):
    engine = Writes(*specs)
    found = by_spec(engine)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", FULL, asked)
    assert "figure.rows_left_out" not in codes(found)


def test_an_answer_of_no_figure_at_all_is_told_which_item_is_empty_and_only_once():
    unpainted = [{"table": "yard.jobs", "column": "paint", "op": "is null"}]
    engine = Writes(cost(filters=unpainted), cost())
    found = by_spec(engine)
    [told] = engine.told
    assert told.startswith(empty_items.LOST_SAID) and "읽은 3행 중 3행" in told
    assert (found.status, found.rows) == ("answered", SHORT)
    assert codes(found) == ["answer.retried_empty", "figure.rows_left_out"]


def test_a_result_empty_for_another_reason_leaves_it_to_be_told():
    engine = Writes(cost(measures=[NONE]), cost(), cost(PAINT_OR_NONE))
    found = by_spec(engine)
    assert [t.startswith(empty_items.LOST_SAID) for t in engine.told] == [False, True]
    assert (found.status, found.rows) == ("answered", FULL)


def test_a_spec_written_before_is_run_as_it_was_and_says_what_it_leaves_out():
    engine = Writes(cost(), replayed=True)
    found = by_spec(engine)
    assert (found.status, found.rows, len(engine.asked)) == ("answered", SHORT, 1)
    assert codes(found) == ["figure.rows_left_out"]


def test_few_of_many_rows_are_said_and_not_told():
    engine = Writes(cost())
    found = by_spec(engine, run=ran(rows=many((400, 1))))
    assert len(engine.asked) == 1 and codes(found) == ["figure.rows_left_out"]


def test_an_answer_that_leaves_none_out_is_neither_told_nor_counted():
    executed: list[str] = []
    engine = Writes(cost({"number": 5}))
    found = by_spec(engine, run=ran(executed))
    assert (len(engine.asked), len(executed), codes(found)) == (1, 1, [])
    # Nor where the analysis measured every item to be there.
    engine, known = Writes(cost()), changed(jobs(paint={"empty_share": 0.0}), BOATS)
    executed.clear()
    by_spec(engine, known=known, run=ran(executed, known=known))
    assert (len(engine.asked), len(executed)) == (1, 1)


def test_days_the_data_does_not_hold_are_no_items_left_out():
    day = {"temporal_partition_keys": ["opened"], "latest_partition": {"opened": "2026-03-08"}}
    by_day = changed(
        jobs(opened={"type": "date", "partition_key": True}).model_copy(update=day), BOATS
    )
    of = {"column": {"table": "yard.jobs", "column": "opened"}, "quote": "May 2026"}
    engine = Writes(cost(period={"start": "2026-05-01", "end": "2026-05-31"} | of))
    executed: list[str] = []
    found = by_spec(
        engine, known=by_day, run=ran(executed, known=by_day), asked=f"{ASKED[:-1]} in May 2026?"
    )
    assert "period.no_data" in [n.code for n in found.notes], found
    assert (len(engine.asked), len(executed), codes(found)) == (1, 1, [])


def test_nor_is_a_figure_of_those_days_one_with_no_value():
    """Its table ends before them, another's does not: said as days with no data."""
    day = {"temporal_partition_keys": ["opened"], "latest_partition": {"opened": "2026-03-08"}}
    by_day = jobs(opened={"type": "date", "partition_key": True}).model_copy(update=day)
    visits = table(
        "yard.visits", [column("boat_no", "string", "identifier"), column("came", "date", "time")]
    )
    known = changed(by_day, BOATS, visits)
    rows = ROWS | {"yard.visits": [("b1", "2026-05-02"), ("b2", "2026-05-09")]}
    labour = {"table": "yard.jobs", "aggregation": "sum", "column": "labour", "label": "labour"}
    came = {"table": "yard.visits", "aggregation": "count", "label": "visits"}
    may = {"start": "2026-05-01", "end": "2026-05-31", "quote": "May 2026"}
    engine = Writes(cost(measures=[labour, came], dimensions=[], period=may))
    asked = "The labour billed and the visits in May 2026?"
    found = by_spec(engine, known=known, run=ran(known=known, rows=rows), asked=asked)
    assert (found.status, found.rows) == ("answered", [[None, "2"]]), found
    assert "period.no_data" in [n.code for n in found.notes]
    assert (len(engine.asked), codes(found)) == (1, [])


# A figure with no value in any row.


def test_a_figure_empty_in_every_row_is_told_of_once_and_read_again():
    engine = Writes(cost({"number": 0}, NONE), cost({"number": 0}, SOME))
    found = by_spec(engine)
    assert found.status == "answered" and [r[2] for r in found.rows] == ["15.0", "22.5", None]
    assert codes(found) == ["answer.retried_figure_blank"]
    [told] = engine.told
    assert told.startswith(f"{blank_figures.BLANK_SAID} rigging\n")


def test_a_figure_kept_empty_is_said_to_be():
    engine = Writes(cost({"number": 0}, NONE))
    found = by_spec(engine)
    assert (found.status, len(engine.asked)) == ("answered", 2)
    assert codes(found) == ["answer.retried_figure_blank", "answer.blank_figure_kept"]
    assert {str(r[2]) for r in found.rows} == {"None"}


def test_both_are_told_in_one_turn():
    engine = Writes(cost(PAINT, NONE), cost(PAINT_OR_NONE, NONE))
    found = by_spec(engine)
    [told] = engine.told
    assert empty_items.LOST_SAID in told and blank_figures.BLANK_SAID in told
    assert codes(found) == ["answer.retried_items_empty", "answer.blank_figure_kept"]


def rates(limit: str) -> dict[str, Any]:
    """Of all the jobs, how many are of some paint and how many of more than `limit`."""

    def jobs_of(label: str, *over: str) -> dict[str, Any]:
        filters = [{"table": "yard.jobs", "column": "paint", "op": ">", "value": v} for v in over]
        return {"table": "yard.jobs", "aggregation": "count", "label": label, "filters": filters}

    def share(of: int, label: str) -> dict[str, Any]:
        return {"derive": {"op": "ratio", "of": of, "other": 0}, "label": label}

    counts = [jobs_of("jobs"), jobs_of("painted", "0"), jobs_of("much", limit)]
    shares = [share(1, "painted (%)"), share(2, "much paint (%)")]
    return cost(measures=[*counts, *shares], dimensions=[])


def test_a_rate_of_no_row_beside_another_is_told_of_once_and_read_again():
    engine = Writes(rates("1000"), rates("55"))
    found = by_spec(engine)
    assert found.status == "answered" and codes(found) == ["answer.retried_rate_zero"]
    assert 0 < float(found.rows[0][4]) < float(found.rows[0][3])
    [told] = engine.told
    assert "모든 행에서 0입니다: much paint (%)\n" in told
    # Written so again, 0 is what it is.
    engine = Writes(rates("1000"))
    kept = by_spec(engine)
    assert (kept.status, len(engine.asked)) == ("answered", 2)
    assert float(kept.rows[0][4]) == 0 and codes(kept) == ["answer.retried_rate_zero"]


SIX = changed(jobs(kind={"values": [f"k{n}" for n in range(6)]}), BOATS)
SIX_ROWS = {
    "yard.jobs": [
        (f"j{n}", "b1", f"k{n}", 100.0 * n, 1.0 if n else None, 3.0, None, None, None)
        for n in range(6)
    ]
}


def test_a_figure_empty_in_many_groups_is_told_of_as_that_alone():
    engine = Writes(cost({"number": 0}, NONE))
    found = by_spec(engine, known=SIX, run=ran(known=SIX, rows=SIX_ROWS))
    assert len(found.rows) == 6 and len(engine.asked) == 2
    assert codes(found) == ["answer.retried_figure_blank", "answer.blank_figure_kept"]


def test_a_figure_the_same_everywhere_is_still_read_again_after():
    """The check of a figure 0 in every group keeps its own turn."""
    none = SOME | {"aggregation": "count", "column": "rig", "filters": NONE["filters"]}
    engine = Writes(cost(PAINT, none), cost(PAINT_OR_NONE, none))
    found = by_spec(engine, known=SIX, run=ran(known=SIX, rows=SIX_ROWS))
    assert len(engine.asked) == 3 and found.status == "answered"
    assert engine.told[0].startswith(empty_items.LOST_SAID) and "모든 그룹" in engine.told[1]
    assert "answer.constant_figure_kept" in codes(found)
    # The second reading failing, the first stands with what it said.
    engine = Writes(cost(PAINT_OR_NONE, none), REFUSES)
    found = by_spec(engine, known=SIX, run=ran(known=SIX, rows=SIX_ROWS))
    assert (found.status, len(engine.asked)) == ("answered", 2)
    assert codes(found) == ["answer.constant_figure_kept"]


# The answer of SQL its writer wrote.

SQL = "SELECT kind, SUM(labour + paint) AS cost FROM yard.jobs GROUP BY kind ORDER BY kind"
WITH_NONE = SQL.replace("labour + paint", "labour + COALESCE(paint, 0)")
BLANK = SQL.replace("AS cost", "AS cost, AVG(rig) FILTER (WHERE paint > 1000) AS rigging")
FILLED = BLANK.replace("paint > 1000", "paint IS NULL OR paint > 1")


class Sql:
    """A model writing the next SQL (or record) each time it is asked for one."""

    def __init__(self, *sqls):
        self.sqls, self.told = [*sqls], []

    def converse(self, **request):
        self.told.append(request["messages"][-1]["content"][0]["text"])
        given = self.sqls.pop(0)
        given = given if isinstance(given, dict) else {"answerable": True, "sql": given}
        call = {"toolUseId": f"t{len(self.told)}", "name": "record_sql", "input": given}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 10, "outputTokens": 1},
        }


def directly(model, run=None, known=KNOWN):
    return answer_directly(
        ASKED, known, client=model, model_id="m", run_sql=run or ran(known=known), today=T
    )


def said(found) -> list[str]:
    return codes(type("Said", (), {"notes": [n for n in found.notes if not isinstance(n, str)]}))


def test_the_writer_of_sql_is_told_once_and_writes_it_again():
    executed: list[str] = []
    model = Sql(SQL, WITH_NONE)
    found = directly(model, ran(executed))
    assert (found.status, found.rows) == ("answered", FULL) and "COALESCE" in found.sql
    assert said(found) == ["answer.retried_items_empty"] and len(model.told) == 2
    assert model.told[1].startswith(empty_items.LOST_SAID)
    assert "jobs.paint = yard.jobs.paint (Paint cost) 3행" in model.told[1]
    assert found.tokens["input"] == 20 and len(executed) == 3  # each SQL, and the first's count


@pytest.mark.parametrize("kept", [SQL, f"-- as it was\n{SQL};"])
def test_a_writer_that_keeps_its_sql_leaves_the_answer_as_it_ran(kept):
    executed: list[str] = []
    found = directly(Sql(SQL, kept), ran(executed))
    assert (found.status, found.rows, len(executed)) == ("answered", SHORT, 2)
    assert said(found) == ["figure.rows_left_out"] and found.tokens["input"] == 20


@pytest.mark.parametrize(
    "after",
    [
        [{"answerable": False, "reason": "No amounts."}],
        ["SELECT hours FROM yard.jobs", "SELECT hours FROM yard.jobs"],
        [WITH_NONE.replace("GROUP BY", "WHERE labour < 1 GROUP BY")],  # no row left
        [BLANK],  # a figure empty in every row, which the first did not show
        [
            {
                "answerable": True,
                "sql": WITH_NONE,
                "outputs": [{"asked": "the cost", "column": "costs"}],
            }
        ],  # by its own record
    ],
    ids=["no answer", "fails", "no rows", "a blank figure", "an output it does not show"],
)
def test_sql_that_ran_stands_where_the_one_after_it_shows_less(after):
    found = directly(Sql(SQL, *after))
    assert (found.status, found.rows) == ("answered", SHORT)
    assert said(found) == ["figure.rows_left_out"]


def test_figures_summed_apart_are_items_of_written_sql():
    apart = (
        "WITH a AS (SELECT boat_no, SUM(labour) AS l FROM yard.jobs GROUP BY boat_no), "
        "b AS (SELECT boat_no, SUM(mooring) AS m FROM yard.boats GROUP BY boat_no) "
        "SELECT a.boat_no, a.l + b.m AS cost FROM a LEFT JOIN b ON b.boat_no = a.boat_no"
    )
    model = Sql(apart, apart.replace("b.m AS", "COALESCE(b.m, 0) AS"))
    found = directly(model)
    assert "Mooring fee" in model.told[1] and "읽은 4행 중 1행" in model.told[1]
    assert found.status == "answered" and None not in [r[1] for r in found.rows]


def test_a_number_written_sql_shows_empty_in_every_row_is_told_of():
    model = Sql(
        BLANK.replace("labour + paint", "labour"), FILLED.replace("labour + paint", "labour")
    )
    found = directly(model)
    assert model.told[1].startswith(f"{blank_figures.BLANK_SAID} rigging")
    assert "같은 SQL을" in model.told[1]
    assert found.status == "answered" and said(found) == ["answer.retried_figure_blank"]
    kept = directly(Sql(*[BLANK.replace("labour + paint", "labour")] * 2))
    assert said(kept) == ["answer.blank_figure_kept"]


def test_written_sql_is_told_of_both_in_one_turn_and_says_both():
    model = Sql(BLANK, FILLED.replace("labour + paint", "labour + COALESCE(paint, 0)"))
    found = directly(model)
    assert empty_items.LOST_SAID in model.told[1] and blank_figures.BLANK_SAID in model.told[1]
    assert said(found) == ["answer.retried_items_empty", "answer.retried_figure_blank"]


def test_sql_the_review_doubts_is_told_of_what_its_second_writing_leaves_out():
    """A writing after a doubt is held to all a first one is."""
    model = Sql(WITH_NONE, SQL, WITH_NONE)
    first = directly(model)
    assert said(first) == [] and first._again is not None
    again = first._again(f"{DOUBTED_SAID} It counts what is not asked.")
    assert (again.status, again.rows) == ("answered", FULL)
    assert model.told[1].startswith(DOUBTED_SAID) and model.told[2].startswith(
        empty_items.LOST_SAID
    )
    assert said(again) == ["answer.retried_doubted", "answer.retried_items_empty"]


@pytest.mark.parametrize(
    "sql", [WITH_NONE, WITH_NONE.replace("GROUP BY", "WHERE labour < 1 GROUP BY")]
)
def test_a_writer_told_of_a_form_may_give_the_same_sql_with_another_record(sql):
    """Once it ran, told of the form of what it shows, the same SQL is run again, whether or not
    it finds a row: what its writer records of it may be what was wrong."""
    shown = {"asked": "the cost", "column": "cost", "form": "list"}
    wrong = {"answerable": True, "sql": sql, "outputs": [shown]}
    right = wrong | {"outputs": [shown | {"form": "value"}]}
    executed: list[str] = []
    found = directly(Sql(wrong, right), ran(executed))
    assert (found.status, found.unshown, len(executed)) == ("answered", [], 2)
    assert [o.form for o in found.outputs] == ["value"]


@pytest.mark.parametrize(
    "asks",
    [lambda run: by_spec(Writes(cost()), run=run), lambda run: directly(Sql(SQL, SQL), run)],
    ids=["a spec", "written SQL"],
)
def test_counting_is_stopped_past_what_the_answer_read(asks):
    run = ran()
    asks(scans(4096, run))
    assert {"max_scanned_bytes": 4096} in run.options
