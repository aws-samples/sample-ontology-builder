"""A selected relationship survives failures without another engine changing its role."""

import importlib
from datetime import date

import pytest
from test_join_choices import world
from test_query_semantics import on_duck

from core.analysis.athena import QueryFailed, ScanStopped
from core.knowledge.model import SameRows
from core.query.answer import ASKED_UNSHOWN, Answer, _held, answer
from core.query.asked_outputs import AskedOutput
from core.query.engines import ModelSpecEngine, ReplayEngine
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.plan import Unsupported
from core.query.plan.same_rows import reads
from core.query.review import Review
from core.query.spec import (
    ColumnRef,
    Dimension,
    Measure,
    Membership,
    MembershipBridge,
    QuerySpec,
)
from core.query.spec_attempt import SENT_BACK

answer_module = importlib.import_module("core.query.answer")


class ChangingModel:
    """A second authoring call would change the relationship to the other role."""

    def __init__(self, spec):
        self.spec = spec
        self.calls = 0

    def converse(self, **_request):
        self.calls += 1
        body = self.spec.model_dump(mode="json")
        if self.calls > 1:
            body["dimensions"][0]["via"] = ["destination"]
        return {"output": {"message": {"content": [{"toolUse": {"input": body}}]}}}


def selected():
    known, spec, rows = world()
    spec = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": ["origin"]})]}
    )
    return known, spec, rows


def member() -> QuerySpec:
    """The flights counted by the groups each one's airport belongs to."""
    airport = ColumnRef(table="d.flights", column="origin")
    bridge = MembershipBridge(table="d.airports", entity_join="origin", category_join="origin")
    groups = Membership(
        version=1, entity=airport, bridge=bridge, time_basis="current", null_policy="keep"
    )
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="d.flights", aggregation="count", label="Flights")],
        dimensions=[
            Dimension(table="d.airports", column="state", label="Group", membership=groups)
        ],
    )


def run(mode, known, spec, run_sql, *, check=False):
    model = ChangingModel(spec)
    engine = ReplayEngine(spec) if mode == "replay" else ModelSpecEngine(model, "scripted")

    def forbidden(*_args):
        pytest.fail("A later path cannot change an explicitly selected relationship")

    found = answer(
        "출발 주별 항공편 수",
        known,
        client=model,
        model_id="scripted",
        engine=engine,
        run_sql=run_sql,
        today=date(2026, 11, 5),
        check=check,
        later=[Path("ontop", forbidden), Path("direct", forbidden)],
    )
    # Doubted, one the model wrote is written again, once; a person's pick never is.
    assert model.calls == (0 if mode == "replay" else 2 if check else 1)
    assert found.spec.dimensions[0].via == ["origin"]
    return found


# An output no field of a spec shows: known before it runs, or only from its result.
UNSHOWN = [
    pytest.param(AskedOutput(asked="airport details", form="object", column=""), id="not run"),
    pytest.param(AskedOutput(asked="marked 'Domestic'", column=""), id="run"),
]


@pytest.mark.parametrize("output", UNSHOWN)
def test_an_output_no_column_shows_cannot_drop_a_role_a_person_picked(output):
    known, spec, rows = selected()
    spec = spec.model_copy(update={"outputs": [output]})
    got = run("replay", known, spec, on_duck(known, rows))
    assert got.status == "not_answerable" and not got.rows
    assert (got.fallthrough[0].kind, got.fallthrough[0].held_by) == ("plan_refused", "join.via")
    assert got.fallthrough[0].code == ASKED_UNSHOWN


@pytest.mark.parametrize("output", UNSHOWN)
def test_a_role_the_model_wrote_unasked_goes_on_where_only_what_is_shown_fell_short(output):
    """The plan read the question and gives none of its rows, for want of a column: the later
    paths read the words the role was read from, as they do of a spec it never read
    (2026-12-05 ruling, extended; BIRD-Interact m1: seven turns ended so with no answer)."""
    known, spec, rows = selected()
    model = ChangingModel(spec.model_copy(update={"outputs": [output]}))
    shown = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    found = answer(
        "출발 주별 항공편 수", known, client=model, model_id="scripted",
        engine=ModelSpecEngine(model, "scripted"), run_sql=on_duck(known, rows),
        today=date(2026, 11, 5), later=[Path("direct", lambda *_: shown)],
    )  # fmt: skip
    assert model.calls == 1
    assert (found.status, found.engine) == ("answered", "direct")
    [fell] = found.fallthrough
    assert (fell.kind, fell.code, fell.held_by) == (ASKED_UNSHOWN, ASKED_UNSHOWN, "")
    assert bool(fell.sql) is (output.form != "object")
    # Grouped by a membership, a later path would count another thing: held whatever fell short.
    refused = Answer(question="q", status="not_answerable", knowledge_version=1, spec=member())
    assert _held(refused, fell, known, "q")[1].held_by == "membership"


