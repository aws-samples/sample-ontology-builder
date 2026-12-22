import pytest

from core.analysis.interpret import ColumnMeaning, TableInterpretation
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.assemble import name_column


def column(name, values, distinct=None):
    return ColumnProfile(
        name=name,
        type="string",
        non_null=len(values),
        distinct=distinct if distinct is not None else len(set(values)),
        values_complete=True,
        values=[ValueCount(value=v, count=1) for v in values],
    )


COUNTRY = TableProfile(
    database="meta",
    table="country",
    status="profiled",
    columns=[
        column("cd", ["KR", "JP", "US", "TW"]),
        column("continent_nm", ["아시아", "아시아", "북미", "아시아"], distinct=2),
        column("country_title", ["대한민국", "일본", "미국", "대만"]),
        column("memo", [f"자유롭게 쓴 설명 {i}" for i in range(9)]),
    ],
)


def said(profile):
    """Every column of `profile`, as an analysis saying each names the key's entity: what
    the measurement keeps of them is the name."""
    return frozenset(c.name for c in profile.columns)


def test_a_keys_name_is_the_text_as_varied_as_the_keys_whatever_it_is_called():
    # Not the grouping (continents: fewer), not free text (more varied than the codes).
    assert name_column(COUNTRY, "cd", set(), said(COUNTRY)) == "country_title"
    only_groups = COUNTRY.model_copy(update={"columns": COUNTRY.columns[:2]})
    assert name_column(only_groups, "cd", set(), said(only_groups)) is None


def test_a_column_the_analysis_said_names_another_entity_is_no_keys_name():
    # A customer's employer is text as varied as the customers, one a row: measured
    # alike, it is told from the customer's name only by what the analysis said it names.
    customers = TableProfile(
        database="d",
        table="customer",
        status="profiled",
        columns=[
            column("customer_ref", [f"c{i}" for i in range(6)]),
            column("employer", ["Acme Works", "Blue Mill", "Cedar Co", "Dune", "Elm", "Fir"]),
            column("full_title", ["가람", "나래", "다솜", "라온", "마루", "바다"]),
        ],
    )
    assert name_column(customers, "customer_ref", set(), frozenset()) is None
    assert name_column(customers, "customer_ref", set(), frozenset({"full_title"})) == "full_title"


def test_a_key_within_a_composite_one_is_named_as_varied_as_the_whole():
    servers = TableProfile(
        database="meta",
        table="server",
        status="profiled",
        columns=[
            column("game_id", ["a", "b"]),
            column("server_cd", ["1", "2", "3"]),
            column("server_nm", ["아스라", "벨루스", "카인", "루페온", "실리안", "아만"]),
        ],
    )
    # Six servers over three codes and two games: the name of the pair, not of the code.
    assert name_column(servers, "server_cd", {"game_id"}, said(servers)) == "server_nm"
    assert name_column(servers, "server_cd", set(), said(servers)) is None


def _members(*extra):
    return TableProfile(
        database="d",
        table="member",
        status="profiled",
        columns=[column("member_id", [f"m{i}" for i in range(6)]), *extra],
    )


def named(profile):
    """A member's name, the analysis saying every column names the member."""
    return name_column(profile, "member_id", set(), said(profile))


def test_a_system_column_is_never_a_display_name():
    record = column("_record_id", [f"r-{i}" for i in range(6)])
    assert named(_members(record)) is None
    title = column("member_title", ["가람", "나래", "다솜", "라온", "마루", "바다"])
    assert named(_members(record, title)) == "member_title"


def test_a_column_of_opaque_tokens_is_never_a_display_name():
    uuids = column("ref", [f"{i:08x}-1a2b-4c3d-8e9f-0a1b2c3d4e5{i}" for i in range(6)])
    digests = column("sig", [f"{i}f3a9c0b7e1d2a4c6b8{i}" for i in range(6)])
    assert named(_members(uuids)) is None
    assert named(_members(digests)) is None


def test_a_column_of_short_upper_case_codes_is_never_a_display_name():
    codes = column("buyer", ["BX7", "QA1", "ZZ9", "KR", "MX2", "TT"])
    assert named(_members(codes)) is None
    mixed = column("member_label", ["Blue Fox", "Quiet Ash", "Zed", "Kiro", "Max", "Tao"])
    assert named(_members(codes, mixed)) == "member_label"


