"""A catalog column comment's code list read into the column's value labels
(sources.comment_codes), and shown to the answer prompts with or without a source
context."""

import json
from datetime import UTC, datetime

import pytest

from core.analysis.interpret import evidence, listed_values
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.assemble import assemble
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, ValueLabel
from core.query import direct, intent
from core.query.code_values import _checked
from core.query.firewall import DataScope, visible
from core.query.linking import Bm25, documents
from core.query.prompt_knowledge import description_shown, detail
from core.source_context.project import interpreted_catalog
from core.sources.catalog import Catalog, Column, Table
from core.sources.comment_codes import comment_labels, with_comment_labels

NOW = datetime(2026, 10, 1, tzinfo=UTC)
COMMENT = "Request state: 1 = Pending; 2 = Approved; 3 = Rejected"


def meanings(comment):
    return {code: label.meaning for code, label in comment_labels(comment).items()}


@pytest.mark.parametrize(
    ("comment", "expected"),
    [
        (COMMENT, {"1": "Pending", "2": "Approved", "3": "Rejected"}),
        ("1 = Pending, 2 = Approved", {"1": "Pending", "2": "Approved"}),
        ("1: Pending\n2: Approved", {"1": "Pending", "2": "Approved"}),
        ("1 - Pending / 2 - Approved", {"1": "Pending", "2": "Approved"}),
        ("'A' = Active; 'I' = Inactive", {"A": "Active", "I": "Inactive"}),
        ('"Y": excluded, "N": counted', {"Y": "excluded", "N": "counted"}),
        ("Status (1 = Pending, 2 = Approved)", {"1": "Pending", "2": "Approved"}),
        ("상태 코드 (0=정상, 1=휴면, 9=탈퇴)", {"0": "정상", "1": "휴면", "9": "탈퇴"}),
        (
            "\uff11\uff1a保留、\uff12\uff1a承認、\uff13\uff1a却下",
            {"1": "保留", "2": "承認", "3": "却下"},
        ),
        ("1\uff1d대기\uff1b2\uff1d승인", {"1": "대기", "2": "승인"}),
        ("-1 = unknown; 0 = none", {"-1": "unknown", "0": "none"}),
        # A comma inside one entry's label stays in it.
        (
            "1 = Pending, awaiting review; 2 = Approved",
            {"1": "Pending, awaiting review", "2": "Approved"},
        ),
    ],
)
def test_a_comment_s_code_list_is_read_in_its_formats(comment, expected):
    assert meanings(comment) == expected


@pytest.mark.parametrize(
    "comment",
    [
        "",
        "Request id",
        "1 = Pending",  # one entry is no list
        "Opened 10:30, closed 18:00",  # numbers are no labels
        "type: 1, size: 2",
        "2020 - 2021 - 2022",
        "Format: YYYY-MM-DD",
    ],
)
def test_prose_and_single_assignments_are_no_code_list(comment):
    assert comment_labels(comment) == {}


def test_a_code_given_two_labels_has_none():
    assert meanings("1 = Pending; 1 = Waiting; 2 = Approved; 3 = Rejected") == {
        "2": "Approved",
        "3": "Rejected",
    }


def table(comment=COMMENT):
    return Table(
        database="db",
        name="requests",
        columns=[
            Column(name="request_id", type="string", description="Request id"),
            Column(name="state", type="int", description=comment),
        ],
    )


def catalog():
    return Catalog(captured_at=NOW, databases=["db"], tables=[table()])


def test_the_interpreted_copy_carries_the_labels_and_the_captured_catalog_is_unchanged():
    captured = catalog()
    copy = interpreted_catalog(captured, None)
    assert set(copy.tables[0].columns[1].value_labels) == {"1", "2", "3"}
    assert not copy.tables[0].columns[0].value_labels
    assert not captured.tables[0].columns[1].value_labels
    assert "value_labels" not in captured.model_dump()["tables"][0]["columns"][1]


def test_interpretation_evidence_shows_the_comment_s_labels_and_outcomes():
    jobs = Catalog(
        captured_at=NOW,
        databases=["db"],
        tables=[table("Run result: 0 = Success; 1 = Failed; 2 = Waiting")],
    )
    labelled = with_comment_labels(jobs).tables[0]
    profile = TableProfile(
        database="db",
        table="requests",
        status="profiled",
        columns=[
            ColumnProfile(
                name="state",
                type="int",
                non_null=2,
                distinct=2,
                values_complete=True,
                values=[ValueCount(value="0", count=1), ValueCount(value="2", count=1)],
            )
        ],
    )
    found = evidence(labelled, profile, [], {})
    state = found["columns"][1]
    assert state["value_labels"] == {"0": "Success", "1": "Failed", "2": "Waiting"}
    # The failure code the sample missed is an outcome, and a filter may name it.
    assert state["outcome_values"] == [{"operation": "", "success": ["0"], "failure": ["1"]}]
    assert listed_values(labelled, {c.name: c for c in profile.columns}, "state") == {
        "0",
        "1",
        "2",
    }


