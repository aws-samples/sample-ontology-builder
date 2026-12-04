"""A spec's metric beside others of its table the question names too (one table's
"구성 성공률" read as one figure or another by the model's pick): a decided pair or a term
picks; else asked, and answered with a note when the readings give one figure. Synthetic
tables only."""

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


def test_namesake_readings_keep_the_spec_s_conditions_and_compare_whole_results():
    """Through namesake_choice: each reading's run keeps the spec's
    own condition, and readings cut to the rows shown are asked, never agreed."""
    from core.query.spec import Condition, Dimension

    data = known(OVER_ALL, FINISHED_RATE)
    held = spec_of(OVER_ALL).model_copy(
        update={"filters": [Condition(table="d.gadget", column="gadget_id", op="=", value="g1")]}
    )
    sqls: list[str] = []
    same = answer(
        QUESTION, data, client=FakeModel(held.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: sqls.append(str(a[1])) or QueryResult(["m0"], [["30"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert same.status == "answered" and len(sqls) >= 2
    assert all("'g1'" in q for q in sqls)
    wide = spec_of(OVER_ALL).model_copy(
        update={"dimensions": [Dimension(table="d.gadget", column="gadget_id", label="기기")]}
    )
    rows = [[f"g{i:04}", "1"] for i in range(1001)]
    cut = answer(
        QUESTION, data, client=FakeModel(wide.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["d0", "m0"], rows, 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert cut.status == "needs_clarification"


def test_namesakes_the_spec_reads_side_by_side_are_never_asked_which():
    """Each a measure of its own (a figure summed of three namesake costs the person
    defined), they are read beside each other on purpose: no one of them is another
    reading of the other (2026-12-04, BIRD-Interact lite: asked which, again after the
    person said all of them)."""
    data = known(OVER_ALL, FINISHED_RATE)
    both = QuerySpec(
        answerable=True,
        measures=[Measure(metric=m.id, label=m.label) for m in (OVER_ALL, FINISHED_RATE)],
    )
    spec, asking, picked = namesake_choice(data, both, QUESTION)
    assert (asking, picked) == (None, None)
    assert spec == both
