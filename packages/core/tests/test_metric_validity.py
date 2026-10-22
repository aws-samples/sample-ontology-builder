"""A metric whose meaning is wrong is not published valid: a rate mixing operations of one
outcome column, a condition dropped to make it computable, a use its descriptions forbid,
a definition changed after it was verified (analysis/metric_validity, outcomes, interpret,
family_metrics, knowledge/verify.held_as_verified). Synthetic tables only."""

from datetime import UTC, datetime

from core.analysis.family_metrics import align_family_metrics
from core.analysis.interpret import (
    FORBIDDEN_USE,
    MIXED_OPERATIONS,
    UNEXPRESSED_CONDITION,
    ColumnMeaning,
    Filter,
    InterpretationResult,
    Metric,
    TableInterpretation,
    check,
    evidence,
)
from core.analysis.metric_validity import forbidden_uses
from core.analysis.outcomes import operations, outcome_values
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.assemble import assemble
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.namesakes import one_per_definition
from core.knowledge.verify import CHANGED_AFTER_VERIFICATION, held_as_verified
from core.sources.catalog import Catalog, Column, SourceValueLabel, Table

NOW = datetime(2026, 10, 21, tzinfo=UTC)


def _labels(category: bool) -> dict[str, SourceValueLabel]:
    """A device state column holding the outcomes of three operations: setting a device
    up, locking it, sending it a push. With `category`, the code table says each value's
    operation as its category; else only the words of its meaning do."""
    said = {
        "SETUP_DONE": ("설정 성공", "설정"),
        "SETUP_ERR": ("설정 실패", "설정"),
        "LOCKED": ("잠금 성공", "잠금"),
        "SEND_ERR": ("푸시 전송 실패", "전송"),
        "WAITING": ("대기", "설정"),
    }
    return {
        code: SourceValueLabel(meaning=meaning, category=group if category else "")
        for code, (meaning, group) in said.items()
    }


def _table(category: bool = True, description: str = "") -> Table:
    return Table(
        database="db",
        name="devices",
        columns=[
            Column(name="device_id", type="string"),
            Column(name="state", type="string", value_labels=_labels(category)),
            Column(name="patch_level", type="timestamp", description=description),
            Column(name="newest_patch_level", type="timestamp"),
            Column(name="base_dt", type="date"),
        ],
    )


PROFILE = TableProfile(
    database="db",
    table="devices",
    status="profiled",
    columns=[
        ColumnProfile(
            name="state",
            type="string",
            non_null=10,
            distinct=3,
            values=[
                ValueCount(value="SETUP_DONE", count=6),
                ValueCount(value="LOCKED", count=3),
                ValueCount(value="WAITING", count=1),
            ],
            values_complete=True,
        ),
        ColumnProfile(
            name="base_dt",
            type="date",
            non_null=10,
            distinct=1,
            values=[ValueCount(value="2026-10-20", count=10)],
            values_complete=True,
        ),
    ],
)


def _count(name: str, values: list[str] | None = None, **fields) -> Metric:
    return Metric(
        name=name,
        label=fields.pop("label", name),
        description=fields.pop("description", ""),
        aggregation="count",
        filters=[Filter(column="state", op="in", value=values)] if values else [],
        time_column="base_dt",
        **fields,
    )


def _interpretation(*metrics: Metric, columns: list[ColumnMeaning] | None = None):
    return TableInterpretation(
        description="",
        role="snapshot",
        grain="",
        grain_columns=["device_id", "base_dt"],
        concepts=[],
        columns=columns or [],
        metrics=list(metrics),
    )


def _problems(interpretation: TableInterpretation, table: Table | None = None) -> dict:
    found: dict[str, list[str]] = {}
    for issue in check(interpretation, table or _table(), PROFILE):
        found.setdefault(issue.where.removeprefix("metric "), []).append(issue.problem)
    return found


def test_each_operation_is_its_own_outcome_set_by_category_or_by_the_labels_words():
    for category in (True, False):
        labels = _labels(category)
        found, unknown = operations([], labels)
        assert [(o.success, o.failure) for o in found] == [
            (["SETUP_DONE"], ["SETUP_ERR"]),
            (["LOCKED"], []),
        ]
        # A failure of a word of its own, with several operations: of none known.
        assert unknown == ["SEND_ERR"]
        # Only the operation with both a success and a failure has a rate.
        assert outcome_values([], labels) == [
            {"operation": "설정", "success": ["SETUP_DONE"], "failure": ["SETUP_ERR"]}
        ]
    # Unlabelled codes say their operation in their own words; a bare one says none.
    found, unknown = operations(["LockSuccess", "PushFailed", "SyncOk", "SyncFailed", "Failed"])
    assert [(o.name, o.success, o.failure) for o in found] == [
        ("Lock", ["LockSuccess"], []),
        ("Sync", ["SyncOk"], ["SyncFailed"]),
    ]
    assert unknown == ["PushFailed", "Failed"]


