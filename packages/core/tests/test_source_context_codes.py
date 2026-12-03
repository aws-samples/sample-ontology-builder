"""A spec workbook's code table read into each column's value labels (code_table)."""

import io
import json
from datetime import UTC, datetime

from openpyxl import Workbook

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.source_context.bind import accept, bind
from core.source_context.code_table import CodeEntry, entry, render, split
from core.source_context.model import Dataset, MaterialRef, Revision
from core.source_context.project import apply_context, enrich_catalog
from core.sources.catalog import Catalog, Column, Table
from core.sources.json_files import prepare_json
from core.sources.json_lineage import from_manifest
from core.tests.header_fake import read_schema, read_workbook

REF = MaterialRef(document_id="doc", purpose="schema", analysis_version=1, sha256="digest")
CODES = ["컬렉션", "필드", "코드", "설명"]
FIELDS = ["서비스", "컬렉션", "필드 경로", "타입", "설명"]
NOW = datetime(2026, 10, 1, tzinfo=UTC)


def workbook(sheets):
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets:
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def source(value, name="orders.json"):
    manifest = prepare_json(io.BytesIO(json.dumps(value).encode()), name, "test", lambda *_: None)
    names = {t.key: f"db.{t.spec.table_name}" for t in manifest.tables}
    catalog = {
        names[t.key]: Table(
            database="db",
            name=t.spec.table_name,
            columns=[Column(name=c.name, type=c.type) for c in t.spec.columns],
        )
        for t in manifest.tables
    }
    origins = from_manifest(manifest, names, catalog)
    dataset = Dataset(
        id="upload",
        source_id="source",
        root_table=names[manifest.tables[0].key],
        tables=list(names.values()),
        file_name=name,
    )
    return dataset, origins, list(catalog.values())


ROWS = [{"_id": "one", "status": "DONE", "channel": "W", "note": "x"}]
CODE_SHEET = (
    "codes",
    [
        CODES,
        ["orders", "status", "DONE", "처리 완료 (화면 표시 완료됨)"],
        ["orders", "status", "FAIL", "처리 실패"],
        ["orders", "status", "WAIT", "대기 중"],
        ["orders", "channel", "W", "웹"],
    ],
)
FIELD_SHEET = (
    "fields",
    [
        FIELDS,
        ["Shop", "orders", "_id", "String", "주문 ID"],
        ["Shop", "orders", "status", "String", "주문 처리 상태"],
        ["Shop", "orders", "note", "String", "메모"],
    ],
)


def test_display_labels_are_read_from_the_meaning_and_the_block_round_trips():
    # The words introducing a screen label are the header reading's (header_roles), its
    # spaces written or not; without them a meaning is kept whole.
    assert entry("A", "성공 (화면 표시 완료)", marker="화면 표시") == CodeEntry(
        "A", "성공", display="완료"
    )
    assert entry("A", "성공 (화면 표시 완료)") == CodeEntry("A", "성공 (화면 표시 완료)")
    assert entry("B", "Failed [display: Error]", marker="display") == CodeEntry(
        "B", "Failed", display="Error"
    )
    assert entry("C", "보류", category="진행 (화면표시: 보류됨)", marker="화면 표시") == CodeEntry(
        "C", "보류", display="보류됨", category="진행"
    )
    assert entry("`x`", "백틱") is None
    assert entry("", "빈 코드") is None
    entries = [
        CodeEntry("A", "성공 = 끝, 완료; 정상", display="완료"),
        CodeEntry("B b", "실패", category="종료"),
    ]
    text = "컬럼 설명\n" + render(entries)
    assert split(text) == ("컬럼 설명", entries)
    assert split("문서 코드표: 라는 말만 있는 설명") == ("문서 코드표: 라는 말만 있는 설명", [])


