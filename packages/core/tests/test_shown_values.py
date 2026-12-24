"""How a result's group values are shown: a code column with value labels (a code
table's, a comment code list's, a document's) has its label beside each code, and a
group of no value (NULL or empty) is shown as "(값 없음)" and said in the notes, never a
blank cell; on the QuerySpec path and on a written SQL's result alike. A document's code
list is attached as the column's value labels, cited, only where nothing else labels it."""

from datetime import date

from test_query import FakeModel
from test_query_semantics import column, on_duck, snapshot, table

from core.analysis.athena import QueryResult
from core.knowledge.definition_structure import CodeLabel, StructuredDefinition, within
from core.knowledge.document_definitions import DocumentDefinition, with_document_labels
from core.knowledge.model import KnowledgeSnapshot, ValueLabel
from core.query.answer import answer
from core.query.asked_words import READER
from core.query.shown_values import NO_VALUE, label_identifier, label_name, shown
from core.query.spec import Dimension, Measure, QuerySpec

# Synthetic: a purchase order's state code and its product's category.
ORDERS = table(
    "shop.po",
    [
        column("po_id", "string", "identifier"),
        column("state_cd", "string", "code", label="상태코드"),
        column("category", "string", "attribute", label="카테고리"),
        column("qty", "double", "measure", label="수량"),
    ],
)
STATES = {"1": "승인 대기", "4": "완료"}
ROWS = {
    "shop.po": [
        ("a", "4", "부품", 2.0),
        ("b", "4", None, 3.0),
        ("c", "1", "부품", 5.0),
        ("d", "1", None, 7.0),
    ]
}


def labelled(labels: dict[str, str] | None = STATES) -> KnowledgeSnapshot:
    labels = labels or {}
    state = column(
        "state_cd",
        "string",
        "code",
        label="상태코드",
        value_labels={v: ValueLabel(meaning=m) for v, m in labels.items()},
    )
    columns = [state if c.name == "state_cd" else c for c in ORDERS.columns]
    return snapshot([ORDERS.model_copy(update={"columns": columns})])


def asked(data: KnowledgeSnapshot, by: str, label: str):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="shop.po", aggregation="count", label="건수")],
        dimensions=[Dimension(table="shop.po", column=by, label=label)],
    )
    return answer(
        f"{label}별 건수",
        data,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=on_duck(data, ROWS),
        today=date(2026, 10, 22),
    )


def test_a_code_with_value_labels_shows_its_label_beside_it():
    result = asked(labelled(), "state_cd", "상태코드")
    assert result.status == "answered", result.message
    assert result.columns == ["상태코드", "상태코드 이름", "건수"]
    assert sorted(map(tuple, result.rows)) == [("1", "승인 대기", "2"), ("4", "완료", "2")]


def test_the_label_s_header_is_said_in_the_question_s_language():
    data = labelled()
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="shop.po", aggregation="count", label="Orders")],
        dimensions=[Dimension(table="shop.po", column="state_cd", label="Order state")],
    )
    result = answer(
        "Orders by order state",
        data,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=on_duck(data, ROWS),
        today=date(2026, 10, 22),
    )
    assert result.status == "answered", result.message
    assert result.columns == ["Order state", "Order state name", "Orders"]


def test_an_added_header_follows_the_reader_s_language():
    for language, name, which in [
        ("ko", "국가 이름", "국가 식별자"),
        ("en", "Country name", "Country identifier"),
        ("ja", "Countryの名前", "Countryの識別子"),
    ]:
        reading = READER.set(language)
        try:
            label = "국가" if language == "ko" else "Country"
            assert (label_name(label), label_identifier(label)) == (name, which)
        finally:
            READER.reset(reading)


def test_labels_that_are_each_their_own_code_are_shown_as_no_labels():
    # An enum's members listed as its labels ('1' labelled '1') name nothing: no column
    # repeating the codes as their names. One label saying more keeps the list.
    result = asked(labelled({"1": "1", "4": " 4 "}), "state_cd", "상태코드")
    assert result.columns == ["상태코드", "건수"]
    kept = asked(labelled({"1": "1", "4": "완료"}), "state_cd", "상태코드")
    assert kept.columns == ["상태코드", "상태코드 이름", "건수"]
    assert sorted(map(tuple, kept.rows)) == [("1", "1", "2"), ("4", "완료", "2")]


def test_a_code_with_no_labels_is_shown_as_it_is():
    result = asked(snapshot([ORDERS]), "state_cd", "상태코드")
    assert result.columns == ["상태코드", "건수"]


def test_a_group_of_no_value_is_shown_and_said_never_blank():
    result = asked(snapshot([ORDERS]), "category", "카테고리")
    assert result.status == "answered", result.message
    assert sorted(map(tuple, result.rows)) == [(NO_VALUE, "2"), ("부품", "2")]
    said = [n for n in result.notes if n.code == "group.no_value"]
    assert len(said) == 1 and said[0].params["column"] == "카테고리"
    assert not any(n.code == "group.no_value" for n in asked(labelled(), "state_cd", "s").notes)


