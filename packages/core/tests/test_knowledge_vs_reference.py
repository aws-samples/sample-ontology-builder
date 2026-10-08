"""The knowledge scored against a warehouse's own documentation of its columns
(scripts/knowledge_vs_reference.py), on a made-up warehouse: each check counts what it
says it counts, a template matches every game's table, an enumeration that cannot be
read is said so, and the label judge never sees which side is the documentation's."""

import csv
import sys
from pathlib import Path

import pytest
from test_query_semantics import column, join, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.model import CodeDomain, MetricKnowledge

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
import knowledge_vs_reference as kvr

USERS, PAYS = ("%GAME%_user_mst", "유저 마스터"), ("pay_txn", "결제 내역")
# table, column, type, label, partition (V), key (V), description; all in "dw".
DOC = [
    (*USERS, "base_dt", "string", "기준일자", "V", "V", "집계 기준일자"),
    (*USERS, "uid", "string", "유저 ID", "", "V", "유저 식별자"),
    (*USERS, "os_cd", "string", "OS 코드", "", "", "운영체제 (PC/IOS/AOS)"),
    (*USERS, "test_yn", "string", "제외 여부", "", "", "집계 제외 대상 여부 (Y: 제외, N: 포함)"),
    (*USERS, "paid_total", "bigint", "누적 결제액", "", "", "가입 이후 누적 결제 금액"),
    (*USERS, "bits", "string", "평가 비트", "", "", "평가 비트맵 (총 3자리: 1:a + 2:b, 3:c)"),
    (*PAYS, "base_dt", "string", "기준일자", "V", "", "결제일"),
    (*PAYS, "uid", "string", "유저 ID", "", "", "결제 유저"),
    (*PAYS, "amt", "double", "결제 금액", "", "", "결제 금액"),
    (*PAYS, "kind_cd", "string", "결제 종류", "", "", "종류 (10: 환불, 20: 취소 등)"),
]


@pytest.fixture
def reference(tmp_path):
    path = tmp_path / "reference.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow([
            "구분", "DB명", "테이블명", "테이블한글명", "No.", "컬럼명", "데이터타입", "컬럼한글명",
            "파티션", "PK", "데이터 예시", "설명",
        ])  # fmt: skip
        for i, (t, tl, c, ty, cl, part, pk, about) in enumerate(DOC, 1):
            writer.writerow(["x", "dw", t, tl, i, c, ty, cl, part, pk, "", about])
    return kvr.read_reference(str(path))


def user_mst(game, key=("base_dt", "uid")):
    return table(
        f"dw.{game}_user_mst",
        [
            column("base_dt", "string", "time", partition_key=True, label="기준 일자"),
            column("uid", "string", "identifier", label="유저 ID"),
            column("os_cd", "string", "code", values=["PC", "IOS", "AOS"], label="운영체제"),
            column("test_yn", "string", "code", excludes_rows_when="Y", label="test_yn"),
            column("paid_total", "bigint", "measure", label="누적 결제액"),
            column("bits", "string", "code", label="비트"),
        ],
        role="snapshot", temporal_partition_keys=["base_dt"], key_columns=list(key),
        key_verified=True, label="유저 마스터",
    )  # fmt: skip


PAY = table(
    "dw.pay_txn",
    [
        column("base_dt", "string", "time", partition_key=True, label="기준일자"),
        column("uid", "string", "identifier", label="유저"),
        column("amt", "bigint", "measure", label="결제 금액"),
        column("kind_cd", "string", "code", code_domain="kinds", label="종류"),
    ],
    temporal_partition_keys=["base_dt"], label="결제 내역",
)  # fmt: skip


def known():
    a = user_mst("aa")
    b = user_mst("bb", key=["uid"])  # its day left out of the key
    b.columns[3] = b.columns[3].model_copy(update={"excludes_rows_when": None})
    paid = MetricKnowledge(
        id="dw.aa_user_mst.payers", name="payers", label="결제 유저", table="dw.aa_user_mst",
        aggregation="count_distinct", target_column="uid", time_column="base_dt",
        filters=[Filter(column="paid_total", op=">", value="0")], time_semantics="state",
    )  # fmt: skip
    kinds = CodeDomain(
        id="kinds", table="dw.pay_txn", code_column="kind_cd", label_column=None,
        values={"10": "환불", "30": "기타"},
    )  # fmt: skip
    joins = [
        join("dw.pay_txn", "dw.aa_user_mst", ("uid", "uid")),
        join("dw.pay_txn", "dw.bb_user_mst", ("amt", "paid_total")),
    ]
    made = snapshot([a, b, PAY], joins=joins, metrics=[paid])
    return made.model_copy(update={"code_domains": [kinds]})


