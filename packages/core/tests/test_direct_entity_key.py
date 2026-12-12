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


def test_a_row_s_own_figure_is_that_row_s_and_many_rows_are_aggregated_only_when_said():
    # A figure of each row of a keyed table, its inputs on that row, is never recounted
    # from another table's rows; one an entity's many rows hold is computed per entity,
    # then across the entities (a trader's ratio over its transactions, then averaged).
    rules = system()
    assert "one output row each: they are not grouped again" in rules
    assert "never counted again from another table's rows" in rules
    assert "Only when the question or a definition puts its inputs on the entity's" in rules
    assert "each entity once, never the rows' own values" in rules


def test_a_key_not_counted_unique_and_no_repeat_counted_are_not_shown():
    unverified = MACHINES.model_copy(update={"key_verified": False, "counted_not_unique": []})
    [entry] = catalog(snapshot([unverified]))["tables"]
    assert "key" not in entry and "not_unique" not in entry


def test_negative_key_evidence_follows_the_same_column_scope_as_verified_keys():
    from core.query.firewall import DataScope, visible

    machines = MACHINES.model_copy(
        update={
            "counted_not_unique": [["model"], ["machine_code"], ["machine_code", "model"]],
        }
    )
    scope = DataScope(denied_columns=frozenset({"dw.machines.machine_code"}))
    scoped = visible(snapshot([machines]), scope)
    assert scoped.tables[0].counted_not_unique == [["model"]]
    [entry] = catalog(scoped)["tables"]
    assert entry["not_unique"] == [["model"]]
    assert entry["key"] == ["machine_ref"]
