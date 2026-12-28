"""A figure a document defines by a formula, read as a stored column of a like name
(query/like_named.py): direct is sent back once naming the definition; the QuerySpec path
falls through; a column documented as the figure holds it."""

import sys
from datetime import date
from pathlib import Path as FilePath

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.query.direct import answer_directly
from core.query.like_named import spec_misread, sql_misread
from core.query.spec import ColumnRef, Dimension, Expression, Measure, QuerySpec
from core.query.told_parts import TOLD_UNHELD, Told, repair, told_with

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, told

READINGS = TableKnowledge(
    id="dw.readings",
    source_id="s",
    database="dw",
    name="readings",
    role="event",
    columns=[
        ColumnKnowledge(name="unit_id", type="string", role="identifier"),
        ColumnKnowledge(name="wobble_a", type="double", role="measure"),
        ColumnKnowledge(name="wobble_b", type="double", role="measure"),
        ColumnKnowledge(name="steadidx", type="double", role="measure", label="Steadiness index"),
        ColumnKnowledge(name="kind_cd", type="string", role="code", label="Unit kind"),
    ],
)
FORMULA = DocumentDefinition(
    word="Steadiness Grade Score (SGS)",
    meaning="SGS = 1 - (wobble_a + wobble_b) / 2",
    document_id="doc-1",
    document_name="guide",
    named=[("dw.readings", "wobble_a"), ("dw.readings", "wobble_b")],
)
QUESTION = "Show each unit with its steadiness score."
STORED = 'SELECT r.unit_id, r.steadidx AS "steadiness score" FROM dw.readings AS r'
COMPUTED = (
    'SELECT r.unit_id, 1 - (r.wobble_a + r.wobble_b) / 2 AS "steadiness score" '
    "FROM dw.readings AS r"
)


def _snapshot(column: ColumnKnowledge | None = None) -> KnowledgeSnapshot:
    table = READINGS
    if column is not None:
        columns = [column if c.name == column.name else c for c in READINGS.columns]
        table = READINGS.model_copy(update={"columns": columns})
    known = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, table]})
    known._document_definitions = [FORMULA]
    return known


def test_a_formula_read_as_a_like_named_column_is_unheld_and_its_own_columns_hold_it():
    found = sql_misread(_snapshot(), QUESTION, STORED, [])
    assert [(u.kind, u.term, u.missing, u.why) for u in found] == [
        ("formula", FORMULA.word, "steadidx", "wobble_a, wobble_b")
    ]
    sent = repair(found)
    assert sent.startswith(TOLD_UNHELD)
    assert "SGS = 1 - (wobble_a + wobble_b) / 2" in sent and "steadidx" in sent
    assert sql_misread(_snapshot(), QUESTION, COMPUTED, []) == []


def test_a_question_saying_too_little_of_the_word_or_none_of_the_column_s_words_is_not_read():
    # One token of the figure's word ("score") is no saying of it.
    assert sql_misread(_snapshot(), "Show each unit with its score.", STORED, []) == []
    # A column of none of the words the question and the figure share is read for another.
    other = "SELECT r.unit_id, r.kind_cd FROM dw.readings AS r"
    assert sql_misread(_snapshot(), QUESTION, other, []) == []


def test_a_column_documented_as_the_figure_holds_it():
    described = READINGS.columns[3].model_copy(
        update={"description": "The Steadiness Grade Score of the unit, as the guide defines it."}
    )
    assert sql_misread(_snapshot(described), QUESTION, STORED, []) == []
    by_abbreviation = READINGS.columns[3].model_copy(update={"description": "SGS, stored."})
    assert sql_misread(_snapshot(by_abbreviation), QUESTION, STORED, []) == []
    named_whole = READINGS.columns[3].model_copy(update={"label": "Steadiness grade score"})
    assert sql_misread(_snapshot(named_whole), QUESTION, STORED, []) == []


def test_a_definition_in_hand_by_its_word_is_left_to_told_parts():
    held = [Told(FORMULA.word, FORMULA.meaning, ("wobble_a", "wobble_b"))]
    assert sql_misread(_snapshot(), QUESTION, STORED, held) == []


