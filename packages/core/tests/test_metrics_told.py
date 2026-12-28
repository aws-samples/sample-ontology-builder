"""A document's definition and a metric of its word, told one or two by what each computes
(core.query.metrics_told), where the structure read of the definition does not hold it whole.
Synthetic tables and wording."""

from collections.abc import Sequence

import pytest
from test_held_answer import NoModel, Writes
from test_query_semantics import TODAY, column, join, on_duck, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.document_definitions import (
    DocumentDefinition,
    PairBinding,
    PairWords,
    ReadCalculation,
    for_questions,
    still_held,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import (
    CodeSet,
    JsonField,
    KnowledgeSnapshot,
    MetricKnowledge,
    TermKnowledge,
)
from core.query.answer import answer
from core.query.definition_choice import (
    definition_choice,
    document_definition_notes,
    document_terms,
    with_document_held,
)
from core.query.document_calculation import as_read
from core.query.document_held import document_id, minted
from core.query.held import HeldDefinition, held_id, held_in
from core.query.metrics_told import (
    applied_over,
    as_documented,
    repair,
    taken_otherwise,
    told_by_calculation,
)
from core.query.plan.held import collapsed, referenced
from core.query.spec import ConditionTree, QuerySpec
from core.query.spec_attempt import read_held
from core.query.terms import term_from_option

CRATE, LINE, CODE = "yard.crate", "yard.line", "yard.code"
CRATES = table(
    CRATE,
    [
        column("crate_no", "string", "identifier"),
        column("mark", "string", "code", values=["bad", "worn", "fine"]),
        column("seal", "string", "code", values=["broken", "whole"]),
        column("kilos", "double", "measure"),
        column("late_h", "double", "measure"),
        column("packed", "date", "time"),
        column("left", "date", "time"),
        column(
            "scan",
            "string",
            "attribute",
            json_fields=[JsonField(path=["dents"], kind="number", seen=3)],
        ),
    ],
    key_columns=["crate_no"],
)
LINES = table(
    LINE,
    [
        column("line_no", "string", "identifier"),
        column("crate_no", "string", "identifier"),
        column("kilos", "double", "measure"),
    ],
    key_columns=["line_no"],
)
CODES = table(CODE, [column("part", "string", "code"), column("code", "string", "code")])
# Marks a dictionary lists together: which they are on rows made here is not known.
HURT = CodeSet(
    id="yard.code#part=hurt",
    name="hurt",
    table=CODE,
    code_column="code",
    key=[("part", "hurt")],
    codes=["bad", "worn"],
    columns=[f"{CRATE}.mark"],
)
ROWS = {
    CRATE: [
        ("c1", "bad", "whole", 10.0, 0.5, "2026-03-01", "2026-03-02", '{"dents": 4}'),
        ("c2", "fine", "broken", 20.0, 2.0, "2026-03-01", "2026-03-05", '{"dents": 1}'),
        ("c3", "worn", "broken", 30.0, 0.0, "2026-03-02", "2026-03-03", '{"dents": 2}'),
        ("c4", "fine", "whole", 40.0, 3.0, "2026-03-04", None, None),
    ],
    LINE: [("l1", "c1", 4.0), ("l2", "c1", 6.0)],
}


def of(column_: str, op: str, value=None, table_: str = CRATE) -> dict:
    return {"table": table_, "column": column_, "op": op, "value": value or ""}


def metric(name: str, aggregation: str, target: str | None, *rows: tuple, at=CRATE, **more):
    return MetricKnowledge(
        id=f"{at}.{name}",
        name=name,
        label=more.pop("label", name),
        table=at,
        aggregation=aggregation,
        target_column=target,
        filters=[Filter(column=c, op=op, value=v) for c, op, v in rows],
        time_column=None,
        **more,
    )


def known(*metrics: MetricKnowledge) -> KnowledgeSnapshot:
    joins = [join(LINE, CRATE, ("crate_no", "crate_no"))]
    return snapshot([CRATES, LINES, CODES], joins, metrics, code_sets=[HURT])


def defined(form: dict | None, *metrics: MetricKnowledge, **more) -> DocumentDefinition:
    """A definition its structure leaves uncompared with `metrics`, read into `form`."""
    word = more.pop("word", "Damaged crate")
    meaning = more.pop("meaning", "A damaged crate is one whose mark is bad or seal is broken.")
    d = DocumentDefinition(
        word=word,
        meaning=meaning,
        document_id=more.pop("document_id", "guide"),
        document_name="guide",
        quotes=[meaning],
        pending=[m.id for m in metrics],
        reasons={m.id: "비교 보류: 하나만 맞아도 되는 조건들" for m in metrics},
        **more,
    )
    if form is not None:
        whole = {"table": CRATE, **form}
        held = HeldDefinition(
            id=document_id(d.document_id, word), term=word, words=meaning, whole=True, **whole
        )
        d.calculation = ReadCalculation(held=held.model_dump(mode="json"))
    return d


def rows_of(condition: dict | None, **more) -> dict:
    return {"kind": "condition", "condition": condition, **more}


def figure_of(*measures: dict, **more) -> dict:
    each = [{"label": f"m{i}", **m} for i, m in enumerate(measures)]
    return {"kind": "measures", "measures": each, **more}


def told(form: dict | None, *metrics: MetricKnowledge) -> tuple[list[str], list[str], list[str]]:
    """The names of the metrics the definition is told to be, told not to be, and pending of."""
    d = defined(form, *metrics)
    found = told_by_calculation(known(*metrics), d, [d])
    each = (found.equivalent, found.metrics, found.pending)
    one, two, left = ([i.rpartition(".")[2] for i in x] for x in each)
    return one, two, left


EITHER = {"any_of": [of("mark", "=", "bad"), of("seal", "=", "broken")]}
MANY = {"table": LINE, "aggregation": "count", "op": ">=", "value": 2, "within": "ever"}
OF_LINES = {"thing_rows": {**MANY, "subject": CRATE}}
BAD = metric("bad", "count_distinct", "crate_no", ("mark", "=", "bad"))
COUNT = {"aggregation": "count", "table": CRATE}
KILOS = {"column": {"table": CRATE, "column": "kilos"}}


def late(*rows: dict) -> dict:
    return COUNT | {"filters": list(rows)}


SHARE = {"derive": {"op": "ratio", "of": 0, "other": 1}}
EVERY = metric("every", "count", None)


def share(name: str, *rows: tuple, over: str = "every") -> MetricKnowledge:
    return metric(name, "count_distinct", "crate_no", *rows, divide_by=f"{CRATE}.{over}")


def beside(form: dict, *metrics: MetricKnowledge) -> tuple[list[str], list[str], list[str]]:
    """As `told`, the metric that counts every crate being there for a share of it."""
    d = defined(form, *metrics)
    found = told_by_calculation(known(EVERY, *metrics), d, [d])
    each = (found.equivalent, found.metrics, found.pending)
    one, two, left = ([i.rpartition(".")[2] for i in x] for x in each)
    return one, two, left


# ---- the rows a word names ---------------------------------------------------------------


@pytest.mark.parametrize("counted", [("count_distinct", "crate_no"), ("count", None)])
def test_a_metric_counting_the_same_rows_is_the_documents_word(counted):
    either = {"any_of": [of("mark", "=", "bad"), of("mark", "=", "worn")]}
    listed = metric("listed", *counted, ("mark", "in", ["worn", "bad"]))
    both = metric("both", *counted, ("mark", "=", "bad"), ("seal", "=", "broken"))
    assert told(rows_of(either), listed) == (["listed"], [], [])
    assert told(rows_of(either), both, listed) == (["listed"], ["both"], [])
    every = {"all_of": [of("seal", "=", "broken"), of("mark", "=", "bad")]}
    assert told(rows_of(every), both, listed) == (["both"], ["listed"], [])


@pytest.mark.parametrize(
    "other",
    [
        BAD,
        metric("both", "count", None, ("mark", "=", "bad"), ("seal", "=", "broken")),
        # Whatever else each narrows its rows by.
        metric("heavy", "count", None, ("mark", "=", "bad"), ("kilos", ">", "5")),
    ],
)
def test_a_metric_counting_other_rows_defines_the_word_otherwise(other):
    assert told(rows_of(EITHER), other) == ([], [other.name], [])
    narrower = {"all_of": [EITHER, of("late_h", ">", "1"), of("packed", "is not null")]}
    assert told(rows_of(narrower), other) == ([], [other.name], [])


NOT_OF = {"none_of": [of("late_h", ">", "9"), of("packed", "is null")]}
FILLED = of("mark", "is not null")


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [
        # What one of them alone narrows its rows by: who is counted, values left out.
        ([of("mark", "=", "bad"), of("late_h", ">", "1")], [("mark", "=", "bad")]),
        ([of("mark", "=", "bad"), NOT_OF], [("mark", "=", "bad")]),
        ([{"none_of": [of("mark", "=", "bad"), *NOT_OF["none_of"]]}], [("mark", "!=", "bad")]),
        ([of("mark", "=", "bad"), EITHER["any_of"][1]], [("mark", "in", ["bad"])]),
        ([of("mark", "=", "bad")], [("mark", "=", "bad"), ("kilos", ">", "5")]),
        ([of("mark", "!=", "bad"), FILLED], [("mark", "!=", "bad")]),
        ([of("mark", "!=", "bad"), FILLED], [("mark", "!=", "bad"), ("left", "is null", "")]),
        ([of("mark", "!=", "bad")], [("mark", "!=", "bad"), ("mark", "is not null", "")]),
        ([of("mark", "=", "bad")], []),
        # The same fact, it may be, told by another column.
        ([of("late_h", ">", "1")], [("mark", "=", "worn")]),
        ([EITHER], [("late_h", ">", "1")]),
    ],
)
def test_what_one_of_them_alone_says_of_the_rows_is_no_other_meaning(ours, theirs):
    """Told on rows the two part; the words do not say that they mean two things."""
    other = metric("other", "count", None, *theirs)
    form = rows_of(ours[0] if len(ours) == 1 else {"all_of": ours})
    assert told(form, other) == ([], [], ["other"])
    # As a share of all, or the weight of them.
    late_ = figure_of(late(*ours), COUNT, SHARE)
    assert beside(late_, share("other", *theirs)) == ([], [], ["other"])
    weight = {"aggregation": "sum", "table": CRATE, "column": "kilos"}
    heavy = metric("other", "sum", "kilos", *theirs)
    assert told(figure_of(weight | {"filters": ours}), heavy) == ([], [], ["other"])


