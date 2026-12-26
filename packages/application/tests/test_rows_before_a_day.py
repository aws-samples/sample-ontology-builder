"""A document says a word's calculation is applied to the stays that ended from one day on, and
nothing of the earlier ones: the person is asked once how those are counted (core.query.in_force),
their reply is read by the code, and the conversation computes with it from then on, as the project
does once they had it kept. Synthetic catalog and conversation only."""

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from application.questions.question_store import TermAnswer, update
from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, read_unread
from core.knowledge.edit import TermAdd, apply_changes
from core.query import in_force

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_in_force import DAY, KENNEL, ROWS, of, on, whole
from test_in_force_sql import BY_SIZE, SINCE_THEN
from test_query import FakeModel
from test_query_semantics import loaded
from test_spend_on_any_exit import world
from trino_duckdb import to_duckdb

LOAD = whole()
WORD, SAID = LOAD.term, f"{LOAD.words}\n{LOAD.since.says}"
BEFORE = f"Last day < {DAY}"
ASKED = f"{WORD} by size?"
OF_SIZE = {"table": "kennel.stays", "column": "size", "label": "size"}


def known():
    sheet = DocumentDefinition(
        word=WORD,
        meaning=SAID,
        kind="metric",
        document_id="guide",
        document_name="walks.md",
        candidate_id="c1",
        read_as_words=True,
        calculation=ReadCalculation(held=LOAD.model_dump(mode="json")),
        citations=["document:guide#analysis-1/segment-0"],
    )
    shot = KENNEL.model_copy()
    shot._document_definitions = read_unread(KENNEL, [sheet])
    return shot


def by_size(**more) -> dict:
    measures = [{"definition": LOAD.id, "label": "load"}]
    return {"answerable": True, "measures": measures, "dimensions": [OF_SIZE], **more}


class Writer(FakeModel):
    """Writes the spec it is given; or, where none is said to say the question, the SQL."""

    sql = ""

    def converse(self, **request):
        chosen = request["toolConfig"]["toolChoice"]["tool"]["name"]
        written = self.spec
        if self.sql:
            cannot = {"answerable": False, "unsupported": "x", "reason": "x"}
            sql = {"answerable": True, "sql": self.sql, "reason": "r", "told_parts": []}
            written = {"record_query": cannot, "record_sql": sql}[chosen]
        self.calls.append(request)
        reply = {"output": {"message": {"content": [{"toolUse": {"input": written}}]}}}
        return {**reply, "usage": {"inputTokens": 1, "outputTokens": 1}}


class Conversation:
    """Questions of one conversation run one after another over the kennel's rows."""

    def __init__(self, shot=None):
        shot = shot or known()
        db = loaded(KENNEL, ROWS)
        self.ran: list[str] = []

        def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
            def query(sql):
                self.ran.append(sql)
                read = db.execute(to_duckdb(sql))
                rows = [[str(v) if v is not None else None for v in r] for r in read.fetchall()]
                return QueryResult([c[0] for c in read.description], rows, 0)

            return query

        self.runner, self.questions, self.first = world(factory)
        self.runner.snapshot = lambda *_: shot
        self.runner.direct = True
        self.model = Writer(by_size())
        self.runner.model_client = lambda: self.model
        self.asked = 0

    def ask(self, question: str = ASKED, spec: dict | None = None, sql: str = "", **asked):
        self.asked += 1
        self.model.calls.clear()
        self.ran.clear()
        self.model.spec, self.model.sql = spec or by_size(), sql
        id = f"q-{self.asked}"
        said = {"id": id, "question": question, **asked}
        said["asked_at"] = self.first.asked_at + timedelta(minutes=self.asked)
        self.questions.put(self.first.model_copy(update=said))
        self.runner.run({"project_id": "p", "question_id": id})
        return self.questions.get("p", id).answer

    def wrote(self) -> int:
        """How many times the SQL was written for the last question."""
        return sum("record_sql" in json.dumps(c["toolConfig"]) for c in self.model.calls)

    def reply(self, sql: str = "", spec: dict | None = None, **said):
        """The last question replied to, and asked again with the reply."""
        id = f"q-{self.asked}"
        update(self.questions, "p", id, lambda q: q.model_copy(update={"status": "clarified"}))
        return self.ask(sql=sql, spec=spec, term_answer=TermAnswer(question_id=id, **said))


def loads(answer) -> dict[str, float]:
    assert answer.status == "answered", answer
    return {row[0]: float(row[-1]) for row in answer.rows}


def said(answer, code: str) -> list[dict]:
    return [n.params for n in answer.notes if n.code == code]


OF_ALL, SINCE = {"L": 80.0, "S": 55.0}, {"L": 20.0, "S": 15.0}
SMALL = by_size(filters=[of("size", "=", "S")])


