"""A spec rewritten by code alone (a reading of an option compared, a count split per
service) keeps every condition it does not rewrite, and a service is left out only when
each id asked was measured absent from it. Synthetic tables only; the compiled SQL runs
on DuckDB."""

import logging
import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest
import sqlglot

sys.path.insert(0, str(Path(__file__).parent))
from test_name_collisions import known as namesake_known
from test_name_collisions import metric
from test_query import FakeModel
from test_query_semantics import column, join, table
from test_service_choice import _counted_by, _uploads_known

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermRef
from core.query.answer import Answer, _edited, _options_agree, answer
from core.query.kept_conditions import unkept, without_readings
from core.query.metric_choice import metric_option
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.plan import compile_plan
from core.query.service_choice import held_apart
from core.query.spec import (
    AssumedTerm,
    Clarification,
    Condition,
    Dimension,
    Measure,
    Option,
    QuerySpec,
)

TODAY = date(2026, 7, 30)
# One device on, one off, two pending: on over all 25%, on over those finished 50%.
GADGETS = [("g1", "on"), ("g2", "off"), ("g3", "pending"), ("g4", "pending")]


def _run(_table: str, sql: str, *_args, **_kwargs) -> QueryResult:
    db = duckdb.connect()
    db.execute("CREATE SCHEMA d")
    db.execute("CREATE TABLE d.gadget (gadget_id VARCHAR, state VARCHAR)")
    db.executemany("INSERT INTO d.gadget VALUES (?, ?)", GADGETS)
    [duck] = sqlglot.transpile(str(sql), read="trino", write="duckdb")
    found = db.sql(duck)
    return QueryResult(
        [c[0] for c in found.description],
        [[None if v is None else str(v) for v in row] for row in found.fetchall()],
        0,
    )


def _ratios() -> tuple[KnowledgeSnapshot, MetricKnowledge, MetricKnowledge]:
    total = metric("d.gadget", "all", "전체")
    finished = metric(
        "d.gadget", "finished", "완료",
        filters=[Filter(column="state", op="in", value=["on", "off"])],
    )  # fmt: skip
    over_all = metric(
        "d.gadget", "success_all", "구성 성공률", synonyms=["구성 성공률"],
        filters=[Filter(column="state", op="=", value="on")],
    ).model_copy(update={"divide_by": total.id})  # fmt: skip
    over_finished = over_all.model_copy(
        update={
            "id": "d.gadget.success_finished", "name": "success_finished",
            "label": "구성 성공률(완료 기준)", "divide_by": finished.id,
        }
    )  # fmt: skip
    return namesake_known(total, finished, over_all, over_finished), over_all, over_finished


def _value(known: KnowledgeSnapshot, spec: QuerySpec) -> str:
    return _run("d.gadget", compile_plan(known, spec, today_is=TODAY).sql).rows[0][0]


def _asked(known: KnowledgeSnapshot, chosen: MetricKnowledge, options: list[Option]) -> Answer:
    asking = Clarification(kind="choice", term="성공률", question="어느 성공률?", options=options)
    spec = QuerySpec(
        answerable=False, measures=[Measure(metric=chosen.id, label="성공률")], clarify=asking
    )
    return Answer(
        question="성공률 알려줘", status="needs_clarification",
        knowledge_version=known.version, spec=spec, clarification=asking,
    )  # fmt: skip


def test_ratio_readings_compared_keep_each_its_own_denominator(caplog):
    """C1: an option names a ratio metric and refers to its numerator's condition; read
    as the spec's own condition it kept the denominator's rows to it too, and 25% and 50%
    both read 100%, judged to agree. The reading is the metric alone: they differ."""
    known, over_all, over_finished = _ratios()
    options = [metric_option(known, "성공률", m) for m in (over_all, over_finished)]
    # The options still say the metric's condition (a person's pick becomes a term by it).
    assert all(o.refers and o.refers[0].column == "state" for o in options)
    given = _asked(known, over_all, options)
    readings = [_edited(known, given.spec, o) for o in options]
    assert all(r is not None and not r.filters for r in readings)
    assert [_value(known, r) for r in readings if r is not None] == ["0.25", "0.5"]
    run = {"client": None, "model_id": "fake", "run_sql": _run, "today": TODAY}
    with caplog.at_level(logging.INFO, logger="core.query.answer"):
        assert _options_agree(given.question, known, given, run) is None
    assert "outcome=differ" in caplog.text


