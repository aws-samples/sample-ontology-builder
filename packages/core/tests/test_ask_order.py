"""Three answer-path cases: a metric question back among several services' figures asked
before the service; a namesake asked on a word most figures are named with; a quoted
value measured only when a service was asked. Synthetic tables only; the model is a
fake."""

import sys
from datetime import date
from pathlib import Path as FilePath

sys.path.insert(0, str(FilePath(__file__).parent))
from test_name_collisions import known as gadgets
from test_name_collisions import metric
from test_query import FakeModel
from test_query_semantics import column, snapshot, table
from test_service_choice import devices, knowing, service

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge
from core.knowledge.name_collisions import with_name_collisions
from core.query.answer import answer
from core.query.metric_choice import metric_choice, namesake_choice
from core.query.spec import AssumedTerm, Condition, Dimension, Measure, QuerySpec, RecordSource
from core.query.value_probe import forget_measured

# --- 1. The service first, then its own metrics ---------------------------------------


def _count(table_id: str, name: str, label: str, *, synonyms=(), filters=()) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"{table_id}.{name}", name=name, label=label, synonyms=list(synonyms),
        table=table_id, aggregation="count_distinct", target_column="id",
        filters=list(filters), time_column=None,
    )  # fmt: skip


WORD = "등록 단말 수"
# Alpha has two figures of the word (every device, the activated ones), Bravo one: the
# word is a collision across services, one of them with two members.
ALPHA_ALL = _count("dw.alpha_devices", "all", "전체 단말 수", synonyms=[WORD])
ALPHA_ON = _count(
    "dw.alpha_devices", "on", "활성 단말 수", synonyms=[WORD],
    filters=[Filter(column="a00", op="=", value="on")],
)  # fmt: skip
BRAVO_ON = _count(
    "dw.bravo_devices", "on", "활성 단말 수", synonyms=[WORD],
    filters=[Filter(column="b00", op="=", value="on")],
)  # fmt: skip
QUESTION = "등록 단말 수 알려줘"


def _services_with(*extra_tables: TableKnowledge, metrics=(ALPHA_ALL, ALPHA_ON, BRAVO_ON)):
    base = knowing()
    tables = [*base.tables, *extra_tables]
    terms = base.terms
    if extra_tables:
        terms = [
            service(
                "alpha", "dw.alpha_devices", "dw.alpha_campaigns", *(t.id for t in extra_tables)
            ),
            *(t for t in base.terms if t.term != "Alpha"),
        ]
    # The devices are one concept by their ids: the services' figures of one subject.
    [concept] = base.concepts
    concept = concept.model_copy(
        update={"identifiers": [f"{t.id}.id" for t in tables if t.id.endswith(("_devices", "_eu"))]}
    )
    return with_name_collisions(
        base.model_copy(
            update={
                "tables": tables, "terms": terms, "metrics": list(metrics), "concepts": [concept]
            }
        )
    )  # fmt: skip


def _spec(m: MetricKnowledge, **update) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[Measure(metric=m.id, label=m.label)], **update)


def _asked(data, spec: QuerySpec, question: str = QUESTION, **options):
    return answer(
        question, data, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["5"]], 0), today=date(2026, 7, 30), **options,
    )  # fmt: skip


def test_a_question_leaving_the_service_open_asks_the_service_before_the_metric():
    data = _services_with()
    assert {frozenset(c.metrics) for c in data.name_collisions} >= {
        frozenset({ALPHA_ALL.id, ALPHA_ON.id, BRAVO_ON.id})
    }
    got = _asked(data, _spec(ALPHA_ALL))
    assert got.status == "needs_clarification"
    assert got.clarification.question.startswith("어느 서비스")
    assert {o.label for o in got.clarification.options} >= {"Alpha", "Bravo"}


