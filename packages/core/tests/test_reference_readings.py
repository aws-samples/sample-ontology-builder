"""A column holding another table's codes under a name and a label that say more than the
table's own is read for what it is said to be (knowledge/reference_readings.py): twice, with the
words that say so, and joined only where the values bear it out. Synthetic."""

import json

import pytest
from test_query_semantics import column, join, snapshot, table

from core.analysis.link_relationships import (
    BESIDE_KEY,
    CODES_ALONE,
    DENSE_KEYS,
    LOW_CARDINALITY_PARENT,
    PARENTS_ALIKE,
    SHORT_NAME,
    Condition,
    Measurement,
    Pair,
    Relationship,
    judge,
)
from core.knowledge.model import UnconfirmedPair
from core.knowledge.reference_readings import (
    COLUMNS_A_REQUEST,
    MOST_COLUMNS,
    ReferenceReading,
    joined_as_read,
    read_references,
    unsaid,
)

SITES = [f"W{n:02}" for n in range(1, 7)]
RETURNED = "Code of the depot the parcel was sent back to."
SUPPLIED = "Code of the supplier's own site the goods came from."


def client():
    return table(
        "d.client",
        [column("client_cd", "string", "identifier", label="Client code", values=SITES)],
        role="dimension", label="Client", key_columns=["client_cd"], key_verified=True,
    )  # fmt: skip


def pair(child, name, parent="d.site", key="site_cd", reason=CODES_ALONE):
    return UnconfirmedPair(
        id=f"{child}.{name}~{parent}.{key}", table=child, column=name, other_table=parent,
        other_column=key, shared=6, overlap=1.0, reason=reason,
    )  # fmt: skip


def known(
    reason=CODES_ALONE, role="code", values=SITES, joins=(), pairs=None, label="Sent back to"
):
    """Parcels, two of their columns holding the codes of the company's warehouses."""
    site = table(
        "d.site",
        [
            column("site_cd", "string", "identifier", label="Warehouse code", values=values),
            column("site_nm", "string", "attribute", label="Warehouse name"),
        ],
        role="dimension", label="Warehouse", description="The company's warehouses, one a row.",
        key_columns=["site_cd"], key_verified=True,
    )  # fmt: skip
    parcel = table(
        "d.parcel",
        [
            column("parcel_no", "bigint", "identifier"),
            column("back_to", "string", role, label=label, description=RETURNED, values=values),
            column("sup_loc", "string", role, label="Supplier's site", description=SUPPLIED,
                   values=values),
        ],
        label="Parcel", key_columns=["parcel_no"], key_verified=True,
    )  # fmt: skip
    found = snapshot([site, parcel], list(joins))
    found.unconfirmed_pairs = (
        [pair("d.parcel", c, reason=reason) for c in ("back_to", "sup_loc")]
        if pairs is None
        else pairs
    )
    return found


