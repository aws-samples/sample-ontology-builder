"""What kept the rows of the answer before a follow-up and keeps its own no more is said on the
answer, unless the answer shows what is in its place (left_out.py). Scripted engines, no model."""

from datetime import UTC, datetime

import pytest
from test_default_filter import SAID_SO, SUM, WEB, _Talk
from test_held_answer import BY_CUSTOMER, NoModel
from test_plan_held import ROWS, SCORE_WORDS, avg_of, high, score, spec
from test_query_semantics import TODAY, column, on_duck, snapshot, table
from test_spec_edit import (
    AGED,
    AUG,
    COUNT,
    GRID,
    HIGH_OR_IDLE,
    JUL,
    LOST,
    METER,
    METRICS,
    NOWHERE,
    OPENED,
    PLACES,
    SEGMENT_A,
    SITES,
    USED,
    Edits,
    _held_snapshot,
    by,
    derived,
    held_spec,
    shown,
    total,
    where,
)
from test_spec_forms import AVERAGE, HIGH, IDLE, LOW, N, inner, over

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionStructure,
    TermKnowledge,
    TextForm,
    ValueLabel,
)
from core.query.answer import _left_out_notes, answer
from core.query.engines import Authored
from core.query.left_out import left_out_notes
from core.query.plan.held import placed
from core.query.previous_answer import PreviousAnswer, following
from core.query.spec import Condition, QuerySpec
from core.query.spec_edit import SpecChange, SpecEdit

SAID = "앞 질문의 조건({})을 빼고 계산했습니다."


def told(before: QuerySpec, after: QuerySpec, held=None, snap=PLACES, beside=()) -> str:
    """What the answer of the edit says it left out, "" where it says nothing."""
    notes = left_out_notes(before, after, held or {}, beside, snap)
    assert [n.code for n in notes] in ([], ["scope.previous_left_out"])
    words = notes[0].text if notes else SAID.format("")
    assert words.startswith("앞 질문의 조건(") and words.endswith(")을 빼고 계산했습니다.")
    return words.removeprefix("앞 질문의 조건(").removesuffix(")을 빼고 계산했습니다.")


# What is said.


@pytest.mark.parametrize(
    ("label", "value"), [("부하 등급", "높음"), ("Load band", "Busy"), ("負荷区分", "高い")]
)
def test_a_condition_left_out_is_said_by_the_names_its_reader_knows(label, value):
    """ "And of all of them?": the busy ones' condition is gone, by its column's label and its
    code's."""
    names = {"High": ValueLabel(display=value)}
    load = column("load_band", "string", "code", label=label, value_labels=names)
    meters = table("grid.meters", [column("kwh", "double", "measure"), load])
    known = snapshot([meters])
    before = spec(measures=[USED], filters=[HIGH])
    assert told(before, spec(measures=[USED]), snap=known) == f"{label} = {value}"
    # A code no label names, a list and a range, as they are.
    several = spec(measures=[USED], filters=[where("load_band", ["High", "Low"], "in")])
    assert told(several, spec(measures=[USED]), snap=known) == f"{label} = {value}, Low"
    for op in ("!=", "not in"):
        apart = spec(measures=[USED], filters=[where("load_band", ["Low"], op)])
        assert told(apart, spec(measures=[USED]), snap=known) == f"{label} ≠ Low"
    between = spec(measures=[USED], filters=[where("kwh", ["10", "20"], "between")])
    assert told(between, spec(measures=[USED]), snap=known) == "kwh = 10~20"


def test_every_part_left_out_is_said_once():
    before = shown(filters=[HIGH, where("site_ref", "S1")], period=AUG)
    all_gone = "Load band = Heavy use, Site ID = S1, 2026-08-01~2026-08-31"
    assert told(before, shown(dimensions=[METER])) == all_gone
    assert told(before, shown(filters=[HIGH], dimensions=[METER])) == (
        "Site ID = S1, 2026-08-01~2026-08-31"
    )
    assert told(before, before) == ""
    # Both of the question and of the rows it counts within, it is one.
    twice = spec(over=inner(filters=[HIGH]), measures=[AVERAGE], filters=[HIGH])
    assert told(twice, spec(over=inner(), measures=[AVERAGE])) == "Load band = Heavy use"


