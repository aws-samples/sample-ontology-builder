"""An entity's figure counted at another grain than the entity's, read off the direct SQL by
the measured keys and the listed joins (entity_grain): grouped by a column counted to repeat
while a listed join carries a unique key, one table's values summed over the rows a join
repeats them by, a told figure of one table's columns counted over another table's rows.
Nothing is said of a breakdown by an attribute, of a group by the key, nor where the keys
or joins are not known."""

import pytest
from test_query_semantics import column, join, snapshot, table

from core.query.asked_outputs import AskedOutput
from core.query.entity_grain import GRAIN_SAID, repair, unheld
from core.query.told_parts import Told, ToldPart

# Units, each named by a code several of them share (counted to repeat), in regions; their
# readings, each tied to its unit by the unit's key.
UNITS = table(
    "dw.units",
    [
        column("unit_ref", "string", "identifier"),
        column("unit_code", "string", "identifier"),
        column("region", "string", "dimension"),
        column("exposure", "double", "measure"),
        column("clarity", "double", "measure"),
        column("capacity", "double", "measure"),
    ],
    role="dimension",
    key_columns=["unit_ref"],
    key_verified=True,
    counted_not_unique=[["unit_code"]],
)
READINGS = table(
    "dw.readings",
    [
        column("reading_ref", "string", "identifier"),
        column("unit_ref", "string", "identifier"),
        column("amount", "double", "measure"),
    ],
    key_columns=["reading_ref"],
    key_verified=True,
)
SIGNALS = table(
    "dw.signals",
    [
        column("signal_ref", "string", "identifier"),
        column("reading_ref", "string", "identifier"),
    ],
    key_columns=["signal_ref"],
    key_verified=True,
)


def _join(child, parent, *pairs):
    return join(child, parent, *pairs).model_copy(update={"parent_unique": True})


JOINS = [
    _join("dw.readings", "dw.units", ("unit_ref", "unit_ref")),
    _join("dw.signals", "dw.readings", ("reading_ref", "reading_ref")),
]
PLANT = snapshot([UNITS, READINGS, SIGNALS], JOINS)
UNIT_ID = AskedOutput(asked="unit ID", identifier=True, column="Unit ID")

BY_CODE = """
SELECT u.unit_code AS "Unit ID", SUM(r.amount) AS "Total"
FROM dw.readings AS r JOIN dw.units AS u ON r.unit_ref = u.unit_ref
GROUP BY u.unit_code
"""


def test_a_group_by_a_code_counted_to_repeat_is_sent_back_with_the_key_to_group_by():
    [found] = unheld(PLANT, BY_CODE, [UNIT_ID])
    assert found.kind == "repeating"
    assert "unit_code" in found.said
    assert "readings.unit_ref → units.unit_ref" in found.said
    assert repair([found]).startswith(GRAIN_SAID)


def test_grouped_through_a_cte_and_shown_by_it_is_the_same():
    sql = """
    WITH per AS (
      SELECT u.unit_code AS code, SUM(r.amount) AS total
      FROM dw.readings AS r JOIN dw.units AS u ON r.unit_ref = u.unit_ref
      GROUP BY u.unit_code
    )
    SELECT p.code AS "Unit ID", p.total AS "Total" FROM per AS p
    """
    assert [g.kind for g in unheld(PLANT, sql, [UNIT_ID])] == ["repeating"]


@pytest.mark.parametrize(
    "sql",
    [
        # By the column the listed join carries to the unit's key.
        """SELECT r.unit_ref AS "Unit ID", SUM(r.amount) AS "Total"
        FROM dw.readings AS r GROUP BY r.unit_ref""",
        # By an attribute the question breaks down by, never counted as an identity.
        """SELECT u.region AS "Region", SUM(r.amount) AS "Total"
        FROM dw.readings AS r JOIN dw.units AS u ON r.unit_ref = u.unit_ref
        GROUP BY u.region""",
        # By the unit's key, its code shown beside it.
        """SELECT u.unit_ref AS "Unit ID", u.unit_code AS "Code", SUM(r.amount) AS "Total"
        FROM dw.readings AS r JOIN dw.units AS u ON r.unit_ref = u.unit_ref
        GROUP BY u.unit_ref, u.unit_code""",
    ],
    ids=["join-key", "attribute", "key"],
)
def test_a_group_by_a_key_or_an_attribute_is_not_sent_back(sql):
    assert unheld(PLANT, sql, [UNIT_ID]) == []


def test_the_code_asked_as_the_thing_itself_not_an_id_is_not_sent_back():
    # The question asked for the code's values as a thing it breaks down by, not the
    # entity's id: the record says so, and the grouping stands.
    asked = AskedOutput(asked="unit code", identifier=False, column="Unit ID")
    assert unheld(PLANT, BY_CODE, [asked]) == []


@pytest.mark.parametrize(
    "known",
    [
        snapshot([UNITS, READINGS, SIGNALS]),  # no join listed
        snapshot(
            [UNITS.model_copy(update={"counted_not_unique": []}), READINGS, SIGNALS], JOINS
        ),  # the code never counted
        snapshot(
            [UNITS.model_copy(update={"key_verified": False}), READINGS, SIGNALS], JOINS
        ),  # the key not counted unique
    ],
    ids=["no-join", "not-counted", "no-key"],
)
def test_nothing_is_said_where_the_keys_or_the_joins_are_not_known(known):
    assert unheld(known, BY_CODE, [UNIT_ID]) == []


