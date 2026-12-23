"""A document a question names stands for every rule it states, as written
(core/documents/rule_sets.py): never for some of them, nor where the name is the knowledge's
own of something else; and a spec computes them all or is sent on. Synthetic documents."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
    GeneratedSpan,
    Segment,
)
from core.documents.rule_sets import (
    MOST_CHARACTERS,
    named_in,
    names_of,
    pages_of_rules,
    rule_set,
)
from core.knowledge.document_definitions import DocumentDefinition, formulas
from core.knowledge.model import Concept, MetricKnowledge, TermKnowledge
from core.query.definition_choice import (
    document_terms,
    formula_repair,
    uncomputed_formulas,
    used_definition_notes,
    words_to_find_by,
)
from core.query.spec import Condition, Measure, QuerySpec

NOW = datetime(2026, 12, 23, tzinfo=UTC)
LOANS = table(
    "lib.loans",
    [
        column("loan_id", "string", "identifier"),
        column("late_days", "int", "measure"),
        column("fee_waived", "string", "code", values=["Y", "N"]),
    ],
)
KNOWN = snapshot([LOANS])
PAGE = """Late Return Rules
Second edition, version 7

Count a loan as late when late_days is over 14.
Leave out a loan whose fee_waived is Y.

Group A: loans of adults. Weigh each by 0.5
of its days. Other loans weigh nothing.

Printed for staff."""
RULES = ("Count a loan as late when late_days is over 14.", "Weigh each by 0.5\nof its days.")
ASKED = "Which loans are late under our Late Return Rules?"


def _document(name: str = "late-return-rules.txt", title: str = "", **extra) -> Document:
    source = DocumentSource(collection_id="c", import_id="i", path=name, title=title)
    return Document(
        **{
            "id": "d1",
            "project_id": "p",
            "name": name,
            "media_type": "text/plain",
            "uploaded_by": "u",
            "uploaded_at": NOW,
            "analysis_version": 3,
            "source": source if title else None,
            **extra,
        }
    )


def _read(*pages: tuple[str, tuple[str, ...]], kind: str = "rule"):
    """The pages of a document and its analysis, stating what each page's quotes say."""
    segments = {i: Segment(index=i, kind="section", text=text) for i, (text, _) in enumerate(pages)}
    quoted = [
        Evidence(segment=i, quote=q, start=text.index(q), end=text.index(q) + len(q))
        for i, (text, quotes) in enumerate(pages)
        for q in quotes
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="d1",
        version=3,
        created_at=NOW,
        model="synthetic",
        prompt_version="test",
        statements=[
            DocumentStatement(id=f"s{i}", kind=kind, text=e.quote, evidence=e)
            for i, e in enumerate(quoted)
        ],
    )
    return analysis, segments


def _rules(document: Document | None = None) -> DocumentDefinition:
    analysis, segments = _read((PAGE, RULES))
    document = document or _document()
    [name] = names_of(document)
    found = rule_set(name, document, analysis, segments)
    assert found is not None
    return formulas(KNOWN, found)


def _held():
    known = KNOWN.model_copy()
    known._document_definitions = [_rules()]
    return known


@pytest.mark.parametrize(
    ("name", "title", "names"),
    [
        ("evidence-backup_policy_v2.txt", "", ["evidence backup policy"]),
        ("2026 Late Return Rules v1.2.docx", "", ["Late Return Rules"]),
        ("정산정책_v3.docx", "", ["정산정책"]),
        ("rules-9.md", "Late Return Rules", ["Late Return Rules"]),
        ("late-return-rules.txt", "late return rules", ["late return rules"]),
        # One word anyone may say of something else.
        ("policy.txt", "", []),
        ("정책.docx", "", []),
        ("2026-12-01.pdf", "", []),
    ],
)
def test_a_document_is_called_by_its_file_s_name_or_its_title(name, title, names):
    assert names_of(_document(name, title)) == names