def test_a_spec_reading_the_like_named_column_falls_to_a_later_path():
    def spec(column: str) -> QuerySpec:
        return QuerySpec(
            answerable=True,
            dimensions=[Dimension(table="dw.readings", column="unit_id", label="unit")],
            measures=[
                Measure(aggregation="avg", table="dw.readings", column=column, label="score")
            ],
        )

    assert [u.missing for u in spec_misread(_snapshot(), QUESTION, spec("steadidx"))] == [
        "steadidx"
    ]
    assert spec_misread(_snapshot(), QUESTION, spec("wobble_a")) == []
    assert spec_misread(_snapshot(), "Show each unit with its average.", spec("steadidx")) == []
    # Through the answer: the gate's own fall-through, coded by it, and no SQL.
    from core.query.answer import answer

    found = answer(
        QUESTION, _snapshot(), client=FakeModel(spec("steadidx").model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 9, 30),
    )  # fmt: skip
    assert found.sql == ""
    [fell] = found.fallthrough
    assert (fell.shape, fell.code) == (
        "definition.like_named_column",
        "gate.definition.like_named_column",
    )


def _writer(*sqls: str):
    class Writer(FakeModel):
        def converse(self, **request):
            i = min(len(self.calls), len(sqls) - 1)
            self.spec = {"answerable": True, "sql": sqls[i], "reason": "r", "told_parts": []}
            return super().converse(**request)

    return Writer({})


def _direct(model, known: KnowledgeSnapshot):
    def run(table, sql, *checked):
        return QueryResult(["unit_id", "steadiness score"], [["u1", "0.9"]], 0)

    return answer_directly(
        QUESTION, known, client=model, model_id="m", run_sql=run, today=date(2026, 9, 30)
    )


def test_direct_reading_the_like_named_column_is_sent_back_once_naming_the_definition():
    model = _writer(STORED, COMPUTED)
    got = _direct(model, _snapshot())
    assert got.status == "answered" and len(model.calls) == 2
    retry = told(model.calls[1])
    assert "SGS = 1 - (wobble_a + wobble_b) / 2" in retry and "steadidx" in retry
    assert "wobble_a" in got.sql
    # Documented as the figure: answered from the column at once.
    described = READINGS.columns[3].model_copy(update={"description": "SGS of the unit."})
    once = _writer(STORED)
    assert _direct(once, _snapshot(described)).status == "answered" and len(once.calls) == 1


BUILT_ON = FORMULA.model_copy(
    update={
        "meaning": "SGS = (1 - wobble_a / 10) x steadidx",
        "named": [("dw.readings", "wobble_a"), ("dw.readings", "steadidx")],
    }
)


def _built_on() -> KnowledgeSnapshot:
    known = _snapshot()
    known._document_definitions = [BUILT_ON]
    return known


def test_a_column_the_formula_is_built_on_read_alone_is_unheld_and_read_in_it_is_held():
    found = sql_misread(_built_on(), QUESTION, STORED, [])
    assert [(u.missing, u.why) for u in found] == [("steadidx", "wobble_a, steadidx")]
    # Read elsewhere with another term (a condition on wobble_a) is no computing of it.
    filtered = STORED + " WHERE r.wobble_a > 1"
    assert [u.missing for u in sql_misread(_built_on(), QUESTION, filtered, [])] == ["steadidx"]
    computed = (
        'SELECT r.unit_id, (1 - r.wobble_a / 10) * r.steadidx AS "steadiness score" '
        "FROM dw.readings AS r"
    )
    assert sql_misread(_built_on(), QUESTION, computed, []) == []


def test_a_spec_figure_of_a_column_the_formula_is_built_on_falls_to_a_later_path():
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.readings", column="steadidx", label="steadiness")],
        measures=[Measure(aggregation="count", label="units")],
    )
    assert [u.missing for u in spec_misread(_built_on(), QUESTION, spec)] == ["steadidx"]