def assembled():
    return assemble(
        project_id="project",
        version=1,
        source_id="source",
        run_id="run",
        catalog=catalog(),
        profiles={},
        relationships=[],
        interpretations={},
    )


def test_assembled_knowledge_carries_the_labels_and_keeps_them_through_storage():
    snapshot = assembled()
    state = {c.name: c for c in snapshot.tables[0].columns}["state"]
    assert {code: label.meaning for code, label in state.value_labels.items()} == {
        "1": "Pending",
        "2": "Approved",
        "3": "Rejected",
    }
    again = KnowledgeSnapshot.model_validate_json(snapshot.model_dump_json())
    assert again.tables[0].columns[1].value_labels == state.value_labels


def knowledge(*, context: bool, role="code", labels=None):
    labels = (
        labels
        if labels is not None
        else {
            code: ValueLabel(meaning=meaning)
            for code, meaning in {"1": "Pending", "2": "Approved", "3": "Rejected"}.items()
        }
    )
    return KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.requests",
                source_id="source",
                database="db",
                name="requests",
                role="event",
                columns=[
                    ColumnKnowledge(
                        name="request_id",
                        type="string",
                        role="identifier",
                        description="요청 ID",
                    ),
                    ColumnKnowledge(
                        name="state",
                        type="int",
                        role=role,
                        description="요청 처리 상태 코드",
                        source_description=COMMENT,
                        value_labels=labels,
                    ),
                ],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        source_context={"source": "r" * 64} if context else {},
    )


def column_of(catalog_json, name="state"):
    return next(c for t in catalog_json["tables"] for c in t["columns"] if c["name"] == name)


@pytest.mark.parametrize("context", [False, True])
def test_answer_prompts_show_a_code_column_s_description_and_labels_with_or_without_context(
    context,
):
    snapshot = knowledge(context=context)
    for written in (intent.catalog(snapshot), direct.catalog(snapshot)):
        state = column_of(written)
        assert state["description"] == "요청 처리 상태 코드"
        assert state["value_labels"] == {"1": "Pending", "2": "Approved", "3": "Rejected"}
        # Other columns' descriptions only where a source context describes the source.
        assert ("description" in column_of(written, "request_id")) is context


def test_a_column_neither_coded_nor_labelled_shows_no_description_without_context():
    snapshot = knowledge(context=False, role="attribute", labels={})
    column = snapshot.tables[0].columns[1]
    assert description_shown(snapshot, snapshot.tables[0], column) == {}


def test_a_question_saying_a_label_finds_the_column_and_keeps_its_labels_and_checks_codes():
    snapshot = knowledge(context=False)
    ranked = Bm25(documents(snapshot)).rank("Rejected 요청은 몇 건?")
    assert ranked[0][0] == "db.requests" and ranked[0][1] > 0
    shown = detail(snapshot, ["db.requests"], "Rejected 요청은 몇 건?", compact=True)
    state = {c.name: c for c in shown.tables[0].columns}["state"]
    assert set(state.value_labels) == {"1", "2", "3"}
    written = json.dumps(intent.catalog(shown), ensure_ascii=False)
    assert "요청 처리 상태 코드" in written and "Rejected" in written
    assert _checked(snapshot, "db.requests", "state", "3", "")
    assert not _checked(snapshot, "db.requests", "state", "7", "")


def test_a_scoped_reader_sees_a_visible_code_column_s_labels_and_never_a_denied_one():
    snapshot = knowledge(context=False)
    allowed = visible(snapshot, DataScope(tables=frozenset({"db.requests"})))
    assert "Pending" in json.dumps(direct.catalog(allowed), ensure_ascii=False)
    denied = visible(
        snapshot,
        DataScope(
            tables=frozenset({"db.requests"}), denied_columns=frozenset({"db.requests.state"})
        ),
    )
    for written in (intent.catalog(denied), direct.catalog(denied)):
        text = json.dumps(written, ensure_ascii=False)
        assert "Pending" not in text and "요청 처리 상태 코드" not in text


def test_key_value_metadata_in_a_comment_is_no_code_list_where_the_column_holds_none():
    """ "Format: YYYY-MM-DD; Source: CRM" reads as two codes and their labels; the column
    holds dates, none of them: no list (review F33). A list of codes the column holds
    stays, kept to those it holds where its values are all known."""
    from core.sources.comment_codes import comment_labels

    def read(comment, observed=None, complete=False):
        return {k: v.meaning for k, v in comment_labels(comment, observed, complete).items()}

    metadata = "Format: YYYY-MM-DD; Source: CRM"
    assert read(metadata) == {"Format": "YYYY-MM-DD", "Source": "CRM"}  # no profile at hand
    assert read(metadata, {"2026-10-01", "2026-10-02"}, True) == {}
    assert read("FK: vendor.vendor_id; PK: id", {"101", "102"}, False) == {}
    codes = "1 = Pending; 2 = Approved; 3 = Rejected"
    assert read(codes, {"1", "2"}, True) == {"1": "Pending", "2": "Approved"}
    assert read(codes, {"1"}, False) == {"1": "Pending", "2": "Approved", "3": "Rejected"}