def test_a_join_key_is_never_a_display_name():
    other_key = column("team_key", ["가", "나", "다", "라", "마", "바"])
    profile = _members(other_key)
    assert named(profile) == "team_key"
    assert name_column(profile, "member_id", set(), said(profile), frozenset({"team_key"})) is None


def test_the_shortest_text_is_preferred_among_those_as_varied():
    # What a row is called is said in fewer letters than a note on it, whatever either
    # column is called (audit row B4: no name words).
    from core.knowledge.assemble import label_column

    note = column("memo_text", ["가 하나", "나 둘", "다 셋", "라 넷", "마 다섯", "바 여섯"])
    name = column("display_nm", ["가람", "나래", "다솜", "라온", "마루", "바다"])
    assert named(_members(note, name)) == "display_nm"
    assert named(_members(name, note)) == "display_nm"
    called = column("x1", ["가람", "나래", "다솜", "라온", "마루", "바다"])
    titled = column("item_name", ["가 하나", "나 둘", "다 셋", "라 넷", "마 다섯", "바 여섯"])
    assert named(_members(titled, called)) == "x1"
    # A name grouping the keys (fewer values) is no name of each.
    grouping = column("group_name", ["가", "나"])
    assert label_column(_members(note, grouping), "member_id", set()) == "memo_text"


def test_assembled_names_skip_the_keys_other_tables_join_on():
    from datetime import UTC, datetime

    from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation
    from core.analysis.link_relationships import Pair, Relationship
    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    profile = _members(column("team_key", ["가", "나", "다", "라", "마", "바"]))
    member = Table(
        database="d",
        name="member",
        columns=[Column(name=c.name, type="string") for c in profile.columns],
    )
    team = Table(database="d", name="team", columns=[Column(name="team_key", type="string")])
    orders = Table(database="d", name="orders", columns=[Column(name="member_id", type="string")])

    def joined(child, parent, column):
        return Relationship(
            child_table=child,
            parent_table=parent,
            pairs=[Pair(child=column, parent=column)],
            evidence=[],
            status="join",
        )

    def names(relationships, interpreted=True):
        meaning = TableInterpretation(
            description="",
            role="dimension",
            grain="회원 한 명",
            grain_columns=["member_id"],
            concepts=[],
            columns=[
                ColumnMeaning(
                    column="team_key", label="", description="", role="other", name_of="member_id"
                )
            ],
        )
        read = InterpretationResult(
            database="d", table="member", status="interpreted", interpretation=meaning
        )
        snapshot = assemble(
            project_id="p",
            version=1,
            source_id="s",
            run_id="r",
            catalog=Catalog(
                captured_at=datetime.now(UTC), databases=["d"], tables=[member, team, orders]
            ),
            profiles={"d.member": profile},
            relationships=relationships,
            interpretations={"d.member": read} if interpreted else {},
        )
        return next(t for t in snapshot.tables if t.id == "d.member").names

    # Orders join to a member: its key is named, by the text the analysis said names a
    # member, as varied as it is...
    assert names([joined("d.orders", "d.member", "member_id")]) == {"member_id": "team_key"}
    # ...never by a column of a table the analysis did not read: nothing said it names one.
    assert names([joined("d.orders", "d.member", "member_id")], interpreted=False) == {}
    # ...unless that text is itself a key a join is on: then no name, never a key.
    both = [joined("d.orders", "d.member", "member_id"), joined("d.member", "d.team", "team_key")]
    assert names(both) == {}