def test_failure_reasons_are_no_operations_of_their_own():
    """2026-10-22 review F14: a failure saying why (a timeout, too little balance) is one
    of the operation's failures, so a success rate over them mixes nothing."""
    found, unknown = operations(["SUCCESS", "TIMEOUT_ERROR", "NETWORK_ERROR", "FAILED"])
    assert [(o.success, o.failure) for o in found] == [
        (["SUCCESS"], ["TIMEOUT_ERROR", "NETWORK_ERROR", "FAILED"])
    ]
    assert unknown == []
    reasons = {
        "P0": SourceValueLabel(meaning="결제 성공"),
        "P1": SourceValueLabel(meaning="잔액 부족 실패"),
        "P2": SourceValueLabel(meaning="카드 한도 초과 실패"),
    }
    assert outcome_values([], reasons) == [
        {"operation": "결제", "success": ["P0"], "failure": ["P1", "P2"]}
    ]
    by_category = {
        "OK": SourceValueLabel(meaning="성공"),
        "E1": SourceValueLabel(meaning="실패", category="timeout"),
        "E2": SourceValueLabel(meaning="실패", category="auth"),
    }
    assert outcome_values([], by_category) == [
        {"operation": "", "success": ["OK"], "failure": ["E1", "E2"]}
    ]
    table = _table().model_copy(
        update={
            "columns": [
                c.model_copy(update={"value_labels": reasons}) if c.name == "state" else c
                for c in _table().columns
            ]
        }
    )
    rate = _interpretation(
        _count("pay_rate", ["P0"], divide_by="paid_or_failed"),
        _count("paid_or_failed", ["P0", "P1", "P2"]),
    )
    assert _problems(rate, table) == {}


def test_the_interpretation_sees_the_outcomes_by_operation():
    [state] = [c for c in evidence(_table(), PROFILE, [], {})["columns"] if c["name"] == "state"]
    assert state["outcome_values"] == [
        {"operation": "설정", "success": ["SETUP_DONE"], "failure": ["SETUP_ERR"]}
    ]


def test_a_rate_stays_within_one_operation():
    within = _interpretation(
        _count("setup_done", ["SETUP_DONE"], divide_by="setup_finished"),
        _count("setup_finished", ["SETUP_DONE", "SETUP_ERR"]),
    )
    assert _problems(within) == {}
    # One operation's success over the finished ones of three (2026-10-21 F review, No 6).
    mixed = _interpretation(
        _count("success_rate", ["SETUP_DONE", "LOCKED"], divide_by="finished"),
        _count("finished", ["SETUP_DONE", "LOCKED", "SETUP_ERR", "SEND_ERR"]),
    )
    for category in (True, False):
        problems = _problems(mixed, _table(category))
        named = f"{MIXED_OPERATIONS}: state (설정, 잠금)"
        assert problems == {"success_rate": [named], "finished": [named]}
    # The numerator in one, the denominator in another.
    across = _interpretation(
        _count("rate", ["LOCKED"], divide_by="setup_finished"),
        _count("setup_finished", ["SETUP_DONE", "SETUP_ERR"]),
    )
    assert _problems(across) == {"rate": [f"{MIXED_OPERATIONS}: state (설정, 잠금)"]}


def test_a_metric_needing_a_comparison_of_two_columns_is_not_published_valid():
    newest = _count(
        "newest_patch_devices",
        label="최신 패치 단말 수",
        unexpressed_conditions=["patch_level = newest_patch_level"],
    )
    # Only the structured field says a condition was dropped (2026-10-22 review F15): an
    # assumption beside "not expressed" is the model's note, not a condition left out.
    assumed = _count(
        "orders", label="주문 수", unknowns=["주문 시각의 시간대가 표현되지 않아 KST로 가정했다"]
    )
    currency = _count(
        "orders_2",
        label="orders",
        unknowns=["The currency unit is not expressible from the data; assumed KRW"],
    )
    plain = _count("devices", label="단말 수", unknowns=["일별 값을 합산하면 안 된다"])
    interpretation = _interpretation(newest, assumed, currency, plain)
    problems = _problems(interpretation)
    assert [p.split(":")[0] for p in problems["newest_patch_devices"]] == [UNEXPRESSED_CONDITION]
    assert set(problems) == {"newest_patch_devices"}

    snapshot = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=NOW, databases=["db"], tables=[_table()]),
        profiles={"db.devices": PROFILE},
        relationships=[],
        interpretations={
            "db.devices": InterpretationResult(
                database="db",
                table="devices",
                status="interpreted",
                interpretation=interpretation,
                issues=check(interpretation, _table(), PROFILE),
            )
        },
    )
    # Made one per definition at publish, once the rows are counted (namesakes.py).
    metrics = one_per_definition(snapshot.metrics, snapshot.tables)
    status = {m.name: m.status for m in metrics}
    # The three valid ones compute alike (a count of every row): one, the others' labels
    # its synonyms (namesakes.py); the invalid one keeps its own words and its problem.
    assert status == {"newest_patch_devices": "invalid", "orders": "valid"}
    [orders] = [m for m in metrics if m.name == "orders"]
    assert {"orders", "단말 수"} <= set(orders.synonyms)