def test_a_code_table_s_rows_become_one_declaration_per_field_on_the_dictionary_s_collection():
    material, prepared = read_schema(workbook([CODE_SHEET, FIELD_SHEET]), REF)
    # One collection: the code rows name the dictionary's, sheets in either order.
    assert [c.name for c in material.collections] == ["orders"]
    by_path = {tuple(c.path): c for c in material.claims}
    status = by_path[("k:status",)]
    words, entries = split(status.description)
    assert words == "주문 처리 상태"
    assert [(e.code, e.meaning, e.display) for e in entries] == [
        ("DONE", "처리 완료", "완료됨"),
        ("FAIL", "처리 실패", ""),
        ("WAIT", "대기 중", ""),
    ]
    channel = by_path[("k:channel",)]
    assert split(channel.description) == ("", [CodeEntry("W", "웹")])
    assert channel.citation.sheet == "codes" and channel.citation.cell == "D5"
    assert prepared.code_rows == {"codes": {2, 3, 4, 5}}


def test_the_workbook_reading_counts_every_code_row_as_declared():
    material, prepared = read_workbook(workbook([CODE_SHEET, FIELD_SHEET]), REF)
    assert {tuple(c.path) for c in material.claims} >= {("k:status",), ("k:channel",)}
    titles = {s.index: s.title for s in prepared.segments}
    assert "codes" in {titles[i] for i in prepared.schema_segments}


def test_code_rows_bind_to_their_columns_without_competing_with_the_field_description():
    dataset, origins, tables = source(ROWS)
    material, _ = read_schema(workbook([CODE_SHEET, FIELD_SHEET]), REF)
    context = bind("source", "capture", [material], [dataset], origins)
    status = {tuple(b.claim.path): b.status for b in context.bindings}
    assert status[("k:status",)] == "exact"
    assert status[("k:channel",)] == "exact"
    context = accept(context, [b.id for b in context.bindings if b.status == "exact"])
    revision = Revision(
        id="r" * 64,
        project_id="project",
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=context,
    )
    catalog = enrich_catalog(Catalog(captured_at=NOW, databases=["db"], tables=tables), revision)
    columns = {c.name: c for c in catalog.tables[0].columns}
    assert columns["status"].description == "주문 처리 상태"
    assert columns["status"].value_labels["DONE"].display == "완료됨"
    assert set(columns["channel"].value_labels) == {"W"}
    assert columns["channel"].description == ""

    snapshot = KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=tables[0].qualified_name,
                source_id="source",
                database="db",
                name=tables[0].name,
                columns=[ColumnKnowledge(name=c.name, type=c.type) for c in tables[0].columns],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    applied = apply_context(snapshot, revision)
    known = {c.name: c for c in applied.tables[0].columns}
    assert known["status"].description == "주문 처리 상태"
    assert known["status"].value_labels["FAIL"].meaning == "처리 실패"
    assert known["channel"].value_labels["W"].meaning == "웹"
    # Stored as an additive field, read back by a release that keeps unknown fields.
    stored = {c["name"]: c for c in applied.model_dump(mode="json")["tables"][0]["columns"]}
    assert stored["status"]["value_labels"]["DONE"] == {
        "meaning": "처리 완료",
        "display": "완료됨",
        "category": "",
    }
    assert "value_labels" not in stored["note"]


def test_a_code_table_in_another_workbook_binds_where_its_collection_name_was_chosen():
    dataset, origins, _ = source(ROWS)
    fields, _ = read_schema(workbook([FIELD_SHEET]), REF)
    codes, _ = read_schema(
        workbook([CODE_SHEET]), REF.model_copy(update={"document_id": "codes-doc"})
    )
    context = bind("source", "capture", [fields, codes], [dataset], origins)
    # The code-only collection is no candidate for the dataset: the dictionary's is chosen.
    assert context.datasets[0].collection_id == fields.collections[0].id
    found = {(b.material, tuple(b.claim.path)): b.status for b in context.bindings}
    assert found["codes-doc", ("k:status",)] == "exact"
    assert found["doc", ("k:status",)] == "exact"


def test_two_meanings_of_one_code_are_a_conflict():
    dataset, origins, _ = source(ROWS)
    fields, _ = read_schema(workbook([FIELD_SHEET]), REF)
    first, _ = read_schema(
        workbook([("codes", [CODES, ["orders", "status", "DONE", "완료"]])]),
        REF.model_copy(update={"document_id": "a"}),
    )
    second, _ = read_schema(
        workbook([("codes", [CODES, ["orders", "status", "DONE", "취소"]])]),
        REF.model_copy(update={"document_id": "b"}),
    )
    context = bind("source", "capture", [fields, first, second], [dataset], origins)
    statuses = [b.status for b in context.bindings if b.claim.path == ["k:status"]]
    assert statuses == ["conflict", "conflict", "conflict"]