def test_a_period_left_out_is_said_by_its_days():
    one_day = AUG | {"end": "2026-08-01"}
    opened = {"column": {"table": "grid.sites", "column": "opened_on"}}
    assert told(shown(period=AUG), shown()) == "2026-08-01~2026-08-31"
    assert told(shown(period=one_day), shown()) == "2026-08-01"
    assert told(shown(period=AUG | opened), shown()) == "Opened on 2026-08-01~2026-08-31"
    # By month, every month there is one of is shown: not August alone.
    monthly = by("installed_on", "Month", time_grain="month")
    assert told(shown(period=AUG), shown(dimensions=[monthly])) == "2026-08-01~2026-08-31"


def test_conditions_held_to_as_one_are_said_as_they_are_read():
    any_of = "Load band = Heavy use 또는 Energy used < 10"
    assert told(shown(filters=[HIGH_OR_IDLE]), shown()) == any_of
    both = {"any_of": [{"all_of": [HIGH, where("lost", "5", ">")]}, IDLE]}
    assert told(shown(filters=[both]), shown()) == (
        "(Load band = Heavy use 그리고 Energy lost > 5) 또는 Energy used < 10"
    )
    neither = {"none_of": HIGH_OR_IDLE["any_of"]}
    assert told(shown(filters=[neither]), shown()) == f"({any_of})이(가) 아님"
    # None of one is what is not it.
    for op in ("=", "in"):
        apart = {"none_of": [HIGH | {"op": op}]}
        assert told(shown(filters=[apart]), shown()) == "Load band ≠ Heavy use"
    assert told(shown(filters=[{"none_of": [IDLE]}]), shown()) == "Energy used < 10이(가) 아님"
    # The rows of another table, and days from a date or while a row there lasts.
    assert told(shown(rows_in=[NOWHERE]), shown()) == "≠ Places (Opened on ≥ 2026-01-01)"
    assert told(shown(windows=[AGED]), shown()) == "0d ≤ Installed on - Opened on < 30d"
    lasting = {
        "column": {"table": "grid.meters", "column": "installed_on"},
        "table": "grid.sites",
        "start": "opened_on",
        "end": "closed_on",
    }
    assert told(shown(during=lasting), shown()) == "Opened on ≤ Installed on ≤ closed_on"


@pytest.mark.parametrize("label", ["손실률", "Loss rate", "損失率"])
def test_a_number_compared_is_said_by_what_it_was_called(label):
    ref = {"column": {"table": "grid.meters", "column": "lost"}}
    used = {"column": {"table": "grid.meters", "column": "kwh"}}
    rate = {"op": "/", "left": ref, "right": used}
    kept = {"compared": {"expression": rate, "op": ">=", "value": 1234567}}
    figure = {
        "table": "grid.meters",
        "aggregation": "avg",
        "expression": rate,
        "label": label,
    }
    before = shown(measures=[figure, USED], filters=[kept])
    assert told(before, shown()) == f"{label} ≥ 1234567"
    # Held to another, or computed of the same columns another way, it is changed.
    lower = {"compared": kept["compared"] | {"value": 5}}
    turned = {"compared": kept["compared"] | {"expression": rate | {"op": "-"}}}
    for other in (lower, turned):
        assert told(before, shown(filters=[other])) == ""
    # One it did not show is said by what it is computed of.
    assert told(shown(filters=[kept]), shown()) == "Energy lost / Energy used ≥ 1234567"


@pytest.mark.parametrize("label", ["사용량", "Energy", "使用量"])
def test_what_a_group_s_figure_was_held_to_is_said(label):
    """ "The meters above a million kWh", then "the ten highest": those are among all of them."""
    used, budget = total("kwh", label), total("lost", "Budget")
    having = {"measure": 0, "op": ">", "value": 1000000}
    before = shown(measures=[used, budget], compare=[having])
    assert told(before, shown(measures=[used], top={"n": 10})) == f"{label} > 1000000"
    # Its figure asked for no more, it is gone all the same.
    assert told(before, shown(measures=[LOST])) == f"{label} > 1000000"
    beside = shown(measures=[used, budget], compare=[{"measure": 0, "op": ">", "other": 1}])
    assert told(beside, shown(measures=[used])) == f"{label} > Budget"
    # Held to another number, or by a condition of the question asked of it, it is changed.
    assert told(before, shown(measures=[used], compare=[having | {"value": 5}])) == ""
    within = inner(measures=[used])
    assert told(before, spec(over=within, measures=[N], filters=[over("5")])) == ""
    assert told(before, spec(over=within, measures=[N])) == f"{label} > 1000000"


