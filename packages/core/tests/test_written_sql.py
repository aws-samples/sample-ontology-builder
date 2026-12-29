"""A calculation written as SQL, read into a spec's structures (core.query.written_sql): it
computes what the same SQL gives where the engine runs it, and what it cannot be read from is
told apart, what is no SQL over the catalog from what no spec computes. Synthetic tables."""

import math
from decimal import Decimal

import pytest
from figure_sql import Written
from pydantic import TypeAdapter
from test_query_semantics import _plain, _ran, column, join, loaded, run, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import ValueLabel
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Measure,
    QuerySpec,
)
from core.query.written_sql import (
    Limit,
    NotComputed,
    NotRead,
    Reader,
    Through,
    any_or_none,
    formula_of,
    limit_of,
    met_by_none,
)

CHECKS = table(
    "plant.checks",
    [
        column("check_id", "string", "identifier"),
        column("machine_id", "string", "identifier"),
        column("heat", "double", "measure"),
        column("noise", "double", "measure"),
        column("turns", "bigint", "measure"),
        column("state", "string", "code", values=["ok", "Worn", "broken"]),
        column("passed", "boolean", "attribute"),
        column("stopped", "string", "attribute", values=["Yes", "No"]),
        column("made_at", "timestamp", "time"),
        column("left_at", "timestamp", "time"),
    ],
    key_columns=["check_id"],
)
MACHINES = table(
    "plant.machines",
    [
        column("machine_id", "string", "identifier"),
        column("line", "string", "code", values=["L1", "L2"]),
        column("rated", "double", "measure"),
    ],
    role="dimension",
    key_columns=["machine_id"],
)
MOVES = table(
    "yard.moves",
    [
        column("move_id", "string", "identifier"),
        column("from_machine", "string", "identifier"),
        column("to_machine", "string", "identifier"),
        column("metres", "double", "measure"),
        column("load.kilos", "double", "measure"),
        column("load.parts[0].kilos", "double", "measure"),
    ],
)
OF = join("plant.checks", "plant.machines", ("machine_id", "machine_id"))
FROM = join("yard.moves", "plant.machines", ("from_machine", "machine_id"))
TO = join("yard.moves", "plant.machines", ("to_machine", "machine_id"))
TO = TO.model_copy(update={"id": "to"})
PLANT = snapshot([CHECKS, MACHINES, MOVES], [OF, FROM, TO])
ROWS = {
    "plant.checks": [
        ("c1", "m1", 30.0, 20.0, 3, "ok", True, "No", "2026-05-01 10:00", "2026-05-01 11:30"),
        ("c2", "m1", -80.0, 60.0, 0, "Worn", False, "Yes", "2026-05-02 08:00", "2026-05-04 08:00"),
        ("c3", "m2", 0.0, None, 7, "broken", None, None, "2026-05-31 23:00", None),
        ("c4", "m2", None, 5.5, None, None, True, "Yes", None, "2026-06-02 00:10"),
        ("c5", None, 12.5, 12.5, 12, "ok", False, "No", "2026-06-01 00:00", "2026-06-01 00:20"),
    ],
    "plant.machines": [("m1", "L1", 40.0), ("m2", "L2", 0.0), ("m3", "L2", 90.0)],
    "yard.moves": [("v1", "m1", "m2", 4.0, 2.0, 1.0), ("v2", "m3", "m1", 6.0, None, 3.0)],
}
FROM_ALL = "FROM plant.checks LEFT JOIN plant.machines ON checks.machine_id = machines.machine_id"


def each(measure: dict) -> dict:
    """A measure of each check, by its id."""
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="plant.checks", label="n", **measure)],
        dimensions=[Dimension(table="plant.checks", column="check_id", label="check")],
    )
    return dict(run(PLANT, spec, ROWS))


def raw(sql: str) -> list[tuple]:
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(PLANT, ROWS), sql)]


# ---- a number of one row -------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "checks.heat",
        "checks.heat + 0.5 * checks.noise",
        "(checks.heat - checks.noise) / (checks.noise + 1)",
        "-checks.heat",
        "- (checks.heat - 3) * -2",
        "1.0 * checks.heat / (machines.rated + 1)",
        "checks.heat / NULLIF(machines.rated, 0)",
        "CAST(checks.turns AS DOUBLE) / 4",
        "TRY_CAST(checks.heat AS DECIMAL(18, 6)) * 2",
        "ABS(checks.heat - checks.noise)",
        "SQRT(ABS(checks.heat))",
        "POWER(checks.heat, 2) + POW(checks.noise, 3)",
        "POWER(checks.noise, 0.5)",
        "checks.heat / POWER(10, 3)",
        "LN(checks.noise) + LOG10(checks.noise) * LOG2(checks.noise)",
        "LOG(10, ABS(checks.heat) + 1) - LOG(2, checks.noise)",
        "LOG(3, checks.noise)",
        "EXP(-checks.heat / 100)",
        "POWER(checks.noise, 0.3) + POWER(checks.noise, -2) + POW(checks.heat, 5)",
        "POWER(ABS(checks.heat), checks.noise / 100)",
        "POWER(1.5, checks.turns)",
        "LEAST(checks.heat, 20)",
        "GREATEST(checks.heat / 100, 0.1)",
        "LEAST(GREATEST(checks.heat, 0), 25)",
        "GREATEST(checks.heat, checks.noise, checks.turns)",
        "LEAST(checks.heat, checks.noise)",
        "CASE checks.state WHEN 'ok' THEN 1 WHEN 'Worn' THEN 2.5 END",
        "CASE WHEN checks.state = 'ok' THEN 1 WHEN checks.state = 'Worn' THEN 2.5 ELSE 0 END",
        "CASE WHEN checks.heat > 20 THEN 20 WHEN checks.heat < 0 THEN NULL ELSE checks.heat END",
        "CASE WHEN checks.heat IS NULL THEN NULL WHEN checks.heat > 1 THEN 1 END",
        "IF(checks.noise > 10, checks.noise, checks.heat)",
        "IF(checks.noise > 10, 5)",
        "COALESCE(checks.heat, 0) + COALESCE(checks.noise, 0)",
        "COALESCE(checks.heat / NULLIF(checks.turns, 0), checks.noise, 7)",
        "NULLIF(checks.turns, 0)",
        "CASE WHEN checks.passed THEN 1 ELSE 0 END",
        "CASE WHEN checks.heat > 10 AND NOT checks.passed THEN 1 ELSE 0 END * 0.5",
        "CAST(checks.passed AS INTEGER) + checks.heat",
        "CASE WHEN checks.heat BETWEEN 0 AND 12.5 THEN checks.heat * 2 ELSE checks.heat END",
    ],
)
def test_a_number_of_a_row_is_what_the_sql_gives(sql):
    figure = Reader(PLANT).number(sql)
    expected = dict(raw(f"SELECT checks.check_id, CAST({sql} AS DOUBLE) {FROM_ALL}"))
    assert each({"aggregation": "avg", "expression": figure}) == pytest.approx(expected)


def test_a_function_that_has_no_number_of_a_row_leaves_it_none():
    """Of 30, -80, 0, none and 12.5: no row's is an infinity, whatever an engine gives."""
    log = {"c1": math.log(30), "c5": math.log(12.5)}
    none = dict.fromkeys(["c1", "c2", "c3", "c4", "c5"])
    for sql, are in (
        ("LN(checks.heat)", log),
        ("POWER(checks.heat, 0.3)", {"c1": 30**0.3, "c3": 0, "c5": 12.5**0.3}),
        ("POWER(checks.heat, -3)", {"c1": 30**-3, "c2": -(80**-3), "c5": 12.5**-3}),
        ("EXP(checks.heat * 100)", {"c2": 0, "c3": 1}),
        ("LOG(3, checks.heat)", {check: n / math.log(3) for check, n in log.items()}),
        # Taken for another where there is none: a row of no number, and one the logarithm has
        # none of.
        ("COALESCE(LN(checks.heat), 0)", dict.fromkeys(none, 0) | log),
        ("COALESCE(LOG10(checks.heat) + 1, checks.noise)", {
            "c1": math.log10(30) + 1, "c2": 60, "c4": 5.5, "c5": math.log10(12.5) + 1,
        }),
    ):  # fmt: skip
        figure = Reader(PLANT).number(sql)
        assert each({"aggregation": "avg", "expression": figure}) == none | {
            check: pytest.approx(n, abs=1e-6) for check, n in are.items()
        }, sql