def test_a_spec_computing_the_formula_lists_a_column_it_is_built_on_as_that_column_s_own():
    def read(name: str) -> Expression:
        return Expression(column=ColumnRef(table="dw.readings", column=name))

    tenth = Expression(op="/", left=read("wobble_a"), right=Expression(number=10))
    grade = Expression(
        op="*",
        left=Expression(op="-", left=Expression(number=1), right=tenth),
        right=read("steadidx"),
    )

    def spec(expression: Expression) -> QuerySpec:
        return QuerySpec(
            answerable=True,
            dimensions=[
                Dimension(table="dw.readings", column="unit_id", label="unit"),
                Dimension(table="dw.readings", column="steadidx", label="steadiness"),
            ],
            measures=[
                Measure(
                    aggregation="max",
                    table="dw.readings",
                    expression=expression,
                    label="steadiness score",
                )
            ],
        )

    # The figure computed from both columns it is built on: its index listed beside it is
    # the index, no misreading of the figure.
    assert spec_misread(_built_on(), QUESTION, spec(grade)) == []
    # A part of it computed is no computing of it: the index listed alone is read apart.
    assert [u.missing for u in spec_misread(_built_on(), QUESTION, spec(tenth))] == ["steadidx"]


# A key whose label says words of the figure's ("Steadiness record ID"), and a metric
# counting it.
RECORD = ColumnKnowledge(
    name="steadref", type="string", role="identifier", label="Steadiness record ID"
)
RECORDS = MetricKnowledge(
    id="dw.readings.records",
    name="records",
    label="records",
    table="dw.readings",
    aggregation="count_distinct",
    target_column="steadref",
    time_column=None,
)


def _keyed() -> KnowledgeSnapshot:
    table = READINGS.model_copy(update={"columns": [*READINGS.columns, RECORD]})
    known = SNAPSHOT.model_copy(
        update={"tables": [*SNAPSHOT.tables, table], "metrics": [*SNAPSHOT.metrics, RECORDS]}
    )
    known._document_definitions = [FORMULA]
    return known


def test_a_key_counted_or_shown_as_the_row_s_label_is_no_like_named_column():
    # A key reads no figure: counted, it counts the records; shown, it labels the row. One
    # whose label says the figure's words is no stored figure read in place of the formula
    # (BIRD-Interact cross_db_2: a count of vendortrace, "Vendor trace ID", for "vendor risk
    # level"; credit_5: expemplref, "Customer ID", each customer's row).
    question = "How many readings of each unit kind have a steadiness score?"
    by_kind = Dimension(table="dw.readings", column="kind_cd", label="unit kind")
    by_metric = QuerySpec(
        answerable=True,
        dimensions=[by_kind],
        measures=[Measure(metric=RECORDS.id, label="readings")],
    )
    assert spec_misread(_keyed(), question, by_metric) == []
    by_column = QuerySpec(
        answerable=True,
        dimensions=[by_kind],
        measures=[
            Measure(
                aggregation="count_distinct",
                table="dw.readings",
                column="steadref",
                label="readings",
            )
        ],
    )
    assert spec_misread(_keyed(), question, by_column) == []
    each_record = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.readings", column="steadref", label="record")],
        measures=[Measure(aggregation="count", label="readings")],
    )
    assert spec_misread(_keyed(), QUESTION, each_record) == []


def test_a_like_named_figure_read_beside_a_key_is_unheld_by_the_figure():
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.readings", column="steadref", label="record")],
        measures=[
            Measure(aggregation="avg", table="dw.readings", column="steadidx", label="score")
        ],
    )
    assert [u.missing for u in spec_misread(_keyed(), QUESTION, spec)] == ["steadidx"]


def test_a_column_the_person_named_when_asked_back_is_theirs_to_read():
    reply = {"term": "steadiness score", "meaning": "Use the steadiness index as it is stored."}
    with told_with([reply]):
        assert sql_misread(_snapshot(), QUESTION, STORED, []) == []
    with told_with([{"term": "steadiness score", "meaning": "The newest reading."}]):
        assert [u.missing for u in sql_misread(_snapshot(), QUESTION, STORED, [])] == ["steadidx"]