def scores(reference, verdicts=None):
    snap = known()
    pairs = kvr.instances(reference, snap)
    labels = kvr.label_pairs(pairs)
    every = [
        kvr.score_overlap(pairs),
        *kvr.score_keys(pairs),
        kvr.score_types(pairs),
        *kvr.score_exclusions(pairs),
        *kvr.score_code_domains(pairs, snap),
        *kvr.score_time(pairs, snap),
        kvr.score_labels(labels, verdicts or ["agree"] * len(labels.judged)),
        kvr.score_joins(pairs, snap),
    ]
    return pairs, {s.check: s for s in every}


def test_a_template_is_scored_on_every_game_s_table_and_each_check_counts_its_own(reference):
    pairs, said = scores(reference)
    assert sorted(t.id for _, t in pairs) == ["dw.aa_user_mst", "dw.bb_user_mst", "dw.pay_txn"]
    # The made-up catalog says none of its documentation: every check is the analyzer's.
    assert said["documentation already in the catalog"].said().endswith(" 0/16")
    assert said["keys"].said() == "keys 1/2"  # the payments have no documented key
    assert said["keys"].counts["fewer, verified unique"] == 1
    assert said["keys"].counts["no documented key"] == 1
    assert said["partitions"].said() == "partitions 3/3"
    assert said["types"].said() == "types 15/16"  # a double read as a bigint
    assert said["types"].counts["double read as bigint"] == 1
    assert said["exclusion precision"].said() == "exclusion precision 1/1"
    assert said["exclusion recall"].said() == "exclusion recall 1/2"
    assert said["joins on documented keys"].said() == "joins on documented keys 1/2"


def test_an_enumeration_is_read_by_its_shape_and_one_that_cannot_be_is_said_so(reference):
    assert kvr.enumeration("운영체제 (PC/IOS/AOS)") == kvr.Enumeration(
        frozenset({"PC", "IOS", "AOS"}), False
    )
    assert kvr.enumeration("유형 (신규 NRU / 잔존 RETAIN)").codes == {"NRU", "RETAIN"}
    assert kvr.enumeration("여부 (1: 신규, 0: 기존)").codes == {"1", "0"}
    assert kvr.enumeration("수단 (4:카드/61: 기프트 등)") == kvr.Enumeration(
        frozenset({"4", "61"}), True
    )
    assert kvr.enumeration("평가 비트맵 (총 3자리: 1:a + 2:b, 3:c)") == "unread"
    assert kvr.enumeration("속성 (INAPP: 인앱결제 등)") == kvr.Enumeration(
        frozenset({"INAPP"}), True
    )
    assert kvr.enumeration("유형 (로그인/로그아웃 등)") == "unread"  # words, not codes
    assert kvr.enumeration("등록 일시 (DB 등록일시)") is None
    assert (
        kvr.excluding_value("집계 제외 대상 여부 (Y: 화이트리스트 등 집계 제외 대상, N: 정상)")
        == "Y"
    )
    assert kvr.excluding_value("VAT를 제외한 금액") is None
    _, said = scores(reference)
    # OS codes known on both games; the kinds' open list met in part; the bitmap unread.
    assert said["code domains (columns)"].said() == "code domains (columns) 2/3"
    assert said["code domains (codes)"].said() == "code domains (codes) 7/8"
    assert said["code domains (columns)"].counts["unread"] == 2


def test_time_semantics_are_compared_where_the_documentation_says_and_measured(reference):
    _, said = scores(reference)
    assert said["time semantics measured"].said() == "time semantics measured 1/1"
    # The documentation says 누적 of the filtered column; measured a day's state.
    assert said["time semantics"].said() == "time semantics 0/1"
    assert said["time semantics"].counts["documented cumulative, measured state"] == 1