def test_a_logarithm_is_read_by_the_base_it_is_written_with():
    def name(sql: str) -> str:
        applied = Reader(PLANT).number(sql).applied
        assert applied is not None
        return applied.name

    assert [name(f"{f}(checks.noise)") for f in ("LN", "LOG10", "LOG2", "EXP")] == [
        "ln", "log10", "log2", "exp",
    ]  # fmt: skip
    assert (name("LOG(10, checks.noise)"), name("LOG(2, checks.noise)")) == ("log10", "log2")
    # Of its own numbers, a base is none: the words' 10 is told by the logarithm (log_base).
    read = Reader(PLANT)
    read.number("LOG10(checks.noise) + POWER(checks.heat, 0.3)")
    assert {float(n) for n in read.numbers} == {0.3}


def test_whether_a_thing_is_so_is_1_or_0_where_a_number_is_computed():
    """As the words compute with it, by the column's own name, a comparison too."""
    numbers = {
        "checks.passed * 10": {"c1": 10, "c2": 0, "c3": None, "c4": 10, "c5": 0},
        "checks.stopped + 1": {"c1": 1, "c2": 2, "c3": None, "c4": 2, "c5": 1},
        "(checks.heat > 20) * 2 + (checks.turns = 12)": {
            "c1": 2,
            "c2": 0,
            "c3": 0,
            "c4": 0,
            "c5": 1,
        },
    }
    for sql, expected in numbers.items():
        figure = Reader(PLANT).number(sql)
        assert each({"aggregation": "avg", "expression": figure}) == pytest.approx(expected), sql


def test_the_values_of_one_column_each_given_a_number_are_its_values_read_as_numbers():
    figure = Reader(PLANT).number("CASE checks.state WHEN 'ok' THEN 1 WHEN 'Worn' THEN 2 END")
    assert figure.mapped is not None
    assert [(n.value, n.number) for n in figure.mapped.numbers] == [("ok", 1), ("Worn", 2)]
    # One value alone is a condition: which rows are counted.
    assert Reader(PLANT).number("CASE WHEN checks.state = 'ok' THEN 1 ELSE 0 END").case


def test_the_numbers_written_are_kept_apart_from_those_a_structure_needs():
    read = Reader(PLANT)
    read.number("LEAST(ABS(checks.heat) * 0.5, 90)")
    assert ({float(n) for n in read.numbers}, {float(n) for n in read.free}) == ({0.5, 90}, {0})
    read = Reader(PLANT)
    read.number("CAST(checks.passed AS INTEGER) + 3 / POWER(10, 6)")
    assert {float(n) for n in read.numbers} >= {3, 1_000_000}
    assert {float(n) for n in read.free} == {0, 1}


def test_a_quotient_is_never_cut_to_a_whole_number():
    figure = Reader(PLANT).number("checks.turns / 4")
    assert each({"aggregation": "avg", "expression": figure})["c1"] == 0.75


# ---- which rows ----------------------------------------------------------------------


def kept(sql: str) -> set[str]:
    where = Reader(PLANT).rows(sql)
    counted = each({"aggregation": "count", "filters": [where]})
    return {check for check, n in counted.items() if n}


@pytest.mark.parametrize(
    "sql",
    [
        "checks.heat > 10",
        "10 < checks.heat",
        "checks.heat = 12.5 AND checks.turns >= 12",
        "checks.state = 'ok'",
        "LOWER(checks.state) = 'worn'",
        "checks.state IN ('ok', 'broken')",
        "checks.turns IN (3, 7)",
        "checks.heat BETWEEN 0 AND 12.5",
        "checks.heat IS NULL OR checks.noise IS NULL",
        "checks.passed AND checks.heat IS NOT NULL",
        "NOT checks.passed",
        "checks.passed IS NOT TRUE",
        "checks.passed = FALSE",
        "checks.passed IS DISTINCT FROM TRUE",
        "checks.passed IS NOT DISTINCT FROM TRUE",
        "NOT (checks.passed IS DISTINCT FROM FALSE)",
        "checks.stopped IS DISTINCT FROM TRUE",
        "checks.state IS DISTINCT FROM 'ok'",
        "checks.state IS NOT DISTINCT FROM 'ok'",
        "checks.turns IS DISTINCT FROM 3",
        "checks.turns IS DISTINCT FROM 0",
        "checks.heat IS NOT DISTINCT FROM 0",
        "NOT (checks.heat IS DISTINCT FROM 0)",
        "checks.heat IS DISTINCT FROM NULL",
        "checks.heat IS NOT DISTINCT FROM NULL",
        "(checks.heat + checks.noise) IS DISTINCT FROM 0",
        "COALESCE(checks.state, 'ok') IS DISTINCT FROM 'ok'",
        "NOT (checks.heat > 10)",
        "NOT (checks.heat IS NULL)",
        "checks.heat > checks.noise",
        "checks.heat - checks.noise >= 10",
        "ABS(checks.heat) > 2 * checks.noise",
        "checks.state LIKE 'W%'",
        "checks.made_at >= TIMESTAMP '2026-05-02 08:00:00'",
        "checks.made_at < DATE '2026-06-01'",
        "checks.made_at BETWEEN DATE '2026-05-02' AND DATE '2026-05-30'",
        "checks.left_at > checks.made_at",
        "machines.line = 'L2' AND checks.heat = 0",
        "checks.heat > 10 OR (checks.noise < 10 AND checks.turns IS NULL)",
        "(checks.heat + checks.noise) IS NULL",
        "checks.heat / checks.turns IN (10, 5)",
        "COALESCE(checks.state, 'ok') = 'ok'",
        "COALESCE(checks.state, '') = 'ok'",
        "COALESCE(checks.state, 'broken') <> 'ok'",
        "COALESCE(checks.state, 'ok') <> 'ok'",
        "'ok' <> (COALESCE(checks.state, 'ok'))",
        "NOT COALESCE(checks.state, 'ok') = 'ok'",
        "COALESCE(checks.state, 'broken') IN ('ok', 'broken')",
        "COALESCE(checks.state, 'idle') IN ('ok', 'broken')",
        "COALESCE(checks.state, 'idle') NOT IN ('ok', 'broken')",
        "COALESCE(checks.state, 'broken') NOT IN ('ok', 'broken')",
        "COALESCE(checks.state, 'broken') NOT IN ('broken')",
        "COALESCE(checks.state, 'z') > 'ok'",
        "COALESCE(checks.state, 'a') > 'b'",
        "NOT (COALESCE(checks.state, 'ok') = 'ok' AND checks.turns IS NULL)",
        "CASE COALESCE(checks.state, 'ok') WHEN 'ok' THEN 1 WHEN 'Worn' THEN 2 ELSE 3 END = 1",
    ],
)
def test_the_rows_of_a_condition_are_those_the_sql_keeps(sql):
    assert kept(sql) == {r[0] for r in raw(f"SELECT checks.check_id {FROM_ALL} WHERE {sql}")}


def test_a_row_of_no_value_read_as_another_is_as_the_plain_condition_has_it():
    """2026-12-27: "a day with no state is idle", written so, was told to be a text where a
    number is computed, and a calculation written right was not kept."""
    read = Reader(PLANT).rows
    assert read("COALESCE(checks.state, 'idle') <> 'ok'") == read("checks.state <> 'ok'")
    assert read("COALESCE(checks.state, 'idle') NOT IN ('ok', 'Worn')") == read(
        "checks.state NOT IN ('ok', 'Worn')"
    )
    assert read("COALESCE(checks.state, 'idle') = 'ok'") == read("checks.state = 'ok'")
    for never in ("COALESCE(checks.state, 'idle') IS NULL", "COALESCE(checks.state, '') IS NULL"):
        with pytest.raises(NotRead, match="never missing"):
            read(never)
    # A number is no text, nor is another column one: told as before.
    for other in ("COALESCE(checks.turns, 'none')", "COALESCE(checks.state, checks.stopped)"):
        with pytest.raises(NotRead, match="is text where a number is computed"):
            read(f"{other} = 'ok'")


def test_what_is_not_so_keeps_the_rows_nothing_is_said_of():
    """As a complement does wherever a spec leaves rows out: SQL drops them in silence."""
    assert kept("checks.state <> 'ok'") == {"c2", "c3", "c4"}
    assert kept("checks.state NOT IN ('ok', 'Worn')") == {"c3", "c4"}
    assert kept("checks.state NOT LIKE 'W%'") == {"c1", "c3", "c4", "c5"}
    assert kept("NOT checks.state LIKE 'W%'") == {"c1", "c3", "c4", "c5"}
    assert kept("NOT (checks.state NOT LIKE 'W%')") == {"c2"}
    assert kept("NOT (checks.passed AND checks.heat > 10)") == {"c2", "c3", "c4", "c5"}


