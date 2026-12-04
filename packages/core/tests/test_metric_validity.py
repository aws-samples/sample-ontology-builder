"""A metric whose meaning is wrong is not published valid: a rate mixing operations of one
outcome column, a condition dropped to make it computable, a use its descriptions forbid,
a definition changed after it was verified (analysis/metric_validity, outcomes, interpret,
family_metrics, knowledge/verify.held_as_verified). Synthetic tables only."""

from datetime import UTC, datetime

from core.analysis.family_metrics import align_family_metrics
from core.analysis.interpret import (
    FORBIDDEN_USE,
    FORBIDDEN_USE_UNQUOTED,
    MIXED_OPERATIONS,
    UNEXPRESSED_CONDITION,
    ColumnMeaning,
    Filter,
    InterpretationResult,
    Metric,
    Outcomes,
    TableInterpretation,
    check,
)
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


# The device state's operations as the model reads them: setting up (a success and a
# failure), locking (a success); a push not sent is of no operation the column has both of.
STATE = ColumnMeaning(
    column="state",
    label="상태",
    description="",
    role="code",
    outcomes=[
        Outcomes(operation="설정", success=["SETUP_DONE"], failure=["SETUP_ERR"]),
        Outcomes(operation="잠금", success=["LOCKED"]),
    ],
)


def _interpretation(*metrics: Metric, columns: list[ColumnMeaning] | None = None):
    return TableInterpretation(
        description="",
        role="snapshot",
        grain="",
        grain_columns=["device_id", "base_dt"],
        concepts=[],
        columns=[STATE] if columns is None else columns,
        metrics=list(metrics),
    )


def _problems(interpretation: TableInterpretation, table: Table | None = None) -> dict:
    found: dict[str, list[str]] = {}
    for issue in check(interpretation, table or _table(), PROFILE):
        found.setdefault(issue.where.removeprefix("metric "), []).append(issue.problem)
    return found


def test_failure_reasons_are_no_operations_of_their_own():
    """A failure saying why (a timeout, too little balance) is one
    of the operation's failures, so a success rate over them mixes nothing."""
    reasons = {
        "P0": SourceValueLabel(meaning="결제 성공"),
        "P1": SourceValueLabel(meaning="잔액 부족 실패"),
        "P2": SourceValueLabel(meaning="카드 한도 초과 실패"),
    }
    paid = ColumnMeaning(
        column="state",
        label="결제 상태",
        description="",
        role="code",
        outcomes=[Outcomes(operation="결제", success=["P0"], failure=["P1", "P2"])],
    )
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
        columns=[paid],
    )
    assert _problems(rate, table) == {}


def test_an_outcome_value_the_column_does_not_hold_is_an_issue_of_the_column():
    said = STATE.model_copy(
        update={"outcomes": [Outcomes(operation="설정", success=["SETUP_DONE"], failure=["X"])]}
    )
    issues = check(_interpretation(columns=[said]), _table(), PROFILE)
    assert [(i.where, i.problem) for i in issues] == [("column state", "state에 없는 결과 값 'X'")]
    twice = STATE.model_copy(
        update={
            "outcomes": [
                Outcomes(operation="설정", success=["SETUP_DONE"], failure=["SETUP_ERR"]),
                Outcomes(operation="잠금", success=["SETUP_DONE"]),
            ]
        }
    )
    issues = check(_interpretation(columns=[twice]), _table(), PROFILE)
    assert [i.problem for i in issues] == ["결과 값이 둘 이상에 적힘: SETUP_DONE"]