def test_an_option_keeping_rows_by_a_ratio_s_own_column_is_not_compared():
    """C1: an option holding the rows by a column a ratio conditions its numerator or
    denominator by would make the ratio another figure: no reading of it (asked back).
    One holding another column is the spec's condition, as before."""
    known, over_all, _ = _ratios()
    spec = _asked(known, over_all, []).spec
    assert spec is not None
    by_state = Option(
        label="꺼진 기기", meaning="꺼진 기기",
        refers=[TermRef(table="d.gadget", column="state", values=["off"])],
    )  # fmt: skip
    assert _edited(known, spec, by_state) is None
    by_id = Option(
        label="한 기기", meaning="한 기기",
        refers=[TermRef(table="d.gadget", column="gadget_id", values=["g1"])],
    )  # fmt: skip
    edited = _edited(known, spec, by_id)
    assert edited is not None
    assert [(f.column, f.value) for f in edited.filters] == [("gadget_id", ["g1"])]


# A word the writer read as the gadgets still open, that the unpaid ones could be called too. Of
# the EU both are the same two. Of the US one is open and unpaid; `LATE` is unpaid and not open.
STOCK = [("g1", "EU", "open", "N"), ("g2", "EU", "open", "N"), ("g3", "US", "open", "N")]
SHUT, LATE = ("g4", "US", "shut", "Y"), ("g5", "US", "late", "N")
OPEN = TermRef(table="d.gadget", column="state", values=["open"])
UNPAID = TermRef(table="d.gadget", column="paid", values=["N"])
HELD_OPEN = Condition(table="d.gadget", column="state", op="=", value="open")
BY_REGION = {
    "ko": ("지역별 미납 기기는 몇 대야?", "미납 기기"),
    "en": ("How many outstanding gadgets are there by region?", "outstanding gadgets"),
    "ja": ("地域別の未納機器は何台ですか?", "未納機器"),
}


def _by_region(
    language: str, stock: list[tuple[str, ...]], **spec: object
) -> tuple[Answer, list[str]]:
    """The question answered of `stock` by a spec that counts the gadgets of each region, the
    word read as OPEN; and what the path after it was asked."""
    question, word = BY_REGION[language]
    only_open = Filter(column="state", op="=", value="open")
    known = namesake_known(
        metric("d.gadget", "all", "기기 수"),
        metric("d.gadget", "opened", "열린 기기 수", filters=[only_open]),
    )
    gadget = table(
        "d.gadget",
        [
            column("gadget_id", "string", "identifier"),
            column("region", "string", "dimension", label="지역", values=["EU", "US"]),
            column("state", "string", "code", label="상태", values=["open", "shut", "late"]),
            column("paid", "string", "code", label="납부 여부", values=["Y", "N"]),
        ],
        role="dimension",
        grain_columns=["gadget_id"],
    )
    others = [t for t in known.tables if t.id != gadget.id]
    known = known.model_copy(update={"tables": [gadget, *others]})
    read = AssumedTerm(
        term=word, meaning="아직 열려 있는 기기", refers=[OPEN], could_be=[UNPAID], needs_rule=False
    )  # fmt: skip
    written = {
        "answerable": True,
        "measures": [Measure(metric="d.gadget.all", label="기기 수")],
        "dimensions": [Dimension(table="d.gadget", column="region", label="지역")],
        "filters": [HELD_OPEN],
        "assumed_terms": [read],
    }

    def run(_table: str, sql: str, *_args, **_kwargs) -> QueryResult:
        db = duckdb.connect()
        db.execute("CREATE SCHEMA d")
        db.execute(
            "CREATE TABLE d.gadget (gadget_id VARCHAR, region VARCHAR, state VARCHAR, paid VARCHAR)"
        )
        db.executemany("INSERT INTO d.gadget VALUES (?, ?, ?, ?)", stock)
        [duck] = sqlglot.transpile(str(sql), read="trino", write="duckdb")
        found = db.sql(duck)
        rows = [[None if v is None else str(v) for v in row] for row in found.fetchall()]
        return QueryResult([c[0] for c in found.description], rows, 0)

    asked: list[str] = []

    def direct(said: str, _known, _periods) -> PathAnswer:
        asked.append(said)
        return PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["EU 2, US 1"]])

    writer = FakeModel(QuerySpec.model_validate(written | spec).model_dump(mode="json"))
    got = answer(
        question, known, client=writer, model_id="m", run_sql=run, today=TODAY,
        later=[LaterPath("direct", direct)],
    )  # fmt: skip
    assert len(writer.calls) == 1  # no reading of it is a call of its own
    return got, asked