def test_whether_a_value_is_there_is_what_a_word_may_mean():
    """One still in the yard, and one that has left it."""
    still, gone = of("left", "is null"), of("left", "is not null")
    for ours, theirs in (
        (still, ("left", "is not null", "")),
        (gone, ("left", "is null", "")),
        (still, ("left", ">", "2026-03-02")),
    ):
        assert told(rows_of(ours), metric("other", "count", None, theirs)) == ([], ["other"], [])
    either = {"any_of": [still, of("mark", "=", "bad")]}
    assert told(rows_of(either), BAD) == ([], ["bad"], [])


def test_a_word_decided_by_the_rows_of_each_thing_too():
    """What the lines of a crate come to is told by no condition of the crate: the two part by
    what both say of it alone."""
    for condition in (None, of("mark", "=", "bad")):
        assert told(rows_of(condition, rows_in=[MANY]), BAD) == ([], [], ["bad"])
    worn = rows_of(of("mark", "=", "worn"), rows_in=[MANY])
    assert told(worn, BAD) == ([], ["bad"], [])
    # As one condition among those of the crate it is told so too.
    for beside_, found in (("bad", ([], [], ["bad"])), ("worn", ([], ["bad"], []))):
        both = {"all_of": [of("mark", "=", beside_), OF_LINES]}
        assert told(rows_of(both), BAD) == found
    assert told(rows_of({"any_of": [of("mark", "=", "worn"), OF_LINES]}), BAD) == ([], [], ["bad"])


BAD_KILOS = metric("heavy", "sum", "kilos", ("mark", "=", "bad"))


def test_another_figure_of_the_rows_says_which_they_are():
    """The total weight of the damaged crates, by the mark alone: the rows of the word are the
    metric's, whatever is made of them. Of the very rows it is no count of them."""
    of_bad = share("of_bad", ("mark", "=", "bad"))
    for other in (BAD_KILOS, of_bad):
        assert beside(rows_of(EITHER), other) == ([], [other.name], []), other.name
        assert beside(rows_of(of("mark", "=", "bad")), other) == ([], [], [other.name]), other.name
    # Of every row, a figure may be of what the others lack; a count of them is not.
    assert beside(rows_of(EITHER), metric("total", "sum", "kilos")) == ([], [], ["total"])
    assert beside(rows_of(EITHER), share("all")) == ([], [], ["all"])


@pytest.mark.parametrize(
    "other",
    [
        metric("lines", "count_distinct", "line_no", at=LINE),
        metric("lines", "count_distinct", "line_no", ("kilos", ">", "1"), at=LINE),
        metric("lost", "count", None, ("mark", "=", "bad"), divide_by=f"{CRATE}.gone"),
    ],
)
def test_a_metric_of_other_rows_or_of_what_is_not_there_is_left(other):
    d = defined(rows_of(EITHER), other)
    assert told_by_calculation(known(other), d, [d]) == d


def test_what_the_rows_made_here_do_not_compute_is_left():
    coded = {"table": CRATE, "column": "mark", "op": "in", "code_set": HURT.id}
    d = defined(rows_of({"any_of": [coded, of("seal", "=", "broken")]}), BAD)
    assert as_read(known(BAD), d, [d]) is not None
    assert told_by_calculation(known(BAD), d, [d]) == d
    # Nor is the middle one of many numbers.
    mean = figure_of({"aggregation": "avg", "table": CRATE, "column": "kilos"})
    assert told(mean, metric("middle", "median", "kilos")) == ([], [], ["middle"])


@pytest.mark.parametrize(
    "form",
    [
        None,
        {"kind": "figure", "figure": KILOS},
        {
            "kind": "classes",
            "labels": {"branches": [{"label": "bad", "when": of("mark", "=", "bad")}]},
        },
    ],
)
def test_a_number_of_a_row_and_classes_are_no_count(form):
    assert told(form, BAD) == ([], [], ["bad"])


def test_a_field_of_a_json_column_is_a_column():
    """What a definition computes of one is told as of any other column."""
    dents = {"expression": {"column": {"table": CRATE, "column": "scan.dents"}}}
    many = {"compared": dents | {"op": ">", "value": 2}}
    one = rows_of({"any_of": [of("mark", "=", "bad"), many]})
    assert told(one, BAD) == ([], ["bad"], [])
    [taken] = taking(settled(one), ASKED, wrote({"metric": DAMAGED.id}), DAMAGED)
    assert taken.metric == DAMAGED


# ---- a figure of many rows ---------------------------------------------------------------


def test_a_share_is_told_by_what_it_is_a_share_of_and_which_rows():
    over_an_hour = figure_of(late(of("late_h", ">", "1")), COUNT, SHARE)
    same = share("same", ("late_h", ">", "1.0"))
    sooner = share("sooner", ("late_h", ">", "0"))
    of_bad = share("of_bad", ("late_h", ">", "1"), over="bad")
    d = defined(over_an_hour, same, sooner, of_bad)
    found = told_by_calculation(known(EVERY, BAD, same, sooner, of_bad), d, [d])
    assert (found.equivalent, found.metrics) == ([same.id], [sooner.id])
    # Of the bad ones alone, whom it is a share of is the metric's own.
    assert found.pending == [of_bad.id] and found.reasons == {
        same.id: "문서의 계산과 지표의 계산이 같습니다",
        sooner.id: "문서의 계산과 지표의 계산이 다릅니다",
        of_bad.id: "비교 보류: 하나만 맞아도 되는 조건들",
    }
    # What it was told of before stands beside.
    before = d.model_copy(update={"metrics": ["m1"], "equivalent": ["m2"], "pending": [same.id]})
    found = told_by_calculation(known(EVERY, same), before, [before])
    assert (found.equivalent, found.metrics) == (["m2", same.id], ["m1"])
    before = before.model_copy(update={"pending": [sooner.id]})
    found = told_by_calculation(known(EVERY, sooner), before, [before])
    assert (found.equivalent, found.metrics) == (["m2"], ["m1", sooner.id])
    # Its count alone is no share of anything.
    count = metric("count", "count", None, ("late_h", ">", "1"))
    assert beside(over_an_hour, count) == ([], ["count"], [])
    # What it is divided by is not there: nothing is told of it.
    lost = share("lost", ("late_h", ">", "1"), over="gone")
    assert beside(over_an_hour, lost) == ([], [], ["lost"])


def test_a_share_told_in_percent_is_no_second_definition():
    hundred = {"op": "*", "left": {"measure": 0}, "right": {"number": 100}}
    percent = {"op": "/", "left": hundred, "right": {"measure": 1}}
    form = figure_of(
        late(of("late_h", ">", "1")),
        COUNT,
        {"derive": {"op": "formula", "of": 0, "formula": percent}},
    )
    assert beside(form, share("same", ("late_h", ">", "1"))) == ([], [], ["same"])
    assert beside(form, share("sooner", ("late_h", ">", "0"))) == ([], ["sooner"], [])