@pytest.mark.parametrize(
    "sql",
    [
        "checks.turns <> 0",
        "0 <> checks.heat",
        "NOT checks.heat = 0.0",
        "checks.heat NOT IN (0, 30)",
        "checks.turns NOT IN (0)",
        "CAST(checks.turns AS DOUBLE) <> 0 OR checks.state = 'broken'",
        "checks.heat <> 0 AND checks.noise <> 0",
    ],
)
def test_a_number_that_is_not_none_is_one_as_the_sql_has_it(sql):
    """2026-12-27: rows with no number written were taken for rows with some."""
    assert kept(sql) == {r[0] for r in raw(f"SELECT checks.check_id {FROM_ALL} WHERE {sql}")}


def test_a_value_that_is_a_name_is_another_by_its_name():
    """A row with none is of the others, 0 being what one of them is called."""
    assert kept("checks.turns <> 3") == {"c2", "c3", "c4", "c5"}
    for text in ("", "none"):  # no number at all: what a question of the column is refused by
        said = Reader(PLANT).rows(f"checks.turns <> '{text}'")
        assert isinstance(said, Condition) and (said.op, said.value) == ("!=", text)
    none = {"0": ValueLabel(meaning="none")}
    named = none | {"1": ValueLabel(meaning="begun")}
    for known, name in (
        ({"role": "code"}, True),
        ({"role": "identifier"}, True),
        ({"type": "string"}, True),
        ({"value_labels": named}, True),
        ({"value_labels": none}, False),  # what a document calls no number, and no list of codes
    ):
        turns = [c.model_copy(update=known) if c.name == "turns" else c for c in CHECKS.columns]
        view = snapshot([CHECKS.model_copy(update={"columns": turns})])
        for sql in ("checks.turns <> 0", "checks.turns NOT IN (0, 3)"):
            assert isinstance(Reader(view).rows(sql), Condition) is name
        assert isinstance(Reader(view).rows("checks.turns = 0"), Condition)


def test_a_value_is_the_one_its_column_holds():
    folded = Reader(PLANT).rows("UPPER(checks.state) IN ('OK', 'WORN')")
    assert isinstance(folded, Condition) and folded.value == ["ok", "Worn"]
    said = Reader(PLANT).rows("checks.stopped = TRUE")
    assert isinstance(said, Condition) and said.value == "Yes"


# ---- aggregates ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "as_run"),
    [
        ("SUM(checks.heat)", None),
        ("AVG(checks.heat * 2 - checks.noise)", None),
        ("AVG(checks.heat) FILTER (WHERE checks.state = 'ok')", None),
        ("AVG(CASE WHEN checks.state = 'ok' THEN checks.heat END)", None),
        ("SUM(CASE WHEN checks.heat > 10 THEN checks.heat ELSE 1 END)", None),
        ("SUM(CASE WHEN checks.passed THEN 1 ELSE 0 END)", None),
        ("AVG(CASE WHEN checks.heat > 10 THEN 1 ELSE 0 END)", None),
        ("COUNT(CASE WHEN checks.heat > 10 THEN 1 END)", None),
        ("COUNT(CASE WHEN checks.heat > 10 THEN checks.noise END)", None),
        ("COUNT_IF(checks.heat > 10 AND checks.passed)", None),
        ("COUNT(checks.noise)", None),
        ("COUNT(DISTINCT checks.machine_id)", None),
        ("COUNT(DISTINCT CASE WHEN checks.passed THEN checks.machine_id END)", None),
        ("COUNT(checks.*)", "COUNT(*)"),
        ("COUNT(*) FILTER (WHERE checks.passed)", None),
        (
            "COUNT(checks.*) FILTER (WHERE machines.line = 'L2')",
            "COUNT(*) FILTER (WHERE machines.line = 'L2')",
        ),
        ("SUM(checks.heat / NULLIF(machines.rated, 0))", None),
        ("MAX(GREATEST(checks.heat, checks.noise))", None),
        ("MIN(ABS(checks.heat - 3))", None),
        ("MAX_BY(checks.heat, checks.left_at)", None),
        ("AVG(DATE_DIFF('minute', checks.made_at, checks.left_at))", None),
        (
            "CAST(SUM(checks.turns) AS DOUBLE) / COUNT(checks.*)",
            "SUM(checks.turns) * 1.0 / COUNT(*)",
        ),
        ("SUM(checks.heat) / NULLIF(SUM(checks.noise), 0)", None),
        ("MAX(checks.heat) - MIN(checks.heat)", None),
        ("SUM(checks.heat) + SUM(checks.noise)", None),
        ("COALESCE(SUM(checks.heat), 0)", None),
        # More than one operation, or a number among the figures: a formula of them.
        (
            "100.0 * COUNT(*) FILTER (WHERE checks.passed) / NULLIF(COUNT(checks.*), 0)",
            "100.0 * COUNT(*) FILTER (WHERE checks.passed) / NULLIF(COUNT(*), 0)",
        ),
        ("(AVG(checks.heat) + AVG(checks.noise)) / 2", None),
        ("AVG(checks.heat) + AVG(checks.noise)", None),
        ("SUM(checks.heat) + MAX(checks.noise)", None),
        ("AVG(checks.heat) * 0.5 + AVG(checks.noise) * 0.3 - MAX(checks.turns) * 0.2", None),
        (
            "SUM(checks.heat) / (SUM(checks.noise) - SUM(checks.noise))",
            "SUM(checks.heat) / NULLIF(SUM(checks.noise) - SUM(checks.noise), 0)",
        ),
        ("-SUM(checks.heat)", None),
        ("SUM(checks.heat) * -2", None),
        ("1.0 * (SUM(checks.heat) + MAX(checks.noise) * 1)", None),
        ("COALESCE(SUM(checks.heat), 0) * CAST(COUNT(checks.noise) AS DOUBLE)", None),
        ("AVG(checks.heat * 2) - 1", None),
        (
            "(MAX(checks.heat) - MIN(checks.heat)) / (MAX(checks.noise) - MIN(checks.noise))",
            None,
        ),
        # How far apart they lie, by how many there are or by one less.
        ("VAR_POP(checks.heat)", None),
        ("VAR_SAMP(checks.heat)", None),
        ("STDDEV_POP(checks.heat) FILTER (WHERE checks.heat >= 0)", None),
        ("STDDEV_SAMP(CASE WHEN checks.heat >= 0 THEN checks.heat END)", None),
        ("STDDEV_POP(checks.heat * 2 - checks.noise)", None),
        ("VAR_SAMP(CAST(checks.turns AS DOUBLE))", None),
        ("VAR_POP(DATE_DIFF('minute', checks.made_at, checks.left_at))", None),
        ("STDDEV_POP(checks.heat) / NULLIF(AVG(checks.heat), 0) * 100", None),
        ("(MAX(checks.heat) - AVG(checks.heat)) / STDDEV_SAMP(checks.heat)", None),
        # The names SQL has for a sample's beside its own.
        ("VARIANCE(checks.heat)", None),
        ("STDDEV(checks.heat)", None),
        # The square root of a variance.
        ("SQRT(VAR_POP(checks.heat))", None),
        ("SQRT(CAST(VAR_SAMP(checks.heat) FILTER (WHERE checks.heat >= 0) AS DOUBLE))", None),
        ("SQRT(VARIANCE(checks.heat)) / AVG(checks.heat)", None),
    ],
)
def test_an_aggregate_is_what_the_sql_gives(sql, as_run):
    measures = Reader(PLANT).figures([("n", sql)])
    [row] = run(PLANT, QuerySpec(answerable=True, measures=measures), ROWS)
    [(expected,)] = raw(f"SELECT CAST({as_run or sql} AS DOUBLE) {FROM_ALL}")
    assert row[-1] == pytest.approx(expected)


def test_a_measure_is_made_of_those_before_it_by_their_names():
    written = [
        ("Heat of all", "SUM(checks.heat)"),
        ("Moves made", "COUNT(moves.*)"),
        ("Checks (n)", "COUNT(checks.*)"),
        ("Machines", "COUNT(machines.*)"),
        ("Mean", '"Checks (n)" / "machines"'),
    ]
    measures = Reader(PLANT).figures(written)
    # What nothing of the last is made of is left out, and it stays the last.
    assert [m.label for m in measures] == ["Checks (n)", "Machines", "Mean"]
    assert run(PLANT, QuerySpec(answerable=True, measures=measures), ROWS)[0][-1] == pytest.approx(
        5 / 3
    )
    # One written again in place is the one it is.
    again = Reader(PLANT).figures(
        [("Heat", "SUM(checks.heat)"), ("n", 'SUM(checks.heat) / "Heat"')]
    )
    assert (len(again), again[1].derive.of, again[1].derive.other) == (2, 0, 0)


