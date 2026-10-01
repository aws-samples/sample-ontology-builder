"""A condition comparing a named code with a value nothing checked is refused before
either compiler writes it, naming the column that holds the names; one the knowledge
ties to its name (its code list, a term) or the question says compiles as before, and so
does a filter on the name itself or on a code no column names."""

from datetime import date

import pytest
from test_query import SNAPSHOT, FakeModel, by_country

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.assemble import MAX_DOMAIN_VALUES
from knoria_core.knowledge.model import CodeDomain, KnowledgeSnapshot, TermKnowledge, TermRef
from knoria_core.query import compiler
from knoria_core.query import plan as plan_compiler
from knoria_core.query.answer import answer
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.notes import texts
from knoria_core.query.spec import Condition, Funnel, QuerySpec, Step

TODAY = date(2026, 9, 24)


def on_code(value: str | list[str], op: str = "=") -> Condition:
    # dw.sales.country_cd joins meta.country, whose names are country_ko_nm.
    return Condition(table="dw.sales", column="country_cd", op=op, value=value)


BY_NAME = Condition(table="meta.country", column="country_ko_nm", op="=", value="미국")


def with_country(**column: object) -> KnowledgeSnapshot:
    """SNAPSHOT with the sales' country code holding `column`'s fields."""
    sales = SNAPSHOT.table("dw.sales")
    columns = [c.model_copy(update=column) if c.name == "country_cd" else c for c in sales.columns]
    tables = [
        t.model_copy(update={"columns": columns}) if t.id == "dw.sales" else t
        for t in SNAPSHOT.tables
    ]
    return SNAPSHOT.model_copy(update={"tables": tables})


def listed(values: dict[str, str]) -> KnowledgeSnapshot:
    domain = CodeDomain(
        id="C1",
        table="meta.country",
        code_column="country_iso2_cd",
        label_column="country_ko_nm",
        values=values,
    )
    snapshot = with_country(code_domain="C1")
    return snapshot.model_copy(update={"code_domains": [*snapshot.code_domains, domain]})


@pytest.mark.parametrize(
    "condition", [on_code("US"), on_code(["KR", "US"], "in"), on_code("US", "!=")]
)
def test_a_named_code_compared_with_a_guessed_value_is_refused_naming_the_name_column(
    condition,
):
    spec = by_country(filters=[condition])
    with pytest.raises(CompileError) as refused:
        compile_spec(SNAPSHOT, spec)
    said = str(refused.value)
    assert said.startswith("[filter.value_unchecked] ")
    assert "'US'" in said
    assert "table meta.country, column country_ko_nm" in said
    # The plan compiler refuses it by the same code and words.
    with pytest.raises(plan_compiler.PlanRefusal) as planned:
        plan_compiler.compile_plan(SNAPSHOT, spec, today_is=TODAY)
    assert planned.value.code == "filter.value_unchecked"
    assert planned.value.text == said.removeprefix("[filter.value_unchecked] ")


def test_a_measures_own_condition_on_a_named_code_is_checked_too():
    spec = by_country()
    measure = spec.measures[0].model_copy(update={"filters": [on_code("US")]})
    with pytest.raises(CompileError, match=r"\[filter.value_unchecked\]"):
        compile_spec(SNAPSHOT, spec.model_copy(update={"measures": [measure]}))


def test_a_value_the_sample_holds_checks_nothing_of_what_it_names():
    # Every code of the column sampled: '1' exists, but which named thing it is the
    # knowledge does not say (the guessed id that is another item's).
    snapshot = with_country(values=["KR", "US", "JP"])
    with pytest.raises(CompileError, match=r"\[filter.value_unchecked\]"):
        compile_spec(snapshot, by_country(filters=[on_code("US")]))


def before(snapshot: KnowledgeSnapshot, spec: QuerySpec, monkeypatch) -> str:
    """The SQL the spec compiled to with no value checked."""
    with monkeypatch.context() as patched:
        patched.setattr(compiler, "refuse_unchecked_values", lambda *_: None)
        return compile_spec(snapshot, spec).sql