def test_a_joined_key_is_named_only_by_the_name_of_its_own_entity():
    """Assets join a customer's row of employment: its employer's name is text as varied
    as the customers, one a row, yet no customer's name (BIRD-Interact credit_1 showed
    employers as "Customer ID 이름"). The analysis says which entity each name names."""
    from datetime import UTC, datetime

    from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation
    from core.analysis.link_relationships import Pair, Relationship
    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    profile = TableProfile(
        database="d",
        table="employment",
        status="profiled",
        columns=[
            column("person_ref", [f"p{i}" for i in range(6)]),
            column("employer_ref", [f"e{i}" for i in range(6)]),
            column("employer", ["Acme Works", "Blue Mill", "Cedar Co", "Dune", "Elm", "Fir"]),
        ],
    )
    employment = Table(
        database="d",
        name="employment",
        columns=[Column(name=c.name, type="string") for c in profile.columns],
    )
    assets = Table(database="d", name="assets", columns=[Column(name="owner", type="string")])
    joins = [
        Relationship(
            child_table=f"d.{child}",
            parent_table="d.employment",
            pairs=[Pair(child=on, parent=key)],
            evidence=[],
            status="join",
        )
        for child, on, key in [("assets", "owner", "person_ref"), ("firms", "id", "employer_ref")]
    ]

    def names(name_of):
        meaning = TableInterpretation(
            description="",
            role="dimension",
            grain="고객 한 명의 고용 정보",
            grain_columns=["person_ref"],
            concepts=[],
            columns=[
                ColumnMeaning(
                    column="employer", label="", description="", role="attribute", name_of=name_of
                )
            ],
        )
        snapshot = assemble(
            project_id="p",
            version=1,
            source_id="s",
            run_id="r",
            catalog=Catalog(
                captured_at=datetime.now(UTC), databases=["d"], tables=[employment, assets]
            ),
            profiles={"d.employment": profile},
            relationships=joins,
            interpretations={
                "d.employment": InterpretationResult(
                    database="d", table="employment", status="interpreted", interpretation=meaning
                )
            },
        )
        return next(t for t in snapshot.tables if t.id == "d.employment").names

    # Said to name nothing here: no key is named by it.
    assert names(None) == {}
    # Said to name the employer: the employer's key is named, never the customer's.
    assert names("employer_ref") == {"employer_ref": "employer"}


def assembled(profile, columns, partition_keys=()):
    """The knowledge assembled from one table's catalog and profile, nothing interpreted."""
    from datetime import UTC, datetime

    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    table = Table(
        database=profile.database,
        name=profile.table,
        columns=[Column(name=c, type="string") for c in columns],
        partition_keys=[Column(name=k, type="string") for k in partition_keys],
    )
    return assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=[table.database], tables=[table]),
        profiles={f"{table.database}.{table.name}": profile},
        relationships=[],
        interpretations={},
    )


def test_a_dated_table_is_known_with_its_oldest_partition_as_analysed():
    from core.analysis.profile import PartitionPin

    pin = PartitionPin(
        values={"part_day": "2026-09-26"},
        partition_count=3,
        first={"part_day": "2026-01-01", "part_group": "a"},
        last={"part_day": "2026-09-26", "part_group": "c"},
        temporal_keys=["part_day"],
    )
    profile = TableProfile(database="d", table="t", status="profiled", partition=pin)
    [table] = assembled(profile, ["amount"], ["part_day", "part_group"]).tables
    # Over the dated keys alone, as the newest is: the other key is read whole.
    assert table.earliest_partition == {"part_day": "2026-01-01"}
    assert table.latest_partition == {"part_day": "2026-09-26"}
    [plain] = assembled(profile.model_copy(update={"partition": None}), ["amount"]).tables
    assert plain.earliest_partition == {}


def test_a_tables_knowledge_holds_the_profiled_bytes_of_one_partition():
    profile = TableProfile(database="d", table="t", status="profiled", partition_bytes=2048)
    [table] = assembled(profile, ["amount"]).tables
    assert table.partition_bytes == 2048
    [unsized] = assembled(profile.model_copy(update={"partition_bytes": None}), ["amount"]).tables
    assert unsized.partition_bytes is None


def test_a_table_the_model_named_nothing_is_named_by_its_own_name_not_a_sentence():
    from datetime import UTC, datetime

    from core.analysis.interpret import InterpretationResult, TableInterpretation
    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    profile = TableProfile(database="d", table="sales_txn", status="profiled")
    table = Table(database="d", name="sales_txn", columns=[Column(name="n", type="string")])

    def named(label, description):
        meaning = TableInterpretation(
            label=label,
            description=description,
            role="event",
            grain="1건",
            grain_columns=[],
            concepts=[],
            columns=[],
        )
        result = InterpretationResult(
            database="d", table="sales_txn", status="interpreted", interpretation=meaning
        )
        [known] = assemble(
            project_id="p",
            version=1,
            source_id="s",
            run_id="r",
            catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[table]),
            profiles={"d.sales_txn": profile},
            relationships=[],
            interpretations={"d.sales_txn": result},
        ).tables
        return known.label

    assert named("매출 거래", "게임별 결제 거래 한 건씩.") == "매출 거래"
    assert named("", "매출 거래 — 게임별 결제 거래 한 건씩.") == "매출 거래"
    sentence = "게임별 결제 트랜잭션 건별 매출 데이터. 결제일시, 결제금액을 담는다."
    assert named("", sentence) == "sales_txn"