def test_two_measures_and_one_operation_are_the_figure_a_spec_has_for_it():
    """A total or a count added to another is a sum; an average is no figure to add up, so
    adding one is a formula, as a number beside a measure and a second operation are."""
    made = {
        "SUM(checks.heat) / COUNT(checks.*)": "ratio",
        "MAX(checks.heat) - AVG(checks.heat)": "difference",
        "SUM(checks.heat) + COUNT(checks.*)": "sum",
        "AVG(checks.heat) + SUM(checks.heat)": "formula",
        "SUM(checks.heat) * COUNT(checks.*)": "formula",
        "SUM(checks.heat) / 2": "formula",
        "SUM(checks.heat) / COUNT(checks.*) * 100": "formula",
        # What SQL needs a 1.0 beside to divide as numbers is the figure by itself.
        "SUM(checks.turns) * 1.0 / COUNT(checks.*)": "ratio",
        "1.0 * SUM(checks.turns) / COUNT(checks.*)": "ratio",
    }
    read = {sql: Reader(PLANT).figures([("n", sql)])[-1].derive for sql in made}
    assert {sql: d.op for sql, d in read.items()} == made
    assert {(d.op == "formula", d.formula is not None) for d in read.values()} == {
        (True, True),
        (False, False),
    }
    [alone] = Reader(PLANT).figures([("n", "1 * SUM(checks.turns) * 1.0")])
    assert (alone.aggregation, alone.column, alone.derive) == ("sum", "turns", None)


def test_a_measure_made_of_one_made_of_others_is_a_formula_of_what_they_are():
    """By its label or written again, a measure before it stands for what it computes."""
    written = [
        ("Passed", "COUNT(*) FILTER (WHERE checks.passed)"),
        ("Checks (n)", "COUNT(checks.*)"),
        ("Pass rate", '"Passed" / "Checks (n)"'),
        ("Noise", "AVG(checks.noise)"),
        ("Score", '"Pass rate" * 100 - "Noise"'),
        ("Twice", '("Score" + "Pass rate") * 2'),
    ]
    measures = Reader(PLANT).figures(written)
    # The rate and the score are made of the counts and the average, which are all that is read.
    assert [m.label for m in measures] == ["Passed", "Checks (n)", "Noise", "Twice"]
    twice = measures[-1].derive
    assert (twice.of, twice.reads()) == (0, (0, 1, 2))
    [row] = run(PLANT, QuerySpec(answerable=True, measures=measures), ROWS)
    rate = row[0] / row[1]
    assert row[-1] == pytest.approx((rate * 100 - row[2] + rate) * 2)
    # The numbers written are kept as they are written, to be held to the words.
    reader = Reader(PLANT)
    reader.figures(written)
    assert {float(x) for x in reader.numbers} == {100.0, 2.0}


def test_a_figure_of_no_measure_and_a_divisor_made_none_by_another_number():
    with pytest.raises(NotRead, match="from no measure"):
        Reader(PLANT).figures([("n", "2 * 3 + 1")])
    # NULLIF(x, 0) is the division's own rule; no value where x is 5 is another figure.
    for below in ("NULLIF(SUM(checks.noise), 5)", "NULLIF(COUNT(checks.*), SUM(checks.turns))"):
        with pytest.raises(NotComputed):
            Reader(PLANT).figures([("n", f"SUM(checks.heat) / {below}")])


def test_the_rows_an_aggregate_is_of_are_those_each_other_table_is_reached_from():
    [load] = Reader(PLANT).figures([("n", "SUM(machines.rated * checks.turns)")])
    assert load.table == "plant.checks"
    [far] = Reader(PLANT).figures([("n", "SUM(checks.noise) FILTER (WHERE machines.line = 'L1')")])
    assert (far.table, far.column) == ("plant.checks", "noise")
    with pytest.raises(NotRead, match="from a row of none of them"):
        Reader(PLANT).figures([("n", "SUM(checks.heat * moves.metres)")])
    with pytest.raises(NotRead, match="COUNT\\(table"):
        Reader(PLANT).figures([("n", "COUNT(*)")])


@pytest.mark.parametrize(
    ("sql", "aggregation"),
    [
        ("MEDIAN(checks.heat)", "median"),
        ("APPROX_PERCENTILE(checks.heat, 0.9)", "p90"),
        ("PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY checks.heat)", "p95"),
        ("MIN_BY(checks.heat, checks.made_at)", "first"),
        ("VARIANCE(checks.heat)", "var_samp"),
        ("STDDEV(checks.heat)", "stddev_samp"),
        ("SQRT(VAR_POP(checks.heat))", "stddev_pop"),
        ("SQRT(VAR_SAMP(checks.heat))", "stddev_samp"),
    ],
)
def test_an_aggregate_a_spec_names_otherwise(sql, aggregation):
    [measure] = Reader(PLANT).figures([("n", sql)])
    assert (measure.aggregation, measure.column) == (aggregation, "heat")


def test_the_square_root_of_a_variance_before_it_is_the_deviation_of_its_values():
    """By its name, as written again; and the root of any other figure is what no spec has."""
    written = [("Spread", "VAR_SAMP(checks.heat)"), ("Deviation", 'SQRT("Spread")')]
    [deviation] = Reader(PLANT).figures(written)
    assert (deviation.label, deviation.aggregation) == ("Deviation", "stddev_samp")
    both = Reader(PLANT).figures([*written, ("n", '"Deviation" / "Spread"')])
    assert [m.aggregation for m in both] == ["var_samp", "stddev_samp", None]
    for sql in ("SQRT(AVG(checks.heat))", "SQRT(STDDEV_POP(checks.heat))", 'SQRT("Mean")'):
        with pytest.raises(NotComputed, match="SQRT"):
            Reader(PLANT).figures([("Mean", "AVG(checks.heat)"), ("n", sql)])


def test_the_numbers_of_a_variances_own_formula_are_written_by_its_name():
    """The 2 of "the mean of (x - mean)^2", and of a sample the 1 of "n - 1"."""
    for sql, numbers in (("VAR_POP(checks.heat)", {2}), ("STDDEV(checks.heat)", {1, 2})):
        read = Reader(PLANT)
        read.figures([("n", sql)])
        assert ({float(n) for n in read.numbers}, read.free) == (numbers, set())


# ---- names ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "named"),
    [
        ("checks.heat", ("plant.checks", "heat")),
        ("plant.checks.heat", ("plant.checks", "heat")),
        ('"plant.checks"."heat"', ("plant.checks", "heat")),
        ("Checks.HEAT", ("plant.checks", "heat")),
        ("`checks`.`heat`", ("plant.checks", "heat")),
        ("heat", ("plant.checks", "heat")),
        ("moves.load.kilos", ("yard.moves", "load.kilos")),
        ("moves.load.parts[0].kilos", ("yard.moves", "load.parts[0].kilos")),
        ('moves."load.parts[0].kilos"', ("yard.moves", "load.parts[0].kilos")),
        ("CAST(moves.load ->> 'kilos' AS DOUBLE)", ("yard.moves", "load.kilos")),
        (
            "CAST(JSON_EXTRACT_SCALAR(moves.load, '$.kilos') AS DOUBLE)",
            ("yard.moves", "load.kilos"),
        ),
        ("JSON_EXTRACT(moves.load, '$.parts[0].kilos')", ("yard.moves", "load.parts[0].kilos")),
    ],
)
def test_a_column_is_found_however_sql_writes_its_name(sql, named):
    column = Reader(PLANT).number(sql).column
    assert column is not None and (column.table, column.column) == named


def test_a_name_that_is_no_one_column_is_told_with_those_near_it():
    with pytest.raises(NotRead, match=r"checks\.heatt: is it checks\.heat"):
        Reader(PLANT).number("checks.heatt * 2")
    with pytest.raises(NotRead, match=r"moves\.kilos: is it moves\.load\.kilos"):
        Reader(PLANT).number("moves.kilos")
    with pytest.raises(NotRead, match="several tables: write which"):
        Reader(PLANT).rows("machine_id = 'm1'")
    # Two tables of one name are told apart by their databases, and only so.
    other = MACHINES.model_copy(update={"id": "yard.machines", "database": "yard"})
    two = snapshot([CHECKS, MACHINES, other])
    assert Reader(two).number("yard.machines.rated").column.table == "yard.machines"
    with pytest.raises(NotRead, match="several tables"):
        Reader(two).number("machines.rated")