def labelled():
    from core.knowledge.model import ValueLabel

    labels = {
        "DONE": ValueLabel(meaning="처리 완료", display="완료됨"),
        "FAIL": ValueLabel(meaning="처리 실패"),
    }
    table = TableKnowledge(
        id="db.orders",
        source_id="source",
        database="db",
        name="orders",
        role="event",
        columns=[
            ColumnKnowledge(name="id", type="string", role="identifier"),
            ColumnKnowledge(name="status", type="string", role="code", value_labels=labels),
            ColumnKnowledge(name="memo", type="string", role="attribute"),
        ],
    )
    other = TableKnowledge(
        id="db.visits",
        source_id="source",
        database="db",
        name="visits",
        columns=[ColumnKnowledge(name="page", type="string", role="dimension")],
    )
    return KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[table, other],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def test_a_question_saying_a_screen_label_finds_the_table_and_keeps_the_column_s_labels():
    from core.query.linking import Bm25, documents
    from core.query.prompt_knowledge import detail

    snapshot = labelled()
    ranked = Bm25(documents(snapshot)).rank("완료됨 주문은 몇 건?")
    assert ranked[0][0] == "db.orders" and ranked[0][1] > 0
    shown = detail(snapshot, ["db.orders"], "완료됨 주문은 몇 건?", compact=True)
    columns = {c.name: c for c in shown.tables[0].columns}
    assert set(columns["status"].value_labels) == {"DONE", "FAIL"}
    assert "memo" not in columns


def test_answer_prompts_carry_the_labels_and_a_labelled_code_is_checked():
    from core.query import direct, intent
    from core.query.code_values import _checked

    snapshot = labelled()
    [listed] = [
        c for t in intent.catalog(snapshot)["tables"] for c in t["columns"] if c["name"] == "status"
    ]
    assert listed["value_labels"] == {"DONE": "처리 완료 (화면 표시: 완료됨)", "FAIL": "처리 실패"}
    written = json.dumps(direct.catalog(snapshot), ensure_ascii=False)
    assert "처리 완료 (화면 표시: 완료됨)" in written
    assert _checked(snapshot, "db.orders", "status", "FAIL", "")
    assert not _checked(snapshot, "db.orders", "status", "LOST", "")


def test_interpretation_evidence_shows_each_value_s_label():
    from core.analysis.interpret import evidence
    from core.analysis.profile import TableProfile
    from core.sources.catalog import SourceValueLabel as ValueLabel

    table = Table(
        database="db",
        name="orders",
        columns=[
            Column(
                name="status",
                type="string",
                value_labels={"DONE": ValueLabel(meaning="처리 완료", display="완료됨")},
            )
        ],
    )
    found = evidence(
        table, TableProfile(database="db", table="orders", status="profiled", columns=[]), [], {}
    )
    assert found["columns"][0]["value_labels"] == {"DONE": "처리 완료 (화면 표시: 완료됨)"}


def test_a_glossary_workbook_s_code_tables_are_read_beside_its_statements():
    from core.source_context.model import Citation, Claim, Material
    from core.tests.header_fake import with_code_tables

    ref = REF.model_copy(update={"purpose": "glossary"})
    statement = Claim(
        id="s",
        collection="",
        kind="term",
        term="주문",
        description="고객이 낸 구매 요청",
        citation=Citation(segment=0, quote="주문", start=0, end=2),
    )
    read, unread = with_code_tables(
        Material(ref=ref, claims=[statement]), workbook([CODE_SHEET, FIELD_SHEET])
    )
    assert unread == []
    assert read.claims[0] == statement
    coded = {tuple(c.path): split(c.description) for c in read.claims[1:]}
    # Only the code tables: the dictionary's other rows stay the analysis' to read.
    assert set(coded) == {("k:status",), ("k:channel",)}
    assert [e.code for e in coded[("k:status",)][1]] == ["DONE", "FAIL", "WAIT"]
    assert {c.name for c in read.collections} == {"orders"}
    # A workbook with no code table, or none readable, keeps its statements alone.
    plain, _ = with_code_tables(Material(ref=ref, claims=[statement]), workbook([FIELD_SHEET]))
    assert plain.claims == [statement] and plain.collections == []
    broken, why = with_code_tables(Material(ref=ref, claims=[statement]), b"not a workbook")
    assert broken.claims == [statement] and why


