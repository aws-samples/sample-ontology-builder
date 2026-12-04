"""Columns of one role across services (knowledge/concept_roles.py), and what reads them:
the service asked back for a role a question names (query/service_choice.py), an empty
answer saying where else the role is, a metric's question back waiting for the service
when every service is asked (query/metric_choice.py), each service's success rate of a
result status (analysis/family_metrics.align_role_rates), and a list of services' codes
named by the project's terms (knowledge/term_labels.py). Synthetic tables only: three
services, each with its own error log and its own device list."""

from datetime import UTC, datetime

from core.analysis.family_metrics import align_role_rates
from core.analysis.interpret import (
    ColumnMeaning,
    Filter,
    InterpretationResult,
    Metric,
    Outcomes,
    TableInterpretation,
)
from core.analysis.interpret import Concept as Meant
from core.analysis.profile import TableProfile
from core.knowledge.concept_roles import ROLE_SOURCE, role_groups
from core.knowledge.concepts import derive_concepts
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    NameCollision,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    ValueLabel,
)
from core.knowledge.model import (
    Filter as KnownFilter,
)
from core.knowledge.term_labels import with_term_labels
from core.query.metric_choice import metric_asked
from core.query.service_choice import empty_elsewhere, service_choice
from core.query.spec import Condition, Dimension, Measure, QuerySpec
from core.sources.catalog import Catalog, Column, Table


def column(
    name, role="code", label="", synonyms=(), values=(), labels=None, type_="string", outcomes=()
):
    return ColumnKnowledge(
        name=name, type=type_, role=role, label=label, synonyms=list(synonyms),
        values=list(values), value_labels=labels or {}, outcomes=list(outcomes),
    )  # fmt: skip


def log(service, code, label, synonyms, values, *, names=("event_id", "tenant", "created")):
    """A service's error log: an event per row, its columns and its error code named its
    own way (no twin of another's by structure)."""
    event, tenant, created = names
    return TableKnowledge(
        id=f"dw.{service}_log", source_id="s", database="dw", name=f"{service}_log",
        role="event", label=f"{service.title()} 오류 로그",
        columns=[
            column(event, role="identifier", label="이벤트 ID"),
            column(tenant, role="identifier", label="고객사 ID"),
            column(created, role="time", type_="timestamp", label="발생 시각"),
            column(f"{service}_model", role="dimension", label="단말 모델", synonyms=["모델명"]),
            column(code, label=label, synonyms=synonyms, values=values),
            column(f"{service}_kind", label="상태", values=["a", "b"]),
        ],
    )  # fmt: skip


OK = ValueLabel(meaning="적용에 성공한 단말")
FAILED = ValueLabel(meaning="적용에 실패한 단말")


def devices(service, state, values, labels, outcomes=()):
    """A service's device list, its result of applying a configuration in a column of its
    own name, no name shared with the others'."""
    return TableKnowledge(
        id=f"dw.{service}_devices", source_id="s", database="dw", name=f"{service}_devices",
        role="dimension", label=f"{service.title()} 단말",
        columns=[
            column("device_id", role="identifier", label="단말 ID"),
            column(state, role="dimension", label=f"{service} 고유 상태", values=values,
                   labels=labels, outcomes=outcomes),
        ],
    )  # fmt: skip


def service(name, *tables, synonyms=()):
    return TermKnowledge(
        term=name, meaning=f"{name} 서비스", refers=[TermRef(table=t) for t in tables],
        synonyms=list(synonyms), source="knowledge-edit:test", added_by="t",
        added_at=datetime.now(UTC),
    )  # fmt: skip