def test_a_table_the_words_choose_a_relation_to_is_named_for_it():
    start = Through(name="origin", table="machines", via=[FROM.id], said="")
    end = Through(name="target", table="plant.machines", via=["to"], said="")
    figure = Reader(PLANT, [start, end]).number("target.rated - origin.rated")
    assert [x.column for x in (figure.left, figure.right)] == [
        ColumnRef(table="plant.machines", column="rated", via=[by]) for by in ("to", FROM.id)
    ]


# ---- what is told, and what is not computed ------------------------------------------


@pytest.mark.parametrize(
    ("kind", "sql", "told"),
    [
        ("number", "", "not one SQL expression"),
        ("number", "checks.heat +", "not one SQL expression"),
        ("number", "SELECT AVG(checks.heat) FROM checks", "no SELECT"),
        ("number", "'much'", "is text"),
        ("number", "NULL", "NULL stands only"),
        ("number", "ROUND(checks.heat, 2)", "unrounded"),
        ("number", "checks.heat ^ 2", "POWER"),
        ("number", "LOG(checks.heat)", "takes its base before the number"),
        ("number", "SUM(checks.heat)", "of many rows"),
        ("number", "CASE WHEN checks.heat > 1 THEN NULL END", "no row a number"),
        ("rows", "checks.heat", "no condition"),
        ("rows", "TRUE", "no condition"),
        ("rows", "checks.heat = NULL", "IS NULL"),
        ("figures", "checks.heat", "a value of one row"),
        ("figures", '"Not one before" / 2', "no measure before it has the label"),
    ],
)
def test_what_is_no_calculation_is_told(kind, sql, told):
    with pytest.raises(NotRead, match=told):
        read(kind, sql)


def read(kind: str, sql: str):
    reader = Reader(PLANT)
    return reader.figures([("n", sql)]) if kind == "figures" else getattr(reader, kind)(sql)


@pytest.mark.parametrize(
    ("kind", "sql"),
    [
        ("number", "LN(LN(LN(LN(LN(checks.heat)))))"),  # one within another so many times
        ("number", "COALESCE(EXP(checks.heat), 0)"),  # which rows have none is no condition
        ("number", "COALESCE(POWER(checks.heat, 0.3), 0)"),
        ("number", "SIN(checks.heat)"),
        ("number", "FLOOR(checks.heat)"),
        ("number", "CAST(checks.heat AS INTEGER)"),
        ("number", "checks.turns % 2"),
        ("number", "DATE_DIFF('quarter', DATE(checks.made_at), DATE(checks.left_at))"),
        ("number", "RANK() OVER (ORDER BY checks.heat)"),
        ("number", " + ".join(["checks.heat * checks.noise"] * 40)),
        ("rows", "DATE_DIFF('week', DATE(checks.made_at), DATE(checks.left_at)) <= 30"),
        ("rows", "checks.left_at > checks.made_at + INTERVAL '1' MONTH"),
        ("rows", "checks.heat > (SELECT AVG(heat) FROM checks)"),
        ("rows", "REGEXP_LIKE(checks.state, 'o.*')"),
        ("figures", "SUM(DISTINCT checks.heat)"),
        ("figures", "VAR_POP(DISTINCT checks.heat)"),
        ("figures", "STDDEV_SAMP(1)"),
        ("figures", "COUNT(DISTINCT CONCAT(checks.state, '-', UPPER(checks.machine_id)))"),
        ("figures", "SUM(checks.heat) OVER (PARTITION BY checks.machine_id)"),
        ("figures", "APPROX_PERCENTILE(checks.heat, 0.33)"),
    ],
)
def test_an_operation_no_spec_computes_is_said_as_it_is_written(kind, sql):
    with pytest.raises(NotComputed) as lacking:
        read(kind, sql)
    assert lacking.value.operation


@pytest.mark.parametrize(
    ("recorded", "whole"),
    [
        (["12", "40", "7"], True),
        (["12.0", "40"], True),
        (["-3", "0"], True),
        (["12.5", "40"], False),  # a cast rounds it: 12.5 is not the document's 13
        (["12", "4e1"], False),
        ([], False),
    ],
)
def test_a_json_number_cast_to_a_whole_one_is_itself_only_where_its_values_are_whole(
    recorded, whole
):
    """2026-12-25: a document's `(profile->>'followers')::int` was written as a cast, and what
    only reads the field's text as a number was asked of a person as an operation."""
    field = JsonField(path=["kilos"], kind="number", seen=3, values=recorded)
    load = column("load", "string", "attribute").model_copy(update={"json_fields": [field]})
    key = column("move_id", "string", "identifier")
    view = with_field_columns(snapshot([table("yard.moves", [key, load])]))
    for sql in ("CAST(moves.load ->> 'kilos' AS INTEGER)", "moves.load.kilos::int"):
        if whole:
            of = Reader(view).number(sql).column
            assert of is not None and of.column == "load.kilos"
        else:
            with pytest.raises(NotComputed):
                Reader(view).number(sql)
    # As it is, and as a number with its fraction, it is the field whatever it holds.
    for sql in ("moves.load ->> 'kilos'", "CAST(moves.load ->> 'kilos' AS DOUBLE)"):
        of = Reader(view).number(sql).column
        assert of is not None and of.column == "load.kilos"


# ---- a number of each thing ----------------------------------------------------------

HEAT = "EACH(checks.machine_id, AVG(checks.heat))"


def limits(sql: str) -> list[tuple]:
    """What each limit of a condition holds: the aggregate, its column, how and by what."""
    found = []
    for one in Reader(PLANT).things(sql)[1]:
        [m] = one.of.measures
        assert (one.of.by.table, one.of.by.column) == ("plant.checks", "machine_id")
        found.append((m.aggregation, m.column, one.op, one.value))
    return found


@pytest.mark.parametrize(
    ("sql", "held"),
    [
        (f"{HEAT} > 80", [("avg", "heat", ">", 80)]),
        (f"80 < {HEAT}", [("avg", "heat", ">", 80)]),
        (f"CAST({HEAT} AS DOUBLE) >= 80.5", [("avg", "heat", ">=", 80.5)]),
        (f"{HEAT} BETWEEN 5 AND 10", [("avg", "heat", ">=", 5), ("avg", "heat", "<=", 10)]),
        (f"NOT ({HEAT} > 80)", [("avg", "heat", "<=", 80)]),
        (f"{HEAT} IS NOT NULL", [("count", "heat", ">", 0)]),
        ("EACH(checks.machine_id, MAX(checks.made_at)) IS NULL", [("count", "made_at", "=", 0)]),
        ("COALESCE(EACH(checks.machine_id, COUNT(*)), 0) = 0", [("count", None, "=", 0)]),
        (
            f"{HEAT} > 80 AND (EACH(checks.machine_id, COUNT(checks.*)) >= 3)",
            [("avg", "heat", ">", 80), ("count", None, ">=", 3)],
        ),
    ],
)
def test_a_limit_on_a_number_of_each_thing_is_read_apart_from_the_rest(sql, held):
    assert limits(sql) == held


@pytest.mark.parametrize(
    ("sql", "of"),
    [
        # The rows of the column they are gathered by, or of those its conditions read, one of
        # which leads to the other.
        ("EACH(checks.machine_id, COUNT(*))", "plant.checks"),
        ("EACH(machines.machine_id, COUNT(*))", "plant.machines"),
        ("EACH(checks.machine_id, COUNT(*) FILTER (WHERE machines.line = 'L1'))", "plant.checks"),
        ("EACH(machines.machine_id, COUNT(*) FILTER (WHERE checks.heat > 5))", "plant.checks"),
        ("EACH(machines.machine_id, SUM(checks.heat) / COUNT(*))", "plant.checks"),
    ],
)
def test_rows_counted_by_no_table_are_those_gathered(sql, of):
    reader = Reader(PLANT)
    reader.figures([("n", f"MAX({sql})")])
    assert reader.over is not None
    assert {m.table for m in reader.over.measures if m.derive is None} == {of}
    with pytest.raises(NotRead, match="says no table"):
        Reader(PLANT).figures([("n", "COUNT(*)")])


