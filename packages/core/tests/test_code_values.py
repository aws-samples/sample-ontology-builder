"""A condition comparing a named code with a value nothing checked is refused before
either compiler writes it, naming the column that holds the names; one the knowledge
ties to its name (its code list, a term) or the question says compiles as before, and so
does a filter on the name itself or on a code no column names."""

from datetime import date

import pytest
from test_query import SNAPSHOT, FakeModel, by_country
from test_query_semantics import column, join, run, snapshot, table

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.assemble import MAX_DOMAIN_VALUES
from knoria_core.knowledge.model import CodeDomain, KnowledgeSnapshot, TermKnowledge, TermRef
from knoria_core.query import compiler
from knoria_core.query import plan as plan_compiler
from knoria_core.query.answer import answer
from knoria_core.query.code_values import keeps_every_row
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.notes import texts
from knoria_core.query.spec import Condition, Funnel, Measure, Period, QuerySpec, Step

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
        patched.setattr(compiler, "unchecked_values", lambda *_: [])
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


# The name is the better filter only where it keeps every row (code_values.keeps_every_row).
# Synthetic: a payment's market code, named by a code list kept per game, of one group.
PAID = table(
    "s.pay",
    [
        column("paid_on", "date", "time"),
        column("market_cd", "string", "code", code_domain="M"),
        column("game_id", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
CODES = table(
    "s.codes",
    [
        column("code", "string", "code"),
        column("label", "string", "attribute"),
        column("grp", "string", "code"),
        column("svc", "string", "code"),
    ],
    role="dimension",
)
MARKETS = CodeDomain(
    id="M", table="s.codes", code_column="code", label_column="label", conditions=[("grp", "MKT")]
)
PER_GAME = join("s.pay", "s.codes", ("market_cd", "code"), ("game_id", "svc")).model_copy(
    update={"parent_conditions": [("grp", "MKT")]}
)
PAYING = snapshot([PAID, CODES], [PER_GAME]).model_copy(update={"code_domains": [MARKETS]})
# Game g2's code list lacks the market: a name filter through the list meets none of its rows.
PAY_ROWS = {
    "s.pay": [
        (date(2026, 7, 1), "GP", "g1", 100.0),
        (date(2026, 7, 2), "GP", "g2", 60.0),
        (date(2026, 7, 3), "AP", "g1", 10.0),
    ],
    "s.codes": [("GP", "구글", "MKT", "g1"), ("AP", "애플", "MKT", "g1")],
}
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def _revenue(condition: Condition) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="s.pay", aggregation="sum", column="amt", label="매출")],
        filters=[condition],
        period=JULY,
    )


GUESSED = _revenue(Condition(table="s.pay", column="market_cd", op="=", value="GP"))


def test_a_guessed_code_whose_name_would_lose_rows_is_kept_and_said_not_refused():
    # The code list is joined per game and of one group: filtering by its name would meet
    # only the rows it lists. The code is kept, and the answer says it is unchecked.
    compiled = compile_spec(PAYING, GUESSED, "7월 구글 매출")
    assert "'GP'" in compiled.sql
    [said] = [n for n in compiled.notes if n.code == "filter.value_unnamed"]
    assert said.params == {"table": "s.pay", "column": "market_cd", "values": "'GP'"}
    planned = plan_compiler.compile_plan(PAYING, GUESSED, today_is=TODAY, question="7월 구글 매출")
    assert "filter.value_unnamed" in [n.code for n in planned.notes]


def test_the_kept_code_counts_every_row_the_name_through_its_code_list_loses_some():
    # The oracle of why: the code sums both games' rows, the name only those its list has.
    assert run(PAYING, GUESSED, PAY_ROWS) == [(160.0,)]
    by_name = _revenue(Condition(table="s.codes", column="label", op="=", value="구글"))
    assert run(PAYING, by_name, PAY_ROWS) == [(100.0,)]


GAMES = table(
    "s.games",
    [column("game_id", "string", "identifier"), column("game_name", "string", "attribute")],
    role="dimension",
    names={"game_id": "game_name"},
    key_columns=["game_id"],
    key_verified=True,
)
SESSIONS = table(
    "s.sessions",
    [
        column("started_on", "date", "time"),
        column("game_id", "string", "identifier"),
        column("minutes", "double", "measure"),
    ],
)
PLAIN = join("s.sessions", "s.games", ("game_id", "game_id")).model_copy(update={"coverage": 1.0})
PLAYING = snapshot([SESSIONS, GAMES], [PLAIN])


def test_a_guessed_id_named_through_a_plain_join_is_still_refused():
    # A game asked by its name and filtered by a guessed id (the shape checked-literal was
    # for): its name is a parent's reached by the id alone, of every row, so it is refused.
    guessed = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.sessions", aggregation="avg", column="minutes", label="시간")],
        filters=[Condition(table="s.sessions", column="game_id", op="=", value="G3")],
        period=JULY,
    )
    with pytest.raises(CompileError, match=r"filter\.value_unchecked.*s\.games.*game_name"):
        compile_spec(PLAYING, guessed, "Blue Harbor 패치 전후 평균 세션 시간")


@pytest.mark.parametrize(
    "change, keeps",
    [
        ({}, True),
        ({"pairs": [("game_id", "game_id"), ("started_on", "game_id")]}, False),
        ({"parent_conditions": [("game_name", "x")]}, False),
        ({"aligned_on": ("started_on", "game_id")}, False),
        ({"coverage": 0.97}, False),
        ({"coverage": None}, True),
    ],
)
def test_a_name_keeps_every_row_only_through_the_code_alone_of_every_row(change, keeps):
    joined = PLAYING.model_copy(update={"joins": [PLAIN.model_copy(update=change)]})
    assert keeps_every_row(joined, "s.sessions", "game_id", "s.games") is keeps
    # Its own table's name always does; a code list of one group never does.
    assert keeps_every_row(joined, "s.games", "game_id", "s.games")
    assert not keeps_every_row(PAYING, "s.pay", "market_cd", "s.codes", MARKETS)
