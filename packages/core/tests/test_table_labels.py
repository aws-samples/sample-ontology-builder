"""Tables sharing a label are told apart where the knowledge is read (the catalogs, the
answer's notes) by their names, and given labels of their own where an analysis writes
them, by what their structure has that the others' do not (knowledge/labels.py).
Synthetic tables; nothing is decided by a label's words."""

from datetime import UTC, datetime

import pytest

from core.analysis.interpret import InterpretationResult, TableInterpretation
from core.knowledge.assemble import assemble
from core.knowledge.labels import (
    a_name,
    distinct_table_labels,
    label_collisions,
    table_label,
    table_labels,
)
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query import direct, intent, sparql
from core.sources.catalog import Catalog, Column, Table

LABEL = "공통 회원 원장"


def table(name: str, database: str = "g", role: str = "snapshot", label: str = LABEL):
    return TableKnowledge(
        id=f"{database}.{name}", source_id="s", database=database, name=name, role=role,
        label=label, columns=[ColumnKnowledge(name="uid", type="string", role="identifier")],
        key_columns=["uid"], key_verified=True,
    )  # fmt: skip


def knowing(*tables: TableKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=list(tables), joins=[], code_domains=[], concepts=[], metrics=[],
    )  # fmt: skip


HOME, REGION = table("game_member_mst"), table("game_region_member_mst")
OTHER = table("game_order_txn", role="event", label="주문")


def test_a_label_several_tables_share_is_shown_with_each_table_s_name():
    shown = table_labels(knowing(HOME, REGION, OTHER))
    assert shown == {
        HOME.id: f"{LABEL} (game_member_mst)",
        REGION.id: f"{LABEL} (game_region_member_mst)",
        OTHER.id: "주문",
    }
    # The same letters spaced otherwise are the same label.
    spaced = REGION.model_copy(update={"label": " 공통 회원  원장 "})
    assert table_labels(knowing(HOME, spaced))[HOME.id].endswith("(game_member_mst)")
    assert label_collisions([HOME, REGION, OTHER]) == [[HOME.id, REGION.id]]


def test_the_answer_s_notes_and_every_catalog_tell_them_apart():
    known = knowing(HOME, REGION, OTHER)
    assert table_label(known, HOME.id) != table_label(known, REGION.id)
    assert table_label(known, OTHER.id) == "주문"
    for labels in (
        {t["id"]: t["label"] for t in intent.catalog(known)["tables"]},
        {t["table"]: t["label"] for t in direct.catalog(known)["tables"]},
        {t["table"]: t["label"] for t in sparql.vocabulary(known)["tables"]},
    ):
        assert labels[HOME.id] != labels[REGION.id] and labels[OTHER.id] == "주문"


@pytest.mark.parametrize(
    "tables, labels, unresolved",
    [
        # The words of its name the other's lack: the region's; the home one, of none, by
        # its name (none is left bare, to be read as the one meant).
        (
            [HOME, REGION],
            {HOME.id: f"{LABEL} (game_member_mst)", REGION.id: f"{LABEL} (region)"},
            [],
        ),
        # Both marked where each has words of its own.
        (
            [table("member_home_mst"), table("member_region_mst")],
            {"g.member_home_mst": f"{LABEL} (home)", "g.member_region_mst": f"{LABEL} (region)"},
            [],
        ),
        # Names alike in their words: their databases.
        (
            [table("member_mst", database="kr"), table("member_mst", database="jp")],
            {"kr.member_mst": f"{LABEL} (kr)", "jp.member_mst": f"{LABEL} (jp)"},
            [],
        ),
        # Names and databases alike in their words: their roles.
        (
            [table("member_mst"), table("mst_member", role="dimension")],
            {"g.member_mst": f"{LABEL} (snapshot)", "g.mst_member": f"{LABEL} (dimension)"},
            [],
        ),
        # Nothing structural tells them apart: named, not guessed.
        ([table("member_mst"), table("mst_member")], {}, [["g.member_mst", "g.mst_member"]]),
    ],
)
def test_an_analysis_labels_each_by_what_only_its_structure_has(tables, labels, unresolved):
    assert distinct_table_labels(tables) == (labels, unresolved)


def test_an_assembled_knowledge_holds_the_labels_told_apart():
    found = [
        Table(database="g", name=n, columns=[Column(name="uid", type="string")])
        for n in ("game_member_mst", "game_region_member_mst")
    ]
    meaning = TableInterpretation(
        label=LABEL, description="회원별 하루 상태", role="snapshot", grain="회원 하루",
        grain_columns=["uid"], concepts=[], columns=[],
    )  # fmt: skip
    known = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["g"], tables=found),
        profiles={},
        relationships=[],
        interpretations={
            f"g.{t.name}": InterpretationResult(
                database="g", table=t.name, status="interpreted", interpretation=meaning
            )
            for t in found
        },
    )
    assert sorted(t.label for t in known.tables) == [
        f"{LABEL} (game_member_mst)",
        f"{LABEL} (region)",
    ]
    assert label_collisions(known.tables) == []


@pytest.mark.parametrize(
    "label",
    [
        "결제 거래",
        "jc.type",  # a dotted field name named as a term
        "jme.mdmInformation.allowedMDMCustomerInfos[].customerId",
        "Wi-Fi Abn. Latency: Alert on Yellow",  # an abbreviation inside
        "Array Sequence No.",  # an abbreviation's final period
        "Is MSP",
        "Original Payment Amount excluding VAT per Paying User (KRW)",  # 59, English runs long
        "Wi-Fi品質: Yellow超過時の通知",
    ],
)
def test_a_short_name_in_any_language_is_a_name(label):
    assert a_name(label)


@pytest.mark.parametrize(
    "label",
    [
        "",
        "게임별 결제 거래를 한 건씩 담는 테이블입니다",
        "매출 거래 — 게임별 결제 거래 한 건씩.",
        "게임별 결제 트랜잭션 건별 매출 데이터. 결제일시를 담음",
        "Time the profile was last saved.",
        "This table stores one row per daily login",
        "Each row is one payment of a user",
        "決済の取引を一件ずつ保持します",
        "決済取引。ゲーム別",
        "x" * 61,
    ],
)
def test_a_sentence_or_a_label_past_the_bound_is_no_name(label):
    assert not a_name(label)
