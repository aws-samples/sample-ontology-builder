"""What a document says of a column by the column's own name, as each person's question is shown
it (core/knowledge/columns_told.told_in_view, on what question_runner.snapshot gives them):
beside the column in the catalog the question is written with, of the documents they may read
and the columns they see alone, and kept with the answer as what it was read with. Made-up
belts, the lines of their manual in the three languages."""

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from application.projects.source_store import InMemorySourceRepository
from application.questions import answer_scope
from application.questions.conversation_state import with_documents
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import AnsweredScope, InMemoryQuestionRepository, Question
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query import direct, intent
from core.query.answer import Answer
from core.query.definitions_read import changes, read_with
from core.query.firewall import EVERYTHING, DataScope
from core.query.prompt_knowledge import detail

NOW = datetime(2026, 12, 2, tzinfo=UTC)
CHECKS, FLOORS = "dw.checks", "dw.floors"
# A person of the checks alone, granted the manual.
SCOPE = DataScope(tables=frozenset({CHECKS}), documents=frozenset({"document:manual"}))
NOISE = {
    "en": "`nz_lv`: how loud the belt ran. 9: nobody listened.",
    "ko": "`nz_lv`: 벨트 소리의 크기. 9는 아무도 듣지 않음.",
    "ja": "`nz_lv`：ベルトの音の大きさ。9は誰も聞いていない。",  # noqa: RUF001
}
SAYS = NOISE["en"]


def table(id_: str, *columns: str) -> TableKnowledge:
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_,
        database=database,
        name=name,
        source_id="s",
        columns=[ColumnKnowledge(name=c, type="bigint", role="measure") for c in columns],
    )


def plant(*floors: str) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[table(CHECKS, "check_id", "nz_lv", "rn_ct"), table(FLOORS, "floor_id", *floors)],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def line(says: str = SAYS, name: str = "nz_lv", **more) -> DocumentDefinition:
    read = {"mapped": True, "table": CHECKS, "column": name}
    of = {"document_id": "manual", "document_name": "manual.md", "candidate_id": f"c-{name}"}
    given = {"word": name, "meaning": "-", "quotes": [says], "structure": read, "usable": True}
    return DocumentDefinition.model_validate(of | given | more)


def asked(
    held: list[DocumentDefinition],
    scope: DataScope = EVERYTHING,
    whole: KnowledgeSnapshot | None = None,
    question: str = "How many checks?",
) -> KnowledgeSnapshot:
    """The knowledge a person's question is written with, as the runner reads it."""

    def unused(*_args, **_kwargs):
        pytest.fail("reading the knowledge asks no model and runs no query")

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    data = whole or plant()
    publish_version(artifacts, versions, data, origin="t", applied="automatic", replaces=None)
    runner = QuestionRunner(
        InMemoryQuestionRepository(),
        versions,
        artifacts,
        InMemorySourceRepository(),
        "unused",
        model_client=unused,
        query_factory=unused,
        definitions=lambda _project: held,
    )
    return with_documents(runner.snapshot("p", scope=scope), question)


def catalogs(view: KnowledgeSnapshot) -> list[str]:
    """Every catalog a question may be written with."""
    return [intent.fitted_catalog(view).text, direct.fitted_catalog(view).text]


@pytest.mark.parametrize("language", NOISE)
def test_a_question_is_shown_what_a_document_says_of_a_column_beside_it(language):
    says = NOISE[language]
    view = asked([line(says)])
    shown = json.dumps([{"document": "manual.md", "says": says}], ensure_ascii=False)
    for text, before in zip(catalogs(view), catalogs(asked([])), strict=True):
        assert text.count(f', "document_says": {shown}') == 1
        assert text.replace(f', "document_says": {shown}', "") == before
    # It is the person's and the question's: nothing of it is stored or sent with the knowledge,
    # nor left on the definition its registry holds.
    assert view.model_dump_json() == asked([]).model_dump_json()
    held = line(says)
    assert asked([held])._document_columns and held._of_column is None