def test_a_label_the_model_gave_that_names_nothing_is_never_written_and_the_run_says_so():
    """A label that is a sentence or over NAME_LENGTH characters (labels.a_name): moved to the
    description when that was left empty, dropped otherwise; the derived name stands in
    (the table's, the metric's, the concept's; none for a column), and the run notes it."""
    from datetime import UTC, datetime

    from core.analysis.interpret import (
        ColumnMeaning,
        InterpretationResult,
        Metric,
        TableInterpretation,
    )
    from core.analysis.interpret import Concept as ConceptMeaning
    from core.knowledge.assemble import assemble, label_notes
    from core.sources.catalog import Catalog, Column, Table

    sentence = "게임별 결제 거래를 한 건씩 담는 테이블입니다. 결제일시와 금액이 있다."
    long_name = "결제 거래 " * 13  # no sentence, but 78 characters
    meaning = TableInterpretation(
        label=sentence,
        description="게임별 결제 거래 한 건씩.",
        role="event",
        grain="1건",
        grain_columns=[],
        concepts=[ConceptMeaning(name="payer", label=sentence, identifier_columns=["n"])],
        columns=[
            ColumnMeaning(column="n", label=sentence, description="", role="identifier"),
            ColumnMeaning(column="amt", label="결제 금액", description="원 단위", role="measure"),
        ],
        metrics=[
            Metric(name="pay_count", label=long_name, description="", aggregation="count"),
            Metric(
                name="pay_sum",
                label="결제액",
                description="합",
                aggregation="sum",
                target_column="amt",
            ),
        ],
    )
    result = InterpretationResult(
        database="d", table="sales_txn", status="interpreted", interpretation=meaning
    )
    table = Table(
        database="d",
        name="sales_txn",
        columns=[Column(name="n", type="string"), Column(name="amt", type="bigint")],
    )
    known = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[table]),
        profiles={"d.sales_txn": TableProfile(database="d", table="sales_txn", status="profiled")},
        relationships=[],
        interpretations={"d.sales_txn": result},
    )
    [sales] = known.tables
    # The table's description was given: the sentence is dropped, its name stands in.
    assert (sales.label, sales.description) == ("sales_txn", "게임별 결제 거래 한 건씩.")
    by_column = {c.name: c for c in sales.columns}
    # The column's description was left empty: the sentence is written there instead.
    assert (by_column["n"].label, by_column["n"].description) == ("", sentence)
    assert (by_column["amt"].label, by_column["amt"].description) == ("결제 금액", "원 단위")
    by_metric = {m.name: m for m in known.metrics}
    assert (by_metric["pay_count"].label, by_metric["pay_count"].description) == (
        "pay_count",
        long_name,
    )
    assert by_metric["pay_sum"].label == "결제액"
    assert [c.label for c in known.concepts] == ["payer"]
    assert label_notes({"d.sales_txn": result}) == [
        "[label.not_a_name] table d.sales_txn",
        "[label.not_a_name] column d.sales_txn.n",
        "[label.not_a_name] metric d.sales_txn.pay_count",
        "[label.not_a_name] concept payer",
    ]


def test_a_columns_known_values_are_its_samples_then_those_only_the_partition_held():
    """A flag's rare value the sample missed and the whole partition read (profile.rare)
    is one of its values: a question naming it finds it."""
    flag = column("new_user_flag", ["0"]).model_copy(
        update={"rare": [ValueCount(value="1", count=6)]}
    )
    profile = TableProfile(database="dw", table="users", status="profiled", columns=[flag])

    [table] = assembled(profile, ["new_user_flag"]).tables
    assert table.columns[0].values == ["0", "1"]