@pytest.mark.parametrize("mode", ["replay", "model"])
def test_a_successful_selected_relationship_is_still_answered(mode):
    known, spec, rows = selected()
    found = run(mode, known, spec, on_duck(known, rows))
    assert found.status == "answered"
    assert {row[0]: int(row[1]) for row in found.rows} == {"CA": 2, "NY": 1}
    [said] = [n for n in found.notes if n.code == "join.selected"]
    assert "출발 공항" in said.params["relationship"]
    assert "도착 공항" not in said.params["relationship"]


# Each failure of a selected relationship but the one the next test reads: a role the
# model wrote unasked, on a spec the plan never read.
FAILURES = [
    (mode, stage)
    for mode in ("replay", "model")
    for stage in ("query", "review", "unsupported", "cap")
    if (mode, stage) != ("model", "unsupported")
]


@pytest.mark.parametrize(("mode", "stage"), FAILURES)
def test_failed_selected_relationships_neither_rewrite_nor_fall_back(mode, stage, monkeypatch):
    known, spec, rows = selected()
    run_sql = on_duck(known, rows)
    private = "PRIVATE_SOURCE_VALUE_937"
    reviews: list[str] = []
    if stage == "query":

        def run_sql(*_args):
            raise QueryFailed(private)
    elif stage == "cap":

        def run_sql(*_args):
            raise ScanStopped(private, 1024**3)
    elif stage == "unsupported":

        def unsupported(*_args, **_kwargs):
            raise Unsupported("plan.unplanned", field="via")

        monkeypatch.setattr(answer_module.plan_compiler, "compile_plan", unsupported)
    else:

        def review(*_args, **_kwargs):
            reviews.append(stage)
            problem = "The requested origin grouping is not confirmed."
            return Review(answers=False, kind="breakdown", problem=problem, stated="출발 주"), {}

        monkeypatch.setattr(answer_module, "review", review)
    found = run(mode, known, spec, run_sql, check=stage == "review")
    assert found.status == "not_answerable"
    assert not found.rows
    assert private not in found.model_dump_json()
    if stage == "review":
        assert found.refusal.code == "review.relationship_unconfirmed"
        assert not found.columns and found.read is None and found.total_rows is None
        # The model's mended reading takes the other role: not run. A person's pick is not read
        # again: it would be the same query, run and reviewed twice.
        assert len(reviews) == 1
    if stage == "cap":
        assert found.fallthrough[0].kind == "cost.cap"


def test_a_role_a_person_picked_stays_theirs_where_the_rows_so_far_reach_one(monkeypatch):
    """The analysis read both relationships to take every flight to one airport, so a plan may
    follow either. The person picked one of them all the same: a later path is not told which,
    and their pick holds the day the two part."""
    known, spec, rows = selected()
    fact = SameRows(
        table="d.flights", other_table="d.airports", paths=[[j.id] for j in known.joins],
        read=[reads([j]) for j in known.joins], rows=60, met=60,
    )  # fmt: skip
    known = known.model_copy(update={"same_rows": [fact]})

    def unsupported(*_args, **_kwargs):
        raise Unsupported("plan.unplanned", field="via")

    monkeypatch.setattr(answer_module.plan_compiler, "compile_plan", unsupported)
    found = run("replay", known, spec, on_duck(known, rows))
    assert found.status == "not_answerable" and not found.rows
    assert found.fallthrough[0].held_by == "join.via"


def test_a_role_the_model_wrote_unasked_on_a_spec_the_plan_never_read_goes_on(monkeypatch):
    """The role is the model's, read from the question's words, and the plan refused the
    spec before it ran: the later paths read the same words and take their own joins
    (2026-12-05 ruling, extended; BIRD-Interact s2, 2026-12-06). The model is asked once
    more, and a reading of it that changes the role is not run."""
    known, spec, rows = selected()

    def unsupported(*_args, **_kwargs):
        raise Unsupported("plan.unplanned", field="via")

    monkeypatch.setattr(answer_module.plan_compiler, "compile_plan", unsupported)
    model = ChangingModel(spec)
    asked: list[str] = []

    def later(*_args):
        asked.append("direct")
        return PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])

    found = answer(
        "출발 주별 항공편 수", known, client=model, model_id="scripted",
        engine=ModelSpecEngine(model, "scripted"), run_sql=on_duck(known, rows),
        today=date(2026, 11, 5), later=[Path("direct", later)],
    )  # fmt: skip
    assert model.calls == 2 and asked == ["direct"]
    assert (found.status, found.engine) == ("answered", "direct")
    assert found.fallthrough[0].kind == "compile"
    assert found.fallthrough[0].code == "plan.unplanned"