def test_a_named_scalar_attribute_is_not_an_unrelated_document_formula():
    from core.query.asked_outputs import AskedOutput

    table = READINGS.model_copy(
        update={
            "columns": [
                *READINGS.columns,
                ColumnKnowledge(
                    name="brname", type="string", label="Branch name", role="attribute"
                ),
            ]
        }
    )
    formula = FORMULA.model_copy(update={"word": "Branch Value Facility (BVF)"})
    known = SNAPSHOT.model_copy(update={"tables": [table]})
    known._document_definitions = [formula]
    sql = 'SELECT r.brname AS "Branch" FROM dw.readings AS r'
    question = "Also show each facility\u2019s branch and the address."
    outputs = [AskedOutput(asked="each facility's branch", column="Branch")]
    assert sql_misread(known, question, sql, [], outputs) == []
    # A formula separately requested, including its acronym, must still be checked.
    for request in (" Show the Branch Value too.", " List the BVF."):
        assert [x.term for x in sql_misread(known, question + request, sql, [], outputs)] == [
            formula.word
        ]
    # A computed value or a second use of the field lacks the proof of direct projection.
    computed = sql.replace("r.brname AS", "UPPER(r.brname) AS")
    filtered = sql + " WHERE r.brname IS NOT NULL"
    for query in (computed, filtered):
        assert sql_misread(known, question, query, [], outputs)
    # A fabricated label using another column's name and an ambiguous output are unproven.
    assert sql_misread(known, question, sql, [], [])
    assert sql_misread(known, question, sql, [], outputs * 2)
    assert sql_misread(
        known, question, sql, [], [AskedOutput(asked="some identifier", column="Branch")]
    )
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=table.id, column="brname", label="Branch")],
        outputs=outputs,
    )
    assert spec_misread(known, question, spec) == []
    assert spec_misread(known, question + " List BVF too.", spec)
    # A physical warehouse name can differ from the immutable knowledge id.
    scoped_table = table.model_copy(update={"id": "scope-a"})
    scoped = known.model_copy(update={"tables": [scoped_table]})
    assert sql_misread(scoped, question, sql, [], outputs) == []
    mirror = scoped_table.model_copy(update={"id": "scope-b"})
    ambiguous = scoped.model_copy(update={"tables": [scoped_table, mirror]})
    assert sql_misread(ambiguous, question, sql, [], outputs)
    projected = 'WITH q AS (SELECT r.brname AS n FROM dw.readings r) SELECT q.n AS "Branch" FROM q'
    assert sql_misread(known, question, projected, [], outputs)
    for kind, role in (("double", "measure"), ("string", "measure"), ("bigint", "attribute")):
        numeric = table.columns[-1].model_copy(update={"type": kind, "role": role})
        different = table.model_copy(update={"columns": [*table.columns[:-1], numeric]})
        assert sql_misread(
            known.model_copy(update={"tables": [different]}), question, sql, [], outputs
        )
    denied = table.model_copy(update={"columns": table.columns[:-1]})
    import pytest

    from core.query.firewall import Refused, guard_sql, source_columns

    with pytest.raises(Refused):
        guard_sql(sql, source_columns(known.model_copy(update={"tables": [denied]})))


def test_a_key_a_sql_reads_is_no_like_named_figure():
    """Counted, joined or shown as the row's label it says which row, never how much."""
    keyed = READINGS.columns[3].model_copy(update={"role": "identifier"})
    assert sql_misread(_snapshot(keyed), QUESTION, STORED, []) == []
    # Beside a figure of a like name, the figure alone is what is read for it.
    figure = ColumnKnowledge(name="steadyval", type="double", role="measure", label="Steadiness")
    table = READINGS.model_copy(
        update={"columns": [keyed if c.name == keyed.name else c for c in READINGS.columns]}
    )
    table = table.model_copy(update={"columns": [*table.columns, figure]})
    known = SNAPSHOT.model_copy(update={"tables": [*SNAPSHOT.tables, table]})
    known._document_definitions = [FORMULA]
    sql = 'SELECT r.steadidx, r.steadyval AS "steadiness score" FROM dw.readings AS r'
    assert [u.missing for u in sql_misread(known, QUESTION, sql, [])] == ["steadyval"]


def test_a_json_column_read_by_its_fields_is_no_like_named_figure():
    """What a JSON column holds is read by its fields' paths: the column is their container."""
    held = READINGS.columns[3].model_copy(update={"type": "json"})
    by_field = (
        "SELECT r.unit_id, CAST(JSON_EXTRACT_SCALAR(r.steadidx, '$.first') AS DOUBLE) "
        'AS "steadiness score" FROM dw.readings AS r'
    )
    assert sql_misread(_snapshot(held), QUESTION, by_field, []) == []
    # Read whole somewhere too, it is a value the SQL reads.
    whole = by_field.replace("SELECT r.unit_id", "SELECT r.unit_id, r.steadidx")
    assert [u.missing for u in sql_misread(_snapshot(held), QUESTION, whole, [])] == ["steadidx"]