def test_a_question_names_a_document_by_its_whole_name():
    document = _document()
    assert named_in(KNOWN, [document], ASKED) == [("late return rules", document)]
    for said in ("Which loans are late under our rules?", "Which rules return late?"):
        assert named_in(KNOWN, [document], said) == []
    # Spaced either way, a particle after it, in a script that writes its words together.
    korean = _document("연체 반납 규정_v2.docx")
    assert named_in(KNOWN, [korean], "연체반납규정에 따라 연체 건수는?")
    # One not published yet has no rules to read.
    assert named_in(KNOWN, [_document(analysis_version=None)], ASKED) == []


@pytest.mark.parametrize(
    "holds",
    [
        {
            "metrics": [
                MetricKnowledge(
                    id="lib.loans.late",
                    name="late_return_rules",
                    label="Late return rules",
                    table="lib.loans",
                    aggregation="count",
                    target_column=None,
                    time_column=None,
                )
            ]
        },
        {
            "terms": [
                TermKnowledge(
                    term="Late Return Rules",
                    meaning="what staff follow",
                    source="term",
                    added_by="u",
                    added_at=NOW,
                )
            ]
        },
        {"tables": [LOANS.model_copy(update={"label": "Late return rules"})]},
        {"concepts": [Concept(name="rules", label="Rules", synonyms=["late return rules"])]},
        # A synonym of two concepts, which stands for neither (canonical).
        {
            "concepts": [
                Concept(name=name, label=name, synonyms=["late return rules"])
                for name in ("rules", "penalties")
            ]
        },
    ],
)
def test_a_name_the_knowledge_holds_is_what_a_question_asks_of_not_by(holds):
    assert named_in(KNOWN.model_copy(update=holds), [_document()], ASKED) == []


def test_its_meaning_is_the_document_from_its_first_rule_to_its_last_as_written():
    found = _rules()
    assert found.meaning.startswith("Count a loan as late when late_days is over 14.")
    # The rule between them, which the analysis did not list, and the name of the next.
    assert "Leave out a loan whose fee_waived is Y." in found.meaning
    assert "Group A: loans of adults. Weigh each by 0.5\nof its days. Other loans" in found.meaning
    # Neither its title nor what is said after its last rule's paragraph.
    assert "version 7" not in found.meaning and "Printed" not in found.meaning
    assert (found.word, found.rules, found.read_as_words) == ("late return rules", 2, True)
    assert found.citations == ["document:d1#analysis-3/segment-0"]
    assert found.quotes == list(RULES)
    assert found.named == [("lib.loans", "late_days"), ("lib.loans", "fee_waived")]


def test_what_a_rule_is_of_is_read_with_it_where_its_analysis_quotes_only_the_rule():
    """ "Plan A: use pattern similarity (patsim). Score it ..." quoted from its "Score it"."""
    text = f"Loans of the main hall.\n\nGroup A: loans of adults. {RULES[1]}"
    found = rule_set("late return rules", _document(), *_read((text, RULES[1:])))
    assert found is not None and found.meaning == f"Group A: loans of adults. {RULES[1]}"


def test_pages_are_read_in_order_and_those_of_no_rule_are_not():
    first, last, shelf = "Late is over 14 days.", "Children owe nothing.", "A picture of a shelf."
    analysis, segments = _read((first, (first,)), (shelf, (shelf,)), (last, (last,)))
    # What the page between them states is no rule.
    analysis.statements[1] = analysis.statements[1].model_copy(update={"kind": "fact"})
    assert pages_of_rules(analysis) == [0, 2]
    found = rule_set("late return rules", _document(), analysis, segments)
    assert found is not None and found.meaning == f"{first}\n\n{last}"
    assert found.citations == [f"document:d1#analysis-3/segment-{i}" for i in (0, 2)]