def test_the_model_reads_a_few_valued_columns_rare_values_beside_its_frequent_ones():
    from core.analysis.interpret import _value_summary, profiled_values

    flag = column("new_user_flag", ["0"]).model_copy(
        update={"rare": [ValueCount(value="1", count=6)]}
    )
    summary = _value_summary(flag, 20)
    assert (summary["frequent_values"], summary["rare_values"]) == (["0"], ["1"])
    assert "rare_values" not in _value_summary(column("other", ["a"]), 20)
    assert profiled_values({"new_user_flag": flag}, "new_user_flag") == {"0", "1"}


def test_a_wide_source_is_assembled_measuring_each_column_once(monkeypatch):
    """A publish assembles the knowledge again every round, before any read: its cost is
    the round's fixed cost. 231 tables with long sampled value lists (a JSON source) took 15
    minutes of each round while each value of a column measured the column's no-value
    marker again; once a column, it is linear in the values."""
    from datetime import UTC, datetime

    from core.analysis.interpret import InterpretationResult, TableInterpretation
    from core.knowledge import assemble as assembling
    from core.sources.catalog import Catalog, Column, Table

    values = 200
    tables, profiles, interpretations = [], {}, {}
    for t in range(231):
        names = ["id", "name", "kind", *(f"field_{c}" for c in range(9))]
        profile = TableProfile(
            database="db",
            table=f"t{t}",
            status="profiled",
            columns=[
                column(n, [f"{n}-{i}" if n != "kind" else f"k{i % 7}" for i in range(values)])
                for n in names
            ],
        )
        profiles[f"db.t{t}"] = profile
        tables.append(
            Table(
                database="db", name=f"t{t}", columns=[Column(name=n, type="string") for n in names]
            )
        )
        interpretations[f"db.t{t}"] = InterpretationResult(
            database="db",
            table=f"t{t}",
            status="interpreted",
            interpretation=TableInterpretation(
                description="d",
                role="dimension",
                grain="g",
                grain_columns=["id"],
                concepts=[],
                columns=[],
            ),
        )
    measured = []
    real = assembling.no_value_marker
    monkeypatch.setattr(assembling, "no_value_marker", lambda c: measured.append(c.name) or real(c))
    knowledge = assembling.assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["db"], tables=tables),
        profiles=profiles,
        relationships=[],
        interpretations=interpretations,
    )
    assert len(knowledge.tables) == 231
    columns = sum(len(p.columns) for p in profiles.values())
    # Each column's marker: for its proposal, and once for each key it may name: never
    # once a sampled value (that was 200 times a column here).
    assert len(measured) <= 3 * columns


def test_a_time_an_identifier_or_a_measure_is_never_a_keys_name():
    """A device's key is not named by its update time (an ISO time with a zone, as
    varied as the keys), nor a license by its transaction id. A name is a text label:
    what the interpretation calls a time, an identifier or a measure, or a column of a
    time or number type, names nothing."""
    from datetime import UTC, datetime

    from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation
    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    stamps = column("touched", [f"2025-0{i + 1}-30T21:13:04.825Z" for i in range(6)])
    receipt = column("txn_ref", [f"t{i}x" for i in range(6)])
    weight = column("weight", [f"{i}.5 kg" for i in range(6)])
    title = column("member_title", ["가람", "나래", "다솜", "라온", "마루", "바다"])
    clock = column("seen_at", [f"2025-01-0{i + 1} 10:00:00" for i in range(6)])
    clock = clock.model_copy(update={"type": "timestamp"})

    def names(*extra, roles):
        profile = _members(*extra)
        member = Table(
            database="d",
            name="member",
            columns=[Column(name=c.name, type=c.type) for c in profile.columns],
        )
        meaning = TableInterpretation(
            description="",
            role="dimension",
            grain="회원 한 명",
            grain_columns=["member_id"],
            concepts=[],
            # Each said to name a member: what it is read as decides it is none.
            columns=[
                ColumnMeaning(column=c, label=c, description="", role=r, name_of="member_id")
                for c, r in roles.items()
            ],
        )
        snapshot = assemble(
            project_id="p",
            version=1,
            source_id="s",
            run_id="r",
            catalog=Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=[member]),
            profiles={"d.member": profile},
            relationships=[],
            interpretations={
                "d.member": InterpretationResult(
                    database="d", table="member", status="interpreted", interpretation=meaning
                )
            },
        )
        return snapshot.tables[0].names

    assert names(stamps, roles={"touched": "time"}) == {}
    assert names(receipt, roles={"txn_ref": "identifier"}) == {}
    assert names(weight, roles={"weight": "measure"}) == {}
    assert names(clock, roles={"seen_at": "other"}) == {}
    # A text label beside them is the name.
    shown = {"touched": "time", "txn_ref": "identifier", "member_title": "attribute"}
    assert names(stamps, receipt, title, roles=shown) == {"member_id": "member_title"}


