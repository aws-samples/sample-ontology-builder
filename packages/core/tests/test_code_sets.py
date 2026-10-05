"""Named sets of codes a dictionary lists, and the columns they are sets of
(knowledge/code_sets.py), measured; a person's attach or detach outlives a re-analysis."""

from datetime import UTC, date, datetime

import pytest

from knoria_core.analysis.profile import ColumnProfile, PartitionPin, TableProfile, ValueCount
from knoria_core.knowledge.code_sets import by_scope, code_sets
from knoria_core.knowledge.edit import CodeSetAttach, CodeSetDetach, EditError, recorded, replay
from knoria_core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    KnowledgeSnapshot,
    ScopeValue,
    TableKnowledge,
)

DAY = date(2026, 7, 29)
COLUMNS = [
    "set_id",
    "set_nm",
    "cd",
    "cd_nm",
    "scope",
    "valid_from",
    "valid_to",
    "made_on",
    "changed_on",
    "dt",
]
COUNTRIES = ["KR", "JP", "US", "TW", "TH", "VN", "PH", "ID", "MY", "SG", "DE", "FR"]


def _row(group, name, code, service, start="0001-01-01", end="9999-12-31"):
    return [
        group,
        name,
        code,
        f"{code} 이름",
        service,
        start,
        end,
        "2025-07-03",
        "2025-07-03",
        "2026-07-29",
    ]


ROWS = [
    *[_row("G1", "상위 지역", c, "GAME_A") for c in COUNTRIES],
    *[_row("G1", "상위 지역", c, "GAME_B") for c in COUNTRIES[:4]],
    *[_row("G2", "구간", str(n), "-") for n in range(1, 9)],  # short numbers: no set
    _row("G3", "하나뿐", "X1", "-"),  # one code: no set
]


def column(name, values, complete=True):
    distinct = sorted(set(values))
    return ColumnProfile(
        name=name,
        type="string",
        non_null=len(values),
        distinct=len(distinct),
        values_complete=complete,
        values=[ValueCount(value=v, count=1) for v in distinct],
    )


def dictionary() -> TableProfile:
    by = list(zip(*ROWS, strict=True))
    return TableProfile(
        database="meta",
        table="code_bas",
        status="profiled",
        partition_rows=len(ROWS),
        partition=PartitionPin(
            values={"dt": "2026-07-29"},
            first={"dt": "2026-06-30"},
            partition_count=30,
            last={"dt": "2026-07-29"},
        ),
        columns=[column(n, [v for v in by[i] if v is not None]) for i, n in enumerate(COLUMNS)],
    )


def user_table(name: str, countries: list[str]) -> TableProfile:
    return TableProfile(
        database="dw",
        table=name,
        status="profiled",
        columns=[column("country_cd", countries), column("level", [str(n) for n in range(1, 9)])],
    )


DOMAIN = CodeDomain(
    id="meta.code_bas:set_id=G1,scope=GAME_A",
    table="meta.code_bas",
    code_column="cd",
    label_column="cd_nm",
    conditions=[("set_id", "G1"), ("scope", "GAME_A")],
)


def measured(**tables: list[str]):
    profiles = {"meta.code_bas": dictionary()}
    profiles |= {f"dw.{n}": user_table(n, c) for n, c in tables.items()}
    return code_sets([DOMAIN], profiles, {"meta.code_bas": ROWS}, DAY)


def test_a_dictionary_lists_named_sets_under_its_domains_key_each_valid_between_its_days():
    found = {s.id: s for s in measured()}
    assert sorted(found) == [
        "meta.code_bas#set_id=G1,scope=GAME_A",
        "meta.code_bas#set_id=G1,scope=GAME_B",
    ]
    game_a = found["meta.code_bas#set_id=G1,scope=GAME_A"]
    assert (game_a.name, game_a.codes, game_a.code_column) == ("상위 지역", sorted(COUNTRIES), "cd")
    assert game_a.key == [("set_id", "G1"), ("scope", "GAME_A")]
    # Written and changed (made_on, changed_on) is not when a code belongs; the partition key
    # holds the load's day on every row, and says nothing of it either.
    assert game_a.valid == ("valid_from", "valid_to")