def test_a_parent_s_own_value_summed_over_its_children_rows_is_sent_back():
    sql = """
    SELECT u.region AS "Region", SUM(u.capacity) AS "Capacity", SUM(r.amount) AS "Total"
    FROM dw.units AS u JOIN dw.readings AS r ON r.unit_ref = u.unit_ref
    GROUP BY u.region
    """
    [found] = unheld(PLANT, sql)
    assert found.kind == "repeated"
    assert "capacity" in found.said.lower() and "readings" in found.said


@pytest.mark.parametrize(
    "sql",
    [
        # The children's own values, each read once.
        """SELECT u.unit_ref AS "Unit", SUM(r.amount) AS "Total"
        FROM dw.units AS u JOIN dw.readings AS r ON r.unit_ref = u.unit_ref
        GROUP BY u.unit_ref""",
        # Each unit its own group: its average is its own value.
        """SELECT u.unit_ref AS "Unit", AVG(u.capacity) AS "Capacity"
        FROM dw.units AS u JOIN dw.readings AS r ON r.unit_ref = u.unit_ref
        GROUP BY u.unit_ref""",
        # The children counted apart first, then joined.
        """SELECT u.region AS "Region", SUM(u.capacity) AS "Capacity", SUM(c.n) AS "Readings"
        FROM dw.units AS u
        JOIN (SELECT unit_ref, COUNT(*) AS n FROM dw.readings GROUP BY unit_ref) AS c
          ON c.unit_ref = u.unit_ref
        GROUP BY u.region""",
        # Grouped by the child's key: each group one child row and its one parent.
        """SELECT r.reading_ref AS "Reading", SUM(u.capacity) AS "Capacity"
        FROM dw.units AS u JOIN dw.readings AS r ON r.unit_ref = u.unit_ref
        GROUP BY r.reading_ref""",
    ],
    ids=["child-values", "own-average", "pre-aggregated", "child-key"],
)
def test_values_read_once_a_row_are_not_sent_back(sql):
    assert unheld(PLANT, sql) == []


TOLD = Told("problem events", "Count the units whose exposure times clarity is above 0.5.")
PART = ToldPart(
    quote="exposure times clarity is above 0.5",
    applied=True,
    values=["0.5"],
    output="Events",
    columns=["exposure", "clarity"],
)


def test_a_told_figure_of_one_table_counted_over_other_tables_rows_is_sent_back():
    sql = """
    SELECT u.unit_ref AS "Unit",
      CASE WHEN u.exposure * u.clarity > 0.5 THEN COALESCE(c.n, 0) ELSE 0 END AS "Events"
    FROM dw.units AS u
    LEFT JOIN (
      SELECT r.unit_ref AS unit_ref, COUNT(DISTINCT s.signal_ref) AS n
      FROM dw.signals AS s JOIN dw.readings AS r ON s.reading_ref = r.reading_ref
      GROUP BY r.unit_ref
    ) AS c ON c.unit_ref = u.unit_ref
    """
    [found] = unheld(PLANT, sql, told=[TOLD], parts=[PART])
    assert found.kind == "elsewhere"
    assert "'Events'" in found.said and "units" in found.said


def test_a_told_figure_counted_over_its_rows_repeated_by_a_join_is_sent_back():
    sql = """
    SELECT u.region AS "Region",
      SUM(CASE WHEN u.exposure * u.clarity > 0.5 THEN 1 ELSE 0 END) AS "Events"
    FROM dw.units AS u JOIN dw.readings AS r ON r.unit_ref = u.unit_ref
    GROUP BY u.region
    """
    kinds = {g.kind for g in unheld(PLANT, sql, told=[TOLD], parts=[PART])}
    assert "elsewhere" in kinds


def test_a_told_figure_counted_on_its_own_rows_is_not_sent_back():
    sql = """
    SELECT u.region AS "Region",
      SUM(CASE WHEN u.exposure * u.clarity > 0.5 THEN 1 ELSE 0 END) AS "Events"
    FROM dw.units AS u GROUP BY u.region
    """
    assert unheld(PLANT, sql, told=[TOLD], parts=[PART]) == []


def test_a_part_quoting_no_definition_in_hand_is_not_read():
    sql = """
    SELECT u.unit_ref AS "Unit", COALESCE(c.n, 0) AS "Events"
    FROM dw.units AS u
    LEFT JOIN (SELECT unit_ref, COUNT(*) AS n FROM dw.readings GROUP BY unit_ref) AS c
      ON c.unit_ref = u.unit_ref
    """
    assert [g.kind for g in unheld(PLANT, sql, told=[TOLD], parts=[PART])] == ["elsewhere"]
    assert unheld(PLANT, sql, told=[], parts=[PART]) == []


def test_sql_that_cannot_be_read_says_nothing():
    assert unheld(PLANT, "SELECT FROM WHERE", [UNIT_ID]) == []
