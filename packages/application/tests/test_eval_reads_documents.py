"""An evaluation's case is read with the documents as a person's question is
(QuestionRunner.read_with): a code label a document gives the store number is on
the snapshot the case and each of its parts are asked with. Before, the evaluation asked
with the bare knowledge and measured none of the documents' definitions."""

from application.questions.evaluation import CaseResult, EvalCase, _compound
from application.questions.question_runner import QuestionRunner
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

from .test_eval_after_pick import DAY, answered, gold_part

TABLE = "table_" + "a" * 32
GANGNAM = DocumentDefinition(
    word="강남점",
    meaning="강남점: 매장 store_id 1",
    document_id="doc",
    usable=True,
    structure={
        "mapped": True,
        "code_labels": [{"table": TABLE, "column": "store_id", "value": "1", "label": "강남점"}],
    },
)


def snapshot() -> KnowledgeSnapshot:
    found = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at="2026-11-27T00:00:00Z",
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=TABLE,
                database="shop",
                name="store",
                source_id="s",
                columns=[ColumnKnowledge(name="store_id", type="bigint", values=["1", "2"])],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    found._document_definitions = [GANGNAM]
    return found


def labels(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    column = snapshot.tables[0].columns[0]
    return {code: label.meaning for code, label in column.value_labels.items()}


class Runner:
    split_questions = True
    # The product's own reading of a question's documents.
    read_with = QuestionRunner.read_with
    _with_named_rules = QuestionRunner._with_named_rules
    named_rules = None

    def __init__(self):
        self.read: list[tuple[str, dict[str, str]]] = []
        self.terms: list[list[str]] = []

    def pin(self, project_id, snapshot, day):
        return None

    def ask(self, project_id, text, snapshot, *, pins, split=True, part=False, chosen=()):
        self.read.append((text, labels(snapshot)))
        self.terms.append([t.term for t in snapshot.terms])
        if not part:
            from core.query.answer import Answer

            return Answer(
                question=text,
                status="split",
                parts=["강남점 매출", "판교점 매출"],
                knowledge_version=1,
            )
        return answered(text, "7")


def test_a_case_and_its_parts_are_asked_with_the_documents_labels():
    runner = Runner()
    case = EvalCase(
        id="c",
        question="강남점 매출과 판교점 매출",
        as_of=DAY,
        parts=[gold_part("SELECT 7", "7"), gold_part("SELECT 8", "7")],
    )
    start = CaseResult(id="c", question=case.question, tags=[], status="failed", match=False)
    _compound(runner, "p", snapshot(), case, start, DAY)
    assert runner.read[0] == ("강남점 매출과 판교점 매출", {"1": "강남점"})
    assert [text for text, _ in runner.read[1:]] == ["강남점 매출", "판교점 매출"]
    assert all(found == {"1": "강남점"} for _, found in runner.read[1:])


def test_a_case_naming_a_document_is_read_with_its_rules_as_a_persons_question_is():
    rules = DocumentDefinition(
        word="매장 정산 규정",
        meaning="정산은 매장마다 따로 한다.",
        document_id="d",
        rules=1,
        read_as_words=True,
    )
    runner = Runner()
    runner.named_rules = lambda _project, _snapshot, question: [rules] if "규정" in question else []
    question = "매장 정산 규정에 따른 매출"
    case = EvalCase(id="c", question=question, as_of=DAY, parts=[gold_part("SELECT 7", "7")] * 2)
    start = CaseResult(id="c", question=question, tags=[], status="failed", match=False)
    _compound(runner, "p", snapshot(), case, start, DAY)
    assert runner.terms == [["매장 정산 규정"], [], []]


def test_a_case_names_its_ask_back_tables_as_its_reader_does_and_is_read_in_ids():
    """A gold allows asking back between "shop.store" tables, as a person names them; the
    knowledge's answers offer table ids (scoped identifiers): read in ids, the ask-back
    is the case's, and the table it picks is one the answer offered."""
    from application.questions.evaluation import clarified, in_ids

    case = EvalCase(
        id="c",
        question="매장 수",
        gold_sql="SELECT 1",
        clarify_acceptable=['"shop"."store"', "shop.other"],
        clarify_answer="SHOP.store",
    )
    read = in_ids(snapshot(), case)
    assert read.clarify_acceptable == [TABLE, "shop.other"]
    assert read.clarify_answer == TABLE
    assert clarified(read, [TABLE]) and not clarified(case, [TABLE])
    # A case naming no ask-back is read as it is.
    plain = EvalCase(id="d", question="q", gold_sql="SELECT 1")
    assert in_ids(snapshot(), plain) is plain