@pytest.mark.parametrize(
    ("sql", "so"),
    [("= 0", True), ("> 0", True), ("< 1", True), (">= 1", True), ("> 1", False), ("= 1", False)],
)
def test_a_limit_that_says_only_that_there_is_one_or_none_is_told_from_a_number(sql, so):
    _, [limit] = Reader(PLANT).things(f"EACH(checks.machine_id, COUNT(checks.*)) {sql}")
    assert any_or_none(limit) is so
    # Of a total it is a number as any other.
    _, [limit] = Reader(PLANT).things(f"EACH(checks.machine_id, SUM(checks.heat)) {sql}")
    assert not any_or_none(limit)


def test_what_stands_with_a_limit_is_a_condition_of_its_own():
    own, [limit] = Reader(PLANT).things(
        f"(machines.line = 'L1' AND machines.rated > 5) AND {HEAT} > 80"
    )
    assert own == Reader(PLANT).rows("machines.line = 'L1' AND machines.rated > 5")
    assert limit.value == 80 and limit.of.ever == ""
    # With none, a condition is what it is read as by itself.
    for sql in ("checks.heat > 5", "checks.heat > 5 AND (checks.noise < 3 OR checks.turns = 2)"):
        assert Reader(PLANT).things(sql) == (Reader(PLANT).rows(sql), [])
    some = "EACH(checks.machine_id, COUNT(checks.*) FILTER (WHERE checks.heat > 9)) >= 2"
    _, [limit] = Reader(PLANT).things(some)
    [only] = limit.of.measures[0].filters
    assert isinstance(only, Condition) and (only.column, only.op, only.value) == ("heat", ">", "9")
    # The words that have every row count, whenever it is of, stand after the aggregate.
    said = "EACH(checks.machine_id, COUNT(checks.*), 'never yet so far') = 0"
    assert Reader(PLANT).things(said)[1][0].of.ever == "never yet so far"


def places(rows) -> object:
    """A condition as it holds: the place of each limit it holds a thing's number to, among the
    others of the row, all of a list or what a word says of one."""
    if isinstance(rows, Condition):
        return f"{rows.column} {rows.op} {rows.value}"
    if rows.thing_rows is not None:
        return limit_of(rows.thing_rows)
    [(kind, items)] = [(k, v) for k in ("all_of", "any_of", "none_of") if (v := getattr(rows, k))]
    return {kind: [places(x) for x in items]}


L1 = "machines.line = 'L1'"
CALM = "EACH(checks.machine_id, MIN(checks.noise))"


@pytest.mark.parametrize(
    ("sql", "own", "held"),
    [
        # One of the two is enough.
        (f"{HEAT} > 80 OR {L1}", {"any_of": [0, "line = L1"]}, ["heat > 80"]),
        (f"{HEAT} > 80 OR {CALM} < 5", {"any_of": [0, 1]}, ["heat > 80", "noise < 5"]),
        # What each thing passes stands beside a group as before, and has no place in it.
        (
            f"({CALM} < 5 OR {L1}) AND {HEAT} > 80",
            {"any_of": [0, "line = L1"]},
            ["noise < 5", "heat > 80"],
        ),
        (
            f"{HEAT} > 80 AND machines.rated > 9 AND ({CALM} < 5 OR {L1})",
            {"all_of": ["rated > 9", {"any_of": [1, "line = L1"]}]},
            ["heat > 80", "noise < 5"],
        ),
        # A range is its two ends, and outside of one is past either.
        (
            f"{HEAT} BETWEEN 5 AND 10 OR {L1}",
            {"any_of": [{"all_of": [0, 1]}, "line = L1"]},
            ["heat >= 5", "heat <= 10"],
        ),
        (f"NOT ({HEAT} BETWEEN 5 AND 10)", {"any_of": [0, 1]}, ["heat < 5", "heat > 10"]),
        (f"NOT (NOT ({HEAT} BETWEEN 5 AND 10))", None, ["heat >= 5", "heat <= 10"]),
        # What is so of none, and of one of a group, is as it is of a number of the row.
        (f"NOT ({HEAT} > 80 OR {L1})", {"none_of": [0, "line = L1"]}, ["heat > 80"]),
        (
            f"NOT ({HEAT} > 80 AND {CALM} < 5)",
            {"none_of": [{"all_of": [0, 1]}]},
            ["heat > 80", "noise < 5"],
        ),
        (f"{L1} OR NOT ({HEAT} > 80)", {"any_of": ["line = L1", 0]}, ["heat <= 80"]),
        (f"{L1} OR {HEAT} IS NULL", {"any_of": ["line = L1", 0]}, ["heat = 0"]),
        (f"{L1} OR 80 < {HEAT}", {"any_of": ["line = L1", 0]}, ["heat > 80"]),
    ],
)
def test_a_limit_among_other_conditions_stands_in_its_place(sql, own, held):
    """ "Three stays or more, or a key of its own": what a thing's rows come to is one of the
    conditions of the thing, and is held where it was written."""
    rows, found = Reader(PLANT).things(sql)
    assert (rows is None) == (own is None) and (own is None or places(rows) == own)
    assert [f"{x.of.measures[-1].column} {x.op} {x.value:g}" for x in found] == held


def test_the_condition_of_a_class_holds_each_of_its_limits_in_its_place():
    """Of classes each limit is one among those of its class, one by itself too; the places go on
    from one class to the next."""
    reader = Reader(PLANT)
    assert places(reader.among(f"{HEAT} > 80")) == 0
    assert places(reader.among(f"{HEAT} > 60 AND {L1}")) == {"all_of": [1, "line = L1"]}
    assert places(reader.among(L1)) == "line = L1"
    assert [(x.op, x.value) for x in reader.limits] == [(">", 80), (">", 60)]
    # Elsewhere such a number is no condition of a row.
    with pytest.raises(NotComputed, match="EACH"):
        reader.rows(f"{HEAT} > 80")


@pytest.mark.parametrize(
    "sql",
    [
        # Which rows are gathered asks nothing of another thing's, nor does what a row comes to.
        "EACH(checks.machine_id, COUNT(checks.*) FILTER (WHERE "
        "EACH(moves.from_machine, COUNT(moves.*)) > 3)) > 2",
        f"CASE WHEN {HEAT} > 80 THEN 1 ELSE 0 END = 1",
        f"{HEAT} > machines.rated",
        f"{HEAT} > EACH(moves.from_machine, AVG(moves.metres))",
    ],
)
def test_what_no_limit_is_is_none_among_other_conditions(sql):
    with pytest.raises(NotComputed, match=r"EACH|CASE WHEN \(AVG"):
        Reader(PLANT).things(f"{L1} OR {sql}")
    with pytest.raises(NotComputed, match=r"EACH|CASE WHEN \(AVG"):
        Reader(PLANT).among(sql)


@pytest.mark.parametrize(
    "sql",
    [
        # Beside a value of the thing's own row.
        f"{HEAT} > machines.rated",
        f"{HEAT} / machines.rated > 2",
        # Of two things, of rows that count by other words, and of two tables'.
        f"{HEAT} > EACH(moves.from_id, AVG(moves.metres))",
        f"{HEAT} - EACH(checks.machine_id, MIN(checks.heat), 'ever since') > 3",
        "EACH(machines.machine_id, SUM(checks.heat)) > EACH(machines.machine_id, COUNT(moves.*))",
        f"{HEAT} BETWEEN 5 AND EACH(checks.machine_id, AVG(checks.noise))",
        "EACH(checks.machine_id, MAX(EACH(checks.check_id, SUM(checks.heat)))) > 3",
        # Of the rows of two tables, and of the one row picked among a thing's.
        "EACH(machines.machine_id, SUM(checks.heat) / COUNT(moves.*)) > 3",
        "EACH(checks.machine_id, MAX_BY(checks.heat, checks.made_at)) > 3",
        # Of more figures than a spec has room for.
        "EACH(checks.machine_id, "
        + " + ".join(f"SUM(checks.heat) FILTER (WHERE checks.turns = {n})" for n in range(17))
        + ") > 3",
        # A figure the number is made of taken for 0 where it has no value.
        "EACH(checks.machine_id, COALESCE(SUM(checks.heat), 0) + COUNT(checks.*)) > 3",
        # Kept where there is no row, and left out where there are rows and no number.
        "EACH(checks.machine_id, COUNT(checks.*) FILTER (WHERE checks.heat > 1) / (COUNT(checks.*) "
        "FILTER (WHERE checks.heat < 1) - 1)) < 3",
        # Whether what is computed on each row has a value.
        "EACH(checks.machine_id, AVG(checks.heat + checks.noise)) IS NULL",
        "EACH(checks.machine_id, SUM(checks.heat) / COUNT(checks.*)) IS NULL",
        f"COALESCE({HEAT}, 0) IS NULL",
    ],
)
def test_a_condition_no_rows_elsewhere_can_be_held_to_is_not_computed(sql):
    with pytest.raises(NotComputed, match="EACH"):
        Reader(PLANT).things(sql)