def knowing(*extra_terms, metrics=(), collisions=()):
    tables = [
        log("alpha", "err_code", "에러 코드", ["오류 코드"], ["E1", "E2"]),
        log("bravo", "agent_error", "에이전트 오류 코드", ["오류 코드", "에러 코드"], ["501"],
            names=("log_id", "customer", "logged")),
        log("charlie", "fail_code", "실패 사유 코드", ["오류 코드"], ["NO_LICENSE"],
            names=("row_id", "owner", "at")),
        # Alpha's result is its policy record's, a record per device apart from its list.
        TableKnowledge(
            id="dw.alpha_status", source_id="s", database="dw", name="alpha_status",
            role="snapshot", label="Alpha 정책 상태",
            columns=[
                column("record_id", role="identifier", label="기록 ID"),
                column("device_id", role="identifier", label="단말 ID"),
                column("laststatus", role="dimension", label="최종 적용 상태",
                       values=["Success", "Fail", "Pending"],
                       outcomes=[Outcomes(success=["Success"], failure=["Fail"])]),
            ],
        ),
        devices("alpha", "lifecycle", ["Active", "Retired"], {}),
        devices("bravo", "state", ["Applied", "ApplyFailed", "New"],
                {"Applied": OK, "ApplyFailed": FAILED},
                [Outcomes(success=["Applied"], failure=["ApplyFailed"])]),
        devices("charlie", "detail", ["Done", "Broken"], {}),
    ]  # fmt: skip
    return derive_concepts(
        KnowledgeSnapshot(
            project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
            tables=tables, joins=[], code_domains=[],
            concepts=[
                # The analysis named an error code in one service's log only.
                Concept(
                    name="error_code", label="에러 코드", identifiers=["dw.alpha_log.err_code"]
                ),
                Concept(
                    name="device", label="단말",
                    identifiers=[
                        *(f"dw.{s}_devices.device_id" for s in ("alpha", "bravo", "charlie")),
                        "dw.alpha_status.device_id",
                    ],
                ),
                Concept(name="policy_record", label="정책 기록",
                        identifiers=["dw.alpha_status.record_id"]),
            ],
            metrics=list(metrics), name_collisions=list(collisions),
            terms=[
                service("Alpha", "dw.alpha_log", "dw.alpha_devices", "dw.alpha_status",
                        synonyms=["Alpha Suite"]),
                service("Bravo", "dw.bravo_log", "dw.bravo_devices", synonyms=["BRV"]),
                service("Charlie", "dw.charlie_log", "dw.charlie_devices"),
                *extra_terms,
            ],
        )
    )  # fmt: skip


def concept(snapshot, name):
    return next(c for c in snapshot.concepts if c.name == name)


def unique_ids(snapshot):
    """Each device list's id and each policy record's id counted unique, as
    verify_identities measures them."""
    keys = {"alpha_status": ["record_id"]}
    return snapshot.model_copy(
        update={
            "tables": [
                t.model_copy(update={"unique_sets": [keys.get(t.name, ["device_id"])]})
                if t.name.endswith(("_devices", "_status"))
                else t
                for t in snapshot.tables
            ]
        }
    )


def test_each_services_error_code_is_one_concepts_role_binding_never_its_identity():
    snapshot = knowing()
    error = concept(snapshot, "error_code")
    assert {(b.table, b.column, b.service) for b in error.role_bindings} == {
        ("dw.alpha_log", "err_code", "Alpha"),
        ("dw.bravo_log", "agent_error", "Bravo"),
        ("dw.charlie_log", "fail_code", "Charlie"),
    }
    # Bound by role: no reference into another service's codes, no instance IRI.
    assert [b.table for b in error.bindings] == ["dw.alpha_log"]
    # A one-word name ("상태"), a dimension (a model), an identifier: no role of their own.
    grouped = {c for group in role_groups(snapshot) for _, c in group}
    assert not grouped & {"alpha_kind", "alpha_model", "tenant", "event_id"}


def test_result_statuses_of_one_concepts_rows_are_a_role_of_their_own():
    snapshot = derive_concepts(unique_ids(knowing()))
    roles = [c for c in snapshot.concepts if c.source == ROLE_SOURCE]
    assert len(roles) == 1
    [state] = roles
    by_table = {b.table: b for b in state.role_bindings}
    assert set(by_table) == {"dw.alpha_status", "dw.bravo_devices"}
    # The success and failure values, where the values or their labels say them.
    assert (by_table["dw.alpha_status"].success, by_table["dw.alpha_status"].failure) == (
        ["Success"],
        ["Fail"],
    )
    assert by_table["dw.bravo_devices"].success == ["Applied"]
    # Derived again the same, its words kept; gone with the columns that made it.
    again = derive_concepts(snapshot)
    assert concept(again, state.name).role_bindings == state.role_bindings
    bare = again.model_copy(
        update={"tables": [t for t in again.tables if t.name != "bravo_devices"]}
    )
    assert not [c for c in derive_concepts(bare).concepts if c.source == ROLE_SOURCE]