def test_who_may_not_open_the_document_is_shown_none_of_it():
    view = asked([line()], SCOPE)
    assert view._document_columns == {f"{CHECKS}.nz_lv": [{"document": "manual.md", "says": SAYS}]}
    # Kept from part of the data they are told it is a document's, and not which.
    for text in catalogs(view):
        assert '"document_says": [{"document": "a document"' in text and SAYS in text
        assert "manual" not in text
    for scope in (
        replace(SCOPE, documents=frozenset({"document:notes"})),
        replace(SCOPE, denied_columns=frozenset({f"{CHECKS}.nz_lv"})),
        replace(SCOPE, tables=frozenset({FLOORS})),
    ):
        kept = asked([line()], scope)
        assert kept._document_columns == {}
        assert not any("listened" in text or "document_says" in text for text in catalogs(kept))


def test_a_namesake_kept_from_a_person_is_still_one():
    """The manual's line may be of either: that the person sees one of the two tells nothing."""
    whole = plant("nz_lv")
    assert asked([line()], SCOPE, whole)._document_columns == {}
    assert asked([line()], EVERYTHING, whole)._document_columns == {}


def test_a_view_made_again_holds_nothing_of_the_one_before():
    view = asked([line()])
    codes = [{"table": CHECKS, "column": "rn_ct", "value": "1", "label": "Once"}]
    for held in ([], [line(name="rn_ct", structure={"mapped": True, "code_labels": codes})]):
        again = view.model_copy()
        again._document_definitions = held
        assert with_documents(again, "How many checks?")._document_columns == {}


def test_a_catalog_cut_to_the_question_keeps_the_column_a_document_says_it_of():
    """By the document's words a question finds the column its name and its label do not say."""
    many = plant()
    many.tables[0].columns[1:1] = [
        ColumnKnowledge(name=f"c{n}_x", type="bigint", role="measure") for n in range(3)
    ]
    held = [line(), line("`rn_ct`: rounds run.", "rn_ct")]
    view = asked(held, whole=many)
    cut = detail(view, [CHECKS], "How loud was it where nobody listened?", compact=True)
    assert "nz_lv" in {c.name for c in cut.tables[0].columns}
    assert [*cut._document_columns] == [f"{CHECKS}.nz_lv"]
    assert [*view._document_columns] == [f"{CHECKS}.nz_lv", f"{CHECKS}.rn_ct"]
    # One that nobody asks of is shown, where it is, as its description is: without.
    whole = detail(view, [CHECKS], "Checks?")
    assert "nz_lv" in {c.name for c in whole.tables[0].columns} and whole._document_columns == {}


def test_an_answer_written_with_it_is_shown_to_nobody_who_may_not_open_the_document():
    view = asked([line()])
    held, sql = view._document_definitions, f"SELECT count(*) AS n FROM {CHECKS}"
    read = read_with(view, held, "How many checks?", sql)
    assert [key.partition("#")[0] for key in read] == ["manual"]
    assert read_with(view, held, "How many floors?", f"SELECT count(*) AS n FROM {FLOORS}") == {}
    answer = Answer(
        question="-", status="answered", sql=sql, columns=["n"], rows=[["7"]],
        knowledge_version=1, document_definitions=read,
    )  # fmt: skip
    question = Question(
        id="q", project_id="p", conversation_id="c", question="How many checks?",
        asked_by="vera", asked_at=NOW, status="answered", answer=answer,
        answered_within=AnsweredScope.of(EVERYTHING),
    )  # fmt: skip
    names = answer_scope.QuestionReads(str, dict, lambda _version, _scope: False)
    assert answer_scope.within_scope(question, SCOPE, names).answer is not None
    kept = replace(SCOPE, documents=frozenset())
    served = answer_scope.within_scope(question, kept, names)
    assert served.answer is None and served.withheld == answer_scope.SOURCE


def test_a_confirmed_case_is_held_to_the_words_of_its_question_and_not_to_a_columns_line():
    view, sql = asked([line()]), f"SELECT avg(nz_lv) AS n FROM {CHECKS}"
    other = asked([line(meaning="Noise in decibels.")])
    question = "How loud were the checks?"
    then, now = (read_with(v, v._document_definitions, question, sql) for v in (view, other))
    assert then != now and changes(then, now) == changes({}, now) == changes(then, {}) == ("", [])
    # A question that says the name says the word the document defines, as before.
    then, now = (
        read_with(v, v._document_definitions, "The average nz_lv?", sql) for v in (view, other)
    )
    assert changes(then, now) == ("definition_changed", ["manual#c-nz_lv"])