def warehouse(tables):
    """A flattened document export's tables (json_lineage.physical_catalogs) as datasets."""
    from core.sources.json_lineage import physical_catalogs

    found = [
        Table(database="db", name=name, columns=[Column(name=c, type="string") for c in columns])
        for name, columns in tables.items()
    ]
    datasets, origins = [], []
    for root, group in physical_catalogs(found).items():
        datasets.append(
            Dataset(
                id=root,
                source_id="source",
                root_table=root,
                tables=sorted(o.table for o in group),
                file_name=root.split(".")[-1],
            )
        )
        origins.extend(group)
    return datasets, origins


def code_bindings(materials, datasets, origins):
    context = bind("source", "capture", materials, datasets, origins)
    return {
        (b.claim.citation.sheet, "/".join(b.claim.path), t.table, t.column): b.status
        for b in context.bindings
        if "문서 코드표:" in b.claim.description
        for t in b.targets or [None]
        if t is not None
    }, [
        (b.claim.citation.sheet, "/".join(b.claim.path), b.status, b.reason)
        for b in context.bindings
        if "문서 코드표:" in b.claim.description and not b.targets
    ]


NAMED = ["Collection", "Field Name", "Code", "Description"]


def test_a_code_table_s_field_name_in_path_notation_binds_as_the_path_it_writes():
    fields, _ = read_schema(
        workbook(
            [
                (
                    "fields",
                    [
                        FIELDS,
                        ["Shop", "orders", "detail.state", "String", "처리 단계"],
                        ["Shop", "orders", "tags[]", "Array", "태그"],
                        ["Shop", "orders", "note", "String", "메모"],
                    ],
                )
            ]
        ),
        REF,
    )
    codes, _ = read_schema(
        workbook(
            [
                (
                    "codes",
                    [
                        NAMED,
                        ["orders", "detail.state", "OPEN", "열림"],
                        ["orders", "tags[]", "VIP", "우수 고객"],
                        ["orders", "a.b", "X", "점이 든 컬럼 이름"],
                    ],
                )
            ]
        ),
        REF.model_copy(update={"document_id": "codes-doc"}),
    )
    # A column-name header keeps the name literal; bind reads it as a path only where the
    # literal name meets no column.
    assert {tuple(c.path) for c in codes.claims} == {("k:detail.state",), ("k:tags[]",), ("k:a.b",)}
    datasets, origins = warehouse(
        {
            "orders": ["_id", "detail_state", "note", "a.b", "a_b"],
            "orders_tags": ["_parent_id", "value"],
        }
    )
    found, unbound = code_bindings([fields, codes], datasets, origins)
    assert found == {
        ("codes", "k:detail.state", "db.orders", "detail_state"): "exact",
        ("codes", "k:tags[]", "db.orders_tags", "value"): "exact",
        # A column whose own name holds the dot is the one it names, not `a_b`.
        ("codes", "k:a.b", "db.orders", "a.b"): "exact",
    }
    assert unbound == []


SERVICE_FIELDS = (
    "fields",
    [
        FIELDS,
        ["Shop", "orders", "_id", "String", "주문 ID"],
        ["Shop", "orders", "status", "String", "주문 상태"],
        ["Ledger", "orders", "_id", "String", "원장 ID"],
        ["Ledger", "orders", "status", "String", "원장 상태"],
    ],
)
TWO_SERVICES = {"shop_orders": ["_id", "status"], "ledger_orders": ["_id", "status"]}


def test_same_named_collections_of_two_services_keep_their_sheet_and_bind_to_their_own():
    fields, _ = read_schema(workbook([SERVICE_FIELDS]), REF)
    codes, _ = read_schema(
        workbook(
            [
                ("Shop", [NAMED, ["orders", "status", "PAID", "결제됨"]]),
                ("Ledger", [NAMED, ["orders", "status", "POSTED", "전기됨"]]),
            ]
        ),
        REF.model_copy(update={"document_id": "codes-doc"}),
    )
    # One collection per sheet: the two services' codes are not merged into one `orders`.
    assert sorted((c.group, c.name) for c in codes.collections) == [
        ("Ledger", "orders"),
        ("Shop", "orders"),
    ]
    found, unbound = code_bindings([fields, codes], *warehouse(TWO_SERVICES))
    assert found == {
        ("Shop", "k:status", "db.shop_orders", "status"): "exact",
        ("Ledger", "k:status", "db.ledger_orders", "status"): "exact",
    }
    assert unbound == []