def test_a_value_the_knowledge_ties_to_its_name_or_the_question_says_compiles_as_before(
    monkeypatch,
):
    spec = by_country(filters=[on_code(["KR", "US"], "in")])
    # In the column's code list.
    coded = listed({"KR": "대한민국", "US": "미국"})
    assert compile_spec(coded, spec).sql == before(coded, spec, monkeypatch)
    compiled = before(SNAPSHOT, spec, monkeypatch)
    assert "IN ('KR', 'US')" in compiled
    # A term of the project refers to it on that column.
    term = TermKnowledge(
        term="북미 주력",
        meaning="미국",
        refers=[TermRef(table="dw.sales", column="country_cd", values=["KR", "US"])],
        source="q",
        added_by="a",
        added_at=SNAPSHOT.created_at,
    )
    termed = SNAPSHOT.model_copy(update={"terms": [term]})
    assert compile_spec(termed, spec).sql == compiled
    # Only what it refers to: a value beside it is refused alone.
    half = term.model_copy(
        update={"refers": [TermRef(table="dw.sales", column="country_cd", values=["KR"])]}
    )
    with pytest.raises(CompileError, match=r"country_cd in 'US':"):
        compile_spec(SNAPSHOT.model_copy(update={"terms": [half]}), spec)
    # The question says it, whole.
    assert compile_spec(SNAPSHOT, spec, "KR, US 매출").sql == compiled
    with pytest.raises(CompileError, match=r"\[filter.value_unchecked\]"):
        compile_spec(SNAPSHOT, spec, "KRW로 본 USD 매출")
    # A code list that may be cut (as long as one is carried) is not the knowledge's to refuse.
    many = {f"C{i}": f"n{i}" for i in range(MAX_DOMAIN_VALUES)}
    assert compile_spec(listed(many), spec).sql == before(listed(many), spec, monkeypatch)
    # One the list does not hold is refused.
    with pytest.raises(CompileError, match=r"\[filter.value_unchecked\]"):
        compile_spec(listed({"KR": "대한민국"}), spec)


def test_a_filter_on_the_name_or_on_a_code_no_column_names_compiles_unchanged():
    compiled = compile_spec(SNAPSHOT, by_country(filters=[BY_NAME]))
    assert "'미국'" in compiled.sql
    # A game id the server table names nothing of (its names are the server's), and an
    # identifier no table names: nothing better to filter by.
    for condition, said in [
        (Condition(table="dw.sales", column="game_id", op="=", value="7"), "'7'"),
        (Condition(table="dw.sales", column="guid", op="in", value=["u1", "u2"]), "'u1'"),
        # A code list whose table the knowledge does not hold names nothing to filter by.
        (Condition(table="dw.sales", column="user_type_cd", op="=", value="RET"), "'RET'"),
    ]:
        assert said in compile_spec(SNAPSHOT, by_country(filters=[condition])).sql


def test_where_a_condition_is_on_its_own_tables_columns_a_name_elsewhere_is_not_asked_for():
    # A funnel step's condition is on the step table's columns: the country's name, on
    # another table, cannot be filtered there.
    spec = QuerySpec(
        answerable=True,
        funnel=Funnel(
            table="dw.sales",
            subject="guid",
            time="payment_time",
            steps=[Step(label="전체"), Step(label="미국", filters=[on_code("US")])],
        ),
    )
    compile_spec(SNAPSHOT, spec)


def test_a_guessed_code_is_sent_back_and_the_answer_filters_by_the_name_the_question_says():
    guessed = by_country(filters=[on_code("US")]).model_dump(mode="json")
    named = by_country(filters=[BY_NAME]).model_dump(mode="json")

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = guessed if not self.calls else named
            return super().converse(**request)

    ran: list[str] = []

    def run_sql(_table: str, sql: str) -> QueryResult:
        ran.append(sql)
        return QueryResult(
            columns=["d0", "d0_name", "m0"], rows=[["US", "미국", "5"]], scanned_bytes=0
        )

    model = Model(guessed)
    result = answer(
        "미국 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=TODAY,
    )
    assert result.status == "answered" and len(model.calls) == 2
    retry = model.calls[1]["messages"][-1]["content"][0]["text"]
    assert "[filter.value_unchecked]" in retry and "country_ko_nm" in retry
    # Only the reading by the name ran, and it is the answer.
    assert len(ran) == 1 and "'미국'" in ran[0] and "'US'" not in ran[0]
    assert result.spec is not None and result.spec.filters == [BY_NAME]
    assert any("다시 해석" in n for n in texts(result.notes))
