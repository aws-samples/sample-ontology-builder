"""How much of a column is empty is measured with it: the share of the rows its analysis sampled
that hold no value of it (profile.empty_share), carried by the column and by each field of its
JSON text into the knowledge questions read, asked of no reviewer, and never told to a person
some of those rows are kept from."""

from datetime import UTC, datetime

import pytest
from test_publication_integrity import known
from test_query_semantics import column, snapshot, table
from test_row_values import HILL, WHOLE

from core.analysis.json_text import JsonField
from core.analysis.json_values import FieldProfile
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount, empty_share
from core.knowledge.assemble import assemble
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import STORED, ColumnKnowledge
from core.knowledge.publication import requires_review
from core.query.firewall import EVERYTHING, visible
from core.sources.catalog import Catalog, Column, Table


def counted(name: str, non_null: int) -> ColumnProfile:
    return ColumnProfile(
        name=name,
        type="double",
        non_null=non_null,
        distinct=non_null,
        values_complete=False,
        values=[ValueCount(value="1", count=1)],
    )


@pytest.mark.parametrize(
    ("rows", "non_null", "share"),
    [
        (4, 4, 0.0),
        (4, 1, 0.75),
        (5_000, 3_550, 0.29),
        (3, 2, 0.3333),
        (4, 0, 1.0),
        # One row without a value is some, however many hold one.
        (100_000, 99_999, 0.0001),
        # A profile of no row says nothing, and one row counted twice is none missing.
        (0, 0, None),
        (4, 5, 0.0),
    ],
)
def test_the_share_of_the_sampled_rows_with_no_value_of_a_column(rows, non_null, share):
    assert empty_share(counted("fee", non_null), rows) == share


FIELDS = [
    JsonField(path=["fuel"], kind="number", seen=3),
    JsonField(path=["zones"], kind="array", seen=3),
    JsonField(path=["late"], kind="text", seen=3),
]


def _known(profiled: bool = True):
    """A table of trips as the analysis of its 8 sampled rows knows it."""
    trips = Table(
        database="d",
        name="trips",
        columns=[
            Column(name="fee", type="double"),
            Column(name="extras", type="double"),
            Column(name="note", type="string"),
            Column(name="blob", type="binary"),
        ],
    )
    profile = TableProfile(
        database="d",
        table="trips",
        status="profiled",
        sample_rows=8,
        columns=[
            counted("fee", 8),
            counted("extras", 6),
            counted("note", 7).model_copy(update={"type": "string", "json_fields": FIELDS}),
        ],
        json_field_profiles=[
            FieldProfile(**{**counted("note", 2).model_dump(), "path": ["fuel"]}),
            FieldProfile(**{**counted("note", 8).model_dump(), "path": ["late"]}),
        ],
    )
    found = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[trips]),
        profiles={"d.trips": profile} if profiled else {},
        relationships=[],
        interpretations={},
    )
    return found, {c.name: c for t in found.tables for c in t.columns}


def test_a_column_and_each_field_of_its_json_text_are_known_by_theirs():
    found, columns = _known()
    assert (columns["fee"].empty_share, columns["extras"].empty_share) == (0.0, 0.25)
    # One the profile cannot read is not known to hold a value anywhere.
    assert columns["blob"].empty_share is None
    # A field is measured over the rows of its table, those of no object too; a list is not.
    fields = {f.name: f.empty_share for f in columns["note"].json_fields}
    assert columns["note"].empty_share == 0.125
    assert fields == {"fuel": 0.75, "zones": None, "late": 0.0}
    # What a question reads a field as says it too.
    read = {c.name: c.empty_share for t in with_field_columns(found).tables for c in t.columns}
    assert (read["note.fuel"], read["note.late"], read["fee"]) == (0.75, 0.0, 0.0)


def test_a_table_no_profile_read_says_nothing_of_its_columns():
    _, columns = _known(profiled=False)
    assert {c.empty_share for c in columns.values()} == {None}
    # Nothing is written of what is not known: a release from before reads what it wrote.
    assert "empty_share" not in columns["fee"].model_dump()
    assert "empty_share" not in FIELDS[0].model_dump()
    assert _known()[1]["fee"].model_dump()["empty_share"] == 0.0


def test_a_measure_that_moves_waits_for_no_reviewer():
    before = known()
    [sales] = before.tables

    def amount(**measured) -> ColumnKnowledge:
        return ColumnKnowledge(name="amount", type="double", **measured)

    def of(one: ColumnKnowledge):
        return before.model_copy(update={"tables": [sales.model_copy(update={"columns": [one]})]})

    first = of(amount(empty_share=0.0, json_fields=FIELDS))
    again = [f.model_copy(update={"empty_share": 0.4}) for f in FIELDS]
    assert not requires_review(first, of(amount(empty_share=0.02, json_fields=FIELDS)))
    assert not requires_review(first, of(amount(empty_share=0.0, json_fields=again)))
    # What the column is said to be still does.
    assert requires_review(first, of(amount(empty_share=0.0, label="Amount", json_fields=FIELDS)))


def test_a_person_kept_to_some_rows_is_not_told_how_many_of_the_others_are_empty():
    def measured(c: ColumnKnowledge) -> ColumnKnowledge:
        fields = [f.model_copy(update={"empty_share": 0.4}) for f in c.json_fields]
        return c.model_copy(update={"empty_share": 0.3, "json_fields": fields})

    whole = WHOLE.model_copy(
        update={
            "tables": [
                t.model_copy(update={"columns": [measured(c) for c in t.columns]})
                for t in WHOLE.tables
            ]
        }
    )

    def shares(held):
        return {
            (t.id, c.name): [c.empty_share, *(f.empty_share for f in c.json_fields)]
            for t in visible(whole, held).tables
            for c in t.columns
        }

    told, everything = shares(HILL), shares(EVERYTHING)
    assert everything["d.sale", "note"] == [0.3, 0.4] and everything["d.product", "name"] == [0.3]
    # The rule keeps them to one store: its sales and its clerks are some of the rows there are.
    assert told["d.sale", "note"] == [None, None] and told["d.sale", "shop_id"] == [None]
    assert told["d.shop", "manager"] == [None] and told["d.clerk", "clerk_id"] == [None]
    # A table no rule reaches is read whole.
    assert told["d.product", "name"] == [0.3]


def test_a_field_measured_again_is_known_by_the_rows_it_was_read_over():
    from core.knowledge.assemble import measured_fields

    fields = [JsonField(path=["fuel"], kind="number", seen=3, empty_share=0.9)]
    profiled = [FieldProfile(**{**counted("note", 5).model_dump(), "path": ["fuel"]})]
    [again] = measured_fields("note", fields, profiled, 10)
    assert again.empty_share == 0.5
    # A field no profile read this time is as it was, and one read over no row says nothing.
    [kept] = measured_fields("other", fields, profiled, 10)
    [unknown] = measured_fields("note", fields, profiled, 0)
    assert (kept.empty_share, unknown.empty_share) == (0.9, None)


def test_a_snapshot_written_before_reads_as_not_measured():
    old = snapshot([table("d.t", [column("fee", "double", "measure")])]).model_dump_json()
    assert "empty_share" not in old
    [read] = type(WHOLE).model_validate_json(old, context=STORED).tables[0].columns
    assert read.empty_share is None