# What stands in its place, which the answer shows.


@pytest.mark.parametrize(
    "after",
    [
        {"filters": [LOW]},
        {"filters": [HIGH_OR_IDLE]},
        {"filters": [{"none_of": [LOW]}]},
        {"dimensions": [by("load_band", "Load")]},
        {"measures": [USED, total("kwh", "Busy", filters=[HIGH])]},
        {"measures": [USED, total("kwh", "Quiet", filters=[LOW])]},
        {"dimensions": [by("labels", "Busy", labels=None) | {"column": "load_band"}]},
    ],
    ids=["another value", "one of several", "not another", "each", "one figure", "other", "named"],
)
def test_what_the_answer_shows_in_its_place_is_not_said(after):
    assert told(shown(filters=[HIGH]), shown(**after)) == ""
    assert told(shown(filters=[HIGH]), shown()) == "Load band = Heavy use"


def test_what_was_there_before_is_in_the_place_of_nothing():
    """A figure of the quiet ones stood beside the busy condition, for itself."""
    quiet = total("kwh", "Quiet", filters=[LOW])
    before = shown(measures=[LOST, quiet], filters=[HIGH])
    assert told(before, shown(measures=[LOST, quiet])) == "Load band = Heavy use"
    # Nor is a breakdown of the rows counted within, which nobody sees.
    within = spec(over=inner(dimensions=[METER, by("load_band", "Load")]), measures=[AVERAGE])
    assert told(shown(filters=[HIGH]), within) == "Load band = Heavy use"
    # A breakdown shown is seen, there before or not.
    broken = [METER, by("load_band", "Load")]
    assert told(shown(filters=[HIGH], dimensions=broken), shown(dimensions=broken)) == ""


def test_other_days_are_in_the_place_of_a_period():
    day = where("installed_on", "2026-07-31")
    each = [total("kwh", "July", filters=[day]), total("kwh", "June", filters=[day])]
    assert told(shown(period=AUG), shown(period=JUL)) == ""
    assert told(shown(period=AUG), shown(filters=[day])) == ""
    # "How many more than in July?": each figure is of its own days.
    assert told(shown(period=AUG), shown(measures=each)) == ""
    assert told(shown(filters=[day]), shown(period=AUG)) == ""
    # When a site opened is no day of what a meter used, nor the other way about.
    assert told(shown(period=AUG), shown(filters=[OPENED])) == "2026-08-01~2026-08-31"
    assert told(shown(filters=[OPENED]), shown(period=AUG)) == "Opened on ≥ 2026-01-01"
    # Days that stood there before are in the place of none.
    dated = [total("kwh", "July", filters=[day]), USED]
    assert told(shown(measures=dated, period=AUG), shown(measures=dated)) == (
        "2026-08-01~2026-08-31"
    )


def test_the_rows_of_a_table_counted_now_are_rows_it_has():
    """ "The meters of sites opened since January", then "how many sites is that?" """
    sites = {"table": "grid.sites", "aggregation": "count", "label": "Sites"}
    somewhere = {"table": "grid.sites"}
    assert told(shown(rows_in=[somewhere]), spec(measures=[sites])) == ""
    assert told(shown(rows_in=[somewhere]), shown()) == "Places"
    later = {"table": "grid.sites", "filters": [OPENED]}
    assert told(shown(rows_in=[somewhere]), shown(rows_in=[later])) == ""


# What one figure is held to alone.


