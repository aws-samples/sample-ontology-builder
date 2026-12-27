"""A document's scale gives three of a column's four values a number, and the fourth is in the
rows: the person is asked it once (core.query.value_gaps), their reply is read by the code, and
the conversation computes with it from then on, as the project does once they had it kept.
Synthetic catalog and conversation only."""

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from application.questions.question_store import TermAnswer, update
from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, read_unread
from core.knowledge.edit import TermAdd, apply_changes
from core.query.document_held import document_id
from core.query.held import HeldDefinition
from core.query.spec import Expression

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, loaded, snapshot, table
from test_spend_on_any_exit import world
from trino_duckdb import to_duckdb

STAYS = "inn.stays"
CATALOG = snapshot(
    [
        table(
            STAYS,
            [
                column("city_cd", "string", "code", values=["c1", "c2"]),
                column(
                    "room",
                    "string",
                    "code",
                    label="Room type",
                    values=["suite", "twin", "single", "dorm"],
                ),
                column("nights", "double", "measure"),
            ],
        )
    ]
)
ROWS = {
    STAYS: [
        ("c1", "suite", 2.0),
        ("c1", "twin", 1.0),
        ("c1", "dorm", 4.0),
        ("c2", "dorm", 5.0),
        ("c2", "single", 3.0),
        ("c2", "dorm", 1.0),
    ]
}
WORD = "Room points"
SHEET = f"{WORD} are the nights of a stay times 3 for a suite, 2 for a twin and 1 for a single."
ID = document_id("kb", WORD)
POINTS = Expression.model_validate(
    {
        "op": "*",
        "left": {"column": {"table": STAYS, "column": "nights"}},
        "right": {
            "mapped": {
                "table": STAYS,
                "column": "room",
                "numbers": [
                    {"value": v, "number": n} for v, n in (("suite", 3), ("twin", 2), ("single", 1))
                ],
                "otherwise": None,
            }
        },
    }
)
VALUE = "Room type 'dorm'"
ASKED = f"{WORD} by city?"


def known():
    held = HeldDefinition(
        id=ID, term=WORD, kind="figure", table=STAYS, figure=POINTS, words=SHEET, whole=True
    )
    sheet = DocumentDefinition(
        word=WORD,
        meaning=SHEET,
        kind="metric",
        document_id="kb",
        document_name="prices.md",
        candidate_id="c1",
        read_as_words=True,
        calculation=ReadCalculation(held=held.model_dump(mode="json")),
        citations=["document:kb#analysis-1/segment-0"],
    )
    shot = CATALOG.model_copy()
    shot._document_definitions = read_unread(CATALOG, [sheet])
    return shot


def by_city(by_hand: bool = False, **more) -> dict:
    """The points by city, by the definition's id or written out as its words say."""
    written = POINTS.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    return {
        "answerable": True,
        "used_terms": [WORD],
        "measures": [
            {
                "table": STAYS,
                "aggregation": "sum",
                "expression": written if by_hand else {"definition": ID},
                "label": "points",
            }
        ],
        "dimensions": [{"table": STAYS, "column": "city_cd", "label": "city"}],
        **more,
    }


class Conversation:
    """Questions of one conversation run one after another over the inn's rows."""

    def __init__(self, shot=None):
        shot = shot or known()
        db = loaded(CATALOG, ROWS)

        def factory(source, consume, max_scanned_bytes=None, *, stop=None, **options):
            def query(sql):
                read = db.execute(to_duckdb(sql))
                rows = [[str(v) if v is not None else None for v in r] for r in read.fetchall()]
                return QueryResult([c[0] for c in read.description], rows, 0)

            return query

        self.runner, self.questions, self.first = world(factory)
        self.runner.snapshot = lambda *_: shot
        self.model = FakeModel(by_city())
        self.runner.model_client = lambda: self.model
        self.asked = 0

    def ask(self, question: str = ASKED, spec: dict | None = None, **asked):
        self.asked += 1
        self.model.calls.clear()
        self.model.spec = spec or by_city()
        id = f"q-{self.asked}"
        said = {"id": id, "question": question, **asked}
        said["asked_at"] = self.first.asked_at + timedelta(minutes=self.asked)
        self.questions.put(self.first.model_copy(update=said))
        self.runner.run({"project_id": "p", "question_id": id})
        return self.questions.get("p", id).answer

    def reply(self, spec: dict | None = None, **said):
        """The last question replied to, and asked again with the reply."""
        id = f"q-{self.asked}"
        update(self.questions, "p", id, lambda q: q.model_copy(update={"status": "clarified"}))
        return self.ask(spec=spec, term_answer=TermAnswer(question_id=id, **said))


