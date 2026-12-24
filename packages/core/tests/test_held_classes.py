"""The classes a document puts rows in by name (core.query.held, kind classes): referred to
where a breakdown stands, its rows divided by the labels it names, and the rows of one class
kept by a condition with an id of its own (core.query.class_rows): the very rows the labels
call so, a row that lacks its number among them. Synthetic tables and wording."""

import random

import pytest
from test_query_semantics import column, compiled, join, run, snapshot, table

from core.query import class_rows
from core.query.class_rows import each_class, number_places
from core.query.held import (
    HeldDefinition,
    class_id,
    class_names,
    definition_of,
    names_classes,
    names_of,
    reference,
    with_references,
)
from core.query.plan import PlanRefusal
from core.query.plan.held import (
    HeldRefused,
    collapsed,
    hand_written,
    placed,
    referenced,
    rows_kept,
    tagged,
    unplaced,
)
from core.query.same_figures import _called, _class, _holds
from core.query.spec import Condition, ConditionTree, LabelBranch, Labels, QuerySpec

SITE, VISIT = "care.site", "care.visit"
SITES = table(
    SITE,
    [
        column("site_id", "string", "identifier"),
        column("score", "double", "measure"),
        column("late", "int", "measure"),
        column("grade", "string", "code", values=["A", "B", "C"]),
        column("note", "string", "attribute"),
    ],
)
VISITS = table(
    VISIT,
    [
        column("visit_id", "string", "identifier"),
        column("site_id", "string", "identifier"),
        column("day", "date", "time"),
        column("minutes", "double", "measure"),
    ],
)
SHOT = snapshot([SITES, VISITS], [join(VISIT, SITE, ("site_id", "site_id"))])
ROWS = {
    SITE: [
        ("s1", 1.0, 0, "A", None),
        ("s2", 3.0, 4, "B", None),
        ("s3", 5.9, 1, "B", None),
        ("s4", 6.0, 9, "C", None),
        ("s5", 8.5, None, None, None),
        ("s6", None, 2, "A", None),
    ],
    VISIT: [
        ("v1", "s1", "2026-03-02", 10.0),
        ("v2", "s2", "2026-03-05", 20.0),
        ("v3", "s2", "2026-04-01", 30.0),
        ("v4", "s4", "2026-04-02", 40.0),
        ("v5", "s6", "2026-04-09", 50.0),
    ],
}
NUMBERS = number_places(SHOT)


def of(column_: str, op: str, value, table_: str = SITE) -> dict:
    return {"table": table_, "column": column_, "op": op, "value": value}


def classes(word: str, *branches: tuple[str, dict], rest: str | None = None, id_="doc:risk0000"):
    labels = {"branches": [{"label": n, "when": w} for n, w in branches], "otherwise": rest}
    return HeldDefinition(
        id=id_, term=word, kind="classes", table=SITE, labels=labels, words=word, whole=True
    )


# Below 3 is high, below 6 is middle, all else is low: read one after another.
RISK = classes(
    "Risk level", ("High", of("score", "<", "3")), ("Middle", of("score", "<", "6")), rest="Low"
)


def holding(*definitions: HeldDefinition) -> dict[str, HeldDefinition]:
    each = [c for d in definitions for c in each_class(d, NUMBERS)]
    return {d.id: d for d in [*definitions, *each]}


HELD = holding(RISK)


def by_class(d: HeldDefinition = RISK, table_: str = SITE, **extra) -> QuerySpec:
    count = {"aggregation": "count", "table": table_, "label": "n"}
    level = {"table": table_, "label": "level", "definition": d.id}
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [count], "dimensions": [level], **extra}
    )


def counted(*conditions: dict, table_: str = SITE) -> QuerySpec:
    count = {"aggregation": "count", "table": table_, "label": "n"}
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [count], "filters": list(conditions)}
    )


def one(name: str, d: HeldDefinition = RISK) -> dict:
    return {"definition": class_id(d.id, name)}


def test_rows_are_divided_by_the_classes_as_by_the_same_labels_written_out():
    found = placed(by_class(), HELD)
    assert not (found.sent_back() or found.notes)
    [level] = found.spec.dimensions
    assert (level.table, level.label, level.held) == (SITE, "level", RISK.tag())
    assert level.labels == RISK.labels
    by_hand = by_class()
    by_hand.dimensions[0].definition, by_hand.dimensions[0].labels = None, RISK.labels
    assert compiled(SHOT, found.spec).sql == compiled(SHOT, by_hand).sql
    # In the order the document names them; a site of no score is of all that is left.
    assert run(SHOT, found.spec, ROWS) == [("High", 1), ("Middle", 2), ("Low", 3)]