def test_a_section_title_scopes_the_code_table_beneath_it_and_a_plain_sheet_title_does_not():
    fields, _ = read_schema(workbook([SERVICE_FIELDS]), REF)
    codes, _ = read_schema(
        workbook(
            [
                (
                    "codes",
                    [
                        ["Shop 코드"],
                        NAMED,
                        ["orders", "status", "PAID", "결제됨"],
                        [],
                        ["Ledger 코드"],
                        NAMED,
                        ["orders", "status", "POSTED", "전기됨"],
                    ],
                ),
                ("more codes", [NAMED, ["orders", "status", "LOST", "분실"]]),
            ]
        ),
        REF.model_copy(update={"document_id": "codes-doc"}),
    )
    found, unbound = code_bindings([fields, codes], *warehouse(TWO_SERVICES))
    assert found == {
        ("codes", "k:status", "db.shop_orders", "status"): "exact",
        ("codes", "k:status", "db.ledger_orders", "status"): "exact",
    }
    # A sheet whose title names no service cannot say which service's `orders` it means.
    assert unbound == [
        ("more codes", "k:status", "unavailable", "이 컬렉션에 연결된 데이터셋이 없습니다.")
    ]


def test_within_a_group_of_two_services_the_field_decides_and_a_shared_one_stays_ambiguous():
    fields, _ = read_schema(
        workbook(
            [
                (
                    "fields",
                    [
                        ["그룹", *FIELDS],
                        ["Common", "web", "users", "_id", "String", "ID"],
                        ["Common", "web", "users", "web.state", "String", "웹 상태"],
                        ["Common", "web", "users", "status", "String", "상태"],
                        ["Common", "app", "users", "_id", "String", "ID"],
                        ["Common", "app", "users", "status", "String", "상태"],
                        ["Common", "app", "users", "login", "String", "로그인"],
                    ],
                )
            ]
        ),
        REF,
    )
    codes, _ = read_schema(
        workbook(
            [
                (
                    "COMMON",
                    [
                        NAMED,
                        ["users", "web.state", "ON", "사용"],
                        ["users", "status", "A", "활성"],
                        ["users", "phone", "P", "전화"],
                    ],
                )
            ]
        ),
        REF.model_copy(update={"document_id": "codes-doc"}),
    )
    datasets, origins = warehouse(
        {"web_users": ["_id", "web_state", "status"], "app_users": ["_id", "status", "login"]}
    )
    found, unbound = code_bindings([fields, codes], datasets, origins)
    assert found == {
        ("COMMON", "k:web.state", "db.web_users", "web_state"): "exact",
        ("COMMON", "k:status", "db.web_users", "status"): "ambiguous",
        ("COMMON", "k:status", "db.app_users", "status"): "ambiguous",
    }
    assert unbound == [
        (
            "COMMON",
            "k:phone",
            "unavailable",
            "같은 이름의 컬렉션 중 이 필드가 있는 서비스의 데이터셋이 없습니다.",
        )
    ]


def test_codes_alone_take_no_side_where_two_dictionaries_word_a_column_differently():
    dataset, origins, _ = source(ROWS)
    first, _ = read_schema(workbook([FIELD_SHEET]), REF)
    second, _ = read_schema(
        workbook([("fields", [FIELDS, ["Shop", "orders", "status", "String", "주문 단계"]])]),
        REF.model_copy(update={"document_id": "second"}),
    )
    codes, _ = read_schema(
        workbook([("codes", [CODES, ["orders", "status", "DONE", "완료"]])]),
        REF.model_copy(update={"document_id": "codes-doc"}),
    )
    context = bind("source", "capture", [first, second, codes], [dataset], origins)
    status = {b.material: b for b in context.bindings if b.claim.path == ["k:status"]}
    assert (status["doc"].status, status["second"].status) == ("conflict", "conflict")
    assert status["codes-doc"].status == "exact" and not status["codes-doc"].conflicts
    assert status["doc"].conflicts == [status["second"].id]