def test_what_every_figure_was_held_to_is_what_the_question_was():
    """ "How much do the busy ones use?", then "and how many are there?": of all, unsaid."""
    meters = shown(measures=[{"table": "grid.meters", "aggregation": "count", "label": "n"}])
    busy = total("kwh", "Used", filters=[HIGH])
    assert told(shown(measures=[busy]), meters) == "Load band = Heavy use"
    both = [busy, total("lost", "Lost", filters=[IDLE, HIGH])]
    assert told(shown(measures=both), meters) == "Load band = Heavy use"
    # A figure made of those counts no rows of its own.
    assert told(shown(measures=[*both, derived(0, 1)]), meters) == "Load band = Heavy use"
    assert told(shown(measures=[*both, USED]), meters) == ""
    elsewhere = [total("kwh", "Used", rows_in=[NOWHERE]), total("lost", "L", rows_in=[NOWHERE])]
    assert told(shown(measures=elsewhere), meters) == "≠ Places (Opened on ≥ 2026-01-01)"
    assert told(shown(measures=[*elsewhere, USED]), meters) == ""


def test_what_one_figure_of_several_was_held_to_goes_with_it():
    busy, whole = total("kwh", "Busy", filters=[HIGH]), total("kwh", "All")
    before = shown(measures=[busy, whole])
    # "Without the busy ones' column": the other figure is the one it was.
    assert told(before, shown(measures=[whole])) == ""
    assert told(before, shown(measures=[LOST])) == ""
    # It is asked for still, of all of them.
    assert told(shown(measures=[busy, LOST]), shown(measures=[whole, LOST])) == (
        "Load band = Heavy use"
    )
    # Both are asked for still, and one of them lost what made it that.
    assert told(before, shown(measures=[whole, total("kwh", "Busy")])) == "Load band = Heavy use"
    assert told(before, shown(measures=[total("kwh", "Busy"), whole])) == "Load band = Heavy use"
    # Each is the one it was, wherever it stands.
    assert told(before, shown(measures=[whole, busy])) == ""
    # Two of them in one total are no more the one than the other.
    quiet = total("kwh", "Quiet", filters=[LOW])
    assert told(shown(measures=[busy, quiet, LOST]), shown(measures=[whole, LOST])) == ""
    assert told(shown(measures=[busy, quiet, LOST]), shown(measures=[busy, whole, LOST])) == (
        "Load band = Quiet"
    )


# What people or documents defined, by its word.


@pytest.mark.parametrize("word", ["과부하", "overloaded", "過負荷"])
def test_a_concept_left_out_is_said_by_its_word(word):
    def concept(term: str, condition: dict) -> TermKnowledge:
        return TermKnowledge(
            term=term,
            meaning="load band",
            source="user",
            added_by="u",
            added_at=datetime(2026, 1, 1, tzinfo=UTC),
            i18n={"en": TextForm(label=f"{term} meter", origin="edited", basis="")},
            structure=DefinitionStructure(
                table="grid.meters",
                conditions=[DefinitionCondition.model_validate(condition)],
            ),
        )

    terms = [concept(word, HIGH), concept("quiet", LOW), concept("old", IDLE)]
    known = snapshot([*GRID.tables, SITES], metrics=METRICS, terms=terms)

    def within(term: str, condition: dict, **fields) -> QuerySpec:
        return shown(used_terms=[term], filters=[condition | {"defined": term}], **fields)

    before = within(word, HIGH)
    assert told(before, shown(), snap=known) == word
    assert told(before, within("old", IDLE), snap=known) == word
    # Another concept of the same column is in its place, as another value is.
    assert told(before, within("quiet", LOW), snap=known) == ""
    assert told(before, before, snap=known) == ""
    out = shown(excluded_terms=[word], filters=[{"none_of": [HIGH | {"defined": word}]}])
    assert told(out, shown(), snap=known) == f"≠ {word}"


def test_a_definition_that_kept_the_rows_is_said_by_its_word():
    d, limit = score(), high()
    known = {d.id: d, limit.id: limit}
    bank = _held_snapshot(d)

    def of(*filters: dict, **fields) -> QuerySpec:
        measures = [avg_of({"definition": d.id})]
        return placed(spec(measures=measures, filters=list(filters), **fields), known).spec

    before = of({"definition": limit.id})
    assert told(before, of(), known, bank) == limit.term
    assert told(before, before, known, bank) == ""
    # The limit it names, held to another way: another number is in its place.
    ratio = {"table": "bank.risk", "column": "overdue_ratio", "op": ">", "value": "0.2"}
    assert told(before, of(ratio), known, bank) == ""
    # What computes a figure keeps no row of it.
    assert (
        told(before, spec(measures=[COUNT], filters=[{"definition": limit.id}]), known, bank) == ""
    )