def test_another_column_may_hold_the_same_number():
    """The weight of a crate and the sum of its lines, or the hours late and a share kept of
    them: only the data says whether they are one."""
    kilos = {"aggregation": "sum", "table": CRATE, "column": "kilos"}
    total = metric("total", "sum", "kilos")
    assert told(figure_of(kilos), total) == (["total"], [], [])
    assert told(figure_of(kilos), metric("mean", "avg", "kilos")) == ([], ["mean"], [])
    # The average of some is no total of all, whoever they are.
    heavy = {**kilos, "aggregation": "avg", "filters": [of("seal", "!=", "broken")]}
    assert told(figure_of(heavy), total) == ([], ["total"], [])
    for other in (
        metric("late", "sum", "late_h"),
        metric("lines", "sum", "kilos", at=LINE),
    ):
        assert told(figure_of(kilos), other) == ([], [], [other.name])
    # How many crates, how many lines: of one line each, the same number.
    lines = metric("lines", "count", None, at=LINE)
    assert told(figure_of(COUNT), lines) == ([], [], ["lines"])


def test_a_figure_of_no_row_is_another_than_one_of_some():
    """A weight no crate has: none on any rows, where the metric counts the heavy ones."""
    none = late(of("kilos", ">", "5"), of("kilos", "<", "5"))
    heavy = metric("heavy", "count", None, ("kilos", ">", "5"))
    assert told(figure_of(none), heavy) == ([], ["heavy"], [])


@pytest.mark.parametrize(
    "made",
    [
        {"op": "*", "left": KILOS, "right": {"sqrt": KILOS}},
        {"sqrt": KILOS},
        {"applied": {"name": "ln", "of": KILOS}},
        {"applied": {"name": "power", "of": {"number": 2}, "by": KILOS}},
    ],
)
def test_a_figure_made_of_the_same_column_is_told(made):
    form = figure_of({"aggregation": "sum", "table": CRATE, "expression": made})
    assert told(form, metric("total", "sum", "kilos")) == ([], ["total"], [])
    assert told(form, metric("late", "sum", "late_h")) == ([], [], ["late"])


def kept_by(when: dict, then: dict = KILOS) -> dict:
    """A number of a row that is `then` where `when` holds, and none else."""
    case = {"branches": [{"when": when, "then": then}], "otherwise": {"number": 0}}
    return {"aggregation": "sum", "table": CRATE, "expression": {"case": case}}


def test_a_number_a_condition_tells_is_told_by_what_the_metric_says_too():
    total, late_one = metric("total", "sum", "kilos"), of("late_h", ">", "1")
    kept = metric("late", "sum", "kilos", ("late_h", ">", "1"))
    sooner = metric("sooner", "sum", "kilos", ("late_h", ">", "0"))
    form = figure_of(kept_by(late_one))
    assert told(form, kept) == (["late"], [], [])
    assert told(form, sooner) == ([], ["sooner"], [])
    # The metric says nothing of the hours: whose weight it is is the document's to say.
    assert told(form, total) == ([], [], ["total"])
    inside = {"op": "*", "left": KILOS, "right": kept_by(late_one, {"number": 1})["expression"]}
    log = {"applied": {"name": "ln", "of": inside}}
    for made in (inside, {"sqrt": inside}, log, kept_by(EITHER, inside)["expression"]):
        within = figure_of({"aggregation": "sum", "table": CRATE, "expression": made})
        assert told(within, total) == ([], [], ["total"]), made
    # A root or a logarithm of what both keep takes the same weight, and is another number: the
    # hours only say which rows.
    late_kilos = kept_by(late_one)["expression"]
    for made in ({"sqrt": late_kilos}, {"applied": {"name": "ln", "of": late_kilos}}):
        within = figure_of({"aggregation": "sum", "table": CRATE, "expression": made})
        assert told(within, kept) == ([], ["late"], []), made
    # Nor of them within what both say.
    within = figure_of(kept_by(of("mark", "=", "bad"), inside))
    assert told(within, BAD_KILOS) == ([], [], ["heavy"])


def test_the_days_between_two_dates_are_made_of_them():
    ends = {k: {"table": CRATE, "column": c} for k, c in (("start", "packed"), ("end", "left"))}
    form = figure_of({"aggregation": "max", "table": CRATE, "between": ends})
    assert told(form, metric("every", "count", None)) == ([], [], ["every"])
    elapsed = {"elapsed": {k: {"column": at} for k, at in ends.items()} | {"unit": "day"}}
    form = figure_of({"aggregation": "max", "table": CRATE, "expression": elapsed})
    assert told(form, metric("every", "count", None)) == ([], [], ["every"])


def test_an_average_over_rows_that_repeat_its_subject_is_left():
    """What it is counted by besides is told beside its measure (ReadCalculation.pair)."""
    mean = metric("mean", "avg", "kilos")
    form = figure_of({"aggregation": "avg", "table": CRATE, "column": "kilos"})
    assert told(form, mean) == (["mean"], [], [])
    d = defined(form, mean)
    words = PairWords(
        table=LINE, subject_reference="crate_no", group_key="line_no", quote="each crate once"
    )
    pair = PairBinding(words=words, relation="r", subject_key="crate_no", basis="b")
    d.calculation = d.calculation.model_copy(update={"pair": pair})
    assert told_by_calculation(known(mean), d, [d]) == d


def test_what_a_document_counts_from_a_day_on_is_no_metric_of_every_day():
    """Whether the metric is the word is told by no more than its rows from that day."""
    since = {"rows": of("left", ">=", "2031-05-01"), "says": "It holds from 1 May 2031."}
    listed = metric("listed", "count", None, ("mark", "in", ["worn", "bad"]))
    either = {"any_of": [of("mark", "=", "bad"), of("mark", "=", "worn")]}
    mean, heavy = (
        metric("mean", "avg", "kilos"),
        metric("heavy", "avg", "kilos", ("mark", "=", "bad")),
    )
    average = figure_of({"aggregation": "avg", "table": CRATE, "column": "kilos"})
    worn = figure_of(
        {
            "aggregation": "avg",
            "table": CRATE,
            "column": "kilos",
            "filters": [of("mark", "=", "worn")],
        }
    )
    for form, same in ((rows_of(either), listed), (average, mean)):
        assert told(form, same) == ([same.name], [], [])
        assert told({**form, "since": since}, same) == ([], [], [same.name])
    # One of other rows is another whatever the day.
    for form, other in ((rows_of(either), BAD), (worn, heavy)):
        assert told({**form, "since": since}, other) == told(form, other) == ([], [other.name], [])


def test_a_figure_of_the_numbers_of_each_thing_is_left():
    over = {
        "measures": [{"aggregation": "sum", "table": LINE, "column": "kilos", "label": "m0"}],
        "dimensions": [{"table": LINE, "column": "crate_no", "label": "d0"}],
    }
    form = figure_of({"aggregation": "avg", "table": "over", "column": "m0"}, over=over, table=LINE)
    assert told(form, metric("lines", "avg", "kilos", at=LINE)) == ([], [], ["lines"])


# ---- as the knowledge now holds it -------------------------------------------------------


def test_it_is_told_only_while_its_calculation_and_the_metric_stand():
    d = defined(rows_of(EITHER), BAD)
    [now] = still_held(known(BAD), [d])
    assert (now.metrics, now.pending) == ([BAD.id], [])
    assert now.reasons == {BAD.id: "문서의 계산과 지표의 계산이 다릅니다"}
    assert (d.metrics, d.pending) == ([], [BAD.id])
    # The metric edited to the document's own: nothing of the two is left to say.
    mended = BAD.model_copy(update={"filters": [Filter(column="mark", op="in", value=["bad"])]})
    same = defined(rows_of(of("mark", "=", "bad")), mended)
    assert still_held(known(mended), [same]) == []
    # Gone, or no metric that computes: as before.
    assert still_held(known(), [d]) == []
    broken = BAD.model_copy(update={"status": "invalid"})
    assert told_by_calculation(known(broken), d, [d]) == d.model_copy(update={"pending": [BAD.id]})
    # Read of other words than the document says now: no calculation of it stands.
    changed = d.model_copy(update={"meaning": "A damaged crate is one that leaks."})
    changed.calculation = d.calculation.model_copy(
        update={"written_with": {document_id("guide", d.word): "what it said before"}}
    )
    [left] = still_held(known(BAD), [changed])
    assert (left.metrics, left.pending) == ([], [BAD.id])
    # Another document says the word otherwise since, and was read so.
    other = defined(None, meaning="Damaged crates are those that leak.", document_id="other")
    parted = d.model_copy(
        update={"calculation": d.calculation.model_copy(update={"otherwise": ["other"]})}
    )
    assert still_held(known(BAD), [parted, other])[0].pending == [BAD.id]


# ---- asked -------------------------------------------------------------------------------

LANGUAGES = pytest.mark.parametrize("language", ["ko", "en", "ja"])
SAID = {
    "ko": (
        "파손 상자",
        "파손 상자는 표시가 bad이거나 봉인이 broken인 상자이다.",
        "파손 상자 수",
        "파손 상자는 몇 개야?",
        "문서의 정의 (guide)",
    ),
    "en": (
        "Damaged crate",
        "A damaged crate is one whose mark is bad or whose seal is broken.",
        "Damaged crates",
        "How many damaged crates are there?",
        "Document definition (guide)",
    ),
    "ja": (
        "破損箱",
        "破損箱は、表示がbadであるか、封印がbrokenである箱をいう。",
        "破損箱数",
        "破損箱は何個ありますか。",
        "文書の定義 (guide)",
    ),
}