def test_no_part_of_its_rules_is_given_for_the_whole():
    analysis, segments = _read((PAGE, RULES))
    # A page not read, or one that does not say the rule where its analysis found it.
    assert rule_set("late return rules", _document(), analysis, {}) is None
    moved = {0: segments[0].model_copy(update={"text": "A new line.\n" + PAGE})}
    assert rule_set("late return rules", _document(), analysis, moved) is None
    # Longer than a question is given: none of it.
    long = f"{RULES[0]} {'Mind the shelves. ' * (MOST_CHARACTERS // 17)}{RULES[1]}"
    assert rule_set("late return rules", _document(), *_read((long, RULES))) is None
    # A document stating no rule (a glossary, a report) stands for none.
    assert rule_set("late return rules", _document(), *_read((PAGE, RULES), kind="fact")) is None


def test_what_the_code_wrote_of_a_picture_is_left_out_and_a_scanned_page_is_not():
    shown = "[A photo of a desk]\n"
    text = f"{RULES[0]}\n{shown}{RULES[1]}"
    analysis, segments = _read((text, RULES))
    at = text.index(shown)
    seen = segments[0].model_copy(
        update={"generated": [GeneratedSpan(start=at, end=at + len(shown))]}
    )
    found = rule_set("late return rules", _document(), analysis, {0: seen})
    assert found is not None and found.meaning == f"{RULES[0]}\n{RULES[1]}"
    whole = segments[0].model_copy(update={"generated": [GeneratedSpan(start=0, end=len(text))]})
    found = rule_set("late return rules", _document(), analysis, {0: whole})
    assert found is not None and found.meaning == text


def test_a_question_naming_it_is_read_with_the_rules_and_found_by_their_words():
    held = _held()
    [term] = document_terms(held, ASKED)
    assert term.term == "late return rules" and "fee_waived is Y" in term.meaning
    assert "자료 기준(미승인)" in term.meaning and "규칙 전체" in term.meaning
    assert "fee_waived is Y" in words_to_find_by(held, ASKED)
    assert words_to_find_by(held, "How many loans?") == "How many loans?"
    assert words_to_find_by(KNOWN, ASKED) == ASKED
    [said] = used_definition_notes(held, ASKED)
    assert said.code == "figure.document_definition_used"
    assert said.params["document"] == "late-return-rules.txt"


def _spec(*filters: Condition, says: bool = True, **extra) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="lib.loans", aggregation="count", label="0.5 late", **extra)],
        filters=list(filters),
        used_terms=["late return rules"] if says else [],
    )


def test_a_spec_computes_every_rule_it_can_be_held_to_or_is_sent_on():
    held = _held()
    late = Condition(table="lib.loans", column="late_days", op=">", value="14")
    owed = Condition(table="lib.loans", column="fee_waived", op="!=", value="Y")
    # A column its rules name that no part reads, and a number of theirs nowhere but a label.
    [left] = uncomputed_formulas(held, ASKED, _spec(late))
    assert left.unread == ("lib.loans.fee_waived",) and left.lacking == ("0.5",)
    told = formula_repair([left])
    assert "읽지 않은 컬럼: lib.loans.fee_waived. 이 해석에 없는 규칙의 수: 0.5" in told
    assert "Leave out a loan" in told
    [left] = uncomputed_formulas(held, ASKED, _spec(late, owed))
    assert (left.unread, left.lacking) == ((), ("0.5",))
    # Every column and number held, and said to be read by it.
    weighed = {
        "expression": {
            "op": "*",
            "left": {"column": {"table": "lib.loans", "column": "late_days"}},
            "right": {"number": 0.5},
        }
    }
    whole = _spec(late, owed, **weighed)
    assert uncomputed_formulas(held, ASKED, whole) == []
    [left] = uncomputed_formulas(held, ASKED, _spec(late, owed, says=False, **weighed))
    assert (left.unread, left.lacking) == ((), ())
    # A question of another thing is held to none of it.
    assert uncomputed_formulas(held, "How many loans?", _spec()) == []