@pytest.mark.parametrize(
    "held, attached",
    [
        (COUNTRIES, True),
        ([*COUNTRIES[:9], "BR", "MX"], True),  # 9 of 12: 0.75
        ([*COUNTRIES[:8], "BR", "MX"], False),  # 8 of 12
        (["KR", "JP", "BR"], False),  # 2 present: too few to say
    ],
)
def test_a_set_is_of_a_column_holding_enough_of_its_codes_never_of_a_number_column(held, attached):
    [game_a, game_b] = measured(users=held)
    assert ("dw.users.country_cd" in game_a.columns) is attached
    assert "dw.users.level" not in game_a.columns + game_b.columns
    # The small set (4 codes) is held whole by any of them but the last.
    assert ("dw.users.country_cd" in game_b.columns) is (len(set(held) & set(COUNTRIES[:4])) >= 3)


def _knowing(sets, **scoped: str) -> KnowledgeSnapshot:
    tables = [
        TableKnowledge(
            id=f"dw.{name}",
            source_id="s",
            database="dw",
            name=name,
            columns=[ColumnKnowledge(name="country_cd", type="string")],
            scope_values=[
                ScopeValue(
                    table="dw.pay", column="game", value=v, containment=1, margin=1, entities=99
                )
            ]
            if (v := scoped.get(name))
            else [],
        )
        for name in ("a_users", "b_users", "all_pay")
    ]
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=tables,
        joins=[],
        code_domains=[DOMAIN],
        code_sets=sets,
        concepts=[],
        metrics=[],
    )


def test_a_family_member_reads_the_set_keyed_by_its_own_scope_value_and_others_read_all():
    sets = measured(a_users=COUNTRIES, b_users=COUNTRIES, all_pay=COUNTRIES)
    narrowed = {
        s.id: s.columns
        for s in by_scope(_knowing(sets, a_users="GAME_A", b_users="GAME_B")).code_sets
    }
    assert narrowed == {
        "meta.code_bas#set_id=G1,scope=GAME_A": ["dw.a_users.country_cd", "dw.all_pay.country_cd"],
        "meta.code_bas#set_id=G1,scope=GAME_B": ["dw.all_pay.country_cd", "dw.b_users.country_cd"],
    }


def test_a_persons_detach_and_attach_outlive_a_reanalysis_measuring_otherwise():
    game_a = "meta.code_bas#set_id=G1,scope=GAME_A"
    knowing = _knowing(measured(a_users=COUNTRIES, b_users=COUNTRIES[:2]))
    edited = recorded(
        knowing,
        [
            CodeSetDetach(code_set=game_a, column="dw.a_users.country_cd"),
            CodeSetAttach(code_set=game_a, column="dw.b_users.country_cd"),
        ],
    )
    # The next analysis measures the set on a_users again, and not on b_users.
    fresh = _knowing(measured(a_users=COUNTRIES, b_users=COUNTRIES[:2]))
    assert next(s for s in fresh.code_sets if s.id == game_a).columns == ["dw.a_users.country_cd"]
    merged, skipped = replay(fresh.model_copy(update={"edits": edited.edits}))
    assert skipped == []
    assert next(s for s in merged.code_sets if s.id == game_a).columns == ["dw.b_users.country_cd"]
    with pytest.raises(EditError, match="없는 코드 묶음"):
        recorded(
            knowing,
            [CodeSetDetach(code_set="meta.code_bas#nothing", column="dw.a_users.country_cd")],
        )
    with pytest.raises(EditError, match="없는 컬럼"):
        recorded(knowing, [CodeSetAttach(code_set=game_a, column="dw.a_users.gone")])


def test_a_column_of_the_set_s_domain_is_of_it_whatever_its_sample_holds():
    """The link stage found the column's values in the set's dictionary (its code domain):
    a sample that saw two of its codes (a rare code missed) keeps it on the set; a domain
    of the set's dictionary under another key (G1 of GAME_B) is of that key's set alone.
    A column of no domain is read by its values, as before."""
    profiles = {"meta.code_bas": dictionary()}
    profiles |= {
        "dw.users": user_table("users", COUNTRIES[:2]),
        "dw.plain": user_table("plain", COUNTRIES[:2]),
    }
    coded = {("dw.users", "country_cd"): DOMAIN.id}
    found = {s.id: s for s in code_sets([DOMAIN], profiles, {"meta.code_bas": ROWS}, DAY, coded)}
    assert found["meta.code_bas#set_id=G1,scope=GAME_A"].columns == ["dw.users.country_cd"]
    assert found["meta.code_bas#set_id=G1,scope=GAME_B"].columns == []
    # The same column by its sample alone: two codes, under PRESENT, of no set.
    plain = {s.id: s for s in code_sets([DOMAIN], profiles, {"meta.code_bas": ROWS}, DAY)}
    assert all(not s.columns for s in plain.values())