@pytest.mark.parametrize(("option", "comes_to"), [(0, SINCE), (1, OF_ALL)])
def test_it_is_asked_once_and_the_conversation_counts_them_as_the_person_said(option, comes_to):
    talk = Conversation()
    asked = talk.ask()
    assert asked.status == "needs_clarification"
    back = asked.clarification
    assert (back.term, back.documents) == (BEFORE, ["guide"]) and "1 of the 4 rows" in back.question
    assert LOAD.since.says in back.question and len(back.options) == 2
    # The query is written again by the definition's id: no model reads the reply.
    given = talk.reply(option=option)
    assert loads(given) == comes_to
    [sent] = [json.dumps(c, ensure_ascii=False) for c in talk.model.calls]
    assert LOAD.id in sent and BEFORE in sent
    [applied] = [p for p in said(given, "held.applied") if p["term"] == BEFORE]
    assert applied["words"] == back.options[option].meaning
    # A question after it in the conversation is computed with it, and asks nothing.
    later = talk.ask("And of the small ones?", spec=SMALL)
    assert loads(later) == {"S": comes_to["S"]}


def test_a_reply_in_ones_own_words_is_written_by_the_model_with_the_definition_s():
    talk = Conversation()
    talk.ask()
    half = {
        "case": {
            "branches": [
                {
                    "when": of("left_on", "<", DAY),
                    "then": {
                        "op": "*",
                        "left": {"column": {"table": "kennel.walks", "column": "minutes"}},
                        "right": {"number": 0.5},
                    },
                }
            ],
            "otherwise": {"column": {"table": "kennel.walks", "column": "minutes"}},
        }
    }
    measure = {
        "aggregation": "sum",
        "table": "kennel.walks",
        "expression": half,
        "filters": [of("minutes", ">=", "10", "kennel.walks")],
        "label": "load",
    }
    # Its writer says by whose words it counts: the document's, and the person's.
    written = {**by_size(), "measures": [measure], "used_terms": [WORD, BEFORE]}
    given = talk.reply(text="Count half of the time for those", spec=written)
    assert loads(given) == {"L": 80.0, "S": 35.0}
    sent = json.dumps(talk.model.calls[0], ensure_ascii=False)
    assert "Count half of the time" in sent and "10 minutes or more" in sent
    assert said(given, "figure.definition_before_day") == []


def test_a_question_that_reads_no_row_from_before_is_answered_unasked():
    talk = Conversation()
    # By its own words, with nothing counted for it; or by the rows it reads.
    may = {**on("left_on", DAY, "2031-05-31"), "quote": "May 2031"}
    since = by_size(period=may)
    assert loads(talk.ask(f"{WORD} by size in May 2031?", spec=since)) == SINCE
    assert len(talk.ran) == 1
    large = by_size(filters=[of("size", "=", "L")])
    assert loads(talk.ask(f"{WORD} of the large ones?", spec=large)) == {"L": 80.0}
    assert len(talk.ran) == 2


def test_an_answer_of_sql_the_model_wrote_says_how_many_rows_are_from_before():
    """Until the person said how they are counted: then it is written so, and nothing is said."""
    talk = Conversation()
    plain = talk.ask(sql=BY_SIZE)
    assert plain.engine == "direct" and loads(plain) == OF_ALL
    [told] = said(plain, "figure.definition_before_day")
    assert told == {"word": WORD, "name": "Last day", "day": DAY, "rows": "1", "of": "4"}
    assert talk.ask().status == "needs_clarification"
    for option, sql, comes_to in ((0, SINCE_THEN, SINCE), (1, BY_SIZE, OF_ALL)):
        talk = Conversation()
        talk.ask()
        given = talk.reply(option=option, sql=sql)
        assert given.engine == "direct" and loads(given) == comes_to
        assert said(given, "figure.definition_before_day") == []
        # Written as the person said, it is never sent back for a day it does not write.
        assert talk.wrote() == 1 and not [n for n in given.notes if n.code.startswith("told.")]


def test_sql_that_keeps_those_the_person_left_out_is_sent_back_for_the_day():
    talk = Conversation()
    talk.ask()
    given = talk.reply(option=0, sql=BY_SIZE)
    assert talk.wrote() == 2 and given.engine == "direct"
    assert {"term": WORD, "number": "2031"}.items() <= said(given, "told.number_unheld")[-1].items()


def test_a_reply_kept_in_the_knowledge_is_the_project_s():
    talk = Conversation()
    talk.ask()
    kept = []
    talk.runner.learn = lambda *each, **more: kept.append((each, more))
    assert loads(talk.reply(option=0, remember=True)) == SINCE
    [term] = [x for each, _ in kept for x in each if getattr(x, "term", None) == BEFORE]
    # Approved, another conversation counts them so, unasked.
    shot = apply_changes(
        known(), [TermAdd(term=term.model_copy(update={"source": "human", "held": None}))]
    )
    shot._document_definitions = known()._document_definitions
    assert loads(Conversation(shot).ask()) == SINCE
    assert term.meaning == in_force._SAID["before_day_out_meant"]["en"].format(
        name="Last day", day=DAY
    )