def only_one():
    """`selected` over a knowledge holding one of the two relationships: the one it names."""
    known, spec, rows = selected()
    return (
        known.model_copy(update={"joins": [j for j in known.joins if j.id == "origin"]}),
        spec,
        rows,
    )


def doubting(monkeypatch):
    monkeypatch.setattr(
        answer_module,
        "review",
        lambda *_args, **_kwargs: (
            Review(answers=False, kind="breakdown", problem="Not confirmed.", stated="출발 주"),
            {},
        ),
    )


def over_the_only_one(known, spec, run_sql, *later, check=False):
    return answer(
        "출발 주별 항공편 수", known, client=None, model_id="scripted",
        engine=ReplayEngine(spec), run_sql=run_sql, today=date(2026, 11, 5), check=check,
        later=[Path("direct", lambda *_, got=got: got) for got in later],
    )  # fmt: skip


def test_a_named_relationship_that_is_the_only_one_is_no_selection_and_its_doubt_passes_on(
    monkeypatch,
):
    """A path named that is the one relationship between its tables is the join every
    path takes unasked (plan_only.chooses_a_role): a doubted answer over it is read again
    and kept beside its doubt, as any other is, for the later paths to answer over; never
    refused as a relationship left unconfirmed."""
    known, spec, rows = only_one()
    doubting(monkeypatch)
    found = over_the_only_one(known, spec, on_duck(known, rows), check=True)
    assert found.refusal is None and found.status == "answered"
    assert "answer.retried_doubted" in [n.code for n in found.notes]
    assert [(f.kind, f.held_by) for f in found.fallthrough] == [("doubted", "")]
    # The same doubt over one of two relationships is refused (the test above).
    two, _, _ = selected()
    assert len(two.joins) == 2


def test_an_answer_over_the_only_relationship_that_failed_is_the_later_paths_to_give():
    """Failed to run, or run and empty of figures: the later path reads the question by the
    same one join (2026-12-26: an answer over it, once doubted, was held from every path and
    the question ended with none)."""
    known, spec, _ = only_one()
    shown = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])

    def stopped(*_args):
        raise QueryFailed("no such column")

    failed = over_the_only_one(known, spec, stopped, shown)
    assert (failed.status, failed.engine) == ("answered", "direct")
    assert [(f.kind, f.held_by) for f in failed.fallthrough] == [("run", "")]
    # One of two relationships, chosen: no later path is told which, so none is asked.
    known, spec, _ = selected()
    held = over_the_only_one(known, spec, stopped, shown)
    assert held.status == "not_answerable" and not held.rows
    assert [(f.kind, f.held_by) for f in held.fallthrough] == [("plan_refused", "join.via")]


def test_a_doubted_answer_over_the_only_relationship_gives_way_to_a_later_path_s(monkeypatch):
    known, spec, rows = only_one()
    # The spec's answer is doubted each time it is read; the later path's is not.
    doubts = iter([False, False, True])
    monkeypatch.setattr(
        answer_module,
        "review",
        lambda *_args, **_kwargs: (
            Review(answers=True)
            if next(doubts)
            else Review(answers=False, kind="condition_extra", problem="Not asked.", stated=""),
            {},
        ),
    )
    shown = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    found = over_the_only_one(known, spec, on_duck(known, rows), shown, check=True)
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["1"]])
    assert [(f.kind, f.held_by) for f in found.fallthrough] == [("doubted", "")]


@pytest.mark.parametrize("kind", ["shape", "intent", "compile", SENT_BACK])
def test_a_role_written_unasked_goes_on_where_the_plan_gave_no_reading_of_its_rows(kind):
    known, spec, _ = selected()
    first = Answer(question="q", status="not_answerable", knowledge_version=1, spec=spec)
    fell = Fallthrough(engine="queryspec", kind=kind, reason="told")
    assert _held(first, fell, known, "q") == (first, fell)
    # The one of the two a person picked is told to no later path.
    picked = first.model_copy(update={"spec_engine": ReplayEngine.name})
    _, held = _held(picked, fell, known, "q")
    assert held is not None and (held.kind, held.held_by) == ("plan_refused", "join.via")


@pytest.mark.parametrize("kind", ["run", "empty", "doubted"])
def test_a_role_the_plan_ran_is_held_only_where_it_was_a_choice(kind):
    known, spec, _ = selected()
    first = Answer(question="q", status="not_answerable", knowledge_version=1, spec=spec)
    fell = Fallthrough(engine="queryspec", kind=kind, reason="told")
    _, held = _held(first, fell, known, "q")
    assert held is not None and (held.kind, held.held_by) == ("plan_refused", "join.via")
    known, _, _ = only_one()
    assert _held(first, fell, known, "q") == (first, fell)