def given(
    data: KnowledgeSnapshot, d: DocumentDefinition, question: str, *terms: TermKnowledge
) -> KnowledgeSnapshot:
    """The knowledge a question is answered on: the document's word where it says it, and the
    words of this conversation."""
    shot = data.model_copy()
    shot._document_definitions = for_questions(shot, [d])
    found = [*document_terms(shot, question), *terms]
    kept = apply_changes(shot, [TermAdd(term=t) for t in found])
    kept._document_definitions = shot._document_definitions
    return with_document_held(kept, question)


def answered(view: KnowledgeSnapshot, question: str, *specs: dict, told: Sequence = ()):
    ran: list[str] = []
    engine, on = Writes(list(specs)), on_duck(view, ROWS)

    def run_sql(table_: str, sql: str, *checked: str):
        ran.append(sql)
        return on(table_, sql, *checked)

    result = answer(
        question,
        view,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=run_sql,
        today=TODAY,
        answered=[{"term": t.term, "meaning": t.meaning} for t in told],
        check=False,
    )
    return result, ran, engine


def wrote(measure: dict, *filters: dict) -> dict:
    spec = {"answerable": True, "measures": [{"label": "n", **measure}], "filters": list(filters)}
    return QuerySpec.model_validate(spec).model_dump()


@LANGUAGES
def test_a_question_computing_the_metric_is_asked_which_and_the_documents_is_computed_by_it(
    language,
):
    """The answer was the metric's, with a note beside it that a document defines the word."""
    from core.query.asked_words import READER

    word, meaning, label, question, offered = SAID[language]
    counted = BAD.model_copy(update={"label": label})
    data, d = known(counted), defined(rows_of(EITHER), counted, word=word, meaning=meaning)
    by_metric = wrote({"metric": counted.id})
    token = READER.set(language)
    try:
        result, ran, _ = answered(given(data, d, question), question, by_metric)
    finally:
        READER.reset(token)
    assert (result.status, ran) == ("needs_clarification", [])
    asking = result.clarification
    documents, metrics = asking.options
    assert (asking.term, documents.label) == (word, offered) and metrics.held is None
    assert documents.held["condition"] == HeldDefinition.model_validate(
        d.calculation.held
    ).condition.model_dump(mode="json")

    def picked(option) -> tuple[TermKnowledge, KnowledgeSnapshot]:
        term = term_from_option(asking, option, source="conversation:c1", added_by="u")
        return term, given(data, d, question, term)

    term, view = picked(documents)
    [mine] = held_in(view).values()
    assert (mine.term, term.held["id"]) == (word, mine.id)
    # A writer that takes the metric all the same is sent back: the person's word is counted.
    result, ran, engine = answered(
        view, question, by_metric, wrote(COUNT, {"definition": mine.id}), told=[term]
    )
    assert (result.status, result.rows, len(engine.asked)) == ("answered", [["3"]], 2), (
        result.message
    )
    assert "held.applied_over" not in {n.code for n in result.notes}
    # Taken again, it is counted all the same, and said so.
    result, ran, engine = answered(view, question, by_metric, told=[term])
    assert (result.status, result.rows, len(engine.asked)) == ("answered", [["3"]], 2), (
        result.message
    )
    assert [n.params for n in result.notes if n.code == "held.applied_over"] == [{"term": word}]
    # The metric's, picked, is the metric's.
    term, view = picked(metrics)
    result, _, _ = answered(view, question, by_metric, told=[term])
    assert (result.status, result.rows) == ("answered", [["1"]]), result.message


@LANGUAGES
def test_a_word_the_metric_counts_as_its_document_says_is_answered_by_the_metric(language):
    word, _, label, question, _ = SAID[language]
    counted = metric("bad", "count", None, ("mark", "in", ["bad", "worn"]), label=label)
    either = {"any_of": [of("mark", "=", "worn"), of("mark", "=", "bad")]}
    d = defined(rows_of(either), counted, word=word, meaning=f"{word}: bad, worn.")
    view, by_metric = given(known(counted), d, question), wrote({"metric": counted.id})
    result, _, _ = answered(view, question, by_metric)
    assert (result.status, result.rows) == ("answered", [["2"]]), result.message
    assert "figure.document_definition" not in {n.code for n in result.notes}
    # Not told, it is said beside the metric's answer, as before.
    d.calculation = None
    view = given(known(counted), d, question)
    result, _, _ = answered(view, question, by_metric)
    assert (result.status, result.rows) == ("answered", [["2"]]), result.message
    assert "figure.document_definition" in {n.code for n in result.notes}


OF_THEM = {
    "ko": "파손 상자의 평균 무게는?",
    "en": "What is the average weight of the damaged crates?",
    "ja": "破損箱の平均重量は?",
}
WEIGHT = {"aggregation": "avg", "table": CRATE, "column": "kilos"}


@LANGUAGES
def test_another_figure_of_the_rows_the_metric_counts_is_asked_of_too(language):
    """The word is read as the metric has it: its mark alone was taken, and nothing said."""
    word, meaning, label, *_ = SAID[language]
    counted, question = BAD.model_copy(update={"label": label}), OF_THEM[language]
    data, d = known(counted), defined(rows_of(EITHER), counted, word=word, meaning=meaning)
    bad, broken = of("mark", "=", "bad"), of("seal", "=", "broken")
    inner = {
        "measures": [WEIGHT | {"label": "m0", "filters": [bad]}],
        "dimensions": [{"table": CRATE, "column": "seal", "label": "d0"}],
    }
    outer = {"aggregation": "max", "table": "over", "column": "m0", "label": "n"}
    listed, crates = of("mark", "in", ["bad"]), {"table": CRATE, "column": "crate_no", "label": "c"}
    for asked, spec in (
        (True, wrote(WEIGHT, bad)),
        (True, wrote(WEIGHT, broken, {"all_of": [of("kilos", ">", "1"), listed]})),
        (True, wrote(WEIGHT | {"filters": [bad]})),
        (True, wrote(outer) | {"over": inner}),
        # The crates themselves, listed.
        (True, {"answerable": True, "dimensions": [crates], "filters": [bad]}),
        (False, {"answerable": True, "dimensions": [crates], "filters": [broken]}),
        # No rows of the metric's: another column's, or some of them only.
        (False, wrote(WEIGHT, broken)),
        (False, wrote(WEIGHT, {"any_of": [bad, broken]})),
        (False, wrote(WEIGHT, {"none_of": [bad]})),
        (False, wrote(WEIGHT)),
    ):
        view = given(data, d, question)
        asking = definition_choice(view, QuerySpec.model_validate(spec), question)
        assert (asking is not None) is asked, spec
        if asking is not None:
            assert [o.held is not None for o in asking.options] == [True, False]
    result, ran, _ = answered(given(data, d, question), question, wrote(WEIGHT, bad))
    assert (result.status, ran) == ("needs_clarification", [])
    # Picked, the document's rows are those weighed.
    term = term_from_option(
        result.clarification,
        result.clarification.options[0],
        source="conversation:c1",
        added_by="u",
    )
    view = given(data, d, question, term)
    by_id = wrote(WEIGHT, {"definition": term.held["id"]})
    result, _, _ = answered(view, question, by_id, told=[term])
    assert (result.status, result.rows) == ("answered", [["20.0"]]), result.message


def found_before(form: dict | None, other: MetricKnowledge, **more) -> DocumentDefinition:
    """A definition found to be another than the metric when it was registered."""
    d = defined(form, other, **more)
    return d.model_copy(update={"pending": [], "metrics": [other.id]})


def asks(d: DocumentDefinition, other: MetricKnowledge, spec: dict) -> bool:
    question = "What is the average weight of the damaged crates?"
    view = given(known(other), d, question)
    assert [x.metrics for x in view._document_definitions] == [[other.id]]
    return definition_choice(view, QuerySpec.model_validate(spec), question) is not None


def test_rows_are_the_metrics_by_every_condition_of_it_on_its_own_table():
    every = metric("every", "count_distinct", "crate_no")
    both = metric("both", "count", None, ("mark", "=", "bad"), ("seal", "=", "broken"))
    heavy = metric("heavy", "count", None, ("kilos", ">", "5"))
    bad, broken, over_five = of("mark", "=", "bad"), of("seal", "=", "broken"), ("kilos", ">", "5")
    heavier = {"any_of": [of("kilos", ">", "9"), broken]}
    of_lines = {"aggregation": "count", "table": LINE}
    for form, other, asked, spec in (
        # A metric of every row keeps none of its own.
        (EITHER, every, False, wrote(WEIGHT)),
        (EITHER, every, False, wrote(WEIGHT, bad)),
        (EITHER, every, True, wrote({"metric": every.id})),
        (EITHER, both, False, wrote(WEIGHT, bad)),
        (EITHER, both, True, wrote(WEIGHT, bad, broken)),
        (heavier, heavy, True, wrote(WEIGHT, of(*over_five))),
        (heavier, heavy, False, wrote(of_lines, of(*over_five, LINE))),
    ):
        assert asks(found_before(rows_of(form), other), other, spec) is asked, (other.name, spec)