def test_a_metric_ask_spanning_services_asks_the_service_and_its_pick_its_own_metrics():
    data = _services_with()
    _, asking = metric_choice(data, _spec(ALPHA_ALL), QUESTION)
    assert asking is not None and asking.question.startswith("어느 서비스")
    assert [o.label for o in asking.options] == ["Alpha", "Bravo"]
    assert [[r.table for r in o.refers] for o in asking.options] == [
        ["dw.alpha_devices"],
        ["dw.bravo_devices"],
    ]
    # Alpha picked (the conversation's pick, or the question naming it): Alpha's two
    # figures asked, Bravo's never an option.
    for chosen, question in ((["dw.alpha_devices"], QUESTION), ([], "Alpha " + QUESTION)):
        _, asking = metric_choice(data, _spec(ALPHA_ALL), question, chosen)
        assert asking is not None and "어느 지표" in asking.question
        assert {r.table for o in asking.options for r in o.refers} == {"dw.alpha_devices"}
        assert len(asking.options) == 2
    # Bravo picked: one figure of it, nothing asked.
    _, asking = metric_choice(data, _spec(BRAVO_ON), QUESTION, ["dw.bravo_devices"])
    assert asking is None


def test_two_names_of_one_computation_are_one_option():
    # A third metric of Alpha computing what 활성 단말 수 does under another name: asked
    # which metric, the person would choose between two names of one number.
    again = _count(
        "dw.alpha_devices", "on_again", "활성화된 단말 수", synonyms=[WORD],
        filters=[Filter(column="a00", op="=", value="on")],
    )  # fmt: skip
    data = _services_with(metrics=(ALPHA_ALL, ALPHA_ON, again, BRAVO_ON))
    _, asking = metric_choice(data, _spec(ALPHA_ALL), QUESTION, ["dw.alpha_devices"])
    assert asking is not None and "어느 지표" in asking.question
    assert len(asking.options) == 2
    # Only names of one computation left: nothing to ask.
    data = _services_with(metrics=(ALPHA_ON, again, BRAVO_ON))
    _, asking = metric_choice(data, _spec(ALPHA_ON), QUESTION, ["dw.alpha_devices"])
    assert asking is None


def test_a_region_s_copy_of_a_table_is_one_option_not_one_per_copy():
    copy = devices("alpha", 3).model_copy(
        update={"id": "dw.alpha_devices_eu", "name": "alpha_devices_eu", "label": "Alpha 단말(EU)"}
    )
    eu_all = _count("dw.alpha_devices_eu", "all", "전체 단말 수", synonyms=[WORD])
    eu_on = _count(
        "dw.alpha_devices_eu", "on", "활성 단말 수", synonyms=[WORD],
        filters=[Filter(column="a00", op="=", value="on")],
    )  # fmt: skip
    data = _services_with(copy, metrics=(ALPHA_ALL, ALPHA_ON, eu_all, eu_on))
    _, asking = metric_choice(data, _spec(ALPHA_ALL), QUESTION)
    # Two definitions, each on both copies: two options, not four.
    assert asking is not None and "어느 지표" in asking.question
    assert [o.label.split(" (")[0] for o in asking.options] == ["전체 단말 수", "활성 단말 수"]


def test_a_copy_counting_its_rows_by_another_key_is_the_same_option():
    """One region's copy counts its devices by its key, another by a second identifier
    counted one a row: one figure, one option per definition."""
    keyed = {"key_columns": ["id"], "key_verified": True}
    copy = devices("alpha", 3).model_copy(
        update={
            "id": "dw.alpha_devices_eu",
            "name": "alpha_devices_eu",
            "label": "Alpha 단말(EU)",
            "unique_sets": [["ref"]],
            **keyed,
        }
    )
    ref = ColumnKnowledge(name="ref", type="string", role="identifier")
    copy = copy.model_copy(update={"columns": [*copy.columns, ref]})
    by_ref = {"target_column": "ref"}
    eu_all = _count("dw.alpha_devices_eu", "all", "전체 단말 수", synonyms=[WORD]).model_copy(
        update=by_ref
    )
    eu_on = _count(
        "dw.alpha_devices_eu", "on", "활성 단말 수", synonyms=[WORD],
        filters=[Filter(column="a00", op="=", value="on")],
    ).model_copy(update=by_ref)  # fmt: skip
    data = _services_with(copy, metrics=(ALPHA_ALL, ALPHA_ON, eu_all, eu_on))
    data = data.model_copy(
        update={
            "tables": [
                t.model_copy(update={**keyed, "columns": [*t.columns, ref]})
                if t.id == "dw.alpha_devices"
                else t
                for t in data.tables
            ]
        }
    )
    _, asking = metric_choice(data, _spec(ALPHA_ALL), QUESTION)
    assert asking is not None and "어느 지표" in asking.question
    assert [o.label.split(" (")[0] for o in asking.options] == ["전체 단말 수", "활성 단말 수"]


