"""A question back offering ways to aggregate a column of which each subject the answer
shows has one value (largest, average, smallest, total of a site's own area) is no choice:
never asked, read again with the value shown for each subject (query/per_subject.py). A
column of the rows counted under each subject (many a subject) is a real choice, still
asked. Decided by the knowledge's keys and joins, never by the options' words (2026-12-06,
BIRD-Interact s2o/s2p: such an ask spent a turn, and the definitions the answer needed came
too late). Synthetic tables and rows."""

from test_query import FakeModel, told
from test_query_semantics import TODAY, column, join, on_duck, snapshot, table

from core.knowledge.model import TermRef
from core.query.answer import answer
from core.query.per_subject import asked_per_subject, subjects
from core.query.spec import Clarification, Dimension, Measure, Option, QuerySpec

SITES = table(
    "farm.sites",
    [
        column("site_id", "string", "identifier"),
        column("name", "string", "attribute"),
        column("zone", "string", "code", values=["N", "S"]),
        column("area_ha", "double", "measure"),
    ],
    role="dimension",
    key_columns=["site_id"],
    key_verified=True,
)
UPKEEP = table(
    "farm.upkeep",
    [
        column("job_id", "string", "identifier"),
        column("site_id", "string", "identifier"),
        column("cost", "double", "measure"),
    ],
    key_columns=["job_id"],
    key_verified=True,
)
KNOWN = snapshot([SITES, UPKEEP], [join("farm.upkeep", "farm.sites", ("site_id", "site_id"))])
ROWS = {
    "farm.sites": [("A", "Ash", "N", 40.0), ("B", "Birch", "S", 15.0), ("C", "Cedar", "N", 5.0)],
    "farm.upkeep": [
        ("j1", "A", 100.0),
        ("j2", "A", 200.0),
        ("j3", "A", 300.0),
        ("j4", "B", 30.0),
        ("j5", "C", 10.0),
    ],
}
WAYS = ["Largest", "Average", "Smallest", "Total"]


def _ways(table_id, column_name, kind="choice"):
    return Clarification(
        kind=kind,
        term="area",
        question="Which area figure?",
        options=[
            Option(label=f"{way} area", refers=[TermRef(table=table_id, column=column_name)])
            for way in WAYS
        ],
    )


def _by(table_id, column_name):
    return Dimension(table=table_id, column=column_name, label=column_name)


TOTAL = Measure(table="farm.upkeep", column="cost", aggregation="sum", label="upkeep cost")


def _asking(dimensions, asking):
    return QuerySpec(answerable=False, measures=[TOTAL], dimensions=dimensions, clarify=asking)


def test_a_site_s_own_column_asked_as_ways_to_aggregate_is_no_choice():
    spec = _asking([_by("farm.sites", "site_id")], _ways("farm.sites", "area_ha"))
    assert asked_per_subject(KNOWN, spec) == TermRef(table="farm.sites", column="area_ha")
    # The rows broken down by the child's key column of the site: the site is the subject.
    by_child = _asking([_by("farm.upkeep", "site_id")], _ways("farm.sites", "area_ha", "term"))
    assert subjects(KNOWN, by_child) == {"farm.sites"}
    assert asked_per_subject(KNOWN, by_child) is not None


def test_a_column_of_the_rows_counted_under_each_subject_is_a_real_choice():
    # Each site has many upkeep jobs: the largest, average or total cost of them differ.
    spec = _asking([_by("farm.sites", "site_id")], _ways("farm.upkeep", "cost"))
    assert asked_per_subject(KNOWN, spec) is None


def test_no_subject_or_one_with_many_sites_keeps_the_question_back():
    # Across every site, or by a zone holding several sites: the area is aggregated.
    assert asked_per_subject(KNOWN, _asking([], _ways("farm.sites", "area_ha"))) is None
    by_zone = _asking([_by("farm.sites", "zone")], _ways("farm.sites", "area_ha"))
    assert asked_per_subject(KNOWN, by_zone) is None
    # Options told apart by anything but words (another column, a value) are a choice.
    asking = _ways("farm.sites", "area_ha")
    asking.options[1] = Option(label="Zone", refers=[TermRef(table="farm.sites", column="zone")])
    assert asked_per_subject(KNOWN, _asking([_by("farm.sites", "site_id")], asking)) is None
    # No key counted: nothing is said.
    unkeyed = SITES.model_copy(update={"key_verified": False})
    shot = KNOWN.model_copy(update={"tables": [unkeyed, UPKEEP]})
    spec = _asking([_by("farm.sites", "site_id")], _ways("farm.sites", "area_ha"))
    assert asked_per_subject(shot, spec) is None


def _asked(first: QuerySpec, then: QuerySpec | None = None):
    class Model(FakeModel):
        def converse(self, **request):
            later = then if self.calls and then is not None else first
            self.spec = later.model_dump(mode="json")
            return super().converse(**request)

    model = Model({})
    found = answer(
        "For each site, show its name, area in hectares and total upkeep cost.",
        KNOWN,
        client=model,
        model_id="m",
        run_sql=on_duck(KNOWN, ROWS),
        today=TODAY,
        later=(),
    )
    return found, model


def test_asked_so_it_is_read_again_and_answered_with_each_site_s_own_value():
    ask = _asking(
        [_by("farm.sites", "site_id"), _by("farm.sites", "name")], _ways("farm.sites", "area_ha")
    )
    shown = QuerySpec(
        answerable=True,
        measures=[TOTAL],
        dimensions=[
            _by("farm.sites", "site_id"),
            _by("farm.sites", "name"),
            _by("farm.sites", "area_ha"),
        ],
    )
    found, model = _asked(ask, shown)
    assert found.status == "answered", found.message
    assert sorted(found.rows) == [
        ["A", "Ash", "40.0", "600.0"],
        ["B", "Birch", "15.0", "30.0"],
        ["C", "Cedar", "5.0", "10.0"],
    ]
    assert len(model.calls) == 2
    assert "farm.sites.area_ha holds one value for each row" in told(model.calls[1])


def test_a_real_choice_is_still_asked():
    ask = _asking([_by("farm.sites", "site_id")], _ways("farm.upkeep", "cost"))
    found, model = _asked(ask)
    assert found.status == "needs_clarification"
    assert [o.label for o in found.clarification.options] == [f"{w} area" for w in WAYS]
    assert len(model.calls) == 1


def test_asked_so_again_after_it_was_read_again_it_is_asked_as_written():
    ask = _asking([_by("farm.sites", "site_id")], _ways("farm.sites", "area_ha"))
    found, model = _asked(ask)
    assert found.status == "needs_clarification"
    assert len(model.calls) == 2  # read again once, never in a loop