NOISE = "EACH(checks.machine_id, AVG(checks.noise))"


@pytest.mark.parametrize(
    ("sql", "number", "held"),
    [
        (f"{HEAT} * 2 > 80", "AVG(checks.heat) * 2", "> 80"),
        (
            "2 * EACH(checks.machine_id, MAX(checks.heat) - MIN(checks.heat)) > 80",
            "2 * (MAX(checks.heat) - MIN(checks.heat))",
            "> 80",
        ),
        (f"80 >= 2 * ({HEAT} - {NOISE})", "2 * (AVG(checks.heat) - AVG(checks.noise))", "<= 80"),
        (
            f"{HEAT} / ({HEAT} - {NOISE}) > 3",
            "AVG(checks.heat) / (AVG(checks.heat) - AVG(checks.noise))",
            "> 3",
        ),
        (
            f"COALESCE({HEAT} - {NOISE}, 0) < 5",
            "COALESCE(AVG(checks.heat) - AVG(checks.noise), 0)",
            "< 5",
        ),
        # One of them against the other: what is between the two, against 0.
        (f"{HEAT} > {NOISE}", "AVG(checks.heat) - AVG(checks.noise)", "> 0"),
        (f"{HEAT} < {NOISE} + 5", "AVG(checks.heat) - (AVG(checks.noise) + 5)", "< 0"),
        (f"NOT {HEAT} - 1 < 3 * {NOISE}", "AVG(checks.heat) - 1 - 3 * AVG(checks.noise)", ">= 0"),
        # By the words that have every row count, where all of them stand on those.
        (
            f"{HEAT[:-1]}, 'ever since') = 2 * {NOISE[:-1]}, 'ever since')",
            "AVG(checks.heat) - 2 * AVG(checks.noise), 'ever since'",
            "= 0",
        ),
    ],
)
def test_what_is_made_of_numbers_of_one_thing_is_a_number_of_it(sql, number, held):
    def unnamed(one: Limit) -> Limit:
        measures = [m.model_copy(update={"label": ""}) for m in one.of.measures]
        of = one.of.model_copy(update={"measures": measures, "sql": ""})
        return one.model_copy(update={"of": of})

    reader, alone = Reader(PLANT), Reader(PLANT)
    own, [limit] = reader.things(sql)
    _, [one] = alone.things(f"EACH(checks.machine_id, {number}) {held}")
    assert own is None and unnamed(limit) == unnamed(one)
    # The 0 two of them are held against is no number the words have to say, however written.
    said = [x.numbers - x.free for x in (reader, alone)]
    assert said[0] == said[1] and (Decimal(0) in said[0]) is ("COALESCE" in sql)


def test_a_limit_of_0_is_left_unsaid_only_by_what_is_between_two_numbers():
    for number in ("AVG(checks.heat)", "AVG(checks.heat) - 5", "SUM(checks.heat) / COUNT(*)"):
        reader = Reader(PLANT)
        reader.things(f"EACH(checks.machine_id, {number}) > 0")
        assert Decimal(0) in reader.numbers - reader.free


def test_what_each_thing_comes_to_is_made_of_figures_of_its_rows_as_a_measure_is():
    def of(sql: str) -> list[Measure]:
        _, [limit] = Reader(PLANT).things(f"EACH(checks.machine_id, {sql}) > 80")
        return limit.of.measures

    [mean] = of("AVG(checks.heat + checks.noise)")
    assert (
        mean
        == Reader(PLANT).figures(
            [("AVG(checks.heat + checks.noise)", "AVG(checks.heat + checks.noise)")]
        )[0]
    )
    [total, rows, made] = of("CAST(SUM(checks.heat) AS DOUBLE) / NULLIF(COUNT(checks.*), 0)")
    assert [(m.aggregation, m.column) for m in (total, rows)] == [("sum", "heat"), ("count", None)]
    assert made.derive is not None
    assert formula_of(made.derive).model_dump(exclude_none=True) == {
        "op": "/",
        "left": {"measure": 0},
        "right": {"measure": 1},
    }
    for name, sql in (("median", "MEDIAN(checks.heat)"), ("var_samp", "VAR_SAMP(checks.heat)")):
        assert [m.aggregation for m in of(sql)] == [name]
    # The rows it counts by a condition of the row each belongs to, and by one of two.
    [counted] = of("COUNT(checks.*) FILTER (WHERE machines.line = 'L1')")
    assert [c.table for c in counted.filters if isinstance(c, Condition)] == ["plant.machines"]
    [counted] = of("COUNT(checks.*) FILTER (WHERE checks.heat > 1 OR checks.noise > 1)")
    assert [isinstance(c, ConditionTree) for c in counted.filters] == [True]
    # Nothing but 0 is taken for a number there is none of.
    with pytest.raises(NotComputed, match="COALESCE"):
        of("COALESCE(AVG(checks.heat), 5)")


@pytest.mark.parametrize(
    ("sql", "so"),
    [
        ("COUNT(checks.*) < 3", True),
        ("COUNT(checks.*) > 3", False),
        ("AVG(checks.heat) < 3", False),
        # Taken for 0 where there is none, around the number or the EACH, a cast between them.
        ("COALESCE(AVG(checks.heat), 0) < 3", True),
        ("COALESCE(AVG(checks.heat), 0) > 3", False),
        ("COALESCE(CAST(SUM(checks.heat) AS DOUBLE) / COUNT(checks.*), 0) < 3", True),
        # Made of numbers of rows alone, or divided by a number: 0, or what that makes.
        ("COUNT(checks.*) + 2 * COUNT(checks.noise) < 3", True),
        ("COUNT(checks.*) - 5 > -3", False),
        ("COUNT(checks.*) - 5 < -3", True),
        ("(COUNT(checks.*) - COUNT(checks.noise)) / 2 < 3", True),
        ("COALESCE(COUNT(checks.*), 0) - COUNT(checks.noise) < 3", True),
        # A share of no rows is none.
        ("COUNT(checks.noise) * 1.0 / COUNT(checks.*) < 3", False),
        # Not kept with no row, nor with rows and no number.
        ("COUNT(checks.*) / (COUNT(checks.noise) - 1) > 3", False),
    ],
)
def test_whether_a_thing_of_no_row_passes_a_limit(sql, so):
    number, sign, value = sql.rsplit(" ", 2)
    _, [limit] = Reader(PLANT).things(f"EACH(checks.machine_id, {number}) {sign} {value}")
    assert met_by_none(limit) is so


@pytest.mark.parametrize(
    "sql",
    [
        f"COALESCE({HEAT}, 0)",
        f"CAST(COALESCE(CAST({HEAT} AS DOUBLE), 0) AS DECIMAL(9, 2))",
        f"1.0 * COALESCE({HEAT} * 1.0, 0)",
        "EACH(checks.machine_id, COALESCE(AVG(checks.heat), 0))",
        "EACH(checks.machine_id, CAST(COALESCE(AVG(checks.heat), 0.0) AS DOUBLE))",
    ],
)
def test_what_is_taken_for_no_number_is_so_of_the_number_written_either_way(sql):
    _, [limit] = Reader(PLANT).things(f"{sql} < 5")
    [m] = limit.of.measures
    assert (limit.of.zero, m.aggregation, m.column) == (True, "avg", "heat")
    _, [plain] = Reader(PLANT).things(f"{HEAT} < 5")
    assert not plain.of.zero


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        ("EACH(checks.machine_id) > 3", "two things"),
        ("EACH(AVG(checks.heat), checks.machine_id) > 3", "begins with a column"),
        ("EACH(checks.machine_id, checks.heat) > 3", "of one row"),
        ("EACH(checks.machine_id, COUNT(checks.*), checks.heat) = 0", "words, copied"),
        ("EACH(checks.machine_id, COUNT(checks.*), '') = 0", "words, copied"),
        ("EACH(checks.machine_id, COUNT(checks.*)) >= 0", "always so of a number of rows"),
        ("EACH(checks.machine_id, COUNT(checks.*)) < 0", "never so of a number of rows"),
        ("EACH(checks.machine_id, COUNT(checks.*)) = 2.5", "never so of a number of rows"),
        ("EACH(checks.machine_id, COUNT(checks.*)) IS NULL", "a count is never missing"),
        (
            "EACH(checks.machine_id, COUNT(checks.*) - COUNT(checks.noise)) IS NULL",
            "a count is never missing",
        ),
        ("EACH(checks.lane_id, AVG(checks.heat)) > 3", "no column checks.lane_id"),
    ],
)
def test_a_limit_written_wrong_is_told(sql, told):
    with pytest.raises(NotRead, match=told):
        Reader(PLANT).things(sql)