@pytest.mark.parametrize("name, sites", [("High", 1), ("Middle", 2), ("Low", 3)])
def test_the_rows_of_one_class_are_those_the_labels_call_so(name, sites):
    found = placed(counted(one(name)), HELD)
    assert not (found.sent_back() or found.notes)
    assert run(SHOT, found.spec, ROWS) == [(sites,)]
    # Within the question's own conditions, and as one of two.
    late = placed(counted(one(name), of("late", ">", "1")), HELD).spec
    assert run(SHOT, late, ROWS) == [({"High": 0, "Middle": 1, "Low": 2}[name],)]
    either = placed(counted({"any_of": [one(name), one("High")]}), HELD).spec
    assert run(SHOT, either, ROWS) == [({"High": 1, "Middle": 3, "Low": 4}[name],)]


def test_a_share_of_one_class_and_the_classes_of_a_parents_rows():
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "aggregation": "count",
                    "table": SITE,
                    "label": "middle",
                    "filters": [one("Middle")],
                },
                {"aggregation": "count", "table": SITE, "label": "sites"},
                {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "share"},
            ],
        }
    )
    assert run(SHOT, placed(spec, HELD).spec, ROWS) == [(2, 6, pytest.approx(2 / 6))]
    # A visit is of its site's class, divided by it or kept by it.
    divided = placed(by_class(table_=VISIT), HELD).spec
    assert run(SHOT, divided, ROWS) == [("High", 1), ("Middle", 2), ("Low", 2)]
    kept = placed(counted(one("Middle"), table_=VISIT), HELD).spec
    assert run(SHOT, kept, ROWS) == [(2,)]


def said(name: str, d: HeldDefinition) -> Condition | ConditionTree:
    return holding(d)[class_id(d.id, name)].condition


def compared(op: str, value: float) -> dict:
    share = {"op": "/", "left": {"column": {"table": SITE, "column": "late"}},
             "right": {"column": {"table": SITE, "column": "score"}}}  # fmt: skip
    return {"compared": {"expression": share, "op": op, "value": value}}


def test_a_classs_rows_are_said_by_the_limits_they_have():
    assert said("High", RISK) == Condition(**of("score", "<", "3"))
    middle = said("Middle", RISK)
    assert [c.model_dump(include={"op", "value"}) for c in middle.all_of] == [
        {"op": ">=", "value": "3"},
        {"op": "<", "value": "6"},
    ]
    assert [c.value for c in said("Low", RISK).none_of] == ["3", "6"]
    # Ranges that share no number say nothing of one another, whatever their order.
    bands = classes(
        "Band",
        ("good", {"all_of": [of("score", ">=", "6"), of("score", "<", "9")]}),
        ("top", of("score", ">=", "9.0")),
        ("fair", of("score", "between", ["3", "5.5"])),
    )
    assert [said(n, bands) for n in ("good", "top", "fair")] == [
        b.when for b in bands.labels.branches
    ]
    # A number computed on the row is limited the same.
    shares = classes("Share", ("much", compared(">", 0.5)), ("some", compared(">", 0.25)))
    low, high = said("some", shares).all_of
    assert (low.compared.op, low.compared.value) == (">", 0.25)
    assert (high.compared.op, high.compared.value) == ("<=", 0.5)
    # One class of two conditions, and codes: what no row of it can be is not said.
    codes = classes(
        "Kind",
        ("none", of("grade", "is null", "")),
        ("best", of("grade", "=", "A")),
        ("rest", of("grade", "in", ["B", "C"])),
        ("late", {"all_of": [of("late", ">", "5"), of("score", ">", "1")]}),
    )
    assert [said(n, codes) for n in ("none", "best", "rest")] == [
        b.when for b in codes.labels.branches[:3]
    ]
    more, less, before = said("late", codes).all_of
    assert (more.value, less.value) == ("5", "1")
    assert len(before.none_of) == 3


def test_what_one_text_column_writes_as_numbers_is_compared_as_text():
    """'10' is before '9' in a column of text: its limits are no numbers' limits."""
    note = classes("Note", ("low", of("note", "<", "5")), ("mid", of("note", "<", "9")))
    [own, before] = said("mid", note).all_of
    assert own.value == "9" and [c.value for c in before.none_of] == ["5"]