def top_codes(table="dw.alpha_log", code="err_code"):
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=table, aggregation="count", label="오류 건수")],
        dimensions=[Dimension(table=table, column=code, label="오류 코드")],
    )


def test_a_role_the_question_names_with_no_service_is_asked_back_per_service():
    spec, asked, said = service_choice(knowing(), top_codes(), "9월 오류 코드 상위 5개")
    assert spec == top_codes() and said is None and asked is not None
    assert asked.question == "어느 서비스 기준으로 볼까요? Alpha, Bravo, Charlie"
    assert [[r.table for r in o.refers] for o in asked.options] == [
        ["dw.alpha_log"],
        ["dw.bravo_log"],
        ["dw.charlie_log"],
    ]


def test_a_service_named_or_a_role_not_asked_about_is_answered():
    snapshot = knowing()
    assert service_choice(snapshot, top_codes(), "Alpha 9월 오류 코드 상위 5개")[1] is None
    assert service_choice(snapshot, top_codes(), "Alpha Suite의 오류 코드 상위 5개")[1] is None
    # Named another service: asked between it and the one read.
    asked = service_choice(snapshot, top_codes(), "BRV 오류 코드 상위 5개")[1]
    assert asked is not None and [o.label for o in asked.options] == ["Bravo", "Alpha"]
    # A breakdown the question does not name as the role: as before, nothing asked.
    by_model = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.alpha_log", aggregation="count", label="이벤트 수")],
        dimensions=[Dimension(table="dw.alpha_log", column="alpha_model", label="단말 모델")],
    )
    assert service_choice(snapshot, by_model, "단말 모델별 이벤트 수") == (by_model, None, None)


def test_an_empty_answer_on_one_binding_says_the_other_services_hold_the_role():
    said = empty_elsewhere(knowing(), top_codes(), "Alpha 9월 오류 코드 상위 5개")
    assert said is not None and said.code == "service.elsewhere_empty"
    assert said.params["others"] == "Bravo, Charlie"
    assert said.params["concept"] == "에러 코드"
    assert empty_elsewhere(knowing(), top_codes(), "9월 이벤트 수") is None


def rates(*labels):
    return [
        MetricKnowledge(
            id=f"dw.alpha_status.rate_{i}", name=f"rate_{i}", label=label,
            synonyms=["적용 성공률"], table="dw.alpha_status", aggregation="count",
            target_column=None, time_column=None,
            # Each its own condition: two definitions (one written twice is one figure).
            filters=[KnownFilter(column="laststatus", op="=", value=f"Success{i or ''}")],
        )
        for i, label in enumerate(labels)
    ]  # fmt: skip


def test_every_service_asked_waits_for_the_service_before_one_services_two_definitions():
    metrics = rates("적용 성공률(전체)", "적용 성공률(완료)")
    collision = NameCollision(word="적용 성공률", metrics=[m.id for m in metrics])
    snapshot = derive_concepts(unique_ids(knowing(metrics=metrics, collisions=[collision])))
    # Whether every service is asked is the spec's reading (stated_scopes), unknown before
    # one is written: the early check waits for it either way, and the service is asked
    # first from the spec's figure, as the spec path asks it of a question naming none
    # (it did before too: the early check had asked the definitions first, by the words).
    for question in ["적용 성공률 알려줘", "서비스별 적용 성공률 알려줘"]:
        assert metric_asked(snapshot, question) is None
        spec = QuerySpec(answerable=True, measures=[Measure(metric=metrics[0].id, label="성공률")])
        asked = service_choice(snapshot, spec, question)[1]
        assert asked is not None and [o.label for o in asked.options] == ["Alpha", "Bravo"]