def test_a_figure_of_the_numbers_of_each_thing_reads_them_by_their_places():
    def read(*written: tuple[str, str]):
        reader = Reader(PLANT)
        measures = reader.figures(written)
        assert reader.over is not None
        assert (reader.over.by.table, reader.over.by.column) == ("plant.checks", "machine_id")
        return measures, reader.over.measures

    [again], [most] = read(("n", "AVG(EACH(checks.machine_id, MAX(checks.heat)))"))
    assert (again.table, again.aggregation, again.column) == ("over", "avg", "m0")
    assert (most.table, most.aggregation, most.column) == ("plant.checks", "max", "heat")
    assert most.label == "MAX(checks.heat)"
    # One number read twice stands once; one nothing of the last is made of is left out.
    total = "EACH(checks.machine_id, SUM(checks.heat))"
    measures, numbers = read(
        ("unused", f"SUM({HEAT})"),
        ("most", f"MAX({total})"),
        ("spread", f'"most" - MIN(CAST({total} AS DOUBLE))'),
    )
    assert [(m.aggregation, m.column) for m in measures] == [
        ("max", "m0"),
        ("min", "m0"),
        (None, None),
    ]
    assert [m.aggregation for m in numbers] == ["sum"]
    # One made of two aggregates of its rows, beside another.
    rate = "EACH(checks.machine_id, SUM(checks.heat) / COUNT(checks.*))"
    measures, numbers = read(("n", f"AVG({rate}) / AVG({total})"))
    assert [m.column for m in measures] == ["m2", "m0", None]
    assert [m.aggregation for m in numbers] == ["sum", "count", None]
    # Made of two numbers of each, it is one of it.
    parts = "EACH(checks.machine_id, SUM(checks.heat)) / EACH(checks.machine_id, COUNT(checks.*))"
    for sql in (rate, parts):
        [mean], numbers = read(("n", f"AVG({sql})"))
        assert (mean.aggregation, mean.column) == ("avg", "m2")
        assert [m.aggregation for m in numbers] == ["sum", "count", None]
        assert numbers[-1].derive == Derived(op="ratio", of=0, other=1)
    assert [m.aggregation for m in read(("n", f"AVG({HEAT} * 2)"))[1]] == ["avg", None]
    [added], [m] = read(("n", f"SUM(COALESCE({total}, 0))"))  # none adds nothing
    assert (added.aggregation, m.aggregation) == ("sum", "sum")
    # How far apart the numbers of the things lie, and the average of how far each one's rows do.
    [among], [mean] = read(("n", f"STDDEV_SAMP({HEAT})"))
    assert (among.aggregation, among.column, mean.aggregation) == ("stddev_samp", "m0", "avg")
    [mean], [within] = read(("n", "AVG(EACH(checks.machine_id, VAR_SAMP(checks.heat)))"))
    assert (mean.aggregation, within.aggregation, within.column) == ("avg", "var_samp", "heat")
    # Read alone, no number of each thing is one of all.
    assert Reader(PLANT).figures([("n", "AVG(checks.heat)")]) and Reader(PLANT).over is None


@pytest.mark.parametrize(
    "sql",
    [
        f"AVG({HEAT}) FILTER (WHERE machines.line = 'L1')",
        f"AVG(CASE WHEN checks.heat > 3 THEN {HEAT} END)",
        f"SUM(DISTINCT {HEAT})",
        f"COUNT({HEAT})",
        f"AVG({HEAT} * machines.rated)",
        f"AVG({HEAT} / EACH(moves.from_id, SUM(moves.metres)))",
        f"AVG(COALESCE({HEAT}, 0))",
        "AVG(EACH(checks.machine_id, COALESCE(AVG(checks.heat), 0)))",
        "SUM(EACH(checks.machine_id, COALESCE(SUM(checks.heat), 0) + COUNT(checks.*)))",
        f"AVG({HEAT}) / COUNT(checks.*)",  # counted on other rows
        f"AVG({HEAT}) - AVG(EACH(checks.check_id, SUM(checks.heat)))",
        f"AVG({HEAT}) - AVG(EACH(checks.machine_id, SUM(moves.metres)))",
        "MAX_BY(EACH(checks.machine_id, SUM(checks.heat)), checks.made_at)",
    ],
)
def test_a_figure_no_query_of_each_computes_is_not_computed(sql):
    with pytest.raises(NotComputed):
        Reader(PLANT).figures([("n", sql)])


def test_of_things_none_of_whose_rows_is_kept_a_count_is_none_left_out():
    """SQL has such a thing among those averaged, at 0; a query of each has none."""
    worn = "EACH(checks.machine_id, COUNT(checks.*) FILTER (WHERE checks.state = 'Worn'))"
    for sql in (f"AVG({worn})", f"MIN({worn})", f"MEDIAN({worn})", f"VAR_POP({worn})"):
        with pytest.raises(NotComputed, match="EACH"):
            Reader(PLANT).figures([("n", sql)])
    of_all = "EACH(checks.machine_id, COUNT(checks.*))"
    mean = "EACH(checks.machine_id, AVG(checks.heat) FILTER (WHERE checks.state = 'Worn'))"
    share = worn.replace(")))", ") / COUNT(checks.*))").replace("'))", "') / COUNT(checks.*))")
    for sql in (f"SUM({worn})", f"MAX({worn})", f"AVG({of_all})", f"AVG({mean})", f"AVG({share})"):
        assert Reader(PLANT).figures([("n", sql)])[-1].table == "over"
    # Added up, what is none of a thing of no such row is not; nor is it below what others have.
    left = worn.replace("COUNT(", "5 - COUNT(")
    fewer = worn.replace("COUNT(", "0 - COUNT(")
    for sql in (f"SUM({left})", f"MAX({left})", f"MAX({fewer})"):
        with pytest.raises(NotComputed, match="EACH"):
            Reader(PLANT).figures([("n", sql)])
    assert Reader(PLANT).figures([("n", f"SUM({fewer})")])[-1].table == "over"
    # One with rows and no number, taken for 0, adds nothing; and a count is never missing.
    for sql in (
        "SUM(EACH(checks.machine_id, COALESCE(SUM(checks.heat), 0)))",
        "AVG(EACH(checks.machine_id, COALESCE(COUNT(checks.*), 0) - COUNT(checks.noise)))",
    ):
        assert Reader(PLANT).figures([("n", sql)])[-1].table == "over"


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        (HEAT, "one number for each thing"),
        ("AVG(EACH(checks.machine_id, MAX(checks.heat), 'since it was built'))", "the question's"),
    ],
)
def test_a_figure_of_each_thing_written_wrong_is_told(sql, told):
    with pytest.raises(NotRead, match=told):
        Reader(PLANT).figures([("n", sql)])


def test_where_one_row_s_number_stands_no_number_of_many_does():
    for kind, sql in (("number", HEAT), ("number", f"{HEAT} + 1"), ("rows", f"{HEAT} > 80")):
        with pytest.raises(NotComputed, match="EACH"):
            getattr(Reader(PLANT), kind)(sql)


# ---- there and back ------------------------------------------------------------------


@pytest.mark.parametrize(
    "wrote",
    [
        {"table": "plant.checks", "column": "heat", "op": "between", "value": ["0", "12.5"]},
        {
            "none_of": [
                {"table": "plant.checks", "column": "state", "op": "=", "value": "ok"},
                {"table": "plant.checks", "column": "heat", "op": "is null", "value": ""},
            ]
        },
        {
            "any_of": [
                {"table": "plant.checks", "column": "state", "op": "in", "value": ["ok", "Worn"]},
                {
                    "compared": {
                        "expression": {"column": {"table": "plant.checks", "column": "heat"}},
                        "op": ">",
                        "other": {
                            "op": "*",
                            "left": {"number": 2},
                            "right": {"column": {"table": "plant.checks", "column": "noise"}},
                        },
                    }
                },
            ]
        },
    ],
)
def test_the_sql_of_a_structure_is_read_as_the_structure(wrote):
    rows = TypeAdapter(Condition | ConditionTree).validate_python(wrote)
    names = {t.id: t.name for t in PLANT.tables}
    assert Reader(PLANT).rows(Written(names).rows(rows)) == rows