def test_a_repeated_title_is_only_a_profiled_proposal_for_its_grain_key():
    from core.analysis.interpret import ColumnMeaning, TableInterpretation
    from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
    from core.knowledge.assemble import repeated_names

    label = ColumnProfile(
        name="title",
        type="string",
        non_null=40,
        distinct=3,
        values_complete=True,
        values=[
            ValueCount(value=s, count=n)
            for s, n in (("Paper Lamp", 12), ("Prism Lamp", 14), ("Lamp no. 8", 14))
        ],
    )
    key = label.model_copy(update={"name": "ident", "distinct": 40, "values_complete": False})
    profile = TableProfile(
        database="db",
        table="items",
        status="profiled",
        sample_rows=40,
        partition_rows=40,
        columns=[key, label],
    )
    field = ColumnMeaning(
        column="title", label="Item name", description="", role="attribute", name_of="ident"
    )
    read = TableInterpretation(
        label="Items",
        description="",
        role="dimension",
        grain="one item",
        grain_columns=["ident"],
        concepts=[],
        columns=[field],
    )
    assert repeated_names(profile, read, frozenset()) == {"ident": "title"}
    for role in ("identifier", "time", "measure", "code"):
        assert not repeated_names(
            profile,
            read.model_copy(update={"columns": [field.model_copy(update={"role": role})]}),
            frozenset(),
        )
    for p in (
        label.model_copy(update={"non_null": 39}),
        label.model_copy(update={"distinct": 1}),
        label.model_copy(update={"type": "bigint"}),
        label.model_copy(update={"values": [ValueCount(value="   ", count=2)]}),
    ):
        assert not repeated_names(
            profile.model_copy(update={"columns": [key, p]}), read, frozenset()
        )
    other_key = key.model_copy(update={"distinct": 10})
    assert not repeated_names(
        profile.model_copy(update={"columns": [other_key, label]}), read, frozenset()
    )
    assert not repeated_names(profile, read, frozenset({"title"}))
    assert not repeated_names(
        profile, read.model_copy(update={"grain_columns": ["ident", "rev"]}), frozenset()
    )
    assert not repeated_names(
        profile,
        read.model_copy(
            update={"columns": [field, field.model_copy(update={"column": "other_title"})]}
        ),
        frozenset(),
    )
    assert not repeated_names(
        profile,
        read.model_copy(update={"columns": [field.model_copy(update={"name_of": "other_id"})]}),
        frozenset(),
    )


def _timed(values, *, type="string", partition=False, role="time"):
    """The role a table's column `on` is known by, its profile sampling `values` (each a
    text, or a text and the sampled rows holding it) and the model reading it as `role`."""
    from datetime import UTC, datetime

    from core.analysis.interpret import InterpretationResult
    from core.knowledge.assemble import assemble
    from core.sources.catalog import Catalog, Column, Table

    counted = [v if isinstance(v, tuple) else (v, 1) for v in values]
    seen = ColumnProfile(
        name="on",
        type=type,
        non_null=sum(n for _, n in counted),
        distinct=5_000,
        values_complete=False,
        values=[ValueCount(value=v, count=n) for v, n in counted],
    )
    on = Column(name="on", type=type)
    ids = column("id", [f"r{i}" for i in range(40)])
    knowledge = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(
            captured_at=datetime.now(UTC),
            databases=["d"],
            tables=[
                Table(
                    database="d",
                    name="t",
                    columns=[Column(name="id", type="string"), *([] if partition else [on])],
                    partition_keys=[on] if partition else [],
                )
            ],
        ),
        profiles={
            "d.t": TableProfile(database="d", table="t", status="profiled", columns=[ids, seen])
        },
        relationships=[],
        interpretations={
            "d.t": InterpretationResult(
                database="d",
                table="t",
                status="interpreted",
                interpretation=TableInterpretation(
                    description="",
                    role="event",
                    grain="g",
                    grain_columns=["id"],
                    concepts=[],
                    columns=[
                        ColumnMeaning(
                            column="on",
                            label="접수일",
                            description="",
                            role=role,
                            time_sense="occurred",
                            name_of="id",
                        )
                    ],
                ),
            )
        },
    )
    [table] = knowledge.tables
    return next(c.role for c in table.columns if c.name == "on"), table.names


