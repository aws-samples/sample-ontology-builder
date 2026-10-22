"""A spec's metric beside others of its table the question names too (2026-10-22 N
review, No 6: one table's "구성 성공률" read as 89.7% or 87.96% by the model's pick): a
decided pair or a term picks; else asked, and answered with a note when the readings
give one figure. Synthetic tables only."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_name_collisions import known, metric
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import DefinitionPair, TermKnowledge, TermRef
from core.query.answer import answer
from core.query.metric_choice import namesake_choice
from core.query.spec import Measure, QuerySpec

ON_ONLY = Filter(column="state", op="=", value="on")
FINISHED = Filter(column="state", op="in", value=["on", "off"])
# Two rates of one table under one word, computed apart: the "on" ones over every row,
# and over the finished ones.
OVER_ALL = metric(
    "d.gadget", "on_share", "구성 성공률", synonyms=["구성 성공률"], filters=[ON_ONLY]
)
FINISHED_RATE = metric(
    "d.gadget",
    "on_rate",
    "구성 성공률(완료 기준)",
    synonyms=["구성 성공률"],
    filters=[ON_ONLY, FINISHED],
)
QUESTION = "KC 성공률 알려줘"


def spec_of(m):
    return QuerySpec(answerable=True, measures=[Measure(metric=m.id, label=m.label)])


def test_namesakes_the_question_names_are_asked_unless_decided_or_defined():
    data = known(OVER_ALL, FINISHED_RATE)
    # The collision's own word is not said ("성공률" alone): metric_choice asks nothing.
    spec, asking, _ = namesake_choice(data, spec_of(OVER_ALL), QUESTION)
    assert asking is not None and {
        o.meaning.split("(")[-1].split(")")[0] for o in asking.options
    } >= {
        OVER_ALL.id,
        FINISHED_RATE.id,
    }
    assert spec.clarify == asking and not spec.answerable
    # A person decided which is the project's: that one, nothing asked.
    decided = data.model_copy(
        update={
            "definition_pairs": [
                DefinitionPair(metrics=(OVER_ALL.id, FINISHED_RATE.id), decided=FINISHED_RATE.id)
            ]
        }
    )
    spec, asking, picked = namesake_choice(decided, spec_of(OVER_ALL), QUESTION)
    assert asking is None and spec.measures[0].metric == FINISHED_RATE.id
    assert picked == FINISHED_RATE.label
    # A term the question says, defined as one of them's conditions: that one.
    termed = data.model_copy(
        update={
            "terms": [
                TermKnowledge(
                    term="KC",
                    meaning="끝난 기기",
                    refers=[TermRef(table="d.gadget", column="state", values=["on", "off"])],
                    source="person",
                    added_by="alice",
                    added_at=datetime(2026, 10, 22, tzinfo=UTC),
                )
            ]
        }
    )
    spec, asking, _ = namesake_choice(termed, spec_of(OVER_ALL), QUESTION)
    assert asking is None and spec.measures[0].metric == FINISHED_RATE.id
    # A question saying a name only one has: as the spec read it.
    spec, asking, _ = namesake_choice(data, spec_of(FINISHED_RATE), "구성 성공률(완료 기준) 알려줘")
    assert asking is None and spec.measures[0].metric == FINISHED_RATE.id


def test_readings_giving_one_figure_are_answered_with_a_note_and_two_figures_asked():
    data = known(OVER_ALL, FINISHED_RATE)
    spec = spec_of(OVER_ALL).model_dump(mode="json")
    same = answer(
        QUESTION, data, client=FakeModel(spec), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["30"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert same.status == "answered"
    assert "clarify.options_agree" in {n.code for n in same.notes}
    counts = iter([["30"], ["40"]])
    apart = answer(
        QUESTION, data, client=FakeModel(spec), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [next(counts)], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert apart.status == "needs_clarification"
    assert len(apart.clarification.options) == 2