def test_a_class_no_row_can_be_of_has_no_rows_of_its_own_and_one_named_twice_has_both():
    d = classes(
        "Level",
        ("low", of("score", "<", "2")),
        ("odd", of("score", "<", "1")),
        ("mid", of("score", "<", "7")),
        ("LOW", of("score", ">=", "8")),
        rest="Mid",
    )
    held = holding(d)
    assert [x["class"] for x in reference(d, held)["classes"]] == ["low", "mid"]
    counts = {name: run(SHOT, placed(counted(one(name, d)), held).spec, ROWS) for name in
              ("low", "Mid")}  # fmt: skip
    assert counts == {"low": [(2,)], "Mid": [(4,)]}
    # A definition of one class for every row says nothing a condition could.
    every = classes("All", ("one", of("score", "<", "2")), rest="ONE")
    assert "classes" not in reference(every, holding(every))


THRESHOLDS = ["0", "1", "2.5", "3", "4", "7"]


def made(c: random.Random) -> dict:
    """A condition of one to three parts on the numbers, codes and texts of a site."""

    def leaf() -> dict:
        kind = c.random()
        if kind < 0.6:
            name = c.choice(["score", "late"])
            op = c.choice(["<", "<=", ">", ">=", "=", "between", "is null", "!=", "in"])
            two = sorted(c.sample(THRESHOLDS, 2), key=float)
            return of(name, op, two if op in ("between", "in") else c.choice(THRESHOLDS))
        if kind < 0.75:
            return compared(c.choice(["<", "<=", ">", ">=", "="]), float(c.choice(THRESHOLDS)))
        if kind < 0.9:
            op = c.choice(["=", "in", "!=", "not in", "is null", "is not null"])
            return of("grade", op, c.sample("ABC", 2) if op.endswith("in") else c.choice("ABC"))
        return of("note", c.choice(["<", ">=", "="]), c.choice(THRESHOLDS))

    parts = [leaf() for _ in range(c.choice([1, 1, 1, 2, 2, 3]))]
    return parts[0] if len(parts) == 1 else {c.choice(["all_of", "all_of", "any_of"]): parts}


def band(c: random.Random) -> dict:
    """A range of one number, as documents write their bands: open or closed, in any order,
    some of them over one another."""
    low, high = sorted(c.sample(THRESHOLDS, 2), key=float)
    above, below = of("score", c.choice([">", ">="]), low), of("score", c.choice(["<", "<="]), high)
    return c.choice([above, below, of("score", "between", [low, high]), {"all_of": [above, below]}])


def a_site(c: random.Random) -> dict:
    around = [float(t) + d for t in THRESHOLDS for d in (-0.5, 0.0, 0.5)]
    return {
        (SITE, "score"): c.choice([None, *around]),
        (SITE, "late"): c.choice([None, 0.0, 1.0, 3.0, 4.0, 7.0, 9.0]),
        (SITE, "grade"): c.choice([None, "A", "B", "C"]),
        (SITE, "note"): c.choice([None, "x1", "zz"]),
    }


@pytest.mark.parametrize("seed", range(8))
def test_every_row_is_of_the_class_the_labels_call_it(seed):
    """Whatever the conditions: a row is kept by the condition of the class its labels call
    it, and by that of no other."""
    c = random.Random(seed)
    told = 0
    for _ in range(150):
        names = c.choices(["low", "mid", "high", "top", "Low"], k=c.choice([1, 2, 3, 4, 5]))
        rest, says = c.choice([None, None, "rest", "mid"]), c.choice([made, band])
        d = classes("X", *((n, says(c)) for n in names), rest=rest)
        held = {x.id: x.condition for x in each_class(d, NUMBERS)}
        known = {class_id(d.id, n): _called(n) for n in [*names, *([rest] if rest else [])]}
        assert held.keys() <= known.keys()
        for row in (a_site(c) for _ in range(60)):
            called = _class(d.labels, row)
            for i, condition in held.items():
                assert _holds(condition, row) == (called == known[i]), (d.labels, i, row)
            told += len(held)
    assert told > 10_000