def structure_of(*conditions: dict, **more) -> dict:
    count = {"mapped": True, "table": CRATE, "aggregation": "count"}
    read = StructuredDefinition(**count | {"conditions": list(conditions)} | more)
    return read.model_dump(mode="json")


def test_the_metrics_rows_are_asked_of_only_where_the_word_names_others():
    """A figure of the metric's rows is asked of where both say of a crate, by the same column,
    another thing; not where the document narrows them, as it was not before. The metric's own
    figure is asked of in either."""
    sooner = metric("sooner", "count", None, ("late_h", ">", "0"))
    late_one, any_late = of("late_h", ">", "1"), of("late_h", ">", "0")
    narrower = [any_late, of("mark", "=", "bad")]
    by_metric, of_its_rows = wrote({"metric": sooner.id}), wrote(WEIGHT, any_late)
    kilos = {"aggregation": "sum", "column": "kilos"}
    for d, asked in (
        (found_before(None, sooner, structure=structure_of(late_one)), True),
        (found_before(None, sooner, structure=structure_of(*narrower)), False),
        # Of a figure, the word names no rows; of nothing read, it is not known.
        (found_before(None, sooner, structure=structure_of(late_one, **kilos)), False),
        (found_before(None, sooner), False),
        # As its calculation has it, whatever its structure left out.
        (found_before(rows_of(late_one), sooner, structure=structure_of(*narrower)), True),
        (found_before(rows_of({"all_of": narrower}), sooner), False),
        (found_before(rows_of(None, rows_in=[MANY]), sooner), False),
        (found_before(figure_of(late(late_one)), sooner), False),
    ):
        assert asks(d, sooner, by_metric)
        assert asks(d, sooner, of_its_rows) is asked, d


def test_rows_of_a_metric_that_is_the_documents_word_are_the_documents():
    """Kept by the conditions of one that is what the document says, beside another that is
    not."""
    question = "What is the average weight of the damaged crates?"
    either = {"any_of": [of("mark", "=", "bad"), of("mark", "=", "worn")]}
    both = metric("both", "count", None, ("mark", "in", ["bad", "worn"]))
    d = defined(rows_of(either), both, BAD)
    data = known(both, BAD)
    [now] = for_questions(data, [d])
    assert (now.equivalent, now.metrics) == ([both.id], [BAD.id])
    kept, bad = of("mark", "in", ["worn", "bad"]), of("mark", "=", "bad")
    for conditions, asked in (((bad,), True), ((bad, kept), False), ((kept,), False)):
        view = given(data, d, question)
        spec = QuerySpec.model_validate(wrote(WEIGHT, *conditions))
        assert (definition_choice(view, spec, question) is not None) is asked, conditions
    # One of every row is no figure's rows: the bad ones' are the other metric's still.
    every = metric("every", "count", None)
    d = found_before(rows_of(either), BAD, equivalent=[every.id])
    spec = QuerySpec.model_validate(wrote(WEIGHT, bad))
    assert definition_choice(given(known(every, BAD), d, question), spec, question) is not None


# ---- a metric taken for a word that is settled -------------------------------------------


def settled(form: dict, word: str = "Damaged crate", source: str = "conversation:c1"):
    """A person's definition of a word, held."""
    d = HeldDefinition(
        id=held_id(source, word), term=word, words="told", whole=True, table=CRATE, **form
    )
    return TermKnowledge(
        term=word,
        meaning="told",
        source=source,
        added_by="u",
        added_at=TODAY,
        held=d.model_dump(mode="json"),
    )


def taking(term: TermKnowledge, question: str, spec: dict, *metrics: MetricKnowledge):
    view = apply_changes(known(*metrics), [TermAdd(term=term)])
    return taken_otherwise(view, QuerySpec.model_validate(spec), held_in(view), question)


DAMAGED = metric("bad", "count_distinct", "crate_no", ("mark", "=", "bad"), label="Damaged crates")
ASKED = "How many damaged crates are there?"


def test_a_metric_that_is_another_is_no_reading_of_a_word_that_is_settled():
    mine, by_metric = settled(rows_of(EITHER)), wrote({"metric": DAMAGED.id})
    [taken] = taking(mine, ASKED, by_metric, DAMAGED)
    assert (taken.at, taken.metric, taken.held.id) == ("measures[0]", DAMAGED, mine.held["id"])
    said = repair([taken])
    assert "the metric 'Damaged crates' is not what 'Damaged crate' is defined as" in said
    assert f'{{"definition": "{mine.held["id"]}"}} in `filters`.' in said
    # Of the rows of each thing, the inner figure.
    inner = {
        "measures": [WEIGHT | {"label": "m0"}, {"metric": DAMAGED.id, "label": "m1"}],
        "dimensions": [{"table": CRATE, "column": "seal", "label": "d0"}],
    }
    outer = {"aggregation": "max", "table": "over", "column": "m1", "label": "n"}
    [taken] = taking(mine, ASKED, wrote(outer) | {"over": inner}, DAMAGED)
    assert taken.at == "over.measures[1]"


def test_a_metric_is_taken_for_what_it_is_or_beside_the_definition():
    mine, by_metric = settled(rows_of(EITHER)), wrote({"metric": DAMAGED.id})
    by_id = {"definition": mine.held["id"]}
    beside = by_metric | {"filters": [ConditionTree.model_validate(by_id).model_dump()]}
    out = by_metric | {"excluded_terms": ["Damaged crate"]}
    of_it = by_metric["measures"][0] | {"excluded_terms": ["Damaged crate"]}
    other = DAMAGED.model_copy(update={"id": f"{CRATE}.other", "label": "Heavy crates"})
    for term, question, spec, *metrics in (
        # Both are asked for, each by its own name; or the word is left out.
        (mine, ASKED, beside, DAMAGED),
        (mine, ASKED, out, DAMAGED),
        (mine, ASKED, by_metric | {"measures": [of_it]}, DAMAGED),
        # Asked of something else, or by a metric of another name.
        (mine, "How many crates have a bad mark?", by_metric, DAMAGED),
        (mine, ASKED, wrote({"metric": other.id}), DAMAGED, other),
        (mine, ASKED, wrote(COUNT), DAMAGED),
        # The same rows, however it is written; or it is not told.
        (settled(rows_of(of("mark", "in", ["bad"]))), ASKED, by_metric, DAMAGED),
        (settled({"kind": "figure", "figure": KILOS}), ASKED, by_metric, DAMAGED),
        # What the compiler does not compute as it is said is none of its readings.
        (settled(rows_of(of("gone", "=", "bad"))), ASKED, by_metric, DAMAGED),
    ):
        assert taking(term, question, spec, *metrics) == [], (question, spec)


def test_a_definition_nobody_settled_is_not_forced():
    """The document's alone, undecided beside a metric made since: the writer's to read. Once
    adopted for everyone, it is the word."""
    d = defined(rows_of(EITHER))
    d.usable, d.structure = True, StructuredDefinition(
        mapped=True, table=CRATE, aggregation="count", conditions=[of("mark", "=", "bad")]
    ).model_dump(mode="json")  # fmt: skip
    view = given(known(DAMAGED), d, ASKED)
    spec = QuerySpec.model_validate(wrote({"metric": DAMAGED.id}))
    [mine] = held_in(view).values()
    assert mine.id == document_id("guide", d.word)
    assert taken_otherwise(view, spec, held_in(view), ASKED) == []
    adopted = view.terms[0].model_copy(update={"document_definition": d.model_dump(mode="json")})
    view = view.model_copy(update={"terms": [adopted]})
    [taken] = taken_otherwise(view, spec, {mine.id: mine}, ASKED)
    assert taken.held is mine


def test_a_share_a_person_settled_is_not_the_metrics_of_its_name():
    form = figure_of(late(of("late_h", ">", "1")), COUNT, SHARE)
    mine = settled(form, "Late share")
    sooner = share("late", ("late_h", ">", "0")).model_copy(update={"label": "Late share"})
    question, by_metric = "What is the late share?", wrote({"metric": sooner.id})
    view = apply_changes(known(EVERY, sooner), [TermAdd(term=mine)])
    spec = QuerySpec.model_validate(by_metric)
    first = read_held(view, spec, question, may_send_back=True)
    assert first.refused is None and first.correction.startswith("[held.metric_taken]")
    assert f'Write {{"definition": "{mine.held["id"]}"}} in its place.' in first.correction
    again = read_held(view, spec, question, may_send_back=False)
    assert (again.refused, again.correction) == (None, None)
    assert referenced(collapsed(again.spec)) == [mine.held["id"]]
    assert "held.applied_over" in {n.code for n in again.notes}
    # One kept as it was answered is no new writing.
    kept = read_held(view, spec, question, may_send_back=False, replayed=True)
    assert (kept.refused, kept.correction, kept.spec) == (None, None, spec)
    result, _, engine = answered(
        view, question, by_metric, wrote({"definition": mine.held["id"]}), told=[mine]
    )
    assert (result.status, result.rows, len(engine.asked)) == (
        "answered",
        [["0.5", "2", "4"]],
        2,
    ), result.message
    result, _, engine = answered(view, question, by_metric, told=[mine])
    assert (result.status, result.rows, len(engine.asked)) == (
        "answered",
        [["0.5", "2", "4"]],
        2,
    ), result.message
    # Shown beside the figure of all together, it is no reference's to say: refused.
    beside_all = by_metric | {"measures": [by_metric["measures"][0] | {"overall": {"within": []}}]}
    last = read_held(view, QuerySpec.model_validate(beside_all), question, may_send_back=False)
    assert last.refused == ("held.unapplied", {"term": "Late share"})