@pytest.mark.parametrize("language", BY_REGION)
def test_the_readings_of_a_guessed_word_are_compared_each_in_the_other_s_place(language):
    """The spec keeps its rows by the first reading already. The second was added to it, so the
    unpaid gadgets were counted among the open ones alone and "agreed" with them: the US, with
    one more unpaid than open, was answered as if the word had one meaning."""
    got, asked = _by_region(language, [*STOCK, SHUT, LATE])
    assert got.status == "needs_clarification" and not asked
    assert got.clarification is not None
    assert got.clarification.term == BY_REGION[language][1]
    assert [o.label for o in got.clarification.options] == ["상태: open", "납부 여부: N"]


@pytest.mark.parametrize("language", BY_REGION)
def test_a_guessed_word_whose_readings_count_the_same_is_answered(language):
    """A question whose answer is the same however it is replied to is not put to the person."""
    got, asked = _by_region(language, [*STOCK, SHUT])
    assert got.status == "answered" and got.engine == "queryspec" and not asked
    assert sorted(got.rows) == [["EU", "2"], ["US", "1"]]
    assert "clarify.options_agree" in {n.code for n in got.notes}


@pytest.mark.parametrize("language", BY_REGION)
@pytest.mark.parametrize("left", [{"unsupported": "한 칸의 목록"}, {"refused_for": "shape"}])
def test_a_question_left_for_its_shape_is_not_answered_by_the_part_its_spec_says(language, left):
    """Its spec says less than was asked (the one cell with every region in it), and says so.
    Where the readings of a word counted the same of that part, the part was the answer, and the
    path that could write the rest was not asked at all. Of the rest the readings are not
    compared, so the person is asked, and no path is begun on a guess."""
    got, asked = _by_region(language, [*STOCK, SHUT], answerable=False, **left)
    assert got.status == "needs_clarification" and not got.rows and not asked
    assert got.clarification is not None
    assert got.clarification.term == BY_REGION[language][1]


@pytest.mark.parametrize(
    "counted",
    [
        Measure(metric="d.gadget.all", label="기기 수", filters=[HELD_OPEN]),
        Measure(metric="d.gadget.opened", label="열린 기기 수"),
    ],
    ids=["of the figure", "of its metric"],
)
def test_a_reading_a_figure_holds_by_itself_is_not_compared(counted):
    """Kept in the figure's own rows, the first reading stays under every option: none of them is
    read in its place, so what they would count is not known."""
    got, asked = _by_region("ko", [*STOCK, SHUT], filters=[], measures=[counted])
    assert got.status == "needs_clarification" and not asked


def test_a_condition_the_options_do_not_read_is_kept_by_each_of_them():
    """A region said in the question is no reading of the word: both readings are of it."""
    europe = Condition(table="d.gadget", column="region", op="=", value="EU")
    got, _ = _by_region("ko", [*STOCK, SHUT, LATE], filters=[europe, HELD_OPEN])
    assert got.status == "answered" and got.rows == [["EU", "2"]]
    assert "clarify.options_agree" in {n.code for n in got.notes}


