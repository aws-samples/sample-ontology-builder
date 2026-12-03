import json
from datetime import UTC, datetime

from application.knowledge.answer_fix import candidates, draft_fix
from application.questions.question_store import Question
from core.analysis.interpret import Filter
from core.knowledge.edit import ConceptUpdate, MeaningLink, MetricUpdate, TermAdd, TermUpdate
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)
from core.query.answer import Answer
from core.query.spec import Measure, QuerySpec

NOW = datetime(2026, 11, 20, tzinfo=UTC)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p", version=3, created_at=NOW, analysis_runs=[],
    tables=[
        TableKnowledge(
            id="dw.sales", source_id="s", database="dw", name="sales", role="event",
            columns=[
                ColumnKnowledge(name="amt", type="bigint", role="measure"),
                ColumnKnowledge(name="fee", type="bigint", role="measure"),
                ColumnKnowledge(
                    name="refunded", type="string", role="dimension", values=["Y", "N"]
                ),
            ],
        ),
        TableKnowledge(
            id="dw.other", source_id="s", database="dw", name="other", role="event", columns=[]
        ),
    ],
    joins=[], code_domains=[], concepts=[],
    terms=[
        TermKnowledge(
            term="주요 국가", meaning="한국과 일본", source="", added_by="a", added_at=NOW
        )
    ],
    metrics=[
        MetricKnowledge(
            id="dw.sales.revenue", name="revenue", label="매출", table="dw.sales",
            aggregation="sum", target_column="amt", time_column=None,
        ),
        MetricKnowledge(
            id="dw.sales.orders", name="orders", label="주문 수", table="dw.sales",
            aggregation="count", target_column=None, time_column=None,
        ),
        MetricKnowledge(
            id="dw.other.visits", name="visits", label="방문", table="dw.other",
            aggregation="count", target_column=None, time_column=None,
        ),
    ],
)  # fmt: skip
QUESTION = Question(
    id="q1", project_id="p", question="지난달 매출", asked_by="u", asked_at=NOW,
    status="answered",
    answer=Answer(
        question="지난달 매출", knowledge_version=3, status="answered", message="12억",
        spec=QuerySpec(
            answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")]
        ),
        sql="SELECT sum(amt) FROM dw.sales", columns=["매출"], rows=[["1200"]],
    ),
)  # fmt: skip


class Fake:
    """A model that fills the form as told, and keeps what it was asked."""

    def __init__(self, fill):
        self.fill, self.asked = fill, []

    def converse(self, **request):
        self.asked.append(request)
        return {
            "output": {
                "message": {"content": [{"toolUse": {"name": "record_fix", "input": self.fill}}]}
            }
        }


def drafted(kind, fill, note=""):
    model = Fake(fill)
    found = draft_fix(SNAPSHOT, QUESTION, kind, note, model, "m", now=NOW, by="alice")
    return found, model


def test_the_candidates_are_the_answer_s_metrics_first_then_its_tables_others_never_unread_ones():
    found = candidates(SNAPSHOT, QUESTION)
    assert found.metrics == {"m1": "dw.sales.revenue", "m2": "dw.sales.orders"}
    assert found.tables == {"t1": "dw.sales"}
    assert found.shown["tables"]["t1"]["columns"][2]["values"] == ["Y", "N"]
    assert found.shown["metrics"]["m1"]["used_by_answer"] is True


def test_a_missing_condition_is_added_to_the_metric_the_answer_used():
    draft, model = drafted(
        "rule",
        {"metric": "m1", "table": "t1", "column": "refunded", "op": "not in", "values": ["Y"],
         "said": "환불된 결제를 뺐습니다"},
        note="환불이 들어가 있어요",
    )  # fmt: skip
    assert draft.changes == [
        MetricUpdate(
            metric="dw.sales.revenue", filters=[Filter(column="refunded", op="not in", value=["Y"])]
        )
    ]
    assert draft.said == "환불된 결제를 뺐습니다"
    # Keys and labels go to the model, never the ids it could copy.
    assert "dw.sales.revenue" not in model.asked[0]["messages"][0]["content"][0]["text"]
    assert "환불이 들어가 있어요" in model.asked[0]["messages"][0]["content"][0]["text"]


def test_a_choice_outside_the_candidates_leaves_the_form_to_the_person():
    unknown_column = {"metric": "m1", "table": "t1", "column": "nope", "op": "in", "values": ["x"]}
    assert drafted("rule", unknown_column)[0].changes == []
    unread_metric = {
        "metric": "m9",
        "table": "t1",
        "column": "refunded",
        "op": "in",
        "values": ["N"],
    }
    assert drafted("rule", unread_metric)[0].changes == []
    assert drafted("metric", {"metric": "m1"})[0].changes == []
    # A form the model answers with nothing usable: empty, not an error.
    assert drafted("term", {"term": "x"})[0].changes == []