def test_one_figure_taken_in_one_place_is_computed_as_the_word_is_defined():
    mine = settled(rows_of(EITHER))
    by_id = ConditionTree(definition=mine.held["id"])

    def over(spec: dict, *metrics: MetricKnowledge):
        read = QuerySpec.model_validate(spec)
        return read, applied_over(read, taking(mine, ASKED, spec, *metrics))

    # The rows it is of are the definition's, whatever is made of them; the rest is as written.
    heavy = metric("heavy", "sum", "kilos", ("mark", "=", "bad"), label="Damaged crates")
    late_one = of("late_h", ">", "1")
    spec = wrote({"metric": heavy.id, "filters": [late_one], "decimals": 1})
    spec["measures"] += wrote(COUNT)["measures"]
    spec["measures"] += wrote(SHARE)["measures"]
    read, found = over(spec, heavy)
    [figure, *others] = found.measures
    assert (figure.metric, figure.table, figure.aggregation, figure.column) == (
        None,
        CRATE,
        "sum",
        "kilos",
    )
    assert (figure.label, figure.decimals) == ("n", 1)
    assert figure.filters == [*read.measures[0].filters, by_id]
    assert others == read.measures[1:] and found.filters == []
    # Of the rows of each thing, the inner figure.
    inner = {
        "measures": [WEIGHT | {"label": "m0"}, {"metric": DAMAGED.id, "label": "m1"}],
        "dimensions": [{"table": CRATE, "column": "seal", "label": "d0"}],
    }
    outer = {"aggregation": "max", "table": "over", "column": "m1", "label": "n"}
    read, found = over(wrote(outer) | {"over": inner}, DAMAGED)
    assert found.over.measures[1].filters == [by_id] and found.measures == read.measures
    assert found.over.measures[0] == read.over.measures[0]
    assert found.over.dimensions == read.over.dimensions
    # Taken twice, or for a share, whose two figures count other rows: which is it?
    twice = wrote({"metric": DAMAGED.id})
    twice["measures"] *= 2
    assert over(twice, DAMAGED)[1] is None
    rate = share("bad", ("mark", "=", "bad")).model_copy(update={"label": "Damaged crates"})
    assert over(wrote({"metric": rate.id}), EVERY, rate)[1] is None


@pytest.mark.parametrize(
    ("form", "taken"),
    [
        # One more condition than the metric keeps, on any column: not what was told.
        (rows_of({"all_of": [of("mark", "=", "bad"), of("seal", "=", "broken")]}), True),
        (rows_of(of("late_h", ">", "1")), True),
        (rows_of(of("mark", "=", "bad"), rows_in=[MANY]), True),
        (rows_of(None, rows_in=[MANY]), True),
        (rows_of({"any_of": [of("mark", "=", "bad"), OF_LINES]}), True),
        (rows_of({"all_of": [of("mark", "=", "bad"), OF_LINES]}), True),
        (figure_of(late(of("late_h", ">", "1"))), True),
        (rows_of(of("mark", "in", ["bad"])), False),
        (figure_of(late(of("mark", "in", ["bad"]))), False),
        # What another column adds up to is not told.
        (figure_of({"aggregation": "sum", "table": CRATE, "column": "kilos"}), False),
    ],
)
def test_a_word_that_is_settled_is_whole(form, taken):
    """What tells the document's word from the metric's is what the two mean; one a person has
    settled is as it was told, to its last condition."""
    found = taking(settled(form), ASKED, wrote({"metric": DAMAGED.id}), DAMAGED)
    assert bool(found) is taken


def test_a_settled_word_counted_from_a_day_on_is_no_metric_of_every_day():
    """How the rows before that day are counted is asked where the word is computed by its own."""
    form = rows_of(of("mark", "in", ["bad"]))
    since = {"rows": of("left", ">=", "2031-05-01"), "says": "It holds from 1 May 2031."}
    by_metric = wrote({"metric": DAMAGED.id})
    assert taking(settled(form), ASKED, by_metric, DAMAGED) == []
    [taken] = taking(settled({**form, "since": since}), ASKED, by_metric, DAMAGED)
    assert taken.metric == DAMAGED


def test_a_settled_word_beside_a_metric_of_every_row():
    """Its count is no count of the word's; its weight may be of what the others lack, and a
    count of the lines of what the lines tell."""
    every = metric("every", "count_distinct", "crate_no", label="Damaged crates")
    total = metric("total", "sum", "kilos", label="Damaged crates")
    lines = metric("lines", "count_distinct", "line_no", at=LINE, label="Damaged crates")
    light = lines.model_copy(update={"filters": [Filter(column="kilos", op="<", value="5")]})
    for other, taken in ((every, True), (total, False), (lines, False), (light, False)):
        found = taking(settled(rows_of(EITHER)), ASKED, wrote({"metric": other.id}), other)
        assert bool(found) is taken


def test_an_option_whose_calculation_no_longer_stands_is_its_words_alone():
    d = defined(rows_of(EITHER), BAD)
    d.calculation = d.calculation.model_copy(
        update={"written_with": {document_id("guide", d.word): "what it said before"}}
    )
    view = known(BAD)
    view._document_definitions = [d.model_copy(update={"metrics": [BAD.id], "pending": []})]
    spec = QuerySpec.model_validate(wrote({"metric": BAD.id}))
    asking = definition_choice(view, spec, "How many damaged crates are there?")
    assert [o.held for o in asking.options] == [None, None]
    assert document_definition_notes(view, spec, "How many damaged crates are there?") == []
    # Nor is a formula that code reads what a definition of its rows is.
    d = defined(None, formula="Damaged crate = late_h * 2")
    assert minted(view, d).held is not None
    view._document_definitions = [d.model_copy(update={"metrics": [BAD.id]})]
    asking = definition_choice(view, spec, "How many damaged crates are there?")
    assert [o.held for o in asking.options] == [None, None]


# ---- the document's own figure, computed ---------------------------------------------------

NET = {
    "ko": (
        "순중량",
        "순중량은 표시가 bad가 아닌 상자의 무게를 더한 값이다.",
        "순중량은 얼마야?",
    ),
    "en": (
        "Net load",
        "The net load is the total weight of the crates whose mark is not bad.",
        "What is the net load?",
    ),
    "ja": (
        "純重量",
        "純重量は、表示がbadではない箱の重量を合計した値である。",
        "純重量はいくらですか。",
    ),
}
TOTAL = {"aggregation": "sum", "table": CRATE, "column": "kilos"}


@LANGUAGES
def test_the_documents_own_figure_is_answered_though_the_metric_is_of_its_column(language):
    """It was asked which is meant of a reading that took the document's figure, by its id or
    by hand: both are made of the crates' weight."""
    word, meaning, question = NET[language]
    fine = metric("net", "sum", "kilos", ("mark", "=", "fine"), label=word)
    data, not_bad = known(fine), of("mark", "!=", "bad")
    form = figure_of(TOTAL | {"filters": [not_bad]})
    d = defined(form, fine, word=word, meaning=meaning, read_as_words=True)
    said = {"used_terms": [word]}
    for spec, rows in (
        (wrote({"definition": document_id("guide", word)}), [["90.0"]]),
        (wrote(TOTAL | {"filters": [not_bad]}) | said, [["90.0"]]),
        # The question's rows, not the figure's alone: one figure has the rows of both.
        (wrote(TOTAL, not_bad) | said, [["90.0"]]),
        (wrote({"metric": fine.id}) | said, None),
        (wrote(TOTAL, of("mark", "=", "fine")) | said, None),
        (wrote(TOTAL, of("mark", "in", ["fine", "worn"])) | said, None),
        (wrote(TOTAL) | said, None),
    ):
        view = given(data, d, question)
        assert [x.metrics for x in view._document_definitions] == [[fine.id]]
        result, ran, engine = answered(view, question, spec)
        if rows is None:
            assert (result.status, ran) == ("needs_clarification", []), spec
            continue
        assert (result.status, result.rows, len(engine.asked)) == ("answered", rows, 1), spec
        assert "figure.document_definition" not in {n.code for n in result.notes}