# --- 2. A namesake named by a word specific to it -------------------------------------

DONE = Filter(column="state", op="=", value="on")
CLIENT_OK = Filter(column="state", op="in", value=["on", "off"])
UPDATED = metric(
    "d.gadget", "updated", "업데이트 완료율", synonyms=["업데이트 성공률"], filters=[DONE]
)
CLIENT_RATE = metric(
    "d.gadget", "client_ok", "클라이언트 상태 성공률(완료 기기 기준)",
    synonyms=["업데이트 성공률", "기기 성공률"], filters=[CLIENT_OK],
)  # fmt: skip
# The catalog names most of its figures with "기기" (what they count): a word of no one
# figure.
FILLER = [metric("d.signup", f"n{i}", f"기기 지표 {i}", aggregation="count") for i in range(30)]
ASSIGNED = "배정된 기기 중 업데이트가 완료된 기기의 비율은?"


def test_a_word_most_of_the_catalog_s_figures_have_names_no_namesake():
    data = gadgets(UPDATED, CLIENT_RATE, *FILLER)
    _, asking, _ = namesake_choice(data, _spec(UPDATED), ASSIGNED)
    assert asking is None
    # A word few figures have, or the name both share, still names it: asked.
    for question in ("기기 상태 성공률은?", "업데이트 성공률 알려줘"):
        _, asking, _ = namesake_choice(data, _spec(UPDATED), question)
        assert asking is not None, question
        assert len(asking.options) == 2


def test_only_the_person_s_words_settle_a_namesake_never_the_model_s_assumption():
    """A condition the model assumed, which the question does not say, is its guess: the
    definition is asked. The same condition said in a word of the question that tells
    the spec's metric apart by itself settles; a word all options share does not."""
    data = gadgets(UPDATED, CLIENT_RATE, *FILLER)
    question = "업데이트 성공률 알려줘"
    own = AssumedTerm(
        term="업데이트가 완료된", meaning="state가 on",
        refers=[{"table": "d.gadget", "column": "state", "values": ["on"]}],
    )  # fmt: skip
    assumed = _spec(UPDATED, assumed_terms=[own])
    # Not said: asked, whatever the model assumed or filtered by.
    assert namesake_choice(data, assumed, question)[1] is not None
    by_filter = _spec(
        UPDATED, filters=[Condition(table="d.gadget", column="state", op="=", value="on")]
    )
    assert namesake_choice(data, by_filter, question)[1] is not None
    # Said by the person in a word only the spec's metric has ("완료율"): settled.
    told = AssumedTerm(
        term="완료율 기준", meaning="state가 on",
        refers=[{"table": "d.gadget", "column": "state", "values": ["on"]}],
    )  # fmt: skip
    spec, asking, _ = namesake_choice(
        data, _spec(UPDATED, assumed_terms=[told]), "완료율 기준 업데이트 성공률 알려줘"
    )
    assert asking is None and spec.measures[0].metric == UPDATED.id
    # A word the question says that every option is named by ("성공률"), or a value both
    # definitions hold ("on"), settles nothing, whatever meaning the model attached to
    # it.
    shared = AssumedTerm(
        term="성공률", meaning="완료 상태만 분모",
        refers=[{"table": "d.gadget", "column": "state", "values": ["on"]}],
    )  # fmt: skip
    assert namesake_choice(data, _spec(UPDATED, assumed_terms=[shared]), question)[1] is not None
    assert namesake_choice(data, by_filter, "state on 기준 업데이트 성공률")[1] is not None
    # A condition the alternative has, not the spec's metric: asked, even said.
    theirs = _spec(
        UPDATED,
        filters=[Condition(table="d.gadget", column="state", op="in", value=["on", "off"])],
    )
    assert namesake_choice(data, theirs, "state on off 업데이트 성공률")[1] is not None