class Model:
    """Gives each answer in turn, its items as (id, words, table)."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def converse(self, **request):
        self.asked.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        items = [
            {"id": i, "words": words, "holds": "a depot", "table": of} for i, words, of in answer
        ]
        call = {"name": "record_references", "input": {"references": items}}
        return {
            "output": {"message": {"content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 10, "outputTokens": 2},
        }

    def payload(self, i=0):
        return json.loads(self.asked[i]["messages"][0]["content"][0]["text"])["columns"]


GIVEN = [
    ("C0", "the depot the parcel was sent back to", "T0"),
    ("C1", "the supplier's own site", ""),
]


def read(model, of=None):
    found = read_references(of or known(), model, "m")
    return {(r.table, r.column): (r.parent, r.said) for r in found.readings}


def test_what_a_column_is_said_to_be_names_the_table_it_refers_to():
    model = Model(GIVEN, GIVEN)
    found = read_references(known(), model, "m")
    assert found.readings == [
        ReferenceReading(table="d.parcel", column="back_to", parent="d.site", said=GIVEN[0][1])
    ]
    assert (found.model, found.tokens["input"], found.tokens["output"]) == ("m", 20, 4)
    assert found.failed == 0
    # Told what each is said to be, its values, and the tables whose keys it holds: no rows.
    first, second = model.payload()
    assert first == {
        "id": "C0",
        "column": {
            "name": "back_to", "label": "Sent back to", "description": RETURNED, "values": SITES,
        },
        "of_table": {"name": "parcel", "label": "Parcel"},
        "may_be_of": [
            {
                "id": "T0", "name": "site", "label": "Warehouse",
                "description": "The company's warehouses, one a row.",
                "key": {"name": "site_cd", "label": "Warehouse code"},
            }
        ],
    }  # fmt: skip
    assert second["column"]["name"] == "sup_loc"
    assert model.asked[0] == model.asked[1]


@pytest.mark.parametrize(
    "second",
    [
        [("C0", GIVEN[0][1], "")],  # the other time, no table's
        [],  # the other time, not answered
        [GIVEN[0], ("C0", GIVEN[0][1], "")],  # answered two ways at once
        [("C0", GIVEN[0][1], "T1")],  # a table whose keys it does not hold
        [("C0", "a depot of the company", "T0")],  # words its text does not hold
        [("C0", "Warehouse code", "T0")],  # the other table's words, not its own
        [("C0", " ", "T0")],
        RuntimeError("the model is away"),
    ],
)
def test_it_is_read_only_where_both_readings_say_so_in_its_own_words(second):
    assert read(Model(GIVEN, second)) == {}
    if not isinstance(second, Exception):
        assert read(Model(second, GIVEN)) == {}


def test_the_words_are_its_own_or_its_tables_whatever_their_spacing_and_case():
    said = [("C0", "code  of the DEPOT", "T0"), ("C1", "parcel", "T0")]
    assert read(Model(said, said)) == {
        ("d.parcel", "back_to"): ("d.site", "code  of the DEPOT"),
        ("d.parcel", "sup_loc"): ("d.site", "parcel"),
    }


SAYS = [{"id": "C0", "words": GIVEN[0][1], "holds": "a depot", "table": "T0"}]


def test_another_answer_than_the_tool_s_reads_nothing():
    class Other(Model):
        def converse(self, **request):
            found = super().converse(**request)
            found["output"]["message"]["content"] = self.said
            return found

    for said in (
        [],
        [{"text": "It is a depot."}],
        [{"toolUse": {"name": "other", "input": {"references": SAYS}}}],
        [{"toolUse": {"name": "record_references", "input": {"references": SAYS}}}] * 2,
        [{"toolUse": {"name": "record_references", "input": {"references": "C0"}}}],
    ):
        model = Other(GIVEN, GIVEN)
        model.said = said
        assert read(model) == {}


@pytest.mark.parametrize("reason", [CODES_ALONE, SHORT_NAME, LOW_CARDINALITY_PARENT, PARENTS_ALIKE])
def test_a_pair_kept_for_what_its_names_leave_unsaid_is_asked_about(reason):
    assert [(u.table, u.column, u.parents) for u in unsaid(known(reason))] == [
        ("d.parcel", "back_to", ("d.site",)), ("d.parcel", "sup_loc", ("d.site",)),
    ]  # fmt: skip


def test_one_that_is_settled_or_is_no_reference_is_not_asked_about():
    # Kept for another reason; read as a figure; its label the table's own (described_joins).
    for of in (known(DENSE_KEYS), known(BESIDE_KEY), known(role="measure"), known(pairs=[])):
        model = Model()
        assert read(model, of) == {} and model.asked == []
    assert [u.column for u in unsaid(known(label="Warehouse code"))] == ["sup_loc"]
    # A join leaves from it already.
    joined = known(joins=[join("d.parcel", "d.site", ("back_to", "site_cd"))])
    assert [u.column for u in unsaid(joined)] == ["sup_loc"]
    # Its own table's key names its own table's rows; a parent's column that is no key names none.
    own = known(pairs=[pair("d.client", "client_cd"),
                       pair("d.parcel", "back_to", "d.site", "site_nm")])  # fmt: skip
    own.tables.append(client())
    assert unsaid(own) == []


def test_a_column_of_several_tables_keys_is_asked_which():
    """Digits every list holds: the tables stand side by side, and the words choose."""
    of = known(PARENTS_ALIKE)
    of.tables.append(client())
    of.unconfirmed_pairs.append(
        pair("d.parcel", "back_to", "d.client", "client_cd", reason=PARENTS_ALIKE)
    )
    [both, one] = unsaid(of)
    assert (both.parents, one.parents) == (("d.site", "d.client"), ("d.site",))
    model = Model([("C0", RETURNED, "T1")], [("C0", RETURNED, "T1")])
    assert read(model, of) == {("d.parcel", "back_to"): ("d.client", RETURNED)}
    assert [t["name"] for t in model.payload()[0]["may_be_of"]] == ["site", "client"]
    # Said to be of both at once, each time it is read: of neither.
    unsure = [("C0", RETURNED, "T1"), ("C0", RETURNED, "T0")]
    assert read(Model(unsure, unsure), of) == {}
    # Of one, said in two ways: the first.
    twice = [("C0", "sent back", "T1"), ("C0", RETURNED, "T1")]
    assert read(Model(twice, twice), of) == {("d.parcel", "back_to"): ("d.client", "sent back")}


def test_letters_are_asked_about_before_digits_and_no_more_than_are_read():
    many = known(pairs=[])
    parcel = many.tables[1]
    for n in range(MOST_COLUMNS):
        values = [str(v) for v in range(1, 7)] if n < 5 else SITES
        parcel.columns.append(
            column(f"c{n}", "string", "code", description=RETURNED, values=values)
        )
        many.unconfirmed_pairs.append(pair("d.parcel", f"c{n}"))
    many.unconfirmed_pairs.append(pair("d.parcel", "back_to"))
    found = [u.column for u in unsaid(many)]
    assert len(found) == MOST_COLUMNS and found[-4:] == ["c0", "c1", "c2", "c3"]
    assert "back_to" in found and "c4" not in found
    # Each batch read twice; one that fails takes the others' readings with it no more.
    batches = MOST_COLUMNS // COLUMNS_A_REQUEST
    says = [("C0", RETURNED, "T0")]
    model = Model(RuntimeError("away"), *[says] * 2 * (batches - 1))
    done = read_references(many, model, "m")
    assert len(done.readings) == batches - 1 and len(model.asked) == 1 + 2 * (batches - 1)
    # What was not read is told, for the reading to be asked again.
    assert done.failed == COLUMNS_A_REQUEST


def measured(name="back_to", parent="d.site", key="site_cd", **found):
    """The pair as the link stage measured it, and left it unconfirmed."""
    m = Measurement(
        **{
            "child_rows": 1000, "parent_rows": 6, "child_matched_rows": 900,
            "parent_matched_rows": 6, "joined_rows": 900, "max_parent_rows_per_child_key": 1,
            "max_child_rows_per_parent_key": 200, "child_null_key_rows": 100,
            "max_rows_per_parent_key": 1, "parent_duplicate_keys": 0,
        } | found
    )  # fmt: skip
    rel = Relationship(
        child_table="d.parcel", parent_table=parent, pairs=[Pair(child=name, parent=key)],
        evidence=[],
    )  # fmt: skip
    judge(rel, m)
    rel.status, rel.why = "shared_domain", CODES_ALONE
    return rel


SAID = ReferenceReading(table="d.parcel", column="back_to", parent="d.site", said=RETURNED)


def test_a_column_read_so_is_joined_as_it_was_measured_and_says_that_it_was_read():
    found = joined_as_read(known(), [measured(), measured("sup_loc")], [SAID], "source")
    [made] = found.joins
    assert (made.child_table, made.pairs, made.parent_table) == (
        "d.parcel", [("back_to", "site_cd")], "d.site",
    )  # fmt: skip
    assert (made.cardinality, made.coverage, made.inner_safe) == ("N:1", 0.9, False)
    # The words it was read from may be a document's: they are not the join's to say.
    assert made.by_reading and RETURNED not in made.model_dump_json()
    # No longer one to confirm; what was not read stays one.
    assert [p.column for p in found.unconfirmed_pairs] == ["sup_loc"]
    # A join found any other way says nothing of it, and is stored as it was.
    assert "by_reading" not in join("a", "b", ("x", "y")).model_dump()


@pytest.mark.parametrize(
    "rel",
    [
        measured(child_matched_rows=800),  # of the 900 naming one, 89% find it
        measured(max_rows_per_parent_key=2),
        measured(max_parent_rows_per_child_key=2),
        measured("sup_loc"),
        measured(parent="d.client"),
        measured().model_copy(update={"measurement": None}),
        # Of a part of the table's rows, as a dictionary of several lists is read: not of it.
        measured().model_copy(update={"parent_conditions": [Condition(column="k", value="1")]}),
    ],
)
def test_where_the_rows_do_not_bear_it_out_it_stays_to_be_confirmed(rel):
    before = known()
    found = joined_as_read(before, [rel], [SAID], "source")
    assert found.joins == [] and found.unconfirmed_pairs == before.unconfirmed_pairs


def test_it_is_joined_to_the_table_s_key_whatever_else_of_it_holds_its_values():
    """A parent numbered twice over is measured on both; its key is what the pair is on."""
    known_ = known()
    known_.unconfirmed_pairs.append(pair("d.parcel", "back_to", key="old_cd"))
    for rels in (
        [measured(), measured(key="old_cd", child_matched_rows=890)],
        [measured(key="old_cd", child_matched_rows=890), measured()],
    ):
        found = joined_as_read(known_, rels, [SAID], "source")
        assert [(j.pairs, j.coverage) for j in found.joins] == [([("back_to", "site_cd")], 0.9)]
        assert [(p.column, p.other_column) for p in found.unconfirmed_pairs] == [
            ("sup_loc", "site_cd"), ("back_to", "old_cd"),
        ]  # fmt: skip
    assert joined_as_read(known_, [measured(key="old_cd")], [SAID], "source").joins == []


def test_a_column_already_joined_is_joined_no_second_time():
    """The version the knowledge is made over may hold it by then."""
    by_hand = join("d.parcel", "d.site", ("back_to", "site_cd"))
    found = joined_as_read(known(joins=[by_hand]), [measured()], [SAID, SAID], "source")
    assert found.joins == [by_hand]
    twice = joined_as_read(known(), [measured()], [SAID, SAID], "source")
    assert len(twice.joins) == 1


def test_tables_kept_by_the_day_are_joined_by_the_day_as_they_were_measured():
    by_day = measured().model_copy(
        update={"aligned_on": Pair(child="dt", parent="dt"), "aligned_coverage": 0.99}
    )
    [made] = joined_as_read(known(), [by_day], [SAID], "source").joins
    assert (made.aligned_on, made.aligned_coverage) == (("dt", "dt"), 0.99)