def test_a_rate_stays_within_one_operation():
    within = _interpretation(
        _count("setup_done", ["SETUP_DONE"], divide_by="setup_finished"),
        _count("setup_finished", ["SETUP_DONE", "SETUP_ERR"]),
    )
    assert _problems(within) == {}
    # One operation's success over the finished ones of three.
    mixed = _interpretation(
        _count("success_rate", ["SETUP_DONE", "LOCKED"], divide_by="finished"),
        _count("finished", ["SETUP_DONE", "LOCKED", "SETUP_ERR", "SEND_ERR"]),
    )
    problems = _problems(mixed, _table())
    named = f"{MIXED_OPERATIONS}: state (설정, 잠금)"
    assert problems == {"success_rate": [named], "finished": [named]}
    # The model's reading decides, not the code table's words: read as one operation,
    # nothing is mixed.
    one = STATE.model_copy(
        update={
            "outcomes": [
                Outcomes(success=["SETUP_DONE", "LOCKED"], failure=["SETUP_ERR", "SEND_ERR"])
            ]
        }
    )
    assert _problems(mixed.model_copy(update={"columns": [one]})) == {}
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
    # Only the structured field says a condition was dropped: an assumption beside "not
    # expressed" is the model's note, not a condition left out.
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
    def on_patch(
        label: str, synonyms: list[str] | None = None, forbidden_by: str | None = None
    ) -> Metric:
        return Metric(
            name="patched_devices",
            label=label,
            description="",
            synonyms=synonyms or [],
            aggregation="count_distinct",
            target_column="device_id",
            filters=[Filter(column="patch_level", op="is not null", value="")],
            time_column="base_dt",
            forbidden_by=forbidden_by,
        )

    # The source's description of a column the metric reads, quoted by the model.
    warning = "패치 수준. 최신 여부 판단에 쓰면 안 된다"
    source = _table(description=warning)
    quoted = "최신 여부 판단에 쓰면 안 된다"
    problems = _problems(
        _interpretation(on_patch("최신 패치 단말 수", forbidden_by=quoted)), source
    )
    assert problems["patched_devices"] == [f"{FORBIDDEN_USE}: {warning}"]
    # A use the metric is not about: the model quotes nothing, the metric stands.
    assert _problems(_interpretation(on_patch("패치 기록 단말 수")), source) == {}
    # A quote no text the metric reads holds is a problem too: never taken on its word.
    made_up = _problems(_interpretation(on_patch("최신 패치 단말 수", forbidden_by="쓰지 말 것")))
    assert [p.split(":")[0] for p in made_up["patched_devices"]] == [FORBIDDEN_USE_UNQUOTED]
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
        _interpretation(
            on_patch(
                "devices",
                ["latest patched devices"],
                forbidden_by="not  to be used for latest checks.",
            ),
            columns=described,
        )
    )
    assert [p.split(":")[0] for p in problems["patched_devices"]] == [FORBIDDEN_USE]
    # The metric's own unknowns saying it must not be used for what it is named after.
    itself = _count(
        "newest",
        label="최신 패치 단말 수",
        unknowns=["최신 여부에 쓰면 안 된다"],
        forbidden_by="최신 여부에 쓰면 안 된다",
    )
    assert [p.split(":")[0] for p in _problems(_interpretation(itself))["newest"]] == [
        FORBIDDEN_USE
    ]
    # What a metric's own description says it leaves out is its definition, no warning;
    # a word inside another ("game" in "games") is not the metric's.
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
        # The member's state read as the other's: a family's columns are one schema.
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


# A device state's code table as a vendor's documentation writes it (synthetic wording,
# the shape of a real one): no categories, each meaning a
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
    # One rate per action, as the model read the screen labels: the configuration's,
    # never with the lock's success beside it.
    read = ColumnMeaning(
        column="state",
        label="상태",
        description="",
        role="code",
        outcomes=[
            Outcomes(operation="Configured", success=["SetupSuccess"], failure=["SetupFailed"]),
            Outcomes(operation="Locked", success=["Locked"]),
        ],
    )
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
        columns=[read],
    )
    problems = _problems(mixed, table)
    assert set(problems) == {"config_success_rate_finished", "finished"}
    assert all(MIXED_OPERATIONS in p for ps in problems.values() for p in ps)
    one = _interpretation(
        _count("config_success_rate", ["SetupSuccess"], divide_by="configured_or_failed"),
        _count("configured_or_failed", ["SetupSuccess", "SetupFailed"]),
        columns=[read],
    )
    assert _problems(one, table) == {}