def test_a_written_sqls_groups_are_shown_the_same_way():
    found = QueryResult(
        columns=["state", "category", "n"],
        rows=[["4", None, "3"], ["1", "", "2"], ["4", "부품", "1"]],
        scanned_bytes=0,
        types=("varchar", "varchar", "bigint"),
    )
    sql = (
        "SELECT p.state_cd AS state, p.category, count(*) AS n "
        "FROM shop.po p GROUP BY p.state_cd, p.category"
    )
    result, notes = shown(labelled(), sql, found)
    assert result.columns == ["state", "state 이름", "category", "n"]
    assert result.types == ("varchar", "varchar", "varchar", "bigint")
    assert result.rows == [
        ["4", "완료", NO_VALUE, "3"],
        ["1", "승인 대기", NO_VALUE, "2"],
        ["4", "완료", "부품", "1"],
    ]
    assert [n.code for n in notes] == ["group.no_value"]
    # A measure's NULL is no group: left as it is; an ungrouped SELECT is not changed.
    total = QueryResult(columns=["n"], rows=[[None]], scanned_bytes=0)
    assert shown(labelled(), "SELECT sum(qty) AS n FROM shop.po", total) == (total, [])
    some = QueryResult(columns=["category", "n"], rows=[[None, "3"]], scanned_bytes=0)
    by_place, _ = shown(labelled(), "SELECT category, count(*) FROM shop.po GROUP BY 1", some)
    assert by_place.rows == [[NO_VALUE, "3"]]


def coded(**update) -> DocumentDefinition:
    structure = StructuredDefinition(
        mapped=True,
        code_labels=[
            CodeLabel(table="shop.po", column="state_cd", value=v, label=m)
            for v, m in STATES.items()
        ],
    )
    return DocumentDefinition(
        word="구매 오더 상태",
        meaning="1=승인 대기, 4=완료",
        document_id="d1",
        document_name="구매 업무 매뉴얼.pdf",
        citations=["document:d1#analysis-1/segment-3"],
        usable=True,
        structure=structure.model_dump(mode="json"),
        **update,
    )


def holding(data: KnowledgeSnapshot, *held: DocumentDefinition) -> KnowledgeSnapshot:
    data._document_definitions = list(held)
    return data


def test_a_documents_code_list_labels_a_column_nothing_else_labels_and_is_cited():
    data = with_document_labels(holding(snapshot([ORDERS]), coded()))
    state = next(c for c in data.table("shop.po").columns if c.name == "state_cd")
    assert {v: label.meaning for v, label in state.value_labels.items()} == STATES
    assert data._document_labels == {"shop.po.state_cd": "구매 업무 매뉴얼.pdf"}
    result = asked(data, "state_cd", "상태코드")
    assert ("4", "완료", "2") in map(tuple, result.rows)
    cited = [n for n in result.notes if n.code == "value.document_labels"]
    assert len(cited) == 1 and cited[0].params["document"] == "구매 업무 매뉴얼.pdf"


def _names(document: str, **names: str) -> DocumentDefinition:
    labels = [
        CodeLabel(table="shop.po", column="state_cd", value=v.lstrip("_"), label=m)
        for v, m in names.items()
    ]
    structure = StructuredDefinition(mapped=True, code_labels=labels).model_dump(mode="json")
    return coded().model_copy(
        update={"document_id": document, "document_name": document, "structure": structure}
    )


def test_a_code_two_documents_name_apart_is_shown_by_both_and_each_code_s_document_is_said():
    """The second document's name of a code was dropped, and its other codes were said to be
    the first's (2026-12-24)."""
    first = _names("settling.md", _1="정산 중", _2="승인", _3="보류")
    second = _names("closing.md", _1="반려", _2="승인 완료", _3="On hold", _4="마감 완료")
    data = with_document_labels(holding(snapshot([ORDERS]), first, second))
    state = next(c for c in data.table("shop.po").columns if c.name == "state_cd")
    assert {v: x.display for v, x in state.value_labels.items()} == {
        "1": "정산 중 / 반려",
        # The same words with more of them, and another language's: one name, the first's.
        "2": "승인",
        "3": "보류",
        "4": "마감 완료",
    }
    assert state.value_labels["1"].meaning == "정산 중 (settling.md) / 반려 (closing.md)"
    assert state.value_labels["2"].meaning == "승인"
    assert data._document_labels == {"shop.po.state_cd": "settling.md, closing.md"}
    # One saying nothing the first does not is not said to have given a label.
    same = _names("copy.md", _1="정산 중", _2="승인")
    data = with_document_labels(holding(snapshot([ORDERS]), first, same))
    assert data._document_labels == {"shop.po.state_cd": "settling.md"}