MEAN = {
    "ko": ("평균 무게", "평균 무게는 상자 무게의 합계를 상자 수로 나눈 값이다.", "평균 무게는?"),
    "en": (
        "Average load",
        "The average load is the total weight of the crates over the number of crates.",
        "What is the average load?",
    ),
    "ja": (
        "平均重量",
        "平均重量は、箱の重量の合計を箱の数で割った値である。",
        "平均重量はいくらですか。",
    ),
}


@LANGUAGES
def test_a_metric_that_is_the_documents_figure_computes_it(language):
    """A total over a count and an average are one figure: taken by the metric's id, or written
    out, it was sent back as no computing of the document's words, and refused."""
    word, meaning, question = MEAN[language]
    mean = metric("mean", "avg", "kilos", label=word)
    data = known(mean, metric("other", "sum", "late_h"))
    d = defined(figure_of(TOTAL, COUNT, SHARE), mean, word=word, meaning=meaning)
    d = d.model_copy(update={"read_as_words": True})
    for spec, readings in (
        (wrote({"metric": mean.id}), 1),
        (wrote({"aggregation": "avg", "table": CRATE, "column": "kilos"}), 1),
        (wrote({"metric": f"{CRATE}.other"}), 2),
    ):
        view = given(data, d, question)
        assert [x.equivalent for x in view._document_definitions] == [[mean.id]]
        result, _, engine = answered(view, question, spec)
        assert len(engine.asked) == readings, spec
        assert (result.status == "answered") is (readings == 1), spec
        assert result.rows == ([["25.0"]] if readings == 1 else [])


@LANGUAGES
def test_the_documents_figure_is_not_said_to_be_the_metrics(language):
    """Beside a metric nobody has compared with it, the answer said it was the metric's."""
    word, _, question = MEAN[language]
    mean = metric("mean", "avg", "kilos", label=word)
    late = TOTAL | {"column": "late_h"}
    form = figure_of(TOTAL, late, SHARE)
    d = defined(form, mean, word=word, meaning=f"{word}: kilos / late_h.", read_as_words=True)
    for spec, code in (
        (wrote({"definition": document_id("guide", word)}), "figure.document_definition_used"),
        (wrote({"metric": mean.id}) | {"used_terms": [word]}, "figure.document_definition"),
    ):
        view = given(known(mean), d, question)
        assert [x.pending for x in view._document_definitions] == [[mean.id]]
        read = read_held(view, QuerySpec.model_validate(spec), question, may_send_back=True).spec
        said = document_definition_notes(view, read, question)
        assert bool(said) is (code == "figure.document_definition")


def test_what_the_metric_keeps_rows_by_is_not_the_questions_own():
    """Of a document's figure of every row, the metric's rows of it are the metric's; those of a
    column neither says anything of are the question's."""
    fine = metric("fine", "sum", "kilos", ("mark", "=", "fine"))
    d = found_before(figure_of(TOTAL), fine)
    broken, marked = of("seal", "=", "broken"), of("mark", "=", "fine")
    assert not asks(d, fine, wrote(TOTAL))
    assert not asks(d, fine, wrote(TOTAL, broken))
    assert not asks(d, fine, wrote(COUNT))
    assert asks(d, fine, wrote(TOTAL, marked))
    assert asks(d, fine, wrote(TOTAL | {"filters": [{"all_of": [marked, broken]}]}))
    assert asks(d, fine, wrote(TOTAL | {"aggregation": "avg"}))
    # Of two figures, one the document's.
    both = wrote(TOTAL | {"aggregation": "avg"})
    both["measures"] += wrote(TOTAL)["measures"]
    assert not asks(d, fine, both)


def test_a_share_written_by_hand_is_the_documents_by_all_it_is_made_of():
    late_share = metric("late", "sum", "late_h")
    parts = [TOTAL | {"column": "late_h"}, TOTAL]
    d = found_before(figure_of(*parts, SHARE), late_share)

    def share_of(*made: dict, **derive) -> dict:
        each = [{"label": f"n{i}", **m} for i, m in enumerate(made)]
        whole = {"label": "share", "derive": {"op": "ratio", "of": 0, "other": 1} | derive}
        return {"answerable": True, "measures": [*each, whole]}

    assert not asks(d, late_share, share_of(*parts))
    assert not asks(d, late_share, share_of(TOTAL, parts[0], of=1, other=0))
    assert asks(d, late_share, share_of(parts[0], COUNT))
    assert asks(d, late_share, wrote(parts[0]))
    # Divided by another metric, a figure is no more itself.
    alone = found_before(figure_of(parts[0]), metric("late", "avg", "late_h"))
    other = metric("late", "avg", "late_h")
    assert not asks(alone, other, wrote(parts[0]))
    assert asks(alone, other, wrote(parts[0] | {"divide_by": other.id}))


def test_a_figure_of_each_thing_written_by_hand_is_the_documents():
    """The average of each crate's lines, not of the lines: over the crates, and of the crates by
    seal where the question breaks it down so."""
    each_line = metric("line", "avg", "kilos", at=LINE)
    of_lines = {"aggregation": "sum", "table": LINE, "column": "kilos", "label": "m0"}
    crate = {"table": LINE, "column": "crate_no", "label": "d0"}
    seal = {"table": CRATE, "column": "seal", "label": "d1"}
    mean = {"aggregation": "avg", "table": "over", "column": "m0", "label": "n"}
    form = figure_of(mean, over={"measures": [of_lines], "dimensions": [crate]}, table=LINE)
    d = found_before(form, each_line)
    by_seal = {"dimensions": [{"table": "over", "column": "d1", "label": "seal"}]}

    def over(*things: dict, **more) -> dict:
        inner = {"measures": [of_lines | more], "dimensions": list(things)}
        return wrote(mean) | {"over": inner}

    assert not asks(d, each_line, over(crate))
    assert not asks(d, each_line, over(crate, seal) | by_seal)
    # Each crate by each seal, which it does not show; each line by itself; the lines' own.
    assert asks(d, each_line, over(crate, seal))
    assert asks(d, each_line, over({**crate, "column": "line_no"}))
    assert asks(d, each_line, over(crate, aggregation="max"))
    assert asks(d, each_line, wrote({**of_lines, "aggregation": "avg"}))


def test_a_figure_a_structure_says_whole_is_the_documents_written_by_hand():
    fine = metric("fine", "sum", "kilos", ("mark", "=", "fine"))
    not_bad, broken = of("mark", "!=", "bad"), of("seal", "=", "broken")
    kilos = {"aggregation": "sum", "column": "kilos"}
    whole = structure_of(not_bad, **kilos)
    by_hand = wrote(TOTAL, not_bad)
    compared = [{"table": CRATE, "column": "late_h", "op": ">", "other": "kilos"}]
    lines = [{"table": LINE, "conditions": []}]
    for structure, asked in (
        (whole, False),
        (structure_of(not_bad, broken, **kilos), True),
        # One of two that is enough, two columns held against each other, rows of another table:
        # what is by hand is not known to be all of it.
        (structure_of(not_bad, joined="any", **kilos), True),
        (structure_of(not_bad, comparisons=compared, **kilos), True),
        (structure_of(not_bad, related_rows=lines, **kilos), True),
    ):
        d = found_before(None, fine, structure=structure)
        assert asks(d, fine, by_hand) is asked, structure
        assert asks(d, fine, wrote(TOTAL, of("mark", "=", "fine")))
    # Nor of one that says a part of it is not said: the answer is still said to be the metric's.
    question = "What is the average weight of the damaged crates?"
    spec = QuerySpec.model_validate(by_hand)
    for structure, said in ((whole, []), (whole | {"mapped": False}, [fine.id])):
        view = given(known(fine), defined(None, fine, structure=structure), question)
        view._document_definitions[0].pending = [fine.id]
        found = document_definition_notes(view, spec, question)
        assert len(found) == len(said), structure


def computes(form: dict, *measures: dict, **more) -> bool:
    """Whether a spec of these figures computes a document's, written by hand: asked, the spec is
    as it was."""
    d = defined(form, read_as_words=True)
    view = given(known(), d, "How many damaged crates are there?")
    [held] = view._document_definitions
    each = [{"label": f"n{i}", **m} for i, m in enumerate(measures)]
    spec = QuerySpec.model_validate({"answerable": True, "measures": each, **more})
    as_written = spec.model_copy(deep=True)
    found = as_documented(view, spec, held)
    assert spec == as_written
    return found


BY_SEAL = [{"table": CRATE, "column": "seal", "label": "seal"}]
BY_DAY = [{"table": CRATE, "column": "packed", "label": "day", "time_grain": "day"}]
# What a question computes of a number of crates, or of that and the figure written after it.
LATER = {
    "a share": (BY_SEAL, lambda n, _: {"op": "share", "of": n}),
    "a rank": (BY_SEAL, lambda n, _: {"op": "rank", "of": n, "lowest": False}),
    "a total so far": (BY_DAY, lambda n, _: {"op": "running_total", "of": n}),
    "the day before": (BY_DAY, lambda n, _: {"op": "previous", "of": n}),
    "a change from it": (BY_DAY, lambda n, _: {"op": "change_rate", "of": n}),
    "one before its parts": (BY_SEAL, lambda n, after: {"op": "ratio", "of": after, "other": n}),
}