def points(answer) -> list[float]:
    assert answer.status == "answered", answer
    return sorted(float(row[-1]) for row in answer.rows)


def left_out(answer) -> list[dict]:
    return [n.params for n in answer.notes if n.code == "figure.values_unnumbered"]


def test_the_value_is_asked_of_once_and_the_number_given_is_the_conversation_s():
    talk = Conversation()
    asked = talk.ask()
    assert asked.status == "needs_clarification"
    back = asked.clarification
    assert back.term == VALUE and "3 of the 6 rows" in back.question
    # The document whose numbers it says, for a reader who may not read it (evidence).
    assert back.documents == ["kb"] and "'suite' → 3" in back.question
    # Said as a number: the calculation alone is written again, no model reads the reply.
    given = talk.reply(text="0.5")
    assert points(given) == [6.0, 10.0] and left_out(given) == []
    [sent] = [json.dumps(c, ensure_ascii=False) for c in talk.model.calls]
    assert ID in sent and VALUE in sent
    # A question after it in the conversation is computed with it, and asks nothing.
    later = talk.ask("And for stays of over a night?", spec=by_city(filters=[LONG]))
    assert points(later) == [5.5, 8.0] and left_out(later) == []


LONG = {"table": STAYS, "column": "nights", "op": ">", "value": "1"}


# A reply that gives no number and picks no option is the writer's to read, who writes the
# calculation out by its words.
@pytest.mark.parametrize(
    ("said", "by_hand"),
    [({"option": 0}, False), ({"text": "leave them out"}, False), ({"text": "no idea"}, True)],
)
def test_left_out_as_asked_each_answer_after_it_says_how_many_rows_are(said, by_hand):
    talk = Conversation()
    assert talk.ask().status == "needs_clarification"
    out = talk.reply(spec=by_city(by_hand), **said)
    assert points(out) == [3.0, 8.0]
    assert left_out(out) == [{"column": "Room type", "values": "'dorm'", "rows": "3", "of": "6"}]
    [sent] = [json.dumps(c, ensure_ascii=False) for c in talk.model.calls]
    assert (ID not in sent) is by_hand and ("no idea" in sent) is by_hand
    later = talk.ask("And for stays of over a night?", spec=by_city(by_hand, filters=[LONG]))
    assert points(later) == [3.0, 6.0]
    assert left_out(later) == [{"column": "Room type", "values": "'dorm'", "rows": "2", "of": "4"}]


def test_a_reply_kept_in_the_knowledge_is_the_project_s_number():
    talk = Conversation()
    talk.ask()
    kept = []
    talk.runner.learn = lambda *said, **more: kept.append((said, more))
    assert points(talk.reply(text="0.5", remember=True)) == [6.0, 10.0]
    [term] = [x for said, _ in kept for x in said if getattr(x, "term", None) == VALUE]
    assert term.meaning == "0.5"
    # Approved, another conversation computes with it, unasked.
    shot = apply_changes(
        known(), [TermAdd(term=term.model_copy(update={"source": "human", "held": None}))]
    )
    shot._document_definitions = known()._document_definitions
    assert points(Conversation(shot).ask()) == [6.0, 10.0]