def test_labels_are_judged_blind_and_a_raw_name_is_missing_not_judged(reference):
    pairs = kvr.instances(reference, known())
    labels = kvr.label_pairs(pairs)
    judged, alike = labels.judged, labels.alike
    assert labels.missing == {"column": 2}  # test_yn, labelled with its own name, twice
    # Word for word, spacing aside, or but for a template's placeholder: agreed, not asked.
    assert alike == 11 and ("dw.pay_txn.base_dt", "기준일자", "기준일자") not in judged
    assert (labels.told, labels.columns) == (0, 16)  # no catalog comments here
    asked = []

    def ask(text):
        asked.append(text)
        return "[" + ",".join(f'{{"i": {i}, "v": "agree"}}' for i in range(1, 26)) + "]"

    verdicts = kvr.judge_labels(judged, ask)
    assert len(verdicts) == len(judged) and set(verdicts) == {"agree"}
    lines = "\n".join(asked).splitlines()
    # Which side is the documentation's is not told, nor kept in one place.
    firsts = [line.split("A: ")[1].split(" | ")[0] for line in lines]
    documented = {d for _, d, _ in judged}
    assert any(f in documented for f in firsts) and any(f not in documented for f in firsts)
    assert not any(w in "\n".join(asked) for w in ("documentation", "knowledge", "reference"))
    assert "documentation" not in kvr.JUDGE_SYSTEM.lower()
    _, said = scores(reference, ["agree", "wrong", *(["agree"] * (len(judged) - 2))])
    assert said["labels"].agree == alike + len(judged) - 1
    assert said["labels"].counts["wrong, judged"] == 1


def test_a_table_is_matched_by_its_name_and_its_documented_database_only_tells_two_apart(
    reference,
):
    """A documentation names a database as its readers call it ("dw" for a catalog's
    "acme_dw"), and may place a table elsewhere than the catalog does: the name decides,
    the database only between two tables of one name."""
    pay = next(r for r in reference if r.name == "pay_txn")
    here = PAY.model_copy(update={"id": "acme_dw.pay_txn", "database": "acme_dw"})
    there = PAY.model_copy(update={"id": "acme_meta.pay_txn", "database": "acme_meta"})
    assert [t.id for _, t in kvr.instances([pay], snapshot([there]))] == ["acme_meta.pay_txn"]
    both = kvr.instances([pay], snapshot([here, there]))
    assert [t.id for _, t in both] == ["acme_dw.pay_txn"]


def test_the_knowledge_is_loaded_with_the_deployed_settings_from_a_clean_environment(
    monkeypatch,
):
    """As an operator runs it: no KNORIA_ variable set, Settings stubbed by nothing; the
    deployed settings are read before Settings is built (2026-10-06: it failed at once)."""
    import os

    import knoria_ops

    import adapters.persistence.artifacts
    import adapters.persistence.knowledge_store
    import application.knowledge.knowledge_store
    from application.settings import get_settings

    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        monkeypatch.delenv(name)
    get_settings.cache_clear()
    loaded = []

    def deployed():
        loaded.append(True)
        os.environ.update({"KNORIA_AUTH_MODE": "dev", "KNORIA_TABLE_NAME": "deployed-table"})

    monkeypatch.setattr(knoria_ops, "load_deployed_settings", deployed)
    asked = {}
    monkeypatch.setattr(
        adapters.persistence.knowledge_store,
        "DynamoKnowledgeRepository",
        lambda name: asked.setdefault("table", name),
    )
    monkeypatch.setattr(
        application.knowledge.knowledge_store, "find_version", lambda k, p, v: "found"
    )
    monkeypatch.setattr(
        application.knowledge.knowledge_store, "load_snapshot", lambda a, f: "snapshot"
    )
    monkeypatch.setattr(adapters.persistence.artifacts, "S3ArtifactStore", lambda bucket: None)
    try:
        assert kvr._load("p", 2) == "snapshot"
        assert loaded == [True] and asked["table"] == "deployed-table"
    finally:
        for name in ("KNORIA_AUTH_MODE", "KNORIA_TABLE_NAME"):
            os.environ.pop(name, None)
        get_settings.cache_clear()