@LANGUAGES
@pytest.mark.parametrize("later", LATER)
def test_the_documents_figure_is_told_whatever_else_is_computed_with_it(language, later):
    """A reading with a share, a rank or a figure of another day beside the document's was lost to
    an error, with what it could have been told: another way than the spec answered."""
    word, meaning, question = NET[language]
    net = TOTAL | {"filters": [of("mark", "!=", "bad")]}
    d = defined(figure_of(net), word=word, meaning=meaning, read_as_words=True)
    view = given(known(), d, question)
    [held] = view._document_definitions
    groups, derive = LATER[later]

    def beside(figure: dict, at: int) -> dict:
        """The number of crates and a figure, with what is computed of them written `at`."""
        n, after = (0 if at else 1), (1 if at == 2 else 2)
        measures = [COUNT, figure]
        measures.insert(at, {"derive": derive(n, after)})
        each = [{"label": f"n{i}", **m} for i, m in enumerate(measures)]
        return {"answerable": True, "measures": each, "dimensions": groups}

    for at in range(3):
        for figure, told_so in ((net, True), (TOTAL, False)):
            spec = QuerySpec.model_validate(beside(figure, at))
            assert as_documented(view, spec, held) is told_so, (at, told_so)
    right, wrong = beside(net, 0), beside(TOTAL, 0)
    each = ["20.0", "30.0", "40.0"] if groups is BY_DAY else ["50.0", "40.0"]
    for specs in ([right], [wrong, right]):
        result, _, engine = answered(view, question, *specs)
        assert (result.status, len(engine.asked)) == ("answered", len(specs)), result.refused_for
        assert [row[-1] for row in result.rows] == each


def test_a_word_a_metric_defines_otherwise_is_asked_of_whatever_else_is_computed():
    fine = metric("fine", "sum", "kilos", ("mark", "=", "fine"))
    not_bad = of("mark", "!=", "bad")
    d = found_before(figure_of(TOTAL | {"filters": [not_bad]}), fine)
    for kept, asked in ((not_bad, False), (of("mark", "=", "fine"), True)):
        spec = wrote({"derive": {"op": "share", "of": 1}})
        spec["measures"] += wrote(TOTAL | {"filters": [kept]})["measures"]
        assert asks(d, fine, spec | {"dimensions": BY_SEAL}) is asked


def test_a_figure_is_the_documents_by_what_it_is_made_of_and_no_more():
    late, mean = TOTAL | {"column": "late_h"}, figure_of(TOTAL, COUNT, SHARE)

    def made(op: str, *places: int) -> dict:
        return {"derive": {"op": op} | dict(zip(("of", "other"), places, strict=False))}

    assert computes(mean, made("ratio", 1, 2), TOTAL, COUNT)
    assert computes(mean, COUNT, late, made("ratio", 3, 0), TOTAL)
    assert not computes(mean, made("ratio", 2, 1), TOTAL, COUNT)
    # Of what is told by more than its rows, of one that is not there, and of itself: not known.
    assert not computes(mean, TOTAL | {"divide_by": f"{CRATE}.every"}, COUNT, SHARE)
    assert not computes(mean, {"metric": f"{CRATE}.every"}, COUNT, SHARE)
    assert not computes(mean, TOTAL, made("share", 0), made("ratio", 1, 0), dimensions=BY_SEAL)
    assert not computes(mean, TOTAL, made("ratio", 0, 7))
    assert not computes(mean, made("ratio", 1, 2), made("sum", 0, 2), COUNT)
    # One that no rows made up here tell is the document's where it is written the same.
    median = TOTAL | {"aggregation": "median"}
    assert computes(figure_of(median), COUNT, median)
    assert not computes(figure_of(median), COUNT, late | {"aggregation": "median"})


def test_a_rate_of_change_between_two_is_the_formula_a_document_says():
    """ "How much more the broken crates weigh than the whole ones, over what those weigh"."""
    broken, whole = (TOTAL | {"filters": [of("seal", "=", x)]} for x in ("broken", "whole"))
    more = {"op": "-", "left": {"measure": 0}, "right": {"measure": 1}}
    formula = {"op": "/", "left": more, "right": {"measure": 1}}
    said = figure_of(broken, whole, {"derive": {"op": "formula", "of": 0, "formula": formula}})
    rate = {"op": "change_rate", "of": 0, "other": 1}
    assert computes(said, broken, whole, {"derive": rate})
    assert computes(said, {"derive": {"op": "change_rate", "of": 2, "other": 1}}, whole, broken)
    assert not computes(said, whole, broken, {"derive": rate})
    assert not computes(said, broken, whole, {"derive": rate | {"op": "ratio"}})
    assert not computes(said, broken, whole, {"derive": {"op": "change_rate", "of": 0}})


def test_a_figure_of_each_thing_is_the_documents_by_the_numbers_it_reads():
    """The average of what each crate's lines weigh, beside the other numbers of a crate; and one
    of what is no number of it, which was an error."""
    weight = {"aggregation": "sum", "table": LINE, "column": "kilos", "label": "w"}
    lines = {"aggregation": "count", "table": LINE, "label": "n"}
    crate = {"table": LINE, "column": "crate_no", "label": "crate"}

    def over(*numbers: dict, by: dict = crate) -> dict:
        return {"over": {"measures": list(numbers), "dimensions": [by]}}

    def mean(column: str, **more) -> dict:
        return {"aggregation": "avg", "table": "over", "column": column} | more

    said = figure_of(mean("m0"), table=LINE, **over(weight))
    part = {"label": "part", "derive": {"op": "share", "of": 0}}
    middle = weight | {"aggregation": "median"}
    for numbers, at in (([weight, part], 0), ([lines, middle, weight], 2), ([part, weight], 1)):
        assert computes(said, mean(f"m{at}"), **over(*numbers)), numbers
        others = {i for i in range(len(numbers)) if i != at}
        assert not any(computes(said, mean(f"m{i}"), **over(*numbers)) for i in others)
    # Each crate's own ratio, wherever it is written; and by what is not computed of rows made up.
    each = {"label": "each", "derive": {"op": "ratio", "of": 0, "other": 1}}
    ratio = figure_of(mean("m2"), table=LINE, **over(weight, lines, each))
    first = {"label": "each", "derive": {"op": "ratio", "of": 2, "other": 1}}
    assert computes(ratio, mean("m0"), **over(first, lines, weight))
    assert not computes(ratio, mean("m1"), **over(first, lines, weight))
    median = figure_of(mean("m0", aggregation="median"), table=LINE, **over(weight))
    assert computes(median, mean("m1", aggregation="median"), **over(lines, weight))
    # What the things are called, a number there is none of, and things of no table.
    named = {"table": "over", "column": "crate", "op": "=", "value": "c1"}
    for figure in (
        mean("d0", aggregation="count_distinct"),
        mean("m7"),
        mean("m0", aggregation="last", by="d0"),
        mean("m0", filters=[named | {"column": "d0"}]),
    ):
        assert not computes(said, figure, **over(weight)), figure
    for table_ in ("yard.gone", ""):
        assert not computes(said, mean("m0"), **over(weight, by=crate | {"table": table_}))


def test_a_condition_of_too_few_values_is_none_of_the_documents():
    """A range with one end was an error before the writer could be told of it."""
    word, meaning, question = NET["en"]
    heavy, short = of("kilos", ">", "15"), of("kilos", "between", ["15"])
    d = defined(figure_of(TOTAL | {"filters": [heavy]}), word=word, meaning=meaning)
    view = given(known(), d.model_copy(update={"read_as_words": True}), question)
    [held] = view._document_definitions
    for condition in (short, short | {"value": "15"}, of("kilos", ">") | {"value": []}):
        wrong, right = wrote(TOTAL, condition), wrote(TOTAL, heavy)
        assert not as_documented(view, QuerySpec.model_validate(wrong), held)
        result, _, engine = answered(view, question, wrong, right)
        assert (result.status, result.rows, len(engine.asked)) == ("answered", [["90.0"]], 2)


def test_the_documents_figure_of_each_group_is_computed_within():
    """ "The seal whose net load is the most": the document's figure is each group's."""
    fine = metric("fine", "sum", "kilos", ("mark", "=", "fine"))
    not_bad = of("mark", "!=", "bad")
    d = found_before(figure_of(TOTAL | {"filters": [not_bad]}), fine)
    most = {"aggregation": "max", "table": "over", "column": "m0", "label": "n"}
    seal = {"table": CRATE, "column": "seal", "label": "d0"}
    for kept, asked in ((not_bad, False), (of("mark", "=", "fine"), True)):
        inner = {"measures": [TOTAL | {"label": "m0"}], "dimensions": [seal], "filters": [kept]}
        assert asks(d, fine, wrote(most) | {"over": inner}) is asked
