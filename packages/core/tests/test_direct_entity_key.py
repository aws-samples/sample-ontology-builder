"""The direct path's catalog says what identifies one row of a table, counted unique, and the
column sets counted to repeat across its rows: an entity the question lists or breaks down
by is grouped by its key, never by a name or code that several of them share."""

from test_query_semantics import column, snapshot, table

from core.query.direct import catalog, system

MACHINES = table(
    "dw.machines",
    [
        column("machine_ref", "string", "identifier"),
        column("machine_code", "string", "attribute"),
        column("model", "string", "dimension"),
    ],
    role="dimension",
    key_columns=["machine_ref"],
    key_verified=True,
    counted_not_unique=[["machine_code"]],
)


def test_a_table_shows_its_counted_key_and_the_columns_counted_to_repeat():
    [entry] = catalog(snapshot([MACHINES]))["tables"]
    assert entry["key"] == ["machine_ref"]
    assert entry["not_unique"] == [["machine_code"]]
    assert "grouped by the key of its table" in system()


def test_a_key_not_counted_unique_and_no_repeat_counted_are_not_shown():
    unverified = MACHINES.model_copy(update={"key_verified": False, "counted_not_unique": []})
    [entry] = catalog(snapshot([unverified]))["tables"]
    assert "key" not in entry and "not_unique" not in entry