# --- 2b. A per-service split keeps the measure's whole computation ---------------------


def test_a_ratio_metric_is_never_split_by_service_into_a_sum():
    """An average per upload (rows over distinct uploads) split per service would lose
    its denominator (3 becoming 6): the split is refused, the service asked;
    a plain count still splits."""
    from test_service_choice import _counted_by, _uploads_known

    from core.query.service_choice import held_apart

    known = _uploads_known()
    hub = "dw.hub_uploads"
    uploads = MetricKnowledge(
        id="m.uploads", name="uploads", label="업로드 수", table=hub,
        aggregation="count_distinct", target_column="uploadid", time_column=None,
    )  # fmt: skip
    per_upload = MetricKnowledge(
        id="m.per_upload", name="per_upload", label="업로드당 평균 단말 수", table=hub,
        aggregation="count", target_column=None, time_column=None, divide_by=uploads.id,
    )  # fmt: skip
    known = known.model_copy(update={"metrics": [*known.metrics, uploads, per_upload]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=per_upload.id, label=per_upload.label)],
        filters=[Condition(table=hub, column="uploadid", op="in", value=["up-0001", "up-0002"])],
    )
    moved, asking, _ = held_apart(
        known, spec, "up-0001과 up-0002의 업로드당 평균 단말 수를 서비스별로 비교"
    )
    assert moved is None and asking is not None
    # A plain count of the same rows: split, one per service, as before.
    moved, asking, said = held_apart(
        known, _counted_by(hub, "uploadid", "up-0001"), "업로드 up-0001 단말 수"
    )
    assert moved is not None and asking is None and said is not None


# --- 3. A quoted value measured whether or not a service is asked ---------------------


def _profiles() -> tuple:
    devices_table = table(
        "dw.fleet_devices",
        [
            column("device_id", "string", "identifier"),
            ColumnKnowledge(name="profile_name", type="string", role="dimension"),
        ],
        role="dimension",
        label="단말",
        partition_bytes=1000,
    )
    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table="dw.fleet_devices"),
        dimensions=[Dimension(table="dw.fleet_devices", column="device_id", label="단말")],
        filters=[
            Condition(table="dw.fleet_devices", column="profile_name", op="=", value="Kiosk-Plan")
        ],
    )
    return snapshot([devices_table]), spec


def test_a_quoted_value_no_table_holds_is_not_found_never_no_rows():
    forget_measured()
    data, spec = _profiles()
    held = {"value": False}
    probes: list[str] = []

    def run(*a, **k):
        sql = str(a[1])
        if "LIMIT 1" in sql and "SELECT 1" in sql.upper():
            probes.append(sql)
            return QueryResult(["held"], [["1"]] if held["value"] else [], 0)
        return QueryResult(["d0"], [], 0)

    question = "'Kiosk-Plan' 프로파일이 적용된 단말을 보여줘"
    got = answer(
        question, data, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run, today=date(2026, 7, 30),
    )  # fmt: skip
    assert probes, "the quoted value is measured"
    assert got.status == "not_answerable"
    assert "Kiosk-Plan" in got.message and "없습니다" in got.message
    # Held: no rows is the answer, as before.
    forget_measured()
    held["value"] = True
    got = answer(
        question, data, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run, today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status == "answered" and got.rows == []