def interpreted(name, *metrics):
    return InterpretationResult(
        database="dw", table=name, status="interpreted",
        interpretation=TableInterpretation(
            label=name, description="", role="dimension", grain="단말 하나",
            grain_columns=["device_id"],
            concepts=[Meant(name="device", label="단말", identifier_columns=["device_id"])],
            columns=[ColumnMeaning(column="state", label="적용 상태", description="",
                                   role="dimension")],
            metrics=list(metrics),
        ),
    )  # fmt: skip


def test_a_services_result_status_with_no_rate_gets_the_roles_rate_named_alike():
    known = derive_concepts(unique_ids(knowing()))
    catalog = Catalog(
        captured_at=datetime.now(UTC), databases=["dw"],
        tables=[
            Table(database="dw", name=n, columns=[Column(name="device_id", type="string"),
                                                  Column(name=c, type="string")])
            for n, c in (("bravo_devices", "state"), ("alpha_status", "laststatus"))
        ],
    )  # fmt: skip
    own = Metric(
        name="ok_rate", label="성공률", description="", aggregation="count",
        filters=[Filter(column="laststatus", op="=", value="Success")], divide_by="all",
    )  # fmt: skip
    every = Metric(name="all", label="전체", description="", aggregation="count")
    results = {
        "dw.bravo_devices": interpreted("bravo_devices"),
        "dw.alpha_status": interpreted("alpha_status", own, every),
    }
    profiles = {
        k: TableProfile(database="dw", table=k.split(".")[1], status="profiled") for k in results
    }
    out = align_role_rates(catalog, results, profiles, known)
    added = out["dw.bravo_devices"].interpretation.metrics
    assert [(m.aggregation, m.filters, m.divide_by) for m in added] == [
        ("count", [Filter(column="state", op="in", value=["Applied"])], "state_finished"),
        ("count", [Filter(column="state", op="in", value=["Applied", "ApplyFailed"])], None),
    ]
    role = next(c for c in known.concepts if c.source == ROLE_SOURCE)
    assert added[0].label == f"{role.label} 성공률(결과 확정 기준)"
    # A table with its own rate on the column, and no knowledge yet: as they were.
    assert out["dw.alpha_status"] is results["dw.alpha_status"]
    assert align_role_rates(catalog, results, profiles, None) is results


def test_a_list_of_services_codes_is_named_by_the_terms_naming_them():
    registry = TableKnowledge(
        id="dw.registry", source_id="s", database="dw", name="registry", role="dimension",
        columns=[
            column("service_code", values=["ALP", "BRV", "INTERNAL_C", "ZZ"]),
            column("country", values=["BRV", "KR"]),
            column("named", values=["ALP", "BRV"], labels={"ALP": ValueLabel(meaning="코드표")}),
        ],
    )  # fmt: skip
    alias = TermKnowledge(
        term="INTERNAL_C", meaning="Charlie는 내부적으로 INTERNAL_C로 표기된다.",
        source="source-context:s:1", added_by="ctx", added_at=datetime.now(UTC),
    )  # fmt: skip
    snapshot = knowing(alias).model_copy(update={"tables": [*knowing().tables, registry]})
    snapshot = snapshot.model_copy(
        update={
            "terms": [
                t.model_copy(update={"synonyms": [*t.synonyms, "ALP"]}) if t.term == "Alpha" else t
                for t in snapshot.terms
            ]
        }
    )
    labelled = with_term_labels(snapshot).table("dw.registry")
    codes = {c.name: c.value_labels for c in labelled.columns}
    assert {v: label.display for v, label in codes["service_code"].items()} == {
        "ALP": "Alpha (Alpha Suite)",
        "BRV": "Bravo",
        "INTERNAL_C": "Charlie",
    }
    assert codes["service_code"]["BRV"].term == "Bravo"
    # One value alone that is a service's word is no list of services; a code table's
    # label is never replaced.
    assert codes["country"] == {}
    assert codes["named"]["ALP"] == ValueLabel(meaning="코드표")
    # Derived again from the terms: a term gone takes its labels with it.
    gone = with_term_labels(snapshot).model_copy(
        update={"terms": [t for t in snapshot.terms if t.term != "Bravo"]}
    )
    again = {c.name: c.value_labels for c in with_term_labels(gone).table("dw.registry").columns}
    assert "BRV" not in again["service_code"]