def _held(column: str, op: str, value: str | list[str] = "", **more: object) -> Condition:
    return Condition(**({"table": "d.gadget", "column": column, "op": op, "value": value} | more))


IN_EUROPE = _held("region", "=", "EU")


@pytest.mark.parametrize(
    ("own", "kept"),
    [
        ([HELD_OPEN], []),
        ([_held("state", "in", ["open"])], []),
        ([_held("state", "=", "open", table="d.gadget_before")], []),
        ([IN_EUROPE, HELD_OPEN], [IN_EUROPE]),
        # None of these is a reading of the word, and each would stay under every one of them.
        ([_held("state", "!=", "open")], None),
        ([_held("state", "=", "shut")], None),
        ([_held("state", "in", code_set="closed")], None),
        ([_held("paid", "is not null"), HELD_OPEN], None),
    ],
    ids=["it", "listed", "of a former name", "beside another", "not it", "another value",
         "a set of codes", "the other's column"],
)  # fmt: skip
def test_only_the_spec_s_own_reading_of_the_word_gives_way(own, kept):
    known = namesake_known(metric("d.gadget", "all", "기기 수"))
    known = known.model_copy(update={"table_aliases": {"d.gadget_before": "d.gadget"}})
    counted = [Measure(metric="d.gadget.all", label="n")]
    spec = QuerySpec(answerable=True, measures=counted, filters=own)
    apart = without_readings(known, spec, [HELD_OPEN, _held("paid", "in", ["N"])])
    assert (None if apart is None else apart.filters) == kept


def test_a_set_of_codes_is_no_reading_by_the_rows_with_nothing_written():
    """The condition of a set writes no value of its own."""
    known = namesake_known(metric("d.gadget", "all", "기기 수"))
    counted = [Measure(metric="d.gadget.all", label="n")]
    in_set = _held("state", "in", code_set="closed")
    spec = QuerySpec(answerable=True, measures=counted, filters=[in_set])
    assert without_readings(known, spec, [_held("state", "in", [""]), HELD_OPEN]) is None


@pytest.mark.parametrize(
    "counted",
    [
        Measure(metric="d.gadget.all", label="n", divide_by="d.gadget.opened"),
        Measure(metric="d.gadget.all_per_open", label="n"),
    ],
    ids=["of the figure", "of its metric"],
)
def test_a_reading_what_a_figure_is_divided_by_holds_stays_under_every_option(counted):
    only_open = Filter(column="state", op="=", value="open")
    everything = metric("d.gadget", "all", "기기 수")
    opened = metric("d.gadget", "opened", "열린 기기 수", filters=[only_open])
    each = metric("d.gadget", "all_per_open", "열린 기기당").model_copy(
        update={"divide_by": opened.id}
    )
    known = namesake_known(everything, opened, each)
    readings = [HELD_OPEN, _held("paid", "in", ["N"])]
    spec = QuerySpec(answerable=True, measures=[counted], filters=[HELD_OPEN])
    assert without_readings(known, spec, readings) is None
    # A figure of all of them holds no reading by itself.
    plain = spec.model_copy(update={"measures": [Measure(metric=everything.id, label="n")]})
    apart = without_readings(known, plain, readings)
    assert apart is not None and apart.filters == []


def _unmeasured(known: KnowledgeSnapshot) -> KnowledgeSnapshot:
    for descriptor in known.tables:
        if descriptor.id.endswith("_devices"):
            descriptor.rows = 1_000_000
            held = next(c for c in descriptor.columns if c.name == "uploadinformation_uploadid")
            held.values = []
    return known


def _two_ids() -> QuerySpec:
    spec = _counted_by("dw.hub_uploads", "uploadid", "up-0001")
    spec.filters[0].op = "in"
    spec.filters[0].value = ["up-0001", "up-0002"]
    return spec


QUESTION = "up-0001과 up-0002 업로드의 서비스별 단말 수"