DAYS = [f"2024-07-{d:02}" for d in range(1, 29)]


@pytest.mark.parametrize(
    "values",
    [
        DAYS,
        [d.replace("-", "") for d in DAYS],
        [f"{d}T09:30:00Z" for d in DAYS],
        [f"{d.replace('-', '')}093000" for d in DAYS],
        # Whatever time follows the eight digits, the queries read them.
        [f"{d.replace('-', '')}09" for d in DAYS],
        [f"{d.replace('-', '')}0930" for d in DAYS],
        [f"{d.replace('-', '')}T093000" for d in DAYS],
        [f"{d.replace('-', '')} 09:30:00" for d in DAYS],
        [f"{d.replace('-', '')}093000123" for d in DAYS],
        # An end still open is no day, however many rows hold it.
        [*(d.replace("-", "") for d in DAYS), ("99999999", 400)],
        [*DAYS, ("9999-99-99", 400), ("9999-12-31", 400)],
        # Both forms the queries read, and one written without its zeros.
        [*DAYS[:14], *(d.replace("-", "") for d in DAYS[14:]), "2024-7-1"],
        # What stands for no day: a mark, a word, zeros. Padded to a fixed width.
        [*(f"{d}   " for d in DAYS), ("-", 9), ("TBD", 9), ("0000-00-00", 9)],
        # One stray text among hundreds of rows, not a form of its own.
        [*((d, 20) for d in DAYS), "07/01/2024"],
        [],
    ],
)
def test_a_text_whose_days_the_queries_read_is_the_time_the_model_said(values):
    assert _timed(values)[0] == "time"


@pytest.mark.parametrize(
    "values",
    [
        [f"{d}/07/2024" for d in range(1, 29)],
        [d.replace("-", ".") for d in DAYS],
        [d.replace("-", "/") for d in DAYS],
        [f"2024-{m:02}" for m in range(1, 13)],
        [str(1_719_792_000 + 86_400 * d) for d in range(28)],
        # Another form of one load in ten: its rows would leave every period unsaid.
        [*((d, 9) for d in DAYS), *((f"{d}/07/2024", 1) for d in range(1, 29))],
        # The right form of a day no calendar has.
        ["2024-02-30", "2024-13-01"],
        ["20240230", "2024130109"],
        # One row in fifty of a day not known: a month's figure would leave it out unsaid.
        [*((d.replace("-", ""), 35) for d in DAYS), ("20240700", 20)],
        # A number of one digit is no date with its end open.
        ["1", "2", "3", "4"],
        [str(1_719_792_000_000 + 86_400_000 * d) for d in range(28)],
    ],
)
def test_a_text_whose_days_no_query_reads_is_no_time_and_no_name(values):
    """31/12/2024 read as a day is none: a period over the column left every such row out of
    the figure without a word, as if the data did not hold it."""
    role, names = _timed(values)
    assert role == "dimension"
    assert names == {}


def test_a_clocks_own_type_and_a_dated_partition_are_not_judged_by_their_text():
    slashed = [f"{d}/07/2024" for d in range(1, 29)]
    for kind in ("date", "timestamp(3)", "TIMESTAMP"):
        assert _timed(slashed, type=kind)[0] == "time"
    # A partition's form is its newest value's (sql.date_form), months among them.
    assert _timed([f"2024-{m:02}" for m in range(1, 13)], partition=True)[0] == "time"
    # Another role is the model's to give.
    assert _timed(slashed, role="attribute")[0] == "attribute"