def test_a_spec_reading_the_role_of_several_services_on_purpose_is_not_asked_which():
    """One measure a service, already compiled side by side."""
    both = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.alpha_log", column="err_code", aggregation="count", label="Alpha"),
            Measure(table="dw.bravo_log", column="agent_error", aggregation="count", label="Bravo"),
        ],
    )
    for question in ("Alpha와 Bravo의 오류 코드 건수를 비교해줘", "오류 코드 건수 비교"):
        assert service_choice(knowing(), both, question) == (both, None, None)


def test_a_role_broken_down_by_service_is_every_services_answer_not_asked():
    snapshot = knowing()
    alpha = snapshot.table("dw.alpha_log")
    origin = column("origin", values=["Alpha", "Bravo", "Charlie"])
    snapshot = with_term_labels(
        snapshot.model_copy(
            update={
                "tables": [
                    t.model_copy(update={"columns": [*t.columns, origin]}) if t is alpha else t
                    for t in snapshot.tables
                ]
            }
        )
    )
    spec = top_codes().model_copy(
        update={
            "dimensions": [
                *top_codes().dimensions,
                Dimension(table="dw.alpha_log", column="origin", label="서비스"),
            ]
        }
    )
    assert service_choice(snapshot, spec, "서비스별 오류 코드 상위 5개") == (spec, None, None)
    # Without the breakdown, still asked.
    assert service_choice(snapshot, top_codes(), "오류 코드 상위 5개")[1] is not None


def test_a_family_choice_after_the_spec_said_it_cannot_compute_the_shape_is_not_asked():
    """Review Q No 9: the spec refused the shape, a later path read one family member."""
    from core.query.answer import Answer, _shape_refused
    from core.query.path import Fallthrough

    refused = Fallthrough(
        engine="queryspec", kind="shape", reason="두 값 집합을 잇는 축이 없습니다."
    )
    given = Answer(
        question="q", knowledge_version=1, status="answered", engine="ontop", sql="SELECT 1",
        rows=[["3"]], fallthrough=[refused],
    )  # fmt: skip
    from core.knowledge.model import TermRef as Ref
    from core.query.spec import Clarification, Option

    unpicked = Fallthrough(engine="ontop", kind="family.unpicked", reason="x")
    asked = Clarification(
        kind="choice", term="역할", question="어느 범위로 볼까요?",
        options=[Option(label=t, refers=[Ref(table=t)]) for t in ("dw.roles_a", "dw.roles_b")],
    )  # fmt: skip
    # Read beside the registry the figure is counted on: the reason, not the choice.
    said = _shape_refused(given, unpicked, asked, {"dw.registry", "dw.roles_a"})
    assert said is not None and said.status == "not_answerable"
    assert said.message == refused.reason and said.rows == [] and said.clarification is None
    assert said.fallthrough == [refused, unpicked]
    # No spec refusal before it: the family's question stands.
    read = {"dw.registry", "dw.roles_a"}
    assert (
        _shape_refused(given.model_copy(update={"fallthrough": []}), unpicked, asked, read) is None
    )
    # The member is all it read (the figure's own table): which one is the question.
    assert _shape_refused(given, unpicked, asked, {"dw.roles_a"}) is None