def test_a_code_is_called_what_its_documents_list_calls_it_whatever_is_said_of_its_rows():
    """2026-12-24: a word's definition, once read as its code, called the code by the
    sentence the document says of it, and a list that repeats the codes hid what the
    definitions say of them; whichever was held first."""
    said = _names("desk.md", _4="물건이 다 들어와 더 고칠 것이 없는 상태")
    listed = _names("desk.md", _1="승인 대기", _4="완료")

    def shown_of(*held: DocumentDefinition) -> dict[str, tuple[str, str]]:
        data = with_document_labels(holding(snapshot([ORDERS]), *held))
        state = next(c for c in data.table("shop.po").columns if c.name == "state_cd")
        return {v: (x.display, x.meaning) for v, x in state.value_labels.items()}

    for held in ((said, listed), (listed, said)):
        assert shown_of(*held)["4"] == ("완료", "완료")
    # Alone, what it says is what the code is called.
    assert shown_of(said)["4"][0].startswith("물건이 다 들어와")
    # A list that calls the codes by themselves: shown so, what is said of them the meaning.
    plain = _names("desk.md", _1="1", _4="4")
    for held in ((said, plain), (plain, said)):
        assert shown_of(*held) == {
            "1": ("1", "1"),
            "4": ("4", "물건이 다 들어와 더 고칠 것이 없는 상태"),
        }
        data = with_document_labels(holding(snapshot([ORDERS]), *held))
        assert asked(data, "state_cd", "상태코드").columns == ["상태코드", "건수"]


def test_a_name_written_beside_its_code_comes_before_what_a_sentence_was_read_to():
    """2026-12-24: a handbook's rule stands before its table of the codes and is read to be of
    them, and its clauses were what the codes were called."""
    listed = _names("desk.md", _1="승인 대기", _4="완료")
    clauses = {"_1": "the desk has yet to agree", "_4": "the goods have all come in"}
    said = " or ".join(clauses.values())
    rule = _names("desk.md", **clauses).model_copy(update={"meaning": f"Orders are kept: {said}."})

    def names_of(*held: DocumentDefinition) -> dict[str, str]:
        data = with_document_labels(holding(snapshot([ORDERS]), *held))
        state = next(c for c in data.table("shop.po").columns if c.name == "state_cd")
        return {v: x.display for v, x in state.value_labels.items()}

    for held in ((rule, listed), (listed, rule)):
        assert names_of(*held) == {"1": "승인 대기", "4": "완료"}
    # A code the table has not is called what the rule says; alone, so is each.
    assert names_of(rule, _names("desk.md", _1="승인 대기", _2="보류")) == {
        "1": "승인 대기",
        "2": "보류",
        "4": clauses["_4"],
    }
    assert names_of(rule) == {v.lstrip("_"): m for v, m in clauses.items()}


def test_a_column_labelled_already_keeps_its_own_labels():
    own = labelled({"1": "대기", "4": "종료"})
    data = with_document_labels(holding(own, coded()))
    state = next(c for c in data.table("shop.po").columns if c.name == "state_cd")
    assert state.value_labels["4"].meaning == "종료" and data._document_labels == {}
    assert not any(
        n.code == "value.document_labels" for n in asked(data, "state_cd", "상태코드").notes
    )


def test_a_code_list_on_a_column_the_catalog_has_not_is_not_mapped():
    found = StructuredDefinition(
        mapped=True,
        code_labels=[CodeLabel(table="shop.po", column="status", value="1", label="대기")],
    )
    assert not within(snapshot([ORDERS]), ["shop.po"], found).mapped


def test_a_documents_names_in_the_askers_language_are_shown_beside_the_catalogs():
    # The catalog's labels in English, one code more than the document names, and the
    # document naming one the catalog has not: the catalog says which codes there are.
    own = labelled({"1": "Pending", "2": "Approved", "4": "Complete"})
    held = coded().model_copy(
        update={
            "structure": StructuredDefinition(
                mapped=True,
                table="shop.po",
                code_labels=[
                    CodeLabel(table="shop.po", column="state_cd", value=v, label=m)
                    for v, m in {"1": "승인 대기", "4": "완료", "9": "폐기"}.items()
                ],
            ).model_dump(mode="json")
        }
    )
    korean = with_document_labels(holding(own, held), "상태코드별 건수")
    state = next(c for c in korean.table("shop.po").columns if c.name == "state_cd")
    shown = {v: label.display for v, label in state.value_labels.items()}
    assert shown == {"1": "승인 대기 (Pending)", "2": "", "4": "완료 (Complete)"}
    assert state.value_labels["4"].meaning == "Complete"  # the catalog's stays its meaning
    result = asked(korean, "state_cd", "상태코드")
    assert sorted(map(tuple, result.rows)) == [
        ("1", "승인 대기 (Pending)", "2"),
        ("4", "완료 (Complete)", "2"),
    ]
    [said] = [n for n in result.notes if n.code.startswith("value.document")]
    assert said.code == "value.document_names" and said.params["document"] == "구매 업무 매뉴얼.pdf"
    # Asked in the catalog's language: its own labels, no document's.
    english = with_document_labels(holding(own, held), "orders by state")
    assert english._document_labels == {}
    assert next(c for c in english.table("shop.po").columns if c.name == "state_cd") == next(
        c for c in own.table("shop.po").columns if c.name == "state_cd"
    )