# Robustness.


def test_a_table_the_knowledge_has_no_more_is_said_by_its_columns_names():
    gone = snapshot([SITES])
    opened = {"column": {"table": "grid.meters", "column": "installed_on"}}
    before = shown(filters=[HIGH], windows=[AGED], period=AUG | opened)
    assert told(before, shown(dimensions=[METER]), snap=gone) == (
        "load_band = High, 0d ≤ installed_on - Opened on < 30d, installed_on 2026-08-01~2026-08-31"
    )


def test_what_the_edit_says_of_the_whole_question_is_there():
    """A condition the code read as the definition's own (restated_rows) is said, not left out."""
    before = shown(filters=[HIGH])
    assert told(before, shown(), beside=[Condition.model_validate(HIGH)]) == ""
    assert told(before, shown(), beside=[Condition.model_validate(LOW)]) == ""


# On the answer.


def followed(engine, before: QuerySpec, question: str):
    d = score()
    snap = _held_snapshot(d)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
    with following(previous):
        return answer(
            question,
            snap,
            client=NoModel(),
            model_id="m",
            engine=engine,
            run_sql=on_duck(snap, ROWS),
            today=TODAY,
            answered=[{"term": "risk score", "meaning": SCORE_WORDS, "asked": "formula"}],
            later=(),
            check=False,
        )


def _codes(found) -> list[str]:
    return [n.code for n in found.notes if n.code.startswith(("scope.", "sent_back."))]


WHOLE = {
    "answerable": True,
    "measures": [avg_of({"definition": score().id})],
    "dimensions": BY_CUSTOMER,
}


@pytest.mark.parametrize("question", ["전체 고객은?", "and of all customers?", "全顧客では？"])  # noqa: RUF001
def test_an_answer_says_the_condition_its_writer_says_it_removed(question):
    before = held_spec(score(), filters=[SEGMENT_A])
    removed = [SpecChange(part="subject", previous="segment = A")]
    found = followed(Edits([(WHOLE, removed)]), before, question)
    assert found.status == "answered"
    assert _codes(found) == ["scope.previous_left_out"]
    [said] = [n for n in found.notes if n.code == "scope.previous_left_out"]
    assert said.text == SAID.format("segment = A")
    # Kept, it says nothing.
    kept = Edits([(WHOLE | {"filters": [SEGMENT_A]}, [])])
    assert _codes(followed(kept, before, question)) == []


def test_one_lost_again_after_it_was_sent_back_is_said_too():
    before = held_spec(score(), filters=[SEGMENT_A])
    engine = Edits([(WHOLE, [])])
    found = followed(engine, before, "and of each customer?")
    assert found.status == "answered" and len(engine.asked) == 2
    assert sorted(_codes(found)) == ["scope.previous_left_out", "sent_back.unkept"]


def test_a_new_question_left_nothing_out():
    class New(Edits):
        def author(self, request) -> Authored:
            made = super().author(request)
            return Authored(made.spec, {}, edit=SpecEdit(edits_previous=False))

    before = held_spec(score(), filters=[SEGMENT_A])
    found = followed(New([(WHOLE, [])]), before, "average risk score by customer?")
    assert found.status == "answered" and _codes(found) == []


@pytest.mark.parametrize("language", list(SAID_SO))
def test_a_default_filter_is_said_by_its_own_note_alone(language):
    """The condition the code placed on the answer before is no condition of its writer's."""
    talk = _Talk(SAID_SO[language])
    talk.ask(SAID_SO[language]["sales"], filters=[WEB])
    assert talk.previous is not None and talk.previous.spec is not None
    placed_too = [c.column for c in talk.previous.spec.filters if isinstance(c, Condition)]
    assert sorted(placed_too) == ["channel", "region"]

    def notes(**fields) -> list[str]:
        given = QuerySpec.model_validate({"answerable": True, "measures": [SUM], **fields})
        edit = Authored(given, {}, edit=SpecEdit(edits_previous=True))
        with following(talk.previous):
            return [n.text for n in _left_out_notes(talk.known, edit, given, ())]

    assert notes(filters=[WEB]) == []
    assert notes() == [SAID.format("channel = web")]