def test_a_metrics_pending_proposal_and_its_own_count_key_are_no_column_others_must_hold():
    """Review R No 31: a proposal to count distinct Alpha's own key, read as a column every
    service must carry, left only Alpha: answered from it, 0 rows."""
    live = MetricKnowledge(
        id="dw.alpha_log.errors", name="errors", label="오류 건수", table="dw.alpha_log",
        aggregation="count", target_column=None, time_column="created",
    )  # fmt: skip
    proposal = live.model_copy(update={"aggregation": "count_distinct", "target_column": "a_key"})

    def keyed(*metrics):
        known = knowing(metrics=list(metrics))
        own = column("a_key", role="identifier", label="알파 고유 키")
        return known.model_copy(
            update={
                "tables": [
                    t.model_copy(update={"columns": [*t.columns, own]})
                    if t.id == "dw.alpha_log"
                    else t
                    for t in known.tables
                ]
            }
        )

    spec = top_codes().model_copy(update={"measures": [Measure(metric=live.id, label="오류 건수")]})
    for snapshot in (
        keyed(live.model_copy(update={"proposed": proposal})),
        # The live definition counting Alpha's own key: each service counts by its own.
        keyed(proposal),
    ):
        asked = service_choice(snapshot, spec, "9월 오류 코드 상위 5개")[1]
        assert asked is not None
        assert [o.label for o in asked.options] == ["Alpha", "Bravo", "Charlie"]


def test_a_counted_key_the_spec_also_filters_on_is_a_column_others_must_hold():
    """Counted and held to one value, Alpha's own key is a condition the other services
    cannot apply: Alpha's alone, not offered as theirs."""
    own = column("a_key", role="identifier", label="알파 고유 키")
    known = knowing()
    snapshot = known.model_copy(
        update={
            "tables": [
                t.model_copy(update={"columns": [*t.columns, own]}) if t.id == "dw.alpha_log" else t
                for t in known.tables
            ]
        }
    )
    counted = Measure(
        table="dw.alpha_log", column="a_key", aggregation="count_distinct", label="오류 건수"
    )
    spec = top_codes().model_copy(update={"measures": [counted]})
    asked = service_choice(snapshot, spec, "오류 코드 상위 5개")[1]
    assert asked is not None and [o.label for o in asked.options] == ["Alpha", "Bravo", "Charlie"]
    held = spec.model_copy(
        update={"filters": [Condition(table="dw.alpha_log", column="a_key", op="=", value="k-1")]}
    )
    asked, said = service_choice(snapshot, held, "k-1의 오류 코드 상위 5개")[1:]
    assert asked is None and said is not None and said.code == "service.only"


def test_a_count_of_one_services_key_is_its_rows_another_service_counts_by_its_own():
    """Counted as values, not distinct ones, Alpha's own key is its rows counted all the
    same: the others' logs, keyed otherwise, count theirs (2026-11-30: a count of a JAI
    error log's `id`, no column of JFM's, answered 0 rows from JAI alone)."""
    own = column("a_key", role="identifier", label="알파 고유 키")
    known = knowing()
    snapshot = known.model_copy(
        update={
            "tables": [
                t.model_copy(update={"columns": [*t.columns, own]}) if t.id == "dw.alpha_log" else t
                for t in known.tables
            ]
        }
    )
    counted = Measure(table="dw.alpha_log", column="a_key", aggregation="count", label="오류 건수")
    spec = top_codes().model_copy(update={"measures": [counted]})
    asked, said = service_choice(snapshot, spec, "9월 오류 코드 상위 5개")[1:]
    assert said is None and asked is not None
    assert [o.label for o in asked.options] == ["Alpha", "Bravo", "Charlie"]


def test_a_word_one_service_uses_alone_picks_it_and_the_answer_says_so():
    """The question names no service but a word Bravo's alone ("에이전트 오류"): read from
    Bravo, and said, the others named for the question to be asked of them (2026-11-30:
    a document's 'Failed', one service's state, moved a question to it unsaid)."""
    word = TermKnowledge(
        term="에이전트 오류", meaning="Bravo 에이전트가 보고한 오류",
        refers=[TermRef(table="dw.bravo_log")], source="document:d", added_by="t",
        added_at=datetime.now(UTC),
    )  # fmt: skip
    snapshot = knowing(word)
    spec = top_codes("dw.bravo_log", "agent_error")
    asked, said = service_choice(snapshot, spec, "에이전트 오류 코드 상위 5개")[1:]
    assert asked is None and said is not None and said.code == "service.by_term"
    assert said.params == {"term": "에이전트 오류", "service": "Bravo", "others": "Alpha, Charlie"}
    # Named, the service is the person's pick: nothing said.
    assert service_choice(snapshot, spec, "BRV 에이전트 오류 코드 상위 5개")[1:] == (None, None)