def test_a_use_the_description_forbids_makes_the_metric_invalid():
    assert forbidden_uses("최신 여부 판단에 쓰면 안 된다") == ["최신"]
    assert forbidden_uses("Do not use for billing.") == ["billing"]
    assert forbidden_uses("最新の判定には使わないこと") == ["最新"]
    # A clause naming what is meant forbids nothing (2026-10-22 review F15).
    assert forbidden_uses("결제 금액 합. 매출로 사용하면 안 되는 환불 건은 제외") == []
    assert forbidden_uses("사용 금지") == [""]
    assert forbidden_uses("기기의 패치 수준") == []

    def on_patch(label: str, synonyms: list[str] | None = None) -> Metric:
        return Metric(
            name="patched_devices",
            label=label,
            description="",
            synonyms=synonyms or [],
            aggregation="count_distinct",
            target_column="device_id",
            filters=[Filter(column="patch_level", op="is not null", value="")],
            time_column="base_dt",
        )

    # The source's description of a column the metric reads.
    warning = "패치 수준. 최신 여부 판단에 쓰면 안 된다"
    source = _table(description=warning)
    problems = _problems(_interpretation(on_patch("최신 패치 단말 수")), source)
    assert problems["patched_devices"] == [f"{FORBIDDEN_USE}: {warning}"]
    # A use the metric is not about: the warning is the column's, not this metric's.
    assert _problems(_interpretation(on_patch("패치 기록 단말 수")), source) == {}
    # The interpretation's own description of the column, in English.
    described = [
        ColumnMeaning(
            column="patch_level",
            label="patch",
            description="Patch level; not to be used for latest checks.",
            role="attribute",
        )
    ]
    problems = _problems(
        _interpretation(on_patch("devices", ["latest patched devices"]), columns=described)
    )
    assert [p.split(":")[0] for p in problems["patched_devices"]] == [FORBIDDEN_USE]
    # The metric's own unknowns saying it must not be used for what it is named after.
    itself = _count("newest", label="최신 패치 단말 수", unknowns=["최신 여부에 쓰면 안 된다"])
    assert [p.split(":")[0] for p in _problems(_interpretation(itself))["newest"]] == [
        FORBIDDEN_USE
    ]
    # What a metric's own description says it leaves out is its definition, no warning;
    # a word inside another ("game" in "games") is not the metric's (2026-10-22 review F15).
    refunds = _count(
        "revenue",
        label="Revenue",
        description="Revenue of paid orders. Refund rows are not for revenue and are excluded.",
    )
    assert _problems(_interpretation(refunds)) == {}
    joined = _table(description="Patch level. Cannot be used as a join key across games.")
    per_game = Metric(
        name="game_patches",
        label="Patched devices per game",
        description="",
        aggregation="count",
        filters=[Filter(column="patch_level", op="is not null", value="")],
        time_column="base_dt",
    )
    assert _problems(_interpretation(per_game), joined) == {}


def test_a_metric_carried_to_a_family_member_is_checked_there():
    """A family member given another member's metric is checked as its own: a problem of
    the metric is a problem wherever it is published."""
    tables = [_table(), _table().model_copy(update={"name": "devices_eu"})]
    mixed = _interpretation(
        _count("success_rate", ["SETUP_DONE", "LOCKED"], divide_by="devices"),
        _count("devices"),
    )
    results = {
        "db.devices": InterpretationResult(
            database="db",
            table="devices",
            status="interpreted",
            interpretation=mixed,
            issues=check(mixed, tables[0], PROFILE),
        ),
        "db.devices_eu": InterpretationResult(
            database="db",
            table="devices_eu",
            status="interpreted",
            interpretation=_interpretation(),
        ),
    }
    profiles = {
        "db.devices": PROFILE,
        "db.devices_eu": PROFILE.model_copy(update={"table": "devices_eu"}),
    }
    aligned = align_family_metrics(
        Catalog(captured_at=NOW, databases=["db"], tables=tables), results, profiles
    )
    member = aligned["db.devices_eu"]
    assert [m.name for m in member.interpretation.metrics] == ["success_rate", "devices"]
    assert [i.where for i in member.issues if MIXED_OPERATIONS in i.problem] == [
        "metric success_rate"
    ]