def test_without_a_collection_column_a_field_path_names_its_collection_first():
    fields, _ = read_schema(
        workbook(
            [
                (
                    "fields",
                    [
                        FIELDS,
                        ["Shop", "orders", "_id", "String", "주문 ID"],
                        ["Shop", "orders", "detail.state", "String", "처리 단계"],
                        ["Shop", "refunds", "_id", "String", "환불 ID"],
                        ["Shop", "refunds", "status", "String", "환불 상태"],
                        ["Ledger", "orders", "_id", "String", "원장 ID"],
                        ["Ledger", "orders", "status", "String", "원장 상태"],
                    ],
                )
            ]
        ),
        REF,
    )
    codes, _ = read_schema(
        workbook(
            [
                (
                    "Shop",
                    [
                        ["No", "Field name", "Code", "Description"],
                        ["1", "orders.detail.state", "OPEN", "열림"],
                        ["2", "orders.status / refunds.status", "DONE", "끝남"],
                        # One key names no collection; a first key no collection of the
                        # sheet's service has binds nowhere.
                        ["3", "status", "X", "어느 컬렉션인지 모름"],
                        ["4", "ghosts.status", "G", "없는 컬렉션"],
                    ],
                )
            ]
        ),
        REF.model_copy(update={"document_id": "codes-doc"}),
    )
    assert sorted({(c.group, c.name) for c in codes.collections}) == [
        ("Shop", "ghosts"),
        ("Shop", "orders"),
        ("Shop", "refunds"),
    ]
    datasets, origins = warehouse(
        {
            "shop_orders": ["_id", "detail_state"],
            "shop_refunds": ["_id", "status"],
            "ledger_orders": ["_id", "status"],
        }
    )
    found, unbound = code_bindings([fields, codes], datasets, origins)
    assert found == {
        ("Shop", "k:detail/k:state", "db.shop_orders", "detail_state"): "exact",
        ("Shop", "k:status", "db.shop_refunds", "status"): "exact",
    }
    # Shop's orders has no status column; Ledger's, which has, is another service's.
    assert sorted(unbound) == [
        ("Shop", "k:status", "unavailable", "원본 경로와 일치하는 컬럼이 없습니다."),
        ("Shop", "k:status", "unavailable", "이 컬렉션에 연결된 데이터셋이 없습니다."),
    ]


def test_a_code_table_wins_over_the_catalog_comment_s_code_list_code_by_code():
    from core.source_context.project import interpreted_catalog

    comment = "DONE = Done; LOST = Lost in transit"
    dataset, origins, tables = source(ROWS)
    tables = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"description": comment}) if c.name == "status" else c
                    for c in t.columns
                ]
            }
        )
        for t in tables
    ]
    material, _ = read_schema(workbook([CODE_SHEET, FIELD_SHEET]), REF)
    context = bind("source", "capture", [material], [dataset], origins)
    context = accept(context, [b.id for b in context.bindings if b.status == "exact"])
    revision = Revision(
        id="r" * 64,
        project_id="project",
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=context,
    )
    catalog = interpreted_catalog(
        Catalog(captured_at=NOW, databases=["db"], tables=tables), revision
    )
    status = {c.name: c for c in catalog.tables[0].columns}["status"]
    assert {code: label.meaning for code, label in status.value_labels.items()} == {
        "DONE": "처리 완료",
        "LOST": "Lost in transit",
        "FAIL": "처리 실패",
        "WAIT": "대기 중",
    }

    snapshot = KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=tables[0].qualified_name,
                source_id="source",
                database="db",
                name=tables[0].name,
                columns=[
                    ColumnKnowledge(name=c.name, type=c.type, source_description=c.description)
                    for c in tables[0].columns
                ],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    applied = apply_context(snapshot, revision)
    known = {c.name: c for c in applied.tables[0].columns}["status"]
    assert {code: label.meaning for code, label in known.value_labels.items()} == {
        "DONE": "처리 완료",
        "LOST": "Lost in transit",
        "FAIL": "처리 실패",
        "WAIT": "대기 중",
    }
    assert known.value_labels["DONE"].display == "완료됨"