def test_a_service_one_id_could_not_be_checked_in_is_asked_among_the_holders():
    """C3: absent for one id, not told for the other: it may hold the second, so it is
    asked among the holders, as for a single id not told (never dropped unsaid)."""
    known = _unmeasured(_uploads_known())

    def probe(table_id, _column, value):
        if table_id == "dw.charlie_devices":
            return False if value == "up-0001" else None
        return True

    moved, asking, said = held_apart(known, _two_ids(), QUESTION, probe)
    assert moved is None and said is None and asking is not None
    assert sorted(o.label for o in asking.options) == ["Alpha", "Bravo", "Charlie"]


def test_a_service_measured_absent_for_every_id_is_left_out():
    """C3: absent for each id asked: not a holder, the others counted apart."""
    known = _unmeasured(_uploads_known())

    def probe(table_id, _column, _value):
        return table_id != "dw.charlie_devices"

    moved, asking, said = held_apart(known, _two_ids(), QUESTION, probe)
    assert asking is None and moved is not None and said is not None
    assert said.code == "service.each" and said.params["services"] == "Alpha, Bravo"
    assert [m.table for m in moved.measures] == ["dw.alpha_devices", "dw.bravo_devices"]


def _with_departments(*, reachable: bool = True) -> KnowledgeSnapshot:
    known = _uploads_known()
    department = table(
        "dw.departments",
        [column("dept_id", "string", "identifier"), column("country", "string", "attribute")],
        role="dimension", key_columns=["dept_id"], key_verified=True,
    )  # fmt: skip
    known.tables.append(department)
    for descriptor in known.tables:
        if descriptor.id.endswith("_devices") or descriptor.id == "dw.hub_uploads":
            if not reachable and descriptor.id == "dw.charlie_devices":
                continue
            descriptor.columns.append(column("dept_id", "string", "identifier"))
            known.joins.append(join(descriptor.id, department.id, ("dept_id", "dept_id")))
    return known


KR = Condition(table="dw.departments", column="country", op="=", value="KR")


@pytest.mark.parametrize("where", ["measure", "spec"])
def test_each_service_part_keeps_a_condition_on_another_table_and_its_join(where):
    """C2: a condition on another table (the measure's own or the spec's) kept by every
    service's part, its table joined: it was dropped, every part counted every
    department."""
    known = _with_departments()
    spec = _counted_by("dw.hub_uploads", "uploadid", "up-0001")
    if where == "measure":
        spec.measures[0].filters = [KR]
    else:
        spec.filters.append(KR)
    question = "up-0001 업로드의 한국 부서 단말 수를 서비스별로 비교"
    moved, asking, said = held_apart(known, spec, question)
    assert asking is None and moved is not None and said is not None
    assert said.code == "service.each"
    sql = compile_plan(known, moved, today_is=TODAY).sql
    assert "'KR'" in sql and '"departments"' in sql
    for part in moved.measures:
        assert unkept(known, [KR], moved, part) == []


def test_a_split_that_cannot_keep_a_condition_is_not_made():
    """C2: one service's table reaches the condition's table by no join: no split
    (asked among the services), never a part counted without it."""
    known = _with_departments(reachable=False)
    spec = _counted_by("dw.hub_uploads", "uploadid", "up-0001")
    spec.measures[0].filters = [KR]
    moved, asking, _ = held_apart(known, spec, "up-0001 업로드의 한국 부서 단말 수 서비스별")
    assert moved is None and asking is not None


def test_unkept_names_a_condition_missing_or_out_of_reach():
    known = _with_departments(reachable=False)
    spec = _counted_by("dw.alpha_devices", "uploadinformation_uploadid", "up-0001")
    [measure] = spec.measures
    assert unkept(known, [KR], spec, measure) == [KR]  # not held
    held = spec.model_copy(update={"filters": [*spec.filters, KR]})
    assert unkept(known, [KR], held, held.measures[0]) == []
    away = _counted_by("dw.charlie_devices", "uploadinformation_uploadid", "up-0001")
    away = away.model_copy(update={"filters": [*away.filters, KR]})
    assert unkept(known, [KR], away, away.measures[0]) == [KR]  # no join to it