def test_only_a_class_of_no_row_or_of_every_one_or_too_large_a_condition_has_none(monkeypatch):
    monkeypatch.setattr(class_rows, "CONDITION_NODES", 10**6)
    monkeypatch.setattr(class_rows, "CONDITION_DEPTH", 10**6)
    c, without = random.Random(9), 0
    for _ in range(400):
        names = c.choices(["low", "mid", "high", "top"], k=c.choice([1, 2, 3, 4]))
        d = classes("X", *((n, made(c)) for n in names), rest=c.choice([None, "rest", "mid"]))
        held = {x.id for x in each_class(d, NUMBERS)}
        called = {_class(d.labels, a_site(c)) for _ in range(60)} - {""}
        lost = {n for n in called if class_id(d.id, n) not in held}
        without += len(names) > len(held)
        assert not lost or called == lost == {_called(n) for n in [*names, d.labels.otherwise]}
    assert without > 20


def test_a_placed_spec_is_taken_out_again_to_what_was_written():
    both = by_class(filters=[{"any_of": [one("High"), one("Low")]}])
    assert referenced(both) == [RISK.id, class_id(RISK.id, "High"), class_id(RISK.id, "Low")]
    assert {definition_of(i) for i in referenced(both)} == {RISK.id}
    # Its rows are kept by the two classes, only divided by the whole of them.
    assert rows_kept(both) == [class_id(RISK.id, "High"), class_id(RISK.id, "Low")]
    assert unplaced(both) == ["dimensions[0]", "filters[0].any_of[0]", "filters[0].any_of[1]"]
    found = placed(both, HELD).spec
    # Each told by the whole definition: another's limits are its own too.
    digest = RISK.digest()
    assert sorted(t.partition("@")[2] for t in tagged(found)) == [digest] * 3
    assert unplaced(found) == [] and collapsed(found) == both
    assert placed(found, HELD).spec == found and referenced(found) == referenced(both)
    assert rows_kept(found) == rows_kept(both)
    assert run(SHOT, found, ROWS) == [("High", 1), ("Low", 3)]
    # Never compiled as it was written.
    with pytest.raises(PlanRefusal) as refused:
        compiled(SHOT, by_class())
    assert refused.value.code == "definition.unplaced"


def test_a_class_is_called_by_its_name_its_documents_word_and_either_id():
    high = class_id(RISK.id, "High")
    assert names_of(HELD, [high]) == {high, "High", "Risk level: High", RISK.id, "Risk level"}
    assert names_of(HELD, [RISK.id]) == {RISK.id, "Risk level"}
    assert names_of(HELD, ["doc:gone0000"]) == set()
    assert class_names(HELD) == {"High", "Middle", "Low"}
    # Rows of none of them have no name to be called by.
    graded = classes("Grade", ("Best", of("grade", "=", "A")), id_="doc:grade000")
    assert class_names(holding(graded)) == {"Best"}


def test_a_definition_corrected_since_is_computed_as_it_is_now():
    kept = placed(by_class(filters=[one("Middle")]), HELD).spec
    now = classes(
        "Risk level", ("High", of("score", "<", "2")), ("Middle", of("score", "<", "7")), rest="Low"
    )
    found = placed(kept, holding(now))
    assert run(SHOT, found.spec, ROWS) == [("Middle", 3)]
    assert [n.code for n in found.notes] == ["held.changed"] * 2
    assert [n.params["term"] for n in found.notes] == ["Risk level", "Risk level: Middle"]
    # A class the document names no more, and the definition gone: refused, never guessed.
    renamed = classes("Risk level", ("High", of("score", "<", "3")), rest="Low")
    other = classes("Other", ("High", of("score", "<", "3")), id_="doc:other000")
    for held in (holding(renamed), holding(other)):
        with pytest.raises(HeldRefused) as refused:
            placed(kept, held)
        assert refused.value.code == "held.gone"
    # A replayed spec, none held: compiled as it was stored.
    assert placed(kept, {}).spec == kept
    assert run(SHOT, kept, ROWS) == [("Middle", 2)]


def test_an_id_held_nowhere_or_in_anothers_place_is_sent_back():
    nowhere = by_class(classes("None", ("x", of("score", "<", "1")), id_="doc:nothing0"))
    assert placed(nowhere, HELD).unknown == ("doc:nothing0",)
    said = placed(nowhere, HELD).repair(HELD)
    assert "Risk level: Middle" in said and "기준(dimensions)의 자리" in said
    # Its classes where a condition stands, one class where a breakdown does.
    assert placed(counted({"definition": RISK.id}), HELD).misplaced == (RISK.id,)
    middle = by_class()
    middle.dimensions[0].definition = class_id(RISK.id, "Middle")
    assert placed(middle, HELD).misplaced == (class_id(RISK.id, "Middle"),)