def _metric(filters: list[dict]) -> MetricKnowledge:
    return MetricKnowledge(
        id="db.devices.setup_done",
        name="setup_done",
        label="설정 성공",
        table="db.devices",
        aggregation="count",
        target_column=None,
        filters=filters,
        time_column="base_dt",
    )


def _snapshot(*metrics: MetricKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=list(metrics),
    )


def test_what_is_published_is_what_was_verified():
    checked = _metric([{"column": "state", "op": "=", "value": "SETUP_DONE"}])
    verified = _snapshot(checked)
    # Its words may change after the check: what it computes is the one verified.
    renamed = checked.model_copy(update={"label": "설정 완료 단말"})
    same, changed = held_as_verified(_snapshot(renamed), verified)
    assert (same.metrics[0].status, changed) == ("valid", [])
    # A filter dropped after the check: published invalid, saying so.
    dropped = checked.model_copy(update={"filters": []})
    held, changed = held_as_verified(_snapshot(dropped), verified)
    assert held.metrics[0].status == "invalid"
    assert held.metrics[0].problems == [CHANGED_AFTER_VERIFICATION]
    assert changed == ["db.devices.setup_done"]
    # One no check saw is not valid either; one found invalid stays as it was.
    unseen = checked.model_copy(update={"id": "db.devices.other"})
    held, changed = held_as_verified(_snapshot(unseen), verified)
    assert (held.metrics[0].status, changed) == ("invalid", ["db.devices.other"])
    invalid = dropped.model_copy(update={"status": "invalid", "problems": ["x"]})
    held, changed = held_as_verified(_snapshot(invalid), verified)
    assert (held.metrics[0].problems, changed) == (["x"], [])


# A device state's code table as a vendor's documentation writes it (2026-10-22 I review,
# fix 9; synthetic wording, the shape of the real one): no categories, each meaning a
# sentence naming several actions, each screen label a word or two. The configuration's
# success and failure, a lock's success, a push that was not sent, a registration error.
SENTENCES = {
    "SetupSuccess": (
        "에이전트가 프로파일 적용 성공이나 잠금 해제 성공을 보고해 구성이 끝난 상태",
        "Configured",
    ),
    "SetupFailed": (
        "에이전트가 프로파일 적용 실패나 잠금·잠금 해제 실패를 보고한 상태",
        "Failed to configure",
    ),
    "Locked": (
        "잠금 명령 뒤 에이전트가 잠금 성공을 보고한 상태로, 해제 푸시 중에도 유지됨",
        "Locked",
    ),
    "Failed": ("프로파일 업데이트 푸시 알림을 단말에 보내지 못한 상태", "Failed"),
    "RegistrationFailed": ("등록 실패를 보고해 에이전트 설치에 실패한 상태", "Error"),
    "Updating": (
        "프로파일 업데이트나 잠금 명령을 단말에 푸시하고 결과를 기다리는 상태",
        "Updates pushed",
    ),
}


def test_an_operation_is_read_from_the_screen_label_not_a_sentence_naming_several():
    labels = {
        code: SourceValueLabel(meaning=meaning, display=display)
        for code, (meaning, display) in SENTENCES.items()
    }
    # One rate per action: the configuration's, never with the lock's success beside it.
    assert outcome_values([], labels) == [
        {"operation": "Configured", "success": ["SetupSuccess"], "failure": ["SetupFailed"]}
    ]
    table = Table(
        database="db",
        name="devices",
        columns=[
            Column(name="device_id", type="string"),
            Column(name="state", type="string", value_labels=labels),
            Column(name="base_dt", type="date"),
        ],
    )
    mixed = _interpretation(
        _count("config_success_rate_finished", ["SetupSuccess", "Locked"], divide_by="finished"),
        _count("finished", ["SetupSuccess", "Locked", "SetupFailed", "Failed"]),
    )
    problems = _problems(mixed, table)
    assert set(problems) == {"config_success_rate_finished", "finished"}
    assert all(MIXED_OPERATIONS in p for ps in problems.values() for p in ps)
    one = _interpretation(
        _count("config_success_rate", ["SetupSuccess"], divide_by="configured_or_failed"),
        _count("configured_or_failed", ["SetupSuccess", "SetupFailed"]),
    )
    assert _problems(one, table) == {}