def test_standalone_extreme_of_a_named_input_is_not_an_average_by_group():
    from test_document_pairs import review_example

    from core.knowledge.document_definitions import DocumentDefinition
    from core.query.document_calculation import says
    from core.query.document_held import document_id
    from core.query.spec import Dimension, Measure, QuerySpec

    view, d = review_example()
    d.word = "Mean item value by warehouse"
    d.calculation.held.update(id=document_id(d.document_id, d.word), term=d.word)
    d.named = [("shop.stock", "location")]
    view.tables[0].columns[1].label = "Item value"
    part = DocumentDefinition(
        word="Item Value (Recorded)", meaning="Reading per item", document_id="guide"
    )
    d.calculation.written_with = {part.word: says(part)}
    view._document_definitions = [part, d]
    text = "What is the maximum item value?"
    m = Measure(table="shop.items", column="value", aggregation="max", label="Peak")
    request = QuerySpec(answerable=True, measures=[m])
    assert not spec_misread(view, text, request)
    assert spec_misread(view, "Highest mean item value by warehouse", request)
    assert spec_misread(view, "What is the maximum item value per warehouse?", request)
    grouped = request.model_copy(
        update={"dimensions": [Dimension(table="shop.items", column="sku", label="Item")]}
    )
    assert spec_misread(view, text, grouped)
    changed = request.model_copy(update={"measures": [m.model_copy(update={"aggregation": "sum"})]})
    assert spec_misread(view, text, changed)
    part.meaning = "Different inputs"
    assert spec_misread(view, text, request)
    view._document_definitions = [d]
    assert spec_misread(view, text, request)


def _over_grade():
    from core.knowledge.model import TermKnowledge
    from core.query.document_held import minted
    from core.query.spec import InnerQuery

    known = _built_on()
    d = BUILT_ON.model_copy(update={"formula": "SGS = (1 - wobble_a / 10) * steadidx"})
    known._document_definitions = [d]
    result = minted(known, d).held
    assert result is not None
    term = TermKnowledge(
        term=d.word,
        meaning=d.meaning,
        added_by="author",
        added_at=known.created_at,
        source=f"document:{d.document_id}",
        held=result.model_dump(mode="json"),
    )
    known = known.model_copy(update={"terms": [term]})
    inside = InnerQuery(
        dimensions=[Dimension(table=READINGS.id, column="steadidx", label="Index")],
        measures=[
            Measure(
                table=READINGS.id,
                column="wobble_a",
                by="unit_id",
                aggregation="last",
                label="Latest reading",
            )
        ],
    )
    reading = Expression(column=ColumnRef(table="over", column="m0"))
    index = Expression(column=ColumnRef(table="over", column="d0"))
    tenth = Expression(op="/", left=reading, right=Expression(number=10))
    grade = Expression(
        op="*", left=Expression(op="-", left=Expression(number=1), right=tenth), right=index
    )
    spec = QuerySpec(
        answerable=True,
        over=inside,
        dimensions=[Dimension(table="over", column="d0", label="Index")],
        measures=[Measure(table="over", aggregation="max", expression=grade, label="Grade")],
    )
    return known, spec


def test_computing_the_exact_document_formula_from_inner_columns_is_not_a_stored_score():
    known, spec = _over_grade()
    assert not spec_misread(known, QUESTION, spec)
    assert spec_misread(known.model_copy(update={"terms": []}), QUESTION, spec)
    assert spec_misread(known, QUESTION, spec.model_copy(update={"dimensions": []}))