def test_a_wrong_calculation_changes_only_what_differs():
    [change] = drafted(
        "metric", {"metric": "m1", "aggregation": "sum", "table": "t1", "column": "fee"}
    )[0].changes
    assert change == MetricUpdate(metric="dw.sales.revenue", target_column="fee")
    [ratio] = drafted("metric", {"metric": "m1", "divide_by": "m2"})[0].changes
    assert ratio.divide_by == "dw.sales.orders"


def test_a_word_another_name_and_one_meaning_are_filled_from_keys():
    [word] = drafted(
        "term", {"term": "환불 제외 매출", "meaning": "환불 안 된 결제만", "table": "t1",
                 "column": "refunded", "values": ["N"]},
    )[0].changes  # fmt: skip
    assert isinstance(word, TermAdd) and word.term.refers[0].values == ["N"]
    assert word.term.added_by == ""  # the server's to say (edit.minted)
    [named] = drafted("synonym", {"target": "m1", "words": ["매상", "매출"]})[0].changes
    assert named == MetricUpdate(metric="dw.sales.revenue", synonyms=["매상", "매출"])
    [said] = drafted("synonym", {"target": "w1", "words": ["핵심 국가"]})[0].changes
    assert said == TermUpdate(term="주요 국가", synonyms=["핵심 국가"])
    [linked] = drafted("meaning", {"items": ["m1", "m2"], "name": "판매", "said": "같은 판매"})[
        0
    ].changes
    assert isinstance(linked, MeaningLink) and linked.metrics == [
        "dw.sales.revenue",
        "dw.sales.orders",
    ]
    assert drafted("meaning", {"items": ["m1"], "name": "판매"})[0].changes == []
    assert not isinstance(named, ConceptUpdate)


def test_a_kind_that_does_not_fit_says_the_kind_that_does():
    said = "'지난달'이 어느 기간인지의 문제라 '이 단어의 뜻'으로 고치는 게 맞아요."
    draft, _ = drafted("synonym", {"kind_instead": "term", "said": said})
    assert (draft.changes, draft.suggested, draft.said) == ([], "term", said)
    # Filled as asked: no other kind is offered.
    filled, _ = drafted("synonym", {"target": "m1", "words": ["매상"], "kind_instead": "term"})
    assert filled.changes and filled.suggested is None


def test_a_fix_may_name_a_column_of_a_table_the_answer_did_not_read():
    from core.knowledge.model import JoinKnowledge

    film = TableKnowledge(
        id="dw.film", source_id="s", database="dw", name="film", role="dimension",
        columns=[
            ColumnKnowledge(name="rating", type="string", role="dimension", values=["G", "PG"])
        ],
    )  # fmt: skip
    rating = TableKnowledge(
        id="dw.rating_codes", source_id="s", database="dw", name="rating_codes", role="dictionary",
        columns=[ColumnKnowledge(name="rating", type="string", role="dimension")],
    )  # fmt: skip
    joined = JoinKnowledge(
        id="dw.sales->dw.film", child_table="dw.sales", parent_table="dw.film",
        pairs=[("amt", "rating")], cardinality="N:1", inner_safe=True,
    )  # fmt: skip
    wider = SNAPSHOT.model_copy(
        update={"tables": [*SNAPSHOT.tables, film, rating], "joins": [joined]}
    )
    # Named by the person's words: first; joined to the answer's table: then; others not.
    found = candidates(wider, QUESTION, "a family film is one rated G or PG: its rating")
    assert list(found.tables.values()) == ["dw.sales", "dw.film", "dw.rating_codes"]
    assert found.shown["tables"]["t2"]["columns"][0]["values"] == ["G", "PG"]
    assert list(candidates(wider, QUESTION).tables.values()) == ["dw.sales", "dw.film"]
    # The answer's own metrics only: a table shown for a fix brings none of its own.
    assert "dw.other.visits" not in candidates(wider, QUESTION).metrics.values()


def test_the_filler_is_told_the_language_the_person_wrote_in():
    _, model = drafted("term", {}, note="A family film is one rated G or PG.")
    sent = json.loads(model.asked[0]["messages"][0]["content"][0]["text"])
    assert sent["reader_language"]["language"] == "English"
    _, model = drafted("term", {}, note="가족 영화는 G나 PG 등급이에요.")
    assert "reader_language" not in json.loads(model.asked[0]["messages"][0]["content"][0]["text"])


def test_with_no_note_the_filler_says_it_in_the_screen_s_language():
    model = Fake({})
    draft_fix(SNAPSHOT, QUESTION, "term", "", model, "m", now=NOW, by="a", language="en")
    sent = json.loads(model.asked[0]["messages"][0]["content"][0]["text"])
    assert sent["reader_language"]["language"] == "English"
