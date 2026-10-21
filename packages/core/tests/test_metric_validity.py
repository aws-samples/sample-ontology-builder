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
            ([], ["SEND_ERR"]),
        ]
        assert unknown == []
        # Only the operation with both a success and a failure has a rate.
        assert outcome_values([], labels) == [
            {"operation": "설정", "success": ["SETUP_DONE"], "failure": ["SETUP_ERR"]}
        ]
    # Unlabelled codes say their operation in their own words; a bare one says none.
    found, unknown = operations(["LockSuccess", "PushFailed", "SyncOk", "SyncFailed", "Failed"])
    assert [(o.name, o.success, o.failure) for o in found] == [
        ("Lock", ["LockSuccess"], []),
        ("Push", [], ["PushFailed"]),
        ("Sync", ["SyncOk"], ["SyncFailed"]),
    ]
    assert unknown == ["Failed"]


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
    for category, sent in ((True, "전송"), (False, "푸시 전송")):
        problems = _problems(mixed, _table(category))
        named = f"{MIXED_OPERATIONS}: state (설정, 잠금, {sent})"
        assert problems == {"success_rate": [named], "finished": [named]}
    # The numerator in one, the denominator in another.
    across = _interpretation(
        _count("rate", ["SETUP_DONE"], divide_by="sent_failures"),
        _count("sent_failures", ["SEND_ERR"]),
    )
    assert _problems(across) == {"rate": [f"{MIXED_OPERATIONS}: state (설정, 전송)"]}


def test_a_metric_needing_a_comparison_of_two_columns_is_not_published_valid():
    newest = _count(
        "newest_patch_devices",
        label="최신 패치 단말 수",
        unexpressed_conditions=["patch_level = newest_patch_level"],
    )
    worded = _count(
        "newest_patch_devices_2",
        label="최신 패치 단말 수",
        unknowns=["컬럼 간 비교를 표현할 수 없어 조건을 비웠다"],
    )
    english = _count(
        "newest_patch_devices_3",
        label="devices on the newest patch",
        unknowns=["The comparison of two columns cannot be expressed as a filter"],
    )
    plain = _count("devices", label="단말 수", unknowns=["일별 값을 합산하면 안 된다"])
    interpretation = _interpretation(newest, worded, english, plain)
    problems = _problems(interpretation)
    assert [p.split(":")[0] for p in problems["newest_patch_devices"]] == [UNEXPRESSED_CONDITION]
    assert [p.split(":")[0] for p in problems["newest_patch_devices_2"]] == [UNEXPRESSED_CONDITION]
    assert [p.split(":")[0] for p in problems["newest_patch_devices_3"]] == [UNEXPRESSED_CONDITION]
    # A snapshot's warning against summing days is no dropped condition.
    assert "devices" not in problems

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
    status = {m.name: m.status for m in snapshot.metrics}
    assert status == {
        "newest_patch_devices": "invalid",
        "newest_patch_devices_2": "invalid",
        "newest_patch_devices_3": "invalid",
        "devices": "valid",
    }


def test_a_use_the_description_forbids_makes_the_metric_invalid():
    assert forbidden_uses("최신 여부 판단에 쓰면 안 된다") == ["최신"]
    assert forbidden_uses("Do not use for billing.") == ["billing"]
    assert forbidden_uses("最新の判定には使わないこと") == ["最新の判定"]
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