def test_the_same_column_names_used_in_a_different_calculation_are_not_the_formula():
    known, spec = _over_grade()
    assert spec.over
    for change in (
        {"table": "other"},
        {"aggregation": "sum", "by": None},
        {"column": "wobble_b"},
    ):
        measure = spec.over.measures[0].model_copy(update=change)
        inner = spec.over.model_copy(update={"measures": [measure]})
        assert spec_misread(known, QUESTION, spec.model_copy(update={"over": inner}))
    outer = spec.measures[0]
    assert outer.expression
    for change in (
        {"op": "/"},
        {"right": Expression(column=ColumnRef(table="over", column="m0"))},
        {"right": Expression(column=ColumnRef(table="over", column="d0", via=["other_path"]))},
        {"right": Expression(column=ColumnRef(table=READINGS.id, column="steadidx"))},
    ):
        wrong = outer.expression.model_copy(update=change)
        measure = outer.model_copy(update={"expression": wrong})
        assert spec_misread(known, QUESTION, spec.model_copy(update={"measures": [measure]}))


def test_a_formula_brought_to_a_unit_over_inner_columns_is_the_formula_brought_so():
    """The document's grade cut to the whole ten, computed so of the groups' own inputs; one
    brought up, or left as it is, is another."""
    known, spec = _over_grade()
    [term], outer = known.terms, spec.measures[0]
    assert term.held is not None and outer.expression is not None

    def cut(e: dict, way: str = "down") -> Expression:
        return Expression.model_validate({"rounded": {"of": e, "way": way, "unit": 10}})

    whole = term.held | {"figure": cut(term.held["figure"]).model_dump(mode="json")}
    known = known.model_copy(update={"terms": [term.model_copy(update={"held": whole})]})

    def misread(e: Expression) -> bool:
        measure = outer.model_copy(update={"expression": e})
        return bool(spec_misread(known, QUESTION, spec.model_copy(update={"measures": [measure]})))

    written = outer.expression.model_dump(mode="json")
    assert not misread(cut(written))
    assert misread(cut(written, "up")) and misread(outer.expression)


def test_a_formula_put_through_a_function_over_inner_columns_is_the_formula_so():
    """The document's grade in logarithms, computed so of the groups' own inputs; to another
    base, to a power, or left as it is, it is another."""
    known, spec = _over_grade()
    [term], outer = known.terms, spec.measures[0]
    assert term.held is not None and outer.expression is not None

    def through(name: str, e: dict, **by) -> Expression:
        return Expression.model_validate({"applied": {"name": name, "of": e, **by}})

    figure = through("ln", term.held["figure"])
    held = term.held | {"figure": figure.model_dump(mode="json")}
    known = known.model_copy(update={"terms": [term.model_copy(update={"held": held})]})

    def misread(e: Expression) -> bool:
        measure = outer.model_copy(update={"expression": e})
        return bool(spec_misread(known, QUESTION, spec.model_copy(update={"measures": [measure]})))

    written = outer.expression.model_dump(mode="json")
    assert not misread(through("ln", written))
    assert misread(through("log10", written)) and misread(outer.expression)
    assert misread(through("power", written, by={"number": 0.3}))


def test_a_group_key_named_beside_a_tagged_formula_is_not_an_arithmetic_input():
    from core.query.document_held import minted
    from core.query.plan.held import placed

    known = _built_on()
    d = BUILT_ON.model_copy(
        update={
            "formula": "SGS = (1 - wobble_a / 10) * steadidx",
            "named": [*BUILT_ON.named, (READINGS.id, "unit_id")],
        }
    )
    known._document_definitions = [d]
    held = minted(known, d).held
    assert held and held.figure
    requested = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=READINGS.id, column="unit_id", label="Identifier"),
            Dimension(table=READINGS.id, column="steadidx", label="Index"),
        ],
        measures=[
            Measure(
                table=READINGS.id,
                aggregation="max",
                expression=Expression(definition=held.id),
                label="Score",
            )
        ],
    )
    spec = placed(requested, {held.id: held}).spec
    assert not spec_misread(known, QUESTION, spec)
    assert spec_misread(
        known, QUESTION, spec.model_copy(update={"dimensions": spec.dimensions[1:]})
    )
    measure = spec.measures[0]
    for diff in ({"held": None}, {"held": "doc:elsewhere@old"}, {"op": "/"}):
        changed = measure.expression.model_copy(update=diff)
        other = measure.model_copy(update={"expression": changed})
        assert spec_misread(known, QUESTION, spec.model_copy(update={"measures": [other]}))
    known._document_definitions = [
        d.model_copy(update={"named": [*BUILT_ON.named, (READINGS.id, "wobble_b")]})
    ]
    assert spec_misread(known, QUESTION, spec)