def test_another_breakdown_in_its_place_is_sent_back_never_left_out():
    month = by_class(table_=VISIT)
    month.dimensions[0].column, month.dimensions[0].time_grain = "day", "month"
    found = placed(month, HELD)
    assert found.shared == (RISK.id,) and found.spec == month
    assert "dimensions에 따로" in found.repair(HELD)
    # The column its classes are told by says no more than they do.
    score = by_class()
    score.dimensions[0].column = "score"
    assert placed(score, HELD).spec == placed(by_class(), HELD).spec
    other = by_class()
    other.dimensions[0].column = "late"
    assert placed(other, HELD).shared == (RISK.id,)


def test_what_a_question_writes_itself_is_its_own():
    """Limits of its own on the same number ("over 6 and under") are no attempt at it."""
    spec = by_class(filters=[of("score", "<", "3")])
    own = {"branches": [{"label": "a", "when": of("score", "<", "6")}], "otherwise": "b"}
    spec.dimensions[0].definition, spec.dimensions[0].labels = None, Labels.model_validate(own)
    found = hand_written(spec, HELD, "How many sites are under 6?")
    assert found.spec == spec and not found.unequal


def test_the_classes_of_an_inner_query_are_never_counted_wrong():
    """What the plan does not compute goes to the next way of answering, never to a number
    of other rows."""
    inner = {
        "measures": [{"aggregation": "count", "table": SITE, "label": "n"}],
        "dimensions": [{"table": SITE, "label": "level", "definition": RISK.id}],
    }
    most = {"aggregation": "max", "table": "over", "column": "m0", "label": "most"}
    spec = QuerySpec.model_validate({"answerable": True, "measures": [most], "over": inner})
    found = placed(spec, HELD).spec
    assert found.over.dimensions[0].labels == RISK.labels
    assert collapsed(found) == spec
    with pytest.raises(PlanRefusal) as refused:
        compiled(SHOT, found)
    assert refused.value.code == "plan.unplanned"


def test_the_writer_is_told_where_it_stands_only_while_one_is_shown():
    assert reference(RISK, HELD) == {
        "definition": RISK.id,
        "reads": "classes",
        "table": SITE,
        "classes": [
            {"class": n, "definition": class_id(RISK.id, n)} for n in ("High", "Middle", "Low")
        ],
    }
    assert names_classes(HELD.values()) and not names_classes([])
    plain, told_of = QuerySpec.model_json_schema(), QuerySpec.model_json_schema()
    with_references(plain, measures=True)
    assert "definition" not in plain["$defs"]["Dimension"]["properties"]
    with_references(told_of, classes=True)
    assert "definition" in told_of["$defs"]["Dimension"]["properties"]
    assert "definition" not in told_of["$defs"]["Measure"]["properties"]


@pytest.mark.parametrize(
    "word, names",
    [
        ("위험 등급", ("고위험", "주의", "안정")),
        ("Risk level", ("High risk", "Watch", "Stable")),
        ("危険度", ("高", "要注意", "安定")),
    ],
)
def test_its_names_are_its_documents_words_in_any_language(word, names):
    first, second, rest = names
    d = classes(word, (first, of("score", "<", "3")), (second, of("score", "<", "6")), rest=rest)
    held = holding(d)
    assert run(SHOT, placed(by_class(d), held).spec, ROWS) == [(first, 1), (second, 2), (rest, 3)]
    for name, sites in zip(names, (1, 2, 3), strict=True):
        assert run(SHOT, placed(counted(one(name, d)), held).spec, ROWS) == [(sites,)]


def test_a_class_of_more_conditions_than_a_spec_holds_is_divided_by_alone():
    many = [
        (f"c{i}", {"any_of": [of("grade", "like", f"{i}{x}%") for x in "abcd"]}) for i in range(9)
    ]
    d = classes("Many", *many, rest="other")
    held = holding(d)
    listed = [x["class"] for x in reference(d, held)["classes"]]
    assert listed[0] == "c0" and "other" not in listed and len(listed) < 10
    assert run(SHOT, placed(by_class(d), held).spec, ROWS) == [("other", 6)]
    for name in listed:
        assert run(SHOT, placed(counted(one(name, d)), held).spec, ROWS) == [(0,)]


def test_labels_are_no_definition_of_another_kind():
    assert each_class(
        HeldDefinition(
            id="doc:cond0000", term="x", kind="condition", table=SITE,
            condition=of("score", "<", "3"), words="x", whole=True,
        ),
        NUMBERS,
    ) == []  # fmt: skip
    assert LabelBranch(label="x", when=of("score", "<", "3")).label == "x"
